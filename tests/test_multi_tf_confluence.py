"""Unit tests for multi_tf_confluence — graded multi-TF agreement aggregator."""
from __future__ import annotations

import pytest

from engine.decide.signal.multi_tf_confluence import (
    MultiTFConfluence,
    combine_multi_tf_signals,
)
from trade.strategy.engines.trend_pullback import TradeSignal


def _sig(engine_name: str, side: str = "long", score: int = 60, symbol: str = "BTCUSDT") -> TradeSignal:
    """Build a minimal TradeSignal for confluence testing."""
    if side == "long":
        return TradeSignal(
            symbol=symbol,
            side="long",
            entry_price=100.0,
            stop_loss=99.0,
            take_profit_1=102.0,
            take_profit_2=104.0,
            reason="test",
            analysis_score=score,
            engine_name=engine_name,
        )
    return TradeSignal(
        symbol=symbol,
        side="short",
        entry_price=100.0,
        stop_loss=101.0,
        take_profit_1=98.0,
        take_profit_2=96.0,
        reason="test",
        analysis_score=score,
        engine_name=engine_name,
    )


def test_single_tf_baseline_grade_d():
    """min_confluence=1: a single signal returns grade D with +5 boost."""
    sigs = [_sig("Scalp1m", "long", score=60)]
    res = combine_multi_tf_signals(sigs, min_confluence=1)
    assert isinstance(res, MultiTFConfluence)
    assert res.grade == "D"
    assert res.side == "long"
    assert res.score_boost == 5
    assert res.combined_score == 65
    assert res.agreeing_engines == ("Scalp1m",)


def test_two_tf_agreement_grade_b():
    sigs = [_sig("Scalp1m", "long", 60), _sig("Day5m", "long", 55)]
    res = combine_multi_tf_signals(sigs, min_confluence=2)
    assert res is not None
    assert res.grade == "B"
    assert res.score_boost == 12
    assert res.combined_score == 72  # max(60,55)+12


def test_three_tf_agreement_grade_a():
    sigs = [
        _sig("Scalp1m", "long", 55),
        _sig("Scalp3m", "long", 62),
        _sig("Day5m", "long", 58),
    ]
    res = combine_multi_tf_signals(sigs, min_confluence=2)
    assert res is not None
    assert res.grade == "A"
    assert res.score_boost == 20
    assert res.combined_score == 82


def test_four_tf_agreement_grade_s():
    sigs = [
        _sig("Scalp1m", "long", 55),
        _sig("Scalp3m", "long", 62),
        _sig("Day5m", "long", 58),
        _sig("Day15m", "long", 70),
    ]
    res = combine_multi_tf_signals(sigs, min_confluence=2)
    assert res is not None
    assert res.grade == "S"
    assert res.score_boost == 30
    assert res.combined_score == 100  # 70+30 clipped at 100
    assert set(res.agreeing_engines) == {"Scalp1m", "Scalp3m", "Day5m", "Day15m"}


def test_directional_conflict_rejects():
    """LONG + SHORT on same symbol → confluence rejects (None)."""
    sigs = [_sig("Scalp1m", "long", 60), _sig("Day5m", "short", 60)]
    res = combine_multi_tf_signals(sigs, min_confluence=2)
    assert res is None


def test_below_min_confluence_returns_none():
    """Single signal with default min_confluence=2 returns None."""
    sigs = [_sig("Scalp1m", "long", 60)]
    res = combine_multi_tf_signals(sigs, min_confluence=2)
    assert res is None


def test_env_disabled_returns_none(monkeypatch):
    monkeypatch.setenv("CRYPTO_MULTI_TF_ENABLED", "0")
    sigs = [_sig("Scalp1m", "long", 60), _sig("Day5m", "long", 55)]
    res = combine_multi_tf_signals(sigs, min_confluence=2)
    assert res is None


def test_empty_and_none_inputs():
    """Empty list or list of all-None inputs returns None safely."""
    assert combine_multi_tf_signals([], min_confluence=1) is None
    assert combine_multi_tf_signals([None, None], min_confluence=1) is None


def test_mixed_symbols_rejected():
    """Programming-error guard: mixed symbols → None."""
    sigs = [_sig("Scalp1m", "long", 60, symbol="BTCUSDT"),
            _sig("Day5m", "long", 55, symbol="ETHUSDT")]
    res = combine_multi_tf_signals(sigs, min_confluence=1)
    assert res is None
