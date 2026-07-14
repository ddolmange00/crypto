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


def is_us_dst(dt_utc: datetime) -> bool:
    """미국 DST 적용 구간: 3월 둘째 일요일 02:00 ~ 11월 첫째 일요일 02:00 (현지).

    UTC 기준으로 단순화 — 한두 시간 경계 오차는 무시 (FOMC/CPI 차단 윈도우는
    1시간 이상 폭이므로 안전 범위 내).

    session_risk_schedule 과 event_calendar_client 가 공유하던 DST 헬퍼를 이
    공용 leaf 로 이동(둘 사이 순환참조 해소). 구 ``_is_us_dst`` 는 이 함수의 alias.
    """
    year = dt_utc.year
    mar_first = datetime(year, 3, 1, tzinfo=timezone.utc)
    # 3월 첫 일요일 + 7일 = 둘째 일요일
    mar_second_sun = mar_first + timedelta(days=(6 - mar_first.weekday()) % 7 + 7)
    nov_first = datetime(year, 11, 1, tzinfo=timezone.utc)
    nov_first_sun = nov_first + timedelta(days=(6 - nov_first.weekday()) % 7)
    return mar_second_sun <= dt_utc < nov_first_sun
