"""Pure native-M3 evidence for L4 closed-band mean reversion."""

from __future__ import annotations

import math
import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Optional, Sequence

from auto_trade.structure.models import LevelRole
from auto_trade.market_data.indicators import warmed_wilder_atr, wilder_lookback
from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import CandleBar, MarketOverlay, MarketRegime, Timeframe, gating_overlays
from auto_trade.strategies.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategies.primitives import (
    abstain,
    candles,
    clamp01,
    detection,
    integer_parameter,
    parameter,
    usable,
)
from auto_trade.strategies.models import AnchorBand, AnchorKind, EvidenceGroup, MicroAnchor, Side, SignalDetection
from auto_trade.strategies.pattern_primitives import warmed_wilder_rsi


# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# 이 무기의 분석/수명 창은 **시간**이 SSOT 이고 봉 수는 그 TF 로 파생한다(``horizons.bars_in``,
# 정수 나눗셈). 봉 수만 적힌 선언은 같은 숫자가 TF 마다 다른 시간을 뜻하는데 같은 뜻인 척한다 —
# U9 가 없애는 문제 클래스다. 선언은 다이얼 판독(accessor)이 사는 이 파일이 소유하고 manifest 는
# 파생값을 import 한다(``H1_HISTORY_DEFAULT`` 선례: 두 파일이 각자 숫자를 적으면 그것이 이원화).

#: 78분 — 구 리터럴 26봉 @M3
SCALP3M_LOOKBACK_BARS_SECONDS = 78 * 60
SCALP3M_LOOKBACK_BARS_DEFAULT = bars_in(SCALP3M_LOOKBACK_BARS_SECONDS, Timeframe.M3)

_STRATEGY = "L4_scalp3m_mr_scalp"
_BLOCKED_OVERLAYS = frozenset(
    {
        MarketOverlay.VOL_SHOCK,
        MarketOverlay.LIQUIDITY_DROUGHT,
        MarketOverlay.LIQUIDATION_CASCADE,
        MarketOverlay.DERIVATIVE_DISLOCATION,
        MarketOverlay.CONTAGION,
        MarketOverlay.EVENT_WINDOW,
        MarketOverlay.DATA_DEGRADED,
        MarketOverlay.EXCHANGE_DEGRADED,
    }
)


def _bollinger(values: Sequence[float], period: int, deviations: float) -> Optional[AnchorBand]:
    """L4 전용 볼린저 — 공유 organ(``pattern_primitives.bollinger_bands``)과 엣지 계약이 다르다
    (T3 투어 2026-08-04 판정: 이관 금지). 여기는 ``sigma > 0`` 을 요구해 평평한 창(무변동)을
    None 으로 기권하고 ``lower <= 0`` 은 허용한다; 공유 organ 은 반대로 ``lower > 0`` 을 요구하고
    퇴화 밴드(sigma==0)를 반환한다. 평균회귀 L4 의 전제는 "변동이 실재하는 envelope" 이므로 이
    로컬 계약이 의도다 — 수식(모집단 표준편차)은 동일하니 수식 수정 시 양쪽을 함께 본다."""
    if len(values) < period:
        return None
    window = tuple(values[-period:])
    middle = sum(window) / period
    variance = sum((value - middle) ** 2 for value in window) / period
    sigma = math.sqrt(variance)
    if not all(math.isfinite(value) and value > 0 for value in (middle, sigma)):
        return None
    return AnchorBand(middle - deviations * sigma, middle, middle + deviations * sigma)


def _rejection(trigger: CandleBar, envelope: AnchorBand, side: Side, wick_ratio: float) -> bool:
    span = trigger.high - trigger.low
    if span <= 0:
        return False
    if side is Side.LONG:
        lower_wick = min(trigger.open, trigger.close) - trigger.low
        return (
            trigger.low < envelope.low
            and trigger.open > envelope.low
            and trigger.close > trigger.open
            and lower_wick / span >= wick_ratio
        )
    upper_wick = trigger.high - max(trigger.open, trigger.close)
    return (
        trigger.high > envelope.high
        and trigger.open < envelope.high
        and trigger.close < trigger.open
        and upper_wick / span >= wick_ratio
    )


def _directional_run(closes: Sequence[float], side: Side) -> int:
    run = 0
    for previous, current in reversed(tuple(zip(closes, closes[1:]))):
        continues = current < previous if side is Side.LONG else current > previous
        if not continues:
            break
        run += 1
    return run


