"""Offline PIT regression test suite covering all 6 SEC EDGAR & XBRL traps plus MCP server dispatch."""

from __future__ import annotations

from datetime import date
import json

from edgar_pit import (
    PITSubsidiaryGraph,
    classify_424b5_prospectus_text,
    compute_ifrs16_ocf_adjustment,
    extract_efts_subject_cik,
    extract_ex21_subsidiary_names,
    extract_ex99_hrefs_from_index_html,
    extract_pit_fundamentals,
    is_filing_causally_available,
    parse_sec_timestamp_et,
    resolve_single_quarter_flow,
)
from edgar_pit.mcp_server import dispatch_mcp_request


def test_rule13a4_rollover_causality() -> None:
    # Friday 18:00 ET 8-K rolls filingDate to Monday, but WAS publicly visible before Friday 19:30 ET Form 4
    assert (
        is_filing_causally_available(
            candidate_acceptance_ts="2026-11-13T23:00:00.000Z",  # 18:00 ET Fri
            candidate_filing_date="2026-11-16",  # Rolled Monday
            anchor_acceptance_ts="2026-11-14T00:30:00.000Z",  # 19:30 ET Fri
            anchor_filing_date="2026-11-13",
        )
        is True
    )
    # Conversely, Monday 10:00 ET date-only filing is NOT visible on Friday 18:00 ET (blocks 3-day weekend lookahead!)
    assert (
        is_filing_causally_available(
            candidate_acceptance_ts=None,
            candidate_filing_date="2026-11-16",
            anchor_acceptance_ts="2026-11-13T23:00:00.000Z",
            anchor_filing_date="2026-11-16",
        )
        is False
    )
    sgml = parse_sec_timestamp_et("20261021073613")
    assert sgml is not None and sgml.hour == 7 and sgml.minute == 36


def test_exhibit21_workiva_parser_and_pit_spinoff_veto() -> None:
    workiva_html = """
    <table>
      <tr><td><div><span>Name of Subsidiary</span></div></td><td><div>Jurisdiction</div></td></tr>
      <tr><td><div><span>VMware</span> <span>LLC</span></div></td><td><div>Delaware</div></td></tr>
      <tr><td><div><span>Mobileye Global Inc.</span></div></td><td><div>Delaware</div></td></tr>
      <tr><td><div><span>Minority Joint Venture Corp. (49% owned)</span></div></td><td><div>Nevada</div></td></tr>
      <tr><td><div><span>Alpha Patent Holdings LLC</span></div></td><td><div>Texas</div></td></tr>
    </table>
    """
    subs = extract_ex21_subsidiary_names(workiva_html)
    assert "vmware llc" in subs
    assert "mobileye global inc" in subs
    assert all("minority" not in s for s in subs)
    assert all("patent holdings" not in s for s in subs)

    g = PITSubsidiaryGraph()
    g.add_exhibit21_snapshot(
        parent_cik="0001730168",
        parent_ticker="AVGO",
        filing_effective_date=date(2023, 12, 14),
        subsidiary_names=subs,
    )
    g.register_public_issuer("Mobileye Global Inc.", "MBLY", active_from=date(2022, 10, 26))

    # Zero backward M&A lookahead before 2023-12-14
    assert g.resolve_parent("VMware LLC", as_of=date(2023, 10, 1)) is None
    assert g.resolve_parent("VMware LLC", as_of=date(2024, 3, 1)).parent_ticker == "AVGO"
    # Active separately traded public carve-out is vetoed from parent attribution
    assert g.resolve_parent("Mobileye Global Inc.", as_of=date(2024, 3, 1)) is None


def test_form_424b5_debt_secondary_and_dilution_classification() -> None:
    bond_html = (
        "<style>.x{color:red}</style><p>PROSPECTUS SUPPLEMENT: $750,000,000 5.40% Senior Notes due 2034. "
        "The notes are not convertible into shares of our common stock. "
        + ("Standard indenture covenant text. " * 60)
        + " BASE PROSPECTUS: Common Stock, Preferred Stock, Debt Securities, Warrants.</p>"
    )
    res_bond = classify_424b5_prospectus_text(bond_html)
    assert res_bond["offering_kind"] == "PURE_DEBT_NOTE"
    assert res_bond["is_dilutive_equity"] is False

    secondary_html = (
        "<p>Selling Stockholders are offering 5,000,000 shares of Class A Common Stock. "
        "We will not receive any of the proceeds from the sale of shares by the selling stockholders.</p>"
    )
    res_sec = classify_424b5_prospectus_text(secondary_html)
    assert res_sec["offering_kind"] == "PURE_SECONDARY_RESALE"
    assert res_sec["is_dilutive_equity"] is False

    atm_html = (
        "<p>PROSPECTUS SUPPLEMENT: Up to $150,000,000 of Class A Subordinate Voting Shares "
        "pursuant to an At-The-Market Equity Distribution Agreement.</p>"
    )
    res_atm = classify_424b5_prospectus_text(atm_html)
    assert res_atm["offering_kind"] == "DILUTIVE_EQUITY_OR_CONVERT"
    assert res_atm["is_dilutive_equity"] is True


