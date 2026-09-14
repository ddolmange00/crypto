"""Pure closed-bar evidence for BM1 controlled momentum impulses."""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Optional, Sequence

from auto_trade.structure.models import LevelRole
from auto_trade.market_data.indicators import (
    ema_series,
    warmed_wilder_atr,
    wilder_adx_lookback,
    wilder_lookback,
)
from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import CandleBar, MarketOverlay, MarketRegime, Timeframe, gating_overlays
from auto_trade.strategies.detector import DetectionContext, DetectorConfigurationError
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
from auto_trade.strategies.models import AnchorBand, AnchorKind, EvidenceGroup, MicroAnchor, Side, SignalDetection


# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# 이 무기의 분석/수명 창은 **시간**이 SSOT 이고 봉 수는 그 TF 로 파생한다(``horizons.bars_in``,
# 정수 나눗셈). 봉 수만 적힌 선언은 같은 숫자가 TF 마다 다른 시간을 뜻하는데 같은 뜻인 척한다 —
# U9 가 없애는 문제 클래스다. 선언은 다이얼 판독(accessor)이 사는 이 파일이 소유하고 manifest 는
# 파생값을 import 한다(``H1_HISTORY_DEFAULT`` 선례: 두 파일이 각자 숫자를 적으면 그것이 이원화).

#: 25h — 구 리터럴 100봉 @M15
BM1_M15_HISTORY_SECONDS = 25 * 60 * 60
BM1_M15_HISTORY_DEFAULT = bars_in(BM1_M15_HISTORY_SECONDS, Timeframe.M15)
#: 5h — 구 리터럴 20봉 @M15
BM1_VOLUME_BASELINE_BARS_SECONDS = 5 * 60 * 60
BM1_VOLUME_BASELINE_BARS_DEFAULT = bars_in(BM1_VOLUME_BASELINE_BARS_SECONDS, Timeframe.M15)
#: 45분 — 구 리터럴 3봉 @M15
BM1_ORIGIN_BARS_SECONDS = 45 * 60
BM1_ORIGIN_BARS_DEFAULT = bars_in(BM1_ORIGIN_BARS_SECONDS, Timeframe.M15)

_STRATEGY = "BM1_momentum_burst_scalp"
_BLOCKED_OVERLAYS = frozenset(MarketOverlay)

# EMA warm-up 계약 (quant S2-1, 2026-08-01 — 클래스 8번째 인스턴스 봉합): H1 추세 게이트의
# EMA50이 60봉 창에서 계산돼 잔여 seed 가중 (49/51)^10 ≈ 67% = 사실상 SMA50이었고, fast(20)만
# warm이라 방향 게이트가 체계적으로 편향됐다. 창 산정은 organ 헬퍼로만(리터럴 3배수 금지).
_H1_EMA_SLOW_DEFAULT = 50
H1_HISTORY_DEFAULT = ema_lookback(_H1_EMA_SLOW_DEFAULT)  # 150


def _macd_histograms(
    values: Sequence[float], fast: int, slow: int, signal: int
) -> tuple[float, ...]:
    fast_values = ema_series(values, fast)
    slow_values = ema_series(values, slow)
    count = min(len(fast_values), len(slow_values))
    if count < signal:
        return ()
    line = tuple(
        fast_values[-count + index] - slow_values[-count + index]
        for index in range(count)
    )
    signal_values = ema_series(line, signal)
    aligned = min(len(line), len(signal_values))
    return tuple(
        line[-aligned + index] - signal_values[-aligned + index]
        for index in range(aligned)
    )


def _stochastic(
    series: Sequence[CandleBar], period: int, smooth_k: int, smooth_d: int
) -> tuple[tuple[float, float], ...]:
    raw = []
    for index in range(period - 1, len(series)):
        window = series[index - period + 1:index + 1]
        high = max(bar.high for bar in window)
        low = min(bar.low for bar in window)
        raw.append(raw[-1] if high <= low and raw else 50.0 if high <= low else 100.0 * (series[index].close - low) / (high - low))
    smoothed = tuple(
        sum(raw[index - smooth_k + 1:index + 1]) / smooth_k
        for index in range(smooth_k - 1, len(raw))
    )
    slow = tuple(
        sum(smoothed[index - smooth_d + 1:index + 1]) / smooth_d
        for index in range(smooth_d - 1, len(smoothed))
    )
    count = min(len(smoothed), len(slow))
    return tuple(
        (smoothed[-count + index], slow[-count + index])
        for index in range(count)
    )


