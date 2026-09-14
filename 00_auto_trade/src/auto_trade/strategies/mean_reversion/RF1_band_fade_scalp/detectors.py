"""Closed-bar band-fade evidence for RF1 (Keltner/RSI + VWAP-sigma subtypes).

Two independent, alternative mean-reversion subtypes emit the same trigger-
excluded anchor triple (BOLLINGER_ENVELOPE + REJECTION_BODY + PRIOR_STOP) so a
single RF1 blueprint materializes whichever subtype fires. Both fire only on the
last completed candle (no lookahead); the outer/mean band is always computed on
the prior (trigger-excluded) window so the trigger cannot move its own band.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Optional, Sequence

from auto_trade.structure.models import LevelRole
from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import CandleBar, MarketOverlay, MarketRegime, Timeframe, gating_overlays
from auto_trade.strategies.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategies.models import (
    AnchorBand,
    AnchorKind,
    EvidenceGroup,
    MicroAnchor,
    Side,
    SignalDetection,
)
from auto_trade.strategies.pattern_primitives import (
    directional_reversal_pattern,
    vwap_sigma_band,
    warmed_wilder_adx,
    warmed_wilder_atr,
    warmed_wilder_rsi,
    wilder_adx_lookback,
    wilder_lookback,
)
from auto_trade.strategies.primitives import (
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
from auto_trade.strategies.spec import OrganCutoffPolicy


# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# 이 무기의 분석/수명 창은 **시간**이 SSOT 이고 봉 수는 그 TF 로 파생한다(``horizons.bars_in``,
# 정수 나눗셈). 봉 수만 적힌 선언은 같은 숫자가 TF 마다 다른 시간을 뜻하는데 같은 뜻인 척한다 —
# U9 가 없애는 문제 클래스다. 선언은 다이얼 판독(accessor)이 사는 이 파일이 소유하고 manifest 는
# 파생값을 import 한다(``H1_HISTORY_DEFAULT`` 선례: 두 파일이 각자 숫자를 적으면 그것이 이원화).

#: 7.5h — 구 리터럴 30봉 @M15
RF1_LOOKBACK_BARS_SECONDS = 450 * 60
RF1_LOOKBACK_BARS_DEFAULT = bars_in(RF1_LOOKBACK_BARS_SECONDS, Timeframe.M15)

_STRATEGY = "RF1_band_fade_scalp"
_ANCHOR_KINDS = frozenset(
    {
        AnchorKind.BOLLINGER_ENVELOPE.value,
        AnchorKind.REJECTION_BODY.value,
        AnchorKind.PRIOR_STOP.value,
    }
)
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
# 검출 수명도 같은 규율이다(위 U9-c 블록). 소비 지점이 트리거 봉의 실제 TF 초를 곱하므로 이 값이
# 뜻한 것은 "N 개 트리거 봉"이었고, 봉 수만 적힌 선언은 그 N 이 어느 TF 에서 얼마의 시간인지
# 말하지 않았다. SPEC 이 요구하는 TF 의 시간으로 선언하고 봉 수를 파생한다(30분/15m = 2봉).
_TTL_TIMEFRAME = Timeframe.M15
DETECTION_TTL_SECONDS = 30 * 60
DETECTION_TTL_BARS = bars_in(DETECTION_TTL_SECONDS, _TTL_TIMEFRAME)


def _config_fingerprint(config: dict[str, object]) -> str:
    return hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _body_band(trigger: CandleBar) -> AnchorBand:
    return AnchorBand(min(trigger.open, trigger.close), trigger.close, max(trigger.open, trigger.close))


def _stop_band(
    context: DetectionContext,
    trigger: CandleBar,
    band_edge: float,
    buffer: float,
    side: Side,
) -> Optional[AnchorBand]:
    if side is Side.LONG:
        extreme = min(band_edge, trigger.low)
        boundary = extreme - buffer
        if boundary <= 0:
            return abstain(context, "stop_nonpositive")
        return AnchorBand(boundary, extreme, extreme)
    extreme = max(band_edge, trigger.high)
    boundary = extreme + buffer
    return AnchorBand(extreme, extreme, boundary)


def _build_detection(
    context: DetectionContext,
    *,
    detector_id: str,
    evidence_group: EvidenceGroup,
    side: Side,
    prior_band_open: CandleBar,
    prior_band_close: CandleBar,
    trigger: CandleBar,
    envelope: AnchorBand,
    stop: AnchorBand,
    reliability: float,
    strength: float,
    source: str,
    facts: dict[str, object],
    reason: str,
    config_fingerprint: str,
) -> Optional[SignalDetection]:
    tf_seconds = int((trigger.close_time - trigger.open_time).total_seconds())
    # 검출 수명(봉 수) 다이얼 — 종전 모듈 상수 ``DETECTION_TTL_BARS`` 가 SPEC 밖이라 백테스트
    # 변주축이 만질 수 없었다(N9/N10). 그 상수는 레거시 기본값으로 남는다.
    ttl_bars = integer_parameter(
        context, "rf1_detection_ttl_bars", DETECTION_TTL_BARS, lower=1, upper=20
    )
    expires_at = trigger.close_time + timedelta(seconds=tf_seconds * ttl_bars)
    if expires_at <= context.evaluated_at:
        return abstain(context, "trigger_bar_expired")
    envelope_anchor = MicroAnchor(
        anchor_id=(
            f"{context.snapshot.symbol}:{detector_id}:env:"
            f"{prior_band_open.open_time.isoformat()}:{prior_band_close.close_time.isoformat()}:"
            f"{envelope.low:.12g}:{envelope.mid:.12g}:{envelope.high:.12g}:{config_fingerprint[:16]}"
        ),
        kind=AnchorKind.BOLLINGER_ENVELOPE,
        symbol=context.snapshot.symbol,
        role=LevelRole.NODE,
        band=envelope,
        owner_strategy_id=_STRATEGY,
        frame_id=context.snapshot.frame_id,
        source=source,
        observed_at=prior_band_open.open_time,
        confirmed_at=prior_band_close.close_time,
        expires_at=expires_at,
    )
    body_anchor = MicroAnchor(
        anchor_id=f"{envelope_anchor.anchor_id}:body:{trigger.close_time.isoformat()}",
        kind=AnchorKind.REJECTION_BODY,
        symbol=context.snapshot.symbol,
        role=LevelRole.NODE,
        band=_body_band(trigger),
        owner_strategy_id=_STRATEGY,
        frame_id=context.snapshot.frame_id,
        source=f"{detector_id}:closed_bar_entry_reference",
        observed_at=trigger.open_time,
        confirmed_at=trigger.close_time,
        expires_at=expires_at,
    )
    stop_role = LevelRole.SUPPORT if side is Side.LONG else LevelRole.RESISTANCE
    stop_anchor = MicroAnchor(
        anchor_id=f"{envelope_anchor.anchor_id}:stop:{trigger.close_time.isoformat()}",
        kind=AnchorKind.PRIOR_STOP,
        symbol=context.snapshot.symbol,
        role=stop_role,
        band=stop,
        owner_strategy_id=_STRATEGY,
        frame_id=context.snapshot.frame_id,
        source=f"{detector_id}:band_beyond_atr_buffer",
        observed_at=trigger.open_time,
        confirmed_at=trigger.close_time,
        expires_at=expires_at,
    )
    return detection(
        context,
        detector_id=detector_id,
        side=side,
        group=evidence_group,
        strength=strength,
        reliability=reliability,
        facts=facts,
        reason=reason,
        anchor_id=None,
        micro_anchors=(envelope_anchor, body_anchor, stop_anchor),
        invalidation_hint="a closed bar breaks the band-fade extreme past its ATR noise buffer",
        ttl_seconds=max(1, tf_seconds * ttl_bars),
        expires_at=expires_at,
    )


@dataclass(frozen=True)
class KeltnerRsiBandReentryDetector:
    """Prior bar closes outside the Keltner channel, current bar closes back inside
    while RSI crosses the 50 line (mean-reversion + momentum confluence)."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = _ANCHOR_KINDS
    detector_id: str = "rf1_keltner_rsi_band_reentry"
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

        period = integer_parameter(context, "rf1_keltner_period", 20, lower=5, upper=100)
        atr_period = integer_parameter(context, "rf1_keltner_atr_period", 14, lower=5, upper=50)
        rsi_period = integer_parameter(context, "rf1_rsi_period", 14, lower=5, upper=50)
        multiplier = parameter(context, "rf1_keltner_multiplier", 2.0, lower=0.5, upper=5.0)
        minimum = max(period, atr_period + 1, rsi_period + 1) + 1
        lookback = integer_parameter(context, "rf1_lookback_bars", RF1_LOOKBACK_BARS_DEFAULT, lower=1, upper=500)
        if lookback < minimum:
            raise DetectorConfigurationError("rf1 lookback is shorter than configured indicators")

        # The channel middle is an EMA, and ``primitives.ema`` computes over exactly
        # ``ema_lookback(period)`` observations (raising below that), so it needs a WIDER slice
        # than the legacy ``rf1_lookback_bars`` analysis window. +1 because the trigger bar is
        # excluded from every band input (closed-bar discipline) — the EMA reads prior bars only.
        ema_window = ema_lookback(period)
        ema_bars = ema_window + 1

        # M15 single source (the declared CandleRequirement). The former M5-first
        # branch was a dead path (no M5 producer); reintroducing M5 requires a
        # producer + CandleRequirement declaration, not a silent fallback here.
        indicator_bars = max(
            wilder_lookback(atr_period) + 1,
            wilder_lookback(rsi_period) + 1,
        )
        available = candles(
            context, Timeframe.M15, max(lookback, ema_bars, indicator_bars)
        )
        if available is None:
            return None
        bars = available[-lookback:]
        if len(bars) < minimum:
            return abstain(context, "window_below_minimum")
        prior, trigger = bars[:-1], bars[-1]
        available_closes = tuple(bar.close for bar in available)
        atr = warmed_wilder_atr(available[:-1], atr_period)
        rsi_prev = warmed_wilder_rsi(available_closes[:-1], rsi_period)
        rsi_curr = warmed_wilder_rsi(available_closes, rsi_period)
        if atr is None or atr <= 0 or rsi_prev is None or rsi_curr is None:
            return abstain(
                context, "atr_unavailable" if atr is None or atr <= 0 else "rsi_unavailable"
            )
        # Pattern/band geometry keeps the configured analysis window. Recursive
        # organs consume their separate fixed warm-up suffix.
        middle = trend_ema(
            context,
            Timeframe.M15,
            period,
            cutoff_policy=OrganCutoffPolicy.PRIOR_PREFIX,
        )
        if middle is None:
            return abstain(context, "m15_ema_unavailable")
        kc_low = middle - multiplier * atr
        kc_high = middle + multiplier * atr
        if not 0 < kc_low <= middle <= kc_high:
            # the channel is not a usable envelope (nonpositive lower edge / degenerate ordering)
            return abstain(context, "keltner_band_invalid")

        rsi_low = parameter(context, "rf1_rsi_low", 30.0, lower=0.0, upper=50.0)
        rsi_high = parameter(context, "rf1_rsi_high", 70.0, lower=50.0, upper=100.0)
        # RSI 중앙선 문턱 다이얼 — 하드코드 50.0 승격(N9/N10). fingerprint 되는 config 딕트에는
        # 넣지 않는다(앵커 식별자 결정론 보존).
        rsi_midline = parameter(context, "rf1_rsi_midline", 50.0, lower=0.0, upper=100.0)
        # 중앙선도 순서 불변식 안에 있다(2026-08-16 검수): 아래 두 분기는 각각
        # ``rsi_prev <= midline < rsi_curr < rsi_high`` / ``rsi_prev >= midline > rsi_curr > rsi_low``
        # 를 요구하므로 midline 이 밴드 밖이면 **두 분기 모두 영구 불성립** = 조용한 zero-fire 다.
        # 오설정을 침묵이 아니라 오류로 말한다(기본 30<50<70 은 그대로 통과).
        if not 0 < rsi_low < rsi_midline < rsi_high < 100:
            raise DetectorConfigurationError("rf1 RSI thresholds must be ordered")
        prev_close, curr_close = prior[-1].close, trigger.close

        if (
            prev_close < kc_low
            and curr_close >= kc_low
            and rsi_prev <= rsi_midline < rsi_curr < rsi_high
        ):
            side = Side.LONG
            penetration_atr = (kc_low - prev_close) / atr
        elif (
            prev_close > kc_high
            and curr_close <= kc_high
            and rsi_prev >= rsi_midline > rsi_curr > rsi_low
        ):
            side = Side.SHORT
            penetration_atr = (prev_close - kc_high) / atr
        else:
            return abstain(context, "no_band_reentry")
        if penetration_atr <= 0:
            return abstain(context, "penetration_nonpositive")

        buffer = atr * parameter(context, "rf1_keltner_stop_buffer_atr", 1.0, lower=0.0, upper=5.0)
        band_edge = kc_low if side is Side.LONG else kc_high
        stop = _stop_band(context, trigger, band_edge, buffer, side)
        if stop is None:
            return None
        envelope = AnchorBand(kc_low, middle, kc_high)
        reliability = parameter(context, "rf1_keltner_reliability", 0.55, lower=0.0, upper=1.0)
        # strength 형상(바닥 + 침투 폭) 다이얼 — 하드코드 0.50/0.15 승격(N9/N10).
        strength = clamp01(
            parameter(context, "rf1_keltner_strength_base", 0.50, lower=0.0, upper=1.0)
            + parameter(context, "rf1_keltner_strength_span", 0.15, lower=0.0, upper=1.0)
            * min(penetration_atr, 1.0)
        )
        config = {
            "timeframe": Timeframe.M15.value,
            "lookback": lookback,
            "period": period,
            "atr_period": atr_period,
            "multiplier": multiplier,
            "rsi_period": rsi_period,
            "rsi_low": rsi_low,
            "rsi_high": rsi_high,
            "stop_buffer_atr": buffer / atr if atr else 0.0,
            "reliability": reliability,
            "max_frame_age_seconds": max_age,
        }
        fingerprint = _config_fingerprint(config)
        facts = {
            "event": "closed_bar_keltner_reentry_with_rsi_50_cross",
            "band_window_excludes_trigger": True,
            "subtype": "keltner_rsi",
            "timeframe": Timeframe.M15.value,
            "config_fingerprint": fingerprint,
            "kc_low": kc_low,
            "kc_mid": middle,
            "kc_high": kc_high,
            "atr": atr,
            "rsi_prev": rsi_prev,
            "rsi_curr": rsi_curr,
            "penetration_atr": penetration_atr,
            "prev_close": prev_close,
            "trigger_close": curr_close,
            "trigger_close_time": trigger.close_time.isoformat(),
        }
        return _build_detection(
            context,
            detector_id=self.detector_id,
            evidence_group=self.evidence_group,
            side=side,
            prior_band_open=prior[-period],
            prior_band_close=prior[-1],
            trigger=trigger,
            envelope=envelope,
            stop=stop,
            reliability=reliability,
            strength=strength,
            source="closed_keltner_channel_prior_window:trigger_excluded",
            facts=facts,
            reason="native closed-bar Keltner re-entry with an RSI 50-line cross fades to the channel mean",
            config_fingerprint=fingerprint,
        )


