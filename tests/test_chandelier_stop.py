"""Tests for engine.execution.chandelier_stop — Chuck Le Beau (1990) trailing SL.

⭐ 2026-05-23 cranky-wilbur Phase A.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from engine.execution.base import Position, PositionSide, TradeStyle
from engine.execution.chandelier_stop import (
    apply_chandelier_trailing,
    compute_chandelier_sl,
    update_position_sl_ratchet,
    update_recent_extreme,
    is_enabled,
    get_atr_mult,
)


def _make_position(side: PositionSide, entry: float, sl: float | None = None) -> Position:
    return Position(
        symbol="BTCUSDT",
        quantity=0.1,
        entry_price=entry,
        leverage=3,
        side=side,
        stop_loss=sl,
        opened_at=datetime.now(timezone.utc),
        trade_style=TradeStyle.SCALP,
    )


# ── compute_chandelier_sl ─────────────────────────────────────────────────────

def test_compute_chandelier_sl_long():
    """long SL = recent_high - atr × multiplier."""
    sl = compute_chandelier_sl("long", recent_extreme=66000.0, atr=200.0, multiplier=3.0)
    assert sl == pytest.approx(66000.0 - 200.0 * 3.0)  # 65400


def test_compute_chandelier_sl_short():
    """short SL = recent_low + atr × multiplier."""
    sl = compute_chandelier_sl("short", recent_extreme=64000.0, atr=200.0, multiplier=3.0)
    assert sl == pytest.approx(64000.0 + 200.0 * 3.0)  # 64600


def test_compute_chandelier_sl_invalid_inputs():
    """잘못된 입력 → None."""
    assert compute_chandelier_sl("long", 0, 200, 3) is None
    assert compute_chandelier_sl("long", 66000, -10, 3) is None
    assert compute_chandelier_sl("long", 66000, 200, 0) is None
    assert compute_chandelier_sl("invalid", 66000, 200, 3) is None
    assert compute_chandelier_sl("long", None, 200, 3) is None  # type: ignore[arg-type]


# ── update_recent_extreme ─────────────────────────────────────────────────────

def test_recent_high_ratchet_up_only():
    """long: recent_high는 상향만 (가격 하락해도 유지)."""
    pos = _make_position(PositionSide.LONG, entry=65000.0)
    assert pos.recent_high is None
    update_recent_extreme(pos, 66000.0)
    assert pos.recent_high == 66000.0
    update_recent_extreme(pos, 65500.0)  # 하락
    assert pos.recent_high == 66000.0    # 유지
    update_recent_extreme(pos, 66500.0)  # 신고가
    assert pos.recent_high == 66500.0


def test_recent_low_ratchet_down_only():
    """short: recent_low는 하향만 (가격 상승해도 유지)."""
    pos = _make_position(PositionSide.SHORT, entry=65000.0)
    update_recent_extreme(pos, 64000.0)
    assert pos.recent_low == 64000.0
    update_recent_extreme(pos, 64500.0)  # 상승
    assert pos.recent_low == 64000.0     # 유지
    update_recent_extreme(pos, 63500.0)  # 신저가
    assert pos.recent_low == 63500.0


# ── update_position_sl_ratchet ────────────────────────────────────────────────

def test_sl_ratchet_long_only_upward():
    """long SL: 상향만 허용 (BE 보존)."""
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    # 상향 시도 → 적용
    assert update_position_sl_ratchet(pos, 64500.0) is True
    assert pos.stop_loss == 64500.0
    # 하향 시도 → 거부
    assert update_position_sl_ratchet(pos, 64200.0) is False
    assert pos.stop_loss == 64500.0


def test_sl_ratchet_short_only_downward():
    """short SL: 하향만 허용."""
    pos = _make_position(PositionSide.SHORT, entry=65000.0, sl=66000.0)
    assert update_position_sl_ratchet(pos, 65500.0) is True
    assert pos.stop_loss == 65500.0
    # 상향 시도 (short에서 SL이 entry보다 위 → 불리) → 거부
    assert update_position_sl_ratchet(pos, 65800.0) is False
    assert pos.stop_loss == 65500.0


def test_sl_ratchet_initial_sl_none():
    """SL이 None인 포지션 → 첫 값 그대로 적용."""
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=None)
    assert update_position_sl_ratchet(pos, 64500.0) is True
    assert pos.stop_loss == 64500.0


def test_sl_ratchet_invalid_sl():
    """NaN / 0 / 음수 SL → 거부."""
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    assert update_position_sl_ratchet(pos, 0) is False
    assert update_position_sl_ratchet(pos, -100) is False
    assert update_position_sl_ratchet(pos, None) is False  # type: ignore[arg-type]
    assert pos.stop_loss == 64000.0


# ── apply_chandelier_trailing (통합) ──────────────────────────────────────────

def test_apply_trailing_long_ratchet_up(monkeypatch):
    """long: 가격 상승 → SL ratchet up."""
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CHANDELIER_ATR_MULT", "3.0")
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    # 가격 66000, ATR=200 → SL = 66000 - 600 = 65400 (entry 위, BE보다 위)
    ratcheted = apply_chandelier_trailing(pos, mark_price=66000.0, atr=200.0)
    assert ratcheted is True
    assert pos.stop_loss == pytest.approx(65400.0)
    assert pos.recent_high == 66000.0


def test_apply_trailing_short_ratchet_down(monkeypatch):
    """short: 가격 하락 → SL ratchet down."""
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CHANDELIER_ATR_MULT", "3.0")
    pos = _make_position(PositionSide.SHORT, entry=65000.0, sl=66000.0)
    # 가격 64000, ATR=200 → SL = 64000 + 600 = 64600
    ratcheted = apply_chandelier_trailing(pos, mark_price=64000.0, atr=200.0)
    assert ratcheted is True
    assert pos.stop_loss == pytest.approx(64600.0)


def test_apply_trailing_atr_mult_3_0_default(monkeypatch):
    """default ATR×3.0 적용 (env 미설정)."""
    monkeypatch.delenv("CRYPTO_CHANDELIER_ATR_MULT", raising=False)
    assert get_atr_mult() == 3.0
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    apply_chandelier_trailing(pos, mark_price=66000.0, atr=100.0)
    # SL = 66000 - 100*3 = 65700
    assert pos.stop_loss == pytest.approx(65700.0)


def test_apply_trailing_no_downward_long(monkeypatch):
    """long: 한번 상향한 SL은 가격 풀백 시 유지."""
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CHANDELIER_ATR_MULT", "3.0")
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    apply_chandelier_trailing(pos, mark_price=66000.0, atr=200.0)
    sl_high_water = pos.stop_loss
    assert sl_high_water == pytest.approx(65400.0)
    # 가격 풀백 (65500) → recent_high 유지(66000) → 동일 SL
    apply_chandelier_trailing(pos, mark_price=65500.0, atr=200.0)
    assert pos.stop_loss == sl_high_water  # 변화 없음


def test_apply_trailing_disabled(monkeypatch):
    """CRYPTO_CHANDELIER_ENABLED=0 → no-op."""
    monkeypatch.setenv("CRYPTO_CHANDELIER_ENABLED", "0")
    assert is_enabled() is False
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    ratcheted = apply_chandelier_trailing(pos, mark_price=66000.0, atr=200.0)
    assert ratcheted is False
    assert pos.stop_loss == 64000.0  # 변화 없음


def test_apply_trailing_no_atr():
    """ATR=None → no-op (안전)."""
    pos = _make_position(PositionSide.LONG, entry=65000.0, sl=64000.0)
    ratcheted = apply_chandelier_trailing(pos, mark_price=66000.0, atr=None)
    assert ratcheted is False
    assert pos.stop_loss == 64000.0
