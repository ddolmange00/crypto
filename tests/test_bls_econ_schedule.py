"""BLS CPI/NFP offline 일정 + session resolve_event_flags 배선 (2026-07-15).

FRED 키와 무관 — 발표 *날짜/시각* 감지는 hardcoded 일정 SSOT.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest


def test_july_2026_cpi_is_major_econ_day():
    from trade.observe.scanner.event_calendar_client import (
        is_major_econ_release_day,
        major_econ_kind_on,
    )

    assert is_major_econ_release_day("2026-07-14") is True
    assert major_econ_kind_on("2026-07-14") == "cpi"
    assert is_major_econ_release_day("2026-07-15") is False  # day after release


def test_nfp_july_2026():
    from trade.observe.scanner.event_calendar_client import (
        is_major_econ_release_day,
        major_econ_kind_on,
    )

    assert is_major_econ_release_day("2026-07-02") is True
    assert major_econ_kind_on("2026-07-02") == "nfp"


def test_resolve_event_flags_cpi_day():
    from trade.observe.analysis.session_risk_schedule import resolve_event_flags

    # CPI day (not FOMC)
    now = datetime(2026, 7, 14, 16, 0, tzinfo=timezone.utc)
    fomc, econ = resolve_event_flags(now)
    assert fomc is False
    assert econ is True


def test_resolve_event_flags_non_event_day():
    from trade.observe.analysis.session_risk_schedule import resolve_event_flags

    now = datetime(2026, 7, 15, 16, 0, tzinfo=timezone.utc)
    fomc, econ = resolve_event_flags(now)
    assert fomc is False
    assert econ is False


def test_session_size_down_on_cpi_release_window(monkeypatch):
    """resolve_events=True + CPI day + 08:30 ET → CAUTIOUS + size reduce (no block)."""
    monkeypatch.setenv("CRYPTO_SESSION_EVENT_RESOLVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SESSION_DYNAMIC_ENABLED", "0")  # static only
    monkeypatch.setenv("CRYPTO_ECON_RELEASE_SIZE_MULT", "0.5")
    from trade.observe.analysis.session_risk_schedule import get_session_context

    # 2026-07-14 is EDT → 08:30 ET = 12:30 UTC. Window: hour 12 or hour 13 m<30
    now = datetime(2026, 7, 14, 12, 30, tzinfo=timezone.utc)
    ctx = get_session_context(now=now, resolve_events=True)
    assert ctx.session == "econ_release"
    assert ctx.entry_permission == "CAUTIOUS"
    assert ctx.size_multiplier == pytest.approx(0.5)
    assert "size" in ctx.reason.lower() or "×" in ctx.reason


def test_session_cpi_day_outside_window_not_econ_block(monkeypatch):
    """CPI day but outside 08:30 window → not econ_release (may be other session)."""
    monkeypatch.setenv("CRYPTO_SESSION_EVENT_RESOLVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SESSION_DYNAMIC_ENABLED", "0")
    from trade.observe.analysis.session_risk_schedule import get_session_context

    # 20:00 UTC on CPI day — past release window
    now = datetime(2026, 7, 14, 20, 0, tzinfo=timezone.utc)
    ctx = get_session_context(now=now, resolve_events=True)
    assert ctx.session != "econ_release"


def test_scheduled_bls_in_get_macro_events():
    """EventCalendarClient offline schedule surfaces CPI without FRED network."""
    from trade.observe.scanner.event_calendar_client import EventCalendarClient

    c = EventCalendarClient()
    c._fred_key = None  # force offline-only
    # just after release on CPI day
    # inject via _scheduled_bls_events with fixed now
    now = datetime(2026, 7, 14, 12, 35, tzinfo=timezone.utc)
    evs = c._scheduled_bls_events(now, lookahead_hours=4)
    kinds = {e["event_key"] for e in evs}
    assert "cpi" in kinds
    cpi = next(e for e in evs if e["event_key"] == "cpi")
    assert cpi["source"] == "bls_schedule_offline"
    assert cpi["minutes_to_release"] < 0  # already released (12:35 vs 12:30)


def test_event_calendar_upcoming_includes_cpi():
    from trade.observe.event_calendar import EventCalendar

    cal = EventCalendar(finnhub_api_key=None)
    ref = datetime(2026, 7, 14, 10, 0, tzinfo=timezone.utc)
    events = cal.upcoming_events(window_hours=24, now=ref)
    kinds = {e["kind"] for e in events}
    assert "cpi" in kinds


def test_entry_danger_guard_does_not_block_cpi_window(monkeypatch):
    """CPI 창은 CAUTIOUS+size — entry_danger(BLOCKED only) 통과."""
    monkeypatch.setenv("CRYPTO_SESSION_EVENT_RESOLVE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_SESSION_DYNAMIC_ENABLED", "0")
    from trade.risk.entry_danger_guard import entry_danger_block_reason
    from trade.observe.analysis.session_risk_schedule import get_session_context

    now = datetime(2026, 7, 14, 12, 30, tzinfo=timezone.utc)

    def _prov():
        return get_session_context(now=now, resolve_events=True)

    reason = entry_danger_block_reason(None, session_provider=_prov)
    assert reason is None  # not BLOCKED
