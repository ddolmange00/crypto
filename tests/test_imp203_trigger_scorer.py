"""IMP-203 Sprint 4-A — TriggerScorer 단위테스트."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from engine.learn.ai_native import MarketContext
from engine.learn.ai_native.trigger_scorer import (
    TriggerCooldown,
    TriggerDecision,
    TriggerEvent,
    TriggerScorer,
    base_weight,
    compute_score,
    trigger_cooldown_sec,
    trigger_immediate_threshold,
    trigger_threshold,
)


# ── 헬퍼 ────────────────────────────────────────────────────────────────────


def _ctx(trigger_weights: dict | None = None, scenario: str = "TEST") -> MarketContext:
    return MarketContext(
        scenario=scenario,
        confidence=0.8,
        weapon_weights={},
        trigger_weights=trigger_weights or {},
        tier_multipliers={"btc": 1.0, "major_alt": 1.0, "small_alt": 1.0},
        style_preference="mixed",
        position_policy={},
        ttl_until=datetime.now(timezone.utc) + timedelta(minutes=10),
        llm_model="test",
        llm_latency_ms=0.0,
    )


# ── env 토글 ────────────────────────────────────────────────────────────────


def test_default_thresholds(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_TRIGGER_THRESHOLD", raising=False)
    monkeypatch.delenv("CRYPTO_AINC_TRIGGER_IMMEDIATE", raising=False)
    monkeypatch.delenv("CRYPTO_AINC_TRIGGER_COOLDOWN_SEC", raising=False)
    assert trigger_threshold() == 60
    assert trigger_immediate_threshold() == 100
    assert trigger_cooldown_sec() == 30


def test_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_TRIGGER_THRESHOLD", "45")
    monkeypatch.setenv("CRYPTO_AINC_TRIGGER_IMMEDIATE", "120")
    monkeypatch.setenv("CRYPTO_AINC_TRIGGER_COOLDOWN_SEC", "20")
    assert trigger_threshold() == 45
    assert trigger_immediate_threshold() == 120
    assert trigger_cooldown_sec() == 20


def test_env_invalid_falls_back(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_TRIGGER_THRESHOLD", "junk")
    assert trigger_threshold() == 60


# ── base_weight ────────────────────────────────────────────────────────────


def test_base_weight_known():
    assert base_weight("atr_spike") == 30.0
    assert base_weight("opposite_signal") == 35.0
    assert base_weight("heartbeat_30m") == 60.0


def test_base_weight_unknown_zero():
    assert base_weight("nonexistent_trigger") == 0.0


# ── compute_score ──────────────────────────────────────────────────────────


def test_compute_score_no_events_zero():
    score, contributing = compute_score([])
    assert score == 0
    assert contributing == ()


def test_compute_score_single_event_default_weight():
    events = [TriggerEvent("atr_spike")]
    score, contributing = compute_score(events)
    assert score == 30
    assert contributing == (("atr_spike", 30.0),)


def test_compute_score_multiple_sum():
    events = [
        TriggerEvent("atr_spike"),         # 30
        TriggerEvent("volume_spike"),      # 25
        TriggerEvent("rsi_extreme"),       # 15
    ]
    score, _ = compute_score(events)
    assert score == 70


def test_heartbeat_30m_reaches_default_threshold():
    scorer = TriggerScorer(threshold=60, immediate_threshold=100)
    decision = scorer.evaluate("BTCUSDT", "LONG", [TriggerEvent("heartbeat_30m")])
    assert decision.score == 60
    assert decision.should_call_llm is True


def test_compute_score_intensity_multiplier():
    events = [TriggerEvent("atr_spike", intensity=1.5)]
    score, _ = compute_score(events)
    assert score == 45  # 30 * 1.5


def test_compute_score_intensity_clamps():
    # intensity > 2.0 → clamp 2.0
    events = [TriggerEvent("atr_spike", intensity=10.0)]
    score, _ = compute_score(events)
    assert score == 60  # 30 * 2.0


def test_compute_score_ctx_trigger_weight_boost():
    ctx = _ctx(trigger_weights={"atr_spike": 1.5})
    events = [TriggerEvent("atr_spike")]
    score, _ = compute_score(events, ctx=ctx)
    assert score == 45  # 30 * 1.5


def test_compute_score_ctx_trigger_weight_dampen():
    ctx = _ctx(trigger_weights={"atr_spike": 0.5})
    events = [TriggerEvent("atr_spike")]
    score, _ = compute_score(events, ctx=ctx)
    assert score == 15


def test_compute_score_ctx_weight_clamp():
    ctx = _ctx(trigger_weights={"atr_spike": 5.0})  # clamp 2.0
    events = [TriggerEvent("atr_spike")]
    score, _ = compute_score(events, ctx=ctx)
    assert score == 60


def test_compute_score_unknown_event_skipped():
    events = [TriggerEvent("atr_spike"), TriggerEvent("nonsense_trigger")]
    score, contributing = compute_score(events)
    assert score == 30
    assert len(contributing) == 1


def test_compute_score_max_clamp_200():
    # 10개 변수 sum > 200
    events = [TriggerEvent("opposite_signal", intensity=2.0) for _ in range(10)]
    # 35 * 2 * 10 = 700 → clamp 200
    score, _ = compute_score(events)
    assert score == 200


# ── TriggerCooldown ────────────────────────────────────────────────────────


def test_cooldown_not_blocked_initially():
    cd = TriggerCooldown(cooldown_sec=30)
    assert cd.is_blocked("BTCUSDT", "LONG") is False


def test_cooldown_blocks_after_fire():
    cd = TriggerCooldown(cooldown_sec=30)
    now = datetime.now(timezone.utc)
    cd.mark_fired("BTCUSDT", "LONG", now=now)
    assert cd.is_blocked("BTCUSDT", "LONG", now=now) is True
    # 5초 후 — 아직 블록
    assert cd.is_blocked("BTCUSDT", "LONG", now=now + timedelta(seconds=5)) is True
    # 31초 후 — 해제
    assert cd.is_blocked("BTCUSDT", "LONG", now=now + timedelta(seconds=31)) is False


def test_cooldown_separates_symbols():
    cd = TriggerCooldown(cooldown_sec=30)
    now = datetime.now(timezone.utc)
    cd.mark_fired("BTCUSDT", "LONG", now=now)
    assert cd.is_blocked("ETHUSDT", "LONG", now=now) is False
    assert cd.is_blocked("BTCUSDT", "SHORT", now=now) is False


def test_cooldown_reset():
    cd = TriggerCooldown(cooldown_sec=30)
    now = datetime.now(timezone.utc)
    cd.mark_fired("BTCUSDT", "LONG", now=now)
    cd.reset("BTCUSDT", "LONG")
    assert cd.is_blocked("BTCUSDT", "LONG", now=now) is False


def test_cooldown_reset_all():
    cd = TriggerCooldown(cooldown_sec=30)
    now = datetime.now(timezone.utc)
    cd.mark_fired("BTCUSDT", "LONG", now=now)
    cd.mark_fired("ETHUSDT", "SHORT", now=now)
    cd.reset_all()
    assert cd.is_blocked("BTCUSDT", "LONG", now=now) is False
    assert cd.is_blocked("ETHUSDT", "SHORT", now=now) is False


# ── TriggerScorer.evaluate ─────────────────────────────────────────────────


def test_evaluate_below_threshold_does_not_call():
    scorer = TriggerScorer(threshold=60, immediate_threshold=100)
    events = [TriggerEvent("rsi_extreme")]  # 15
    decision = scorer.evaluate("BTCUSDT", "LONG", events)
    assert isinstance(decision, TriggerDecision)
    assert decision.score == 15
    assert decision.should_call_llm is False
    assert decision.immediate is False
    assert "below" in decision.reason


def test_evaluate_above_threshold_calls():
    scorer = TriggerScorer(threshold=60, immediate_threshold=100)
    events = [TriggerEvent("atr_spike"), TriggerEvent("opposite_signal")]  # 30 + 35 = 65
    decision = scorer.evaluate("BTCUSDT", "LONG", events)
    assert decision.score == 65
    assert decision.should_call_llm is True
    assert decision.immediate is False


def test_evaluate_immediate_threshold_overrides_cooldown():
    scorer = TriggerScorer(threshold=60, immediate_threshold=100)
    now = datetime.now(timezone.utc)
    # 한 번 발동 — 쿨다운 활성화
    scorer.cooldown.mark_fired("BTCUSDT", "LONG", now=now)
    # 즉시발동 점수 (≥100)
    events = [
        TriggerEvent("atr_spike"),         # 30
        TriggerEvent("opposite_signal"),   # 35
        TriggerEvent("large_liquidation"), # 30
        TriggerEvent("obi_flip"),          # 25
    ]
    # 120
    decision = scorer.evaluate("BTCUSDT", "LONG", events, now=now)
    assert decision.score == 120
    assert decision.immediate is True
    assert decision.should_call_llm is True   # 쿨다운 무시
    assert "immediate" in decision.reason


def test_evaluate_cooldown_blocks_normal_threshold():
    scorer = TriggerScorer(threshold=60, immediate_threshold=100)
    now = datetime.now(timezone.utc)
    scorer.cooldown.mark_fired("BTCUSDT", "LONG", now=now)
    events = [TriggerEvent("atr_spike"), TriggerEvent("opposite_signal")]   # 65
    decision = scorer.evaluate("BTCUSDT", "LONG", events, now=now)
    assert decision.score == 65
    assert decision.should_call_llm is False
    assert decision.cooldown_blocked is True
    assert "cooldown" in decision.reason


def test_evaluate_marks_cooldown_on_fire():
    scorer = TriggerScorer(threshold=60, immediate_threshold=100)
    events = [TriggerEvent("atr_spike"), TriggerEvent("opposite_signal")]   # 65
    now = datetime.now(timezone.utc)
    d1 = scorer.evaluate("BTCUSDT", "LONG", events, now=now)
    assert d1.should_call_llm is True
    # 즉시 재호출 — 쿨다운 블록
    d2 = scorer.evaluate("BTCUSDT", "LONG", events, now=now + timedelta(seconds=5))
    assert d2.should_call_llm is False
    assert d2.cooldown_blocked is True


def test_evaluate_mark_on_fire_false_does_not_mark():
    scorer = TriggerScorer(threshold=60, immediate_threshold=100)
    events = [TriggerEvent("atr_spike"), TriggerEvent("opposite_signal")]   # 65
    now = datetime.now(timezone.utc)
    d1 = scorer.evaluate("BTCUSDT", "LONG", events, now=now, mark_on_fire=False)
    assert d1.should_call_llm is True
    # 다시 호출해도 쿨다운 활성 X
    d2 = scorer.evaluate("BTCUSDT", "LONG", events, now=now + timedelta(seconds=5))
    assert d2.should_call_llm is True
    assert d2.cooldown_blocked is False


def test_evaluate_uses_ctx_weights():
    scorer = TriggerScorer(threshold=60, immediate_threshold=100)
    # atr_spike 가중치 절반 → 30 * 0.5 = 15
    ctx = _ctx(trigger_weights={"atr_spike": 0.5})
    events = [TriggerEvent("atr_spike"), TriggerEvent("opposite_signal")]  # 15 + 35 = 50
    decision = scorer.evaluate("BTCUSDT", "LONG", events, ctx=ctx)
    assert decision.score == 50
    assert decision.should_call_llm is False


def test_evaluate_contributing_list():
    scorer = TriggerScorer()
    events = [TriggerEvent("atr_spike"), TriggerEvent("rsi_extreme")]
    decision = scorer.evaluate("BTCUSDT", "LONG", events)
    names = [name for name, _ in decision.contributing]
    assert "atr_spike" in names
    assert "rsi_extreme" in names


def test_evaluate_separate_sides_independent():
    scorer = TriggerScorer(threshold=60, immediate_threshold=100)
    events = [TriggerEvent("atr_spike"), TriggerEvent("opposite_signal")]   # 65
    now = datetime.now(timezone.utc)
    scorer.evaluate("BTCUSDT", "LONG", events, now=now)
    # 같은 시각, SHORT 방향 — 쿨다운 무관
    d2 = scorer.evaluate("BTCUSDT", "SHORT", events, now=now)
    assert d2.should_call_llm is True


def test_evaluate_zero_score_below_threshold():
    scorer = TriggerScorer()
    decision = scorer.evaluate("BTCUSDT", "LONG", [])
    assert decision.score == 0
    assert decision.should_call_llm is False
    assert decision.cooldown_blocked is False
