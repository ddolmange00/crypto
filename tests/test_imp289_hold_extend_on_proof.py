"""IMP-289 (2026-06-01): Option C — 입증기반 hold-time 확장.

per-engine native horizon(짧은 고삐)으로 시작 → SWING + 입증 시 swing horizon 확장.
"누군가 day가 입증되면 스윙처럼" (주인님 결정).
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from engine.execute.execution.base import Position, PositionSide, TradeStyle
from engine.execute.execution import triple_barrier as tb


def _pos(*, engine="Day15m", style=TradeStyle.SWING, tp1_hit=False, promoted_at=None):
    return Position(
        symbol="BTCUSDT", quantity=0.01, entry_price=100000.0, leverage=5,
        side=PositionSide.LONG, stop_loss=98000.0,
        signal_engine=engine, trade_style=style,
        tp1_hit=tp1_hit, promoted_at=promoted_at,
    )


@pytest.fixture(autouse=True)
def _per_engine_on(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_TB_EXTEND_ON_PROOF", "1")
    monkeypatch.delenv("CRYPTO_TB_PROOF_R", raising=False)
    monkeypatch.delenv("CRYPTO_MAX_HOLD_DAY_15M_MIN", raising=False)
    monkeypatch.delenv("CRYPTO_MAX_HOLD_SWING_MIN", raising=False)


def test_unproven_day_swing_uses_native_horizon():
    # Day15m SWING, 미입증 → native 60min (24h 아님)
    assert tb.resolve_max_hold(_pos(), favorable_r=0.0) == 60


def test_tp1_hit_extends_to_swing():
    assert tb.resolve_max_hold(_pos(tp1_hit=True), favorable_r=0.0) == 1440


def test_promoted_extends_to_swing():
    p = _pos(promoted_at=datetime.now(timezone.utc))
    assert tb.resolve_max_hold(p, favorable_r=0.0) == 1440


def test_favorable_r_above_threshold_extends():
    assert tb.resolve_max_hold(_pos(), favorable_r=0.6) == 1440


def test_favorable_r_below_threshold_stays_native():
    assert tb.resolve_max_hold(_pos(), favorable_r=0.4) == 60


def test_favorable_r_none_unproven_stays_native():
    assert tb.resolve_max_hold(_pos(), favorable_r=None) == 60


def test_scalp_style_not_extended(monkeypatch):
    # Scalp1m, trade_style SCALP → 입증돼도 확장 X (native 2min 유지)
    p = _pos(engine="Scalp1m", style=TradeStyle.SCALP, tp1_hit=True)
    assert tb.resolve_max_hold(p, favorable_r=5.0) == 2


def test_extend_off_stays_native(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_EXTEND_ON_PROOF", "0")
    assert tb.resolve_max_hold(_pos(tp1_hit=True), favorable_r=5.0) == 60


def test_per_engine_off_uses_style(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_PER_ENGINE_ENABLED", "0")
    # per-engine OFF → style SWING = 1440 (입증 무관, 기존 동작)
    assert tb.resolve_max_hold(_pos()) == 1440


def test_promoted_day_engine_bugfix(monkeypatch):
    """기존 결함 해결: per-engine ON 이 진짜 승격의 시간연장을 막던 문제.
    Day15m 승격(promoted_at) → 60min 고정이 아니라 1440 확장."""
    p = _pos(engine="Day15m", style=TradeStyle.SWING,
             promoted_at=datetime.now(timezone.utc))
    assert tb.resolve_max_hold(p, favorable_r=0.0) == 1440


def test_custom_proof_r_threshold(monkeypatch):
    monkeypatch.setenv("CRYPTO_TB_PROOF_R", "1.0")
    assert tb.resolve_max_hold(_pos(), favorable_r=0.8) == 60   # 0.8 < 1.0 → native
    assert tb.resolve_max_hold(_pos(), favorable_r=1.2) == 1440  # 1.2 ≥ 1.0 → swing