def _adx(series: Sequence[CandleBar], period: int) -> Optional[tuple[float, float, float]]:
    if len(series) < 2 * period + 1:
        return None
    plus_dm = []
    minus_dm = []
    true_ranges = []
    for previous, current in zip(series, series[1:]):
        up = current.high - previous.high
        down = previous.low - current.low
        plus_dm.append(up if up > 0 and up > down else 0.0)
        minus_dm.append(down if down > 0 and down > up else 0.0)
        true_ranges.append(
            max(
                current.high - current.low,
                abs(current.high - previous.close),
                abs(current.low - previous.close),
            )
        )
    smoothed_tr = sum(true_ranges[:period])
    smoothed_plus = sum(plus_dm[:period])
    smoothed_minus = sum(minus_dm[:period])
    dx_values = []
    for index in range(period, len(true_ranges)):
        smoothed_tr = smoothed_tr - smoothed_tr / period + true_ranges[index]
        smoothed_plus = smoothed_plus - smoothed_plus / period + plus_dm[index]
        smoothed_minus = smoothed_minus - smoothed_minus / period + minus_dm[index]
        if smoothed_tr <= 0:
            continue
        plus = 100.0 * smoothed_plus / smoothed_tr
        minus = 100.0 * smoothed_minus / smoothed_tr
        denominator = plus + minus
        dx_values.append(0.0 if denominator <= 0 else 100.0 * abs(plus - minus) / denominator)
    if len(dx_values) < period or smoothed_tr <= 0:
        return None
    value = sum(dx_values[:period]) / period
    for item in dx_values[period:]:
        value = ((period - 1) * value + item) / period
    return value, 100.0 * smoothed_plus / smoothed_tr, 100.0 * smoothed_minus / smoothed_tr


@dataclass(frozen=True)
class _Configuration:
    m15_history: int
    h1_history: int
    h1_fast: int
    h1_slow: int
    macd_fast: int
    macd_slow: int
    macd_signal: int
    stoch_period: int
    stoch_smooth_k: int
    stoch_smooth_d: int
    stoch_low: float
    stoch_high: float
    adx_period: int
    adx_minimum: float
    volume_baseline_bars: int
    rvol_minimum: float
    rvol_maximum: float
    origin_bars: int
    atr_period: int
    min_range_atr: float
    max_range_atr: float
    min_body_ratio: float
    max_counter_wick_ratio: float
    stop_buffer_atr: float
    reliability: float
    max_frame_age_seconds: float
    ttl_seconds: int


