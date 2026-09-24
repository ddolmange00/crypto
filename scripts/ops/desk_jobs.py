#!/usr/bin/env python3
"""Retired Crypto Desk producer lanes — no-op control-job answers and read-only freshness.

대표님 2026-09-24 승인 "데스크 부속 수집기 제거": 데스크는 data/ 아래에 수집·기록하지 않는다.
방향 기록·매크로 발표·공개 인물·Hyperliquid 코호트 레인은 은퇴했다. 외부 제어면에 남은
``desk_jobs.py <lane> --once`` 등록은 성공 no-op 영수증을 stdout 으로만 받고 어떤 저장소도
만들거나 바꾸지 않는다. ``lane_freshness`` 는 각 레인이 마지막으로 남긴 영수증을 읽기만 하므로
화면은 멈춘 데이터의 나이를 그대로 보여준다.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
KST = timezone(timedelta(hours=9))
_RECEIPT_DB = PROJECT_ROOT / "data" / "desk_jobs" / "desk_jobs.sqlite3"
_COLLECTORS_REMOVED = "retired: desk auxiliary collectors removed (2026-09-24) — no writes under data/"
_RETIRED_LANES = {
    "direction-recorder": _COLLECTORS_REMOVED,
    "macro-releases": _COLLECTORS_REMOVED,
    "public-figures": _COLLECTORS_REMOVED,
    "hyperliquid-cohort": _COLLECTORS_REMOVED,
    # 외부 제어면에 남은 구 등록이 한동안 호출돼도 Ollama를 깨우거나 실패 알람을 만들지 않는다.
    "llm-scheduler": "retired: LLM runs only after POST /api/llm/interpret-content",
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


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


def lane_freshness(lane: str, *, now: datetime | None = None) -> dict:
    """Read a retired lane's last successful receipt without creating or mutating the DB.

    No lane produces any more, so ``age_min`` only grows — the desk shows how old the
    collected data is instead of an empty or falsely current section.
    """
    missing = {"last_produced_kst": None, "age_min": None, "producer": None}
    if lane not in _RETIRED_LANES or not _RECEIPT_DB.exists():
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
    try:
        summary = json.loads(str(row["summary_json"] or "{}"))
    except (TypeError, json.JSONDecodeError):
        summary = None  # an unreadable receipt summary leaves the producer unknown (None)
    candidate = summary.get("producer") if isinstance(summary, dict) else None
    producer = candidate if candidate in {"thread", "job"} else None
    return {
        "last_produced_kst": _kst_iso(produced_at),
        "age_min": age_min,
        "producer": producer,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Answer a retired Crypto Desk producer lane (no-op)")
    parser.add_argument("lane", choices=tuple(_RETIRED_LANES))
    parser.add_argument("--once", action="store_true", help="required one-shot execution mode")
    args = parser.parse_args(argv)
    if not args.once:
        parser.error("--once is required")
    finished_at = _utc_now()
    print(json.dumps({
        "lane": args.lane,
        "producer": "job",
        "started_kst": _kst_iso(finished_at),
        "ended_kst": _kst_iso(finished_at),
        "processed": 0,
        "errors": [],
        "idempotent_skip": True,
        "details": {"retired": True, "reason": _RETIRED_LANES[args.lane]},
    }, ensure_ascii=False, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
