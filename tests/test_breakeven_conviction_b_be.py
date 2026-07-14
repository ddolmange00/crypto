"""B-BE — BE 이동 conviction 배선 pin."""
from __future__ import annotations

from trade.execute.base import Position, PositionSide
from trade.manage.breakeven_r import apply_breakeven_r, should_move_to_breakeven
from trade.manage.manage_conviction import manage_be_defer_extra_r, manage_be_defer_theta


def _pos(entry=100.0, sl=97.0, mark_side="long"):
    side = PositionSide.LONG if mark_side == "long" else PositionSide.SHORT
    p = Position(
        symbol="BTCUSDT", quantity=1.0, entry_price=entry, leverage=5,
        side=side, stop_loss=sl, initial_stop_loss=sl,
        trade_style="swing", signal_engine="TrendPullback",
    )
    return p


def test_static_path_unchanged_without_conviction(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_MULTIPLE", "1.0")
    # LONG: R = (mark-entry)/(entry-sl) = (103-100)/(100-97)=1.0
    p = _pos()
    assert should_move_to_breakeven(p, 103.0) is True
    assert should_move_to_breakeven(p, 103.0, conviction=None) is True


def test_conviction_alive_requires_extra_r(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_MULTIPLE", "1.0")
    monkeypatch.setenv("CRYPTO_MANAGE_BE_DEFER_THETA", "0.0")
    monkeypatch.setenv("CRYPTO_MANAGE_BE_DEFER_EXTRA_R", "0.25")
    assert manage_be_defer_theta() == 0.0
    assert manage_be_defer_extra_r() == 0.25
    p = _pos()
    # R=1.0 meets static but not 1.25 with conviction alive
    assert should_move_to_breakeven(p, 103.0, conviction=0.5) is False
    # R = (103.75-100)/3 = 1.25
    assert should_move_to_breakeven(p, 103.75, conviction=0.5) is True


def test_conviction_weak_allows_static_trigger(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_MULTIPLE", "1.0")
    monkeypatch.setenv("CRYPTO_MANAGE_BE_DEFER_THETA", "0.3")
    monkeypatch.setenv("CRYPTO_MANAGE_BE_DEFER_EXTRA_R", "0.25")
    p = _pos()
    # conviction below theta → static 1.0R
    assert should_move_to_breakeven(p, 103.0, conviction=0.1) is True


def test_apply_breakeven_with_conviction(monkeypatch):
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_BREAKEVEN_R_MULTIPLE", "1.0")
    monkeypatch.setenv("CRYPTO_MANAGE_BE_DEFER_THETA", "0.0")
    monkeypatch.setenv("CRYPTO_MANAGE_BE_DEFER_EXTRA_R", "0.25")
    p = _pos()
    assert apply_breakeven_r(p, 103.0, conviction=0.5) is False
    assert p.be_moved_by_r is False
    assert apply_breakeven_r(p, 103.75, conviction=0.5) is True
    assert p.be_moved_by_r is True
