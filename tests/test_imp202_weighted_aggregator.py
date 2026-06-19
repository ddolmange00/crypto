"""IMP-202 WeightedSignalAggregator 단위테스트.

LLM/Ollama 호출 X. 순수 가중치 계산 + dataclass 보정 + env 토글 검증.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

from engine.learn.ai_native import MarketContext
from engine.learn.ai_native.weighted_aggregator import (
    ai_native_enabled,
    aggregator_max_boost,
    aggregator_min_score,
    apply_to_candidates,
    apply_to_signal,
    compute_boosted_score,
    explain,
    passes_min_score,
)


# ── 헬퍼 ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _MockSignal:
    """TradeSignal 호환 mock — frozen + dataclass."""
    symbol: str
    side: str
    analysis_score: int
    engine_name: str = ""


def _ctx(
    weapon: dict | None = None,
    tier: dict | None = None,
    *,
    confidence: float = 0.8,
    scenario: str = "BTC_TREND_ALT_WEAK",
) -> MarketContext:
    return MarketContext(
        scenario=scenario,
        confidence=confidence,
        weapon_weights=weapon or {},
        trigger_weights={},
        tier_multipliers=tier or {"btc": 1.0, "major_alt": 1.0, "small_alt": 1.0},
        style_preference="mixed",
        position_policy={},
        ttl_until=datetime.now(timezone.utc) + timedelta(minutes=10),
        llm_model="test",
        llm_latency_ms=0.0,
    )


# ── env 토글 ────────────────────────────────────────────────────────────────


def test_ai_native_enabled_by_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_AI_NATIVE_ENABLED", raising=False)
    assert ai_native_enabled() is True


@pytest.mark.parametrize("val", ["", "0", "false", "False", "no", "off"])
def test_ai_native_disabled_for_falsy(monkeypatch, val):
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", val)
    assert ai_native_enabled() is False


@pytest.mark.parametrize("val", ["1", "true", "True", "yes", "on", "anything"])
def test_ai_native_enabled_for_truthy(monkeypatch, val):
    monkeypatch.setenv("CRYPTO_AI_NATIVE_ENABLED", val)
    assert ai_native_enabled() is True


def test_min_score_default_60(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_MIN_SCORE", raising=False)
    assert aggregator_min_score() == 60


def test_min_score_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_MIN_SCORE", "55")
    assert aggregator_min_score() == 55


def test_min_score_invalid_env_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_MIN_SCORE", "garbage")
    assert aggregator_min_score() == 60


def test_max_boost_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_MAX_BOOST", raising=False)
    assert aggregator_max_boost() == 2.0


def test_max_boost_clamped(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_MAX_BOOST", "5.0")
    assert aggregator_max_boost() == 3.0  # hard upper 3.0
    monkeypatch.setenv("CRYPTO_AINC_MAX_BOOST", "0.5")
    assert aggregator_max_boost() == 1.0  # hard lower 1.0


# ── compute_boosted_score ───────────────────────────────────────────────────


def test_boosted_no_change_when_weights_one():
    ctx = _ctx()
    assert compute_boosted_score(70, "TrendPullbackSignal", "btc", ctx) == 70


def test_boosted_increases_for_favored_engine():
    ctx = _ctx(weapon={"TrendPullbackSignal": 1.5})
    out = compute_boosted_score(60, "TrendPullbackSignal", "btc", ctx)
    assert out == 90  # 60 * 1.5


def test_boosted_decreases_for_disfavored_engine():
    ctx = _ctx(weapon={"BreakdownSignal": 0.5})
    out = compute_boosted_score(80, "BreakdownSignal", "btc", ctx)
    assert out == 40  # 80 * 0.5


def test_boosted_tier_multiplier():
    ctx = _ctx(tier={"small_alt": 0.4})
    out = compute_boosted_score(80, "X", "small_alt", ctx)
    assert out == 32  # 80 * 0.4


def test_boosted_clamps_to_100():
    ctx = _ctx(weapon={"X": 2.0}, tier={"btc": 1.5})
    out = compute_boosted_score(90, "X", "btc", ctx)
    # 2.0 * 1.5 = 3.0 → max_boost cap 2.0 → 90 * 2.0 = 180 → clamp 100
    assert out == 100


def test_boosted_clamps_to_zero():
    ctx = _ctx(weapon={"X": 0.0})
    out = compute_boosted_score(75, "X", "btc", ctx)
    assert out == 0


def test_boosted_unknown_engine_uses_default_1():
    ctx = _ctx(weapon={"OtherSignal": 1.5})
    out = compute_boosted_score(60, "UnknownEngine", "btc", ctx)
    assert out == 60   # 가중치 1.0 → 변화 없음


def test_boosted_unknown_tier_uses_default_1():
    ctx = _ctx(tier={"btc": 0.5})
    out = compute_boosted_score(60, "X", "unknown_tier", ctx)
    assert out == 60


def test_boosted_explicit_max_boost():
    ctx = _ctx(weapon={"X": 1.5}, tier={"btc": 1.5})
    # 1.5 * 1.5 = 2.25 → cap 1.5 → 60 * 1.5 = 90
    out = compute_boosted_score(60, "X", "btc", ctx, max_boost=1.5)
    assert out == 90


# ── apply_to_signal ─────────────────────────────────────────────────────────


def test_apply_to_signal_replaces_score():
    sig = _MockSignal("BTCUSDT", "LONG", 60, "TrendPullbackSignal")
    ctx = _ctx(weapon={"TrendPullbackSignal": 1.5})
    new = apply_to_signal(sig, ctx, "btc")
    assert new is not sig
    assert new.analysis_score == 90
    assert new.engine_name == "TrendPullbackSignal"
    assert new.symbol == "BTCUSDT"


def test_apply_to_signal_no_change_returns_same_object():
    sig = _MockSignal("BTCUSDT", "LONG", 60, "X")
    ctx = _ctx()  # all weights 1.0
    out = apply_to_signal(sig, ctx, "btc")
    assert out is sig   # 변화 없으면 원본


def test_apply_to_signal_handles_none():
    ctx = _ctx()
    assert apply_to_signal(None, ctx, "btc") is None


def test_apply_to_signal_handles_non_dataclass():
    ctx = _ctx()
    out = apply_to_signal({"not": "dataclass"}, ctx, "btc")
    assert out == {"not": "dataclass"}


# ── apply_to_candidates ─────────────────────────────────────────────────────


def test_apply_to_candidates_routes_tier_per_symbol():
    candidates = [
        _MockSignal("BTCUSDT", "LONG", 60, "TrendPullbackSignal"),
        _MockSignal("DOGEUSDT", "LONG", 60, "TrendPullbackSignal"),
    ]
    ctx = _ctx(
        weapon={"TrendPullbackSignal": 1.0},
        tier={"btc": 1.5, "small_alt": 0.5},
    )

    def _tier_for(symbol: str) -> str:
        return "btc" if symbol == "BTCUSDT" else "small_alt"

    out = apply_to_candidates(candidates, ctx, _tier_for)
    assert len(out) == 2
    btc_sig = next(s for s in out if s.symbol == "BTCUSDT")
    doge_sig = next(s for s in out if s.symbol == "DOGEUSDT")
    assert btc_sig.analysis_score == 90    # 60 * 1.5
    assert doge_sig.analysis_score == 30    # 60 * 0.5


def test_apply_to_candidates_empty_list():
    ctx = _ctx()
    assert apply_to_candidates([], ctx, lambda s: "btc") == []


def test_apply_to_candidates_tier_callable_exception():
    """tier_for raises — fallback major_alt."""
    sig = _MockSignal("BTCUSDT", "LONG", 60, "X")
    ctx = _ctx(tier={"major_alt": 1.5})

    def _bad_tier(symbol: str) -> str:
        raise RuntimeError("oops")

    out = apply_to_candidates([sig], ctx, _bad_tier)
    assert out[0].analysis_score == 90  # major_alt fallback × 1.5


# ── passes_min_score ───────────────────────────────────────────────────────


def test_passes_min_score_default_threshold(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_MIN_SCORE", raising=False)
    assert passes_min_score(60) is True
    assert passes_min_score(59) is False


def test_passes_min_score_low_confidence_adds_penalty(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_MIN_SCORE", raising=False)
    ctx_low = _ctx(confidence=0.3)
    # threshold = 60 + 5 = 65
    assert passes_min_score(64, ctx_low) is False
    assert passes_min_score(65, ctx_low) is True


def test_passes_min_score_high_confidence_no_penalty(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_MIN_SCORE", raising=False)
    ctx_hi = _ctx(confidence=0.9)
    assert passes_min_score(60, ctx_hi) is True


# ── explain ────────────────────────────────────────────────────────────────


def test_explain_includes_breakdown():
    sig = _MockSignal("BTCUSDT", "LONG", 60, "TrendPullbackSignal")
    ctx = _ctx(
        weapon={"TrendPullbackSignal": 1.5},
        tier={"btc": 1.2},
        scenario="BTC_TREND_ALT_WEAK",
    )
    out = explain(sig, ctx, "btc")
    assert out["engine"] == "TrendPullbackSignal"
    assert out["base"] == 60
    assert out["weapon_weight"] == 1.5
    assert out["tier_weight"] == 1.2
    # 1.5 * 1.2 = 1.8 → cap 2.0 → 60 * 1.8 = 108 → clamp 100
    assert out["boosted"] == 100
    assert out["scenario"] == "BTC_TREND_ALT_WEAK"


def test_explain_none_signal():
    out = explain(None, _ctx(), "btc")
    assert out["reason"] == "signal_none"
