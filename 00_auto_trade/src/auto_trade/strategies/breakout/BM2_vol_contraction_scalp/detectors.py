"""Closed-bar evidence for BM2_vol_contraction_scalp (BB squeeze breakout).

Parity port of the legacy ``volatility_contraction.py`` engine: a Bollinger-band
squeeze (current bandwidth < 0.55 x the prior 20-window mean) that resolves with
a closed 15m break of the band, confirmed by an expanding relative volume, a
non-exhausted RSI, and a 1h EMA20/50 alignment in the break direction. Two
detectors emit one opinion — the STRUCTURE detector owns the squeeze/break
geometry (BOLLINGER_ENVELOPE + IMPULSE_LEG + PRIOR_STOP anchors) and the RSI
filter, the VOLUME_FLOW detector owns the prior-window volume expansion. The stop is
the farther of the recent 5-bar swing and the legacy ATR buffer; the band middle is
no longer a stop candidate (2026-09-05 게이트 감사 — see ``_structural_stop``).
Confluence requires both to agree on side. Bollinger bands, bandwidth history and
the ATR are computed on the prior (trigger-excluded) window (RF1 closed-bar
doctrine); the legacy engine folded the trigger into its band, bandwidth history
and volume baseline, a documented parity difference (session_20260718 note 4).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Optional, Tuple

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
    BollingerBands,
    bollinger_bands,
    bollinger_bandwidth_series,
    warmed_wilder_atr,
    warmed_wilder_rsi,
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
    volume_expansion_flow,
)


# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# 이 무기의 분석/수명 창은 **시간**이 SSOT 이고 봉 수는 그 TF 로 파생한다(``horizons.bars_in``,
# 정수 나눗셈). 봉 수만 적힌 선언은 같은 숫자가 TF 마다 다른 시간을 뜻하는데 같은 뜻인 척한다 —
# U9 가 없애는 문제 클래스다. 선언은 다이얼 판독(accessor)이 사는 이 파일이 소유하고 manifest 는
# 파생값을 import 한다(``H1_HISTORY_DEFAULT`` 선례: 두 파일이 각자 숫자를 적으면 그것이 이원화).

#: 11.25h — 구 리터럴 45봉 @M15
BM2_LOOKBACK_BARS_15M_SECONDS = 675 * 60
BM2_LOOKBACK_BARS_15M_DEFAULT = bars_in(BM2_LOOKBACK_BARS_15M_SECONDS, Timeframe.M15)
#: 5h — 구 리터럴 20봉 @M15
BM2_SQUEEZE_LOOKBACK_SECONDS = 5 * 60 * 60
BM2_SQUEEZE_LOOKBACK_DEFAULT = bars_in(BM2_SQUEEZE_LOOKBACK_SECONDS, Timeframe.M15)
#: 5h — 구 리터럴 20봉 @M15
BM2_VOLUME_BASELINE_BARS_SECONDS = 5 * 60 * 60
BM2_VOLUME_BASELINE_BARS_DEFAULT = bars_in(BM2_VOLUME_BASELINE_BARS_SECONDS, Timeframe.M15)
#: 45분 — 구 리터럴 3봉 @M15
BM2_DETECTION_TTL_BARS_SECONDS = 45 * 60
BM2_DETECTION_TTL_BARS_DEFAULT = bars_in(BM2_DETECTION_TTL_BARS_SECONDS, Timeframe.M15)

_STRATEGY = "BM2_vol_contraction_scalp"
# 1h EMA defaults (legacy ema_series(closes_1h, 20/50), volatility_contraction.py:151-152).
# The H1 history floor is the SLOW EMA's warm-up window, not the bare period: ema() computes on
# exactly the last ``ema_lookback(period)`` observations and raises below it
# (strategy/primitives.py:100-118), so 52 bars — legacy's "EMA50 seed" minimum — is now a hard
# configuration error. The manifest reads these same constants so the declared
# ``CandleRequirement`` can never drift from the period the detector asks for.
EMA_FAST_1H_DEFAULT = 20
EMA_SLOW_1H_DEFAULT = 50
H1_HISTORY_DEFAULT = ema_lookback(EMA_SLOW_1H_DEFAULT)
# Legacy volatility_contraction.py has no regime gate; direction is owned by the
# detector's 1h EMA20/50 alignment, so {RANGE, TRANSITION, TREND} is allowed and
# only UNKNOWN stays fail-closed (session_20260718 slice21 lead; §3-J: excluding
# TREND contradicted the long trigger's EMA20>EMA50 requirement).
_ALLOWED_REGIMES = frozenset(
    {MarketRegime.RANGE, MarketRegime.TRANSITION, MarketRegime.TREND}
)
_BLOCKED_OVERLAYS = frozenset(MarketOverlay)
_ANCHOR_KINDS = frozenset(
    {
        AnchorKind.BOLLINGER_ENVELOPE.value,
        AnchorKind.IMPULSE_LEG.value,
        AnchorKind.PRIOR_STOP.value,
    }
)


@dataclass(frozen=True)
class _Config:
    lookback_bars_15m: int
    bb_period: int
    bb_num_std: float
    squeeze_lookback: int
    squeeze_ratio: float
    vol_period: int
    vol_mult: float
    rsi_period: int
    rsi_long_max: float
    rsi_short_min: float
    ema_fast_1h: int
    ema_slow_1h: int
    h1_history: int
    atr_period: int
    sl_mult: float
    ttl_bars: int
    structure_reliability: float
    flow_reliability: float
    max_frame_age_seconds: float


@dataclass(frozen=True)
class _Setup:
    bars: Tuple[CandleBar, ...]
    prior: Tuple[CandleBar, ...]
    trigger: CandleBar
    band: BollingerBands
    side: Side
    ema_fast_1h: float
    ema_slow_1h: float
    atr: float
    current_bandwidth: float
    avg_bandwidth: float
    expires_at: object


def _config(context: DetectionContext) -> _Config:
    config = _Config(
        lookback_bars_15m=integer_parameter(
            context, "bm2_lookback_bars_15m", BM2_LOOKBACK_BARS_15M_DEFAULT, lower=41, upper=1000
        ),
        bb_period=integer_parameter(context, "bm2_bb_period", 20, lower=5, upper=100),
        bb_num_std=parameter(context, "bm2_bb_num_std", 2.0, lower=0.5, upper=5.0),
        squeeze_lookback=integer_parameter(
            context, "bm2_squeeze_lookback", BM2_SQUEEZE_LOOKBACK_DEFAULT, lower=2, upper=200
        ),
        squeeze_ratio=parameter(context, "bm2_squeeze_ratio", 0.55, lower=0.0, upper=1.0),
        vol_period=integer_parameter(context, "bm2_volume_baseline_bars", BM2_VOLUME_BASELINE_BARS_DEFAULT, lower=2, upper=200),
        vol_mult=parameter(context, "bm2_volume_mult", 1.5, lower=1.0, upper=20.0),
        rsi_period=integer_parameter(context, "bm2_rsi_period", 14, lower=2, upper=100),
        rsi_long_max=parameter(
            context, "bm2_rsi_long_max", 78.0, lower=0.0, upper=100.0, lower_inclusive=True
        ),
        rsi_short_min=parameter(
            context, "bm2_rsi_short_min", 22.0, lower=0.0, upper=100.0, lower_inclusive=True
        ),
        ema_fast_1h=integer_parameter(
            context, "bm2_ema_fast_1h", EMA_FAST_1H_DEFAULT, lower=2, upper=100
        ),
        ema_slow_1h=integer_parameter(
            context, "bm2_ema_slow_1h", EMA_SLOW_1H_DEFAULT, lower=3, upper=250
        ),
        h1_history=integer_parameter(
            context,
            "bm2_h1_history",
            H1_HISTORY_DEFAULT,
            lower=H1_HISTORY_DEFAULT,
            upper=1000,
        ),
        atr_period=integer_parameter(context, "bm2_atr_period", 14, lower=2, upper=100),
        sl_mult=parameter(context, "bm2_atr_sl_mult", 1.5, lower=0.0, upper=10.0),
        ttl_bars=integer_parameter(context, "bm2_detection_ttl_bars", BM2_DETECTION_TTL_BARS_DEFAULT, lower=1, upper=48),
        structure_reliability=parameter(
            context, "bm2_structure_reliability", 0.60, lower=0.0, upper=1.0
        ),
        flow_reliability=parameter(context, "bm2_flow_reliability", 0.62, lower=0.0, upper=1.0),
        max_frame_age_seconds=parameter(
            context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0
        ),
    )
    if config.ema_fast_1h >= config.ema_slow_1h:
        raise DetectorConfigurationError("bm2 1h EMA periods must be ordered")
    if not 0 < config.rsi_short_min < config.rsi_long_max < 100:
        raise DetectorConfigurationError("bm2 RSI thresholds must be ordered")
    required_m15 = max(
        config.bb_period + config.squeeze_lookback + 1,  # prior window for bandwidth series
        config.atr_period + 2,
        config.rsi_period + 1,
        6,  # recent 5 lows/highs + trigger
    )
    if config.lookback_bars_15m < required_m15:
        raise DetectorConfigurationError("bm2 15m lookback is shorter than configured indicators")
    if config.h1_history < ema_lookback(config.ema_slow_1h):
        raise DetectorConfigurationError(
            "bm2 1h history is shorter than the slow EMA warm-up window"
        )
    return config


def _setup(context: DetectionContext, config: _Config) -> Optional[_Setup]:
    indicator_bars = max(
        wilder_lookback(config.atr_period) + 1,
        wilder_lookback(config.rsi_period),
    )
    available_m15 = candles(
        context, Timeframe.M15, max(config.lookback_bars_15m, indicator_bars)
    )
    available_h1 = candles(context, Timeframe.H1, config.h1_history)
    if available_m15 is None or available_h1 is None:
        return None
    bars = available_m15[-config.lookback_bars_15m:]
    h1 = available_h1[-config.h1_history:]
    if len(bars) < config.lookback_bars_15m or len(h1) < ema_lookback(config.ema_slow_1h):
        return abstain(context, "window_below_minimum")
    prior, trigger = bars[:-1], bars[-1]
    prior_closes = tuple(bar.close for bar in prior)

    # BB squeeze on the trigger-excluded prior window.
    widths = bollinger_bandwidth_series(
        prior_closes, config.bb_period, config.bb_num_std, config.squeeze_lookback + 1
    )
    band = bollinger_bands(prior_closes, config.bb_period, config.bb_num_std)
    if widths is None or band is None:
        return abstain(context, "bollinger_unavailable")
    current_bandwidth = widths[-1]
    history = widths[:-1]
    avg_bandwidth = sum(history) / len(history)
    if not (avg_bandwidth > 0 and current_bandwidth < config.squeeze_ratio * avg_bandwidth):
        # margin = threshold / measured (max-side guard): 1.0 = the current bandwidth sits
        # exactly on ``squeeze_ratio`` x the window mean. An unusable baseline (avg <= 0) is a
        # different failure than a wide band, so it states no ratio.
        squeeze_ceiling = config.squeeze_ratio * avg_bandwidth
        return abstain(
            context,
            "no_squeeze",
            margin=(
                squeeze_ceiling / current_bandwidth
                if avg_bandwidth > 0 and current_bandwidth > 0
                else None
            ),
        )

    ema_fast = trend_ema(context, Timeframe.H1, config.ema_fast_1h)
    ema_slow = trend_ema(context, Timeframe.H1, config.ema_slow_1h)
    if ema_fast is None or ema_slow is None or not ema_slow > 0:
        return abstain(context, "h1_ema_unavailable")
    atr = warmed_wilder_atr(available_m15[:-1], config.atr_period)
    if atr is None or atr <= 0:
        return abstain(context, "atr_unavailable")

    if trigger.close > band.upper and ema_fast > ema_slow:
        side = Side.LONG
    elif trigger.close < band.lower and ema_fast < ema_slow:
        side = Side.SHORT
    else:
        # census only: a close still inside the band vs a band break the 1h EMA order disagrees with
        broke_band = trigger.close > band.upper or trigger.close < band.lower
        return abstain(
            context,
            "band_breakout_against_h1_trend" if broke_band else "no_band_close_beyond_edge",
        )

    tf_seconds = int((trigger.close_time - trigger.open_time).total_seconds())
    expires_at = trigger.close_time + timedelta(seconds=tf_seconds * config.ttl_bars)
    if expires_at <= context.evaluated_at:
        # margin = TTL window / the trigger bar's age (max-side guard): 1.0 = the frame sits
        # exactly on the expiry, so it says how much ``bm2_detection_ttl_bars`` would need.
        age_seconds = (context.evaluated_at - trigger.close_time).total_seconds()
        return abstain(
            context,
            "trigger_bar_expired",
            margin=(
                (tf_seconds * config.ttl_bars) / age_seconds if age_seconds > 0 else None
            ),
        )

    return _Setup(
        bars=bars,
        prior=prior,
        trigger=trigger,
        band=band,
        side=side,
        ema_fast_1h=ema_fast,
        ema_slow_1h=ema_slow,
        atr=atr,
        current_bandwidth=current_bandwidth,
        avg_bandwidth=avg_bandwidth,
        expires_at=expires_at,
    )


def _config_fingerprint(config: _Config) -> str:
    return hashlib.sha256(
        json.dumps(config.__dict__, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _structural_stop(setup: _Setup, config: _Config) -> Optional[float]:
    """The FARTHER of the recent swing and the ATR buffer (2026-09-05 게이트 감사, S1).

    The legacy pick (volatility_contraction.py:189-194 long / :238-243 short) was
    ``max(recent_low_5, close - k*ATR, band.middle)`` — the TIGHTEST of three candidates —
    and one of those candidates is structurally guaranteed to be the tightest here: the
    band middle is the SMA20 at the centre of a SQUEEZE, i.e. the line price has just spent
    the contraction oscillating around. Whenever this weapon fires, that mid is by
    construction close to the break bar, so it won the ``max``/``min`` and armed the stop
    inside the very noise band the breakout is escaping — maximising stop-outs on the
    setups the weapon exists to take. Parity with the legacy number is not a
    justification: it records what the legacy engine did, not evidence that it worked.

    Two changes, both minimal:
      * the band middle is removed from the stop candidates entirely. It is a TARGET/trail
        coordinate (the mean the break runs away from), not an invalidation coordinate —
        price returning to the mean of a broken squeeze is the ordinary retest, not proof
        the break failed;
      * the remaining two are combined by DISTANCE, not tightness. The legacy ATR buffer
        becomes a FLOOR (no stop is ever tighter than it was) and the recent 5-bar swing
        widens it when the structure sits beyond it.

    Fail-closed when the result is not strictly beyond the trigger close. That is
    unreachable while ``bm2_atr_sl_mult`` holds its exclusive lower bound of 0
    (strategy/primitives.py::parameter), so it is a guard, not an expected branch — and a
    guard rather than the old fallback, which re-armed one of the two candidates it had
    just rejected.
    """
    trigger = setup.trigger
    last5 = setup.bars[-5:]
    if setup.side is Side.LONG:
        stop = min(
            min(bar.low for bar in last5),
            trigger.close - config.sl_mult * setup.atr,
        )
        return stop if 0 < stop < trigger.close else None
    stop = max(
        max(bar.high for bar in last5),
        trigger.close + config.sl_mult * setup.atr,
    )
    return stop if stop > trigger.close else None


@dataclass(frozen=True)
class VolatilityContractionStructureDetector:
    """Squeeze + closed band break + 1h-EMA alignment + non-exhausted RSI."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = _ANCHOR_KINDS
    detector_id: str = "bm2_squeeze_breakout_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        config = _config(context)
        if not usable(
            context, regimes=_ALLOWED_REGIMES, max_age_seconds=config.max_frame_age_seconds
        ):
            return None
        if gating_overlays(context.snapshot.market_conditions.overlays, _BLOCKED_OVERLAYS):
            return abstain(context, "blocked_overlay")
        setup = _setup(context, config)
        if setup is None:
            return None

        # RSI on the trigger-included closes: the legacy "not chasing an exhausted
        # break" filter evaluates the break bar itself (volatility_contraction.py
        # :147,184-185/234-235). Long rejects >= 78, short rejects <= 22.
        available = candles(context, Timeframe.M15, wilder_lookback(config.rsi_period))
        if available is None:
            return None
        rsi = warmed_wilder_rsi(tuple(bar.close for bar in available), config.rsi_period)
        if rsi is None:
            return abstain(context, "rsi_unavailable")
        # Two-sided dial, one code: the ratio runs toward the bound that was violated (LONG is
        # capped from above, SHORT floored from below), so 1.0 is "at the edge" on both sides.
        if setup.side is Side.LONG and rsi >= config.rsi_long_max:
            return abstain(
                context,
                "rsi_too_extended",
                margin=config.rsi_long_max / rsi if rsi > 0 else None,
            )
        if setup.side is Side.SHORT and rsi <= config.rsi_short_min:
            return abstain(
                context,
                "rsi_too_extended",
                margin=rsi / config.rsi_short_min if config.rsi_short_min > 0 else None,
            )

        stop = _structural_stop(setup, config)
        if stop is None:
            return abstain(context, "stop_unavailable")
        trigger = setup.trigger

        # Entry leg = the break leg from the broken band edge to the trigger close
        # (a retest toward the broken band, not the full pre-break candle body);
        # this keeps the structural stop beyond the entry when a wide break bar
        # straddles the band mid.
        if setup.side is Side.LONG:
            broken_level = setup.band.upper
            leg_band = AnchorBand(
                broken_level, (broken_level + trigger.close) / 2.0, trigger.close
            )
        else:
            broken_level = setup.band.lower
            leg_band = AnchorBand(
                trigger.close, (trigger.close + broken_level) / 2.0, broken_level
            )

        fingerprint = _config_fingerprint(config)
        source_id = (
            f"{context.snapshot.symbol}:bm2-squeeze:"
            f"{trigger.close_time.isoformat()}:{fingerprint[:16]}"
        )
        role = LevelRole.SUPPORT if setup.side is Side.LONG else LevelRole.RESISTANCE
        window_open = setup.prior[-config.bb_period]
        envelope_anchor = MicroAnchor(
            anchor_id=f"{source_id}:env",
            kind=AnchorKind.BOLLINGER_ENVELOPE,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,
            band=AnchorBand(setup.band.lower, setup.band.middle, setup.band.upper),
            owner_strategy_id=_STRATEGY,
            frame_id=context.snapshot.frame_id,
            source="closed_15m_bollinger_prior_window:trigger_excluded",
            observed_at=window_open.open_time,
            confirmed_at=setup.prior[-1].close_time,
            expires_at=setup.expires_at,
        )
        leg_anchor = MicroAnchor(
            anchor_id=f"{source_id}:leg",
            kind=AnchorKind.IMPULSE_LEG,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,
            band=leg_band,
            owner_strategy_id=_STRATEGY,
            frame_id=context.snapshot.frame_id,
            source="closed_15m_squeeze_break_leg:band_edge_to_trigger_close",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=setup.expires_at,
        )
        stop_anchor = MicroAnchor(
            anchor_id=f"{source_id}:stop",
            kind=AnchorKind.PRIOR_STOP,
            symbol=context.snapshot.symbol,
            role=role,
            band=AnchorBand(stop, stop, stop),
            owner_strategy_id=_STRATEGY,
            frame_id=context.snapshot.frame_id,
            source="volcon_structural_stop:farther_of_recent_swing_and_atr_buffer",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=setup.expires_at,
        )
        if setup.side is Side.LONG:
            excursion_atr = (trigger.close - setup.band.upper) / setup.atr
        else:
            excursion_atr = (setup.band.lower - trigger.close) / setup.atr
        squeeze_tightness = clamp01(
            1.0 - setup.current_bandwidth / (config.squeeze_ratio * setup.avg_bandwidth)
        )
        facts = {
            "event": "closed_15m_bollinger_squeeze_break",
            "band_window_excludes_trigger": True,
            "timeframe": Timeframe.M15.value,
            "config_fingerprint": fingerprint,
            "bb_lower": setup.band.lower,
            "bb_middle": setup.band.middle,
            "bb_upper": setup.band.upper,
            "current_bandwidth": setup.current_bandwidth,
            "avg_bandwidth": setup.avg_bandwidth,
            "squeeze_ratio": config.squeeze_ratio,
            "rsi": rsi,
            "ema_fast_1h": setup.ema_fast_1h,
            "ema_slow_1h": setup.ema_slow_1h,
            "atr": setup.atr,
            "structural_stop": stop,
            "excursion_atr": excursion_atr,
            "trigger_close": trigger.close,
            "trigger_close_time": trigger.close_time.isoformat(),
        }
        return detection(
            context,
            detector_id=self.detector_id,
            side=setup.side,
            group=self.evidence_group,
            # strength 형상(바닥 + 스퀴즈 tightness + 이탈 폭) 다이얼 — 하드코드 0.55/0.20/0.10
            # 승격(N9/N10). ``_Config`` 는 anchor_id 에 들어가는 fingerprint 해시 입력이라
            # 필드를 늘리면 앵커 식별자가 값과 무관하게 바뀐다 → 여기서 직접 읽는다.
            strength=clamp01(
                parameter(context, "bm2_structure_strength_base", 0.55, lower=0.0, upper=1.0)
                + parameter(
                    context, "bm2_structure_squeeze_weight", 0.20, lower=0.0, upper=1.0
                )
                * squeeze_tightness
                + parameter(
                    context, "bm2_structure_excursion_weight", 0.10, lower=0.0, upper=1.0
                )
                * min(max(excursion_atr, 0.0), 1.0)
            ),
            reliability=config.structure_reliability,
            facts=facts,
            reason="closed 15m Bollinger squeeze breaks the band with a 1h-EMA-aligned bias",
            anchor_id=None,
            micro_anchors=(envelope_anchor, leg_anchor, stop_anchor),
            invalidation_hint="a closed 15m bar returns through the structural stop",
            expires_at=setup.expires_at,
        )


