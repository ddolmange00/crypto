"""cftc-tff --lake-root <dir> --symbol BTC|ETH [--from YYYY-MM-DD] (I47 B2).

Explicit offline command; no scheduler, raw-download archive or runtime start.
One writer per symbol artifact. Existing rows are never revised on re-fetch.
The lead adds cot_cli to crypto_etl.__main__'s imports/_SUBCOMMAND_MODULES.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from crypto_etl import cot_positioning as cot
from crypto_etl import options
from crypto_etl.cot_release_calendar import validate_day
from crypto_etl.sources import cftc


def read_day_argument(value: str) -> str:
    try:
        validate_day(value)
    except ValueError:
        raise argparse.ArgumentTypeError("--from must be YYYY-MM-DD") from None
    return value


def execute_cftc_tff(args: argparse.Namespace) -> int:
    try:
        lake_root = Path(args.lake_root)
        relative = cot.build_artifact_path(args.symbol)
        existing = options.read_document(lake_root, relative)
        if existing is not None:
            cot.validate_positioning_document(existing, args.symbol)
        rows, excluded, fetched = [], [], 0
        for page in cftc.fetch_tff_pages(args.symbol, from_day=args.from_day):
            # Timestamp only after receiving/decoding this page; no pre-fetch PIT clock.
            first_seen_us = time.time_ns() // 1000
            page_rows, skipped = cot.build_positioning_rows(args.symbol, page, first_seen_us=first_seen_us)
            rows.extend(page_rows)
            excluded.extend(skipped)
            fetched += len(page)
        incoming = cot.build_positioning_document(args.symbol, rows)
        merged, counts = cot.merge_positioning_documents(existing, incoming)
        path, sha = options.write_canonical_json(lake_root / relative, merged)
        report = {
            "artifact": str(path), "sha256": sha, "symbol": args.symbol, "rows": len(merged["rows"]),
            "fetched_rows": fetched, **counts,
            "excluded_as_of": sorted({row["as_of"] for row in excluded if row["as_of"] is not None}),
            "excluded_rows": sorted(excluded, key=lambda row: (str(row["as_of"]), str(row["market_code"]), row["reason"])),
        }
        sys.stdout.write(json.dumps(report, sort_keys=True, ensure_ascii=False) + "\n")
        return 0
    except (cftc.CftcError, ValueError, OSError) as error:
        sys.stderr.write(f"cftc-tff: {error}\n")
        return 2


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("cftc-tff", help="CFTC CME BTC/ETH TFF Futures Only positioning")
    parser.add_argument("--lake-root", required=True)
    parser.add_argument("--symbol", required=True, choices=list(cftc.MARKET_CODES))
    parser.add_argument("--from", dest="from_day", type=read_day_argument, help="inclusive report day YYYY-MM-DD; default full history")
    parser.set_defaults(func=execute_cftc_tff)
