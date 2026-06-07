from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from engine.ai_native import entry_parameter_policy as policy
from engine.signal.trend_pullback import TradeSignal


def _candle(idx: int, close: float = 100.0):
    return SimpleNamespace(
        timestamp=datetime(2026, 1, 1, 0, idx, tzinfo=timezone.utc),
        open=close - 0.2,
        high=close + 1.0,
        low=close - 1.0,
        close=close,
        volume=1000.0,
    )


def _snapshot():
    candles = [_candle(i, 100.0 + i * 0.05) for i in range(30)]
    return SimpleNamespace(
        symbol="ETHUSDT",
        mark_price=101.45,
        funding_rate=0.0001,
        candles_15m=candles,
    )


def _signal():
    return TradeSignal(
        symbol="ETHUSDT",
        side="long",
        entry_price=101.5,
        stop_loss=100.5,
        take_profit_1=102.5,
        take_profit_2=103.5,
        reason="test",
        analysis_score=72,
        analysis_verdict="ALLOW_LONG",
        analysis_reasons=("trend", "volume"),
        trade_style="scalp",
        engine_name="TrendPullback",
        preset_name="TEST",
        entry_factors=("factor",),
    )


def test_entry_parameter_policy_disabled_outside_validation_venue(monkeypatch):
    # IMP-353: 실거래 등 비검증 venue 만 차단. paper/binance_virtual 은 허용(아래 is_enabled 테스트).
    def fail_generate(*_args, **_kwargs):
        raise AssertionError("LLM must not be called outside validation venues")

    monkeypatch.setattr(policy, "generate_json", fail_generate)
    sig = _signal()

    out, meta = policy.apply_llm_entry_parameters(sig, _snapshot(), mode="live")

    assert out is sig
    assert meta["applied"] is False
    assert meta["reason"] == "disabled"


def test_entry_parameter_policy_enabled_for_paper_and_binance_virtual(monkeypatch):
    # IMP-353: paper(메인넷-가격) 도 binance_virtual 과 동일한 비실거래 검증 venue → 활성.
    monkeypatch.setenv("CRYPTO_AINC_ENTRY_PARAMS_ENABLED", "1")
    assert policy.is_enabled(mode="paper") is True
    assert policy.is_enabled(mode="binance_virtual") is True
    assert policy.is_enabled(mode="live") is False
    assert policy.is_enabled(mode=None) is False


def test_entry_parameter_policy_applies_clamped_llm_levels(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ENTRY_PARAMS_JOURNAL", str(tmp_path / "entry_params.jsonl"))
    monkeypatch.delenv("CRYPTO_AINC_ENTRY_PARAMS_TIMEOUT_SEC", raising=False)
    monkeypatch.delenv("CRYPTO_AINC_ENTRY_PARAMS_NUM_PREDICT", raising=False)
    seen_kwargs = {}
    seen_prompt = {}

    def fake_generate(*args, **_kwargs):
        seen_prompt["text"] = args[1]
        seen_kwargs.update(_kwargs)
        return {
            "apply": True,
            "confidence": 88.0,
            "sl_atr_mult": 99.0,
            "tp1_r": 0.2,
            "tp2_r": 9.0,
            "horizon_min": 120,
            "reasoning": "test adjustment",
            "risk_flags": ["bounded_test"],
        }, {"model": "fake", "latency_ms": 1.0, "fallback_reason": None}

    monkeypatch.setattr(policy, "generate_json", fake_generate)
    sig = _signal()

    out, meta = policy.apply_llm_entry_parameters(sig, _snapshot(), mode="binance_virtual")

    assert out is not sig
    assert meta["applied"] is True
    assert meta["confidence"] == 0.88
    assert meta["clamped_params"]["sl_atr_mult"] == 1.8
    assert meta["clamped_params"]["tp1_r"] == 1.0
    assert meta["clamped_params"]["tp2_r"] == 4.0
    assert "LLM_ENTRY_PARAMS" in out.preset_name
    assert out.stop_loss < out.entry_price < out.take_profit_1 < out.take_profit_2
    assert seen_kwargs["timeout_s"] == 20.0
    assert seen_kwargs["num_predict"] == 160   # QA(2026-06-07): 96→160 (confidence truncation 방지)
    assert "already approved by non-LLM entry logic" in seen_prompt["text"]
    assert "Use apply=true when the context is usable" in seen_prompt["text"]
    assert (tmp_path / "entry_params.jsonl").read_text(encoding="utf-8")


def test_entry_parameter_policy_low_confidence_keeps_original(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ENTRY_PARAMS_JOURNAL", str(tmp_path / "entry_params.jsonl"))

    def fake_generate(*_args, **_kwargs):
        return {
            "apply": True,
            "confidence": 0.2,
            "sl_atr_mult": 1.2,
            "tp1_r": 1.2,
            "tp2_r": 2.4,
            "horizon_min": 60,
        }, {"model": "fake", "latency_ms": 1.0, "fallback_reason": None}

    monkeypatch.setattr(policy, "generate_json", fake_generate)
    sig = _signal()

    out, meta = policy.apply_llm_entry_parameters(sig, _snapshot(), mode="binance_virtual")

    assert out is sig
    assert meta["applied"] is False
    assert meta["reason"] == "confidence_below_floor"


def test_entry_parameter_policy_llm_failure_keeps_original(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ENTRY_PARAMS_JOURNAL", str(tmp_path / "entry_params.jsonl"))

    def fake_generate(*_args, **_kwargs):
        return None, {"model": "fake", "latency_ms": 1.0, "fallback_reason": "timeout"}

    monkeypatch.setattr(policy, "generate_json", fake_generate)
    sig = _signal()

    out, meta = policy.apply_llm_entry_parameters(sig, _snapshot(), mode="binance_virtual")

    assert out is sig
    assert meta["applied"] is False
    assert meta["reason"] == "llm_unavailable"
