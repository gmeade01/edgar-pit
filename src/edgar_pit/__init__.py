"""edgar-pit: Zero-lookahead point-in-time SEC EDGAR & XBRL data-hygiene primitives."""

from edgar_pit.edgar_client import (
    EdgarRateLimitedClient,
    extract_efts_subject_cik,
    extract_ex99_hrefs_from_index_html,
)
from edgar_pit.exhibit21 import (
    PITSubsidiaryGraph,
    SubsidiaryInterval,
    extract_ex21_subsidiary_names,
    normalize_legal_name,
    split_party_clauses,
)
from edgar_pit.form_424b5 import (
    classify_424b5_prospectus_text,
    is_dilutive_424b5_offering,
    strip_prospectus_html,
)
from edgar_pit.timestamps import (
    NY_TZ,
    classify_sec_filing_session,
    is_filing_causally_available,
    normalize_strict_iso_date,
    parse_sec_timestamp_et,
    pre_open_utc_anchor,
    strip_xslt_doc_prefix,
)
from edgar_pit.xbrl_pit import (
    compute_ifrs16_ocf_adjustment,
    extract_pit_fundamentals,
    resolve_single_quarter_flow,
)

__all__ = [
    "EdgarRateLimitedClient",
    "NY_TZ",
    "PITSubsidiaryGraph",
    "SubsidiaryInterval",
    "classify_424b5_prospectus_text",
    "classify_sec_filing_session",
    "compute_ifrs16_ocf_adjustment",
    "extract_efts_subject_cik",
    "extract_ex21_subsidiary_names",
    "extract_ex99_hrefs_from_index_html",
    "extract_pit_fundamentals",
    "is_dilutive_424b5_offering",
    "is_filing_causally_available",
    "normalize_legal_name",
    "normalize_strict_iso_date",
    "parse_sec_timestamp_et",
    "pre_open_utc_anchor",
    "resolve_single_quarter_flow",
    "split_party_clauses",
    "strip_prospectus_html",
    "strip_xslt_doc_prefix",
]
__version__ = "0.1.0"
