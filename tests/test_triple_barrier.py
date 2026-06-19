"""Tests for engine.execute.execution.triple_barrier — Lopez de Prado (2018).

⭐ 2026-05-23 cranky-wilbur Phase A.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from engine.execute.execution.base import Position, PositionSide, TradeStyle
from engine.execute.execution.triple_barrier import (
    evaluate_triple_barrier,
    get_max_hold_minutes,
    is_enabled,
    ExitDecision,
)


def _make_position(
    side: PositionSide = PositionSide.LONG,
    tp1: float | None = 66000.0,
    tp2: float | None = 67000.0,
    tp1_hit: bool = False,
    style: TradeStyle = TradeStyle.SCALP,
    opened_at: datetime | None = None,
) -> Position:
    return Position(
        symbol="BTCUSDT",
        quantity=0.1,
        entry_price=65000.0,
        leverage=3,
        side=side,
        stop_loss=64000.0,
        take_profit_1=tp1,
        take_profit_2=tp2,
        tp1_hit=tp1_hit,
        trade_style=style,
        opened_at=opened_at or datetime.now(timezone.utc),
    )


# ── TP1 ───────────────────────────────────────────────────────────────────────

def test_tp1_hit_long():
    """long: 현재가 ≥ TP1, tp1_hit=False → ExitDecision('tp1')."""
    pos = _make_position(tp1_hit=False)
    decision = evaluate_triple_barrier(pos, current_price=66100.0)
    assert decision is not None
    assert decision.reason == "tp1"
    assert decision.full_exit is False


def test_tp1_hit_short():
    """short: 현재가 ≤ TP1 → 'tp1'."""
    pos = _make_position(
        side=PositionSide.SHORT,
        tp1=64000.0, tp2=63000.0,
    )
    decision = evaluate_triple_barrier(pos, current_price=63900.0)
    assert decision is not None
    assert decision.reason == "tp1"


def test_tp1_skipped_when_partial_done():
    """partial_tp1_done=True → TP1 skip (중복 차단)."""
    pos = _make_position(tp1_hit=False)
    pos.partial_tp1_done = True
    decision = evaluate_triple_barrier(pos, current_price=66100.0)
    # TP2 평가 대상 아님 (tp1_hit=False) + TP1 skip → None
    assert decision is None or decision.reason != "tp1"


# ── TP2 ───────────────────────────────────────────────────────────────────────

def test_tp2_hit_after_tp1():
    """tp1_hit=True, 현재가 ≥ TP2 → 'tp2' full_exit."""
    pos = _make_position(tp1_hit=True)
    decision = evaluate_triple_barrier(pos, current_price=67100.0)
    assert decision is not None
    assert decision.reason == "tp2"
    assert decision.full_exit is True


def test_tp2_skipped_without_tp1():
    """tp1_hit=False → TP2 평가 skip (TP1 우선)."""
    pos = _make_position(tp1_hit=False)
    decision = evaluate_triple_barrier(pos, current_price=67500.0)
    # TP1 먼저 트리거 (66000 hit), TP2 아님
    assert decision is not None
    assert decision.reason == "tp1"


# ── Time stop ─────────────────────────────────────────────────────────────────

def test_time_stop_scalp_60min(monkeypatch):
    """scalp 60min 초과 → 'time_stop' full_exit."""
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SCALP_MIN", "60")
    opened = datetime.now(timezone.utc) - timedelta(minutes=65)
    pos = _make_position(
        style=TradeStyle.SCALP,
        opened_at=opened,
    )
    # TP1 미달 가격
    decision = evaluate_triple_barrier(pos, current_price=65100.0)
    assert decision is not None
    assert decision.reason == "time_stop"
    assert decision.full_exit is True


def test_time_stop_swing_1440min(monkeypatch):
    """swing 1440min 임계값 적용."""
    monkeypatch.setenv("CRYPTO_MAX_HOLD_SWING_MIN", "1440")
    assert get_max_hold_minutes(TradeStyle.SWING) == 1440
    opened = datetime.now(timezone.utc) - timedelta(minutes=1450)
    pos = _make_position(
        style=TradeStyle.SWING,
        opened_at=opened,
    )
    decision = evaluate_triple_barrier(pos, current_price=65100.0)
    assert decision is not None
    assert decision.reason == "time_stop"


def test_max_hold_day_240min(monkeypatch):
    """TF_STYLE_SR_REDESIGN P3: DAY → 240min (그동안 dead-code 였던 get_max_hold_day_minutes 배선).

    DAY 가 scalp-60 을 상속하던 갭 해소 — day-leverage(8/6/4)와 타임스톱 정합.
    """
    monkeypatch.delenv("CRYPTO_MAX_HOLD_DAY_MIN", raising=False)
    assert get_max_hold_minutes(TradeStyle.DAY) == 240
    # env override 도 동작
    monkeypatch.setenv("CRYPTO_MAX_HOLD_DAY_MIN", "180")
    assert get_max_hold_minutes(TradeStyle.DAY) == 180


def test_max_hold_scalp_swing_unchanged_by_day_wiring(monkeypatch):
    """DAY 배선이 scalp/swing 매핑을 안 건드림(byte-identical)."""
    monkeypatch.delenv("CRYPTO_MAX_HOLD_SCALP_MIN", raising=False)
    monkeypatch.delenv("CRYPTO_MAX_HOLD_SWING_MIN", raising=False)
    assert get_max_hold_minutes(TradeStyle.SCALP) == 60
    assert get_max_hold_minutes(TradeStyle.SWING) == 1440


def test_time_stop_day_uses_240(monkeypatch):
    """DAY 포지션: 120분 보유 < 240 → time_stop 미발화(scalp 60 이었으면 발화했을 것)."""
    monkeypatch.delenv("CRYPTO_MAX_HOLD_DAY_MIN", raising=False)
    pos = _make_position(style=TradeStyle.DAY)
    # 120분: scalp(60)이면 due, day(240)면 not-due — DAY 분기 확인
    decision = evaluate_triple_barrier(pos, current_price=65100.0, holding_minutes=120)
    assert decision is None or decision.reason != "time_stop"
    # 250분: day(240) 초과 → due
    decision2 = evaluate_triple_barrier(pos, current_price=65100.0, holding_minutes=250)
    assert decision2 is not None and decision2.reason == "time_stop"


def test_time_stop_not_triggered():
    """보유시간 < max_hold → None (또는 TP1/TP2)."""
    pos = _make_position(opened_at=datetime.now(timezone.utc))
    # TP1 미달 가격
    decision = evaluate_triple_barrier(pos, current_price=65100.0, holding_minutes=10)
    assert decision is None


def test_time_stop_explicit_holding_minutes():
    """holding_minutes 인자로 직접 전달 시 opened_at 무시."""
    pos = _make_position()
    decision = evaluate_triple_barrier(
        pos, current_price=65100.0, holding_minutes=120,
    )
    # 120 >= scalp 60 → time_stop
    assert decision is not None
    assert decision.reason == "time_stop"


# ── Disabled ──────────────────────────────────────────────────────────────────

def test_disabled(monkeypatch):
    """CRYPTO_TRIPLE_BARRIER_ENABLED=0 → None."""
    monkeypatch.setenv("CRYPTO_TRIPLE_BARRIER_ENABLED", "0")
    assert is_enabled() is False
    pos = _make_position()
    decision = evaluate_triple_barrier(pos, current_price=67500.0)
    assert decision is None


def test_invalid_current_price():
    """current_price <= 0 → None."""
    pos = _make_position()
    assert evaluate_triple_barrier(pos, current_price=0) is None
    assert evaluate_triple_barrier(pos, current_price=-100) is None
