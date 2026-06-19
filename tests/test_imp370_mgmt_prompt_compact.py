"""IMP-370 — 관리 LLM 프롬프트 compact 모드 단위테스트.

CRYPTO_AINC_MGMT_PROMPT_COMPACT_ENABLED ON/OFF 동작 검증.
OFF = 기존 full 프롬프트(byte-identical no-op), ON = 토큰 절감(안전지시 보존).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from engine.learn.ai_native.context_builder import build_prompt
from engine.learn.ai_native.schemas import (
    LLMReviewRequest,
    MarketContext,
    MicroSnapshot,
    PositionSnapshot,
    SafetyConstraints,
    TFState,
)


def _request() -> LLMReviewRequest:
    return LLMReviewRequest(
        position=PositionSnapshot(
            symbol="BTCUSDT", side="LONG", entry=67500.0, current=68000.0,
            sl=66800.0, initial_sl=66800.0, tp1=68500.0, tp2=69500.0,
            qty=0.05, initial_qty=0.05, r_multiple=1.0, holding_min=23.0,
            persona="SWING_TREND", pyramiding_legs=0, max_pyramiding_legs=3,
        ),
        market=MarketContext(
            scenario="BTC_TREND_ALT_WEAK", confidence=0.8,
            weapon_weights={"TrendPullbackSignal": 1.5}, trigger_weights={},
            tier_multipliers={"btc": 1.0}, style_preference="scalp",
            position_policy={"exit_speed": "fast"},
            ttl_until=datetime.now(timezone.utc) + timedelta(minutes=10),
            llm_model="qwen2.5:3b", llm_latency_ms=3400.0,
        ),
        multi_tf={"5m": TFState("bull", 58.0, 32.0, 0.8)},
        micro=MicroSnapshot(0.32, 0.0001, 0.8, 50000.0, 1200000.0),
        triggers_fired=["RSI 5m crossed 60", "R+1 reached"],
        history=[],
        constraints=SafetyConstraints(),
    )


def test_compact_off_is_full_prompt(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_MGMT_PROMPT_COMPACT_ENABLED", raising=False)
    p = build_prompt(_request())
    # full 프롬프트 특징 — 가중치 맵 + history 섹션 + per-action 수치 스펙
    assert "weapon_weights" in p
    assert "tier_multipliers" in p
    assert "RECENT DECISION HISTORY" in p
    assert "addon_qty_ratio" in p


def test_compact_on_trims_but_keeps_safety(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_MGMT_PROMPT_COMPACT_ENABLED", "1")
    p = build_prompt(_request())
    # 트림된 것
    assert "weapon_weights" not in p
    assert "tier_multipliers" not in p
    assert "RECENT DECISION HISTORY" not in p
    # 보존돼야 하는 안전/스키마 필수
    assert "SAFETY CONSTRAINTS" in p
    assert "Do not retreat SL" in p
    assert "ALLOWED ACTIONS" in p
    assert '"action"' in p and '"confidence"' in p
    # scenario 등 핵심 market 키는 유지
    assert "scenario" in p


def test_compact_on_is_shorter(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_MGMT_PROMPT_COMPACT_ENABLED", "0")
    full = build_prompt(_request())
    monkeypatch.setenv("CRYPTO_AINC_MGMT_PROMPT_COMPACT_ENABLED", "1")
    compact = build_prompt(_request())
    assert len(compact) < len(full)


def test_compact_flag_values(monkeypatch):
    # off/false/no/빈값 = OFF
    for v in ("0", "false", "no", "off", ""):
        monkeypatch.setenv("CRYPTO_AINC_MGMT_PROMPT_COMPACT_ENABLED", v)
        assert "weapon_weights" in build_prompt(_request())
    # 1/true 등 = ON
    for v in ("1", "true", "yes", "on"):
        monkeypatch.setenv("CRYPTO_AINC_MGMT_PROMPT_COMPACT_ENABLED", v)
        assert "weapon_weights" not in build_prompt(_request())
