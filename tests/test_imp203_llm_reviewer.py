"""IMP-203 Sprint 4-B — LLMReviewer + ContextBuilder 단위테스트.

LLM Ollama 호출 X — generate_json mock.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from engine.learn.ai_native.context_builder import build_prompt, parse_response
from engine.learn.ai_native.llm_reviewer import (
    _consensus_from_pair,
    _pick_safer_params,
    conservative_action_on_disagreement,
    dual_review,
    min_agree_confidence,
    sanitize_response,
)
from engine.learn.ai_native.schemas import (
    LLMReviewRequest,
    LLMReviewResponse,
    MarketContext,
    MicroSnapshot,
    PositionSnapshot,
    SafetyConstraints,
    TFState,
)


# ── 헬퍼 ────────────────────────────────────────────────────────────────────


def _position(side="LONG", entry=67500.0, current=68000.0, sl=66800.0, qty=0.05, initial_qty=0.05) -> PositionSnapshot:
    return PositionSnapshot(
        symbol="BTCUSDT",
        side=side,
        entry=entry,
        current=current,
        sl=sl,
        initial_sl=sl,
        tp1=68500.0,
        tp2=69500.0,
        qty=qty,
        initial_qty=initial_qty,
        r_multiple=1.0,
        holding_min=23.0,
        persona="SWING_TREND",
        pyramiding_legs=0,
        max_pyramiding_legs=3,
    )


def _market_ctx() -> MarketContext:
    return MarketContext(
        scenario="BTC_TREND_ALT_WEAK",
        confidence=0.8,
        weapon_weights={"TrendPullbackSignal": 1.5},
        trigger_weights={},
        tier_multipliers={"btc": 1.0},
        style_preference="scalp",
        position_policy={"exit_speed": "fast"},
        ttl_until=datetime.now(timezone.utc) + timedelta(minutes=10),
        llm_model="qwen2.5:7b",
        llm_latency_ms=6300.0,
        regime_metadata={
            "current": "trend_up",
            "previous": "range",
            "changed": True,
            "change_type": "range_to_trend",
            "confidence": 0.8,
        },
    )


def _request(position=None, constraints=None) -> LLMReviewRequest:
    return LLMReviewRequest(
        position=position or _position(),
        market=_market_ctx(),
        multi_tf={"5m": TFState("bull", 58.0, 32.0, 0.8)},
        micro=MicroSnapshot(0.32, 0.0001, 0.8, 50000.0, 1200000.0),
        triggers_fired=["RSI 5m crossed 60", "R+1 reached"],
        history=[],
        constraints=constraints or SafetyConstraints(),
    )


def _llm_meta(model="qwen2.5:7b", latency=6300.0):
    return {"model": model, "role": "realtime_a", "latency_ms": latency, "fallback_reason": None}


# ── env 토글 ────────────────────────────────────────────────────────────────


def test_min_agree_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_MIN_AGREE_CONF", raising=False)
    assert min_agree_confidence() == 0.6


def test_min_agree_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_MIN_AGREE_CONF", "0.75")
    assert min_agree_confidence() == 0.75


def test_conservative_action_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_DISAGREE_ACTION", raising=False)
    assert conservative_action_on_disagreement() == "HOLD"


def test_conservative_action_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_DISAGREE_ACTION", "TIGHTEN_SL")
    assert conservative_action_on_disagreement() == "TIGHTEN_SL"


def test_conservative_action_invalid_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_DISAGREE_ACTION", "BOGUS_ACTION")
    assert conservative_action_on_disagreement() == "HOLD"


# ── parse_response ─────────────────────────────────────────────────────────


def test_parse_response_full():
    parsed = {
        "action": "ADD_PARTIAL",
        "confidence": 0.78,
        "reasoning": "momentum strong",
        "params": {"addon_qty_ratio": 0.5},
        "next_review_in_min": 15,
        "risk_flags": ["short_squeeze"],
    }
    resp = parse_response(parsed, _llm_meta())
    assert resp.action == "ADD_PARTIAL"
    assert resp.confidence == 0.78
    assert resp.params["addon_qty_ratio"] == 0.5
    assert resp.next_review_in_min == 15
    assert resp.risk_flags == ["short_squeeze"]
    assert resp.llm_model == "qwen2.5:7b"
    assert resp.fallback is False


def test_parse_response_unknown_action_to_hold():
    resp = parse_response({"action": "TELEPORT", "confidence": 0.9}, _llm_meta())
    assert resp.action == "HOLD"


def test_parse_response_confidence_clamps():
    resp = parse_response({"action": "HOLD", "confidence": 5.0}, _llm_meta())
    assert resp.confidence == 1.0
    resp2 = parse_response({"action": "HOLD", "confidence": -0.5}, _llm_meta())
    assert resp2.confidence == 0.0


def test_parse_response_next_review_clamps():
    resp = parse_response({"action": "HOLD", "next_review_in_min": 999}, _llm_meta())
    assert resp.next_review_in_min == 60
    resp2 = parse_response({"action": "HOLD", "next_review_in_min": 0}, _llm_meta())
    assert resp2.next_review_in_min == 1


def test_parse_response_invalid_types_fallback():
    resp = parse_response({"action": "HOLD", "confidence": "nan", "params": "junk"}, _llm_meta())
    assert resp.confidence == 0.5
    assert resp.params == {}


# ── build_prompt ───────────────────────────────────────────────────────────


def test_build_prompt_contains_sections():
    p = build_prompt(_request())
    for section in (
        "POSITION:", "MARKET CONTEXT:", "MULTI-TIMEFRAME STATE:",
        "MICROSTRUCTURE:", "TRIGGERS FIRED", "SAFETY CONSTRAINTS",
        "ALLOWED ACTIONS", "strict JSON",
    ):
        assert section in p


def test_build_prompt_includes_triggers():
    req = _request()
    p = build_prompt(req)
    assert "RSI 5m crossed 60" in p
    assert "R+1 reached" in p


def test_build_prompt_includes_regime_metadata():
    p = build_prompt(_request())
    assert "regime_metadata" in p
    assert "range_to_trend" in p


def test_build_prompt_lists_all_actions():
    p = build_prompt(_request())
    for action in ("HOLD", "ADD_PARTIAL", "TIGHTEN_SL", "FULL_EXIT", "EXTEND_HORIZON"):
        assert action in p


# ── sanitize_response — SL 후퇴 ────────────────────────────────────────────


def test_sanitize_long_sl_retreat_blocked():
    """LONG: new_sl < current_sl → 후퇴 차단."""
    resp = LLMReviewResponse(
        action="TIGHTEN_SL",
        confidence=0.9,
        reasoning="",
        params={"new_sl": 66500.0},  # 현재 sl=66800 보다 낮음 → 후퇴
    )
    pos = _position(sl=66800.0)
    constraints = SafetyConstraints(no_sl_retreat=True)
    out = sanitize_response(resp, pos, constraints)
    assert "new_sl" not in out.params
    assert out.action == "HOLD"
    assert "sl_retreat_blocked" in out.risk_flags


def test_sanitize_short_sl_retreat_blocked():
    """SHORT: new_sl > current_sl → 후퇴 차단."""
    resp = LLMReviewResponse(
        action="TIGHTEN_SL",
        confidence=0.9,
        reasoning="",
        params={"new_sl": 68500.0},  # 현재 sl=68000 보다 큼 → 후퇴
    )
    pos = _position(side="SHORT", entry=67500.0, current=67000.0, sl=68000.0)
    constraints = SafetyConstraints(no_sl_retreat=True)
    out = sanitize_response(resp, pos, constraints)
    assert "new_sl" not in out.params
    assert out.action == "HOLD"


def test_sanitize_sl_distance_cap():
    """new_sl 가 max_sl_pct 초과 → 거부."""
    resp = LLMReviewResponse(
        action="TIGHTEN_SL",
        confidence=0.9,
        reasoning="",
        params={"new_sl": 50000.0},  # current=68000, 거리 ~26% > 5% cap
    )
    pos = _position()
    constraints = SafetyConstraints(max_sl_pct=0.05, no_sl_retreat=False)
    out = sanitize_response(resp, pos, constraints)
    assert "new_sl" not in out.params
    assert "sl_distance_exceeds_cap" in out.risk_flags


def test_sanitize_valid_sl_passes():
    resp = LLMReviewResponse(
        action="TIGHTEN_SL",
        confidence=0.9,
        reasoning="",
        params={"new_sl": 67200.0},  # 현재 sl=66800 보다 위 (LONG SL 상향)
    )
    pos = _position(sl=66800.0, current=68000.0)
    out = sanitize_response(resp, pos, SafetyConstraints())
    assert out.params["new_sl"] == 67200.0
    assert out.action == "TIGHTEN_SL"


# ── sanitize — addon cap ───────────────────────────────────────────────────


def test_sanitize_addon_cap_capped():
    """ADD_PARTIAL: 누적 qty > max_addon_qty_mult × initial → 줄임."""
    pos = _position(qty=0.08, initial_qty=0.05)   # 이미 1.6× initial
    resp = LLMReviewResponse(
        action="ADD_PARTIAL",
        confidence=0.8,
        reasoning="",
        params={"addon_qty_ratio": 1.0},   # +1.0× initial → total 2.6×, cap 2.0
    )
    constraints = SafetyConstraints(max_addon_qty_mult=2.0)
    out = sanitize_response(resp, pos, constraints)
    assert out.action == "ADD_PARTIAL"
    # allowed = 2.0×0.05 - 0.08 = 0.02, ratio = 0.02/0.05 = 0.4
    assert out.params["addon_qty_ratio"] == 0.4
    assert "addon_capped" in out.risk_flags


def test_sanitize_addon_cap_full_block():
    """이미 cap 도달 — addon 불가 → HOLD."""
    pos = _position(qty=0.10, initial_qty=0.05)  # 이미 2.0× — cap 정확히
    resp = LLMReviewResponse(
        action="ADD_PARTIAL", confidence=0.8, reasoning="",
        params={"addon_qty_ratio": 0.5},
    )
    out = sanitize_response(resp, pos, SafetyConstraints(max_addon_qty_mult=2.0))
    assert out.action == "HOLD"
    assert "addon_cap_reached" in out.risk_flags


# ── sanitize — exit / hedge ────────────────────────────────────────────────


def test_sanitize_partial_exit_clamps():
    resp = LLMReviewResponse(
        action="PARTIAL_EXIT", confidence=0.9, reasoning="",
        params={"exit_ratio": 1.5},  # > 1.0 → clamp
    )
    out = sanitize_response(resp, _position(), SafetyConstraints())
    assert out.params["exit_ratio"] == 1.0


def test_sanitize_partial_exit_zero_to_hold():
    resp = LLMReviewResponse(
        action="PARTIAL_EXIT", confidence=0.9, reasoning="",
        params={"exit_ratio": 0.0},
    )
    out = sanitize_response(resp, _position(), SafetyConstraints())
    assert out.action == "HOLD"


def test_sanitize_hedge_caps_half():
    resp = LLMReviewResponse(
        action="HEDGE_SMALL", confidence=0.7, reasoning="",
        params={"hedge_qty_ratio": 0.9},
    )
    out = sanitize_response(resp, _position(), SafetyConstraints())
    assert out.params["hedge_qty_ratio"] == 0.5


# ── sanitize — trail_atr_mult clamp [0.5, 10.0] ────────────────────────────


def test_sanitize_trail_mult_clamps_upper():
    """LLM이 100 같은 말도 안 되는 값 응답 → 10.0 으로 clamp."""
    resp = LLMReviewResponse(
        action="TRAIL_LOOSE", confidence=0.8, reasoning="",
        params={"trail_atr_mult": 100.0},
    )
    out = sanitize_response(resp, _position(), SafetyConstraints())
    assert out.params["trail_atr_mult"] == 10.0
    assert "trail_mult_clamped" in out.risk_flags


def test_sanitize_trail_mult_clamps_lower():
    """0.1 같은 너무 타이트한 값 → 0.5 로 clamp."""
    resp = LLMReviewResponse(
        action="TRAIL_TIGHT", confidence=0.7, reasoning="",
        params={"trail_atr_mult": 0.1},
    )
    out = sanitize_response(resp, _position(), SafetyConstraints())
    assert out.params["trail_atr_mult"] == 0.5
    assert "trail_mult_clamped" in out.risk_flags


def test_sanitize_trail_mult_valid_passes():
    """범위 안 값은 그대로 통과."""
    resp = LLMReviewResponse(
        action="TRAIL_LOOSE", confidence=0.7, reasoning="",
        params={"trail_atr_mult": 2.5},
    )
    out = sanitize_response(resp, _position(), SafetyConstraints())
    assert out.params["trail_atr_mult"] == 2.5
    assert "trail_mult_clamped" not in out.risk_flags


def test_sanitize_trail_mult_missing_falls_back_hold():
    """trail_atr_mult 빠짐 또는 0 → HOLD fallback."""
    resp = LLMReviewResponse(
        action="TRAIL_LOOSE", confidence=0.7, reasoning="",
        params={},
    )
    out = sanitize_response(resp, _position(), SafetyConstraints())
    assert out.action == "HOLD"
    assert "trail_mult_missing" in out.risk_flags


# ── sanitize — TP distance ─────────────────────────────────────────────────


def test_sanitize_new_tp2_distance_cap():
    resp = LLMReviewResponse(
        action="EXTEND_HORIZON", confidence=0.8, reasoning="",
        params={"new_tp2": 200000.0},  # current=68000, 거리 ~194% > 15%
    )
    out = sanitize_response(resp, _position(), SafetyConstraints(max_tp_distance_pct=0.15))
    assert "new_tp2" not in out.params
    assert "new_tp2_distance_exceeds_cap" in out.risk_flags
    # IMP-370 backstop: 유효 new_tp2 제거 → 근거없는 swing flip 방지 위해 HOLD 강등
    assert out.action == "HOLD"
    assert "extend_horizon_no_valid_tp2" in out.risk_flags


def test_sanitize_extend_horizon_missing_tp2_downgrades_hold():
    """IMP-370: EXTEND_HORIZON 인데 new_tp2 아예 없음 → HOLD (swing flip 차단)."""
    resp = LLMReviewResponse(
        action="EXTEND_HORIZON", confidence=0.8, reasoning="", params={},
    )
    out = sanitize_response(resp, _position(), SafetyConstraints())
    assert out.action == "HOLD"
    assert "extend_horizon_no_valid_tp2" in out.risk_flags


def test_sanitize_downgrade_horizon_missing_tp1_downgrades_hold():
    """IMP-370: DOWNGRADE_HORIZON 인데 new_tp1 없음 → HOLD (scalp flip 차단)."""
    resp = LLMReviewResponse(
        action="DOWNGRADE_HORIZON", confidence=0.8, reasoning="", params={},
    )
    out = sanitize_response(resp, _position(), SafetyConstraints())
    assert out.action == "HOLD"
    assert "downgrade_horizon_no_valid_tp1" in out.risk_flags


def test_sanitize_extend_horizon_valid_tp2_stays():
    """IMP-370: 유효 new_tp2(거리 cap 내) → EXTEND_HORIZON 유지."""
    resp = LLMReviewResponse(
        action="EXTEND_HORIZON", confidence=0.8, reasoning="",
        params={"new_tp2": 69500.0},  # current=68000, 거리 ~2.2% < 15%
    )
    out = sanitize_response(resp, _position(), SafetyConstraints(max_tp_distance_pct=0.15))
    assert out.action == "EXTEND_HORIZON"
    assert out.params["new_tp2"] == 69500.0


# ── _consensus_from_pair ───────────────────────────────────────────────────


def test_consensus_both_agree_executes():
    """둘 다 같은 액션 + 평균 confidence ≥ 0.6 → 그 액션 실행."""
    parsed_a = {"action": "ADD_PARTIAL", "confidence": 0.7, "params": {"addon_qty_ratio": 0.5}}
    parsed_b = {"action": "ADD_PARTIAL", "confidence": 0.65, "params": {"addon_qty_ratio": 0.4}}
    req = _request()
    out = _consensus_from_pair(parsed_a, _llm_meta("qwen2.5:7b"), parsed_b, _llm_meta("llama3.1:8b"), req)
    assert out.action == "ADD_PARTIAL"
    # 더 작은 ratio 선택 (보수)
    assert out.params["addon_qty_ratio"] == 0.4
    assert "qwen" in out.llm_model and "llama" in out.llm_model
    assert out.fallback is False


def test_consensus_disagree_falls_back_to_hold():
    parsed_a = {"action": "ADD_PARTIAL", "confidence": 0.7, "params": {"addon_qty_ratio": 0.5}}
    parsed_b = {"action": "FULL_EXIT", "confidence": 0.8, "params": {}}
    req = _request()
    out = _consensus_from_pair(parsed_a, _llm_meta(), parsed_b, _llm_meta(), req)
    assert out.action == "HOLD"
    assert out.fallback is True
    assert any("disagree" in f for f in out.risk_flags)


def test_consensus_low_confidence_falls_back():
    parsed_a = {"action": "ADD_PARTIAL", "confidence": 0.3, "params": {}}
    parsed_b = {"action": "ADD_PARTIAL", "confidence": 0.4, "params": {}}
    req = _request()
    out = _consensus_from_pair(parsed_a, _llm_meta(), parsed_b, _llm_meta(), req)
    # avg=0.35 < 0.6 → 불일치 처리
    assert out.action == "HOLD"
    assert out.fallback is True


def test_consensus_a_only_proceeds():
    parsed_a = {"action": "TIGHTEN_SL", "confidence": 0.8, "params": {"new_sl": 67200.0}}
    req = _request()
    out = _consensus_from_pair(parsed_a, _llm_meta("qwen2.5:7b"), None, {"model": "", "latency_ms": 0}, req)
    assert out.action == "TIGHTEN_SL"
    assert out.fallback is True
    assert any("a_only" in f for f in out.risk_flags)


def test_consensus_b_only_proceeds():
    parsed_b = {"action": "PARTIAL_EXIT", "confidence": 0.7, "params": {"exit_ratio": 0.3}}
    req = _request()
    out = _consensus_from_pair(None, {"model": "", "latency_ms": 0}, parsed_b, _llm_meta("llama3.1:8b"), req)
    assert out.action == "PARTIAL_EXIT"
    assert out.fallback is True


def test_consensus_both_fail_fallback_hold():
    req = _request()
    out = _consensus_from_pair(None, {}, None, {}, req)
    assert out.action == "HOLD"
    assert out.fallback is True
    assert "llm_dual_fail" in out.risk_flags


def test_consensus_tighten_sl_safer_on_disagree(monkeypatch):
    """env CRYPTO_AINC_DISAGREE_ACTION=TIGHTEN_SL → 둘 중 TIGHTEN_SL 있으면 그것 채택."""
    monkeypatch.setenv("CRYPTO_AINC_DISAGREE_ACTION", "TIGHTEN_SL")
    parsed_a = {"action": "ADD_PARTIAL", "confidence": 0.7, "params": {}}
    parsed_b = {"action": "TIGHTEN_SL", "confidence": 0.7, "params": {"new_sl": 67200.0}}
    # avg = 0.7 ≥ 0.6 BUT 액션 불일치
    req = _request()
    out = _consensus_from_pair(parsed_a, _llm_meta(), parsed_b, _llm_meta(), req)
    assert out.action == "TIGHTEN_SL"
    assert out.fallback is True
    assert "disagree_safer" in str(out.risk_flags)


# ── _pick_safer_params ─────────────────────────────────────────────────────


def test_pick_safer_addon_smaller_ratio():
    a = LLMReviewResponse(action="ADD_PARTIAL", confidence=0.7, reasoning="", params={"addon_qty_ratio": 0.5})
    b = LLMReviewResponse(action="ADD_PARTIAL", confidence=0.7, reasoning="", params={"addon_qty_ratio": 0.3})
    assert _pick_safer_params(a, b) is b


def test_pick_safer_exit_larger_ratio():
    a = LLMReviewResponse(action="PARTIAL_EXIT", confidence=0.7, reasoning="", params={"exit_ratio": 0.3})
    b = LLMReviewResponse(action="PARTIAL_EXIT", confidence=0.7, reasoning="", params={"exit_ratio": 0.5})
    assert _pick_safer_params(a, b) is b


def test_pick_safer_hedge_smaller_ratio():
    a = LLMReviewResponse(action="HEDGE_SMALL", confidence=0.7, reasoning="", params={"hedge_qty_ratio": 0.3})
    b = LLMReviewResponse(action="HEDGE_SMALL", confidence=0.7, reasoning="", params={"hedge_qty_ratio": 0.1})
    assert _pick_safer_params(a, b) is b


# ── dual_review (threading + mock) ─────────────────────────────────────────


def test_dual_review_uses_threading_mock_agree(monkeypatch):
    """전체 흐름 — generate_json mock 으로 합의 케이스 검증 (legacy dual 모드)."""
    monkeypatch.setenv("CRYPTO_AINC_REVIEW_MODE", "dual")

    def _gen(role, prompt, **kwargs):
        action = "ADD_PARTIAL"
        ratio = 0.5 if "realtime_a" == role.value else 0.4
        model = "qwen2.5:7b" if role.value == "realtime_a" else "llama3.1:8b"
        return (
            {"action": action, "confidence": 0.7, "params": {"addon_qty_ratio": ratio}},
            {"model": model, "role": role.value, "latency_ms": 6000.0},
        )

    with patch("engine.learn.ai_native.llm_reviewer.generate_json", _gen):
        out = dual_review(_request())
    assert out.action == "ADD_PARTIAL"
    assert out.params["addon_qty_ratio"] == 0.4   # safer
    assert "qwen" in out.llm_model and "llama" in out.llm_model
    assert out.fallback is False


def test_dual_review_one_fails_other_proceeds(monkeypatch):
    """REALTIME_A 만 응답, B 는 fail — A 단독 진행 (legacy dual 모드)."""
    monkeypatch.setenv("CRYPTO_AINC_REVIEW_MODE", "dual")

    def _gen(role, prompt, **kwargs):
        if role.value == "realtime_a":
            return (
                {"action": "TIGHTEN_SL", "confidence": 0.8, "params": {"new_sl": 67200.0}},
                {"model": "qwen2.5:7b", "role": role.value, "latency_ms": 6000.0},
            )
        return None, {"model": "llama3.1:8b", "role": role.value, "latency_ms": 60000.0, "fallback_reason": "timeout"}

    with patch("engine.learn.ai_native.llm_reviewer.generate_json", _gen):
        out = dual_review(_request())
    assert out.action == "TIGHTEN_SL"
    assert out.fallback is True


def test_dual_review_both_fail_hold(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_REVIEW_MODE", "dual")

    def _gen(role, prompt, **kwargs):
        return None, {"model": "", "role": role.value, "latency_ms": 0, "fallback_reason": "fail"}

    with patch("engine.learn.ai_native.llm_reviewer.generate_json", _gen):
        out = dual_review(_request())
    assert out.action == "HOLD"
    assert out.fallback is True
    assert "llm_dual_fail" in out.risk_flags


# ── Self-Consistency (Wang et al. 2022) ────────────────────────────────────


def test_sc_mode_default_is_self_consistency(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_REVIEW_MODE", raising=False)
    from engine.learn.ai_native.llm_reviewer import review_mode
    assert review_mode() == "self_consistency"


def test_sc_n_samples_default(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_SC_N_SAMPLES", raising=False)
    from engine.learn.ai_native.llm_reviewer import sc_n_samples
    assert sc_n_samples() == 3


def test_sc_n_samples_clamped(monkeypatch):
    # IMP-370: min clamp 하한 2→1 (단일 ollama relief 로 n=1 허용)
    from engine.learn.ai_native.llm_reviewer import sc_n_samples
    monkeypatch.setenv("CRYPTO_AINC_SC_N_SAMPLES", "1")
    assert sc_n_samples() == 1  # IMP-370: n=1 now allowed
    monkeypatch.setenv("CRYPTO_AINC_SC_N_SAMPLES", "0")
    assert sc_n_samples() == 1  # below-range clamps up to 1
    monkeypatch.setenv("CRYPTO_AINC_SC_N_SAMPLES", "20")
    assert sc_n_samples() == 7  # max clamp


def test_sc_review_majority_executes(monkeypatch):
    """3 samples 중 2 같은 action → 다수결 채택."""
    monkeypatch.setenv("CRYPTO_AINC_REVIEW_MODE", "self_consistency")
    monkeypatch.setenv("CRYPTO_AINC_SC_N_SAMPLES", "3")
    monkeypatch.setenv("CRYPTO_AINC_MIN_AGREE_CONF", "0.6")

    calls = {"n": 0}
    samples = [
        ({"action": "ADD_PARTIAL", "confidence": 0.75, "params": {"addon_qty_ratio": 0.5}},
         {"model": "qwen2.5:7b", "role": "realtime_a", "latency_ms": 1500.0}),
        ({"action": "ADD_PARTIAL", "confidence": 0.70, "params": {"addon_qty_ratio": 0.3}},
         {"model": "qwen2.5:7b", "role": "realtime_a", "latency_ms": 1600.0}),
        ({"action": "HOLD", "confidence": 0.50, "params": {}},
         {"model": "qwen2.5:7b", "role": "realtime_a", "latency_ms": 1400.0}),
    ]

    def _gen(role, prompt, **kwargs):
        i = calls["n"]
        calls["n"] += 1
        return samples[i]

    with patch("engine.learn.ai_native.llm_reviewer.generate_json", _gen):
        out = dual_review(_request())

    assert out.action == "ADD_PARTIAL"
    assert out.params["addon_qty_ratio"] == 0.3   # safer (작은 ratio)
    assert "sc_n=3" in out.llm_model
    assert out.fallback is False


def test_sc_review_n1_single_sample_executes(monkeypatch):
    """IMP-370: n=1 — 단일 샘플이 1회만 호출되고 그대로 채택(needed=1//2+1=1)."""
    monkeypatch.setenv("CRYPTO_AINC_REVIEW_MODE", "self_consistency")
    monkeypatch.setenv("CRYPTO_AINC_SC_N_SAMPLES", "1")
    monkeypatch.setenv("CRYPTO_AINC_MIN_AGREE_CONF", "0.6")

    calls = {"n": 0}

    def _gen(role, prompt, **kwargs):
        calls["n"] += 1
        return (
            {"action": "TIGHTEN_SL", "confidence": 0.8, "params": {}},
            {"model": "qwen2.5:3b", "role": "realtime_a", "latency_ms": 3400.0},
        )

    with patch("engine.learn.ai_native.llm_reviewer.generate_json", _gen):
        out = dual_review(_request())

    assert calls["n"] == 1            # 단 1회 LLM 호출 (3배 절감)
    assert out.action == "TIGHTEN_SL"
    assert out.fallback is False
    assert "sc_n=1" in out.llm_model


def test_sc_review_no_majority_falls_back_hold(monkeypatch):
    """3 samples 전부 다른 action → 과반수 없음 → HOLD."""
    monkeypatch.setenv("CRYPTO_AINC_REVIEW_MODE", "self_consistency")
    monkeypatch.setenv("CRYPTO_AINC_SC_N_SAMPLES", "3")

    calls = {"n": 0}
    samples = [
        ({"action": "ADD_PARTIAL", "confidence": 0.7, "params": {}},
         {"model": "qwen2.5:7b", "role": "realtime_a", "latency_ms": 1500.0}),
        ({"action": "PARTIAL_EXIT", "confidence": 0.7, "params": {"exit_ratio": 0.3}},
         {"model": "qwen2.5:7b", "role": "realtime_a", "latency_ms": 1500.0}),
        ({"action": "HOLD", "confidence": 0.6, "params": {}},
         {"model": "qwen2.5:7b", "role": "realtime_a", "latency_ms": 1500.0}),
    ]

    def _gen(role, prompt, **kwargs):
        i = calls["n"]
        calls["n"] += 1
        return samples[i]

    with patch("engine.learn.ai_native.llm_reviewer.generate_json", _gen):
        out = dual_review(_request())

    assert out.action == "HOLD"
    assert out.fallback is True
    assert any("sc_no_majority" in f for f in out.risk_flags)


def test_sc_review_no_majority_picks_tighten_sl_safer(monkeypatch):
    """과반수 없지만 TIGHTEN_SL 1개 있으면 안전 우선 채택."""
    monkeypatch.setenv("CRYPTO_AINC_REVIEW_MODE", "self_consistency")
    monkeypatch.setenv("CRYPTO_AINC_SC_N_SAMPLES", "3")

    calls = {"n": 0}
    samples = [
        ({"action": "ADD_PARTIAL", "confidence": 0.7, "params": {}},
         {"model": "qwen2.5:7b", "role": "realtime_a", "latency_ms": 1500.0}),
        ({"action": "TIGHTEN_SL", "confidence": 0.8, "params": {"new_sl": 67200.0}},
         {"model": "qwen2.5:7b", "role": "realtime_a", "latency_ms": 1500.0}),
        ({"action": "PARTIAL_EXIT", "confidence": 0.6, "params": {"exit_ratio": 0.3}},
         {"model": "qwen2.5:7b", "role": "realtime_a", "latency_ms": 1500.0}),
    ]

    def _gen(role, prompt, **kwargs):
        i = calls["n"]
        calls["n"] += 1
        return samples[i]

    with patch("engine.learn.ai_native.llm_reviewer.generate_json", _gen):
        out = dual_review(_request())

    assert out.action == "TIGHTEN_SL"
    assert out.fallback is True
    assert "sc_no_majority_safer" in str(out.risk_flags)


def test_sc_review_all_fail_holds(monkeypatch):
    """모든 sample fail → fallback HOLD."""
    monkeypatch.setenv("CRYPTO_AINC_REVIEW_MODE", "self_consistency")
    monkeypatch.setenv("CRYPTO_AINC_SC_N_SAMPLES", "3")

    def _gen(role, prompt, **kwargs):
        return None, {"model": "", "role": "realtime_a", "latency_ms": 0, "fallback_reason": "timeout"}

    with patch("engine.learn.ai_native.llm_reviewer.generate_json", _gen):
        out = dual_review(_request())

    assert out.action == "HOLD"
    assert out.fallback is True
    assert any("sc_all_fail" in f for f in out.risk_flags)


def test_sc_review_low_avg_confidence_falls_back(monkeypatch):
    """다수결 액션이지만 평균 confidence < threshold → HOLD."""
    monkeypatch.setenv("CRYPTO_AINC_REVIEW_MODE", "self_consistency")
    monkeypatch.setenv("CRYPTO_AINC_SC_N_SAMPLES", "3")
    monkeypatch.setenv("CRYPTO_AINC_MIN_AGREE_CONF", "0.7")

    calls = {"n": 0}
    samples = [
        ({"action": "ADD_PARTIAL", "confidence": 0.4, "params": {}},
         {"model": "qwen2.5:7b", "role": "realtime_a", "latency_ms": 1500.0}),
        ({"action": "ADD_PARTIAL", "confidence": 0.5, "params": {}},
         {"model": "qwen2.5:7b", "role": "realtime_a", "latency_ms": 1500.0}),
        ({"action": "ADD_PARTIAL", "confidence": 0.6, "params": {}},
         {"model": "qwen2.5:7b", "role": "realtime_a", "latency_ms": 1500.0}),
    ]

    def _gen(role, prompt, **kwargs):
        i = calls["n"]
        calls["n"] += 1
        return samples[i]

    with patch("engine.learn.ai_native.llm_reviewer.generate_json", _gen):
        out = dual_review(_request())

    assert out.action == "HOLD"
    assert out.fallback is True
    assert any("sc_low_conf" in f for f in out.risk_flags)
