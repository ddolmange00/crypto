"""Closed-candle Fair Value Gap reclaim evidence for L1."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar

from auto_trade.structure.models import LevelRole
from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import CandleBar, MarketRegime, Timeframe
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.primitives import (
    abstain,
    candles,
    clamp01,
    detection,
    integer_parameter,
    parameter,
    usable,
)
from auto_trade.strategies.models import (
    AnchorBand,
    AnchorKind,
    EvidenceGroup,
    MicroAnchor,
    Side,
    SignalDetection,
)


# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# 이 무기의 분석/수명 창은 **시간**이 SSOT 이고 봉 수는 그 TF 로 파생한다(``horizons.bars_in``,
# 정수 나눗셈). 봉 수만 적힌 선언은 같은 숫자가 TF 마다 다른 시간을 뜻하는데 같은 뜻인 척한다 —
# U9 가 없애는 문제 클래스다. 선언은 다이얼 판독(accessor)이 사는 이 파일이 소유하고 manifest 는
# 파생값을 import 한다(``H1_HISTORY_DEFAULT`` 선례: 두 파일이 각자 숫자를 적으면 그것이 이원화).

#: 2h — 구 리터럴 8봉 @M15
FVG_LOOKBACK_SECONDS = 2 * 60 * 60
FVG_LOOKBACK_DEFAULT = bars_in(FVG_LOOKBACK_SECONDS, Timeframe.M15)

_STRATEGY = "L1_fvg_reclaim_day"


def _fresh(
    series: tuple[CandleBar, ...],
    *,
    completed_index: int,
    boundary: float,
    side: Side,
) -> bool:
    """갭이 아직 **소진되지 않았는가** — 중간봉이 갭의 먼 쪽 경계를 관통하지 않았는가.

    종전에는 중간봉의 **종가**만 봤다(2026-09-05 무기 감사 accepted). 종가 기준은 갭을 뚫고
    내려갔다가 되돌아 마감한 봉을 "신선함"으로 판정한다 — 그 봉이 갭 안의 유동성을 이미 다
    먹었는데도 그렇다. FVG 의 신선함은 정의상 **거래된 범위**의 문제이므로 관통은 low/high 로
    본다: LONG(강세 갭)이면 어떤 중간봉의 low 도 갭 하단 아래로 내려가지 않아야 하고,
    SHORT(약세 갭)이면 어떤 중간봉의 high 도 갭 상단 위로 올라가지 않아야 한다.

    트리거봉(마지막 확정봉)은 구간에서 제외된다 — 중간값을 되찾는 것이 그 봉의 역할이다.
    """
    intermediate = series[completed_index + 1 : -1]
    if side is Side.LONG:
        return all(bar.low >= boundary for bar in intermediate)
    return all(bar.high <= boundary for bar in intermediate)


def _latest_reclaimed_gap(
    series: tuple[CandleBar, ...], lookback: int
) -> tuple[tuple[Side, int, float, float] | None, str]:
    """``(gap, reason)`` — the latest fresh, touched, reclaimed gap, or ``None`` and WHY.

    The reason is the failure of the MOST RECENT candidate gap (the one the thesis would have
    traded), in the order the predicate is evaluated: ``no_gap_in_lookback`` (no three-bar imbalance
    at all), ``gap_not_fresh`` (an intermediate bar already traded through the far edge),
    ``gap_not_touched`` (the trigger bar never reached the midpoint), ``gap_not_reclaimed`` (touched,
    but the close did not hold the midpoint). Census codes for the near-miss trace — they say which
    part of the reclaim premise the market keeps failing, so a lookback/tolerance is tuned from data.
    """
    trigger = series[-1]
    earliest_middle = max(1, len(series) - 2 - lookback)
    first_failure: str | None = None
    for middle_index in range(len(series) - 3, earliest_middle - 1, -1):
        before = series[middle_index - 1]
        after = series[middle_index + 1]
        candidates = []
        if after.low > before.high:
            candidates.append((Side.LONG, before.high, after.low))
        if after.high < before.low:
            candidates.append((Side.SHORT, after.high, before.low))
        for side, low, high in candidates:
            mid = (low + high) / 2.0
            if not _fresh(
                series,
                completed_index=middle_index + 1,
                boundary=low if side is Side.LONG else high,
                side=side,
            ):
                first_failure = first_failure or "gap_not_fresh"
                continue
            touched = trigger.low <= mid <= trigger.high
            reclaimed = trigger.close >= mid if side is Side.LONG else trigger.close <= mid
            if touched and reclaimed:
                return (side, middle_index, low, high), "reclaimed"
            first_failure = first_failure or (
                "gap_not_touched" if not touched else "gap_not_reclaimed"
            )
    return None, first_failure or "no_gap_in_lookback"


@dataclass(frozen=True)
class FVGReclaimDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset(
        {AnchorKind.FVG.value}
    )
    detector_id: str = "fvg_reclaim_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        # 표준 접근자로 통일(2026-08-16 검수): 생 ``parameters.get`` 은 범위 검증도, 접근자
        # default↔SPEC 드리프트 테스트도 우회한다. 값·default 는 그대로다.
        max_age = parameter(
            context, "max_frame_age_seconds", 900.0, lower=0.0, upper=86400.0
        )
        if not usable(
            context,
            regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
            max_age_seconds=max_age,
        ):
            return None
        lookback = integer_parameter(
            context,
            "fvg_lookback",
            FVG_LOOKBACK_DEFAULT,
            lower=3,
            upper=200,
        )
        reliability = parameter(
            context,
            "fvg_reliability",
            0.72,
            lower=0.0,
            upper=1.0,
        )
        anchor_expiry_seconds = parameter(
            context,
            "fvg_anchor_expiry_seconds",
            14400.0,
            lower=900.0,
            upper=86400.0,
            lower_inclusive=True,
        )
        series = candles(context, Timeframe.M15, lookback + 4)
        if series is None:
            return None
        found, why = _latest_reclaimed_gap(series, lookback)
        if found is None:
            return abstain(context, why)
        side, middle_index, low, high = found
        middle = series[middle_index]
        confirmed = series[middle_index + 1].close_time
        width = high - low
        displacement_range = middle.high - middle.low
        gap_share = width / displacement_range if displacement_range > 0 else 0.0
        reclaim_depth = (
            (series[-1].close - low) / width
            if side is Side.LONG
            else (high - series[-1].close) / width
        )
        # 품질 형상(바닥 + gap 비중 + 되찾은 깊이) 다이얼 — 종전 하드코드 0.45/0.30/0.25 는
        # SPEC 밖이라 변주축이 만질 수 없었다(N9/N10). 레거시 값 그대로 승격.
        quality = clamp01(
            parameter(context, "fvg_quality_base", 0.45, lower=0.0, upper=1.0)
            + parameter(context, "fvg_quality_gap_share_weight", 0.30, lower=0.0, upper=1.0)
            * clamp01(gap_share)
            + parameter(
                context, "fvg_quality_reclaim_depth_weight", 0.25, lower=0.0, upper=1.0
            )
            * clamp01(reclaim_depth)
        )
        anchor = MicroAnchor(
            anchor_id=(
                f"fvg:{context.snapshot.symbol}:{Timeframe.M15.value}:"
                f"{side.value}:{confirmed.isoformat()}"
            ),
            kind=AnchorKind.FVG,
            symbol=context.snapshot.symbol,
            role=LevelRole.SUPPORT if side is Side.LONG else LevelRole.RESISTANCE,
            band=AnchorBand(low, (low + high) / 2.0, high),
            owner_strategy_id=self.strategy_id,
            frame_id=context.snapshot.frame_id,
            source="closed_candle_three_bar_imbalance",
            observed_at=series[middle_index - 1].close_time,
            confirmed_at=confirmed,
            expires_at=context.evaluated_at + timedelta(seconds=anchor_expiry_seconds),
        )
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=quality,
            reliability=reliability,
            facts={
                "event": "closed_fvg_mid_reclaim",
                "timeframe": Timeframe.M15.value,
                "gap_width_fraction": width / anchor.band.mid,
                "fvg_freshness_scope": "intermediate_bars_before_birth_reclaim",
                "fvg_freshness_price": "low" if side is Side.LONG else "high",
                "fvg_freshness_boundary": low if side is Side.LONG else high,
                "fvg_freshness_after": confirmed.isoformat(),
                "fvg_freshness_through": series[-2].close_time.isoformat(),
                "fvg_reclaim_bar_excluded": series[-1].close_time.isoformat(),
            },
            reason="closed candle reclaimed the midpoint of a fresh three-bar imbalance",
            anchor_id=None,
            micro_anchors=(anchor,),
            invalidation_hint="closed candle traverses the far edge of the FVG",
        )


__all__ = ["FVGReclaimDetector"]
