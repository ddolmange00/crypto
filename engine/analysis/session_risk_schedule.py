"""Session-based risk schedule for US and Asian trading hours.

Returns the current session context and whether new entries are:
  ALLOWED   — normal entry conditions apply
  CAUTIOUS  — reduce size, require stronger confluence
  BLOCKED   — no new entries (high volatility window)

All times reference UTC. Korea Standard Time (KST) = UTC+9.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional


def _is_us_dst(dt_utc: datetime) -> bool:
    """미국 DST 적용 구간: 3월 둘째 일요일 02:00 ~ 11월 첫째 일요일 02:00 (현지).

    UTC 기준으로 단순화 — 한두 시간 경계 오차는 무시 (FOMC/CPI 차단 윈도우는
    1시간 이상 폭이므로 안전 범위 내).
    """
    year = dt_utc.year
    mar_first = datetime(year, 3, 1, tzinfo=timezone.utc)
    # 3월 첫 일요일 + 7일 = 둘째 일요일
    mar_second_sun = mar_first + timedelta(days=(6 - mar_first.weekday()) % 7 + 7)
    nov_first = datetime(year, 11, 1, tzinfo=timezone.utc)
    nov_first_sun = nov_first + timedelta(days=(6 - nov_first.weekday()) % 7)
    return mar_second_sun <= dt_utc < nov_first_sun


@dataclass(frozen=True)
class SessionContext:
    session: str             # us_regular | us_premarket | us_afterhours | asia | overnight
    entry_permission: str    # ALLOWED | CAUTIOUS | BLOCKED
    reason: str
    liquidity_score: int     # 0-100 (higher = more liquid)
    kst_hour: int
    utc_hour: int


# US market sessions (UTC)
_US_PREMARKET_START = 13   # 22:00 KST  — premarket begins
_US_OPEN = 14              # 23:30 KST  — NYSE open (14:30 UTC)
_US_OPEN_VOLATILE_END = 15 # 00:30 KST+1 — first hour volatility window ends
_US_CLOSE_WARN = 20        # 05:00 KST+1 — 30 min before close: exit pressure
_US_CLOSE = 21             # 06:00 KST+1 — NYSE close (21:00 UTC)
_US_AFTERHOURS_END = 24    # 09:00 KST+1 — after hours ends

# Specific high-risk event times (US ET → UTC, DST 반영은 함수 내부에서 처리)
# NFP/CPI: 8:30 ET → EDT 12:30 UTC / EST 13:30 UTC
# FOMC:    14:00 ET → EDT 18:00 UTC / EST 19:00 UTC


def get_session_context(
    now: Optional[datetime] = None,
    has_fomc_today: bool = False,
    has_major_econ_release: bool = False,
) -> SessionContext:
    """Evaluate current session and return entry permission.

    Args:
        now: current UTC datetime (defaults to datetime.now(UTC))
        has_fomc_today: True if there is an FOMC decision today
        has_major_econ_release: True if CPI/NFP/etc. is releasing within 2h
    """
    now = now or datetime.now(timezone.utc)
    weekday = now.weekday()  # 0=Mon, 6=Sun
    h = now.hour
    m = now.minute
    total_minutes = h * 60 + m
    kst_hour = (h + 9) % 24

    # Weekend: crypto only, no US market influence
    if weekday >= 5:
        return SessionContext(
            session="weekend",
            entry_permission="CAUTIOUS",
            reason="Weekend — low US market influence, crypto-only liquidity",
            liquidity_score=35,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    is_dst = _is_us_dst(now)

    # FOMC decision window: 발표 전 1시간 + 발표 후 2시간
    # EDT: 18:00 UTC 발표 → 17:00-20:00 UTC 차단 / EST: 19:00 UTC 발표 → 18:00-21:00 UTC 차단
    fomc_block_start = 17 if is_dst else 18
    fomc_block_end = 19 if is_dst else 20  # inclusive
    if has_fomc_today and fomc_block_start <= h <= fomc_block_end:
        return SessionContext(
            session="fomc_window",
            entry_permission="BLOCKED",
            reason=f"FOMC rate decision window ({fomc_block_start:02d}:00-{fomc_block_end + 1:02d}:00 UTC) — stand down",
            liquidity_score=20,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    # Major economic release window (NFP/CPI): 발표 전 30분 + 발표 후 1시간
    # EDT: 12:30 UTC 발표 → 12:00-13:30 UTC / EST: 13:30 UTC 발표 → 13:00-14:30 UTC
    econ_release_hour = 12 if is_dst else 13
    if has_major_econ_release and (
        h == econ_release_hour or (h == econ_release_hour + 1 and m < 30)
    ):
        return SessionContext(
            session="econ_release",
            entry_permission="BLOCKED",
            reason=f"Major economic release window (CPI/NFP, {econ_release_hour:02d}:00-{econ_release_hour + 1:02d}:30 UTC) — stand down",
            liquidity_score=30,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    # US premarket (13:00-14:30 UTC = 22:00-23:30 KST)
    if _US_PREMARKET_START <= h < _US_OPEN:
        return SessionContext(
            session="us_premarket",
            entry_permission="CAUTIOUS",
            reason="US premarket — direction setting, wait for open confirmation",
            liquidity_score=45,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    # US open first 30 minutes (14:30-15:00 UTC = 23:30-00:00 KST)
    if h == _US_OPEN and m < 30:
        return SessionContext(
            session="us_open_volatile",
            entry_permission="CAUTIOUS",
            reason="US market open — first 30 min high volatility, confirm trend",
            liquidity_score=70,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    # US regular session core (15:00-20:00 UTC = 00:00-05:00 KST)
    if _US_OPEN_VOLATILE_END <= h < _US_CLOSE_WARN:
        return SessionContext(
            session="us_regular",
            entry_permission="ALLOWED",
            reason="US regular session — optimal liquidity for trend entries",
            liquidity_score=90,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    # US close warning (20:00-21:00 UTC = 05:00-06:00 KST)
    if _US_CLOSE_WARN <= h < _US_CLOSE:
        return SessionContext(
            session="us_close_warning",
            entry_permission="CAUTIOUS",
            reason="US session close window — position unwinding risk",
            liquidity_score=60,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    # US after-hours (21:00-24:00 UTC = 06:00-09:00 KST)
    if _US_CLOSE <= h < _US_AFTERHOURS_END or h == 0:
        return SessionContext(
            session="us_afterhours",
            entry_permission="CAUTIOUS",
            reason="US after-hours — earnings reactions possible, lower liquidity",
            liquidity_score=50,
            kst_hour=kst_hour,
            utc_hour=h,
        )

    # Asia session (01:00-13:00 UTC = 10:00-22:00 KST)
    return SessionContext(
        session="asia",
        entry_permission="CAUTIOUS",
        reason="Asia session — lower liquidity, wait for clearer setups",
        liquidity_score=40,
        kst_hour=kst_hour,
        utc_hour=h,
    )


def entry_is_allowed(session: SessionContext) -> bool:
    return session.entry_permission == "ALLOWED"


def entry_needs_caution(session: SessionContext) -> bool:
    return session.entry_permission == "CAUTIOUS"


def entry_is_blocked(session: SessionContext) -> bool:
    return session.entry_permission == "BLOCKED"
