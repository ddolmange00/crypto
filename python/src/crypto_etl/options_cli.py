"""``crypto_etl options dvol|gamma`` (PLAN I38-e C90-22): builds the lake's options artifacts under
``<lake-root>/options/``.

- ``options dvol --lake-root data/lake --currency BTC --start 2021-04-01 --end 2026-09-28`` → merges into
  ``options/dvol_<currency>.v1.json`` (``crypto_etl.options_fetch.fetch_dvol_history``). Deribit caps rows per
  call; a multi-year backfill needs several invocations with different ``--start``/``--end`` (merged, idempotent).
- ``options gamma --lake-root data/lake --currency BTC`` → appends one snapshot to ``options/gamma_<currency>.v1.json``
  (``crypto_etl.options_fetch.fetch_gamma_snapshot``); forward-only (module docs of :mod:`crypto_etl.options`).

No raw download is kept: responses are parsed in memory and only the artifact is written. Exit codes: 0 ok,
2 refused or failed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

from crypto_etl import options, options_fetch
from crypto_etl.sources import deribit


def _print(document: Any) -> None:
    sys.stdout.write(json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _parse_day(value: str) -> int:
    return int(dt.datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp() * 1000)


def _artifact_name(kind: str, currency: str) -> str:
    return f"{kind}_{currency.lower()}.v1.json"


def run_dvol(args: argparse.Namespace) -> int:
    start_ms = _parse_day(args.start)
    now_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    end_ms = min(_parse_day(args.end), now_ms)
    try:
        rows = options_fetch.fetch_dvol_history(args.currency, start_ms, end_ms, resolution=args.resolution)
    except deribit.DeribitError as error:
        sys.stderr.write(f"options dvol: {error}\n")
        return 2
    # keep closed candles only: a still-forming candle (open + resolution > now) carries a mid-bar close that a later
    # run would overwrite, so the lake would hold two different values for one `at_us` over time
    rows = [r for r in rows if int(r[0]) + args.resolution * 1000 <= now_ms]
    incoming = options.build_dvol_document(args.currency, rows)
    name = _artifact_name("dvol", args.currency)
    existing = options.read_document(Path(args.lake_root), Path("options") / name)
    merged = options.merge_dvol_documents(existing, incoming)
    path, sha = options.write_canonical_json(Path(args.lake_root) / "options" / name, merged)
    _print({"artifact": str(path), "sha256": sha, "currency": args.currency.upper(), "rows": len(merged["rows"]),
            "fetched_rows": len(rows)})
    return 0


def run_gamma(args: argparse.Namespace) -> int:
    try:
        snapshot_at_us, profile = options_fetch.fetch_gamma_snapshot(args.currency)
    except (deribit.DeribitError, options_fetch.OptionsFetchError) as error:
        sys.stderr.write(f"options gamma: {error}\n")
        return 2
    if profile is None:
        sys.stderr.write("options gamma: no usable option with positive OI and positive tenor\n")
        return 2
    row = options.build_gamma_snapshot_row(snapshot_at_us, profile)
    name = _artifact_name("gamma", args.currency)
    existing = options.read_document(Path(args.lake_root), Path("options") / name)
    merged = options.append_gamma_snapshot(existing, args.currency, row)
    path, sha = options.write_canonical_json(Path(args.lake_root) / "options" / name, merged)
    _print({"artifact": str(path), "sha256": sha, "currency": args.currency.upper(),
            "snapshot_at_us": snapshot_at_us, "instrument_count": profile.instrument_count,
            "gex_total": profile.gex_total, "gamma_flip_level": profile.gamma_flip_level,
            "max_pain": profile.max_pain, "call_wall": profile.call_wall, "put_wall": profile.put_wall,
            "rows_in_artifact": len(merged["rows"])})
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("options", help="Deribit DVOL and dealer-gamma (GEX) artifacts (PLAN I38-e)")
    commands = parser.add_subparsers(dest="options_command", required=True, metavar="OPTIONS_COMMAND")
    dvol = commands.add_parser("dvol", help="DVOL OHLC history -> options/dvol_<currency>.v1.json")
    dvol.add_argument("--lake-root", required=True)
    dvol.add_argument("--currency", required=True, choices=list(options_fetch.CURRENCIES))
    dvol.add_argument("--start", required=True, help="UTC day, YYYY-MM-DD")
    dvol.add_argument("--end", required=True, help="UTC day, YYYY-MM-DD")
    dvol.add_argument("--resolution", type=int, default=3600, help="seconds (Deribit resolution)")
    dvol.set_defaults(func=run_dvol)
    gamma = commands.add_parser("gamma", help="one option-chain GEX snapshot -> options/gamma_<currency>.v1.json")
    gamma.add_argument("--lake-root", required=True)
    gamma.add_argument("--currency", required=True, choices=list(options_fetch.CURRENCIES))
    gamma.set_defaults(func=run_gamma)
