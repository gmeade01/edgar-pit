"""Table-aware SEC Form 10-K Exhibit 21 parser and half-open PIT Corporate Subsidiary Graph."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import html
import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

_LEGAL_SUFFIX_RE = re.compile(
    r"\b(?:inc\.?|incorporated|corp\.?|corporation|llc|l\.l\.c\.?|ltd\.?|limited|plc|l\.p\.?|llp|"
    r"gmbh|s\.a\.?|b\.v\.?|n\.v\.?|ag|ab|oyj|k\.k\.?|co\.?|company|holdings?|group)\b",
    re.IGNORECASE,
)
_CORP_MARKER_RE = re.compile(
    r"\b(?:inc\.?|incorporated|corp\.?|corporation|llc|l\.l\.c\.?|ltd\.?|limited|plc|l\.p\.?|llp|"
    r"gmbh|s\.a\.?|b\.v\.?|n\.v\.?|ag|ab|oyj|k\.k\.?|co\.?|company)\b",
    re.IGNORECASE,
)
_CO_PARTY_SUFFIX_SPLIT_RE = re.compile(
    r"(\b(?:inc|incorporated|corp|corporation|co|company|llc|l\.l\.c|ltd|limited|plc|l\.p|llp|"
    r"gmbh|s\.a|n\.v|b\.v|ag|ab|oyj|k\.k)\b(?:\.(?!\w))?)"
    r"(?:\s*,\s*(?:and\s+)?|\s+and\s+)"
    r"(?!\s*(?:\.|\b(?:inc|incorporated|corp|corporation|co|company|llc|l\.l\.c|ltd|limited|plc|l\.p|llp|"
    r"holdings?|group|d/b/a|dba|f/k/a|fka|n/k/a|nka|a/k/a|aka|"
    r"doing\s+business|formerly\s+known|now\s+known|also\s+known|"
    r"a\s+[a-z]+|an\s+[a-z]+|united\s+states)\b))"
    r"(?=.*\b(?:inc|incorporated|corp|corporation|co|company|llc|l\.l\.c|ltd|limited|plc|l\.p|llp|"
    r"gmbh|s\.a|n\.v|b\.v|ag|ab|oyj|k\.k)\b)",
    re.IGNORECASE,
)
_MINORITY_RE = re.compile(r"\b(?:[1-4]\d|[1-9])\s*(?:\.\d+)?\s*%", re.IGNORECASE)
_ALIAS_SPLIT_RE = re.compile(
    r"\b(?:d/b/a|dba|f/k/a|fka|n/k/a|nka|a/k/a|aka|doing\s+business\s+as|"
    r"formerly\s+known\s+as|now\s+known\s+as|also\s+known\s+as)\b",
    re.IGNORECASE,
)
_PAREN_ALIAS_UNWRAP_RE = re.compile(
    r"\(\s*((?:d/b/a|dba|f/k/a|fka|n/k/a|nka|a/k/a|aka|"
    r"doing\s+business\s+as|formerly\s+known\s+as|now\s+known\s+as|also\s+known\s+as)\b[^)]*)\)",
    re.IGNORECASE,
)
_PURE_NPE_LICENSING_RE = re.compile(
    r"\b(?:patent\s+holdings?|ip\s+holdings?|intellectual\s+property\s+holdings?|"
    r"patent\s+licensing|patent\s+management)\b",
    re.IGNORECASE,
)
_EX21_HEADER_TOKENS = (
    "name of subsidiary",
    "subsidiaries of",
    "exhibit 21",
    "jurisdiction of",
    "state or other",
    "doing business",
    "footnote",
)
AMBIGUOUS_SINGLE_WORDS: frozenset[str] = frozenset(
    {
        "apple", "target", "oracle", "vertex", "delta", "block", "box", "ball", "meta",
        "square", "foundry", "beacon", "bridge", "harbor", "mercury", "phoenix", "atlas",
        "titan", "eclipse", "pulse", "citadel", "fortress", "vision", "focus", "impact",
        "element", "origin", "radius", "axis", "nexus", "security", "mobile", "holdings",
    }
)


def normalize_legal_name(raw: Any) -> str:
    """Normalize a corporate entity name into lowercase alphanumeric tokens preserving geographic qualifiers."""
    if not isinstance(raw, str):
        return ""
    s = html.unescape(raw).lower()
    s = re.sub(r"[&]", " and ", s)
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return " ".join(s.split()).strip()


def normalize_stem(raw: Any) -> str:
    """Strip corporate legal suffixes (`Inc.`, `Corp.`, `LLC`, `Ltd.`) to extract core identity tokens."""
    cleaned = _LEGAL_SUFFIX_RE.sub(" ", normalize_legal_name(raw))
    return " ".join(cleaned.split()).strip()


def split_party_clauses(raw_party: Any) -> List[List[str]]:
    """Split multi-party legal captions (`;`, `|`, `, and `, `d/b/a`, `f/k/a`) without breaking `, Co., Ltd.`."""
    if not isinstance(raw_party, str) or not raw_party.strip():
        return []
    unwrapped = _PAREN_ALIAS_UNWRAP_RE.sub(r" \1 ", raw_party)
    clean = re.sub(r"\bet\s+al\.?\b", " ", unwrapped, flags=re.IGNORECASE)
    delimited = _CO_PARTY_SUFFIX_SPLIT_RE.sub(r"\1 ; ", clean)
    groups: List[List[str]] = []
    for chunk in (c.strip(" ,;-") for c in re.split(r"[;|]", delimited) if c.strip(" ,;-")):
        clauses = [sub.strip(" ,;-()") for sub in _ALIAS_SPLIT_RE.split(chunk) if sub.strip(" ,;-()")]
        if clauses:
            groups.append(clauses)
    return groups


def extract_ex21_subsidiary_names(
    raw_html: Any,
    *,
    banned_single_words: Iterable[str] = AMBIGUOUS_SINGLE_WORDS,
) -> Set[str]:
    """Table-aware Form 10-K Exhibit 21 parser handling nested Workiva `<td><div>` cells and rejecting `<50%` JVs."""
    if not isinstance(raw_html, str) or not raw_html.strip():
        return set()
    banned = set(banned_single_words)
    txt = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1>", " ", raw_html)
    if re.search(r"(?i)<tr\b", txt) and re.search(r"(?i)<td\b", txt):
        # Preserve Workiva multi-<div> cells inside the same <td> before breaking on <tr>
        txt = re.sub(r"(?i)<br\s*/?>", " ", txt)
        txt = re.sub(r"(?i)</t[dh]>", " | ", txt)
        txt = re.sub(r"(?i)<tr\b[^>]*>", "\n", txt)
        txt = re.sub(r"<[^>]+>", " ", txt)
    else:
        txt = re.sub(r"(?i)<(?:p|div|br|li|h\d)\b[^>]*>", "\n", txt)
        txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)

    subs: Set[str] = set()
    for raw_line in txt.splitlines():
        line = " ".join(raw_line.split()).strip()
        if not line or len(line) > 300 or _MINORITY_RE.search(line):
            continue
        cells = [re.sub(r"^[\s\-•*·0-9.)]+", "", c).strip() for c in line.split("|")]
        cells = [c for c in cells if c]
        if not cells or _PURE_NPE_LICENSING_RE.search(cells[0]):
            continue
        col0 = cells[0]
        # Preserve geographic qualifiers like "(US)" / "(USA)" while stripping trailing jurisdiction prose
        col0_no_jur = re.sub(
            r"(?:\s*,\s*a(?:n)?\s+[a-z\s]+(?:corporation|company|partnership|llc|limited))\s*$",
            "",
            col0,
            flags=re.IGNORECASE,
        ).strip(" ,;-")
        for cand in (col0, col0_no_jur):
            if not (4 <= len(cand) <= 120) or any(h in cand.lower() for h in _EX21_HEADER_TOKENS):
                continue
            if not _CORP_MARKER_RE.search(cand):
                continue
            for group in split_party_clauses(cand):
                for clause in group:
                    if _PURE_NPE_LICENSING_RE.search(clause):
                        continue
                    leg = normalize_legal_name(clause)
                    st = normalize_stem(clause)
                    st_toks = [t for t in st.split() if t not in banned] if st else []
                    if leg and (" " in leg or leg not in banned) and (
                        len(st_toks) >= 2 or (len(st_toks) == 1 and len(st_toks[0]) >= 6)
                    ):
                        subs.add(leg)
    return subs


@dataclass(frozen=True, slots=True)
class SubsidiaryInterval:
    """Half-open `[valid_from, valid_until)` corporate ownership interval derived from a 10-K Exhibit 21."""

    parent_cik: str
    parent_ticker: str
    subsidiary_norm: str
    valid_from: date
    valid_until: Optional[date]  # None means open-ended latest filing in live mode
    filing_accession: str = ""


class PITSubsidiaryGraph:
    """Point-in-time corporate subsidiary resolver with spin-off truncation and independent-issuer veto."""

    def __init__(self, max_carry_days: int = 420) -> None:
        self.max_carry_days = max(90, int(max_carry_days))
        self._intervals: Dict[str, List[SubsidiaryInterval]] = {}
        self._public_registrants: Dict[str, Tuple[date, Optional[date], str]] = {}

    def register_public_issuer(
        self, entity_name: str, ticker: str, *, active_from: date, delisted_after: Optional[date] = None
    ) -> None:
        """Register a separately traded public issuer so controlled carve-outs/spin-offs are not misattributed to a former parent."""
        norm = normalize_legal_name(entity_name)
        if norm:
            self._public_registrants[norm] = (active_from, delisted_after, ticker.upper().strip())

    def add_exhibit21_snapshot(
        self,
        *,
        parent_cik: str,
        parent_ticker: str,
        filing_effective_date: date,
        subsidiary_names: Iterable[str],
        next_filing_effective_date: Optional[date] = None,
        filing_accession: str = "",
        allow_open_ended: bool = False,
    ) -> int:
        """Register all subsidiaries from one 10-K Exhibit 21 bounded to `[filing_effective_date, valid_until)`."""
        capped_end = filing_effective_date + timedelta(days=self.max_carry_days)
        if next_filing_effective_date is not None:
            valid_until: Optional[date] = min(next_filing_effective_date, capped_end)
        elif allow_open_ended:
            valid_until = None
        else:
            valid_until = capped_end

        added = 0
        for raw_sub in subsidiary_names:
            norm = normalize_legal_name(raw_sub)
            if not norm:
                continue
            iv = SubsidiaryInterval(
                parent_cik=parent_cik,
                parent_ticker=parent_ticker.upper().strip(),
                subsidiary_norm=norm,
                valid_from=filing_effective_date,
                valid_until=valid_until,
                filing_accession=filing_accession,
            )
            self._intervals.setdefault(norm, []).append(iv)
            added += 1
        return added

    def resolve_parent(self, entity_name: str, *, as_of: date) -> Optional[SubsidiaryInterval]:
        """Resolve owning parent strictly as of `as_of`, vetoing active separately-listed spin-offs."""
        norm = normalize_legal_name(entity_name)
        if not norm:
            return None

        # Veto if entity is itself an active separately traded public issuer on `as_of`
        pub = self._public_registrants.get(norm)
        if pub is not None:
            p_from, p_delist, _ = pub
            if p_from <= as_of and (p_delist is None or as_of <= p_delist):
                return None

        matches = [
            iv
            for iv in self._intervals.get(norm, ())
            if iv.valid_from <= as_of and (iv.valid_until is None or as_of < iv.valid_until)
        ]
        if not matches:
            return None
        matches.sort(key=lambda iv: iv.valid_from, reverse=True)
        return matches[0]
