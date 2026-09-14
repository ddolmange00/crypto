"""Range-edge sweep and reclaim evidence for S_sweep_reversal_swing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from auto_trade.structure.models import LevelKind, LevelRole
from auto_trade.structure.query import level_precision
from auto_trade.market_data.models import MarketRegime, Timeframe
from auto_trade.strategies.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategies.primitives import (
    abstain,
    candles,
    clamp01,
    detection,
    integer_parameter,
    median_volume,
    parameter,
    usable,
)
from auto_trade.strategies.models import EvidenceGroup, Side, SignalDetection


_STRATEGY = "S_sweep_reversal_swing"

#: ``anchor_contract=AnchorContract(all_of={"swing"})`` 의 뜻 = "이 무기는 SWING 기하로 매매한다"
#: (grok S1, 2026-07-26 — kind-blind 계약이 VPVR 기하 유출을 허용했다). 후보 순회를 kind 로 묶는다.
_LEVEL_KIND = LevelKind.SWING


def _detection_ttl(context: DetectionContext) -> int:
    return integer_parameter(
        context,
        "sweep_detection_ttl_seconds",
        4500,
        lower=4500,
        upper=21600,
    )


def _setup(context: DetectionContext):
    max_age = parameter(context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0)
    if not usable(
        context,
        regimes=frozenset({MarketRegime.RANGE, MarketRegime.TRANSITION}),
        max_age_seconds=max_age,
    ):
        return None
    series = candles(context, Timeframe.M15, 22)
    if series is None:
        return None
    sweep, reclaim = series[-2:]
    minimum = parameter(context, "sweep_min_depth_fraction", 0.001, lower=0.0, upper=0.03)
    maximum = parameter(context, "sweep_max_depth_fraction", 0.04, lower=0.001, upper=0.15)
    if minimum >= maximum:
        raise DetectorConfigurationError(
            "sweep minimum depth must be below maximum depth"
        )
    # U12 (2026-09-13): 근거리 다중-터치 수평선도 스윕 대상이다. 대표님 지적의 셋업 —
    # *"지지구간 여러번 리테스트하고 반등 나올때 롱"* — 은 이 무기의 모양 그대로인데,
    # 그 지지가 3m/15m 최근 몇 시간짜리면 종전 책에는 **아예 없었다**(SWING 계보 하한 H1).
    # 근거리 레벨은 같은 ``Level``·같은 ``LevelKind.SWING``·같은 role 이므로 아래 술어는
    # 한 글자도 바뀌지 않는다 — 후보 목록만 넓어진다.
    near_supports = tuple(
        level for level in context.level_book.near_levels if level.role is LevelRole.SUPPORT
    )
    near_resistances = tuple(
        level for level in context.level_book.near_levels if level.role is LevelRole.RESISTANCE
    )
    candidates = []
    for level in context.level_book.supports + near_supports:
        if level.kind is not _LEVEL_KIND:
            continue
        depth = (level.lo - sweep.low) / level.mid
        if minimum <= depth <= maximum and reclaim.close > level.hi:
            candidates.append((depth, level, Side.LONG))
    for level in context.level_book.resistances + near_resistances:
        if level.kind is not _LEVEL_KIND:
            continue
        depth = (sweep.high - level.hi) / level.mid
        if minimum <= depth <= maximum and reclaim.close < level.lo:
            candidates.append((depth, level, Side.SHORT))
    if not candidates:
        # no range-edge level was swept (depth inside the declared band) and reclaimed
        return abstain(context, "no_sweep_reclaim")
    # C9: 순위키의 두께 패널티도 무차원이어야 한다 (grok S1). 절대 ``uncertainty`` 를 강도에서
    # 빼면 고가 심볼에서 패널티가 강도를 압도해(BTC unc~10 vs strength<=1) **두꺼운 SWING 이 얇은
    # VPVR 에 상시 패배**한다. ``1 - level_precision`` = 같은 SSOT 로 정규화한 두께 비율이므로
    # 0.10 이라는 가중치가 "밴드 반폭이 최소 sweep 깊이만큼 두꺼우면 강도 0.10 손실"을 뜻한다.
    # 두께 패널티 가중은 manifest 다이얼이다 — 하드코드 0.10 승격(N9/N10).
    thickness_penalty = parameter(
        context, "sweep_thickness_penalty_weight", 0.10, lower=0.0, upper=1.0
    )
    depth, level, side = max(
        candidates,
        key=lambda item: (
            item[1].base_strength
            - thickness_penalty * (1.0 - level_precision(item[1], scale_fraction=minimum)),
            -abs(reclaim.close - item[1].mid),
            -item[0],
        ),
    )
    return series, sweep, reclaim, level, side, depth


@dataclass(frozen=True)
class RangeEdgeSweepDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "range_edge_sweep"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        setup = _setup(context)
        if setup is None:
            return None
        _, sweep, _, level, side, depth = setup
        # 강도 혼합 가중 + 깊이 포화 스케일 다이얼 — 하드코드 0.60/0.40/0.02 승격(N9/N10).
        strength = clamp01(
            parameter(context, "sweep_level_strength_weight", 0.60, lower=0.0, upper=1.0)
            * level.base_strength
            + parameter(context, "sweep_depth_weight", 0.40, lower=0.0, upper=1.0)
            * depth
            / parameter(context, "sweep_depth_full_scale", 0.02, lower=0.0, upper=1.0)
        )
        minimum = parameter(context, "sweep_min_depth_fraction", 0.001, lower=0.0, upper=0.03)
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=strength,
            # C9: 절대 가격(unc)을 [0,1] 로 읽던 버그 수정 — 무차원 정밀도 SSOT 사용.
            reliability=level_precision(level, scale_fraction=minimum),
            facts={
                "event": "range_edge_sweep_reclaim",
                "depth_fraction": depth,
                "level_id": level.id,
                # U12: 스윕이 찍은 극단. 이 무기의 무효화 **선언**은 처음부터 "reclaim fails and
                # price closes beyond the sweep extreme"(아래 quality 검출기의
                # ``invalidation_hint``)였는데 도면은 레벨 밴드로만 스톱을 잡아 왔다. 그 좌표를
                # 도면이 쓸 수 있게 사실로 싣는다 — 선언과 구현의 이원화를 없애는 것이 목적이고,
                # 근거리(얇은 밴드) 레벨이 후보가 된 지금은 그 이원화가 실제로 위험하다.
                "sweep_extreme": sweep.low if side is Side.LONG else sweep.high,
            },
            reason=f"range edge {level.id} was swept and reclaimed on closed bars",
            anchor_id=level.id,
            invalidation_hint="closed loss of the reclaimed sweep edge",
            ttl_seconds=_detection_ttl(context),
        )


@dataclass(frozen=True)
class SweepReclaimQualityDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "sweep_reclaim_quality"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.EXECUTION_LIQUIDITY

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        setup = _setup(context)
        if setup is None:
            return None
        series, sweep, reclaim, level, side, depth = setup
        baseline = median_volume(series[-22:-2])
        if baseline <= 0:
            return abstain(context, "volume_baseline_zero")
        volume_ratio = sweep.volume / baseline
        minimum_volume = parameter(
            context, "sweep_volume_ratio", 1.5, lower=1.0, upper=10.0
        )
        full_range = max(sweep.high - sweep.low, 1e-12)
        wick = (
            min(sweep.open, sweep.close) - sweep.low
            if side is Side.LONG
            else sweep.high - max(sweep.open, sweep.close)
        )
        wick_ratio = wick / full_range
        minimum_wick = parameter(
            context, "sweep_min_rejection_wick_ratio", 0.45, lower=0.0, upper=1.0
        )
        if volume_ratio < minimum_volume or wick_ratio < minimum_wick:
            # margin = measured / threshold (min-side) of whichever half is being NAMED, so the
            # ratio always belongs to the reason it rides with.
            volume_short = volume_ratio < minimum_volume
            return abstain(
                context,
                "sweep_volume_below_min" if volume_short else "sweep_wick_below_min",
                margin=(
                    volume_ratio / minimum_volume
                    if volume_short
                    else (wick_ratio / minimum_wick if minimum_wick > 0 else None)
                ),
            )
        if reclaim.volume >= sweep.volume:
            return abstain(context, "reclaim_volume_not_lower")
        # 품질 혼합 가중(합 1.0 의도) + 위 강도식과 같은 깊이 포화 스케일 — 하드코드
        # 0.35/0.35/0.30/0.02 승격(N9/N10).
        quality = clamp01(
            parameter(context, "sweep_quality_volume_weight", 0.35, lower=0.0, upper=1.0)
            * clamp01(volume_ratio / minimum_volume)
            + parameter(context, "sweep_quality_wick_weight", 0.35, lower=0.0, upper=1.0)
            * wick_ratio
            + parameter(context, "sweep_quality_depth_weight", 0.30, lower=0.0, upper=1.0)
            * clamp01(
                depth
                / parameter(context, "sweep_depth_full_scale", 0.02, lower=0.0, upper=1.0)
            )
        )
        threshold = parameter(
            context, "minimum_reclaim_quality", 0.65, lower=0.0, upper=1.0
        )
        if quality < threshold:
            # margin = measured / threshold (min-side guard): 1.0 = exactly at the floor.
            return abstain(
                context,
                "reclaim_quality_below_min",
                margin=quality / threshold if threshold > 0 else None,
            )
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=quality,
            reliability=parameter(
                context, "sweep_reclaim_reliability", 0.74, lower=0.0, upper=1.0
            ),
            facts={
                "event": "sweep_rejection_quality",
                "volume_ratio": volume_ratio,
                "wick_ratio": wick_ratio,
                "level_id": level.id,
            },
            reason=f"sweep showed {volume_ratio:.2f}x volume and {wick_ratio:.2f} rejection wick",
            anchor_id=level.id,
            invalidation_hint="reclaim fails and price closes beyond the sweep extreme",
            ttl_seconds=_detection_ttl(context),
        )


__all__ = ["RangeEdgeSweepDetector", "SweepReclaimQualityDetector"]
