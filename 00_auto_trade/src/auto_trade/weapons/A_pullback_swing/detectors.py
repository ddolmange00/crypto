"""Closed-bar trend-pullback evidence for A_pullback_swing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from auto_trade.levels.models import LevelKind, LevelRole
from auto_trade.levels.query import level_precision
from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategy.primitives import (
    abstain,
    candles,
    clamp01,
    detection,
    ema_lookback,
    integer_parameter,
    parameter,
    trend_ema,
    usable,
)
from auto_trade.strategy.models import EvidenceGroup, Side, SignalDetection


_STRATEGY = "A_pullback_swing"

#: 이 무기의 blueprint 는 ``anchor_contract=AnchorContract(all_of={"swing"})`` 를 선언한다. 그 계약의
#: 뜻은 "책에 SWING 이 하나라도 있으면 된다"가 아니라 **"이 무기는 SWING 의 기하로 매매한다"**다
#: (grok S1, 2026-07-26: 계약이 kind-blind 라서 VPVR 노드 기하로 시나리오가 materialize 될 수 있었다).
#: 그래서 후보 순회를 여기서 kind 로 묶는다 — 검출·도면·목표가 같은 계보를 본다.
_LEVEL_KIND = LevelKind.SWING


def _max_age(context: DetectionContext) -> float:
    return parameter(context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0)


@dataclass(frozen=True)
class PullbackStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "pullback_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id or not usable(
            context,
            regimes=frozenset({MarketRegime.TREND}),
            max_age_seconds=_max_age(context),
        ):
            return None
        series = candles(context, Timeframe.M15, 3)
        if series is None:
            return None
        previous, latest = series[-2:]
        tolerance = parameter(
            context, "pullback_level_tolerance_fraction", 0.003, lower=0.0, upper=0.03
        )
        minimum = parameter(
            context, "minimum_structure_quality", 0.60, lower=0.0, upper=1.0
        )
        # 품질 혼합 가중(구조 기반강도 vs 되찾은 깊이) — 종전엔 0.55/0.45 가 식 안에 박혀 있어
        # 백테스트 변주축(parameter_overrides)이 건드릴 수 없었다(quant S3-2). 값은 레거시
        # 패리티 그대로 두고 다이얼로만 승격한다. 둘은 합 1.0 을 의도한 볼록결합이다.
        level_weight = parameter(
            context, "pullback_level_strength_weight", 0.55, lower=0.0, upper=1.0
        )
        reclaim_weight = parameter(
            context, "pullback_reclaim_strength_weight", 0.45, lower=0.0, upper=1.0
        )
        # U12 (2026-09-13): 근거리 다중-터치 수평선도 되돌림 대상이다 — S_sweep 과 같은 이유이고
        # 같은 형태다(``LevelKind.SWING`` · 같은 role · 같은 술어). 이 무기는 대표님이 설명한
        # 셋업(*"지지구간 여러번 리테스트하고 반등 나올때 롱"*)의 술어를 이미 정확히 갖고 있다:
        # ``touched`` 가 리테스트고 ``reclaimed`` 가 반등 확인이다. 종전에는 그 지지가 H1 이상
        # 창에서 나온 것일 때만 보였다. 남은 제약은 이 검출기의 ``regimes={TREND}`` 인데 그것은
        # 레짐 정책 변경이라 이 슬라이스가 건드리지 않는다(세션 보고서 §(a) 잔여 항목).
        near_supports = tuple(
            level
            for level in context.level_book.near_levels
            if level.role is LevelRole.SUPPORT
        )
        near_resistances = tuple(
            level
            for level in context.level_book.near_levels
            if level.role is LevelRole.RESISTANCE
        )
        candidates = []
        for level in context.level_book.supports + near_supports:
            if level.kind is not _LEVEL_KIND:
                continue
            touched = (
                previous.low <= level.hi * (1.0 + tolerance)
                and level.lo * (1.0 - tolerance)
                <= previous.close
                <= level.hi * (1.0 + tolerance)
            )
            reclaimed = latest.close > level.hi and latest.close > latest.open
            if touched and reclaimed:
                reclaim = (latest.close - level.hi) / max(level.mid * tolerance, level.hi - level.lo, 1e-12)
                quality = clamp01(
                    level_weight * level.base_strength + reclaim_weight * clamp01(reclaim)
                )
                candidates.append((quality, level, Side.LONG))
        for level in context.level_book.resistances + near_resistances:
            if level.kind is not _LEVEL_KIND:
                continue
            touched = (
                previous.high >= level.lo * (1.0 - tolerance)
                and level.lo * (1.0 - tolerance)
                <= previous.close
                <= level.hi * (1.0 + tolerance)
            )
            reclaimed = latest.close < level.lo and latest.close < latest.open
            if touched and reclaimed:
                reclaim = (level.lo - latest.close) / max(level.mid * tolerance, level.hi - level.lo, 1e-12)
                quality = clamp01(
                    level_weight * level.base_strength + reclaim_weight * clamp01(reclaim)
                )
                candidates.append((quality, level, Side.SHORT))
        if not candidates:
            # supply (the book holds no SWING level at all) vs market (SWING levels exist, none touched+reclaimed)
            return abstain(
                context,
                "no_swing_level"
                if not any(
                    level.kind is _LEVEL_KIND
                    for level in (
                        *context.level_book.supports,
                        *context.level_book.resistances,
                        *context.level_book.near_levels,
                    )
                )
                else "no_pullback_reclaim",
            )
        quality, level, side = max(
            candidates,
            key=lambda item: (
                item[0],
                item[1].base_strength,
                -abs(previous.close - item[1].mid),
            ),
        )
        if quality < minimum:
            return abstain(
                context,
                "structure_quality_below_min",
                margin=quality / minimum if minimum > 0 else None,
            )
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=quality,
            # C9: 절대 가격(unc)을 [0,1] 로 읽던 버그 수정 — 무차원 정밀도 SSOT 사용.
            # 스케일은 이 검출기가 이미 터치 판정에 쓰는 tolerance 다(새 상수 0개).
            reliability=level_precision(level, scale_fraction=tolerance),
            facts={"event": "level_pullback_reclaim", "level_id": level.id, "quality": quality},
            reason=f"closed pullback reclaimed structural {level.role.value} {level.id}",
            anchor_id=level.id,
            invalidation_hint="closed break beyond the deeper trend structure",
        )


@dataclass(frozen=True)
class TrendContinuationQualityDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "trend_continuation_quality"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.TREND_MOMENTUM

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id or not usable(
            context,
            regimes=frozenset({MarketRegime.TREND}),
            max_age_seconds=_max_age(context),
        ):
            return None
        fast = integer_parameter(context, "trend_fast_ema", 20, lower=2, upper=100)
        slow = integer_parameter(context, "trend_slow_ema", 50, lower=3, upper=250)
        if fast >= slow:
            raise DetectorConfigurationError(
                "trend_fast_ema must be lower than trend_slow_ema"
            )
        # EMA warm-up contract (primitives.py:94): an EMA(slow) is computed on exactly
        # ``ema_lookback(slow)`` observations and raises below that, so the window is sized with
        # the helper — never with the bare period, which would have been an SMA. The EMA input
        # stays the whole available series; the organ does the truncation.
        series = candles(context, Timeframe.H1, ema_lookback(slow))
        if series is None:
            return None
        closes = [bar.close for bar in series]
        fast_value = trend_ema(context, Timeframe.H1, fast)
        slow_value = trend_ema(context, Timeframe.H1, slow)
        if fast_value is None or slow_value is None:
            return abstain(context, "h1_ema_unavailable")
        separation = abs(fast_value - slow_value) / slow_value
        side = Side.LONG if fast_value > slow_value and closes[-1] > fast_value else None
        if fast_value < slow_value and closes[-1] < fast_value:
            side = Side.SHORT
        if side is None:
            # neither EMA ordering nor the close position agrees on a direction
            return abstain(context, "no_trend_alignment")
        # strength 형상(바닥 + separation 정규화 * 폭)과 reliability 는 이 검출기의 다이얼이다 —
        # 종전 하드코드(0.55/0.04/0.45/0.78)는 변주축에서 보이지 않았다(quant S3-2). 레거시 값 유지.
        strength = clamp01(
            parameter(context, "trend_strength_base", 0.55, lower=0.0, upper=1.0)
            + separation
            / parameter(context, "trend_separation_full_scale", 0.04, lower=0.0, upper=1.0)
            * parameter(context, "trend_strength_span", 0.45, lower=0.0, upper=1.0)
        )
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=strength,
            reliability=parameter(context, "trend_reliability", 0.78, lower=0.0, upper=1.0),
            facts={"event": "ema_trend_alignment", "fast_ema": fast_value, "slow_ema": slow_value},
            reason=f"H1 fast/slow trend alignment supports {side.value} continuation",
            anchor_id=None,
            invalidation_hint="fast and slow trend state conflict or structural close failure",
        )


__all__ = ["PullbackStructureDetector", "TrendContinuationQualityDetector"]
