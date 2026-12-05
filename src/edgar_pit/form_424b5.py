"""Deterministic SEC Form 424B5 prospectus supplement classifier (debt vs. secondary resale vs. dilutive equity)."""

from __future__ import annotations

import html
import re
from typing import Any, Dict

_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_HIDDEN_BLOCK_RE = re.compile(
    r"<(style|script|ix:header|ix:hidden)\b[^>]*>.*?</\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_UNCLOSED_HIDDEN_TAIL_RE = re.compile(
    r"<(?:style|script|ix:header|ix:hidden)\b[^>]*>.*\Z",
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

COVER_WINDOW_CHARS: int = 16_000
MAX_INSPECT_CHARS: int = 300_000

_SHARE_CLASS_NOUN = (
    r"(?:(?:class\s+[a-c]\s+|series\s+[a-c]\s+)?(?:common\s+(?:stock|shares)|ordinary\s+shares|"
    r"(?:subordinate|multiple|limited|variable)\s+voting\s+shares))"
)

_BASE_SHELF_BOUNDARY_RE = re.compile(
    r"\b(?:base\s+(?:form\s+(?:[sf]-3|f-10)\s+)?prospectus|"
    r"prospectus\s*[—\-:]+\s*form\s+(?:[sf]-3|f-10)|"
    r"form\s+(?:[sf]-3|f-10)\s+(?:automatic\s+shelf|short\s+form|base\s+prospectus)|"
    r"about\s+this\s+prospectus(?!\s+supplement)|"
    r"prospectus\s+(?=(?:(?:us)?\$[\d,]+\s+)?(?:debt\s+securities|"
    + _SHARE_CLASS_NOUN
    + r"\s*,\s*(?:preferred\s+(?:stock|shares)|debt\s+securities))))",
    re.IGNORECASE,
)

_PROSE_BASE_QUALIFIER_RE = re.compile(
    r"\b(?:to|accompanying|related|accompanies|and\s+the|in\s+the|of\s+the|of\s+our|under\s+the|see|refer\s+to)\s*$",
    re.IGNORECASE,
)

_NON_CONVERTIBLE_NEGATION_RE = re.compile(
    r"\b(?:non[\s\-]*(?:convertible|exchangeable)|"
    r"(?:not|neither)\s+(?:be\s+)?(?:convertible|exchangeable)"
    r"(?:\s+(?:into|for|or|nor)\s+(?:(?:or\s+)?(?:be\s+)?(?:convertible|exchangeable)|"
    r"(?:any\s+)?(?:shares\s+of\s+)?(?:our\s+)?(?:"
    + _SHARE_CLASS_NOUN
    + r"|equity\s+securities|other\s+securities))){0,3})\b"
    r"(?!\s*[^.;]{0,120}?\b(?:prior\s+to|before|until|unless|except)\b)",
    re.IGNORECASE,
)

_DEBT_RETIREMENT_PREFIX_RE = re.compile(
    r"\b(?:use\s+of\s+proceeds|repay(?:ment|ing)?|redeem(?:ing|ed)?|redemption|retire(?:ment|d)?|"
    r"refinanc(?:e|ing)|repurchas(?:e|es|ing)|discharg(?:e|ing)|satisfy(?:ing)?|extinguish(?:ing|ment)?|"
    r"pay\s+down|existing|outstanding)\b",
    re.IGNORECASE,
)

EQUITY_DILUTION_POSITIVE_RE = re.compile(
    r"\b(?:"
    + _SHARE_CLASS_NOUN
    + r"|class\s+[a-c]\s+common|american\s+depositary\s+shares|"
    r"at-the-market|at\s+the\s+market|atm\s+offering|equity\s+distribution\s+agreement|"
    r"open\s+market\s+sale\s+agreement|controlled\s+equity\s+offering|sales\s+agreement|"
    r"distribution\s+agreement|standby\s+equity|committed\s+equity|equity\s+line|"
    r"pre-funded\s+warrants?|prefunded\s+warrants?|common\s+warrants?|"
    r"convertible\s+(?:senior\s+)?notes|exchangeable\s+(?:senior\s+)?notes|conversion\s+(?:rate|price)|"
    r"depositary\s+shares|mandatorily\s+convertible|public\s+offering\s+of\s+(?:[\d,]+\s+)?shares)\b",
    re.IGNORECASE,
)

COVER_DEBT_NOTE_RE = re.compile(
    r"\b(?:senior\s+notes|subordinated\s+notes|medium-term\s+notes|junior\s+subordinated\s+notes|"
    r"first\s+mortgage\s+bonds|fixed-to-floating\s+rate\s+notes|floating\s+rate\s+notes|"
    r"senior\s+secured\s+notes|senior\s+unsecured\s+notes|debentures\s+due\s+20\d\d|"
    r"\d+\.\d+\s*%\s+notes\s+due\s+20\d\d|aggregate\s+principal\s+amount\s+of\s+(?:us)?\$)\b",
    re.IGNORECASE,
)

SUPPLEMENT_EQUITY_OFFERING_RE = re.compile(
    r"\b(?:convertible|exchangeable|mandatorily\s+convertible|conversion\s+(?:rate|price)|equity\s+units|depositary\s+shares|"
    r"pre-funded\s+warrants?|prefunded\s+warrants?|common\s+warrants?|warrants?\s+to\s+purchase|"
    r"at-the-market|at\s+the\s+market|atm\s+offering|equity\s+distribution\s+agreement|"
    r"open\s+market\s+sale\s+agreement|controlled\s+equity\s+offering|sales\s+agreement|"
    r"distribution\s+agreement|standby\s+equity|committed\s+equity|equity\s+line|"
    r"(?:"
    + _SHARE_CLASS_NOUN
    + r"|equity|share)\s+purchase\s+agreement|american\s+depositary\s+shares|"
    r"public\s+offering\s+price|"
    r"(?:up\s+to\s+)?(?:us|c|ca)?\$[\d,.]+\s*(?:million|billion)?\s+(?:of\s+)?(?:shares\s+of\s+)?(?:our\s+)?"
    + _SHARE_CLASS_NOUN
    + r"|"
    r"[\d,]+\s+(?:shares\s+of\s+(?:our\s+)?"
    + _SHARE_CLASS_NOUN
    + r"|(?:our\s+)?"
    + _SHARE_CLASS_NOUN
    + r")|"
    r"(?:we\s+are\s+offering|is\s+offering|offering\s+of|public\s+offering\s+of)\s+(?:up\s+to\s+)?(?:[\d,]+\s+|(?:us|c|ca)?\$[\d,.]+\s*(?:million|billion)?\s+(?:of\s+)?)?(?:shares|ads|american\s+depositary|(?:our\s+)?"
    + _SHARE_CLASS_NOUN
    + r"))\b"
    r"|(?:us|c|ca)?\$\s*\d+(?:\.\d+)?\s+per\s+(?:share|ads|common\s+share|ordinary\s+share|(?:subordinate|multiple|limited|variable)\s+voting\s+share)\b",
    re.IGNORECASE,
)

_TITLE_EQUITY_HEAD_RE = re.compile(r"\b" + _SHARE_CLASS_NOUN + r"\b", re.IGNORECASE)
_REPURCHASE_PREFIX_RE = re.compile(r"\brepurchas(?:e|es|ing)\b", re.IGNORECASE)

NO_COMPANY_PROCEEDS_RE = re.compile(
    r"\b(?:we|the\s+company|the\s+registrant|issuer)\s+will\s+not\s+receive\s+any\s+(?:of\s+the\s+)?proceeds\b",
    re.IGNORECASE,
)
SELLING_HOLDER_RE = re.compile(r"\bselling\s+(?:stockholders?|shareholders?|security\s*holders?)\b", re.IGNORECASE)

PRIMARY_OR_TOXIC_RESALE_TRAP_RE = re.compile(
    r"\b(?:we\s+are\s+offering\s+(?:up\s+to\s+)?(?:[\d,]+\s+|(?:us|c|ca)?\$[\d,.]+\s*(?:million|billion)?\s+(?:of\s+)?)?(?:shares|ads|american\s+depositary|(?:our\s+)?(?:class\s+[a-c]\s+)?(?:common|ordinary|(?:subordinate|multiple|limited|variable)\s+voting))|"
    r"(?:shares|securities|ads|"
    + _SHARE_CLASS_NOUN
    + r")\s+(?:are\s+being\s+)?offered\s+by\s+us|"
    r"net\s+proceeds\s+(?:that\s+we\s+receive|to\s+us|from\s+(?:this\s+offering|our\s+sale|the\s+sale\s+of\s+(?:shares|securities)\s+by\s+us))|"
    r"(?:we|the\s+company|the\s+registrant|issuer)\s+(?:may|will|expect\s+to)\s+receive\b(?!\s+not\b)[^.;]{0,90}?\bproceeds\b|"
    r"(?:"
    + _SHARE_CLASS_NOUN
    + r"|shares(?:\s+of\s+(?:our\s+)?"
    + _SHARE_CLASS_NOUN
    + r")?)\s+that\s+we\s+(?:may|have\s+agreed\s+to|will)\s+issue\s+and\s+sell|"
    r"sales?\s+of\s+(?:our\s+)?(?:"
    + _SHARE_CLASS_NOUN
    + r"|shares|securities)\s+to\s+the\s+selling|"
    r"newly\s+issued\s+shares|(?:"
    + _SHARE_CLASS_NOUN
    + r"|equity|standby|committed|share)\s+purchase\s+agreement|"
    r"purchase\s+agreement\s+with\s+the\s+selling|pursuant\s+to\s+(?:the|a)\s+purchase\s+agreement|"
    r"lincoln\s+park\s+capital|yorkville\s+advisors|ya\s+ii\s+pn|tumim\s+stone|b\.\s*riley\s+principal\s+capital|"
    r"issuable\s+upon\s+(?:exercise|conversion|exchange)|warrants?|convertible|exchangeable|"
    r"standby\s+equity|committed\s+equity|equity\s+line|at-the-market|at\s+the\s+market|atm\s+offering|"
    r"equity\s+distribution\s+agreement|open\s+market\s+sale\s+agreement|controlled\s+equity\s+offering|sales\s+agreement)\b",
    re.IGNORECASE,
)


def strip_prospectus_html(raw_html: Any, max_chars: int = MAX_INSPECT_CHARS) -> str:
    """Strip `<style>`/`<script>`/`<ix:header>`/`<ix:hidden>` blocks (including Range-truncated tails) and HTML tags."""
    if not isinstance(raw_html, str) or not raw_html:
        return ""
    eff_max = (
        max(1024, max_chars)
        if (isinstance(max_chars, int) and not isinstance(max_chars, bool) and max_chars > 0)
        else MAX_INSPECT_CHARS
    )
    no_comments = _COMMENT_RE.sub(" ", raw_html[:eff_max])
    no_hidden = _UNCLOSED_HIDDEN_TAIL_RE.sub(" ", _HIDDEN_BLOCK_RE.sub(" ", no_comments))
    return _WS_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", no_hidden))).strip()


def _extract_supplement_body(clean_text: str) -> str:
    min_offset = 1_500
    if len(clean_text) <= min_offset:
        return clean_text
    for m in _BASE_SHELF_BOUNDARY_RE.finditer(clean_text[min_offset:]):
        abs_pos = min_offset + m.start()
        prefix = clean_text[max(0, abs_pos - 60) : abs_pos]
        if not _PROSE_BASE_QUALIFIER_RE.search(prefix):
            return clean_text[:abs_pos].strip()
    return clean_text


def _has_offered_debt_header(text: str) -> bool:
    head = text[:6_000]
    for m in COVER_DEBT_NOTE_RE.finditer(head):
        prefix = head[max(0, m.start() - 120) : m.start()]
        if not _DEBT_RETIREMENT_PREFIX_RE.search(prefix):
            return True
    return False


def _has_non_repurchase_equity_cover(supp_cover: str) -> bool:
    for pat, window in ((SUPPLEMENT_EQUITY_OFFERING_RE, supp_cover), (_TITLE_EQUITY_HEAD_RE, supp_cover[:800])):
        for m in pat.finditer(window):
            if not _REPURCHASE_PREFIX_RE.search(window[max(0, m.start() - 60) : m.start()]):
                return True
    return False


def classify_424b5_prospectus_text(raw_html_or_text: Any) -> Dict[str, Any]:
    """Classify a `424B5` prospectus supplement into `PURE_DEBT_NOTE`, `PURE_SECONDARY_RESALE`, `DILUTIVE_EQUITY_OR_CONVERT`, or `NO_EQUITY_SIGNAL`."""
    clean = strip_prospectus_html(raw_html_or_text, max_chars=MAX_INSPECT_CHARS)
    if not clean:
        return {"is_dilutive_equity": False, "offering_kind": "NO_EQUITY_SIGNAL"}

    masked_clean = _NON_CONVERTIBLE_NEGATION_RE.sub(" ", clean)
    if _has_offered_debt_header(masked_clean):
        debt_supp = _extract_supplement_body(masked_clean)
        if not _has_non_repurchase_equity_cover(debt_supp[:COVER_WINDOW_CHARS]):
            return {"is_dilutive_equity": False, "offering_kind": "PURE_DEBT_NOTE"}

    if (
        NO_COMPANY_PROCEEDS_RE.search(masked_clean[:80_000])
        and SELLING_HOLDER_RE.search(masked_clean[:COVER_WINDOW_CHARS])
        and not PRIMARY_OR_TOXIC_RESALE_TRAP_RE.search(masked_clean[:80_000])
    ):
        return {"is_dilutive_equity": False, "offering_kind": "PURE_SECONDARY_RESALE"}

    if _has_non_repurchase_equity_cover(masked_clean[:COVER_WINDOW_CHARS]) or EQUITY_DILUTION_POSITIVE_RE.search(
        masked_clean[:100_000]
    ):
        return {"is_dilutive_equity": True, "offering_kind": "DILUTIVE_EQUITY_OR_CONVERT"}

    return {"is_dilutive_equity": False, "offering_kind": "NO_EQUITY_SIGNAL"}


def is_dilutive_424b5_offering(raw_html_or_text: Any) -> bool:
    """Return True iff the `424B5` supplement represents primary equity, ATM, ELOC, warrant, or convertible dilution."""
    return bool(classify_424b5_prospectus_text(raw_html_or_text)["is_dilutive_equity"])
