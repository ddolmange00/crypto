"""IMP-200 AI Native Core — 스키마 검증 단위테스트."""
from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone

import pytest

from engine.learn.ai_native import (
    ACTIONS,
    LLMReviewRequest,
    LLMReviewResponse,
    MarketContext,
    MicroSnapshot,
    PositionSnapshot,
    SafetyConstraints,
    TFState,
    WeaponSet,
)


# ── 상수 검증 ───────────────────────────────────────────────────────────────

def test_actions_count_is_ten():
    """IMP-200 §3-2: 허용 액션 10종."""
    assert len(ACTIONS) == 10
    assert "HOLD" in ACTIONS
    assert "ADD_PARTIAL" in ACTIONS
    assert "FULL_EXIT" in ACTIONS
    assert "EXTEND_HORIZON" in ACTIONS


def test_actions_no_duplicates():
    assert len(ACTIONS) == len(set(ACTIONS))


# ── WeaponSet ──────────────────────────────────────────────────────────────

def test_weapon_set_is_frozen():
    ws = WeaponSet(
        weights={"TrendPullback": 1.5},
        tier_factors={"btc": 1.0},
        min_score_to_enter=60,
        cooldown_sec=30,
        ttl_until=datetime.now(timezone.utc) + timedelta(minutes=10),
    )
    with pytest.raises(FrozenInstanceError):
        ws.min_score_to_enter = 70  # type: ignore[misc]


