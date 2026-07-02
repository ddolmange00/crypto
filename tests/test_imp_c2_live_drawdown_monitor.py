"""IMP-C2 — Live Drawdown Monitor 단위 테스트."""
from __future__ import annotations

from typing import List

import pytest

from engine.risk.risk.live_drawdown_monitor import (
    DrawdownState,
    LiveDrawdownMonitor,
    is_enabled,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_LIVE_DD_MONITOR_ENABLED",
        "CRYPTO_LIVE_DD_DELEV_PCT",
        "CRYPTO_LIVE_DD_KILL_PCT",
        "CRYPTO_LIVE_DD_INTERVAL_SEC",
    ):
        monkeypatch.delenv(key, raising=False)


# ── flag default ON (2026-07-02 도리: 검증완료=default ON) ──────────────

def test_default_on():
    assert is_enabled() is True


def test_explicit_off_rollback(monkeypatch):
    monkeypatch.setenv("CRYPTO_LIVE_DD_MONITOR_ENABLED", "0")
    assert is_enabled() is False


def test_env_on(monkeypatch):
    monkeypatch.setenv("CRYPTO_LIVE_DD_MONITOR_ENABLED", "1")
    assert is_enabled() is True


# ── peak tracking ─────────────────────────────────────────────────────

def test_peak_tracks_highest_equity():
    mon = LiveDrawdownMonitor()
    mon.record_equity(10_000.0)
    mon.record_equity(11_000.0)
    mon.record_equity(10_500.0)
    assert mon.state.peak == 11_000.0
    assert mon.state.current == 10_500.0


def test_dd_pct_basic():
    mon = LiveDrawdownMonitor()
    mon.record_equity(10_000.0)
    mon.record_equity(9_500.0)
    # DD = (10000 - 9500) / 10000 = 0.05
    assert mon.state.dd_pct == pytest.approx(0.05)


def test_initial_peak_override():
    mon = LiveDrawdownMonitor(initial_peak=15_000.0)
    mon.record_equity(12_000.0)
    assert mon.state.peak == 15_000.0
    assert mon.state.dd_pct == pytest.approx((15000 - 12000) / 15000)


def test_negative_equity_ignored():
    mon = LiveDrawdownMonitor()
    mon.record_equity(10_000.0)
    mon.record_equity(-100.0)
    assert mon.state.current == 10_000.0  # 무시됨


# ── deleverage trigger ───────────────────────────────────────────────

def test_deleverage_triggers_at_threshold():
    calls: List[DrawdownState] = []
    mon = LiveDrawdownMonitor(
        deleverage_threshold=0.10,
        kill_threshold=0.20,
        on_deleverage=calls.append,
    )
    mon.record_equity(10_000.0)
    mon.record_equity(9_500.0)  # 5% DD — no trigger
    assert len(calls) == 0
    mon.record_equity(9_000.0)  # 10% DD — trigger
    assert len(calls) == 1
    assert calls[0].dd_pct == pytest.approx(0.10)


def test_deleverage_triggers_only_once():
    calls = []
    mon = LiveDrawdownMonitor(
        deleverage_threshold=0.10, kill_threshold=0.50,
        on_deleverage=calls.append,
    )
    mon.record_equity(10_000)
    mon.record_equity(9_000)   # 10% → trigger #1
    mon.record_equity(8_500)   # 15% → no new trigger (idempotent)
    mon.record_equity(8_000)
    assert len(calls) == 1


def test_kill_triggers_at_threshold():
    kills = []
    mon = LiveDrawdownMonitor(
        deleverage_threshold=0.10,
        kill_threshold=0.15,
        on_kill=kills.append,
    )
    mon.record_equity(10_000)
    mon.record_equity(8_500)  # 15% DD → kill
    assert len(kills) == 1
    assert kills[0].dd_pct == pytest.approx(0.15)
    assert kills[0].kill_triggered is True


def test_both_triggers_fire_on_large_drop():
    delev = []
    kill = []
    mon = LiveDrawdownMonitor(
        deleverage_threshold=0.10,
        kill_threshold=0.15,
        on_deleverage=delev.append,
        on_kill=kill.append,
    )
    mon.record_equity(10_000)
    mon.record_equity(8_000)  # 20% DD → both
    assert len(delev) == 1
    assert len(kill) == 1


def test_reset_clears_triggers():
    delev = []
    mon = LiveDrawdownMonitor(
        deleverage_threshold=0.10, kill_threshold=0.50,
        on_deleverage=delev.append,
    )
    mon.record_equity(10_000)
    mon.record_equity(9_000)  # trigger #1
    assert len(delev) == 1
    mon.reset(new_peak=9_000.0)
    mon.record_equity(8_100)  # 10% DD from new peak → trigger again
    assert len(delev) == 2


def test_recovery_does_not_un_trigger():
    """DD 회복해도 trigger flag 자동 해제 X (안전 우선)."""
    delev = []
    mon = LiveDrawdownMonitor(
        deleverage_threshold=0.10, kill_threshold=0.50,
        on_deleverage=delev.append,
    )
    mon.record_equity(10_000)
    mon.record_equity(8_500)
    assert mon.state.deleverage_triggered is True
    # 회복
    mon.record_equity(11_000)
    assert mon.state.deleverage_triggered is True  # 여전히 True (수동 reset만)


def test_callback_exception_does_not_propagate():
    def bad_cb(_st):
        raise RuntimeError("boom")
    mon = LiveDrawdownMonitor(
        deleverage_threshold=0.05, kill_threshold=0.50,
        on_deleverage=bad_cb,
    )
    mon.record_equity(10_000)
    # 콜백이 raise해도 호출자는 정상 반환
    state = mon.record_equity(9_000)
    assert state.deleverage_triggered is True


def test_sample_count_increments():
    mon = LiveDrawdownMonitor()
    assert mon.state.sample_count == 0
    mon.record_equity(10_000)
    mon.record_equity(10_500)
    assert mon.state.sample_count == 2
