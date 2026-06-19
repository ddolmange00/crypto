"""IMP-061: R-based BreakEven SL trigger — pure unit tests.

IMP-BE-AWARE (2026-05-26) tests appended at the bottom: verify that the
fee/slippage-aware secured-BE offset is correctly default-ON, that the
fee_offset / r_offset selection takes the larger of the two, that LONG/SHORT
direction is preserved, and that legacy ``stop_loss == entry_price`` behaviour
is fully restored when the feature is disabled.
"""
from __future__ import annotations

import pytest

from engine.execute.execution.base import Position, PositionSide
from engine.execute.execution.breakeven_r import (
    apply_breakeven_r,
    compute_be_offset,
    compute_r_multiple,
    fee_aware_enabled,
    is_enabled,
    should_move_to_breakeven,
    trigger_multiple,
)

@pytest.fixture(autouse=True)
def _isolate_exit_profile(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_PROFILE_ENABLED", "0")


def _long(entry=100.0, sl=98.0, quantity=1.0) -> Position:
    p = Position(
        symbol="BTCUSDT", quantity=quantity, entry_price=entry, leverage=1,
        side=PositionSide.LONG, stop_loss=sl,
    )
    # __post_init__ copies stop_loss → initial_stop_loss.
    assert p.initial_stop_loss == sl
    return p


def _short(entry=100.0, sl=102.0, quantity=1.0) -> Position:
    p = Position(
        symbol="BTCUSDT", quantity=quantity, entry_price=entry, leverage=1,
        side=PositionSide.SHORT, stop_loss=sl,
    )
    assert p.initial_stop_loss == sl
    return p


# ── env toggle ────────────────────────────────────────────────────────

def test_default_enabled(monkeypatch):
    monkeypatch.delenv("CRYPTO_BREAKEVEN_R_ENABLED", raising=False)
    assert is_enabled() is True


@pytest.mark.parametrize("val", ["1", "true", "on", "yes"])
def test_enabled_truthy(monkeypatch, val):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", val)
    assert is_enabled() is True


def test_default_multiple(monkeypatch):
    monkeypatch.delenv("CRYPTO_BREAKEVEN_R_MULTIPLE", raising=False)
    assert trigger_multiple() == 1.0


def test_invalid_multiple_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_MULTIPLE", "bogus")
    assert trigger_multiple() == 1.0


def test_negative_multiple_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_MULTIPLE", "-1.5")
    assert trigger_multiple() == 1.0


# ── compute_r_multiple ────────────────────────────────────────────────

def test_compute_r_long():
    p = _long(entry=100.0, sl=98.0)
    # +2 price = +1R (risk = 2)
    assert compute_r_multiple(p, 102.0) == pytest.approx(1.0)
    assert compute_r_multiple(p, 104.0) == pytest.approx(2.0)


def test_compute_r_short():
    p = _short(entry=100.0, sl=102.0)
    assert compute_r_multiple(p, 98.0) == pytest.approx(1.0)
    assert compute_r_multiple(p, 96.0) == pytest.approx(2.0)


def test_compute_r_returns_none_without_initial_sl():
    p = _long(entry=100.0, sl=98.0)
    p.initial_stop_loss = None  # simulate legacy position
    assert compute_r_multiple(p, 102.0) is None


def test_compute_r_zero_risk_returns_none():
    p = _long(entry=100.0, sl=100.0)  # zero risk → undefined R
    assert compute_r_multiple(p, 102.0) is None


# ── apply_breakeven_r ─────────────────────────────────────────────────

def test_no_op_when_disabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "0")
    p = _long()
    assert apply_breakeven_r(p, 110.0) is False
    assert p.stop_loss == 98.0
    assert p.be_moved_by_r is False