def _configuration(context: DetectionContext) -> _Configuration:
    config = _Configuration(
        m15_history=integer_parameter(context, "bm1_m15_history", BM1_M15_HISTORY_DEFAULT, lower=35, upper=1000),
        h1_history=integer_parameter(context, "bm1_h1_history", H1_HISTORY_DEFAULT, lower=20, upper=500),
        h1_fast=integer_parameter(context, "bm1_h1_ema_fast", 20, lower=2, upper=100),
        h1_slow=integer_parameter(context, "bm1_h1_ema_slow", 50, lower=3, upper=200),
        macd_fast=integer_parameter(context, "bm1_macd_fast", 12, lower=2, upper=100),
        macd_slow=integer_parameter(context, "bm1_macd_slow", 26, lower=3, upper=200),
        macd_signal=integer_parameter(context, "bm1_macd_signal", 9, lower=2, upper=100),
        stoch_period=integer_parameter(context, "bm1_stoch_period", 14, lower=2, upper=100),
        stoch_smooth_k=integer_parameter(context, "bm1_stoch_smooth_k", 3, lower=1, upper=20),
        stoch_smooth_d=integer_parameter(context, "bm1_stoch_smooth_d", 3, lower=1, upper=20),
        stoch_low=parameter(context, "bm1_stoch_low", 20.0, lower=0.0, upper=100.0, lower_inclusive=True),
        stoch_high=parameter(context, "bm1_stoch_high", 80.0, lower=0.0, upper=100.0, lower_inclusive=True),
        adx_period=integer_parameter(context, "bm1_adx_period", 14, lower=2, upper=100),
        adx_minimum=parameter(context, "bm1_adx_minimum", 20.0, lower=0.0, upper=100.0, lower_inclusive=True),
        volume_baseline_bars=integer_parameter(context, "bm1_volume_baseline_bars", BM1_VOLUME_BASELINE_BARS_DEFAULT, lower=5, upper=200),
        rvol_minimum=parameter(context, "bm1_rvol_minimum", 2.0, lower=1.0, upper=20.0, lower_inclusive=True),
        rvol_maximum=parameter(context, "bm1_rvol_maximum", 5.0, lower=1.0, upper=50.0, lower_inclusive=True),
        origin_bars=integer_parameter(context, "bm1_origin_bars", BM1_ORIGIN_BARS_DEFAULT, lower=2, upper=20),
        atr_period=integer_parameter(context, "bm1_atr_period", 14, lower=2, upper=100),
        min_range_atr=parameter(context, "bm1_min_trigger_range_atr", 1.0, lower=0.0, upper=10.0),
        max_range_atr=parameter(context, "bm1_max_trigger_range_atr", 3.5, lower=0.0, upper=20.0),
        min_body_ratio=parameter(context, "bm1_min_body_ratio", 0.60, lower=0.0, upper=1.0),
        max_counter_wick_ratio=parameter(context, "bm1_max_counter_wick_ratio", 0.25, lower=0.0, upper=1.0, lower_inclusive=True),
        stop_buffer_atr=parameter(context, "bm1_stop_buffer_atr", 0.25, lower=0.0, upper=2.0, lower_inclusive=True),
        reliability=parameter(context, "bm1_reliability", 0.60, lower=0.0, upper=1.0),
        max_frame_age_seconds=parameter(context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0),
        ttl_seconds=integer_parameter(context, "bm1_ttl_seconds", 1800, lower=60, upper=7200),
    )
    if config.h1_fast >= config.h1_slow:
        raise DetectorConfigurationError("BM1 H1 EMA periods must be ordered")
    if config.macd_fast >= config.macd_slow:
        raise DetectorConfigurationError("BM1 MACD periods must be ordered")
    if not 0 <= config.stoch_low < config.stoch_high <= 100:
        raise DetectorConfigurationError("BM1 stochastic thresholds must be ordered")
    if config.rvol_minimum >= config.rvol_maximum:
        raise DetectorConfigurationError("BM1 RVOL band must be ordered")
    if config.min_range_atr >= config.max_range_atr:
        raise DetectorConfigurationError("BM1 trigger range band must be ordered")
    required_m15 = max(
        config.macd_slow + config.macd_signal + 2,
        config.stoch_period + config.stoch_smooth_k + config.stoch_smooth_d + 2,
        2 * config.adx_period + 2,
        config.volume_baseline_bars + 1,
        config.atr_period + 2,
        config.origin_bars + 1,
    )
    if config.h1_history < ema_lookback(config.h1_slow):
        raise DetectorConfigurationError(
            "BM1 H1 history is shorter than the slow EMA's 3x warm-up window"
        )
    if config.m15_history < required_m15:
        raise DetectorConfigurationError("BM1 M15 history is shorter than configured indicators")
    return config


