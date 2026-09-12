#!/usr/bin/env python3
"""Shared one-shot receipts for Crypto Desk daemon and control-job lanes."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Keep the CLI instance canonical when producers import receipt freshness back
# through ``scripts.ops.desk_jobs`` (notably direction_feed_stats).
if __name__ == "__main__":
    sys.modules.setdefault("scripts.ops.desk_jobs", sys.modules[__name__])


PROJECT_ROOT = Path(__file__).resolve().parents[2]
OPS_DIR = Path(__file__).resolve().parent
for import_root in (PROJECT_ROOT, OPS_DIR):
    if str(import_root) not in sys.path:
        sys.path.insert(0, str(import_root))

from scripts.ops import crypto_desk as desk  # noqa: E402


KST = timezone(timedelta(hours=9))
_RECEIPT_DB = PROJECT_ROOT / "data" / "desk_jobs" / "desk_jobs.sqlite3"
_STALE_GRACE_SECONDS = 60
_LANES = {
    "direction-recorder": {
        "function": "_direction_recorder_loop",
        "interval_seconds": int(desk._DIRECTION_RECORD_SECONDS),
        "timeout_seconds": 240,
    },
    "macro-releases": {
        "function": "_macro_release_cycle",
        # The persisted next_due_at_utc is authoritative. Thirty seconds is only
        # the first-run/concurrent-claim slot before a cadence receipt exists.
        "interval_seconds": 30,
        "timeout_seconds": 300,
    },
    "public-figures": {
        "function": "_public_figure_cycle",
        "interval_seconds": 300,
        "timeout_seconds": 300,
    },
    "hyperliquid-cohort": {
        "function": "_hyperliquid_collector_loop",
        "interval_seconds": 900,
        "timeout_seconds": 300,
    },
    "llm-scheduler": {
        "function": "_llm_scheduler_loop",
        # One serial lane: content drains every five minutes, full advisory
        # producers retain their existing cadence through durable receipts.
        "interval_seconds": min(300, max(60, desk._LLM_REFRESH_SECONDS)),
        # Three serial producers each own a 720s timeout (2160s total). Keep a
        # four-minute process/SQLite margin inside the control-job budget.
        "timeout_seconds": 2400,
    },
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse_iso(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _kst_iso(value: datetime) -> str:
    return value.astimezone(KST).isoformat(timespec="seconds")


def _slot_start(now: datetime, interval_seconds: int) -> str:
    epoch = int(now.astimezone(timezone.utc).timestamp())
    slot_epoch = epoch - (epoch % interval_seconds)
    return datetime.fromtimestamp(slot_epoch, timezone.utc).isoformat(timespec="seconds")


def seconds_until_next_slot(lane: str, *, now: datetime | None = None) -> float:
    """Wall-clock aligned daemon sleep so a job and thread address the same slot."""
    interval = int(_LANES[lane]["interval_seconds"])
    current = (now or _utc_now()).astimezone(timezone.utc).timestamp()
    remainder = current % interval
    return max(0.05, float(interval) - remainder)


def _connect_receipts() -> sqlite3.Connection:
    _RECEIPT_DB.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(_RECEIPT_DB), timeout=10.0, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=10000")
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS desk_job_once (
            lane TEXT NOT NULL,
            slot_start_utc TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('RUNNING','OK','ERROR')),
            started_at_utc TEXT NOT NULL,
            finished_at_utc TEXT,
            summary_json TEXT,
            PRIMARY KEY (lane, slot_start_utc)
        )
        """
    )
    return connection


