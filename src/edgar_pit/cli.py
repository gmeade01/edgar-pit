"""Command-line interface for `edgar-pit`."""

from __future__ import annotations

import argparse
import json
import pathlib
from typing import Optional, Sequence

from edgar_pit.exhibit21 import extract_ex21_subsidiary_names
from edgar_pit.form_424b5 import classify_424b5_prospectus_text
from edgar_pit.mcp_server import serve_stdio
from edgar_pit.timestamps import classify_sec_filing_session, is_filing_causally_available, parse_sec_timestamp_et


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="edgar-pit",
        description="Zero-lookahead point-in-time SEC EDGAR & XBRL verification toolkit.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_roll = sub.add_parser("check-rollover", help="Evaluate Rule 13(a)(4) causal availability between two filings.")
    p_roll.add_argument("--cand-ts", default="")
    p_roll.add_argument("--cand-date", required=True)
    p_roll.add_argument("--anchor-ts", default="")
    p_roll.add_argument("--anchor-date", required=True)

    p_424 = sub.add_parser("classify-424b5", help="Classify a local Form 424B5 HTML/text file.")
    p_424.add_argument("file", type=pathlib.Path)

    p_ex21 = sub.add_parser("parse-ex21", help="Extract normalized subsidiary names from a Form 10-K Exhibit 21 HTML file.")
    p_ex21.add_argument("file", type=pathlib.Path)

    sub.add_parser("mcp", help="Run the zero-dependency JSON-RPC 2.0 stdio MCP server.")

    args = parser.parse_args(argv)

    if args.command == "check-rollover":
        avail = is_filing_causally_available(
            candidate_acceptance_ts=args.cand_ts,
            candidate_filing_date=args.cand_date,
            anchor_acceptance_ts=args.anchor_ts,
            anchor_filing_date=args.anchor_date,
        )
        et = parse_sec_timestamp_et(args.cand_ts, args.cand_date)
        print(json.dumps({"causally_available": avail, "candidate_session_et": classify_sec_filing_session(et)}, indent=2))
        return 0

    if args.command == "classify-424b5":
        res = classify_424b5_prospectus_text(args.file.read_text(encoding="utf-8", errors="replace"))
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "parse-ex21":
        subs = sorted(extract_ex21_subsidiary_names(args.file.read_text(encoding="utf-8", errors="replace")))
        print(json.dumps({"count": len(subs), "subsidiaries": subs}, indent=2))
        return 0

    if args.command == "mcp":
        return serve_stdio()

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
