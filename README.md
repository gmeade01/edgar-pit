# edgar-pit

[![CI](https://github.com/gmeade01/edgar-pit/actions/workflows/ci.yml/badge.svg)](https://github.com/gmeade01/edgar-pit/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Zero Core Dependencies](https://img.shields.io/badge/core%20dependencies-0-brightgreen.svg)](pyproject.toml)

**Zero-lookahead point-in-time SEC EDGAR & XBRL data-hygiene toolkit (with a built-in zero-dependency MCP server).**

Downloaders like `edgartools` and `sec-parser` make fetching SEC filings easy — but financial backtests and AI research agents still fail silently on six subtle EDGAR accounting and timestamp traps. `edgar-pit` packages deterministic, zero-lookahead guardrails for all six.

---

## The 6 Silent SEC Traps `edgar-pit` Eliminates

| # | Silent SEC Trap | How It Corrupts Backtests & AI Agents | How `edgar-pit` Solves It |
| :--- | :--- | :--- | :--- |
| **1** | **Rule 13(a)(4) `17:30 ET` vs. `22:00 ET` Rollover** | `8-K`/`S-3`/`424B5` accepted after `17:30 ET` roll `filingDate` to `D+1` (or Monday), while `Form 4`/`144` stay on `D` until `22:00 ET` — causing missed same-evening dilutions and 3-day weekend lookahead | `is_filing_causally_available()` compares timezone-aware `America/New_York` `acceptanceDateTime` instants directly without short-circuiting on `filingDate` |
| **2** | **Static `Exhibit 21` Subsidiary Maps** | Static maps leak post-M&A ownership backward in time (`VMware -> AVGO` pre-2023) and misattribute active spin-offs (`Mobileye`) to former parents | `extract_ex21_subsidiary_names()` (Workiva `<td><div>`-aware) + `PITSubsidiaryGraph` half-open `[valid_from, valid_until)` intervals with active-issuer veto |
| **3** | **Form `424B5` Senior-Bond False Dilution (~29% FP)** | Appended universal `Form S-3` base shelf covers mention `"common stock"`, tricking naive scanners into flagging investment-grade corporate bonds as equity dilution | `classify_424b5_prospectus_text()` separates `PURE_DEBT_NOTE`, `PURE_SECONDARY_RESALE`, and genuine `DILUTIVE_EQUITY_OR_CONVERT` (including Canadian MJDS voting shares & ELOCs) |
| **4** | **Split-Adjusted Price × Unadjusted PIT Shares** | Multiplying unadjusted PIT shares by a `40:1` split-adjusted price panel shrinks historical market caps by `40x` (and inflates reverse splits `20x`) | `extract_pit_fundamentals()` cross-checks against split-invariant `EntityPublicFloat(t_fl) * (P_adj(t_ref) / P_adj(t_fl))` |
| **5** | **US-GAAP YTD Cash Flows & IFRS 16 Lease Mirage** | `10-Q` cash-flow statements report 6m/9m YTD cumulative flows, while `IFRS 16 / IAS 7` moves lease principal into Financing — artificially inflating raw OCF | `resolve_single_quarter_flow()` de-cumulates Q2/Q3 YTD windows; `compute_ifrs16_ocf_adjustment()` normalizes IFRS OCF without double-deducting lease rent |
| **6** | **EFTS Multi-CIK & Generic `EX-99` Filenames** | Iterating `hit["ciks"]` misattributes `13G`/`13D` filings to public asset managers; generic `doc2.htm` press releases evade filename regexes | `extract_efts_subject_cik()` isolates `ciks[0]` strictly; `extract_ex99_hrefs_from_index_html()` parses `-index.htm` table rows + strips `/ix?doc=` |

---

## Architecture

```mermaid
flowchart LR
    EDGAR["SEC EDGAR (submissions / companyfacts / EFTS / EX-21 / 424B5)"] --> C["EdgarRateLimitedClient (<= 8 req/s, SSRF-pinned)"]
    C --> T["timestamps.py (Rule 13a-4 ET Causality)"]
    C --> E["exhibit21.py (PIT Subsidiary Graph)"]
    C --> F["form_424b5.py (Debt vs. Dilution Classifier)"]
    C --> X["xbrl_pit.py (YTD De-Cumulator + IFRS 16 + Split-Safe MCap)"]
    T & E & F & X --> MCP["CLI & Zero-Dep stdio MCP Server (edgar-pit mcp)"]
```

---

## 60-Second Quickstart

```bash
pip install edgar-pit
```

```python
from datetime import date
from edgar_pit import (
    PITSubsidiaryGraph,
    classify_424b5_prospectus_text,
    compute_ifrs16_ocf_adjustment,
    is_filing_causally_available,
)

# 1. Rule 13(a)(4): Friday 18:00 ET 8-K (filingDate rolled to Monday) vs Friday 19:30 ET Form 4
assert is_filing_causally_available(
    candidate_acceptance_ts="2026-11-13T23:00:00.000Z",  # 18:00 ET Friday
    candidate_filing_date="2026-11-16",                  # Rolled to Monday!
    anchor_acceptance_ts="2026-11-14T00:30:00.000Z",     # 19:30 ET Friday
    anchor_filing_date="2026-11-13",                     # Same-day Form 4
) is True

# 2. Form 424B5 debt-vs-dilution classification
res = classify_424b5_prospectus_text("Prospectus Supplement ... $500,000,000 5.25% Senior Notes due 2034 ... Base Prospectus: Common Stock, Debt Securities")
assert res["offering_kind"] == "PURE_DEBT_NOTE" and res["is_dilutive_equity"] is False

# 3. Point-in-time Exhibit 21 subsidiary graph (blocks backward M&A lookahead)
g = PITSubsidiaryGraph()
g.add_exhibit21_snapshot(
    parent_cik="0001730168",
    parent_ticker="AVGO",
    filing_effective_date=date(2023, 12, 14),
    subsidiary_names=["VMware LLC"],
)
assert g.resolve_parent("VMware LLC", as_of=date(2023, 10, 1)) is None
assert g.resolve_parent("VMware LLC", as_of=date(2024, 2, 1)).parent_ticker == "AVGO"

# 4. IFRS 16 / IAS 7 operating cash flow normalization
adj = compute_ifrs16_ocf_adjustment(raw_ocf=120_000_000, lease_principal_financing=35_000_000, interest_paid_financing=10_000_000)
assert adj["gaap_comparable_ocf"] == 75_000_000.0
```

---

## Built-In MCP Server (Claude Desktop / Cursor / Antigravity)

Run `edgar-pit mcp` over stdio to give AI research agents deterministic SEC PIT verification tools with zero extra dependencies:

```json
{
  "mcpServers": {
    "edgar-pit": {
      "command": "edgar-pit",
      "args": ["mcp"]
    }
  }
}
```

Exposed tools: `check_rule13a4_causality`, `classify_424b5_text`, `extract_exhibit21_subsidiaries`, `normalize_ifrs16_ocf`.

## License

MIT — see [LICENSE](LICENSE).

---

*Extracted from open data-hygiene tooling at [Starling Quantitative](https://starlingquant.com).*
