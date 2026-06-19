"""Tests for engine.execute.execution.partial_exit — Van Tharp position sizing.

⭐ 2026-05-23 cranky-wilbur Phase A.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from engine.execute.execution.base import Position, PositionSide, TradeStyle
from engine.execute.execution.partial_exit import (
    apply_partial_tp1,
    mark_partial_tp1_done,
    get_partial_pct,
    is_enabled,
    ExitAction,
)


def _make_position(
    side: PositionSide = PositionSide.LONG,
    qty: float = 1.0,
    entry: float = 65000.0,
    sl: float = 64000.0,
    tp1: float | None = 66000.0,
    partial_tp1_done: bool = False,
) -> Position:
    return Position(
        symbol="BTCUSDT",
        quantity=qty,
        entry_price=entry,
        leverage=3,
        side=side,
        stop_loss=sl,
        take_profit_1=tp1,
        take_profit_2=67000.0,
        partial_tp1_done=partial_tp1_done,
        opened_at=datetime.now(timezone.utc),
        trade_style=TradeStyle.SCALP,
    )


# ── apply_partial_tp1 ─────────────────────────────────────────────────────────

def test_partial_tp1_30pct_long(monkeypatch):
    """long: TP1 hit, partial_tp1_done=False → 30% 익절 + fee-aware secured BE."""
    monkeypatch.setenv("CRYPTO_PARTIAL_TP1_PCT", "0.30")
    monkeypatch.setenv("CRYPTO_PARTIAL_TP1_ENABLED", "1")
    pos = _make_position(qty=1.0)
    action = apply_partial_tp1(pos, current_price=66100.0)
    assert action is not None
    assert isinstance(action, ExitAction)
    assert action.exit_qty == pytest.approx(0.30)
    assert action.new_sl == 65200.0  # fee-aware secured BE: entry + 0.2R
    assert action.reason == "partial_tp1"
    assert action.side == "long"


def test_partial_tp1_30pct_short(monkeypatch):
    """short: TP1 hit (current <= TP1) → 30% 익절."""
    monkeypatch.setenv("CRYPTO_PARTIAL_TP1_PCT", "0.30")
    pos = _make_position(side=PositionSide.SHORT, qty=2.0, sl=66000.0, tp1=64000.0)
    action = apply_partial_tp1(pos, current_price=63900.0)
    assert action is not None
    assert action.exit_qty == pytest.approx(0.60)  # 2.0 × 0.30
    assert action.new_sl == 64800.0  # fee-aware secured BE: entry - 0.2R
    assert action.side == "short"


def test_partial_tp1_sl_moved_to_be(monkeypatch):
    """mark_partial_tp1_done 호출 후 SL = fee-aware secured BE."""
    pos = _make_position(qty=1.0)
    action = apply_partial_tp1(pos, current_price=66100.0)
    assert action is not None
    # 호출자가 broker 주문 체결 후 mark_partial_tp1_done 호출
    mark_partial_tp1_done(pos)
    assert pos.partial_tp1_done is True
    assert pos.tp1_hit is True
    assert pos.stop_loss == 65200.0


def test_partial_tp1_fee_aware_new_sl(monkeypatch):
    """Standalone partial TP1 helper returns secured BE when fee-aware is enabled."""
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    monkeypatch.setenv("FEE_RATE", "0.0004")
    monkeypatch.setenv("SLIPPAGE_BPS", "1.0")
    pos = _make_position(qty=1.0, entry=65000.0, sl=64000.0)
    action = apply_partial_tp1(pos, current_price=66100.0)
    assert action is not None
    assert action.new_sl == pytest.approx(65200.0)
    mark_partial_tp1_done(pos)
    assert pos.stop_loss == pytest.approx(65200.0)


def test_partial_tp1_fee_aware_short_new_sl(monkeypatch):
    """SHORT standalone partial TP1 helper secures below-entry BE."""
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    monkeypatch.setenv("FEE_RATE", "0.0004")
    monkeypatch.setenv("SLIPPAGE_BPS", "1.0")
    pos = _make_position(
        side=PositionSide.SHORT,
        qty=2.0,
        entry=65000.0,
        sl=66000.0,
        tp1=64000.0,
    )
    action = apply_partial_tp1(pos, current_price=63900.0)
    assert action is not None
    assert action.new_sl == pytest.approx(64800.0)


def test_partial_tp1_flag_blocks_duplicate(monkeypatch):
    """partial_tp1_done=True → 두 번째 호출 시 None (중복 차단)."""
    pos = _make_position(qty=1.0, partial_tp1_done=True)
    action = apply_partial_tp1(pos, current_price=66100.0)
    assert action is None


def test_partial_tp1_not_yet_hit(monkeypatch):
    """현재가 < TP1 (long) → None."""
    pos = _make_position(qty=1.0)
    action = apply_partial_tp1(pos, current_price=65500.0)
    assert action is None


def test_partial_tp1_disabled(monkeypatch):
    """CRYPTO_PARTIAL_TP1_ENABLED=0 → None."""
    monkeypatch.setenv("CRYPTO_PARTIAL_TP1_ENABLED", "0")
    assert is_enabled() is False
    pos = _make_position(qty=1.0)
    action = apply_partial_tp1(pos, current_price=66100.0)
    assert action is None


def test_partial_tp1_no_tp1():
    """take_profit_1=None → None."""
    pos = _make_position(qty=1.0, tp1=None)
    action = apply_partial_tp1(pos, current_price=66100.0)
    assert action is None


def test_partial_tp1_custom_pct(monkeypatch):
    """env CRYPTO_PARTIAL_TP1_PCT=0.50 → 50% 익절."""
    monkeypatch.setenv("CRYPTO_PARTIAL_TP1_PCT", "0.50")
    assert get_partial_pct() == 0.50
    pos = _make_position(qty=1.0)
    action = apply_partial_tp1(pos, current_price=66100.0)
    assert action is not None
    assert action.exit_qty == pytest.approx(0.50)


def test_partial_tp1_invalid_pct_fallback(monkeypatch):
    """env 값 비정상 (음수/1초과) → default 0.30."""
    monkeypatch.setenv("CRYPTO_PARTIAL_TP1_PCT", "1.5")
    assert get_partial_pct() == 0.30
    monkeypatch.setenv("CRYPTO_PARTIAL_TP1_PCT", "-0.1")
    assert get_partial_pct() == 0.30


def test_partial_tp1_invalid_price(monkeypatch):
    """current_price <= 0 → None."""
    pos = _make_position(qty=1.0)
    assert apply_partial_tp1(pos, current_price=0) is None
    assert apply_partial_tp1(pos, current_price=-100) is None
