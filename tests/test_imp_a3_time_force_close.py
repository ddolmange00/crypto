"""IMP-A3 — 엔진별 분봉 세분화 시간 force-close 테스트.

CLAUDE.md §0-E 5단계 표준 프로세스 step 4: 옵션 ON/OFF 양쪽 동작 검증.

매핑 (default):
  Scalp1m → 2 min
  Scalp3m → 10 min
  Day5m   → 20 min
  Day15m  → 60 min

per-engine OFF (default) 시 기존 style 기반 동작 그대로 유지.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest

from engine.execution import triple_barrier as _tb
from engine.execution.base import Position, PositionSide, TradeStyle


def _make_pos(
    engine_name: str = "",
    style: TradeStyle = TradeStyle.SCALP,
    opened_minutes_ago: int = 0,
    tp1_hit: bool = False,
) -> Position:
    opened = datetime.now(timezone.utc) - timedelta(minutes=opened_minutes_ago)
    pos = Position(
        symbol="BTCUSDT",
        quantity=0.01,
        entry_price=100_000.0,
        leverage=3,
        side=PositionSide.LONG,
        stop_loss=99_000.0,
        take_profit_1=101_000.0,
        take_profit_2=102_000.0,
        trade_style=style,
        opened_at=opened,
        signal_engine=engine_name,
    )
    pos.tp1_hit = tp1_hit
    return pos


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    """각 테스트 격리 — IMP-A3 env vars 모두 unset."""
    for key in (
        "CRYPTO_TB_PER_ENGINE_ENABLED",
        "CRYPTO_TRIPLE_BARRIER_ENABLED",
        "CRYPTO_MAX_HOLD_SCALP_1M_MIN",
        "CRYPTO_MAX_HOLD_SCALP_3M_MIN",
        "CRYPTO_MAX_HOLD_DAY_5M_MIN",
        "CRYPTO_MAX_HOLD_DAY_15M_MIN",
        "CRYPTO_MAX_HOLD_SCALP_MIN",
        "CRYPTO_MAX_HOLD_SWING_MIN",
    ):
        monkeypatch.delenv(key, raising=False)


def test_per_engine_default_off_fallback_to_style():
    """per_engine_enabled OFF (default) → 엔진 이름 무시, style 매핑 사용."""
    pos = _make_pos(engine_name="Scalp1m", style=TradeStyle.SCALP)
    # default 스타일 매핑: scalp=60min
    assert _tb.resolve_max_hold(pos) == 60


def test_per_engine_off_explicit():
    pos = _make_pos(engine_name="Scalp1m")
    os.environ["CRYPTO_TB_PER_ENGINE_ENABLED"] = "0"
    assert _tb.resolve_max_hold(pos) == 60


def test_per_engine_on_scalp1m_uses_2min(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    pos = _make_pos(engine_name="Scalp1m")
    assert _tb.resolve_max_hold(pos) == 2


def test_per_engine_on_scalp3m_uses_10min(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    pos = _make_pos(engine_name="Scalp3m")
    assert _tb.resolve_max_hold(pos) == 10


def test_per_engine_on_day5m_uses_20min(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    pos = _make_pos(engine_name="Day5m")
    assert _tb.resolve_max_hold(pos) == 20


def test_per_engine_on_day15m_uses_60min(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    pos = _make_pos(engine_name="Day15m")
    assert _tb.resolve_max_hold(pos) == 60


def test_per_engine_on_unknown_engine_fallback_to_style(monkeypatch):
    """매핑 없는 엔진 → style 매핑 fallback."""
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    pos = _make_pos(engine_name="TrendPullback", style=TradeStyle.SWING)
    # SWING style → 1440min default
    assert _tb.resolve_max_hold(pos) == 1440


def test_per_engine_on_empty_engine_fallback_to_style(monkeypatch):
    """엔진 이름 빈 문자열 → style 매핑 fallback."""
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    pos = _make_pos(engine_name="", style=TradeStyle.SCALP)
    assert _tb.resolve_max_hold(pos) == 60


def test_env_override_scalp1m(monkeypatch):
    """env var 로 default 값 override."""
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SCALP_1M_MIN", "5")
    pos = _make_pos(engine_name="Scalp1m")
    assert _tb.resolve_max_hold(pos) == 5


def test_evaluate_triggers_time_stop_per_engine_scalp1m(monkeypatch):
    """end-to-end: per_engine ON 시 Scalp1m 3분 보유면 time_stop 발화."""
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    pos = _make_pos(engine_name="Scalp1m", opened_minutes_ago=3)
    decision = _tb.evaluate_triple_barrier(pos, current_price=100_500.0)
    assert decision is not None
    assert decision.reason == "time_stop"
    assert "Scalp1m" not in decision.detail  # style 표시
    assert "max_hold 2min" in decision.detail


def test_evaluate_no_time_stop_per_engine_scalp1m_within_window(monkeypatch):
    """per_engine ON 시 1분 보유는 미발화."""
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    pos = _make_pos(engine_name="Scalp1m", opened_minutes_ago=1)
    decision = _tb.evaluate_triple_barrier(pos, current_price=100_500.0)
    assert decision is None  # 1 < 2


def test_evaluate_legacy_scalp_default_60min_no_stop_at_3min(monkeypatch):
    """per_engine OFF (default) — 3분 보유는 미발화 (scalp=60min)."""
    monkeypatch.delenv("CRYPTO_TB_PER_ENGINE_ENABLED", raising=False)
    pos = _make_pos(engine_name="Scalp1m", opened_minutes_ago=3)
    decision = _tb.evaluate_triple_barrier(pos, current_price=100_500.0)
    assert decision is None


def test_triple_barrier_master_off_disables_all(monkeypatch):
    """마스터 스위치 OFF → 모든 평가 skip."""
    monkeypatch.setenv("CRYPTO_TRIPLE_BARRIER_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    pos = _make_pos(engine_name="Scalp1m", opened_minutes_ago=10)
    decision = _tb.evaluate_triple_barrier(pos, current_price=100_500.0)
    assert decision is None


def test_get_max_hold_for_engine_returns_none_for_unmapped():
    assert _tb.get_max_hold_for_engine("TrendPullback") is None
    assert _tb.get_max_hold_for_engine("") is None
    assert _tb.get_max_hold_for_engine(None) is None


def test_get_max_hold_for_engine_returns_default_for_mapped():
    assert _tb.get_max_hold_for_engine("Scalp1m") == 2
    assert _tb.get_max_hold_for_engine("Scalp3m") == 10
    assert _tb.get_max_hold_for_engine("Day5m") == 20
    assert _tb.get_max_hold_for_engine("Day15m") == 60
