#!/usr/bin/env python3
"""One-time prune of the Layer-0 dead-scenario backlog in ``runtime.sqlite3``.

The scenario store accumulates rows without bound: single-leg setups store the year-9999
no-clock-expiry sentinel (so the clock reaper never sweeps them) and a leg that emitted its intent /
expired / invalidated freezes non-watchable while its ``scenarios`` row stays ``status='active'``
forever. The wired reaper (``SqliteScenarioStore.reap_dead_scenarios``, run every calibration tick)
removes these going forward AND clears the backlog on the next bot run — this script is the explicit
one-time sweep for the deploy-restart window, and the ONLY way to also ``VACUUM`` back the disk the
backlog occupied (a live DB keeps its high-water mark; freed pages are reused, not returned).

It reuses the SAME predicate the live reaper uses and the SAME protect-set the manage/watch lanes use
(``effect_store.open_position_scenario_ids()``) — one SSOT, no divergent logic.

Usage:
  # DRY-RUN (default) — snapshots the live DB read-only and reports what WOULD be reaped. No writes.
  python3 scripts/ops/prune_dead_scenarios.py

  # APPLY — reap the dead rows in the live DB (batched, coexists with a running bot via WAL).
  python3 scripts/ops/prune_dead_scenarios.py --apply

  # APPLY + VACUUM — also reclaim disk. VACUUM needs an exclusive lock: STOP THE BOT FIRST.
  python3 scripts/ops/prune_dead_scenarios.py --apply --vacuum
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "00_auto_trade" / "src"))

from auto_trade.storage.effect_store import SqliteEffectStore  # noqa: E402
from auto_trade.storage.scenario_store import SqliteScenarioStore  # noqa: E402

DEFAULT_DB = ROOT / "data" / "auto_trade_runtime" / "runtime.sqlite3"


def _counts(db: str) -> tuple[int, int]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    try:
        scn = con.execute("SELECT COUNT(*) FROM scenarios").fetchone()[0]
        legs = con.execute("SELECT COUNT(*) FROM scenario_legs").fetchone()[0]
    finally:
        con.close()
    return scn, legs


def _protected(db: str) -> frozenset[str]:
    """The live protect-set — reuse the effect store's own query (SSOT), never a copy."""
    store = SqliteEffectStore(db)
    return store.open_position_scenario_ids()


def _safety_report(db: str, protected: frozenset[str]) -> None:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        surviving = {r["scenario_id"] for r in con.execute("SELECT scenario_id FROM scenarios")}
        missing = protected - surviving
        orphans = con.execute(
            "SELECT COUNT(*) FROM scenario_legs l WHERE NOT EXISTS "
            "(SELECT 1 FROM scenarios s WHERE s.scenario_id = l.scenario_id)"
        ).fetchone()[0]
        ready_scn = {
            json.loads(r["intent_json"])["scenario_id"]
            for r in con.execute("SELECT intent_json FROM intents WHERE state='ready'")
        }
        ready_stranded = ready_scn - surviving
    finally:
        con.close()
    print(f"  protected scenarios deleted (must be 0): {len(missing)}")
    print(f"  orphan leg rows (must be 0):             {orphans}")
    print(f"  READY-intent scenarios stranded (must be 0): {len(ready_stranded)}")
    if missing or orphans or ready_stranded:
        raise SystemExit("SAFETY CHECK FAILED — aborting (do not deploy this state)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB), help="runtime.sqlite3 path")
    parser.add_argument("--apply", action="store_true", help="mutate the live DB (default: dry-run on a snapshot)")
    parser.add_argument("--vacuum", action="store_true", help="VACUUM after apply (needs exclusive lock — stop the bot)")
    parser.add_argument("--grace-seconds", type=float, default=None, help="override the freshness grace")
    args = parser.parse_args()

    db = args.db
    if not Path(db).exists():
        raise SystemExit(f"DB not found: {db}")
    now = datetime.now(timezone.utc)

    dryrun_snapshot: Path | None = None
    if not args.apply:
        # DRY-RUN: snapshot read-only, reap the COPY, report. The live DB is never opened for write.
        dryrun_snapshot = Path(db).with_suffix(".prune_dryrun.sqlite3")
        src = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
        dst = sqlite3.connect(str(dryrun_snapshot))
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        target = str(dryrun_snapshot)
        print(f"DRY-RUN on snapshot: {target}")
    else:
        target = db
        print(f"APPLY on live DB: {db}")

    try:
        protected = _protected(target)
        before = _counts(target)
        print(f"  protected (open-position) scenarios: {len(protected)}")
        print(f"  BEFORE: scenarios={before[0]} legs={before[1]}")

        store = SqliteScenarioStore(target)
        kwargs = {"protected_scenario_ids": protected}
        if args.grace_seconds is not None:
            kwargs["grace_seconds"] = args.grace_seconds
        t0 = time.perf_counter()
        reaped = store.reap_dead_scenarios(now, **kwargs)
        dt = time.perf_counter() - t0

        after = _counts(target)
        print(f"  reaped {reaped} dead scenarios in {dt*1000:.0f} ms")
        print(f"  AFTER:  scenarios={after[0]} legs={after[1]}")
        print("SAFETY CHECKS:")
        _safety_report(target, protected)

        if args.apply and args.vacuum:
            print("VACUUM (reclaiming disk — needs exclusive lock)...")
            con = sqlite3.connect(target, timeout=60)
            try:
                con.execute("VACUUM")
            finally:
                con.close()
            print(f"  VACUUM done; file size now {Path(target).stat().st_size // (1024*1024)} MB")

        if not args.apply:
            print("\n(dry-run — no live changes. Re-run with --apply to prune the live DB.)")
    finally:
        # A dry-run snapshot is a full copy of the DB; never leave it behind.
        if dryrun_snapshot is not None:
            for suffix in ("", "-wal", "-shm"):
                p = Path(str(dryrun_snapshot) + suffix)
                if p.exists():
                    p.unlink()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
