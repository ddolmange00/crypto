"""P3 (2026-06-12) — AI Native LLM 관리층 복구 검증.

대상:
- GBNF schema-constrained decoding 주입 (llm_client / entry_parameter_policy / llm_reviewer)
- schema 가 clamp/sanitize 를 *대체하지 않고 추가* 함 (GPT 구조감사 불변식)
- staleness window env화 (CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC, default 15 byte-identical)
- widen 시 apply 직전 stale-price 재검증 (Codex S1)
- propose/stale-drop 진단 계측

LLM/ollama 실호출 없음 — 전부 mock.
"""
from __future__ import annotations

import json
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from engine.learn.ai_native import llm_client as lc
from engine.learn.ai_native import entry_parameter_policy as ep
from engine.learn.ai_native import llm_reviewer as lr
from engine.learn.ai_native.action_executor import ActionResult
from engine.learn.ai_native.orchestrator import AINativeOrchestrator
from engine.learn.ai_native.schemas import ACTIONS, LLMReviewResponse


# ── llm_client: schema → ollama body['format'] ───────────────────────────────


class _Resp:
    status = 200

    def __init__(self, payload: dict):
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps(self._payload).encode("utf-8")


def _capture_ollama_body(monkeypatch, response_json: str = '{"action":"HOLD","confidence":0.7}'):
    seen = {}

    def _fake_urlopen(req, timeout):
        seen["url"] = req.full_url
        seen["body"] = json.loads(req.data.decode("utf-8"))
        return _Resp({"response": response_json})

    monkeypatch.setattr("engine.learn.ai_native.llm_client.urlopen", _fake_urlopen)
    return seen


def test_ollama_schema_threaded_into_format(monkeypatch):
    seen = _capture_ollama_body(monkeypatch)
    schema = {"type": "object", "properties": {"action": {"type": "string"}}, "required": ["action"]}
    parsed, meta = lc.generate_json(
        lc.ModelRole.POSITION_MANAGER, "p", required_keys=("action", "confidence"), schema=schema,
    )
    assert parsed == {"action": "HOLD", "confidence": 0.7}
    # GBNF: format 에 schema 객체가 그대로 실린다("json" 문자열 아님)
    assert seen["body"]["format"] == schema


def test_ollama_no_schema_keeps_format_json_byte_identical(monkeypatch):
    seen = _capture_ollama_body(monkeypatch)
    lc.generate_json(lc.ModelRole.POSITION_MANAGER, "p", required_keys=("action",))
    assert seen["body"]["format"] == "json"


def test_gbnf_flag_default_on_and_rollback(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_GBNF_SCHEMA_ENABLED", raising=False)
    assert lc.gbnf_schema_enabled() is True
    monkeypatch.setenv("CRYPTO_AINC_GBNF_SCHEMA_ENABLED", "0")
    assert lc.gbnf_schema_enabled() is False


def test_required_keys_still_enforced_with_schema(monkeypatch):
    """schema 가 있어도 post-hoc required_keys 검증은 유지(defense-in-depth)."""
    _capture_ollama_body(monkeypatch, response_json='{"action":"HOLD"}')  # confidence 누락
    schema = {"type": "object", "properties": {"action": {"type": "string"}}}
    parsed, meta = lc.generate_json(
        lc.ModelRole.POSITION_MANAGER, "p", required_keys=("action", "confidence"), schema=schema,
    )
    assert parsed is None
    assert "missing_keys" in meta["fallback_reason"]


# ── entry_parameter_policy: schema 주입 + clamp 보존 ──────────────────────────


def _entry_signal():
    from trade.strategy.engines.trend_pullback import TradeSignal
    return TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0, stop_loss=99.0,
        take_profit_1=102.0, take_profit_2=103.0, reason="test",
        analysis_score=70, analysis_verdict="ALLOW_LONG", analysis_reasons=("trend",),
        trade_style="scalp", engine_name="X", preset_name="P", entry_factors=("f",),
    )


