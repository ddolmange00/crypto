"""Market-bias component aggregation."""

from __future__ import annotations

from typing import Mapping, Optional, Sequence

from engine.observe.analysis.market_bias.earnings_bias import score_earnings_events
from engine.observe.analysis.market_bias.liquidity_bias import score_liquidity_context
from engine.observe.analysis.market_bias.macro_bias import score_macro_events, score_us_indices
from engine.observe.analysis.market_bias.social_bias import score_speech_or_social
from engine.observe.analysis.market_bias.types import BiasComponentResult, MarketBiasReport
from engine.observe.analysis.market_bias.utils import confidence_from_score
from engine.observe.analysis.market_bias.volatility_bias import score_volatility_context


COMPONENT_WEIGHTS = {
    "us_indices": 1.00,
    "macro_events": 1.00,
    "earnings": 0.80,
    "speech": 0.65,
    # [뉴스 소비모델 2026-06-15, 대표님 승인] social(뉴스) 방향 sentiment 는 *진입* 점수에서 제외(weight 0).
    # 대표님 v2 모델: 뉴스=추세(daily_bias)+관리(adaptive exit/LLM)이지 진입 신호 아님(도리#1: 방향=S/R).
    # ⚠️ weight 0 은 *score* 만 제외 — critical-topic(hack/depeg→stand_down) 안전블록은 aggregate 의
    # `stand_down or component.stand_down`(weight 무관)으로 보존된다(news 재난 안전은 news_sentiment_gate
    # +여기 stand_down 이 담당). speech(Powell/Trump/Musk 매크로 발언)는 별 컴포넌트라 영향 없음.
    "social": 0.0,
    "liquidity": 0.65,
    "volatility_context": 0.70,
}

# slice-C2 (2026-06-20): market_state_score G6(Macro/Cross-asset) 가 market_bias 전체 score 대신 *macro-only*
# 를 쓰도록 분해 — liquidity(funding/OI)는 G4 raw 와 중복(Codex 슬라이스C S2 breadth 인플레), volatility_context
# 는 directional 신호 아닌 gate. 따라서 G6 = macro 컴포넌트만.
_MACRO_ONLY_COMPONENTS = ("us_indices", "macro_events", "earnings", "speech", "social")


def macro_only_score(report: object) -> Optional[int]:
    """market_bias 의 *macro-only* 가중점수([-100,100]) — us_indices/macro_events/earnings/speech(social w0).

    liquidity(=G4 raw funding/OI 중복)·volatility_context(=gate) 제외. market_state_score G6 입력용
    (slice-C2: funding G4↔G6 이중계산 해소). component_reports 부재/macro 컴포넌트 0 → None(호출부가 full
    score 폴백 = byte-identical 기존동작). aggregate_components 와 동일 COMPONENT_WEIGHTS·clamp 사용(SSOT)."""
    reports = getattr(report, "component_reports", None)
    if not reports:
        return None
    total = 0.0
    found = False
    for c in reports:
        name = str(getattr(c, "name", "") or "")
        if name in _MACRO_ONLY_COMPONENTS:
            total += float(getattr(c, "score", 0) or 0) * COMPONENT_WEIGHTS.get(name, 1.0)
            found = True
    if not found:
        return None
    return max(-100, min(100, int(round(total))))


def aggregate_components(
    components_in: Sequence[BiasComponentResult],
) -> MarketBiasReport:
    weighted_score = 0.0
    reasons: list[str] = []
    component_scores: dict[str, int] = {}
    stand_down = False

    for component in components_in:
        weight = COMPONENT_WEIGHTS.get(component.name, 1.0)
        weighted_score += component.score * weight
        stand_down = stand_down or component.stand_down
        reasons.extend(component.reasons)
        for key, value in dict(component.components or {}).items():
            component_scores[key] = component_scores.get(key, 0) + value

    score = max(-100, min(100, int(round(weighted_score))))
    if stand_down:
        preferred_side = "neutral"
        posture = "stand_down"
        block_long = True
        block_short = True
    elif score >= 25:
        preferred_side = "long"
        posture = "long_favored"
        block_long = False
        block_short = score >= 45
    elif score <= -25:
        preferred_side = "short"
        posture = "short_favored"
        block_long = score <= -35
        block_short = False
    else:
        preferred_side = "neutral"
        posture = "two_way"
        block_long = False
        block_short = False

    if not reasons:
        reasons.append("market bias neutral")

    return MarketBiasReport(
        preferred_side=preferred_side,
        posture=posture,
        score=score,
        confidence=confidence_from_score(score, stand_down=stand_down),
        block_long=block_long,
        block_short=block_short,
        reasons=tuple(reasons),
        components=component_scores,
        component_reports=tuple(components_in),
    )


def evaluate_market_bias(
    *,
    us_indices: Optional[Mapping[str, object]] = None,
    macro_events: Sequence[Mapping[str, object]] = (),
    earnings_events: Sequence[Mapping[str, object]] = (),
    speech_events: Sequence[Mapping[str, object]] = (),
    social_events: Sequence[Mapping[str, object]] = (),
    liquidity_context: Optional[Mapping[str, object]] = None,
    volatility_context: Optional[Mapping[str, object]] = None,
) -> MarketBiasReport:
    return aggregate_components(
        (
            score_us_indices(us_indices),
            score_macro_events(macro_events),
            score_earnings_events(earnings_events),
            score_speech_or_social(speech_events, "speech"),
            score_speech_or_social(social_events, "social"),
            score_liquidity_context(liquidity_context),
            score_volatility_context(volatility_context),
        )
    )
