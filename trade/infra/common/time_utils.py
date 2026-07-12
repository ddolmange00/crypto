"""Shared time helpers for human-facing crypto records."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9), name="KST")


def now_kst() -> datetime:
    """Current Korea Standard Time as an aware datetime."""
    return datetime.now(KST)


def iso_now_kst(*, timespec: str = "seconds") -> str:
    """Current KST timestamp for persisted journals and dashboards."""
    return now_kst().isoformat(timespec=timespec)


def today_kst() -> str:
    """Current KST date in YYYY-MM-DD format."""
    return now_kst().date().isoformat()
