"""DST-aware SEC EDGAR US/Eastern timestamp normalization and Rule 13(a)(4) rollover causality."""

from __future__ import annotations

from datetime import date, datetime, timezone
import re
from typing import Any, Optional, Union
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")


def _attach_and_normalize_et(naive_dt: datetime) -> datetime:
    return naive_dt.replace(tzinfo=NY_TZ).astimezone(timezone.utc).astimezone(NY_TZ)


def now_et() -> datetime:
    """Return current timezone-aware `America/New_York` datetime."""
    return datetime.now(NY_TZ)


def today_et_str(ref_dt: Optional[Union[datetime, date]] = None) -> str:
    """Return `YYYY-MM-DD` in `America/New_York` (never rolls early at 19:00 EST / 20:00 EDT)."""
    if ref_dt is None:
        return now_et().strftime("%Y-%m-%d")
    if isinstance(ref_dt, datetime):
        dt_val = ref_dt.astimezone(NY_TZ) if ref_dt.tzinfo is not None else _attach_and_normalize_et(ref_dt)
        return dt_val.strftime("%Y-%m-%d")
    return ref_dt.strftime("%Y-%m-%d")


def normalize_strict_iso_date(val: Any) -> Optional[str]:
    """Extract validated `YYYY-MM-DD` rejecting `bool`, `None`, and malformed strings."""
    if val is None or isinstance(val, bool) or type(val).__name__ in ("bool", "bool_"):
        return None
    if isinstance(val, datetime):
        return today_et_str(val)
    if isinstance(val, date):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, str) and len(val.strip()) >= 10:
        cand = val.strip()[:10]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", cand):
            try:
                return date.fromisoformat(cand).isoformat()
            except ValueError:
                return None
    return None


def pre_open_utc_anchor(eff_dt_str: Any) -> str:
    """Build a DST-aware `09:29:59 ET` pre-open UTC ISO anchor for `eff_dt_str`."""
    iso_d = normalize_strict_iso_date(eff_dt_str)
    if iso_d is None:
        return ""
    d = date.fromisoformat(iso_d)
    return (
        _attach_and_normalize_et(datetime(d.year, d.month, d.day, 9, 29, 59))
        .astimezone(timezone.utc)
        .strftime("%Y-%m-%dT%H:%M:%S.000Z")
    )


def strip_xslt_doc_prefix(primary_doc: Optional[str]) -> str:
    """Strip SEC XSLT rendering prefixes (e.g. `xslF345X05/form4.xml` -> `form4.xml`)."""
    return re.sub(r"^xsl[^/]+/", "", str(primary_doc or "").strip())


def parse_sec_timestamp_et(
    raw_ts: Optional[str],
    fallback_date: Optional[str] = None,
) -> Optional[datetime]:
    """Parse any SEC EDGAR timestamp format into timezone-aware `America/New_York`.

    Supports:
    - ISO-8601 UTC (`2026-10-21T11:36:13.000Z`)
    - ISO-8601 Offset (`2026-11-05T16:13:29-05:00`)
    - Legacy SGML 14-digit Eastern (`20261021073613`)
    - Date-only fallback (`2026-11-05` -> conservative `16:05:00 ET` post-close)
    """
    s = str(raw_ts or "").strip()
    if s:
        if re.fullmatch(r"\d{14}", s):
            try:
                return _attach_and_normalize_et(datetime.strptime(s, "%Y%m%d%H%M%S"))
            except ValueError:
                pass
        iso_s = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
        if len(iso_s) >= 19:
            try:
                dt_val = datetime.fromisoformat(iso_s)
                if dt_val.tzinfo is None:
                    return _attach_and_normalize_et(dt_val)
                return dt_val.astimezone(NY_TZ)
            except ValueError:
                pass
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            fallback_date = s

    fb = str(fallback_date or "").strip()[:10]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", fb):
        try:
            return _attach_and_normalize_et(datetime.strptime(f"{fb} 16:05:00", "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            return None
    return None


def classify_sec_filing_session(et_dt: Optional[datetime]) -> str:
    """Classify an `America/New_York` timestamp into `WEEKEND`, `PRE_OPEN`, `OPEN_AUCTION_BUFFER`, `INTRADAY_REGULAR`, or `POST_CLOSE`."""
    if et_dt is None:
        return "UNKNOWN"
    loc = et_dt.astimezone(NY_TZ) if et_dt.tzinfo is not None else et_dt.replace(tzinfo=NY_TZ)
    if loc.weekday() >= 5:
        return "WEEKEND"
    hhmmss = loc.strftime("%H:%M:%S")
    if hhmmss < "09:15:00":
        return "PRE_OPEN"
    if hhmmss < "09:30:00":
        return "OPEN_AUCTION_BUFFER"
    if hhmmss < "16:00:00":
        return "INTRADAY_REGULAR"
    return "POST_CLOSE"


def is_filing_causally_available(
    *,
    candidate_acceptance_ts: Optional[str],
    candidate_filing_date: Optional[str],
    anchor_acceptance_ts: Optional[str],
    anchor_filing_date: Optional[str],
) -> bool:
    """Rule 13(a)(4)-safe causal check: was `candidate` publicly visible at or before `anchor`?

    Under 17 C.F.R. § 232.13(a)(4), EDGAR rolls `filingDate` to the next business day (D+1 or D+3
    across weekends) for 8-K/S-3/424B5/6-K accepted after 17:30 ET, whereas Form 4 and Form 144
    retain same-day `filingDate` until 22:00 ET. Comparing `filingDate` alone causes BOTH missed
    same-evening filings and 3-day weekend lookahead.

    Contract:
    1. When both timestamps carry sub-day precision (`len > 10`), compare timezone-aware ET instants directly.
    2. When only one side has sub-day precision, compare true Eastern calendar dates (`dt.strftime('%Y-%m-%d')`),
       never comparing a rolled `filingDate` against an unrolled timestamp.
    """
    cand_raw = str(candidate_acceptance_ts or "").strip()
    anc_raw = str(anchor_acceptance_ts or "").strip()
    cand_has_subday = len(cand_raw) > 10
    anc_has_subday = len(anc_raw) > 10

    if cand_has_subday and anc_has_subday:
        dt_c = parse_sec_timestamp_et(cand_raw)
        dt_a = parse_sec_timestamp_et(anc_raw)
        if dt_c is not None and dt_a is not None:
            return dt_c <= dt_a

    cand_day = (
        parse_sec_timestamp_et(cand_raw).strftime("%Y-%m-%d")
        if (cand_has_subday and parse_sec_timestamp_et(cand_raw) is not None)
        else normalize_strict_iso_date(candidate_filing_date)
    )
    anc_day = (
        parse_sec_timestamp_et(anc_raw).strftime("%Y-%m-%d")
        if (anc_has_subday and parse_sec_timestamp_et(anc_raw) is not None)
        else normalize_strict_iso_date(anchor_filing_date)
    )
    if cand_day is None or anc_day is None:
        return False
    return cand_day <= anc_day
