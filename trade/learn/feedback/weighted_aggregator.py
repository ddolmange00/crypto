"""IMP-202 WeightedSignalAggregator.

봇 전술 레이어 — `MarketContext.weapon_weights` 와 `tier_multipliers` 를 시그널
점수에 즉시 적용. LLM 호출 0 (캐시 룩업만, O(1)).

원칙:
- AND-gate 폐기. 시그널 점수만 보정 → 봇이 max() 선택.
- 차단은 마지막 수단 (L4 kill-switch / black swan / 거래소 장애만).
- ``CRYPTO_AI_NATIVE_ENABLED=0`` 명시 시 no-op rollback.

사용:
    from engine.learn.ai_native import (
        get_default_analyzer, apply_to_signal, ai_native_enabled,
    )

    if ai_native_enabled():
        ctx = get_default_analyzer().get_current()
        candidates = [apply_to_signal(s, ctx, tier) for s in candidates]
    signal = max(candidates, key=lambda s: s.analysis_score)
"""
from __future__ import annotations

import dataclasses
import logging
import os
from typing import Any, Optional

from engine.learn.ai_native.schemas import MarketContext

logger = logging.getLogger("crypto.engine.learn.ai_native.weighted_aggregator")


# ── 환경 토글 ────────────────────────────────────────────────────────────────


def ai_native_enabled() -> bool:
    """``CRYPTO_AI_NATIVE_ENABLED`` 환경변수 — default ON; explicit OFF is rollback."""
    return os.environ.get("CRYPTO_AI_NATIVE_ENABLED", "1").strip() not in (
        "", "0", "false", "False", "FALSE", "no", "off",
    )


def aggregator_min_score() -> int:
    """진입 임계 — default 60 (기존 grade B cutoff). env override 가능."""
    try:
        return int(os.environ.get("CRYPTO_AINC_MIN_SCORE", "60"))
    except (TypeError, ValueError):
        return 60


def aggregator_max_boost() -> float:
    """가중치 곱 hard cap — 단일 시그널 폭주 방지. default 2.0."""
    try:
        v = float(os.environ.get("CRYPTO_AINC_MAX_BOOST", "2.0"))
        return max(1.0, min(3.0, v))
    except (TypeError, ValueError):
        return 2.0


# ── 점수 보정 ────────────────────────────────────────────────────────────────


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def compute_boosted_score(
    base_score: int,
    engine_name: str,
    tier: str,
    ctx: MarketContext,
    *,
    max_boost: Optional[float] = None,
) -> int:
    """``base_score`` 에 weapon × tier 가중치 적용. clamp 0~100.

    Args:
        base_score: 시그널 엔진 산출 원점수 (0~100)
        engine_name: 시그널 엔진명 (TradeSignal.engine_name)
        tier: "btc" / "major_alt" / "small_alt"
        ctx: MarketContext (캐시에서 룩업)
        max_boost: 가중치 곱 cap (None → env)

    Returns:
        보정 점수 (0~100 정수).
    """
    if max_boost is None:
        max_boost = aggregator_max_boost()

    weapon_w = ctx.weapon_weights.get(engine_name, 1.0)
    tier_w = ctx.tier_multipliers.get(tier, 1.0)

    # 곱 누적 cap (단일 시그널 폭주 방지)
    combined = _clamp(weapon_w * tier_w, 0.0, max_boost)
    new_score = int(round(base_score * combined))
    return int(_clamp(new_score, 0, 100))


def apply_to_signal(
    signal: Any,
    ctx: MarketContext,
    tier: str,
    *,
    max_boost: Optional[float] = None,
) -> Any:
    """TradeSignal frozen dataclass에 보정 점수 적용.

    Args:
        signal: ``TradeSignal`` (frozen dataclass with ``analysis_score`` field)
        ctx: MarketContext
        tier: "btc" / "major_alt" / "small_alt"
        max_boost: 가중치 cap

    Returns:
        새 TradeSignal (``analysis_score`` 갱신). 비-dataclass 입력 시 원본 반환.
    """
    if signal is None:
        return None
    if not dataclasses.is_dataclass(signal):
        return signal

    base = int(getattr(signal, "analysis_score", 0) or 0)
    engine_name = str(getattr(signal, "engine_name", "") or "")
    boosted = compute_boosted_score(
        base_score=base,
        engine_name=engine_name,
        tier=tier,
        ctx=ctx,
        max_boost=max_boost,
    )

    if boosted == base:
        return signal
    try:
        return dataclasses.replace(signal, analysis_score=boosted)
    except (TypeError, ValueError) as exc:
        logger.warning(
            "[weighted_aggregator] dataclass replace fail engine=%s err=%s",
            engine_name, exc,
        )
        return signal


def apply_to_candidates(
    candidates: list,
    ctx: MarketContext,
    tier_for: Any,
    *,
    max_boost: Optional[float] = None,
) -> list:
    """후보 시그널 list 일괄 보정.

    Args:
        candidates: list[TradeSignal]
        ctx: MarketContext
        tier_for: ``callable(symbol) -> tier_str`` — 심볼별 tier 매핑.
                  ``classify_symbol_tier`` 호환 시그니처.
        max_boost: 가중치 cap

    Returns:
        새 list (원본 보존 — 빈 입력은 빈 list).
    """
    if not candidates:
        return []
    out = []
    for s in candidates:
        symbol = str(getattr(s, "symbol", "") or "")
        try:
            tier = str(tier_for(symbol)) if tier_for else "major_alt"
        except Exception:  # noqa: BLE001
            tier = "major_alt"
        out.append(apply_to_signal(s, ctx, tier, max_boost=max_boost))
    return out


def passes_min_score(score: int, ctx: Optional[MarketContext] = None) -> bool:
    """진입 임계 체크. AND-gate 폐기 대체.

    임계는 env ``CRYPTO_AINC_MIN_SCORE`` (default 60). ctx 인자는 향후
    ``position_policy`` 기반 동적 임계로 확장 예정 — 현재는 정적 + ctx confidence
    가 낮으면(<0.4) +5pt 가산 (모호한 regime 안전).
    """
    threshold = aggregator_min_score()
    if ctx is not None and float(getattr(ctx, "confidence", 1.0) or 1.0) < 0.4:
        threshold += 5
    return int(score) >= threshold


# ── 디버그 ────────────────────────────────────────────────────────────────


def explain(signal: Any, ctx: MarketContext, tier: str) -> dict[str, Any]:
    """디버그 — 가중치 적용 내역 dict 반환."""
    if signal is None:
        return {"reason": "signal_none"}
    base = int(getattr(signal, "analysis_score", 0) or 0)
    engine_name = str(getattr(signal, "engine_name", "") or "")
    weapon_w = ctx.weapon_weights.get(engine_name, 1.0)
    tier_w = ctx.tier_multipliers.get(tier, 1.0)
    boosted = compute_boosted_score(base, engine_name, tier, ctx)
    return {
        "engine": engine_name,
        "tier": tier,
        "base": base,
        "weapon_weight": weapon_w,
        "tier_weight": tier_w,
        "combined_capped": min(weapon_w * tier_w, aggregator_max_boost()),
        "boosted": boosted,
        "delta": boosted - base,
        "scenario": ctx.scenario,
    }
