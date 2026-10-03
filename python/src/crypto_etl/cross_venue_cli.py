"""``crypto_etl cross-venue oi-funding|oi-aggregate|premium``: builds the lake's multi-venue artifacts
under ``<lake-root>/cross_venue/``.

- ``cross-venue oi-funding --lake-root data/lake --symbol BTC [--start ... --end ...]`` → merges Bybit (+ OKX's
  current snapshot) into ``cross_venue/oi_funding_<symbol>.v2.json`` (v1 is never opened or modified).
- ``cross-venue oi-aggregate --lake-root data/lake --symbol BTC`` → hourly single-side coin OI and
  OI-weighted hourly settled funding from v2 + Binance lake, no network.
- ``cross-venue premium --lake-root data/lake --symbol BTC`` → appends one current Coinbase-vs-Binance premium row
  to ``cross_venue/premium_<symbol>.v1.json``; refuses (exit 2) for BNB (no Coinbase spot listing, module docs of
  :mod:`crypto_etl.sources.coinbase`).

No raw download is kept. Exit codes: 0 ok, 2 refused or failed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

from crypto_etl import cross_venue, cross_venue_fetch, oi_aggregate, options
from crypto_etl.holdout import HoldoutError
from crypto_etl.lake_read import LakeReadError
from crypto_etl.sources import binance_public, bybit, coinbase, okx


def _print(document: Any) -> None:
    sys.stdout.write(json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _parse_day(value: str | None) -> int | None:
    if value is None:
        return None
    return int(dt.datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp() * 1000)


def _artifact_name(kind: str, symbol: str, version: int = 1) -> str:
    return f"{kind}_{symbol.lower()}.v{version}.json"


def run_oi_funding(args: argparse.Namespace) -> int:
    start_ms, end_ms = _parse_day(args.start), _parse_day(args.end)
    try:
        bybit_oi, bybit_funding = cross_venue_fetch.fetch_bybit_oi_funding(
            args.symbol, interval=args.interval, start_ms=start_ms, end_ms=end_ms, schema_version=2,
        )
        okx_oi, okx_funding = cross_venue_fetch.fetch_okx_oi_funding(args.symbol, schema_version=2)
    except (bybit.BybitError, okx.OkxError, ValueError) as error:
        sys.stderr.write(f"cross-venue oi-funding: {error}\n")
        return 2
    rows = bybit_oi + bybit_funding + okx_funding + ([okx_oi] if okx_oi else [])
    try:
        incoming = cross_venue.build_oi_funding_document_v2(rows)
        name = _artifact_name("oi_funding", args.symbol, 2)
        existing = options.read_document(Path(args.lake_root), Path("cross_venue") / name)
        merged, changed = cross_venue.merge_oi_funding_documents_v2(existing, incoming)
        path, sha = options.write_canonical_json(Path(args.lake_root) / "cross_venue" / name, merged)
    except (OSError, ValueError, KeyError) as error:
        sys.stderr.write(f"cross-venue oi-funding: {error}\n")
        return 2
    _print({"artifact": str(path), "sha256": sha, "symbol": args.symbol.upper(), "rows": len(merged["rows"]),
            "fetched_rows": len(rows), "changed_rows": changed, "okx_oi_present": okx_oi is not None})
    return 0


def build_oi_aggregate_artifact(args: argparse.Namespace) -> int:
    lake_root = Path(args.lake_root)
    try:
        rows = oi_aggregate.read_oi_aggregate_sources(lake_root, args.symbol)
        venues = tuple(getattr(args, "venues", None) or oi_aggregate.SIDE_VERIFIED_VENUES)
        incoming = oi_aggregate.build_oi_aggregate_document(args.symbol, rows, venues_expected=venues)
        relative = Path("cross_venue") / _artifact_name("oi_aggregate", args.symbol)
        existing = options.read_document(lake_root, relative)
        merged, changed = oi_aggregate.merge_oi_aggregate_documents(existing, incoming)
        path, sha = options.write_canonical_json(lake_root / relative, merged)
    except (OSError, ValueError, KeyError, LakeReadError, HoldoutError) as error:
        sys.stderr.write(f"cross-venue oi-aggregate: {error}\n")
        return 2
    _print({"artifact": str(path), "sha256": sha, "symbol": args.symbol,
            "rows": len(merged["rows"]), "changed_rows": changed,
            "complete_rows": sum(row["complete"] for row in merged["rows"])})
    return 0


def run_candles(args: argparse.Namespace) -> int:
    rows = cross_venue_fetch.fetch_candles(
        args.symbol, granularity=args.granularity, start_iso=args.start, end_iso=args.end
    )
    if not rows and args.symbol.upper() == "BNB":
        sys.stderr.write("cross-venue candles: BNB: no Coinbase spot listing (module docs)\n")
        return 2
    incoming = cross_venue.build_candle_document(rows)
    name = _artifact_name("candles", args.symbol)
    existing = options.read_document(Path(args.lake_root), Path("cross_venue") / name)
    merged = cross_venue.merge_candle_documents(existing, incoming)
    path, sha = options.write_canonical_json(Path(args.lake_root) / "cross_venue" / name, merged)
    _print({"artifact": str(path), "sha256": sha, "symbol": args.symbol.upper(), "rows": len(merged["rows"]),
            "fetched_rows": len(rows)})
    return 0


def run_premium(args: argparse.Namespace) -> int:
    try:
        row = cross_venue_fetch.fetch_premium(args.symbol)
    except (coinbase.CoinbaseError, binance_public.BinancePublicError) as error:
        sys.stderr.write(f"cross-venue premium: {error}\n")
        return 2
    if row is None:
        sys.stderr.write(f"cross-venue premium: {args.symbol}: no Coinbase spot listing (module docs)\n")
        return 2
    name = _artifact_name("premium", args.symbol)
    existing = options.read_document(Path(args.lake_root), Path("cross_venue") / name)
    merged = cross_venue.append_premium_row(existing, row)
    path, sha = options.write_canonical_json(Path(args.lake_root) / "cross_venue" / name, merged)
    _print({"artifact": str(path), "sha256": sha, "symbol": args.symbol.upper(), **row, "rows_in_artifact": len(merged["rows"])})
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("cross-venue", help="Bybit/OKX OI+funding and Coinbase premium artifacts (PLAN I38-e)")
    commands = parser.add_subparsers(dest="cross_venue_command", required=True, metavar="CROSS_VENUE_COMMAND")
    oi_funding = commands.add_parser("oi-funding", help="Bybit+OKX OI/funding -> cross_venue/oi_funding_<symbol>.v2.json")
    oi_funding.add_argument("--lake-root", required=True)
    oi_funding.add_argument("--symbol", required=True, choices=list(cross_venue_fetch.CORE_SYMBOLS))
    oi_funding.add_argument("--start", help="UTC day, YYYY-MM-DD (Bybit backfill window start)")
    oi_funding.add_argument("--end", help="UTC day, YYYY-MM-DD (Bybit backfill window end)")
    oi_funding.add_argument("--interval", default="1h", choices=["5min", "15min", "30min", "1h", "4h", "1d"])
    oi_funding.set_defaults(func=run_oi_funding)
    aggregate = commands.add_parser("oi-aggregate", help="Hourly single-side coin OI and weighted settled funding (offline)")
    aggregate.add_argument("--lake-root", required=True)
    aggregate.add_argument("--symbol", required=True, choices=list(cross_venue_fetch.CORE_SYMBOLS))
    aggregate.add_argument(
        "--venues", nargs="+", choices=list(oi_aggregate.EXPECTED_VENUES), default=list(oi_aggregate.SIDE_VERIFIED_VENUES),
        help="venues summed and required for complete=true (default: side-verified binance bybit; OKX after its oiCcy side is verified)",
    )
    aggregate.set_defaults(func=build_oi_aggregate_artifact)
    premium = commands.add_parser("premium", help="Coinbase vs Binance premium -> cross_venue/premium_<symbol>.v1.json")
    premium.add_argument("--lake-root", required=True)
    premium.add_argument("--symbol", required=True, choices=list(cross_venue_fetch.CORE_SYMBOLS))
    premium.set_defaults(func=run_premium)
    candles = commands.add_parser("candles", help="Coinbase spot candles -> cross_venue/candles_<symbol>.v1.json (backfillable, PLAN I38-e 남은 위험 7)")
    candles.add_argument("--lake-root", required=True)
    candles.add_argument("--symbol", required=True, choices=list(cross_venue_fetch.CORE_SYMBOLS))
    candles.add_argument("--start", help="ISO 8601 instant (Coinbase candles cursor start)")
    candles.add_argument("--end", help="ISO 8601 instant (Coinbase candles cursor end)")
    candles.add_argument("--granularity", type=int, default=86400, choices=[60, 300, 900, 3600, 21600, 86400])
    candles.set_defaults(func=run_candles)