def test_xbrl_ytd_decumulation_split_safe_mcap_and_ifrs16() -> None:
    # Q2 6m YTD = $100M, Q1 3m = $60M -> standalone Q2 = $40M; LongTermDebtNoncurrent=0 must not shadow SeniorNotes=$2B
    # Split-adjusted price is 10x lower due to future 10:1 split -> EntityPublicFloat restores true $10B market cap
    companyfacts = {
        "facts": {
            "dei": {
                "EntityCommonStockSharesOutstanding": {
                    "units": {"shares": [{"end": "2024-06-30", "filed": "2024-08-01", "val": 100_000_000, "form": "10-Q"}]}
                },
                "EntityPublicFloat": {
                    "units": {"USD": [{"end": "2024-06-30", "filed": "2024-08-01", "val": 10_000_000_000.0, "form": "10-K"}]}
                },
            },
            "us-gaap": {
                "NetCashProvidedByUsedInOperatingActivities": {
                    "units": {
                        "USD": [
                            {"start": "2024-01-01", "end": "2024-03-31", "filed": "2024-05-01", "val": 60_000_000.0, "form": "10-Q"},
                            {"start": "2024-01-01", "end": "2024-06-30", "filed": "2024-08-01", "val": 100_000_000.0, "form": "10-Q"},
                            # Future Q3 filing must be invisible as of 2024-08-15
                            {"start": "2024-01-01", "end": "2024-09-30", "filed": "2024-11-01", "val": 999_000_000.0, "form": "10-Q"},
                        ]
                    }
                },
                "LongTermDebtNoncurrent": {
                    "units": {"USD": [{"end": "2024-06-30", "filed": "2024-08-01", "val": 0.0, "form": "10-Q"}]}
                },
                "SeniorNotes": {
                    "units": {"USD": [{"end": "2024-06-30", "filed": "2024-08-01", "val": 2_000_000_000.0, "form": "10-Q"}]}
                },
            },
        }
    }
    res = extract_pit_fundamentals(
        companyfacts,
        ref_date=date(2024, 8, 15),
        price_adj_ref=11.0,  # 10:1 post-split adjusted price (raw price was $110)
        close_lookup_fn=lambda d: 10.0,  # 10:1 post-split adjusted price on float date (raw was $100)
    )
    assert res is not None
    assert res["quarterly_ocf_usd"] == 40_000_000.0
    assert res["ocf_was_decumulated"] is True
    assert res["total_debt_usd"] == 2_000_000_000.0
    assert res["split_distortion_corrected"] is True
    assert res["market_cap_usd"] == 11_000_000_000.0

    # IFRS 16 adjustment must not double-deduct CashOutflowForLeases when lease_principal_financing is present
    ifrs = compute_ifrs16_ocf_adjustment(
        raw_ocf=100.0,
        lease_principal_financing=25.0,
        total_cash_outflow_for_leases=40.0,
        interest_paid_financing=5.0,
    )
    assert ifrs["gaap_comparable_ocf"] == 70.0


def test_efts_subject_cik_ex99_and_mcp_server() -> None:
    hit = {"_source": {"form": "SCHEDULE 13G", "ciks": ["0001045810", "0001364742"], "adsh": "0001364742-26-000111"}}
    assert extract_efts_subject_cik(hit) == "0001045810"

    idx_html = (
        '<table><tr><td>2</td><td>Press Release</td>'
        '<td><a href="/ix?doc=/Archives/edgar/data/1234/0001/doc2.htm">doc2.htm</a></td>'
        '<td>EX-99.1</td></tr></table>'
    )
    assert extract_ex99_hrefs_from_index_html(idx_html) == ["/Archives/edgar/data/1234/0001/doc2.htm"]

    init_resp = dispatch_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init_resp["result"]["serverInfo"]["name"] == "edgar-pit-mcp"

    call_resp = dispatch_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "classify_424b5_text",
                "arguments": {"raw_html_or_text": "Prospectus Supplement: $500,000,000 5.00% Senior Notes due 2032."},
            },
        }
    )
    payload = json.loads(call_resp["result"]["content"][0]["text"])
    assert payload["offering_kind"] == "PURE_DEBT_NOTE"
