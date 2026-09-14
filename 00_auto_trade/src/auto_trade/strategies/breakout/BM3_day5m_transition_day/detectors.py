"""Closed-bar evidence for BM3_day5m_transition_day (Supertrend flip day-entry).

Parity port of the legacy ``multi_tf/day_5m_signal.py`` engine: a 5m Supertrend
(ATR period 10, multiplier 3.0) that just flipped on the last confirmed bar,
aligned with the 1h EMA20/50 trend and outside the 1h chop band, confirmed by a
prior-window relative-volume expansion. Two detectors emit one opinion — the
STRUCTURE detector owns the flip/HTF/chop geometry (IMPULSE_LEG + PRIOR_STOP
anchors) and the VOLUME_FLOW detector owns the prior-window volume expansion.
Confluence requires both to agree on side.

M5 is declared as a first-class ``CandleRequirement`` (this is the first weapon to
consume the 5m timeframe): the legacy engine silently fell back to 15m candles
(``day_5m_signal.py:187-191``) when 5m was absent, but V3 is fail-closed — a
missing 5m series yields no detection (proven by test). The 5m producer wiring is
a Stage 3 concern (session_20260718 slice21 lead call).

Closed-bar doctrine: the Supertrend line/direction series is computed on the
confirmed 5m series and the flip is judged on the last confirmed bar, so the
trigger cannot look ahead. The SL-buffer ATR and the volume baseline are both
computed on the prior (trigger-excluded) window. The volume baseline is parity:
the legacy ``average_volume`` (``day_5m_signal.py:232`` -> ``_common.py:62`` =
``volumes[-1-lookback:-1]``) already excludes the trigger. Only the SL-buffer ATR
(``wilder_atr(candles, st_period)``, ``day_5m_signal.py:238``) folds the trigger in
legacy — the sole documented parity difference, which V3 normalises away by computing
on ``bars[:-1]``. The 1h EMA bias and chop ATR read the confirmed 1h context (legacy
``_common.py:96-143``).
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
    supertrend_lookback,
    warmed_supertrend,
    warmed_wilder_atr,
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

#: 200분 — 구 리터럴 40봉 @M5
BM3_LOOKBACK_BARS_5M_SECONDS = 200 * 60
BM3_LOOKBACK_BARS_5M_DEFAULT = bars_in(BM3_LOOKBACK_BARS_5M_SECONDS, Timeframe.M5)
#: 20분 — 구 리터럴 4봉 @M5
BM3_DETECTION_TTL_BARS_SECONDS = 20 * 60
BM3_DETECTION_TTL_BARS_DEFAULT = bars_in(BM3_DETECTION_TTL_BARS_SECONDS, Timeframe.M5)

_STRATEGY = "BM3_day5m_transition_day"
# 1h EMA defaults (legacy _HTF_EMA_FAST/_HTF_EMA_SLOW, _common.py:73-74). The H1 history floor is
# the SLOW EMA's warm-up window, not the bare period: ema() computes on exactly the last
# ``ema_lookback(period)`` observations and raises below it (strategy/primitives.py:100-118), so
# the legacy 52-bar "EMA50 seed" minimum is now a hard configuration error. The manifest reads
# these same constants so the declared ``CandleRequirement`` cannot drift from the period asked for.
EMA_FAST_1H_DEFAULT = 20
EMA_SLOW_1H_DEFAULT = 50
H1_HISTORY_DEFAULT = ema_lookback(EMA_SLOW_1H_DEFAULT)
# Legacy day_5m_signal.py carries no explicit regime gate; the lead maps its
# Supertrend-trend-flip premise to {TREND, TRANSITION} — the chop gate already
# suppresses flat-EMA (RANGE-like) 1h states, so RANGE/UNKNOWN stay fail-closed
# (session_20260718 slice21 lead call).
_ALLOWED_REGIMES = frozenset({MarketRegime.TREND, MarketRegime.TRANSITION})
_BLOCKED_OVERLAYS = frozenset(MarketOverlay)
_ANCHOR_KINDS = frozenset(
    {AnchorKind.IMPULSE_LEG.value, AnchorKind.PRIOR_STOP.value}
)


@dataclass(frozen=True)
class _Config:
    lookback_bars_5m: int
    st_period: int
    st_mult: float
    vol_period: int
    vol_mult: float
    ema_fast_1h: int
    ema_slow_1h: int
    h1_history: int
    chop_atr_period: int
    chop_min_sep_atr: float
    ttl_bars: int
    structure_reliability: float
    flow_reliability: float
    max_frame_age_seconds: float


@dataclass(frozen=True)
class _Setup:
    bars: Tuple[CandleBar, ...]
    prior: Tuple[CandleBar, ...]
    trigger: CandleBar
    side: Side
    st_line: float
    atr: float  # prior-window 5m ATR (Supertrend period) for the SL buffer
    ema_fast_1h: float
    ema_slow_1h: float
    atr_1h: float
    expires_at: object


def _config(context: DetectionContext) -> _Config:
    config = _Config(
        # legacy min_bars = st_period + vol_lookback + 20 (day_5m_signal.py:200)
        lookback_bars_5m=integer_parameter(
            context, "bm3_lookback_bars_5m", BM3_LOOKBACK_BARS_5M_DEFAULT, lower=12, upper=1000
        ),
        st_period=integer_parameter(context, "bm3_st_period", 10, lower=2, upper=100),
        st_mult=parameter(context, "bm3_st_mult", 3.0, lower=0.0, upper=20.0),
        vol_period=integer_parameter(context, "bm3_vol_period", 10, lower=2, upper=200),
        vol_mult=parameter(context, "bm3_vol_mult", 1.2, lower=1.0, upper=20.0),
        ema_fast_1h=integer_parameter(
            context, "bm3_ema_fast_1h", EMA_FAST_1H_DEFAULT, lower=2, upper=100
        ),
        ema_slow_1h=integer_parameter(
            context, "bm3_ema_slow_1h", EMA_SLOW_1H_DEFAULT, lower=3, upper=250
        ),
        h1_history=integer_parameter(
            context,
            "bm3_h1_history",
            H1_HISTORY_DEFAULT,
            lower=H1_HISTORY_DEFAULT,
            upper=1000,
        ),
        chop_atr_period=integer_parameter(context, "bm3_chop_atr_period", 14, lower=2, upper=100),
        chop_min_sep_atr=parameter(
            context, "bm3_chop_min_sep_atr", 0.5, lower=0.0, upper=100.0, lower_inclusive=True
        ),
        ttl_bars=integer_parameter(context, "bm3_detection_ttl_bars", BM3_DETECTION_TTL_BARS_DEFAULT, lower=1, upper=48),
        structure_reliability=parameter(
            context, "bm3_structure_reliability", 0.60, lower=0.0, upper=1.0
        ),
        flow_reliability=parameter(context, "bm3_flow_reliability", 0.62, lower=0.0, upper=1.0),
        max_frame_age_seconds=parameter(
            context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0
        ),
    )
    if config.ema_fast_1h >= config.ema_slow_1h:
        raise DetectorConfigurationError("bm3 1h EMA periods must be ordered")
    required_m5 = max(
        config.st_period + 2,  # Supertrend two-point minimum needed to see a flip
        config.vol_period + 1,  # prior-window volume
        config.st_period + 2,  # prior-window SL ATR (period+1 on the trigger-excluded window)
    )
    if config.lookback_bars_5m < required_m5:
        raise DetectorConfigurationError("bm3 5m lookback is shorter than configured indicators")
    if config.h1_history < ema_lookback(config.ema_slow_1h):
        raise DetectorConfigurationError(
            "bm3 1h history is shorter than the slow EMA warm-up window"
        )
    return config


def _setup(context: DetectionContext, config: _Config) -> Optional[_Setup]:
    indicator_bars_m5 = max(
        supertrend_lookback(config.st_period),
        wilder_lookback(config.st_period) + 1,
    )
    available_m5 = candles(
        context, Timeframe.M5, max(config.lookback_bars_5m, indicator_bars_m5)
    )
    available_h1 = candles(
        context,
        Timeframe.H1,
        max(config.h1_history, wilder_lookback(config.chop_atr_period)),
    )
    if available_m5 is None or available_h1 is None:
        return None
    bars = available_m5[-config.lookback_bars_5m:]
    # H1 uses the full confirmed series (A5 pattern, A5/detectors.py:251-256). The EMA20/50 bias
    # no longer depends on that depth — ema() truncates to exactly ema_lookback(period) bars, so
    # 150 or 264 supplied bars give the identical value — but the chop ATR14 still reads every
    # available bar, as before. h1_history is the min-bars floor (candles() argument +
    # requirements-gate lookback_parameter) and now carries the EMA50 warm-up window.
    h1 = available_h1

    points = warmed_supertrend(available_m5, config.st_period, config.st_mult)
    if points is None or len(points) < 2:
        return abstain(context, "supertrend_unavailable")
    if points[-1].direction is points[-2].direction:
        return abstain(context, "no_supertrend_flip")  # no flip on the last confirmed bar
    side = points[-1].direction
    st_line = points[-1].line
    trigger = bars[-1]
    if not st_line > 0:
        return abstain(context, "supertrend_line_nonpositive")
    # Flip geometry sanity: the Supertrend line must sit on the far side of the close.
    if side is Side.LONG and not st_line < trigger.close:
        return abstain(context, "flip_geometry_inverted")
    if side is Side.SHORT and not st_line > trigger.close:
        return abstain(context, "flip_geometry_inverted")

    # HTF alignment: side must match the 1h EMA20/50 bias. Legacy None=fail-open,
    # but the 1h>=150 candle requirement makes the flat case (EMA equal) the only
    # None branch here, which V3 treats as fail-closed (session_20260718 slice21).
    ema_fast = trend_ema(context, Timeframe.H1, config.ema_fast_1h)
    ema_slow = trend_ema(context, Timeframe.H1, config.ema_slow_1h)
    if ema_fast is None or ema_slow is None:
        return abstain(context, "h1_ema_unavailable")
    if not ema_slow > 0:
        return abstain(context, "h1_ema_unavailable")
    if ema_fast > ema_slow:
        bias = Side.LONG
    elif ema_fast < ema_slow:
        bias = Side.SHORT
    else:
        return abstain(context, "htf_flat")  # flat 1h EMA — no clear alignment (legacy _common.py:107-108)
    if side is not bias:
        return abstain(context, "h1_trend_against")

    # Chop gate: 1h EMA20/50 separation below chop_min_sep_atr * ATR14 = flat/chop,
    # suppress the flip (legacy htf_chop, _common.py:111-143). ATR-relative, always
    # applied (the legacy CRYPTO_HTF_CHOP_GATE_ENABLED env toggle is dropped per the
    # V3 no-per-system-toggle doctrine).
    atr_1h = warmed_wilder_atr(h1, config.chop_atr_period)
    if atr_1h is None or atr_1h <= 0:
        return abstain(context, "h1_atr_unavailable")
    separation = abs(ema_fast - ema_slow)
    separation_minimum = config.chop_min_sep_atr * atr_1h
    if separation < separation_minimum:
        return abstain(
            context,
            "htf_separation_below_min",
            margin=separation / separation_minimum if separation_minimum > 0 else None,
        )

    # SL-buffer ATR = prior (trigger-excluded) 5m ATR at the Supertrend period
    # (legacy wilder_atr(candles, st_period), :238, folded the trigger — V3 excludes
    # it, a documented closed-bar normalisation).
    atr = warmed_wilder_atr(available_m5[:-1], config.st_period)
    if atr is None or atr <= 0:
        return abstain(context, "atr_unavailable")

    tf_seconds = int((trigger.close_time - trigger.open_time).total_seconds())
    expires_at = trigger.close_time + timedelta(seconds=tf_seconds * config.ttl_bars)
    if expires_at <= context.evaluated_at:
        return abstain(context, "trigger_bar_expired")

    return _Setup(
        bars=bars,
        prior=bars[:-1],
        trigger=trigger,
        side=side,
        st_line=st_line,
        atr=atr,
        ema_fast_1h=ema_fast,
        ema_slow_1h=ema_slow,
        atr_1h=atr_1h,
        expires_at=expires_at,
    )


def _config_fingerprint(config: _Config) -> str:
    return hashlib.sha256(
        json.dumps(config.__dict__, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _structural_stop(setup: _Setup, stop_buffer_atr: float) -> Optional[float]:
    """Legacy day_5m SL: min(ST line, entry - buffer*ATR) long / mirror short (:249,258).

    버퍼 배수는 manifest 다이얼(``bm3_stop_buffer_atr``)이다 — 종전 하드코드 0.5 는 SPEC 밖이라
    백테스트 변주축이 만질 수 없었다(N9/N10). 레거시 기본값 0.5 그대로.
    """
    close = setup.trigger.close
    if setup.side is Side.LONG:
        stop = min(setup.st_line, close - stop_buffer_atr * setup.atr)
        return stop if 0 < stop < close else None
    stop = max(setup.st_line, close + stop_buffer_atr * setup.atr)
    return stop if stop > close else None


@dataclass(frozen=True)
class SupertrendFlipStructureDetector:
    """Supertrend flip + 1h EMA alignment + 1h chop suppression."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = _ANCHOR_KINDS
    detector_id: str = "bm3_supertrend_flip_structure"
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

        stop = _structural_stop(
            setup,
            parameter(context, "bm3_stop_buffer_atr", 0.5, lower=0.0, upper=5.0),
        )
        if stop is None:
            return abstain(context, "stop_unavailable")
        trigger = setup.trigger

        # Entry leg = the upper half of the flip leg (midpoint of [ST line, trigger
        # close] up to the trigger close). This shallow retest keeps the entry
        # strictly above the Supertrend-line stop, so the invalidation is always
        # below the entry band (the full flip leg would place the ST-line stop at
        # the entry edge, since the legacy SL usually resolves to the ST line).
        if setup.side is Side.LONG:
            leg_low = (setup.st_line + trigger.close) / 2.0
            leg_band = AnchorBand(leg_low, (leg_low + trigger.close) / 2.0, trigger.close)
            excursion_atr = (trigger.close - setup.st_line) / setup.atr
        else:
            leg_high = (setup.st_line + trigger.close) / 2.0
            leg_band = AnchorBand(trigger.close, (trigger.close + leg_high) / 2.0, leg_high)
            excursion_atr = (setup.st_line - trigger.close) / setup.atr

        fingerprint = _config_fingerprint(config)
        source_id = (
            f"{context.snapshot.symbol}:bm3-stflip:"
            f"{trigger.close_time.isoformat()}:{fingerprint[:16]}"
        )
        role = LevelRole.SUPPORT if setup.side is Side.LONG else LevelRole.RESISTANCE
        leg_anchor = MicroAnchor(
            anchor_id=f"{source_id}:leg",
            kind=AnchorKind.IMPULSE_LEG,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,
            band=leg_band,
            owner_strategy_id=_STRATEGY,
            frame_id=context.snapshot.frame_id,
            source="closed_5m_supertrend_flip_leg:upper_half_of_flip_leg_to_trigger_close",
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
            source="legacy_day5m_supertrend_stop:min_st_line_entry_minus_half_atr",
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=setup.expires_at,
        )
        facts = {
            "event": "closed_5m_supertrend_flip",
            "flip_from": "short" if setup.side is Side.LONG else "long",
            "timeframe": Timeframe.M5.value,
            "config_fingerprint": fingerprint,
            "supertrend_line": setup.st_line,
            "supertrend_period": config.st_period,
            "supertrend_mult": config.st_mult,
            "ema_fast_1h": setup.ema_fast_1h,
            "ema_slow_1h": setup.ema_slow_1h,
            "ema_separation_1h": abs(setup.ema_fast_1h - setup.ema_slow_1h),
            "atr_1h": setup.atr_1h,
            "prior_atr_5m": setup.atr,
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
            # strength 형상(바닥 + 이탈 폭) 다이얼 — 하드코드 0.55/0.20 승격(N9/N10). ``_Config``
            # 는 anchor_id 에 들어가는 fingerprint 해시 입력이라 여기서 직접 읽는다.
            strength=clamp01(
                parameter(context, "bm3_structure_strength_base", 0.55, lower=0.0, upper=1.0)
                + parameter(
                    context, "bm3_structure_strength_span", 0.20, lower=0.0, upper=1.0
                )
                * min(max(excursion_atr, 0.0), 1.0)
            ),
            reliability=config.structure_reliability,
            facts=facts,
            reason="a closed 5m Supertrend flip aligns with the 1h EMA bias outside chop",
            anchor_id=None,
            micro_anchors=(leg_anchor, stop_anchor),
            invalidation_hint="a closed 5m bar closes back through the Supertrend-line stop",
            expires_at=setup.expires_at,
        )


@dataclass(frozen=True)
class SupertrendFlipVolumeDetector:
    """Prior-window relative-volume expansion on the flip bar (>= 1.2x)."""

    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "bm3_flip_volume_expansion"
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

        # 공용 VOLUME_FLOW 장기(S08 병합, BM2 와 1:1 동일 본문이었다). 계보를 지는 것은 전부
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
                context, "bm3_flow_strength_base", 0.55, lower=0.0, upper=1.0
            ),
            strength_span=lambda: parameter(
                context, "bm3_flow_strength_span", 0.45, lower=0.0, upper=1.0
            ),
            reliability=config.flow_reliability,
            event="closed_5m_supertrend_flip_volume_expansion",
            reason_template=(
                "the Supertrend flip bar expanded volume {rvol:.2f}x above the "
                "prior-window baseline"
            ),
            invalidation_hint="the Supertrend flip lacks confirming relative volume",
            expires_at=setup.expires_at,
        )


__all__ = [
    "SupertrendFlipStructureDetector",
    "SupertrendFlipVolumeDetector",
]