@dataclass(frozen=True)
class VolatilityContractionFlowDetector:
    """Prior-window relative-volume expansion on the break bar (>= 1.5x)."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "bm2_squeeze_volume_expansion"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.VOLUME_FLOW

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        config = _config(context)
        if not usable(
            context, regimes=_ALLOWED_REGIMES, max_age_seconds=config.max_frame_age_seconds
        ):
            return None
        if gating_overlays(context.snapshot.market_conditions.overlays, _BLOCKED_OVERLAYS):
            return abstain(context, "blocked_overlay")
        setup = _setup(context, config)
        if setup is None:
            return None

        # 공용 VOLUME_FLOW 장기(S08 병합, BM3 와 1:1 동일 본문이었다). 계보를 지는 것은 전부
        # 여기서 인자로 넘어간다 — detector_id · 가드 코드명(primitives 안에 그대로 고정) ·
        # facts/reason/invalidation 문자열 · 다이얼. strength 형상(바닥 + 초과 RVOL) 다이얼은
        # 무기 파일에서 읽는다(하드코드 0.55/0.45 승격 N9/N10 · AST 인구조사 가시성 유지 ·
        # fingerprint 결정론 때문에 _Config 밖에서 읽는다).
        return volume_expansion_flow(
            context,
            detector_id=self.detector_id,
            side=setup.side,
            group=self.evidence_group,
            bars=setup.bars,
            trigger=setup.trigger,
            vol_period=config.vol_period,
            vol_mult=config.vol_mult,
            # lazy: read after the volume gate (pre-merge order) — below-floor frames abstain
            # before an out-of-range dial can raise.
            strength_base=lambda: parameter(
                context, "bm2_flow_strength_base", 0.55, lower=0.0, upper=1.0
            ),
            strength_span=lambda: parameter(
                context, "bm2_flow_strength_span", 0.45, lower=0.0, upper=1.0
            ),
            reliability=config.flow_reliability,
            event="closed_15m_squeeze_break_volume_expansion",
            reason_template=(
                "squeeze break volume expanded {rvol:.2f}x above the prior-window baseline"
            ),
            invalidation_hint="the squeeze break lacks sustained relative volume",
            expires_at=setup.expires_at,
        )


__all__ = [
    "VolatilityContractionFlowDetector",
    "VolatilityContractionStructureDetector",
]