def llm_full_cycle_due(*, now: datetime | None = None) -> bool:
    """Content receipts must not postpone the existing full-producer cadence."""
    connection = _connect_receipts()
    try:
        row = connection.execute(
            "SELECT started_at_utc FROM desk_job_once WHERE lane='llm-scheduler' "
            "AND status IN ('OK','ERROR') AND json_valid(summary_json) AND ("
            "json_extract(summary_json,'$.details.full_cycle')=1 OR ("
            "json_type(summary_json,'$.details.full_cycle') IS NULL AND "
            "json_type(summary_json,'$.details.producers')='object')) "
            "ORDER BY started_at_utc DESC LIMIT 1"
        ).fetchone()
    finally:
        connection.close()
    last = _parse_iso(row['started_at_utc']) if row is not None else None
    return last is None or (now or _utc_now()) - last >= timedelta(seconds=max(60, desk._LLM_REFRESH_SECONDS))


def _claim(
    lane: str,
    slot_start_utc: str,
    *,
    started: datetime,
    timeout_seconds: int,
) -> tuple[bool, str]:
    """Atomically claim a slot, including bounded recovery of abandoned RUNNING rows."""
    started_at_utc = _iso(started)
    connection = _connect_receipts()
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT status, started_at_utc FROM desk_job_once "
            "WHERE lane=? AND slot_start_utc=?",
            (lane, slot_start_utc),
        ).fetchone()
        stale_after = timedelta(seconds=timeout_seconds + _STALE_GRACE_SECONDS)
        if row is not None:
            previous_status = str(row["status"])
            previous_started = _parse_iso(row["started_at_utc"])
            if (
                previous_status == "RUNNING"
                and previous_started is not None
                and started - previous_started >= stale_after
            ):
                reclaimed = connection.execute(
                    "UPDATE desk_job_once SET started_at_utc=?, finished_at_utc=NULL, "
                    "summary_json=NULL WHERE lane=? AND slot_start_utc=? "
                    "AND status='RUNNING' AND started_at_utc=?",
                    (started_at_utc, lane, slot_start_utc, _iso(previous_started)),
                )
                if reclaimed.rowcount:
                    connection.execute("COMMIT")
                    return True, "STALE_RUNNING"
            connection.execute("COMMIT")
            return False, previous_status

        # A long producer can cross a slot boundary. Enforce one RUNNING row per lane,
        # not merely per slot, or the next cron tick could overlap the same producer.
        running = connection.execute(
            "SELECT slot_start_utc, started_at_utc FROM desk_job_once "
            "WHERE lane=? AND status='RUNNING' ORDER BY started_at_utc LIMIT 1",
            (lane,),
        ).fetchone()
        claim_status = "NEW"
        if running is not None:
            running_started = _parse_iso(running["started_at_utc"])
            if running_started is None or started - running_started < stale_after:
                connection.execute("COMMIT")
                return False, "RUNNING"
            stale_summary = {
                "lane": lane,
                "producer": None,
                "processed": 0,
                "errors": [
                    f"STALE_RUNNING reclaimed after {timeout_seconds + _STALE_GRACE_SECONDS}s"
                ],
                "idempotent_skip": False,
                "details": {
                    "slot_start_utc": str(running["slot_start_utc"]),
                    "reclaimed_by_slot_start_utc": slot_start_utc,
                },
            }
            connection.execute(
                "UPDATE desk_job_once SET status='ERROR', finished_at_utc=?, summary_json=? "
                "WHERE lane=? AND slot_start_utc=? AND status='RUNNING' "
                "AND started_at_utc=?",
                (
                    started_at_utc,
                    json.dumps(stale_summary, ensure_ascii=False, sort_keys=True),
                    lane,
                    running["slot_start_utc"],
                    running["started_at_utc"],
                ),
            )
            claim_status = "STALE_RUNNING"
        connection.execute(
            "INSERT INTO desk_job_once "
            "(lane,slot_start_utc,status,started_at_utc) VALUES (?,?, 'RUNNING', ?)",
            (lane, slot_start_utc, started_at_utc),
        )
        connection.execute("COMMIT")
        return True, claim_status
    except Exception:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


