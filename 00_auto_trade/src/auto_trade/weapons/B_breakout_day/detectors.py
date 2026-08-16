"""Accepted level-break and volume evidence for B_breakout_day."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from auto_trade.levels.models import LevelKind
from auto_trade.levels.query import level_precision
from auto_trade.observe.models import MarketRegime, Timeframe
from auto_trade.strategy.detector import DetectionContext
from auto_trade.strategy.primitives import (
    candles,
    clamp01,
    detection,
    integer_parameter,
    median_volume,
    parameter,
    usable,
)
from auto_trade.strategy.models import EvidenceGroup, Side, SignalDetection


_STRATEGY = "B_breakout_day"

#: ``anchor_contract=AnchorContract(all_of={"swing"})`` 의 뜻 = "이 무기는 SWING 기하로 매매한다"
#: (grok S1, 2026-07-26 — kind-blind 계약이 VPVR 기하 유출을 허용했다). 후보 순회를 kind 로 묶는다.
_LEVEL_KIND = LevelKind.SWING


def _detection_ttl(context: DetectionContext) -> int:
    return integer_parameter(
        context,
        "breakout_detection_ttl_seconds",
        4500,
        lower=4500,
        upper=21600,
    )


def _setup(context: DetectionContext):
    max_age = parameter(context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0)
    if not usable(
        context,
        regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
        max_age_seconds=max_age,
    ):
        return None
    series = candles(context, Timeframe.M15, 23)
    if series is None:
        return None
    before, broken, retest = series[-3:]
    tolerance = parameter(
        context, "breakout_retest_tolerance_fraction", 0.003, lower=0.0, upper=0.03
    )
    max_extension = parameter(
        context, "breakout_max_close_extension_fraction", 0.02, lower=0.0, upper=0.10
    )
    # ROLE FOLLOWS THE MARK, SO AN ACCEPTED BREAK HAS ALREADY FLIPPED THE LEVEL (2026-08-10).
    # ``LevelBook`` partitions by the current mark: at-or-above → ``resistances``, below → ``supports``
    # (levels/book.py). This weapon's thesis is "price ACCEPTED above a former resistance", so by the
    # time acceptance is observable the level sits BELOW the mark and the book files it under
    # ``supports``. Scanning ``resistances`` for a LONG break therefore searched a partition that
    # cannot contain the level being described — the geometric predicate wants the close above the
    # level while the partition wants the level at or above the mark. Live result: zero scenarios.
    # Search the partition the flipped level actually lands in.
    #
    # BUT THE ROLE WAS ALSO CARRYING THE "FORMER" IN "FORMER RESISTANCE", so swapping the partition
    # alone widened the weapon onto a thesis that is not its own (2026-08-10 적대검수, 실측 재현):
    # ``supports`` holds EVERY level under the mark, and the 3-bar crossing test admits a price that
    # merely dipped INTO the band and closed back above it. Reproduced: a 23-bar window whose lowest
    # low never reached ``level.lo`` — the level was never overhead, it was the floor price stood on
    # — materialised as "accepted breakout retests former resistance as support". That is
    # A_pullback_swing's setup wearing B's claim, and since ``CellKey`` carries no thesis axis
    # (learn/calibration.py) the two populations would pool into one edge cell and the census would
    # be measuring a mixture.
    #
    # So the partition is replaced by the FACT it used to stand for, stated directly and
    # symmetrically: before the break bar, price must have traded past the level's FAR edge (below
    # ``lo`` for a LONG, above ``hi`` for a SHORT). The break bar itself is excluded from that
    # lookback — one wick through the band is an event, not a history of the level being overhead.
    prior = series[:-2]
    lowest_before_break = min(bar.low for bar in prior)
    highest_before_break = max(bar.high for bar in prior)
    candidates = []
    for level in context.level_book.supports:
        if level.kind is not _LEVEL_KIND:
            continue
        was_overhead = lowest_before_break < level.lo
        crossed = was_overhead and before.close <= level.hi and broken.close > level.hi
        extension = (retest.close - level.hi) / level.hi
        accepted = (
            retest.low <= level.hi * (1.0 + tolerance)
            and retest.close > level.hi
            and extension <= max_extension
        )
        if crossed and accepted:
            candidates.append((abs(broken.close - level.hi), level, Side.LONG))
    for level in context.level_book.resistances:
        if level.kind is not _LEVEL_KIND:
            continue
        was_underfoot = highest_before_break > level.hi
        crossed = was_underfoot and before.close >= level.lo and broken.close < level.lo
        extension = (level.lo - retest.close) / level.lo
        accepted = (
            retest.high >= level.lo * (1.0 - tolerance)
            and retest.close < level.lo
            and extension <= max_extension
        )
        if crossed and accepted:
            candidates.append((abs(broken.close - level.lo), level, Side.SHORT))
    if not candidates:
        return None
    _, level, side = min(candidates, key=lambda item: item[0])
    return series, level, side


@dataclass(frozen=True)
class BreakoutAcceptanceDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "breakout_acceptance"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        setup = _setup(context)
        if setup is None:
            return None
        series, level, side = setup
        retest = series[-1]
        boundary = level.hi if side is Side.LONG else level.lo
        touch_price = retest.low if side is Side.LONG else retest.high
        tolerance = parameter(
            context,
            "breakout_retest_tolerance_fraction",
            0.003,
            lower=0.0,
            upper=0.03,
        )
        touch_distance = abs(touch_price - boundary) / max(
            level.hi - level.lo, boundary * tolerance
        )
        # 품질 혼합 가중(레벨 기반강도 vs 리테스트 근접) — 하드코드 0.60/0.40 승격(N9/N10).
        quality = clamp01(
            parameter(context, "breakout_level_strength_weight", 0.60, lower=0.0, upper=1.0)
            * level.base_strength
            + parameter(
                context, "breakout_retest_proximity_weight", 0.40, lower=0.0, upper=1.0
            )
            * (1.0 - clamp01(touch_distance))
        )
        minimum = parameter(
            context, "minimum_acceptance_quality", 0.65, lower=0.0, upper=1.0
        )
        if quality < minimum:
            return None
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=quality,
            # C9: 절대 가격(unc)을 [0,1] 로 읽던 버그 수정 — 무차원 정밀도 SSOT 사용.
            reliability=level_precision(level, scale_fraction=tolerance),
            facts={"event": "closed_break_retest_acceptance", "level_id": level.id},
            reason=f"closed breakout and retest accepted beyond {level.id}",
            anchor_id=level.id,
            invalidation_hint="closed return through the broken level after retest",
            ttl_seconds=_detection_ttl(context),
        )


@dataclass(frozen=True)
class BreakoutFlowQualityDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "breakout_flow_quality"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.VOLUME_FLOW

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        setup = _setup(context)
        if setup is None:
            return None
        series, level, side = setup
        baseline = median_volume(series[-23:-3])
        if baseline <= 0:
            return None
        ratio = series[-2].volume / baseline
        minimum_ratio = parameter(
            context, "breakout_volume_ratio", 1.5, lower=1.0, upper=10.0
        )
        if ratio < minimum_ratio:
            return None
        # strength 형상(바닥 + 초과 볼륨 비율) 다이얼 — 하드코드 0.55/0.45 승격(N9/N10).
        strength = clamp01(
            parameter(context, "breakout_volume_strength_base", 0.55, lower=0.0, upper=1.0)
            + (ratio - minimum_ratio)
            / minimum_ratio
            * parameter(context, "breakout_volume_strength_span", 0.45, lower=0.0, upper=1.0)
        )
        # reliability = manifest 선언 다이얼 (레거시 패리티 0.72 — 하드코드에서 승격, T3 투어)
        reliability = parameter(
            context, "breakout_volume_reliability", 0.72, lower=0.0, upper=1.0
        )
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=strength,
            reliability=reliability,
            facts={"event": "breakout_volume_expansion", "volume_ratio": ratio, "level_id": level.id},
            reason=f"breakout volume expanded {ratio:.2f}x above median baseline",
            anchor_id=level.id,
            invalidation_hint="breakout acceptance fails without sustained flow",
            ttl_seconds=_detection_ttl(context),
        )


__all__ = ["BreakoutAcceptanceDetector", "BreakoutFlowQualityDetector"]