@dataclass(frozen=True)
class VwapSigmaBandReversionDetector:
    """Range-gated VWAP +/-2sigma extension exhaustion: last close beyond the band
    plus a climax-volume legacy reversal pattern (hammer/pin/engulfing/star;
    doji and inside-bar carry no direction and are excluded as evidence)."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = _ANCHOR_KINDS
    detector_id: str = "rf1_vwap_sigma_band_reversion"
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

        adx_period = integer_parameter(context, "rf1_vwap_adx_period", 14, lower=5, upper=50)
        atr_period = integer_parameter(context, "rf1_vwap_atr_period", 14, lower=5, upper=50)
        vol_avg_period = integer_parameter(context, "rf1_vwap_vol_avg_period", 20, lower=2, upper=200)
        minimum = max(2 * adx_period + 1, atr_period + 1, vol_avg_period) + 1
        lookback = integer_parameter(context, "rf1_lookback_bars", RF1_LOOKBACK_BARS_DEFAULT, lower=1, upper=500)
        if lookback < minimum:
            raise DetectorConfigurationError("rf1 lookback is shorter than configured indicators")
        indicator_bars = max(
            wilder_adx_lookback(adx_period) + 1,
            wilder_lookback(atr_period) + 1,
        )
        available = candles(context, Timeframe.M15, max(lookback, indicator_bars))
        if available is None:
            return None
        bars = available[-lookback:]
        if len(bars) < minimum:
            return abstain(context, "window_below_minimum")
        prior, trigger = bars[:-1], bars[-1]

        adx = warmed_wilder_adx(available[:-1], adx_period)
        adx_max = parameter(context, "rf1_vwap_adx_max", 20.0, lower=1.0, upper=100.0)
        if adx is None or adx >= adx_max:  # range gate: trending markets excluded
            return abstain(
                context,
                "adx_unavailable" if adx is None else "adx_above_max",
                margin=adx_max / adx if adx is not None and adx > 0 else None,
            )

        deviations = parameter(context, "rf1_vwap_deviations", 2.0, lower=0.5, upper=5.0)
        band = vwap_sigma_band(prior, deviations)
        atr = warmed_wilder_atr(available[:-1], atr_period)
        if band is None or atr is None or atr <= 0:
            return abstain(context, "vwap_band_unavailable" if band is None else "atr_unavailable")
        lower_band, vwap, upper_band = band
        band_half = upper_band - vwap
        min_band_half_pct = parameter(context, "rf1_vwap_min_band_half_pct", 0.0015, lower=0.0, upper=0.1)
        min_band_half = min_band_half_pct * vwap
        if band_half < min_band_half:  # sigma floor: flat regime excluded
            return abstain(
                context,
                "band_half_below_min",
                margin=band_half / min_band_half if min_band_half > 0 else None,
            )

        climax_mult = parameter(context, "rf1_vwap_climax_mult", 2.0, lower=1.0, upper=10.0)
        avg_vol = self._avg_volume(context, prior, vol_avg_period)
        if avg_vol is None or avg_vol <= 0 or trigger.volume < climax_mult * avg_vol:
            # an absent baseline is already named by ``_avg_volume`` (first reason wins)
            climax_floor = climax_mult * avg_vol if avg_vol is not None else 0.0
            return abstain(
                context,
                "climax_volume_below_min",
                margin=trigger.volume / climax_floor if climax_floor > 0 else None,
            )

        # Band boundary parity with the legacy position judgment (legacy vwap.py):
        # long fires only on a strict break below (position "below_2σ" is the
        # `< lower_2` else-branch), short includes the exact boundary touch
        # ("above_2σ" is `price >= upper_2`). The branch conditions therefore
        # guarantee excursion_atr >= 0 (zero only on the short exact touch).
        if trigger.close < lower_band and directional_reversal_pattern(bars, Side.LONG):
            side = Side.LONG
            band_edge = lower_band
            excursion_atr = (lower_band - trigger.close) / atr
        elif trigger.close >= upper_band and directional_reversal_pattern(bars, Side.SHORT):
            side = Side.SHORT
            band_edge = upper_band
            excursion_atr = (trigger.close - upper_band) / atr
        else:
            return abstain(context, "no_band_rejection")

        buffer = atr * parameter(context, "rf1_vwap_stop_buffer_atr", 0.5, lower=0.0, upper=5.0)
        stop = _stop_band(context, trigger, band_edge, buffer, side)
        if stop is None:
            return None
        envelope = AnchorBand(lower_band, vwap, upper_band)
        reliability = parameter(context, "rf1_vwap_reliability", 0.55, lower=0.0, upper=1.0)
        # strength 형상(바닥 + 이탈 폭) 다이얼 — 하드코드 0.50/0.15 승격(N9/N10).
        strength = clamp01(
            parameter(context, "rf1_vwap_strength_base", 0.50, lower=0.0, upper=1.0)
            + parameter(context, "rf1_vwap_strength_span", 0.15, lower=0.0, upper=1.0)
            * min(excursion_atr, 1.0)
        )
        config = {
            "timeframe": Timeframe.M15.value,
            "lookback": lookback,
            "adx_period": adx_period,
            "adx_max": adx_max,
            "atr_period": atr_period,
            "vol_avg_period": vol_avg_period,
            "deviations": deviations,
            "min_band_half_pct": min_band_half_pct,
            "climax_mult": climax_mult,
            "stop_buffer_atr": buffer / atr if atr else 0.0,
            "reliability": reliability,
            "max_frame_age_seconds": max_age,
        }
        fingerprint = _config_fingerprint(config)
        facts = {
            "event": "closed_bar_vwap_two_sigma_climax_reversal",
            "band_window_excludes_trigger": True,
            "subtype": "vwap_sigma",
            "timeframe": Timeframe.M15.value,
            "config_fingerprint": fingerprint,
            "vwap": vwap,
            "lower_2sigma": lower_band,
            "upper_2sigma": upper_band,
            "adx": adx,
            "atr": atr,
            "avg_volume": avg_vol,
            "trigger_volume": trigger.volume,
            "excursion_atr": excursion_atr,
            "trigger_close": trigger.close,
            "trigger_close_time": trigger.close_time.isoformat(),
        }
        return _build_detection(
            context,
            detector_id=self.detector_id,
            evidence_group=self.evidence_group,
            side=side,
            prior_band_open=prior[0],
            prior_band_close=prior[-1],
            trigger=trigger,
            envelope=envelope,
            stop=stop,
            reliability=reliability,
            strength=strength,
            source="closed_vwap_sigma_prior_window:trigger_excluded",
            facts=facts,
            reason="range VWAP +/-2sigma extension with climax volume and a directional reversal candle fades to VWAP",
            config_fingerprint=fingerprint,
        )

    @staticmethod
    def _avg_volume(
        context: DetectionContext, prior: Sequence[CandleBar], period: int
    ) -> Optional[float]:
        window = tuple(prior[-period:])
        volumes = [bar.volume for bar in window if bar.volume > 0]
        if not volumes:
            return abstain(context, "volume_baseline_unavailable")
        return sum(volumes) / len(volumes)


__all__ = ["KeltnerRsiBandReentryDetector", "VwapSigmaBandReversionDetector"]