def test_weapon_set_is_fresh_true_when_ttl_future():
    ws = WeaponSet(
        weights={},
        tier_factors={},
        min_score_to_enter=60,
        cooldown_sec=30,
        ttl_until=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    assert ws.is_fresh() is True


def test_weapon_set_is_fresh_false_when_ttl_past():
    ws = WeaponSet(
        weights={},
        tier_factors={},
        min_score_to_enter=60,
        cooldown_sec=30,
        ttl_until=datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    assert ws.is_fresh() is False


# ── MarketContext ──────────────────────────────────────────────────────────

def test_market_context_basic():
    ctx = MarketContext(
        scenario="BTC_TREND_ALT_WEAK",
        confidence=0.75,
        weapon_weights={"TrendPullback": 1.5, "Breakdown": 0.5},
        trigger_weights={"vol_spike": 30, "rev_signal": 35},
        tier_multipliers={"btc": 1.2, "major_alt": 0.8, "small_alt": 0.4},
        style_preference="scalp",
        position_policy={"addon_aggressiveness": 0.8},
        ttl_until=datetime.now(timezone.utc) + timedelta(minutes=10),
        llm_model="qwen2.5:7b",
        llm_latency_ms=4200.5,
    )
    assert ctx.scenario == "BTC_TREND_ALT_WEAK"
    assert ctx.is_fresh() is True
    assert ctx.weapon_weights["TrendPullback"] == 1.5
    assert ctx.regime_metadata == {}


def test_market_context_frozen():
    ctx = MarketContext(
        scenario="X",
        confidence=0.5,
        weapon_weights={},
        trigger_weights={},
        tier_multipliers={},
        style_preference="scalp",
        position_policy={},
        ttl_until=datetime.now(timezone.utc) + timedelta(minutes=1),
        llm_model="qwen2.5:7b",
        llm_latency_ms=0.0,
    )
    with pytest.raises(FrozenInstanceError):
        ctx.confidence = 0.9  # type: ignore[misc]


# ── PositionSnapshot ───────────────────────────────────────────────────────

def test_position_snapshot_fields():
    p = PositionSnapshot(
        symbol="BTCUSDT",
        side="LONG",
        entry=67500.0,
        current=68200.0,
        sl=66800.0,
        initial_sl=66800.0,
        tp1=68500.0,
        tp2=69500.0,
        qty=0.05,
        initial_qty=0.05,
        r_multiple=1.0,
        holding_min=23.0,
        persona="SWING_TREND",
        pyramiding_legs=0,
        max_pyramiding_legs=3,
    )
    assert p.side == "LONG"
    assert p.r_multiple == 1.0
    # ⑤-S2: 신규 시나리오 필드 default(하위호환 — 위 생성자는 신규 필드 미전달)
    assert p.scenario_type == ""
    assert p.structural_exit_target is None
    assert p.structural_invalidation is None


def test_position_snapshot_scenario_fields_render():
    """⑤-S2: scenario_type/structural_* 가 LLM POSITION 블록 YAML 에 자동 렌더되는지(_serialize_dataclass)."""
    import yaml

    from engine.learn.ai_native.context_builder import _serialize_dataclass, _yaml_block
    p = PositionSnapshot(
        symbol="ETHUSDT", side="LONG", entry=3000.0, current=3050.0,
        sl=2950.0, initial_sl=2950.0, tp1=3100.0, tp2=3200.0,
        qty=1.0, initial_qty=1.0, r_multiple=1.0, holding_min=10.0,
        persona="SWING_TREND", pyramiding_legs=0, max_pyramiding_legs=3,
        scenario_type="breakout_retest_long",
        structural_exit_target=3300.0, structural_invalidation=2900.0,
    )
    parsed = yaml.safe_load(_yaml_block(_serialize_dataclass(p)))
    assert parsed["scenario_type"] == "breakout_retest_long"
    assert parsed["structural_exit_target"] == 3300.0
    assert parsed["structural_invalidation"] == 2900.0


# ── SafetyConstraints ──────────────────────────────────────────────────────

def test_safety_constraints_defaults():
    s = SafetyConstraints()
    assert s.max_addon_qty_mult == 2.0
    assert s.max_sl_pct == 0.05
    assert s.no_sl_retreat is True
    assert s.max_tp_distance_pct == 0.15


# ── LLMReviewRequest / Response ────────────────────────────────────────────

def _make_request() -> LLMReviewRequest:
    pos = PositionSnapshot(
        symbol="BTCUSDT", side="LONG", entry=67500.0, current=68200.0,
        sl=66800.0, initial_sl=66800.0, tp1=68500.0, tp2=69500.0,
        qty=0.05, initial_qty=0.05, r_multiple=1.0, holding_min=23.0,
        persona="SWING_TREND", pyramiding_legs=0, max_pyramiding_legs=3,
    )
    ctx = MarketContext(
        scenario="BTC_TREND_ALT_WEAK", confidence=0.75,
        weapon_weights={}, trigger_weights={}, tier_multipliers={"btc": 1.0},
        style_preference="scalp", position_policy={},
        ttl_until=datetime.now(timezone.utc) + timedelta(minutes=10),
        llm_model="qwen2.5:7b", llm_latency_ms=0.0,
    )
    tf = {"5m": TFState(ema_align="bull", rsi=58.0, adx=32.0, vol_z=0.8)}
    micro = MicroSnapshot(
        obi=0.32, funding=0.0001, oi_change_5m_pct=0.8,
        recent_liq_long_usd=50000.0, recent_liq_short_usd=1_200_000.0,
    )
    return LLMReviewRequest(
        position=pos, market=ctx, multi_tf=tf, micro=micro,
        triggers_fired=["RSI 5m crossed 60"],
    )


def test_llm_review_request_builds():
    req = _make_request()
    assert req.position.symbol == "BTCUSDT"
    assert "RSI 5m crossed 60" in req.triggers_fired
    assert isinstance(req.constraints, SafetyConstraints)


def test_llm_review_response_valid_action():
    resp = LLMReviewResponse(
        action="ADD_PARTIAL",
        confidence=0.78,
        reasoning="momentum continuation high",
        params={"addon_qty_ratio": 0.5, "new_sl": 67300.0},
        context_meta={"scenario": "BTC_TREND_ALT_WEAK"},
        next_review_in_min=10,
    )
    assert resp.is_valid_action() is True
    assert resp.context_meta["scenario"] == "BTC_TREND_ALT_WEAK"


def test_llm_review_response_invalid_action():
    resp = LLMReviewResponse(action="YOLO_LONG", confidence=0.5, reasoning="x")
    assert resp.is_valid_action() is False


def test_llm_review_response_fallback_default_false():
    resp = LLMReviewResponse(action="HOLD", confidence=0.5, reasoning="")
    assert resp.fallback is False


# ── MicroSnapshot ──────────────────────────────────────────────────────────

def test_micro_snapshot_signs():
    """OBI 부호 / 청산 USD 양수만 검증."""
    m = MicroSnapshot(
        obi=-0.5, funding=-0.0001, oi_change_5m_pct=-1.5,
        recent_liq_long_usd=0.0, recent_liq_short_usd=2_000_000.0,
    )
    assert -1.0 <= m.obi <= 1.0
    assert m.recent_liq_short_usd >= 0