@dataclass(frozen=True)
class Scalp3mMeanReversionDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset(
        {
            AnchorKind.BOLLINGER_ENVELOPE.value,
            AnchorKind.REJECTION_BODY.value,
            AnchorKind.PRIOR_STOP.value,
        }
    )
    detector_id: str = "scalp3m_closed_band_rejection"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        max_age = parameter(context, "max_frame_age_seconds", 180.0, lower=0.0, upper=360.0)
        if not usable(context, regimes=frozenset({MarketRegime.RANGE}), max_age_seconds=max_age):
            return None
        if gating_overlays(context.snapshot.market_conditions.overlays, _BLOCKED_OVERLAYS):
            return abstain(context, "blocked_overlay")

        bb_period = integer_parameter(context, "scalp3m_bb_period", 20, lower=10, upper=100)
        rsi_period = integer_parameter(context, "scalp3m_rsi_period", 14, lower=5, upper=50)
        atr_period = integer_parameter(context, "scalp3m_atr_period", 14, lower=5, upper=50)
        minimum = max(bb_period + 1, rsi_period + 1, atr_period + 2)
        lookback = integer_parameter(context, "scalp3m_lookback_bars", SCALP3M_LOOKBACK_BARS_DEFAULT, lower=1, upper=500)
        if lookback < minimum:
            raise DetectorConfigurationError("scalp3m lookback is shorter than configured indicators")
        indicator_bars = max(wilder_lookback(rsi_period), wilder_lookback(atr_period) + 1)
        available = candles(context, Timeframe.M3, max(lookback, indicator_bars))
        if available is None:
            return None
        series = available[-lookback:]
        prior, trigger = series[:-1], series[-1]
        deviations = parameter(context, "scalp3m_bb_std", 2.0, lower=0.5, upper=5.0)
        envelope = _bollinger(tuple(bar.close for bar in prior), bb_period, deviations)
        atr = warmed_wilder_atr(available[:-1], atr_period)
        rsi = warmed_wilder_rsi(tuple(bar.close for bar in available), rsi_period)
        # one guard, the failing organ named apart (flat envelope / zero-volatility ATR / flat RSI)
        if envelope is None or atr is None or rsi is None:
            return abstain(
                context,
                "bollinger_unavailable"
                if envelope is None
                else "atr_unavailable"
                if atr is None
                else "rsi_unavailable",
            )

        rsi_low = parameter(context, "scalp3m_rsi_low", 30.0, lower=0.0, upper=50.0)
        rsi_high = parameter(context, "scalp3m_rsi_high", 70.0, lower=50.0, upper=100.0)
        if not 0 < rsi_low < rsi_high < 100:
            raise DetectorConfigurationError("scalp3m RSI thresholds must be ordered")
        wick_ratio = parameter(context, "scalp3m_min_wick_ratio", 0.30, lower=0.0, upper=1.0)
        max_range_atr = parameter(context, "scalp3m_max_trigger_range_atr", 2.5, lower=0.0, upper=10.0)
        max_directional_run = integer_parameter(
            context, "scalp3m_max_directional_run", 5, lower=1, upper=20
        )
        trigger_range_atr = (trigger.high - trigger.low) / atr
        if trigger_range_atr > max_range_atr:
            return abstain(
                context,
                "trigger_range_above_max",
                margin=(
                    max_range_atr / trigger_range_atr
                    if trigger_range_atr > 0
                    else None
                ),
            )

        if rsi < rsi_low and _rejection(trigger, envelope, Side.LONG, wick_ratio):
            side = Side.LONG
            excursion_atr = (envelope.low - trigger.low) / atr
        elif rsi > rsi_high and _rejection(trigger, envelope, Side.SHORT, wick_ratio):
            side = Side.SHORT
            excursion_atr = (trigger.high - envelope.high) / atr
        else:
            # the rejection SHAPE is not a threshold — only the RSI band carries a ratio, and
            # only when the band itself is what stopped both sides (otherwise the wick did, and a
            # ratio computed from RSI would falsely read as "already past the dial")
            return abstain(
                context,
                "no_band_rejection",
                margin=(
                    max(rsi_low / rsi, rsi / rsi_high)
                    if rsi_low <= rsi <= rsi_high and rsi > 0 and rsi_high > 0
                    else None
                ),
            )
        if excursion_atr <= 0:
            return abstain(context, "excursion_nonpositive")

        directional_run = _directional_run(tuple(bar.close for bar in prior), side)
        if directional_run > max_directional_run:
            return abstain(
                context,
                "directional_run_above_max",
                margin=(
                    max_directional_run / directional_run
                    if directional_run > 0
                    else None
                ),
            )

        stop_buffer_atr = parameter(context, "scalp3m_stop_buffer_atr", 0.15, lower=0.0, upper=1.0)
        reliability = parameter(context, "scalp3m_reliability", 0.55, lower=0.0, upper=1.0)
        buffer = atr * stop_buffer_atr
        config = {
            "timeframe": Timeframe.M3.value,
            "lookback": lookback,
            "bb_period": bb_period,
            "bb_std": deviations,
            "rsi_period": rsi_period,
            "rsi_low": rsi_low,
            "rsi_high": rsi_high,
            "atr_period": atr_period,
            "wick_ratio": wick_ratio,
            "max_trigger_range_atr": max_range_atr,
            "max_directional_run": max_directional_run,
            "stop_buffer_atr": stop_buffer_atr,
            "reliability": reliability,
            "max_frame_age_seconds": max_age,
        }
        config_fingerprint = hashlib.sha256(
            json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        # 검출 수명(2봉=360s) 다이얼 — 하드코드 timedelta(minutes=6)/ttl_seconds=360 승격
        # (N9/N10). config fingerprint 입력에는 넣지 않는다(앵커 식별자 결정론 보존).
        detection_ttl_seconds = integer_parameter(
            context, "scalp3m_detection_ttl_seconds", 360, lower=60, upper=7200
        )
        expires_at = trigger.close_time + timedelta(seconds=detection_ttl_seconds)
        if expires_at <= context.evaluated_at:
            return abstain(context, "trigger_bar_expired")
        envelope_anchor = MicroAnchor(
            anchor_id=(
                f"{context.snapshot.symbol}:m3-bb:{prior[-bb_period].open_time.isoformat()}:"
                f"{prior[-1].close_time.isoformat()}:{bb_period}:{deviations:.12g}:"
                f"{envelope.low:.12g}:{envelope.mid:.12g}:{envelope.high:.12g}:"
                f"{config_fingerprint[:16]}"
            ),
            kind=AnchorKind.BOLLINGER_ENVELOPE,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,
            band=envelope,
            owner_strategy_id=self.strategy_id,
            frame_id=context.snapshot.frame_id,
            source="closed_native_m3_population_bb:trigger_excluded",
            observed_at=prior[-bb_period].open_time,
            confirmed_at=prior[-1].close_time,
            expires_at=expires_at,
        )
        body_anchor = MicroAnchor(
            anchor_id=f"{envelope_anchor.anchor_id}:rejection:{trigger.close_time.isoformat()}",
            kind=AnchorKind.REJECTION_BODY,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,
            band=AnchorBand(min(trigger.open, trigger.close), trigger.close, max(trigger.open, trigger.close)),
            owner_strategy_id=self.strategy_id,
            frame_id=context.snapshot.frame_id,
            source="closed_native_m3_band_reentry:mid=confirmation_close",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        if side is Side.LONG:
            stop_band = AnchorBand(trigger.low - buffer, trigger.low, trigger.low)
            stop_role = LevelRole.SUPPORT
        else:
            stop_band = AnchorBand(trigger.high, trigger.high, trigger.high + buffer)
            stop_role = LevelRole.RESISTANCE
        stop_anchor = MicroAnchor(
            anchor_id=f"{envelope_anchor.anchor_id}:stop:{trigger.close_time.isoformat()}",
            kind=AnchorKind.PRIOR_STOP,
            symbol=context.snapshot.symbol,
            role=stop_role,
            band=stop_band,
            owner_strategy_id=self.strategy_id,
            frame_id=context.snapshot.frame_id,
            source=f"closed_native_m3_rejection_extreme:prior_atr_buffer={stop_buffer_atr:.12g}",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        # strength 형상(바닥 + 이탈 폭 + 좁은 트리거 보너스) 다이얼 — 하드코드 0.50/0.15/0.10
        # 승격(N9/N10).
        strength = clamp01(
            parameter(context, "scalp3m_strength_base", 0.50, lower=0.0, upper=1.0)
            + parameter(context, "scalp3m_strength_excursion_weight", 0.15, lower=0.0, upper=1.0)
            * min(excursion_atr, 1.0)
            + parameter(context, "scalp3m_strength_range_weight", 0.10, lower=0.0, upper=1.0)
            * (1.0 - trigger_range_atr / max_range_atr)
        )
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=strength,
            reliability=reliability,
            facts={
                "event": "closed_native_m3_rejection_back_inside_frozen_bollinger_envelope",
                "band_window_excludes_trigger": True,
                "timeframe": Timeframe.M3.value,
                "config_fingerprint": config_fingerprint,
                "lookback": lookback,
                "bb_period": bb_period,
                "bb_std": deviations,
                "rsi_period": rsi_period,
                "rsi_low": rsi_low,
                "rsi_high": rsi_high,
                "rsi": rsi,
                "atr_period": atr_period,
                "atr": atr,
                "minimum_wick_ratio": wick_ratio,
                "max_trigger_range_atr": max_range_atr,
                "trigger_range_atr": trigger_range_atr,
                "max_directional_run": max_directional_run,
                "directional_run": directional_run,
                "excursion_atr": excursion_atr,
                "stop_buffer_atr": stop_buffer_atr,
                "trigger_open_time": trigger.open_time.isoformat(),
                "trigger_close_time": trigger.close_time.isoformat(),
                "trigger_open": trigger.open,
                "trigger_high": trigger.high,
                "trigger_low": trigger.low,
                "trigger_close": trigger.close,
            },
            reason="native 3m closed rejection returns inside a trigger-excluded range envelope",
            anchor_id=None,
            micro_anchors=(envelope_anchor, body_anchor, stop_anchor),
            invalidation_hint="the rejection extreme fails beyond its prior-ATR noise buffer",
            ttl_seconds=detection_ttl_seconds,
            expires_at=expires_at,
        )


__all__ = ["Scalp3mMeanReversionDetector"]
