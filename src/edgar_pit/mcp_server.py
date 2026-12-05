"""Zero-dependency JSON-RPC 2.0 stdio MCP server exposing read-only PIT SEC EDGAR verification tools."""

from __future__ import annotations

from datetime import date
import json
import sys
from typing import Any, Dict, List, Mapping, Optional

from edgar_pit.exhibit21 import extract_ex21_subsidiary_names
from edgar_pit.form_424b5 import classify_424b5_prospectus_text
from edgar_pit.timestamps import classify_sec_filing_session, is_filing_causally_available, parse_sec_timestamp_et
from edgar_pit.xbrl_pit import compute_ifrs16_ocf_adjustment

TOOLS_SPEC: List[Dict[str, Any]] = [
    {
        "name": "check_rule13a4_causality",
        "description": "Check whether a candidate SEC filing was publicly visible at or before an anchor filing under Rule 13(a)(4) 17:30/22:00 ET rollover rules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "candidate_acceptance_ts": {"type": "string"},
                "candidate_filing_date": {"type": "string"},
                "anchor_acceptance_ts": {"type": "string"},
                "anchor_filing_date": {"type": "string"},
            },
            "required": ["candidate_filing_date", "anchor_filing_date"],
        },
    },
    {
        "name": "classify_424b5_text",
        "description": "Classify SEC Form 424B5 prospectus supplement HTML/text into PURE_DEBT_NOTE, PURE_SECONDARY_RESALE, DILUTIVE_EQUITY_OR_CONVERT, or NO_EQUITY_SIGNAL.",
        "inputSchema": {
            "type": "object",
            "properties": {"raw_html_or_text": {"type": "string"}},
            "required": ["raw_html_or_text"],
        },
    },
    {
        "name": "extract_exhibit21_subsidiaries",
        "description": "Parse Form 10-K Exhibit 21 HTML (Workiva table-aware) into normalized subsidiary legal names, filtering minority JVs and NPE licensing shells.",
        "inputSchema": {
            "type": "object",
            "properties": {"raw_html": {"type": "string"}},
            "required": ["raw_html"],
        },
    },
    {
        "name": "normalize_ifrs16_ocf",
        "description": "Normalize IAS 7 / IFRS 16 Operating Cash Flow to US-GAAP comparability without double-deducting short-term/variable lease rent.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "raw_ocf": {"type": "number"},
                "lease_principal_financing": {"type": "number"},
                "total_cash_outflow_for_leases": {"type": "number"},
                "interest_paid_financing": {"type": "number"},
                "lease_interest_expense": {"type": "number"},
            },
            "required": ["raw_ocf"],
        },
    },
]


def dispatch_mcp_request(msg: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """Handle one JSON-RPC 2.0 MCP request dict and return the response dict (or None for notifications)."""
    method = str(msg.get("method") or "")
    req_id = msg.get("id")
    params = msg.get("params") if isinstance(msg.get("params"), Mapping) else {}

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "edgar-pit-mcp", "version": "0.1.0"},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SPEC}}
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") if isinstance(params.get("arguments"), Mapping) else {}
        if name == "check_rule13a4_causality":
            avail = is_filing_causally_available(
                candidate_acceptance_ts=args.get("candidate_acceptance_ts"),
                candidate_filing_date=args.get("candidate_filing_date"),
                anchor_acceptance_ts=args.get("anchor_acceptance_ts"),
                anchor_filing_date=args.get("anchor_filing_date"),
            )
            et_dt = parse_sec_timestamp_et(args.get("candidate_acceptance_ts"), args.get("candidate_filing_date"))
            out = {"causally_available": avail, "candidate_session_et": classify_sec_filing_session(et_dt)}
        elif name == "classify_424b5_text":
            out = classify_424b5_prospectus_text(args.get("raw_html_or_text", ""))
        elif name == "extract_exhibit21_subsidiaries":
            out = {"subsidiaries": sorted(extract_ex21_subsidiary_names(args.get("raw_html", "")))}
        elif name == "normalize_ifrs16_ocf":
            out = compute_ifrs16_ocf_adjustment(
                raw_ocf=float(args.get("raw_ocf", 0.0)),
                lease_principal_financing=float(args.get("lease_principal_financing", 0.0)),
                total_cash_outflow_for_leases=float(args.get("total_cash_outflow_for_leases", 0.0)),
                interest_paid_financing=float(args.get("interest_paid_financing", 0.0)),
                lease_interest_expense=float(args.get("lease_interest_expense", 0.0)),
            )
        else:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown tool: {name}"}}
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": json.dumps(out, sort_keys=True)}]},
        }
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unsupported method: {method}"}}


def serve_stdio() -> int:
    """Run the line-delimited JSON-RPC stdio MCP server loop."""
    for raw_line in sys.stdin:
        ln = raw_line.strip()
        if not ln:
            continue
        try:
            msg = json.loads(ln)
        except json.JSONDecodeError:
            continue
        resp = dispatch_mcp_request(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
    return 0
