"""IMP-069: reverse-signal early exit — pure decision unit tests."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import bot
from trade.manage import reverse_exit as rx
from engine.execute.execution.base import Position, PositionSide


# ── env toggles ──────────────────────────────────────────────────────

def test_default_enabled(monkeypatch):
    monkeypatch.delenv("CRYPTO_REVERSE_EXIT_ENABLED", raising=False)
    assert rx.is_enabled() is True


@pytest.mark.parametrize("val", ["1", "true", "on", "yes"])
def test_enabled_truthy(monkeypatch, val):
    monkeypatch.setenv("CRYPTO_REVERSE_EXIT_ENABLED", val)
    assert rx.is_enabled() is True


def test_default_min_score():
    assert rx.min_score() == 70


def test_min_score_clamped(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSE_EXIT_MIN_SCORE", "150")
    assert rx.min_score() == 70


def test_default_pct():
    assert rx.exit_pct() == 1.0


def test_pct_clamped(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSE_EXIT_PCT", "2.0")
    assert rx.exit_pct() == 1.0


# ── evaluate() ────────────────────────────────────────────────────────

def _sig(symbol="BTCUSDT", side="short", score=80):
    return SimpleNamespace(symbol=symbol, side=side, analysis_score=score)


def _long_pos(symbol="BTCUSDT", qty=1.0):
    return Position(symbol=symbol, quantity=qty, entry_price=100.0, leverage=1,
                    side=PositionSide.LONG)


def test_disabled_returns_none(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSE_EXIT_ENABLED", "0")
    assert rx.evaluate(_sig(), _long_pos()) is None


def test_no_position_returns_none(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSE_EXIT_ENABLED", "1")
    assert rx.evaluate(_sig(), None) is None


def test_same_direction_returns_none(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSE_EXIT_ENABLED", "1")
    # long pos + long signal → no reverse
    assert rx.evaluate(_sig(side="long"), _long_pos()) is None


def test_below_threshold_returns_none(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSE_EXIT_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_REVERSE_EXIT_MIN_SCORE", "70")
    assert rx.evaluate(_sig(score=60), _long_pos()) is None


def test_triggers_full_close_default(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSE_EXIT_ENABLED", "1")
    decision = rx.evaluate(_sig(score=85), _long_pos(qty=2.5))
    assert decision is not None
    assert decision.triggered is True
    assert decision.symbol == "BTCUSDT"
    assert decision.existing_side == "long"
    assert decision.new_side == "short"
    assert decision.close_qty == pytest.approx(2.5)


def test_triggers_partial_close(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSE_EXIT_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_REVERSE_EXIT_PCT", "0.5")
    decision = rx.evaluate(_sig(score=80), _long_pos(qty=2.0))
    assert decision is not None
    assert decision.close_qty == pytest.approx(1.0)


def test_short_position_long_signal_triggers(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSE_EXIT_ENABLED", "1")
    short_pos = Position(symbol="BTCUSDT", quantity=1.5, entry_price=100.0,
                         leverage=1, side=PositionSide.SHORT)
    decision = rx.evaluate(_sig(side="long", score=90), short_pos)
    assert decision is not None
    assert decision.existing_side == "short"
    assert decision.new_side == "long"


def test_zero_qty_position_returns_none(monkeypatch):
    monkeypatch.setenv("CRYPTO_REVERSE_EXIT_ENABLED", "1")
    pos = _long_pos(qty=0.0)
    assert rx.evaluate(_sig(), pos) is None


def test_reverse_exit_fill_logs_close_and_removes_full_close_state():
    calls = []
    removed = []

    trade_logger = SimpleNamespace(log_trade=lambda **kwargs: calls.append(kwargs))
    position_store = SimpleNamespace(remove=lambda symbol: removed.append(symbol))
    fill = SimpleNamespace(quantity=1.5, price=99.5, fee=0.1, slippage_bps=0.0)
    pos = Position(
        symbol="BTCUSDT",
        quantity=1.5,
        entry_price=100.0,
        leverage=1,
        side=PositionSide.SHORT,
        signal_engine="Scalp3m",
    )

    bot._log_reverse_exit_fill(
        symbol="BTCUSDT",
        position=pos,
        fill=fill,
        settings=SimpleNamespace(mode="binance_virtual"),
        trade_logger=trade_logger,
        position_store=position_store,
        full_close=True,
    )

    assert calls == [{
        "symbol": "BTCUSDT",
        "side": "BUY",
        "direction": "SHORT",
        "qty": 1.5,
        "price": 99.5,
        "trigger_price": None,  # IMP-310: 미전달 시 None (log_trade no-op)
        "signal": "Scalp3m",
        "mode": "binance_virtual",
        "note": "full_close",
        "fee": 0.1,
        "slippage_bps": 0.0,
        "exit_reason": "REVERSE_SIGNAL_EXIT",
        "leverage": 1,
        "trade_style": "scalp",
        "entry_trade_style": "scalp",  # M-E: 진입 태그(승격 미반영) close 레코드 스탬프
        "entry_score": 0,  # E5-잔여: 진입 시점 score(기본 0) close 레코드 스탬프
    }]
    assert removed == ["BTCUSDT"]


def test_reverse_exit_fill_passes_trigger_price():
    """IMP-310: trigger_price 전달 시 log_trade 로 그대로 전파 (blind spot 해소)."""
    calls = []
    bot._log_reverse_exit_fill(
        symbol="BTCUSDT",
        position=Position(
            symbol="BTCUSDT", quantity=1.5, entry_price=100.0, leverage=1,
            side=PositionSide.SHORT, signal_engine="Scalp3m",
        ),
        fill=SimpleNamespace(quantity=1.5, price=99.5, fee=0.1, slippage_bps=0.0),
        settings=SimpleNamespace(mode="binance_virtual"),
        trade_logger=SimpleNamespace(log_trade=lambda **kwargs: calls.append(kwargs)),
        position_store=SimpleNamespace(remove=lambda symbol: None),
        full_close=True,
        trigger_price=99.0,
    )
    assert calls[0]["trigger_price"] == 99.0


def test_reverse_exit_fill_partial_close_keeps_state():
    calls = []
    removed = []

    bot._log_reverse_exit_fill(
        symbol="BTCUSDT",
        position=_long_pos(qty=2.0),
        fill=SimpleNamespace(quantity=1.0, price=101.0, fee=0.1, slippage_bps=0.0),
        settings=SimpleNamespace(mode="binance_virtual"),
        trade_logger=SimpleNamespace(log_trade=lambda **kwargs: calls.append(kwargs)),
        position_store=SimpleNamespace(remove=lambda symbol: removed.append(symbol)),
        full_close=False,
    )

    assert calls[0]["side"] == "SELL"
    assert calls[0]["direction"] == "LONG"
    assert calls[0]["note"] == "partial_close"
    assert removed == []