def _finish(
    lane: str,
    slot_start_utc: str,
    *,
    started_at_utc: str,
    status: str,
    finished_at_utc: str,
    summary: dict,
) -> bool:
    """Finish only the claim generation owned by this caller."""
    connection = _connect_receipts()
    try:
        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.execute(
            "UPDATE desk_job_once SET status=?, finished_at_utc=?, summary_json=? "
            "WHERE lane=? AND slot_start_utc=? AND status='RUNNING' "
            "AND started_at_utc=?",
            (
                status,
                finished_at_utc,
                json.dumps(summary, ensure_ascii=False, sort_keys=True),
                lane,
                slot_start_utc,
                started_at_utc,
            ),
        )
        connection.execute("COMMIT")
        return bool(cursor.rowcount)
    except Exception:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


def _latest_finished_summary(lane: str) -> dict | None:
    if not _RECEIPT_DB.exists():
        return None
    connection = None
    try:
        connection = sqlite3.connect(
            f"{_RECEIPT_DB.resolve().as_uri()}?mode=ro", uri=True, timeout=2.0
        )
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT finished_at_utc, summary_json FROM desk_job_once "
            "WHERE lane=? AND finished_at_utc IS NOT NULL AND summary_json IS NOT NULL "
            "ORDER BY finished_at_utc DESC LIMIT 1",
            (lane,),
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        if connection is not None:
            connection.close()
    if row is None:
        return None
    try:
        summary = json.loads(str(row["summary_json"]))
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(summary, dict):
        return None
    summary.setdefault("finished_at_utc", row["finished_at_utc"])
    return summary


def _macro_slot_or_skip(started: datetime) -> tuple[str | None, dict | None]:
    latest = _latest_finished_summary("macro-releases")
    details = latest.get("details") if isinstance(latest, dict) else None
    next_due = _parse_iso(details.get("next_due_at_utc") if isinstance(details, dict) else None)
    if next_due is None:
        return _slot_start(started, int(_LANES["macro-releases"]["interval_seconds"])), None
    # Old receipts scheduled a full day ahead. Normalize only the in-memory due
    # instant, anchored to the completed run, so callers share a stable claim key.
    # Never anchor to `started`: doing so would postpone work on every poll.
    anchor = _parse_iso(latest.get("started_kst")) or _parse_iso(latest.get("finished_at_utc"))
    if anchor is not None:
        next_due = min(next_due, anchor + timedelta(hours=1))
    if started < next_due:
        return None, {
            "next_due_at_utc": _iso(next_due),
            "previous_status": "NOT_DUE",
        }
    # Anchor overdue concurrent callers to the persisted due instant. They therefore
    # compete for exactly one receipt even when job/thread wall clocks differ by seconds.
    return _iso(next_due), None


def lane_freshness(lane: str, *, now: datetime | None = None) -> dict:
    """Read the latest successful producer receipt without creating or mutating the DB."""
    missing = {"last_produced_kst": None, "age_min": None, "producer": None}
    if lane not in _LANES or not _RECEIPT_DB.exists():
        return missing
    connection = None
    try:
        connection = sqlite3.connect(
            f"{_RECEIPT_DB.resolve().as_uri()}?mode=ro", uri=True, timeout=2.0
        )
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT finished_at_utc, summary_json FROM desk_job_once "
            "WHERE lane=? AND status='OK' AND finished_at_utc IS NOT NULL "
            "ORDER BY finished_at_utc DESC LIMIT 1",
            (lane,),
        ).fetchone()
    except sqlite3.Error:
        return missing
    finally:
        if connection is not None:
            connection.close()
    if row is None:
        return missing
    produced_at = _parse_iso(row["finished_at_utc"])
    if produced_at is None:
        return missing
    current = (now or _utc_now()).astimezone(timezone.utc)
    age_seconds = (current - produced_at).total_seconds()
    age_min = round(age_seconds / 60.0, 1) if age_seconds >= 0.0 else None
    producer = None
    try:
        summary = json.loads(str(row["summary_json"] or "{}"))
        candidate = summary.get("producer") if isinstance(summary, dict) else None
        if candidate in {"thread", "job"}:
            producer = candidate
    except (TypeError, json.JSONDecodeError):
        pass
    return {
        "last_produced_kst": _kst_iso(produced_at),
        "age_min": age_min,
        "producer": producer,
    }


