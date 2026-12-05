"""SEC-compliant rate-limited EDGAR client, EFTS ciks[0] subject isolator, and EX-99 index parser."""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import urlparse

SEC_ALLOWED_HOSTS: frozenset[str] = frozenset({"www.sec.gov", "data.sec.gov", "efts.sec.gov"})
_TR_RE = re.compile(r"(?is)<tr\b[^>]*>(.*?)</tr>")
_HREF_RE = re.compile(r'(?i)href\s*=\s*["\']([^"\']+)["\']')
_EX99_CELL_RE = re.compile(r"\bEX[\s\-]?99(?:\.\d+)?\b", re.IGNORECASE)
_EX99_HREF_RE = re.compile(r"(?i)(?:ex[-_]?99|exhibit[-_]?99)")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise urllib.error.HTTPError(req.full_url, code, f"Redirects disabled ({code})", headers, fp)


def extract_efts_subject_cik(efts_hit: Mapping[str, Any]) -> Optional[str]:
    """Extract the true subject-issuer 10-digit CIK from an SEC EFTS `search-index` hit (`ciks[0]` only).

    In Schedule 13G/13D and Form 4 EFTS hits, `ciks[0]` is the subject issuer while `ciks[1:]` lists
    the filing hedge fund or reporting person. Iterating all `ciks` misattributes filings to publicly
    traded asset managers. Also rejects single-CIK hits where `adsh.split('-')[0] == ciks[0]` on 13G/13D.
    """
    src = efts_hit.get("_source") if isinstance(efts_hit.get("_source"), Mapping) else efts_hit
    raw_ciks = src.get("ciks")
    if not isinstance(raw_ciks, (list, tuple)) or not raw_ciks:
        return None
    subj = re.sub(r"\D", "", str(raw_ciks[0] or ""))
    if not subj or len(subj) > 10:
        return None
    subj_10 = subj.zfill(10)

    form = str(src.get("form") or "").upper().strip()
    adsh = str(src.get("adsh") or "").strip()
    if form.startswith(("SC 13", "SCHEDULE 13")) and len(raw_ciks) == 1 and "-" in adsh:
        filer_prefix = re.sub(r"\D", "", adsh.split("-", 1)[0]).zfill(10)
        if filer_prefix == subj_10:
            return None
    return subj_10


def extract_ex99_hrefs_from_index_html(index_html: str) -> List[str]:
    """Extract all Exhibit 99 document hrefs from an EDGAR `-index.htm` table (even when filenames are generic like `doc2.htm`)."""
    if not isinstance(index_html, str) or not index_html:
        return []
    found: List[str] = []
    seen = set()
    for row_html in _TR_RE.findall(index_html):
        hrefs = _HREF_RE.findall(row_html)
        if not hrefs:
            continue
        is_ex99_row = bool(_EX99_CELL_RE.search(row_html))
        for raw_href in hrefs:
            clean = raw_href.strip()
            # Strip SEC Inline XBRL viewer wrapper `/ix?doc=/Archives/...`
            if clean.lower().startswith("/ix?doc="):
                clean = clean[8:]
            if not clean.lower().endswith((".htm", ".html", ".txt")):
                continue
            if is_ex99_row or _EX99_HREF_RE.search(clean):
                if clean not in seen:
                    seen.add(clean)
                    found.append(clean)
    return found


class EdgarRateLimitedClient:
    """Thread-safe, zero-dependency SEC EDGAR HTTPS client enforcing `<= 8 req/s` and SSRF host pinning."""

    def __init__(self, user_agent: str, *, max_req_per_sec: float = 8.0, timeout_sec: float = 20.0) -> None:
        ua = str(user_agent or "").strip()
        if not ua or "@" not in ua:
            raise ValueError("SEC EDGAR requires a descriptive User-Agent containing contact email, e.g. 'App/1.0 you@domain.com'")
        self.user_agent = ua
        self._min_interval = 1.0 / min(9.5, max(0.5, float(max_req_per_sec)))
        self._timeout = float(timeout_sec)
        self._lock = threading.Lock()
        self._last_ts = 0.0

    def _throttle(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._min_interval - (now - self._last_ts)
            if wait > 0:
                time.sleep(wait)
            self._last_ts = time.monotonic()

    def get_bytes(self, url: str, *, max_bytes: int = 10 * 1024 * 1024) -> bytes:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or host not in SEC_ALLOWED_HOSTS:
            raise ValueError(f"Non-SEC or non-HTTPS URL blocked: {url!r}")
        self._throttle()
        req = urllib.request.Request(
            url,
            headers={"User-Agent": self.user_agent, "Accept-Encoding": "identity"},
            method="GET",
        )
        opener = urllib.request.build_opener(_NoRedirectHandler())
        with opener.open(req, timeout=self._timeout) as resp:
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError(f"SEC response exceeded {max_bytes} bytes")
            return data

    def get_json(self, url: str) -> Dict[str, Any]:
        return json.loads(self.get_bytes(url).decode("utf-8"))
