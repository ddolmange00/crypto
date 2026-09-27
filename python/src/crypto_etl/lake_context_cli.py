"""``crypto_etl lake context``: context archives (PLAN I38-a) — plan, download and stage one (symbol, stream) window.

``--stream funding_1m|positioning_1m|trades_1m --symbol S --from YYYY-MM-DD --through YYYY-MM-DD --out plan.json``
writes the plan (listing only); ``--download`` fetches it (CHECKSUM verified, sequential, StorageBudget first);
``--stage`` writes the staging job(s): trades_1m one per calendar month (an aggTrades month is GB of CSV; a job
stays inside the zone Z7 staging cap), the small streams one job for the whole plan. Ingest is ``crypto-runtime lake ingest --job <dir>``; raw zips are removed afterwards with
``crypto_etl lake prune-downloads`` (DP-9). Exit codes: 0 ok · 1 some planned day has no object · 2 refused or failed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from crypto_etl import legacy_export
from crypto_etl.lake_read import STAGING_DIR, LakeReadError, write_json_report
from crypto_etl.lake_staging import StagingError, StagingRefused, create_staging_job
from crypto_etl.lake_storage import StagingStorageError, validate_staging_storage
from crypto_etl.sources import binance_context, binance_vision

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _print_json(document: Any) -> None:
    sys.stdout.write(json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _stage_months(root: Path, plan: dict[str, Any]) -> list[dict[str, Any]]:
    months: dict[str, list[dict[str, Any]]] = {}
    for item in plan["objects"]:
        months.setdefault(item["period"][:7] if plan["stream"] == "trades_1m" else "all", []).append(item)
    results = []
    for month, items in sorted(months.items()):
        sources = binance_context.resolve_context_sources(root, {**plan, "objects": items})
        result = create_staging_job(root, "binance_um", plan["symbol"], plan["stream"], sources)
        job = result.job
        results.append(
            {
                "month": month, "job_dir": str(result.job_dir), "reused": result.reused, "sources": len(job["sources"]),
                "rows": sum(item["rows"] for item in job["files"]), "bytes": sum(item["bytes"] for item in job["files"]),
                "window": job["window"], "report": result.report,
            }
        )
    return results


def _execute_context(args: argparse.Namespace) -> int:
    if not _DAY.fullmatch(args.first) or not _DAY.fullmatch(args.through) or args.first > args.through:
        sys.stderr.write("lake context: --from / --through must be YYYY-MM-DD with from <= through\n")
        return 2
    try:
        client = binance_vision.ArchiveClient()
        plan = binance_context.build_context_plan(client, args.symbol, args.stream, args.first, args.through)
        plan["budget"] = validate_staging_storage(args.root, args.root / STAGING_DIR, plan["planned_bytes"], legacy_export.read_available_bytes)
        write_json_report(args.out, plan)
        summary: dict[str, Any] = {"out": str(args.out), "objects": len(plan["objects"]), "planned_bytes": plan["planned_bytes"], "unavailable_days": len(plan["unavailable_days"])}
        if args.download:
            summary["download"] = binance_vision.execute_download_plan(args.root, client, plan)
        if args.stage:
            summary["jobs"] = _stage_months(args.root, plan)
    except StagingRefused as refusal:
        _print_json(refusal.report)
        return 2
    except (binance_vision.ArchiveError, StagingError, StagingStorageError, LakeReadError, OSError) as error:
        sys.stderr.write(f"lake context: {error}\n")
        return 2
    _print_json(summary)
    return 1 if plan["unavailable_days"] else 0


def register(actions: argparse._SubParsersAction, root_help: str) -> None:
    """Adds ``lake context`` to the ``lake`` actions."""
    context = actions.add_parser("context", help="context archives (fundingRate · metrics · aggTrades): plan, download, stage (PLAN I38-a)")
    context.add_argument("--stream", required=True, choices=sorted(binance_context.CONTEXT_STREAMS))
    context.add_argument("--symbol", required=True, choices=["BTC", "ETH", "SOL", "XRP", "BNB"])
    context.add_argument("--from", dest="first", required=True, help="first UTC day (YYYY-MM-DD)")
    context.add_argument("--through", required=True, help="last UTC day (YYYY-MM-DD, inclusive)")
    context.add_argument("--out", type=Path, required=True, help="plan JSON path")
    context.add_argument("--download", action="store_true", help="download the planned objects (CHECKSUM verified)")
    context.add_argument("--stage", action="store_true", help="write the staging job(s): trades_1m one per month, other streams one")
    context.add_argument("--root", type=Path, default=Path("."), help=root_help)
    context.set_defaults(func=_execute_context)
