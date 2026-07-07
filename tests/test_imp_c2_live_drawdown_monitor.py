"""IMP-C2 — Live Drawdown Monitor 단위 테스트."""
from __future__ import annotations

from typing import List

import pytest

import json

from engine.risk.risk.live_drawdown_monitor import (
    DrawdownState,
    LiveDrawdownMonitor,
    get_current_dd_pct,
    is_enabled,
    register_active_monitor,
)


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for key in (
        "CRYPTO_LIVE_DD_MONITOR_ENABLED",
        "CRYPTO_LIVE_DD_DELEV_PCT",
        "CRYPTO_LIVE_DD_KILL_PCT",
        "CRYPTO_LIVE_DD_INTERVAL_SEC",
        "CRYPTO_DD_PEAK_SANITY_MAX",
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


# ── P3-⑤: peak 디스크 영속·재로드·fail-safe (iii) ──────────────────────

def test_peak_persist_and_reload(tmp_path):
    path = str(tmp_path / "live_dd_peak.json")
    mon = LiveDrawdownMonitor(persist_path=path)
    mon.record_equity(10_000)
    mon.record_equity(12_000)   # new peak → persist
    mon.record_equity(11_000)   # no new peak
    # 디스크에 peak 기록됨
    with open(path, "r", encoding="utf-8") as f:
        assert float(json.load(f)["peak"]) == 12_000.0
    # 재시작 시뮬: 새 monitor 가 disk peak 로드
    mon2 = LiveDrawdownMonitor(persist_path=path)
    assert mon2.state.peak == 12_000.0


def test_peak_reload_takes_max_with_initial(tmp_path):
    path = str(tmp_path / "live_dd_peak.json")
    LiveDrawdownMonitor(persist_path=path).record_equity(12_000)
    # 재시작: disk peak(12000) vs 현재 equity(9000) → max=12000
    mon = LiveDrawdownMonitor(persist_path=path, initial_peak=9_000)
    assert mon.state.peak == 12_000.0
    # 현재 equity 가 disk peak 보다 높으면 그쪽 채택
    mon2 = LiveDrawdownMonitor(persist_path=path, initial_peak=15_000)
    assert mon2.state.peak == 15_000.0


def test_peak_corrupt_file_fail_safe(tmp_path):
    path = tmp_path / "live_dd_peak.json"
    path.write_text("{ this is not valid json", encoding="utf-8")
    # 손상 파일 → 예외 없이 재초기화(peak None)
    mon = LiveDrawdownMonitor(persist_path=str(path))
    assert mon.state.peak == 0.0  # 미형성 → snapshot peak 0.0
    mon.record_equity(10_000)
    assert mon.state.peak == 10_000.0


def test_peak_no_persist_path_no_disk(tmp_path):
    # persist_path 없으면 디스크 무관(기존 순수 거동 보존)
    mon = LiveDrawdownMonitor()
    mon.record_equity(10_000)
    assert not list(tmp_path.iterdir())  # 아무 파일도 안 생김


# ── P3-⑤ 보완: disk peak implausibility 가드 (lead 판정 2026-07-07) ──────

def test_peak_sanity_guard_discards_implausible_disk_peak(tmp_path):
    """가드 발동: disk peak 대비 initial equity 함의 DD > 0.25 → stale peak 폐기, initial 재초기화."""
    path = str(tmp_path / "live_dd_peak.json")
    LiveDrawdownMonitor(persist_path=path).record_equity(20_000)  # disk peak=20000
    # initial equity 10000 → 함의 DD = (20000-10000)/20000 = 0.50 > 0.25 → 폐기
    mon = LiveDrawdownMonitor(persist_path=path, initial_peak=10_000)
    assert mon.state.peak == 10_000.0
    assert mon.current_dd_pct() == pytest.approx(0.0)  # 허위 dd 없음(허위 entry_only kill 방지)
    # 디스크도 새 peak 로 덮어써짐(재기동마다 가드 재발동 방지)
    with open(path, "r", encoding="utf-8") as f:
        assert float(json.load(f)["peak"]) == 10_000.0


def test_peak_sanity_guard_keeps_plausible_disk_peak(tmp_path):
    """가드 미발동: 함의 DD ≤ 0.25 → disk peak 유지(정상 재시작 복구)."""
    path = str(tmp_path / "live_dd_peak.json")
    LiveDrawdownMonitor(persist_path=path).record_equity(11_000)  # disk peak=11000
    # initial equity 9000 → 함의 DD = 2000/11000 ≈ 0.182 ≤ 0.25 → 유지
    mon = LiveDrawdownMonitor(persist_path=path, initial_peak=9_000)
    assert mon.state.peak == 11_000.0


def test_peak_sanity_guard_env_override(tmp_path, monkeypatch):
    """CRYPTO_DD_PEAK_SANITY_MAX 로 임계 조정 가능."""
    monkeypatch.setenv("CRYPTO_DD_PEAK_SANITY_MAX", "0.10")
    path = str(tmp_path / "live_dd_peak.json")
    LiveDrawdownMonitor(persist_path=path).record_equity(11_000)
    # 함의 DD ≈ 0.182 > 0.10 → 폐기
    mon = LiveDrawdownMonitor(persist_path=path, initial_peak=9_000)
    assert mon.state.peak == 9_000.0


def test_peak_sanity_guard_skipped_without_initial(tmp_path):
    """initial equity 없으면 비교 불가 → disk peak 그대로(가드 무발동)."""
    path = str(tmp_path / "live_dd_peak.json")
    LiveDrawdownMonitor(persist_path=path).record_equity(20_000)
    mon = LiveDrawdownMonitor(persist_path=path)
    assert mon.state.peak == 20_000.0


def test_reset_persists_new_peak(tmp_path):
    path = str(tmp_path / "live_dd_peak.json")
    mon = LiveDrawdownMonitor(persist_path=path)
    mon.record_equity(10_000)
    mon.reset(new_peak=9_000)
    with open(path, "r", encoding="utf-8") as f:
        assert float(json.load(f)["peak"]) == 9_000.0


# ── P3-⑤: current_dd_pct getter + active-monitor registry (v) fail-open ──

def test_current_dd_pct_none_before_peak():
    mon = LiveDrawdownMonitor()
    assert mon.current_dd_pct() is None  # peak 미형성 → None(fail-open)


def test_current_dd_pct_after_drawdown():
    mon = LiveDrawdownMonitor()
    mon.record_equity(10_000)
    mon.record_equity(9_000)
    assert mon.current_dd_pct() == pytest.approx(0.10)


def test_registry_fail_open_when_unregistered():
    register_active_monitor(None)
    try:
        assert get_current_dd_pct() is None
    finally:
        register_active_monitor(None)


def test_registry_returns_registered_dd():
    mon = LiveDrawdownMonitor()
    mon.record_equity(10_000)
    mon.record_equity(8_000)
    register_active_monitor(mon)
    try:
        assert get_current_dd_pct() == pytest.approx(0.20)
    finally:
        register_active_monitor(None)