def _series(context: DetectionContext, config: _Configuration):
    m15_indicator_history = max(
        config.m15_history,
        wilder_adx_lookback(config.adx_period),
        wilder_lookback(config.atr_period) + 1,
    )
    m15 = candles(context, Timeframe.M15, m15_indicator_history)
    h1 = candles(context, Timeframe.H1, config.h1_history)
    if m15 is None or h1 is None:
        return None
    needed_m15 = max(
        config.m15_history,
        config.macd_slow + config.macd_signal + 2,
        config.stoch_period + config.stoch_smooth_k + config.stoch_smooth_d + 2,
        2 * config.adx_period + 2,
        config.volume_baseline_bars + 1,
        config.atr_period + 2,
        config.origin_bars + 1,
    )
    if len(m15) < needed_m15 or len(h1) < max(config.h1_history, config.h1_slow):
        raise DetectorConfigurationError("BM1 declared history is shorter than configured indicators")
    return m15[-m15_indicator_history:], h1[-config.h1_history:]


def _shape(context: DetectionContext, series: Sequence[CandleBar], config: _Configuration):
    prior = series[:-1]
    trigger = series[-1]
    atr = warmed_wilder_atr(prior, config.atr_period)
    if atr is None:
        return abstain(context, "atr_unavailable")
    origin = prior[-config.origin_bars:]
    origin_low = min(bar.low for bar in origin)
    origin_high = max(bar.high for bar in origin)
    span = trigger.high - trigger.low
    if span <= 0:
        return abstain(context, "trigger_range_zero")
    body_ratio = abs(trigger.close - trigger.open) / span
    range_atr = span / atr
    # body too small, or the bar's ATR-relative range is outside the controlled-impulse band
    if body_ratio < config.min_body_ratio or not config.min_range_atr <= range_atr <= config.max_range_atr:
        # Compound band: admitting this bar has to clear EVERY violated bound, so the reported
        # margin is the smallest (binding) sub-ratio — a lower bound on "how far from the dials".
        # Named by the BINDING dial (smallest sub-ratio) so the census reads the three dials apart
        # (2026-09-07 replay pilot: a 20% relax of body+max_range admitted 372 of the 828 frames the
        # compound margin predicted — the rest were bound by min_range, which the one code hid).
        shape_ratios = []
        if body_ratio < config.min_body_ratio and config.min_body_ratio > 0:
            shape_ratios.append((body_ratio / config.min_body_ratio, "impulse_body_below_min"))
        if range_atr < config.min_range_atr and config.min_range_atr > 0:
            shape_ratios.append((range_atr / config.min_range_atr, "impulse_range_below_min"))
        if range_atr > config.max_range_atr and range_atr > 0:
            shape_ratios.append((config.max_range_atr / range_atr, "impulse_range_above_max"))
        if not shape_ratios:
            return abstain(context, "impulse_shape_out_of_band")
        binding_margin, binding_code = min(shape_ratios)
        return abstain(context, binding_code, margin=binding_margin)
    if trigger.close > origin_high and trigger.close > trigger.open:
        side = Side.LONG
        counter_wick_ratio = (trigger.high - trigger.close) / span
    elif trigger.close < origin_low and trigger.close < trigger.open:
        side = Side.SHORT
        counter_wick_ratio = (trigger.close - trigger.low) / span
    else:
        return abstain(context, "no_impulse_breakout")
    if counter_wick_ratio > config.max_counter_wick_ratio:
        return abstain(
            context,
            "counter_wick_above_max",
            margin=(
                config.max_counter_wick_ratio / counter_wick_ratio
                if counter_wick_ratio > 0
                else None
            ),
        )
    return side, trigger, origin, atr, origin_low, origin_high, body_ratio, range_atr, counter_wick_ratio