def test_moves_sl_to_entry_at_1r_long(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_MULTIPLE", "1.0")
    p = _long(entry=100.0, sl=98.0)
    assert apply_breakeven_r(p, 102.0) is True
    assert p.stop_loss == 100.0
    assert p.be_moved_by_r is True


def test_moves_sl_to_entry_at_1r_short(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "0")
    p = _short(entry=100.0, sl=102.0)
    assert apply_breakeven_r(p, 98.0) is True
    assert p.stop_loss == 100.0
    assert p.be_moved_by_r is True


def test_does_not_fire_below_threshold(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_MULTIPLE", "1.0")
    p = _long(entry=100.0, sl=98.0)
    # +1 price = +0.5R → no trigger.
    assert apply_breakeven_r(p, 101.0) is False
    assert p.stop_loss == 98.0


def test_idempotent_no_double_fire(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "0")
    p = _long(entry=100.0, sl=98.0)
    apply_breakeven_r(p, 105.0)
    # Subsequent calls must not move SL further or re-fire.
    p.stop_loss = 99.5  # imagine chandelier trail moved SL up a bit later.
    assert apply_breakeven_r(p, 110.0) is False
    assert p.stop_loss == 99.5


def test_skip_when_sl_already_at_or_better_than_entry(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "0")
    p = _long(entry=100.0, sl=98.0)
    # Imagine partial_exit.mark_partial_tp1_done already moved SL=entry.
    p.stop_loss = 100.0
    assert apply_breakeven_r(p, 110.0) is False
    assert p.be_moved_by_r is False  # not our action


def test_higher_threshold_2r(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_MULTIPLE", "2.0")
    p = _long(entry=100.0, sl=98.0)
    assert apply_breakeven_r(p, 102.0) is False  # only +1R
    assert apply_breakeven_r(p, 104.0) is True   # +2R
    assert p.stop_loss == 100.0


# ── Position dataclass integration ────────────────────────────────────

def test_position_post_init_copies_initial_sl():
    p = Position(
        symbol="ETHUSDT", quantity=1.0, entry_price=3000.0, leverage=1,
        side=PositionSide.LONG, stop_loss=2900.0,
    )
    assert p.initial_stop_loss == 2900.0
    assert p.be_moved_by_r is False


def test_position_post_init_no_overwrite_if_provided():
    p = Position(
        symbol="ETHUSDT", quantity=1.0, entry_price=3000.0, leverage=1,
        side=PositionSide.LONG, stop_loss=2950.0,
        initial_stop_loss=2900.0,
    )
    assert p.initial_stop_loss == 2900.0  # preserved


def test_position_post_init_handles_none_sl():
    p = Position(
        symbol="ETHUSDT", quantity=1.0, entry_price=3000.0, leverage=1,
        side=PositionSide.LONG, stop_loss=None,
    )
    assert p.initial_stop_loss is None


# ─────────────────────────────────────────────────────────────────────────
# IMP-BE-AWARE — Fee/slippage-aware secured breakeven (default ON, 2026-05-26)
# ─────────────────────────────────────────────────────────────────────────

def _clear_be_aware_env(monkeypatch):
    """Reset all IMP-BE-AWARE env vars so each test starts from default."""
    for key in (
        "CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED",
        "CRYPTO_BREAKEVEN_BUFFER_R",
        "CRYPTO_BREAKEVEN_FEE_BUFFER_MULT",
        "FEE_RATE",
        "SLIPPAGE_BPS",
    ):
        monkeypatch.delenv(key, raising=False)


def test_fee_aware_default_enabled(monkeypatch):
    _clear_be_aware_env(monkeypatch)
    assert fee_aware_enabled() is True


@pytest.mark.parametrize("val", ["1", "true", "on", "yes"])
def test_fee_aware_enabled_truthy(monkeypatch, val):
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", val)
    assert fee_aware_enabled() is True


def test_compute_be_offset_default_secures_profit(monkeypatch):
    _clear_be_aware_env(monkeypatch)
    p = _long(entry=100.0, sl=98.0)
    assert compute_be_offset(p) == pytest.approx(0.40)


def test_compute_be_offset_r_dominates_default(monkeypatch):
    """Default settings: r_offset (0.2 × 2 = 0.40) > fee_offset (0.10)."""
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    p = _long(entry=100.0, sl=98.0)  # risk_dist = 2.0
    # fee_offset = (2·0.0004 + 2·0.0001) · 100 · 1.0 = 0.0010 · 100 = 0.10
    # r_offset   = 0.2 · 2.0 = 0.40 → max = 0.40
    assert compute_be_offset(p) == pytest.approx(0.40)


def test_compute_be_offset_fee_dominates_when_risk_tiny(monkeypatch):
    """Tight stop → r_offset shrinks, fee_offset takes over."""
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    p = _long(entry=100.0, sl=99.9)  # risk_dist = 0.1
    # fee_offset = 0.0010 · 100 · 1.0 = 0.10
    # r_offset   = 0.2 · 0.1 = 0.02 → max = 0.10
    assert compute_be_offset(p) == pytest.approx(0.10)


def test_compute_be_offset_buffer_r_zero_uses_only_fee(monkeypatch):
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_BUFFER_R", "0")
    p = _long(entry=100.0, sl=98.0)
    # r_offset = 0 → only fee_offset = 0.10
    assert compute_be_offset(p) == pytest.approx(0.10)


def test_compute_be_offset_fee_mult_zero_uses_only_r(monkeypatch):
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_BUFFER_MULT", "0")
    p = _long(entry=100.0, sl=98.0)
    # fee_offset = 0 → only r_offset = 0.4
    assert compute_be_offset(p) == pytest.approx(0.40)


def test_compute_be_offset_both_zero_returns_zero(monkeypatch):
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_BUFFER_R", "0")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_BUFFER_MULT", "0")
    p = _long(entry=100.0, sl=98.0)
    assert compute_be_offset(p) == 0.0


def test_compute_be_offset_safe_when_initial_sl_none(monkeypatch):
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    p = _long(entry=100.0, sl=98.0)
    p.initial_stop_loss = None  # legacy position without initial SL
    # safe fallback → 0 (preserves legacy exact-entry BE)
    assert compute_be_offset(p) == 0.0


def test_compute_be_offset_safe_when_entry_invalid(monkeypatch):
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    p = _long(entry=100.0, sl=98.0)
    p.entry_price = 0.0  # malformed position
    assert compute_be_offset(p) == 0.0


def test_apply_be_legacy_exact_entry_when_disabled(monkeypatch):
    """Explicit OFF rollback → legacy behaviour: SL == entry exactly."""
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "0")
    p = _long(entry=100.0, sl=98.0)
    assert apply_breakeven_r(p, 102.0) is True
    assert p.stop_loss == pytest.approx(100.0)  # legacy: exact entry
    assert p.be_moved_by_r is True


def test_apply_be_long_with_fee_aware_offset(monkeypatch):
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    p = _long(entry=100.0, sl=98.0)
    assert apply_breakeven_r(p, 102.0) is True
    # offset = 0.40 (default) → SL above entry → secured profit
    assert p.stop_loss == pytest.approx(100.40)
    assert p.be_moved_by_r is True


def test_apply_be_short_with_fee_aware_offset(monkeypatch):
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    p = _short(entry=100.0, sl=102.0)  # risk = 2
    assert apply_breakeven_r(p, 98.0) is True
    # offset = 0.40 → SL below entry (favourable direction for short)
    assert p.stop_loss == pytest.approx(99.60)
    assert p.be_moved_by_r is True


def test_apply_be_fee_aware_with_custom_buffer_r(monkeypatch):
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_BUFFER_R", "0.5")  # +0.5R cushion
    p = _long(entry=100.0, sl=98.0)
    assert apply_breakeven_r(p, 102.0) is True
    # r_offset = 0.5 · 2.0 = 1.0 > fee_offset 0.10 → SL = 101.0
    assert p.stop_loss == pytest.approx(101.0)


def test_apply_be_fee_aware_does_not_fire_below_threshold(monkeypatch):
    """fee-aware only changes WHERE SL goes, not WHEN trigger fires."""
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    p = _long(entry=100.0, sl=98.0)
    # +0.5R only → still no trigger
    assert apply_breakeven_r(p, 101.0) is False
    assert p.stop_loss == 98.0


def test_apply_be_fee_aware_idempotent(monkeypatch):
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    p = _long(entry=100.0, sl=98.0)
    apply_breakeven_r(p, 105.0)
    assert p.stop_loss == pytest.approx(100.40)
    # Even after a separate chandelier trail bumps SL up, BE-R must not re-fire.
    p.stop_loss = 100.50
    assert apply_breakeven_r(p, 110.0) is False
    assert p.stop_loss == 100.50


def test_apply_be_fee_aware_upgrades_old_exact_entry_be(monkeypatch):
    """Old exact-entry BE state can upgrade to fee-aware secured BE."""
    _clear_be_aware_env(monkeypatch)
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED", "1")
    p = _long(entry=100.0, sl=98.0)
    p.stop_loss = 100.0
    p.be_moved_by_r = True
    assert apply_breakeven_r(p, 102.0) is True
    assert p.stop_loss == pytest.approx(100.40)