def _entry_snapshot():
    # 15+ candles 로 ATR 산출 가능하게
    candles = [
        SimpleNamespace(timestamp=i, open=99.8, high=101.0, low=99.0, close=100.0, volume=1000.0)
        for i in range(20)
    ]
    return SimpleNamespace(symbol="BTCUSDT", candles_15m=candles, mark_price=100.0, funding_rate=0.0)


def test_entry_injects_schema_when_enabled(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_ENTRY_PARAMS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_GBNF_SCHEMA_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_ENTRY_PARAMS_COOLDOWN_SEC", "0")
    ep._last_entry_param_call_ts.clear()
    seen = {}

    def _fake(role, prompt, **kwargs):
        seen.update(kwargs)
        return ({"apply": True, "confidence": 0.9, "sl_atr_mult": 1.2, "tp1_r": 1.5,
                 "tp2_r": 2.5, "horizon_min": 60},
                {"model": "fake", "latency_ms": 1.0, "fallback_reason": None})

    monkeypatch.setattr(ep, "generate_json", _fake)
    ep.apply_llm_entry_parameters(_entry_signal(), _entry_snapshot(), mode="binance_virtual")
    assert seen.get("schema") == ep._entry_schema()
    assert seen["schema"]["additionalProperties"] is False
    assert seen["schema"]["required"] == list(ep._REQUIRED_KEYS)


def test_entry_no_schema_when_flag_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_ENTRY_PARAMS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_GBNF_SCHEMA_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_AINC_ENTRY_PARAMS_COOLDOWN_SEC", "0")
    ep._last_entry_param_call_ts.clear()
    seen = {}

    def _fake(role, prompt, **kwargs):
        seen.update(kwargs)
        return (None, {"model": "fake", "latency_ms": 1.0, "fallback_reason": "x"})

    monkeypatch.setattr(ep, "generate_json", _fake)
    ep.apply_llm_entry_parameters(_entry_signal(), _entry_snapshot(), mode="binance_virtual")
    assert seen.get("schema") is None


def test_entry_clamp_preserved_even_with_schema(monkeypatch, tmp_path):
    """schema 는 *키 존재*만 보장 — out-of-range 수치는 여전히 clamp 된다(런타임 안전 유지)."""
    monkeypatch.setenv("CRYPTO_AINC_ENTRY_PARAMS_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_GBNF_SCHEMA_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_ENTRY_PARAMS_COOLDOWN_SEC", "0")
    monkeypatch.setenv("CRYPTO_AINC_ENTRY_PARAMS_JOURNAL", str(tmp_path / "ep.jsonl"))
    ep._last_entry_param_call_ts.clear()

    def _fake(role, prompt, **kwargs):
        # schema-valid 타입이지만 범위 초과(sl_atr 9.0, tp1 0.2, tp2 99) → clamp 대상
        return ({"apply": True, "confidence": 0.99, "sl_atr_mult": 9.0, "tp1_r": 0.2,
                 "tp2_r": 99.0, "horizon_min": 120},
                {"model": "fake", "latency_ms": 1.0, "fallback_reason": None})

    monkeypatch.setattr(ep, "generate_json", _fake)
    out, meta = ep.apply_llm_entry_parameters(_entry_signal(), _entry_snapshot(), mode="binance_virtual")
    assert meta["applied"] is True
    # clamp 가 범위로 묶음(schema 가 대체하지 않음)
    assert meta["clamped_params"]["sl_atr_mult"] == 1.8   # MAX
    assert meta["clamped_params"]["tp1_r"] == 1.0          # MIN
    assert meta["clamped_params"]["tp2_r"] == 4.0          # MAX
    assert out.stop_loss < out.entry_price < out.take_profit_1 < out.take_profit_2


# ── llm_reviewer: management schema 주입 + enum/required ───────────────────────


def test_mgmt_schema_shape():
    s = lr._mgmt_schema()
    assert s["properties"]["action"]["enum"] == list(ACTIONS)
    assert s["required"] == list(lr._REQUIRED_KEYS) == ["action", "confidence"]
    # params 는 free-form object (액션별 키 허용)
    assert s["properties"]["params"] == {"type": "object"}


def test_mgmt_self_consistency_injects_schema(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_GBNF_SCHEMA_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_AINC_REVIEW_MODE", "self_consistency")
    monkeypatch.setenv("CRYPTO_AINC_SC_N_SAMPLES", "1")
    seen = {}

    def _fake(role, prompt, **kwargs):
        seen.update(kwargs)
        return ({"action": "HOLD", "confidence": 0.7, "params": {}},
                {"model": "fake", "latency_ms": 1.0})

    monkeypatch.setattr(lr, "generate_json", _fake)
    req = _review_request()
    lr.self_consistency_review(req)
    assert seen.get("schema") == lr._mgmt_schema()


def test_mgmt_schema_off_passes_none(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_GBNF_SCHEMA_ENABLED", "0")
    monkeypatch.setenv("CRYPTO_AINC_REVIEW_MODE", "self_consistency")
    monkeypatch.setenv("CRYPTO_AINC_SC_N_SAMPLES", "1")
    seen = {}

    def _fake(role, prompt, **kwargs):
        seen.update(kwargs)
        return ({"action": "HOLD", "confidence": 0.7}, {"model": "fake", "latency_ms": 1.0})

    monkeypatch.setattr(lr, "generate_json", _fake)
    lr.self_consistency_review(_review_request())
    assert seen.get("schema") is None


def _review_request():
    from engine.learn.ai_native.schemas import (
        LLMReviewRequest, MarketContext, MicroSnapshot, PositionSnapshot, SafetyConstraints,
    )
    from datetime import datetime, timezone, timedelta
    pos = PositionSnapshot(
        symbol="BTCUSDT", side="LONG", entry=100.0, current=101.0, sl=99.0, initial_sl=99.0,
        tp1=102.0, tp2=103.0, qty=1.0, initial_qty=1.0, r_multiple=1.0, holding_min=5.0,
        persona="SCALP_BURST", pyramiding_legs=0, max_pyramiding_legs=3,
    )
    mkt = MarketContext(
        scenario="RANGE", confidence=0.6, weapon_weights={}, trigger_weights={},
        tier_multipliers={}, style_preference="scalp", position_policy={},
        ttl_until=datetime.now(timezone.utc) + timedelta(minutes=10), llm_model="x", llm_latency_ms=0.0,
    )
    return LLMReviewRequest(
        position=pos, market=mkt, multi_tf={}, micro=MicroSnapshot(0, 0, 0, 0, 0),
        triggers_fired=["t"], constraints=SafetyConstraints(),
    )


# ── orchestrator: staleness window env화 ──────────────────────────────────────


def _orch() -> AINativeOrchestrator:
    return AINativeOrchestrator(MagicMock())


def test_pop_env_default_15_byte_identical(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC", raising=False)
    o = _orch()
    pos = MagicMock(); pos.opened_at = "t"
    o._eval_results[("BTCUSDT", "LONG")] = ("RESP", "t", time.time() - 20.0)  # 20s > 15
    assert o.pop_ready_proposal("BTCUSDT", "LONG", pos) is None  # dropped at default 15


def test_pop_env_widened_keeps_fresh(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC", "60")
    o = _orch()
    pos = MagicMock(); pos.opened_at = "t"
    o._eval_results[("BTCUSDT", "LONG")] = ("RESP", "t", time.time() - 30.0)  # 30s < 60
    assert o.pop_ready_proposal("BTCUSDT", "LONG", pos) == "RESP"  # not dropped


def test_pop_explicit_max_age_overrides_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC", "60")
    o = _orch()
    pos = MagicMock(); pos.opened_at = "t"
    o._eval_results[("BTCUSDT", "LONG")] = ("RESP", "t", time.time() - 30.0)
    # 명시 15 → env 60 무시 → drop
    assert o.pop_ready_proposal("BTCUSDT", "LONG", pos, max_age_sec=15.0) is None


def test_pop_invalid_env_falls_back_to_15(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC", "garbage")
    o = _orch()
    pos = MagicMock(); pos.opened_at = "t"
    o._eval_results[("BTCUSDT", "LONG")] = ("RESP", "t", time.time() - 20.0)
    assert o.pop_ready_proposal("BTCUSDT", "LONG", pos) is None


# ── orchestrator: stale-price 재검증 (widen 시에만) ───────────────────────────


def _resp(action="TIGHTEN_SL", propose_price=100.0):
    cm = {} if propose_price is None else {"propose_price": propose_price}
    return LLMReviewResponse(
        action=action, confidence=0.8, reasoning="", params={"new_sl": 99.5},
        context_meta=cm,
    )


def test_stale_price_reason_hold_exempt():
    o = _orch()
    assert o._stale_price_drop_reason(_resp(action="HOLD"), current_price=200.0) is None


def test_stale_price_reason_drift_exceeds_cap(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_PROPOSAL_PRICE_DRIFT_CAP", "0.005")
    o = _orch()
    # propose 100 → apply 101 (1% > 0.5%) → drop
    r = o._stale_price_drop_reason(_resp(propose_price=100.0), current_price=101.0)
    assert r is not None and "price_drift" in r


def test_stale_price_reason_within_cap_ok(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_PROPOSAL_PRICE_DRIFT_CAP", "0.005")
    o = _orch()
    # 0.2% < 0.5% → ok
    assert o._stale_price_drop_reason(_resp(propose_price=100.0), current_price=100.2) is None


def test_stale_price_reason_no_live_price_drops_nonhold():
    o = _orch()
    assert o._stale_price_drop_reason(_resp(), current_price=None) == "no_live_price"
    assert o._stale_price_drop_reason(_resp(), current_price=0.0) == "no_live_price"


def test_stale_price_reason_no_propose_price_delegates():
    o = _orch()
    # propose_price 없음 → executor 액션별 가드에 위임(None)
    assert o._stale_price_drop_reason(_resp(propose_price=None), current_price=150.0) is None


def _orch_with_exec():
    exec_mock = MagicMock()
    exec_mock.execute.return_value = ActionResult(
        action="TIGHTEN_SL", executed=True, dry_run=False, success=True, reason="ok",
    )
    o = AINativeOrchestrator(MagicMock(), executor=exec_mock)
    return o, exec_mock


def test_apply_drops_stale_price_when_widened(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC", "60")   # widened
    monkeypatch.setenv("CRYPTO_AINC_PROPOSAL_PRICE_DRIFT_CAP", "0.005")
    o, exec_mock = _orch_with_exec()
    pos = MagicMock(); pos.symbol = "BTCUSDT"; pos.side = "LONG"
    out = o.apply_proposal(_resp(propose_price=100.0), pos, current_price=105.0)  # 5% drift
    assert out is None
    exec_mock.execute.assert_not_called()  # stale-price → 미적용


def test_apply_default_window_does_not_drop(monkeypatch):
    """default window(15) → stale-price 블록 자체가 skip = byte-identical(executor 호출)."""
    monkeypatch.delenv("CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC", raising=False)
    o, exec_mock = _orch_with_exec()
    pos = MagicMock(); pos.symbol = "BTCUSDT"; pos.side = "LONG"
    out = o.apply_proposal(_resp(propose_price=100.0), pos, current_price=105.0)  # big drift, but default window
    assert out is not None
    exec_mock.execute.assert_called_once()


def test_apply_widened_within_cap_executes(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC", "60")
    monkeypatch.setenv("CRYPTO_AINC_PROPOSAL_PRICE_DRIFT_CAP", "0.005")
    o, exec_mock = _orch_with_exec()
    pos = MagicMock(); pos.symbol = "BTCUSDT"; pos.side = "LONG"
    out = o.apply_proposal(_resp(propose_price=100.0), pos, current_price=100.1)  # 0.1% < cap
    assert out is not None
    exec_mock.execute.assert_called_once()


# ── orchestrator: 진단 계측 ───────────────────────────────────────────────────


def test_diag_inc_and_emit_resets(monkeypatch, caplog):
    from engine.learn.ai_native.orchestrator import _OrchestratorDiag
    monkeypatch.setenv("CRYPTO_AINC_DIAG_INTERVAL_SEC", "300")
    d = _OrchestratorDiag()
    d.inc("propose", 5)
    d.inc("no_llm_skip", 2)
    d.inc("proposal_fallback", 3)
    d.record_latency(45000.0)
    # 주기 미경과 → emit no-op
    d.maybe_emit()
    # 주기 경과 강제
    d._last_emit = time.monotonic() - 9999.0
    with caplog.at_level("INFO", logger="crypto.engine.learn.ai_native.orchestrator"):
        d.maybe_emit()
    msgs = " ".join(r.message for r in caplog.records)
    assert "ainc-diag" in msgs and "propose=5" in msgs and "fallback=3" in msgs
    # 리셋됐는지 (재emit 시 빈 카운트 → no-op)
    d._last_emit = time.monotonic() - 9999.0
    caplog.clear()
    with caplog.at_level("INFO", logger="crypto.engine.learn.ai_native.orchestrator"):
        d.maybe_emit()
    assert not any("ainc-diag" in r.message for r in caplog.records)


# ── action_executor: 주문 게이트가 live current_price 사용 (Codex S1) ──────────


def _exec_pos():
    """실 Position 처럼 mark_price 필드 없음 → mark fallback=entry_price 경로 재현."""
    from engine.execute.execution.base import PositionSide
    return SimpleNamespace(
        symbol="BTCUSDT", side=PositionSide.LONG, entry_price=100.0, quantity=1.0,
        initial_quantity=1.0, leverage=1, stop_loss=98.0, take_profit_1=None, take_profit_2=None,
        trade_style="scalp",
    )


def test_submit_order_uses_live_current_price_for_gate(monkeypatch):
    from engine.learn.ai_native.action_executor import ActionExecutor
    ex = ActionExecutor(MagicMock(), risk_engine=MagicMock())
    captured = {}

    def _cap(req, market_price, action):
        captured["price"] = market_price
        return {"success": True}

    monkeypatch.setattr(ex, "_call_broker", _cap)
    # FULL_EXIT (reduce_only) — current_price 주입 시 게이트가 live 가격 사용
    ex._submit_order("FULL_EXIT", {}, _exec_pos(), current_price=105.0)
    assert captured["price"] == 105.0


def test_submit_order_falls_back_to_entry_when_no_current_price(monkeypatch):
    """current_price 미상(동기/legacy) → 기존 entry fallback = byte-identical."""
    from engine.learn.ai_native.action_executor import ActionExecutor
    ex = ActionExecutor(MagicMock(), risk_engine=MagicMock())
    captured = {}

    def _cap(req, market_price, action):
        captured["price"] = market_price
        return {"success": True}

    monkeypatch.setattr(ex, "_call_broker", _cap)
    ex._submit_order("FULL_EXIT", {}, _exec_pos(), current_price=None)
    assert captured["price"] == 100.0  # entry_price fallback (실 Position 엔 mark_price 없음)


def test_diag_interval_zero_disables(monkeypatch):
    from engine.learn.ai_native.orchestrator import _OrchestratorDiag
    monkeypatch.setenv("CRYPTO_AINC_DIAG_INTERVAL_SEC", "0")
    d = _OrchestratorDiag()
    d.inc("propose")
    d._last_emit = time.monotonic() - 9999.0
    d.maybe_emit()  # interval 0 → no-op (예외 없이)
    # 카운트가 리셋되지 않음(emit 안 함)
    assert d._counts.get("propose") == 1
