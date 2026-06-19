"""IMP-020: cross-engine confirmation filter."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.execute.execution import cross_engine_filter as cef


def _sig(engine, side="short", symbol="BTCUSDT", score=70):
    return SimpleNamespace(
        engine_name=engine, side=side, symbol=symbol, analysis_score=score,
    )


# ── env toggles ──────────────────────────────────────────────────────

def test_default_disabled(monkeypatch):
    monkeypatch.delenv("CRYPTO_CROSS_ENGINE_FILTER_ENABLED", raising=False)
    assert cef.is_enabled() is False


def test_default_targets():
    assert cef.get_targets() == {"BreakdownSignalEngine"}


def test_custom_targets(monkeypatch):
    monkeypatch.setenv("CRYPTO_CROSS_ENGINE_FILTER_TARGETS",
                       "BreakdownSignalEngine, CVDDivergenceEngine")
    assert cef.get_targets() == {"BreakdownSignalEngine", "CVDDivergenceEngine"}


def test_default_min_confirms():
    assert cef.get_min_confirms() == 1


def test_min_confirms_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_CROSS_ENGINE_FILTER_MIN_CONFIRMS", "3")
    assert cef.get_min_confirms() == 3


# ── passes() behaviour ───────────────────────────────────────────────

def test_disabled_always_passes(monkeypatch):
    monkeypatch.delenv("CRYPTO_CROSS_ENGINE_FILTER_ENABLED", raising=False)
    target = _sig("BreakdownSignalEngine")
    assert cef.passes(target, []) is True


def test_non_target_engine_passes(monkeypatch):
    monkeypatch.setenv("CRYPTO_CROSS_ENGINE_FILTER_ENABLED", "1")
    sig = _sig("TrendPullbackSignalEngine", side="long")
    # No candidates, but engine is not a target → free pass.
    assert cef.passes(sig, []) is True


def test_target_no_confirms_blocks(monkeypatch):
    monkeypatch.setenv("CRYPTO_CROSS_ENGINE_FILTER_ENABLED", "1")
    target = _sig("BreakdownSignalEngine", side="short")
    # candidates = [target only]
    assert cef.passes(target, [target]) is False


def test_target_with_same_dir_confirm_passes(monkeypatch):
    monkeypatch.setenv("CRYPTO_CROSS_ENGINE_FILTER_ENABLED", "1")
    target = _sig("BreakdownSignalEngine", side="short")
    confirm = _sig("CVDDivergenceEngine", side="short")
    assert cef.passes(target, [target, confirm]) is True


def test_target_with_opposite_dir_only_blocks(monkeypatch):
    monkeypatch.setenv("CRYPTO_CROSS_ENGINE_FILTER_ENABLED", "1")
    target = _sig("BreakdownSignalEngine", side="short")
    opposite = _sig("TrendPullbackSignalEngine", side="long")
    assert cef.passes(target, [target, opposite]) is False


def test_higher_min_confirms_requires_multiple(monkeypatch):
    monkeypatch.setenv("CRYPTO_CROSS_ENGINE_FILTER_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_CROSS_ENGINE_FILTER_MIN_CONFIRMS", "2")
    target = _sig("BreakdownSignalEngine", side="short")
    one = _sig("CVDDivergenceEngine", side="short")
    two = _sig("MomentumBurstEngine", side="short")
    assert cef.passes(target, [target, one]) is False  # only 1 confirm
    assert cef.passes(target, [target, one, two]) is True


def test_same_engine_as_target_not_counted(monkeypatch):
    monkeypatch.setenv("CRYPTO_CROSS_ENGINE_FILTER_ENABLED", "1")
    target = _sig("BreakdownSignalEngine", side="short")
    # A duplicate Breakdown signal should not count as confirmation.
    dup = _sig("BreakdownSignalEngine", side="short")
    assert cef.passes(target, [target, dup]) is False


def test_none_signal_passes(monkeypatch):
    monkeypatch.setenv("CRYPTO_CROSS_ENGINE_FILTER_ENABLED", "1")
    assert cef.passes(None, []) is True
