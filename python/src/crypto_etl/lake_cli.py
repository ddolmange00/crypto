"""``crypto_etl lake …``: H1 lake source commands (PLAN I21 C20-01 · C20-02 · C20-06 staging).

- ``inventory --out F``: read-only inventory of ``data/replay/datasets`` (exit 1 on conflicts / manifest mismatches).
- ``plan-download --out F``: public listing → download plan + StorageBudget numbers (exit 1 when a wanted day after the
  first listed daily file has no listed object, 2 when the budget refuses).
- ``download --plan F``: CHECKSUM-verified downloads of a written plan into ``data/lake/_staging/_download/binance_um``.
- ``stage``: one staging job — Binance ``--months all`` (the whole available history of one (symbol, stream), the intended
  use: one job per series, one part per month, since ``crypto-runtime lake ingest`` re-reads a series per job) or
  ``--months A[..B]``; Kraken = the whole 1m member of a symbol.
- ``prune-downloads --manifest M``: delete downloaded zips whose sha256 the lake manifest lists as ingested (DP-9).
- ``context``: context archives (fundingRate · metrics · aggTrades, PLAN I38-a) — :mod:`crypto_etl.lake_context_cli`.

Exit codes: 0 ok · 1 a check found a difference · 2 refused or failed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from crypto_etl import kraken_ohlcvt, lake_context_cli, legacy_export
from crypto_etl.lake_read import STAGING_DIR, LakeReadError, write_json_report
from crypto_etl.lake_staging import StagingError, StagingRefused, create_staging_job, now_us
from crypto_etl.lake_storage import StagingStorageError, validate_staging_storage
from crypto_etl.sources import binance_vision, replay_inventory

_MONTHS = re.compile(r"(\d{4}-(?:0[1-9]|1[0-2]))(?:\.\.(\d{4}-(?:0[1-9]|1[0-2])))?")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _print_json(document: Any) -> None:
    sys.stdout.write(json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _fail(command: str, error: Exception) -> int:
    sys.stderr.write(f"lake {command}: {error}\n")
    return 2


def _last_complete_utc_day() -> str:
    return (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")


def _execute_inventory(args: argparse.Namespace) -> int:
    try:
        document = replay_inventory.build_replay_inventory(args.root, now_us(), verify_sha256=args.verify_sha256)
    except (replay_inventory.InventoryError, OSError) as error:
        return _fail("inventory", error)
    write_json_report(args.out, document)
    _print_json({"out": str(args.out), **document["totals"]})
    return 1 if document["totals"]["conflicts"] or document["totals"]["manifest_mismatches"] else 0


def _execute_plan(args: argparse.Namespace) -> int:
    through = args.through or _last_complete_utc_day()
    if not _DAY.fullmatch(through) or not _DAY.fullmatch(args.gap_from):
        return _fail("plan-download", ValueError("--through / --gap-from must be YYYY-MM-DD"))
    try:
        plan = binance_vision.build_download_plan(args.root, binance_vision.ArchiveClient(), through, full_symbols=tuple(args.full), gap_from=args.gap_from)
        plan["budget"] = validate_staging_storage(args.root, args.root / STAGING_DIR, plan["planned_bytes"], legacy_export.read_available_bytes)
    except (binance_vision.ArchiveError, replay_inventory.InventoryError, StagingStorageError) as error:
        return _fail("plan-download", error)
    write_json_report(args.out, plan)
    counts: dict[str, int] = {}
    for item in plan["objects"]:
        key = f"{item['symbol']}/{item['stream']}/{item['cadence']}"
        counts[key] = counts.get(key, 0) + 1
    reasons: dict[str, int] = {}
    for entry in plan["unavailable_days"]:
        reasons[entry["reason"]] = reasons.get(entry["reason"], 0) + 1
    superseded: dict[str, int] = {}
    for entry in plan["monthly_superseded"]:
        superseded[f"taken_{entry['taken']}"] = superseded.get(f"taken_{entry['taken']}", 0) + 1
    _print_json(
        {
            "out": str(args.out), "objects": len(plan["objects"]), "by_series": counts, "planned_bytes": plan["planned_bytes"],
            "unavailable_days": reasons, "monthly_superseded": superseded, "budget": plan["budget"],
        }
    )
    return 1 if reasons.get("no listed object") else 0


def _execute_download(args: argparse.Namespace) -> int:
    try:
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        budget = validate_staging_storage(args.root, args.root / STAGING_DIR, plan["planned_bytes"], legacy_export.read_available_bytes)
        counts = binance_vision.execute_download_plan(args.root, binance_vision.ArchiveClient(), plan)
    except (OSError, json.JSONDecodeError, KeyError, binance_vision.ArchiveError, StagingStorageError) as error:
        return _fail("download", error)
    _print_json({**counts, "budget": budget, "manifest": str(args.root / binance_vision.DOWNLOAD_MANIFEST)})
    return 0


def _read_month_range(args: argparse.Namespace) -> tuple[str, str]:
    """``--months all`` = every month a local or downloaded source covers; else ``YYYY-MM[..YYYY-MM]``."""
    if args.months == "all":
        months = binance_vision.compute_source_month_range(args.root, args.symbol, args.stream)
        if months is None:
            raise StagingError(f"no local or downloaded source for {args.symbol} {args.stream}")
        return months
    match = _MONTHS.fullmatch(args.months or "")
    if match is None:
        raise StagingError("binance_um needs --months all | YYYY-MM | YYYY-MM..YYYY-MM")
    return match.group(1), match.group(2) or match.group(1)


def _execute_stage(args: argparse.Namespace) -> int:
    try:
        if args.venue == "kraken":
            if args.stream != "bars_1m" or args.months is not None:
                raise StagingError("kraken stages the whole 1m member of a symbol: --stream bars_1m, no --months")
            sources = [kraken_ohlcvt.build_kraken_source(args.root, args.archive, args.symbol)]
        else:
            first, last = _read_month_range(args)
            sources = binance_vision.resolve_binance_sources(args.root, args.symbol, args.stream, first, last)
            if not sources:
                raise StagingError(f"no local or downloaded source covers {args.symbol} {args.stream} {first}..{last}")
        result = create_staging_job(args.root, args.venue, args.symbol, args.stream, sources)
    except StagingRefused as refusal:
        _print_json(refusal.report)
        return 2
    except (StagingError, binance_vision.ArchiveError, replay_inventory.InventoryError, kraken_ohlcvt.KrakenError, LakeReadError) as error:
        return _fail("stage", error)
    job = result.job
    _print_json(
        {
            "job_id": job["job_id"], "job_dir": str(result.job_dir), "reused": result.reused, "sources": len(job["sources"]),
            "files": len(job["files"]), "rows": sum(item["rows"] for item in job["files"]), "bytes": sum(item["bytes"] for item in job["files"]),
            "window": job["window"], "producer": job["producer"], "storage": result.storage, "report": result.report,
        }
    )
    return 0


def _execute_prune(args: argparse.Namespace) -> int:
    try:
        result = binance_vision.prune_downloads(args.root, args.manifest, dry_run=args.dry_run)
    except (binance_vision.ArchiveError, LakeReadError) as error:
        return _fail("prune-downloads", error)
    _print_json({**result, "deleted_count": len(result["deleted"])})
    return 1 if result["sha256_mismatch"] else 0


def register(subparsers: argparse._SubParsersAction) -> None:
    """Adds ``lake inventory|plan-download|download|stage|prune-downloads``."""
    parser = subparsers.add_parser("lake", help="H1 lake sources: inventory, public archive download, staging jobs, prune (PLAN I21)")
    actions = parser.add_subparsers(dest="lake_action", required=True, metavar="ACTION")
    root_help = "repository root (default: current directory)"

    inventory = actions.add_parser("inventory", help="read-only inventory of data/replay/datasets (hash dedupe; exit 1 on conflicts)")
    inventory.add_argument("--out", type=Path, required=True, help="inventory JSON path")
    inventory.add_argument("--verify-sha256", action="store_true", help="also hash every file a dataset manifest lists (slow: ~17 ms per file open on this host)")
    inventory.set_defaults(func=_execute_inventory)

    plan = actions.add_parser("plan-download", help="public listing → download plan + StorageBudget (no object download)")
    plan.add_argument("--out", type=Path, required=True, help="plan JSON path")
    plan.add_argument("--through", help="last UTC day to plan (default: yesterday UTC = last complete day)")
    plan.add_argument("--gap-from", default=binance_vision.GAP_FROM, help=f"first gap day of the partial symbols (default {binance_vision.GAP_FROM})")
    plan.add_argument("--full", nargs="*", default=["BNB"], choices=["BTC", "ETH", "SOL", "XRP", "BNB"], help="symbols planned over their whole listed range (default BNB)")
    plan.set_defaults(func=_execute_plan)

    download = actions.add_parser("download", help="download a written plan (CHECKSUM sha256 verified, sequential)")
    download.add_argument("--plan", type=Path, required=True, help="plan JSON written by plan-download")
    download.set_defaults(func=_execute_download)

    stage = actions.add_parser("stage", help="write one staging job data/lake/_staging/<job_id>/ (Arrow IPC + job.json)")
    stage.add_argument("--venue", required=True, choices=["binance_um", "kraken"])
    stage.add_argument("--symbol", required=True, choices=["BTC", "ETH", "SOL", "XRP", "BNB"])
    stage.add_argument("--stream", default="bars_1m", choices=["bars_1m", "mark_1m"])
    stage.add_argument("--months", help="binance_um: all (whole available history: one job per series, recommended) | YYYY-MM | YYYY-MM..YYYY-MM (UTC, inclusive)")
    stage.add_argument("--archive", type=Path, default=kraken_ohlcvt.ARCHIVE_PATH, help=f"kraken: OHLCVT zip (read-only, default {kraken_ohlcvt.ARCHIVE_PATH.as_posix()})")
    stage.set_defaults(func=_execute_stage)

    prune = actions.add_parser("prune-downloads", help="delete downloaded zips the lake manifest lists as ingested sources (DP-9)")
    prune.add_argument("--manifest", type=Path, required=True, help="lake manifest, e.g. data/lake/_manifests/binance_um.json")
    prune.add_argument("--dry-run", action="store_true", help="list what would be deleted, delete nothing")
    prune.set_defaults(func=_execute_prune)

    for action in (inventory, plan, download, stage, prune):
        action.add_argument("--root", type=Path, default=Path("."), help=root_help)
    lake_context_cli.register(actions, root_help)
