"""IMP-201 MarketScenarioAnalyzer 단위테스트.

LLM 호출 mock — 실제 Ollama 미사용. schema 검증 + TTL 캐시 + 폴백 + 스레드 안전.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from engine.learn.ai_native import (
    MarketContext,
    MarketScenarioAnalyzer,
    collect_inputs,
)
from engine.learn.ai_native.scenario_analyzer import (
    _baseline_context,
    _build_prompt,
    _coerce_float_map,
    _normalize_regime_metadata,
    _to_market_context,
)


# ── _coerce_float_map ────────────────────────────────────────────────────────


def test_coerce_float_map_clamps_to_range():
    out = _coerce_float_map({"a": 5.0, "b": -1.0, "c": 0.5}, default=1.0, lo=0.0, hi=2.0)
    assert out == {"a": 2.0, "b": 0.0, "c": 0.5}


def test_coerce_float_map_handles_bad_input():
    assert _coerce_float_map(None, 1.0, 0.0, 2.0) == {}
    assert _coerce_float_map([], 1.0, 0.0, 2.0) == {}
    # Bad value → default
    out = _coerce_float_map({"x": "bad"}, default=0.7, lo=0.0, hi=2.0)
    assert out["x"] == 0.7


# ── _to_market_context ──────────────────────────────────────────────────────


def _good_parsed() -> dict:
    return {
        "scenario": "BTC_TREND_ALT_WEAK",
        "confidence": 0.78,
        "weapon_weights": {"TrendPullbackSignal": 1.5, "BreakdownSignal": 0.3},
        "trigger_weights": {"atr_spike": 1.5, "ema_cross": 1.2},
        "tier_multipliers": {"btc": 1.2, "major_alt": 0.8, "small_alt": 0.4},
        "style_preference": "scalp",
        "position_policy": {
            "addon_aggressiveness": 0.7,
            "exit_speed": "fast",
            "horizon_extension_allowed": True,
        },
        "regime_metadata": {
            "current": "trend_up",
            "previous": "range",
            "changed": True,
            "change_type": "range_to_trend",
            "confidence": 0.81,
        },
        "reasoning": "BTC strong uptrend, alts lagging.",
    }


def test_to_market_context_full_parse():
    parsed = _good_parsed()
    meta = {"model": "qwen2.5:7b", "latency_ms": 6300.0}
    ctx = _to_market_context(parsed, meta, ttl_min=10)
    assert ctx.scenario == "BTC_TREND_ALT_WEAK"
    assert ctx.confidence == 0.78
    assert ctx.weapon_weights["TrendPullbackSignal"] == 1.5
    assert ctx.style_preference == "scalp"
    assert ctx.position_policy["exit_speed"] == "fast"
    assert ctx.position_policy["horizon_extension_allowed"] is True
    assert ctx.regime_metadata["current"] == "trend_up"
    assert ctx.regime_metadata["previous"] == "range"
    assert ctx.regime_metadata["change_type"] == "range_to_trend"
    assert ctx.llm_model == "qwen2.5:7b"
    assert ctx.is_fresh()


def test_to_market_context_clamps_out_of_range():
    parsed = _good_parsed()
    parsed["confidence"] = 5.0          # > 1.0
    parsed["weapon_weights"]["FooSignal"] = 10.0   # > 2.0
    parsed["position_policy"]["addon_aggressiveness"] = 2.0  # > 1.0
    parsed["style_preference"] = "bogus"
    parsed["position_policy"]["exit_speed"] = "rocket"
    ctx = _to_market_context(parsed, {"model": "x", "latency_ms": 0}, ttl_min=5)
    assert ctx.confidence == 1.0
    assert ctx.weapon_weights["FooSignal"] == 2.0
    assert ctx.position_policy["addon_aggressiveness"] == 1.0
    assert ctx.style_preference == "mixed"
    assert ctx.position_policy["exit_speed"] == "normal"


def test_to_market_context_missing_position_policy():
    parsed = _good_parsed()
    parsed["position_policy"] = "not-a-dict"
    ctx = _to_market_context(parsed, {"model": "x", "latency_ms": 0}, ttl_min=5)
    assert ctx.position_policy["addon_aggressiveness"] == 0.5
    assert ctx.position_policy["exit_speed"] == "normal"
    assert ctx.position_policy["horizon_extension_allowed"] is False


def test_regime_metadata_derives_from_scenario_when_missing():
    out = _normalize_regime_metadata(
        None,
        scenario="RISK_OFF_DUMP",
        scenario_confidence=0.72,
    )
    assert out["current"] == "risk_off"
    assert out["source"] == "derived_from_scenario"
    assert out["scenario_confidence"] == 0.72


def test_regime_metadata_sanitizes_unknown_fields():
    out = _normalize_regime_metadata(
        {
            "current": "moon",
            "previous": "risk_on",
            "changed": True,
            "change_type": "rocket",
            "confidence": 5.0,
        },
        scenario="BTC_CHOP_ALT_PUMP",
        scenario_confidence=0.5,
    )
    assert out["current"] == "risk_on"
    assert out["previous"] == "risk_on"
    assert out["changed"] is True
    assert out["change_type"] == "unknown"
    assert out["confidence"] == 1.0


# ── _baseline_context ───────────────────────────────────────────────────────


def test_baseline_context_neutral_weights():
    ctx = _baseline_context(ttl_min=5)
    assert ctx.scenario == "BASELINE_FALLBACK"
    assert ctx.confidence == 0.3
    assert all(w == 1.0 for w in ctx.weapon_weights.values())
    assert ctx.tier_multipliers["btc"] == 1.0
    assert ctx.style_preference == "mixed"
    assert ctx.regime_metadata["current"] == "unknown"
    assert ctx.is_fresh()


# ── _build_prompt ───────────────────────────────────────────────────────────


def test_build_prompt_includes_inputs_and_required_keys():
    inputs = {"btc": {"price": 67500.0, "funding": 0.0001}, "majors": {}}
    prompt = _build_prompt(inputs)
    assert "67500" in prompt
    assert "scenario" in prompt
    assert "weapon_weights" in prompt
    assert "trigger_weights" in prompt
    assert "regime_metadata" in prompt
    # 2026-05-30 정합화: 프롬프트 엔진 목록은 runtime engine_name (접미사 없음).
    assert "TrendPullback" in prompt          # known engine list (runtime 키)
    assert "TrendPullbackSignal" not in prompt  # 구 "...Signal" 키 회귀 방지
    assert "strict JSON" in prompt


# ── MarketScenarioAnalyzer (LLM mock) ───────────────────────────────────────


def _mock_llm_ok(parsed: dict | None = None, model: str = "qwen2.5:7b"):
    """generate_json mock — 성공 응답."""
    if parsed is None:
        parsed = _good_parsed()

    def _fn(role, prompt, **kwargs):
        return parsed, {"model": model, "role": role.value, "latency_ms": 1234.0, "fallback_reason": None}

    return _fn


def _mock_llm_fail():
    def _fn(role, prompt, **kwargs):
        return None, {"model": "qwen2.5:7b", "role": role.value, "latency_ms": 60000.0, "fallback_reason": "timeout"}

    return _fn


def test_get_current_returns_baseline_when_empty():
    analyzer = MarketScenarioAnalyzer()
    ctx = analyzer.get_current()
    assert isinstance(ctx, MarketContext)
    assert ctx.scenario == "BASELINE_FALLBACK"
    assert not analyzer.is_fresh()


def test_refresh_success_caches_context():
    analyzer = MarketScenarioAnalyzer(ttl_min=10)
    with patch("engine.learn.ai_native.scenario_analyzer.generate_json", _mock_llm_ok()):
        ctx = analyzer.refresh({"btc": {"price": 67500.0}})
    assert ctx.scenario == "BTC_TREND_ALT_WEAK"
    assert analyzer.is_fresh()
    # 두 번째 get_current 는 캐시 반환
    assert analyzer.get_current().scenario == "BTC_TREND_ALT_WEAK"


def test_refresh_fail_keeps_previous_cache():
    analyzer = MarketScenarioAnalyzer()
    # 첫 성공
    with patch("engine.learn.ai_native.scenario_analyzer.generate_json", _mock_llm_ok()):
        first = analyzer.refresh({"btc": {}})
    # 다음 실패 — min_refresh 우회 위해 last_refresh_ts 강제
    analyzer._last_refresh_ts = None
    with patch("engine.learn.ai_native.scenario_analyzer.generate_json", _mock_llm_fail()):
        second = analyzer.refresh({"btc": {}})
    assert second.scenario == first.scenario     # 직전 캐시 유지
    assert second.llm_model == first.llm_model


def test_refresh_fail_with_no_cache_returns_baseline():
    analyzer = MarketScenarioAnalyzer()
    with patch("engine.learn.ai_native.scenario_analyzer.generate_json", _mock_llm_fail()):
        ctx = analyzer.refresh({"btc": {}})
    assert ctx.scenario == "BASELINE_FALLBACK"


def test_refresh_throttles_within_min_interval():
    analyzer = MarketScenarioAnalyzer()
    with patch("engine.learn.ai_native.scenario_analyzer.generate_json", _mock_llm_ok()):
        first = analyzer.refresh({"btc": {}})
        # 즉시 두 번째 호출 — min_interval 내 → 캐시 그대로
        second = analyzer.refresh({"btc": {}})
    assert first is second  # 같은 인스턴스 (캐시 단순 반환)


def test_refresh_thread_safety_one_actual_call():
    """동시 refresh 10 thread — 1개만 실제 LLM 호출, 나머지 9개는 즉시 캐시 반환."""
    analyzer = MarketScenarioAnalyzer()
    call_count = {"n": 0}

    def _counting(role, prompt, **kwargs):
        call_count["n"] += 1
        time.sleep(0.05)  # LLM 호출 시뮬레이션
        return _good_parsed(), {"model": "qwen2.5:7b", "role": role.value, "latency_ms": 50.0}

    results = []
    barrier = threading.Barrier(10)

    def _worker():
        barrier.wait()
        with patch("engine.learn.ai_native.scenario_analyzer.generate_json", _counting):
            results.append(analyzer.refresh({"btc": {}}))

    threads = [threading.Thread(target=_worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # _refresh_lock 비차단으로 동시성 처리 — 1개만 실제 호출
    assert call_count["n"] == 1
    assert len(results) == 10
    # 일부는 baseline (cache 비어있던 동안 진입), 일부는 갱신 후
    # 최소 1개는 BTC_TREND_ALT_WEAK 여야 함
    scenarios = {r.scenario for r in results}
    assert "BTC_TREND_ALT_WEAK" in scenarios


# ── collect_inputs ──────────────────────────────────────────────────────────


class _FakeSnap:
    """MarketSnapshot 호환 mock."""
    def __init__(self, symbol, price, funding, candles_15m=None, micro=None):
        self.symbol = symbol
        self.mark_price = price
        self.funding_rate = funding
        self.candles_15m = candles_15m or []
        self.microstructure = micro or {}


def test_collect_inputs_routes_btc_and_majors():
    snaps = [
        _FakeSnap("BTCUSDT", 67500.0, 0.0001),
        _FakeSnap("ETHUSDT", 3200.0, 0.0002),
        _FakeSnap("DOGEUSDT", 0.15, -0.0001),  # small alt — 제외돼야
    ]
    out = collect_inputs(snaps)
    assert out["btc"]["price"] == 67500.0
    assert "ETHUSDT" in out["majors"]
    assert "DOGEUSDT" not in out["majors"]
    assert out["btc"]["funding"] == 0.0001


def test_collect_inputs_with_macro_and_session():
    snaps = [_FakeSnap("BTCUSDT", 67500.0, 0.0001)]
    macro = {"risk_regime": "off", "vix_level": 22.0, "btc_dominance_pct": 54.0}
    session = {"session": "us_open", "entry_permission": "CAUTIOUS"}
    out = collect_inputs(snaps, macro=macro, session=session)
    assert out["macro"]["risk_regime"] == "off"
    assert out["macro"]["vix_level"] == 22.0
    assert out["session"]["name"] == "us_open"
    assert out["session"]["permission"] == "CAUTIOUS"


def test_collect_inputs_handles_missing_data():
    snaps = [_FakeSnap("BTCUSDT", None, None)]
    out = collect_inputs(snaps, macro=None, session=None)
    assert out["btc"]["price"] is None
    assert out["macro"] == {}
    assert out["session"] == {}
    assert "ts" in out