def run_lane(lane: str, *, producer: str = "job") -> dict:
    if producer not in {"thread", "job"}:
        raise ValueError("producer must be 'thread' or 'job'")
    spec = _LANES[lane]
    started = _utc_now().astimezone(timezone.utc)
    if lane == "macro-releases":
        slot, due_skip = _macro_slot_or_skip(started)
        if slot is None:
            ended = _utc_now()
            return {
                "lane": lane,
                "producer": producer,
                "started_kst": _kst_iso(started),
                "ended_kst": _kst_iso(ended),
                "processed": 0,
                "errors": [],
                "idempotent_skip": True,
                "details": due_skip or {},
            }
    else:
        slot = _slot_start(started, int(spec["interval_seconds"]))
    started_at_utc = _iso(started)
    claimed, previous_status = _claim(
        lane,
        slot,
        started=started,
        timeout_seconds=int(spec["timeout_seconds"]),
    )
    if not claimed:
        ended = _utc_now()
        return {
            "lane": lane,
            "producer": producer,
            "started_kst": _kst_iso(started),
            "ended_kst": _kst_iso(ended),
            "processed": 0,
            "errors": [],
            "idempotent_skip": True,
            "details": {"slot_start_utc": slot, "previous_status": previous_status},
        }

    extra_summary: dict = {}
    try:
        raw = getattr(desk, str(spec["function"]))(once=True)
        if not isinstance(raw, dict):
            raise TypeError(f"{spec['function']} returned {type(raw).__name__}, expected dict")
        errors = [str(item) for item in raw["errors"]]
        processed = int(raw["processed"])
        details = raw.get("details") if isinstance(raw.get("details"), dict) else {}
        for key in ("rows", "failed_axes", "warning"):
            if key in raw:
                extra_summary[key] = raw[key]
        producer_skip = bool(raw.get("idempotent_skip"))
    except Exception as exc:  # one summary line even when an imported producer raises
        errors = [f"{type(exc).__name__}: {exc}"]
        processed = 0
        details = {}
        producer_skip = False
    if lane == "macro-releases":
        refresh_seconds = float(desk._macro_refresh_seconds(started))
        details = {
            **details,
            "refresh_seconds": refresh_seconds,
            "next_due_at_utc": _iso(started + timedelta(seconds=refresh_seconds)),
        }

    ended = _utc_now()
    summary = {
        "lane": lane,
        "producer": producer,
        "started_kst": _kst_iso(started),
        "ended_kst": _kst_iso(ended),
        "processed": processed,
        "errors": errors,
        "idempotent_skip": producer_skip,
        "details": {
            "slot_start_utc": slot,
            "claim_status": previous_status,
            **details,
        },
        **extra_summary,
    }
    finished = _finish(
        lane,
        slot,
        started_at_utc=started_at_utc,
        status="ERROR" if errors else "OK",
        finished_at_utc=_iso(ended),
        summary=summary,
    )
    if not finished:
        summary["errors"].append("receipt ownership lost to a stale-running reclaim")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one Crypto Desk producer lane once")
    parser.add_argument("lane", choices=tuple(_LANES))
    parser.add_argument("--once", action="store_true", help="required one-shot execution mode")
    args = parser.parse_args(argv)
    if not args.once:
        parser.error("--once is required")

    try:
        desk._load_dotenv_into_process()
    except Exception as exc:
        failed_at = _utc_now()
        summary = {
            "lane": args.lane,
            "producer": "job",
            "started_kst": _kst_iso(failed_at),
            "ended_kst": _kst_iso(failed_at),
            "processed": 0,
            "errors": [f"dotenv: {type(exc).__name__}: {exc}"],
            "idempotent_skip": False,
            "details": {},
        }
        print(json.dumps(summary, ensure_ascii=False, sort_keys=True), flush=True)
        return 1
    summary = run_lane(args.lane, producer="job")
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True), flush=True)
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