def _fingerprint(config: _Configuration) -> str:
    return hashlib.sha256(
        json.dumps(config.__dict__, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _anchors(context: DetectionContext, shape, config: _Configuration, fingerprint: str):
    side, trigger, origin, atr, origin_low, origin_high, _, _, _ = shape
    expiry = trigger.close_time + timedelta(seconds=config.ttl_seconds)
    identity = {
        "symbol": context.snapshot.symbol,
        "origin": tuple(
            (
                bar.open_time.isoformat(),
                bar.close_time.isoformat(),
                bar.open,
                bar.high,
                bar.low,
                bar.close,
                bar.volume,
            )
            for bar in origin
        ),
        "trigger_time": trigger.close_time.isoformat(),
        "trigger_ohlc": (trigger.open, trigger.high, trigger.low, trigger.close),
        "atr": atr,
        "config": fingerprint,
    }
    identity_hash = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    source_id = f"{context.snapshot.symbol}:m15-impulse:{identity_hash[:24]}"
    role = LevelRole.SUPPORT if side is Side.LONG else LevelRole.RESISTANCE
    origin_anchor = MicroAnchor(
        anchor_id=f"{source_id}:origin",
        kind=AnchorKind.IMPULSE_ORIGIN,
        symbol=context.snapshot.symbol,
        role=role,
        band=AnchorBand(origin_low, origin[-1].close, origin_high),
        owner_strategy_id=_STRATEGY,
        frame_id=context.snapshot.frame_id,
        source=(
            f"closed_m15_pretrigger_origin:{config.origin_bars}_bars:"
            "mid=last_origin_close"
        ),
        observed_at=origin[0].open_time,
        confirmed_at=origin[-1].close_time,
        expires_at=expiry,
    )
    if side is Side.LONG:
        leg_band = AnchorBand(origin_high, origin_high, trigger.close)
        stop_band = AnchorBand(origin_low - atr * config.stop_buffer_atr, origin_low, origin_low)
        target = trigger.close + (trigger.close - origin_low)
    else:
        leg_band = AnchorBand(trigger.close, origin_low, origin_low)
        stop_band = AnchorBand(origin_high, origin_high, origin_high + atr * config.stop_buffer_atr)
        target = trigger.close - (origin_high - trigger.close)
    if target <= 0:
        return abstain(context, "measured_move_target_nonpositive")
    leg_anchor = MicroAnchor(
        anchor_id=f"{source_id}:leg",
        kind=AnchorKind.IMPULSE_LEG,
        symbol=context.snapshot.symbol,
        role=LevelRole.NODE,
        band=leg_band,
        owner_strategy_id=_STRATEGY,
        frame_id=context.snapshot.frame_id,
        source="closed_m15_origin_boundary_to_confirmation_close",
        observed_at=origin[0].open_time,
        confirmed_at=trigger.close_time,
        expires_at=expiry,
    )
    stop_anchor = MicroAnchor(
        anchor_id=f"{source_id}:stop",
        kind=AnchorKind.PRIOR_STOP,
        symbol=context.snapshot.symbol,
        role=role,
        band=stop_band,
        owner_strategy_id=_STRATEGY,
        frame_id=context.snapshot.frame_id,
        source=f"closed_m15_impulse_origin:prior_atr_buffer={config.stop_buffer_atr:.12g}",
        observed_at=origin[0].open_time,
        confirmed_at=trigger.close_time,
        expires_at=expiry,
    )
    target_anchor = MicroAnchor(
        anchor_id=f"{source_id}:projection",
        kind=AnchorKind.MEASURED_MOVE,
        symbol=context.snapshot.symbol,
        role=LevelRole.RESISTANCE if side is Side.LONG else LevelRole.SUPPORT,
        band=AnchorBand(target, target, target),
        owner_strategy_id=_STRATEGY,
        frame_id=context.snapshot.frame_id,
        source="closed_m15_one_full_impulse_measured_move_from_origin_extreme",
        observed_at=origin[0].open_time,
        confirmed_at=trigger.close_time,
        expires_at=expiry,
    )
    return origin_anchor, leg_anchor, stop_anchor, target_anchor


@dataclass(frozen=True)
class MomentumBurstTrendDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset(
        {
            AnchorKind.IMPULSE_ORIGIN.value,
            AnchorKind.IMPULSE_LEG.value,
            AnchorKind.PRIOR_STOP.value,
            AnchorKind.MEASURED_MOVE.value,
        }
    )
    detector_id: str = "bm1_m15_trend_momentum"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.TREND_MOMENTUM

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        config = _configuration(context)
        if not usable(context, regimes=frozenset({MarketRegime.TREND}), max_age_seconds=config.max_frame_age_seconds):
            return None
        if gating_overlays(context.snapshot.market_conditions.overlays, _BLOCKED_OVERLAYS):
            return abstain(context, "blocked_overlay")
        available = _series(context, config)
        if available is None:
            return None
        m15, h1 = available
        shape = _shape(context, m15, config)
        if shape is None:
            return None
        side = shape[0]
        # organ seam(3x 고정창 절단)으로 계산 — 공급 깊이 무관 결정론 + warm 보장 (quant S2-1).
        h1_fast = trend_ema(context, Timeframe.H1, config.h1_fast)
        h1_slow = trend_ema(context, Timeframe.H1, config.h1_slow)
        if h1_fast is None or h1_slow is None:
            return abstain(context, "h1_ema_unavailable")
        if (side is Side.LONG and h1_fast <= h1_slow) or (side is Side.SHORT and h1_fast >= h1_slow):
            return abstain(context, "h1_trend_against")
        histograms = _macd_histograms(tuple(bar.close for bar in m15), config.macd_fast, config.macd_slow, config.macd_signal)
        stochastic = _stochastic(m15, config.stoch_period, config.stoch_smooth_k, config.stoch_smooth_d)
        direction = _adx(m15, config.adx_period)
        if len(histograms) < 2 or len(stochastic) < 2 or direction is None:
            return abstain(context, "momentum_indicators_unavailable")
        previous_hist, current_hist = histograms[-2:]
        (previous_k, previous_d), (current_k, current_d) = stochastic[-2:]
        adx_value, plus_di, minus_di = direction
        long_ok = previous_hist < 0 < current_hist and previous_k < previous_d and current_k > current_d and plus_di > minus_di
        short_ok = previous_hist > 0 > current_hist and previous_k > previous_d and current_k < current_d and minus_di > plus_di
        stoch_out_of_band = not config.stoch_low <= current_k <= config.stoch_high
        if stoch_out_of_band or adx_value < config.adx_minimum:
            if stoch_out_of_band:
                # two-sided band — the ratio toward the edge %K would have to cross back over
                margin = (
                    current_k / config.stoch_low
                    if current_k < config.stoch_low and config.stoch_low > 0
                    else (config.stoch_high / current_k if current_k > 0 else None)
                )
            else:
                margin = (
                    adx_value / config.adx_minimum if config.adx_minimum > 0 else None
                )
            return abstain(
                context,
                "stoch_out_of_band" if stoch_out_of_band else "adx_below_min",
                margin=margin,
            )
        if (side is Side.LONG and not long_ok) or (side is Side.SHORT and not short_ok):
            return abstain(context, "no_momentum_transition")
        fingerprint = _fingerprint(config)
        anchors = _anchors(context, shape, config, fingerprint)
        if anchors is None:
            return None
        trigger = shape[1]
        expiry = trigger.close_time + timedelta(seconds=config.ttl_seconds)
        if expiry <= context.evaluated_at:
            return abstain(context, "trigger_bar_expired")
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            # strength 형상(바닥 + ADX 정규화) 다이얼 — 하드코드 0.55/0.25/50.0 승격(N9/N10).
            # 이 다이얼들은 ``_Configuration`` 밖에서 읽는다: config 는 fingerprint 해시 입력이라
            # 필드를 늘리면 기존 detection fingerprint 가 값과 무관하게 바뀐다(식별자 결정론 보존).
            strength=clamp01(
                parameter(context, "bm1_trend_strength_base", 0.55, lower=0.0, upper=1.0)
                + parameter(context, "bm1_trend_strength_span", 0.25, lower=0.0, upper=1.0)
                * min(
                    adx_value
                    / parameter(
                        context, "bm1_trend_adx_full_scale", 50.0, lower=0.0, upper=100.0
                    ),
                    1.0,
                )
            ),
            reliability=config.reliability,
            facts={
                "event": "closed_m15_controlled_momentum_impulse",
                "config_fingerprint": fingerprint,
                "h1_ema_fast": h1_fast,
                "h1_ema_slow": h1_slow,
                "macd_hist_previous": previous_hist,
                "macd_hist_current": current_hist,
                "stoch_k_previous": previous_k,
                "stoch_d_previous": previous_d,
                "stoch_k_current": current_k,
                "stoch_d_current": current_d,
                "adx": adx_value,
                "plus_di": plus_di,
                "minus_di": minus_di,
                "trigger_range_atr": shape[7],
                "trigger_body_ratio": shape[6],
                "counter_wick_ratio": shape[8],
                "trigger_close_time": trigger.close_time.isoformat(),
            },
            reason="closed M15 momentum transition aligns with the closed H1 trend",
            anchor_id=None,
            micro_anchors=anchors,
            invalidation_hint="the impulse origin fails beyond its prior-ATR buffer",
            expires_at=expiry,
        )


@dataclass(frozen=True)
class MomentumBurstFlowDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "bm1_m15_volume_flow"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.VOLUME_FLOW

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        config = _configuration(context)
        if not usable(context, regimes=frozenset({MarketRegime.TREND}), max_age_seconds=config.max_frame_age_seconds):
            return None
        if gating_overlays(context.snapshot.market_conditions.overlays, _BLOCKED_OVERLAYS):
            return abstain(context, "blocked_overlay")
        available = _series(context, config)
        if available is None:
            return None
        m15, _ = available
        shape = _shape(context, m15, config)
        if shape is None:
            return None
        baseline_values = tuple(bar.volume for bar in m15[-config.volume_baseline_bars - 1:-1])
        if len(baseline_values) != config.volume_baseline_bars or any(not math.isfinite(value) or value <= 0 for value in baseline_values):
            return abstain(context, "volume_baseline_unavailable")
        baseline = statistics.median(baseline_values)
        trigger = shape[1]
        if not math.isfinite(trigger.volume) or trigger.volume <= 0 or baseline <= 0:
            return abstain(context, "trigger_volume_unavailable")
        rvol = trigger.volume / baseline
        if not config.rvol_minimum <= rvol <= config.rvol_maximum:
            # two-sided band — the ratio toward the edge RVOL would have to cross back over
            return abstain(
                context,
                "rvol_out_of_band",
                margin=(
                    rvol / config.rvol_minimum
                    if rvol < config.rvol_minimum and config.rvol_minimum > 0
                    else (config.rvol_maximum / rvol if rvol > 0 else None)
                ),
            )
        expiry = trigger.close_time + timedelta(seconds=config.ttl_seconds)
        if expiry <= context.evaluated_at:
            return abstain(context, "trigger_bar_expired")
        fingerprint = _fingerprint(config)
        return detection(
            context,
            detector_id=self.detector_id,
            side=shape[0],
            group=self.evidence_group,
            # strength 형상(바닥 + RVOL 밴드 위치) 다이얼 — 하드코드 0.55/0.45 승격(N9/N10,
            # fingerprint 결정론 때문에 _Configuration 밖에서 읽는다).
            strength=clamp01(
                parameter(context, "bm1_flow_strength_base", 0.55, lower=0.0, upper=1.0)
                + parameter(context, "bm1_flow_strength_span", 0.45, lower=0.0, upper=1.0)
                * (rvol - config.rvol_minimum)
                / (config.rvol_maximum - config.rvol_minimum)
            ),
            reliability=config.reliability,
            facts={
                "event": "closed_m15_bounded_relative_volume_expansion",
                "config_fingerprint": fingerprint,
                "volume_baseline": baseline,
                "volume_baseline_statistic": "median",
                "volume_baseline_bars": config.volume_baseline_bars,
                "volume_baseline_excludes_trigger": True,
                "trigger_volume": trigger.volume,
                "rvol": rvol,
                "rvol_minimum": config.rvol_minimum,
                "rvol_maximum": config.rvol_maximum,
                "trigger_close_time": trigger.close_time.isoformat(),
            },
            reason="trigger-excluded prior-volume baseline confirms bounded M15 flow expansion",
            anchor_id=None,
            invalidation_hint="relative volume is climax-like or the impulse origin fails",
            expires_at=expiry,
        )


__all__ = ["MomentumBurstFlowDetector", "MomentumBurstTrendDetector"]
