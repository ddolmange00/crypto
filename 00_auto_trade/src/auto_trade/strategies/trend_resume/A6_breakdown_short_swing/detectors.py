"""Closed-bar evidence for A6_breakdown_short_swing (dead-cat breakdown short).

Parity port of the legacy short breakdown engine
(``trade/strategy/engines/breakdown_signal.py::BreakdownSignalEngine.evaluate``):
a 1h downtrend (last close <= EMA20), a 15m dead-cat rejection (bar[-2] rises into the
15m EMA20 from below and is rejected there) that closes back under the EMA20 on
the trigger bar, a non-oversold 15m RSI(14), a 4h downtrend alignment, and a healthy
short setup (a volume-decayed dead-cat bounce or a bearish reversal candle). A single
STRUCTURE detector owns the whole chain (legacy `score`/1d/divergence/strong_buy
are excluded per the slice-23 design pass — they only fed a non-blocking score).

WPN-1 (2026-07-27) implements the premises the port declared but never enforced: the
bounce must exist and be rejected at the mean (the legacy chain fired with no bounce at
all and with an undirected abs() proximity), the proximity is ATR-normalised, the 4h
gate is a downtrend requirement rather than a strong-uptrend block, and the volume
half of the setup gate reads the organ's measured decay instead of a verdict that was
vacuously true.

2026-09-05 (게이트 감사, 2 렌즈 독립 지목) removes the two defects WPN-1 left standing:
the funding gate is DEMOTED from a block to recorded evidence (it blocked the short in
exactly the crowd state the thesis wants, and only on the SHORT side), and the stop is
no longer a bare ATR distance — it now also carries the structural coordinate that
actually invalidates the thesis, the rejected dead-cat extreme. Both are argued inline.

Inherited thresholds are the live YAML cells (config/profiles/tier_thresholds.yaml),
*not* the engine fallback constants, which are a dead resolver-failure path: RSI short
floor 30 (btc.scalp.neutral.rsi_short[0], :56). The legacy pullback tolerance
(btc.scalp.neutral.ema_pullback_pct = 1.00%, :57) is NOT inherited — WPN-1 replaced it
with an ATR-normalised rejection test, because a fixed price fraction admitted 96.4% of
breakdown bars in replay (see the dial notes in manifest.py). The
ATR is computed on the prior (trigger-excluded) window per the RF1 closed-bar
doctrine (the legacy folded the trigger into its ATR — a documented V3 parity
divergence); the 15m EMA20/RSI stay trigger-included (legacy parity, mirroring
RF4/BM2 which read the break bar itself).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar, Optional

from auto_trade.structure.models import LevelRole
from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import MarketOverlay, MarketRegime, Timeframe, gating_overlays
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
    classify_approach_character,
    directional_reversal_pattern,
    short_bounce_vol_state,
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
)


# ── U9-c 시간 선언 (값 불변) ─────────────────────────────────────────────────────────────
# 이 무기의 분석/수명 창은 **시간**이 SSOT 이고 봉 수는 그 TF 로 파생한다(``horizons.bars_in``,
# 정수 나눗셈). 봉 수만 적힌 선언은 같은 숫자가 TF 마다 다른 시간을 뜻하는데 같은 뜻인 척한다 —
# U9 가 없애는 문제 클래스다. 선언은 다이얼 판독(accessor)이 사는 이 파일이 소유하고 manifest 는
# 파생값을 import 한다(``H1_HISTORY_DEFAULT`` 선례: 두 파일이 각자 숫자를 적으면 그것이 이원화).

#: 12.5h — 구 리터럴 50봉 @M15
A6_LOOKBACK_BARS_15M_SECONDS = 750 * 60
A6_LOOKBACK_BARS_15M_DEFAULT = bars_in(A6_LOOKBACK_BARS_15M_SECONDS, Timeframe.M15)
#: 2.5h — 구 리터럴 10봉 @M15
A6_BOUNCE_LOOKBACK_BARS_SECONDS = 150 * 60
A6_BOUNCE_LOOKBACK_BARS_DEFAULT = bars_in(A6_BOUNCE_LOOKBACK_BARS_SECONDS, Timeframe.M15)
#: 75분 — 구 리터럴 5봉 @M15
A6_DETECTION_TTL_BARS_SECONDS = 75 * 60
A6_DETECTION_TTL_BARS_DEFAULT = bars_in(A6_DETECTION_TTL_BARS_SECONDS, Timeframe.M15)

_STRATEGY = "A6_breakdown_short_swing"
# Legacy premise is a 1h downtrend (last close <= EMA20); the lead maps that to the
# directional V3 regimes {TREND, TRANSITION}, RANGE/UNKNOWN fail-closed (slice-23).
_ALLOWED_REGIMES = frozenset({MarketRegime.TREND, MarketRegime.TRANSITION})
# All overlays fail-closed (the materializer also defers on any overlay).
_BLOCKED_OVERLAYS = frozenset(MarketOverlay)
_ANCHOR_KINDS = frozenset(
    {AnchorKind.IMPULSE_LEG.value, AnchorKind.PRIOR_STOP.value}
)


def _config_fingerprint(config: dict[str, object]) -> str:
    return hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _gated_field_value(context: DetectionContext, name: str) -> float:
    """Read a requirement-gated Observed field value (no silent fallback).

    The StrategyFieldRequirement gate (strategy/requirements.py) has already proven
    presence, VALID quality, an allowed source, numeric type and freshness before
    this detector runs. A missing key or None value here is an upstream contract
    violation and fails loudly (mirrors RF4).
    """
    return float(context.snapshot.fields[name].value)


class _DirectionalA6StructureDetector:
    """One sign-aware EMA rejection kernel shared by A6 LONG and SHORT."""

    side: ClassVar[Side]
    produced_anchor_kinds: ClassVar[frozenset[str]] = _ANCHOR_KINDS
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> Optional[SignalDetection]:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        max_age = parameter(context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0)
        if not usable(context, regimes=_ALLOWED_REGIMES, max_age_seconds=max_age):
            return None
        if gating_overlays(context.snapshot.market_conditions.overlays, _BLOCKED_OVERLAYS):
            return abstain(context, "blocked_overlay")

        ema_period_15m = integer_parameter(context, "a6_ema_period_15m", 20, lower=2, upper=100)
        ema_period_1h = integer_parameter(context, "a6_ema_period_1h", 20, lower=2, upper=100)
        ema_fast_4h = integer_parameter(context, "a6_ema_fast_4h", 20, lower=2, upper=100)
        ema_slow_4h = integer_parameter(context, "a6_ema_slow_4h", 50, lower=3, upper=250)
        atr_period = integer_parameter(context, "a6_atr_period", 14, lower=2, upper=100)
        rsi_period = integer_parameter(context, "a6_rsi_period", 14, lower=2, upper=100)
        lookback_15m = integer_parameter(context, "a6_lookback_bars_15m", A6_LOOKBACK_BARS_15M_DEFAULT, lower=1, upper=500)
        # 1h/4h windows exist only to warm their EMAs, so their defaults are the warm-up
        # windows themselves (never a literal multiple of the period).
        lookback_1h = integer_parameter(
            context, "a6_lookback_bars_1h", ema_lookback(ema_period_1h), lower=1, upper=500
        )
        lookback_4h = integer_parameter(
            context, "a6_lookback_bars_4h", ema_lookback(ema_slow_4h), lower=1, upper=500
        )
        ttl_bars = integer_parameter(context, "a6_detection_ttl_bars", A6_DETECTION_TTL_BARS_DEFAULT, lower=1, upper=48)
        # WPN-1 dials (all ATR-normalised — see manifest.py for the probe evidence).
        pullback_tol_atr = parameter(
            context, "a6_pullback_tolerance_atr", 1.0, lower=0.0, upper=5.0
        )
        ema_touch_atr = parameter(context, "a6_ema_touch_atr", 0.25, lower=0.0, upper=5.0)
        bounce_lookback = integer_parameter(
            context, "a6_bounce_lookback_bars", A6_BOUNCE_LOOKBACK_BARS_DEFAULT, lower=2, upper=100
        )
        min_bounce_atr = parameter(context, "a6_min_bounce_atr", 1.0, lower=0.0, upper=10.0)
        bounce_vol_decay_pct = parameter(
            context, "a6_bounce_vol_decay_pct", 10.0, lower=0.0, upper=100.0
        )
        rsi_short_min = parameter(context, "a6_rsi_short_min", 30.0, lower=0.0, upper=100.0)
        rsi_long_max = parameter(context, "a6_rsi_long_max", 70.0, lower=0.0, upper=100.0)
        sl_mult = parameter(context, "a6_atr_sl_mult", 1.50, lower=0.0, upper=10.0)
        structure_stop_buffer_atr = parameter(
            context, "a6_structure_stop_buffer_atr", 0.25, lower=0.0, upper=5.0
        )
        if ema_fast_4h >= ema_slow_4h:
            raise DetectorConfigurationError("a6 4h EMA periods must be ordered fast < slow")
        # EMA warm-up contract (2026-08-01): ``ema`` computes over EXACTLY the last
        # ``ema_lookback(period)`` = 3x period observations and raises below that, so every
        # EMA input window is sized with the helper, never with the bare period. The 1h/4h
        # slices feed nothing but their EMAs, so their lookbacks simply carry the warm-up
        # window; the 15m lookback stays the narrow ATR/RSI/bounce analysis window and its
        # EMA is fed the wider warm-up series separately (below).
        ema_window_15m = ema_lookback(ema_period_15m)
        minimum_15m = max(atr_period + 1, rsi_period + 1, bounce_lookback + 1) + 2
        if lookback_15m < minimum_15m:
            raise DetectorConfigurationError("a6 15m lookback is shorter than configured indicators")
        if lookback_1h < ema_lookback(ema_period_1h):
            raise DetectorConfigurationError("a6 1h lookback is shorter than the EMA warm-up window")
        if lookback_4h < ema_lookback(ema_slow_4h):
            raise DetectorConfigurationError(
                "a6 4h lookback is shorter than the slow EMA warm-up window"
            )

        # H4 is declared as a first-class CandleRequirement; if the producer has not
        # yet supplied it (Stage 3 wiring), this fails closed here — never silently.
        indicator_window_15m = max(
            wilder_lookback(atr_period) + 1,
            wilder_lookback(rsi_period),
        )
        available_15m = candles(
            context,
            Timeframe.M15,
            max(lookback_15m, ema_window_15m, indicator_window_15m),
        )
        available_1h = candles(context, Timeframe.H1, lookback_1h)
        available_4h = candles(context, Timeframe.H4, lookback_4h)
        if available_15m is None or available_1h is None or available_4h is None:
            return None
        bars_15m = available_15m[-lookback_15m:]
        bars_1h = available_1h[-lookback_1h:]

        # Funding = EVIDENCE, never a block (2026-09-05 게이트 감사 — 2 렌즈 독립 지목, S1).
        # The ported legacy gate (:102-105) killed a SHORT whenever funding rose above
        # ``a6_max_funding_rate``, and WPN-1 kept that direction on the argument that a
        # flip is a measurement, not a code reading. That argument justified not FLIPPING
        # it; it never justified keeping it BLOCKING. What the gate did is not neutral:
        #   * a positive funding rate IS a crowded long side (longs pay shorts), i.e. the
        #     precise fuel a dead-cat breakdown short is built on — the gate switched the
        #     weapon off in the state its own thesis calls for, and
        #   * it paid this position to be held, so the block also declined the carry, and
        #   * only SHORT carried it (the LONG mirror never had a funding gate at all), an
        #     asymmetry with no premise behind it.
        # So it is DEMOTED rather than reversed: inventing the opposite block would be the
        # same unmeasured decision with the sign turned round (0-A), and 구조확정 5 forbids
        # blocking on a soft score in the first place. Blocking is now 0 on both sides; the
        # crowd read, the carry direction and the reference boundary are recorded in the
        # detection facts so realised R can be split by funding sign later — the data source
        # for that measurement is already wired
        # (``shadow_account_fills.allocated_funding_quote`` = realised funding cash per fill).
        funding = _gated_field_value(context, "funding_rate")
        # Boundary of the "crowded" read (was the block threshold; same number, now a label
        # cut, applied symmetrically to both signs).
        funding_crowded_rate = parameter(
            context, "a6_funding_crowded_rate", 0.0005, lower=0.0, upper=0.05
        )
        if funding > funding_crowded_rate:
            funding_crowd = "long_crowded"
        elif funding < -funding_crowded_rate:
            funding_crowd = "short_crowded"
        else:
            funding_crowd = "balanced"
        # Does the funding cash flow pay THIS side to hold? Positive funding = longs pay
        # shorts. A recorded fact, not a filter.
        funding_carry_favors_side = (
            funding > 0.0 if self.side is Side.SHORT else funding < 0.0
        )

        # 1h downtrend (legacy :121-124): last 1h close must not be above the 1h EMA20.
        closes_1h = tuple(bar.close for bar in bars_1h)
        ema20_1h = trend_ema(context, Timeframe.H1, ema_period_1h)
        if ema20_1h is None or not ema20_1h > 0:
            return abstain(context, "h1_ema_unavailable")
        if self.side is Side.SHORT and closes_1h[-1] > ema20_1h:
            return abstain(context, "h1_trend_against")
        if self.side is Side.LONG and closes_1h[-1] < ema20_1h:
            return abstain(context, "h1_trend_against")

        # 15m dead-cat rejection + breakdown (legacy :145-153). EMA20/RSI are
        # trigger-included (legacy parity); ATR is on the prior window (RF1).
        # The EMA is fed its own warm-up window, not the narrow analysis slice: ATR/RSI/
        # bounce/volume stay on the calibrated ``lookback_15m`` bars while the mean is
        # warmed over ``ema_lookback(period)``. Both windows end on the same trigger bar.
        ema20_15m = trend_ema(context, Timeframe.M15, ema_period_15m)
        if ema20_15m is None or not ema20_15m > 0:
            return abstain(context, "m15_ema_unavailable")
        prior_15m, trigger = bars_15m[:-1], bars_15m[-1]
        previous = prior_15m[-1]  # legacy bar[-2]
        atr = warmed_wilder_atr(available_15m[:-1], atr_period)
        if atr is None or atr <= 0:
            return abstain(context, "atr_unavailable")
        breaks_mean = (
            trigger.close < ema20_15m
            if self.side is Side.SHORT
            else trigger.close > ema20_15m
        )
        if not breaks_mean:
            return abstain(context, "no_mean_break")

        # WPN-1 — the declared premise, actually implemented. The legacy chain only asked
        # "is bar[-2] within 1.00% of the EMA20 (absolute distance)", which on 1500 closed
        # 15m bars x six core symbols admitted 96.4% of breakdown bars and, being an
        # abs(), did not care whether price was under the mean at all. The premise is a
        # dead-cat bounce that RISES INTO the mean FROM BELOW and is REJECTED there:
        #   (a) from below   — bar[-2] closes under the EMA20 (the variable name's meaning)
        #   (b) rejection    — its high reaches the mean (within a touch tolerance) yet the
        #                      close is back under it: a failed reclaim, not a drift-by
        #   (c) body bound   — the close is at most `pullback_tol_atr` ATR under the mean,
        #                      so a straight collapse is not read as a "rejection at the mean"
        #   (d) bounce leg   — a real rally leg into that high, measured against the recent
        #                      swing low, so "no bounce at all" can no longer pass
        # Combined the four admit 24.4% of breakdown bars in the same replay (vs 96.4%).
        near_ema_rejection = (
            (
                previous.close < ema20_15m
                and previous.high >= ema20_15m - ema_touch_atr * atr
                and (ema20_15m - previous.close) <= pullback_tol_atr * atr
            )
            if self.side is Side.SHORT
            else (
                previous.close > ema20_15m
                and previous.low <= ema20_15m + ema_touch_atr * atr
                and (previous.close - ema20_15m) <= pullback_tol_atr * atr
            )
        )
        if not near_ema_rejection:
            # census only (verdict above is unchanged): name the FIRST failing sub-condition of the
            # conjunction — approach side (no dial) / touch tolerance / body bound — with the margin
            # of the tolerance that bound, so the two ATR dials can be read apart.
            if self.side is Side.SHORT:
                approached = previous.close < ema20_15m
                touch_gap = ema20_15m - previous.high
                body_gap = ema20_15m - previous.close
            else:
                approached = previous.close > ema20_15m
                touch_gap = previous.low - ema20_15m
                body_gap = previous.close - ema20_15m
            if not approached:
                return abstain(context, "ema_not_approached_from_pullback_side")
            if touch_gap > ema_touch_atr * atr:
                return abstain(
                    context,
                    "ema_touch_beyond_tolerance",
                    margin=(ema_touch_atr * atr) / touch_gap if touch_gap > 0 else None,
                )
            return abstain(
                context,
                "rejection_body_beyond_tolerance",
                margin=(pullback_tol_atr * atr) / body_gap if body_gap > 0 else None,
            )
        # The leg low is taken from bars STRICTLY BEFORE ``previous`` (grok REFUTE 2026-07-27):
        # with ``previous`` inside its own window, a single wide-wicked bar's high-low range
        # could clear 1.0 ATR with no rally at all — "rejection-bar range" is not "a bounce".
        # Excluding it makes the predicate measure an actual up-leg from an earlier low INTO
        # the rejected high. Fewer than one earlier bar => no leg is provable => fail-closed.
        bounce_window = prior_15m[-bounce_lookback:-1]
        if not bounce_window:
            return abstain(context, "bounce_window_empty")
        pullback_extreme = (
            min(bar.low for bar in bounce_window)
            if self.side is Side.SHORT
            else max(bar.high for bar in bounce_window)
        )
        bounce_leg_atr = (
            (previous.high - pullback_extreme) / atr
            if self.side is Side.SHORT
            else (pullback_extreme - previous.low) / atr
        )
        if bounce_leg_atr < min_bounce_atr:
            # nothing bounced — there is no dead cat to reject
            # margin = measured / threshold (min-side guard): 1.0 = a leg exactly at the floor.
            return abstain(
                context,
                "bounce_leg_too_small",
                margin=bounce_leg_atr / min_bounce_atr if min_bounce_atr > 0 else None,
            )

        # RSI oversold floor (legacy :158-160): a too-oversold 15m is a bounce risk.
        rsi_value = warmed_wilder_rsi(
            tuple(bar.close for bar in available_15m), rsi_period
        )
        if rsi_value is None:
            return abstain(context, "rsi_unavailable")
        # Two-sided dial, one code: the ratio always runs toward the bound that was violated
        # (SHORT is blocked from below by the floor, LONG from above by the cap), so 1.0 stays
        # "exactly at the edge" on both sides.
        if self.side is Side.SHORT and rsi_value < rsi_short_min:
            return abstain(
                context,
                "rsi_too_extended",
                margin=rsi_value / rsi_short_min if rsi_short_min > 0 else None,
            )
        if self.side is Side.LONG and rsi_value > rsi_long_max:
            return abstain(
                context,
                "rsi_too_extended",
                margin=rsi_long_max / rsi_value if rsi_value > 0 else None,
            )

        # 4h alignment (legacy :162-171 was a clear-UPTREND *block*). WPN-1 promotes it to
        # a downtrend *requirement*: price under the 4h EMA20 AND EMA20 under EMA50.
        #
        # Note for the lead: the replacement written in the slice brief — "close < EMA20(4h)
        # OR EMA20 < EMA50" — is De Morgan-identical to the legacy block it was meant to
        # replace (NOT(a AND b) == (NOT a) OR (NOT b)), i.e. a no-op modulo strict/non-strict
        # equality. Measured: both forms admit exactly 2567/3079 breakdown bars. Only the
        # conjunction is an actual promotion, and it admits 1382/3079 (44.9%), so the AND is
        # what is implemented here.
        ema20_4h = trend_ema(context, Timeframe.H4, ema_fast_4h)
        ema50_4h = trend_ema(context, Timeframe.H4, ema_slow_4h)
        if ema20_4h is None or ema50_4h is None:
            return abstain(context, "h4_ema_unavailable")
        aligned_4h = (
            trigger.close < ema20_4h and ema20_4h < ema50_4h
            if self.side is Side.SHORT
            else trigger.close > ema20_4h and ema20_4h > ema50_4h
        )
        if not aligned_4h:
            # census only: the close-vs-EMA20 leg and the EMA20-vs-EMA50 order are different absences
            close_beyond = (
                trigger.close < ema20_4h if self.side is Side.SHORT else trigger.close > ema20_4h
            )
            return abstain(
                context,
                "h4_close_not_beyond_ema20" if not close_beyond else "h4_ema_order_against",
            )

        # Short setup quality (legacy :178-181): a low-volume dead-cat bounce OR a bearish
        # reversal candle. Doji/inside-bar are excluded evidence (the V3
        # directional_reversal_pattern organ is narrower than the legacy detector).
        #
        # WPN-1 reads the organ's FACT (``vol_pct``) instead of its verdict (``healthy``).
        # ``ShortBounceVolState.healthy`` is unconditionally True when the organ's own
        # ``bouncing`` test fails, and that test measures the TRIGGER close against the
        # 10-bar low — on a breakdown bar it is essentially never true. Measured on the
        # bars that clear this weapon's full new chain: ``bouncing`` was True in 0 of 353,
        # i.e. the volume half of this gate has been vacuously satisfied 100% of the time.
        # The bounce premise now lives above (bounce_leg_atr), so what is asked here is the
        # thing that made the legacy bounce "healthy": volume decayed into the bounce.
        # 판단창 = 되돌림(bounce)까지 — 마지막 원소인 트리거(breakdown) 봉을 제외한다
        # (codex T3 S2, 2026-08-04): 종전엔 breakdown 봉의 (통상 팽창한) 볼륨이 avg5 에
        # 섞여 "볼륨이 되돌림으로 감쇠했는가"라는 질문 자체가 오염됐다 — 같은 bounce 이력이라도
        # 그 뒤 breakdown 봉 볼륨만 바꾸면 판정이 뒤집혔다. 레거시는 bounce 봉 시점에 돌았고
        # V3 포트가 호출 시점만 breakdown 봉으로 옮기며 창을 안 옮긴 이식 결함.
        vol_state = short_bounce_vol_state(bars_15m[:-1], trigger.close)
        if vol_state is None:
            return abstain(context, "bounce_volume_unavailable")
        volume_decayed = vol_state.vol_pct <= -bounce_vol_decay_pct
        reversal_pattern = directional_reversal_pattern(bars_15m, self.side)
        if not volume_decayed and not reversal_pattern:
            # The pattern half carries no dial, so the margin measures the only relaxable one:
            # measured decay / required decay (min-side). Negative = volume EXPANDED into the
            # bounce, i.e. the opposite of the premise, and it bins under "<0.50" as it should.
            return abstain(
                context,
                "no_volume_decay_or_reversal",
                margin=(
                    -vol_state.vol_pct / bounce_vol_decay_pct
                    if bounce_vol_decay_pct > 0
                    else None
                ),
            )

        # Orderly-approach gate (legacy :187-193): block only a panic approach that
        # predicts *against* the short (breakout FOMO). This is a rarely-reachable
        # defensive belt, not a proven-dead path: a *support* panic is SHORT
        # thesis-aligned (thesis_aligned is True — never a block target here), and a
        # *resistance* panic (which needs RSI >= 70) coexists only empirically rarely
        # with this chain's dead-cat geometry (a trigger closing below the 15m EMA20).
        # The two are near-disjoint in practice, not provably impossible, so the gate
        # is kept as a live belt; the classification itself is proven at the organ level.
        approach = classify_approach_character(available_15m, self.side)
        if (
            approach is not None
            and approach.character == "panic"
            and approach.thesis_aligned is False
        ):
            return abstain(context, "panic_approach_against")

        broken_level = ema20_15m  # the rejected dead-cat resistance
        leg_band = (
            AnchorBand(trigger.close, (trigger.close + broken_level) / 2.0, broken_level)
            if self.side is Side.SHORT
            else AnchorBand(broken_level, (trigger.close + broken_level) / 2.0, trigger.close)
        )
        # ── Stop = the ATR buffer OR the structure, whichever is FARTHER ────────────
        # (a) the ATR buffer, re-anchored onto the broken level (EMA20) rather than the
        #     trigger close. Legacy entry is the trigger close (a market fill,
        #     breakdown_signal.py:250) so its stop sits 1.50*ATR above that fill; the V3
        #     entry is the broken-level retest-limit, so the same buffer is measured from
        #     the entry reference line to preserve the legacy "1.50*ATR from entry"
        #     invariant. It also keeps stop > entry.high for any ATR > 0, so a deep
        #     breakdown (depth_atr >= 1.50) is not silently rejected by the blueprint's
        #     ``a6_short_stop_invalid`` check.
        # (b) the STRUCTURE (2026-09-05 게이트 감사, S1): (a) alone is a pure distance and
        #     says nothing about WHERE this thesis dies. The thesis is "the dead-cat bounce
        #     was rejected at the mean", so what actually invalidates it is price taking
        #     back that bounce's extreme — ``previous.high`` for a short, the very bar the
        #     rejection premise is measured on, already computed here and already reported
        #     as ``prior_bar_high``, and until now ignored by the stop. A stop that sits
        #     inside the rejected bounce arms the position to be knocked out by a move that
        #     has not yet contradicted anything.
        #     ``a6_structure_stop_buffer_atr`` (0.25) is INHERITED, not invented: it is the
        #     same touch tolerance the rejection test applies to the same line
        #     (``a6_ema_touch_atr``), so a wick that merely grazes the bounce extreme does
        #     not read as a reclaim.
        # Combining by DISTANCE (max for short, min for long) means the legacy ATR buffer is
        # a FLOOR — no stop is ever moved closer to entry than it was — and the structure
        # only ever widens it. The two prices are both carried on the anchor band: the
        # near edge/mid is the structural line (04 turns the gap into the invalidation
        # noise buffer, i.e. the judgment line 08 watches BEFORE the hard boundary) and the
        # far edge is the hard boundary. Same PRIOR_STOP shape A5/RF3/RF4 already use.
        atr_stop = broken_level + (
            sl_mult * atr if self.side is Side.SHORT else -sl_mult * atr
        )
        structural_stop = previous.high + structure_stop_buffer_atr * atr
        if self.side is Side.LONG:
            structural_stop = previous.low - structure_stop_buffer_atr * atr
        stop_price = (
            max(atr_stop, structural_stop)
            if self.side is Side.SHORT
            else min(atr_stop, structural_stop)
        )
        # A LONG stop can be pushed under zero by a wide ATR on a low-priced instrument.
        # Fail closed here rather than letting AnchorBand raise inside the detector.
        if stop_price <= 0 or structural_stop <= 0:
            return abstain(context, "stop_nonpositive")
        stop_band = (
            AnchorBand(structural_stop, structural_stop, stop_price)
            if self.side is Side.SHORT
            else AnchorBand(stop_price, structural_stop, structural_stop)
        )
        breakout_depth_atr = abs(trigger.close - broken_level) / atr

        tf_seconds = int((trigger.close_time - trigger.open_time).total_seconds())
        expires_at = trigger.close_time + timedelta(seconds=tf_seconds * ttl_bars)
        if expires_at <= context.evaluated_at:
            # margin = TTL window / the trigger bar's age (max-side guard): 1.0 = the frame sits
            # exactly on the expiry, so it says how much ``a6_detection_ttl_bars`` would need.
            age_seconds = (context.evaluated_at - trigger.close_time).total_seconds()
            return abstain(
                context,
                "trigger_bar_expired",
                margin=(tf_seconds * ttl_bars) / age_seconds if age_seconds > 0 else None,
            )

        config = {
            "timeframe": Timeframe.M15.value,
            "lookback_15m": lookback_15m,
            "lookback_1h": lookback_1h,
            "lookback_4h": lookback_4h,
            "ema_period_15m": ema_period_15m,
            "ema_period_1h": ema_period_1h,
            "ema_fast_4h": ema_fast_4h,
            "ema_slow_4h": ema_slow_4h,
            "atr_period": atr_period,
            "rsi_period": rsi_period,
            "pullback_tolerance_atr": pullback_tol_atr,
            "ema_touch_atr": ema_touch_atr,
            "bounce_lookback_bars": bounce_lookback,
            "min_bounce_atr": min_bounce_atr,
            "bounce_vol_decay_pct": bounce_vol_decay_pct,
            "rsi_short_min": rsi_short_min,
            "rsi_long_max": rsi_long_max,
            # Renamed with the demotion (2026-09-05): this is the "crowded funding" label
            # boundary, no longer a maximum admissible funding rate. The name is part of
            # the anchor-identity fingerprint on purpose — detections produced under the
            # blocking gate must not share an identity with detections produced under the
            # evidence-only read.
            "funding_crowded_rate": funding_crowded_rate,
            "atr_sl_mult": sl_mult,
            "structure_stop_buffer_atr": structure_stop_buffer_atr,
            "ttl_bars": ttl_bars,
            "side": self.side.value,
        }
        fingerprint = _config_fingerprint(config)
        source_id = (
            f"{context.snapshot.symbol}:a6-{self.side.value}:"
            f"{trigger.close_time.isoformat()}:{fingerprint[:16]}"
        )
        leg_anchor = MicroAnchor(
            anchor_id=f"{source_id}:leg",
            kind=AnchorKind.IMPULSE_LEG,
            symbol=context.snapshot.symbol,
            role=LevelRole.NODE,
            band=leg_band,
            owner_strategy_id=_STRATEGY,
            frame_id=context.snapshot.frame_id,
            source=(
                "closed_15m_deadcat_breakdown_leg:trigger_close_to_ema20"
                if self.side is Side.SHORT
                else "closed_15m_pullback_breakout_leg:ema20_to_trigger_close"
            ),
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        stop_anchor = MicroAnchor(
            anchor_id=f"{source_id}:stop",
            kind=AnchorKind.PRIOR_STOP,
            symbol=context.snapshot.symbol,
            role=(LevelRole.RESISTANCE if self.side is Side.SHORT else LevelRole.SUPPORT),
            band=stop_band,
            source=(
                "breakdown_swing_stop:farther_of_broken_ema20_atr_mult="
                f"{sl_mult:.12g}_and_rejected_bounce_high_buffer="
                f"{structure_stop_buffer_atr:.12g}"
                if self.side is Side.SHORT
                else "breakout_swing_stop:farther_of_broken_ema20_atr_mult="
                f"{sl_mult:.12g}_and_rejected_pullback_low_buffer="
                f"{structure_stop_buffer_atr:.12g}"
            ),
            owner_strategy_id=_STRATEGY,
            frame_id=context.snapshot.frame_id,
            observed_at=trigger.open_time,
            confirmed_at=trigger.close_time,
            expires_at=expires_at,
        )
        facts = {
            "event": (
                "closed_15m_1h_downtrend_deadcat_breakdown"
                if self.side is Side.SHORT
                else "closed_15m_1h_uptrend_pullback_breakout"
            ),
            "prior_window_excludes_trigger": True,
            "timeframe": Timeframe.M15.value,
            "config_fingerprint": fingerprint,
            # Funding evidence (never a gate — see the demotion note above). Three reads:
            # the raw rate, which crowd it labels, and whether the carry pays this side.
            "funding_rate": funding,
            "funding_crowded_rate": funding_crowded_rate,
            "funding_crowd": funding_crowd,
            "funding_carry_favors_side": funding_carry_favors_side,
            "ema20_1h": ema20_1h,
            "ema20_15m": ema20_15m,
            "prior_bar_close": previous.close,
            "prior_bar_high": previous.high,
            # The LONG mirror's structural coordinate (the rejected pullback low), so both
            # sides report the extreme their stop is measured from.
            "prior_bar_low": previous.low,
            "pullback_proximity": abs(previous.close - ema20_15m) / ema20_15m,
            "pullback_proximity_atr": (ema20_15m - previous.close) / atr,
            "bounce_leg_atr": bounce_leg_atr,
            "pullback_extreme": pullback_extreme,
            "trigger_close": trigger.close,
            "rsi_15m": rsi_value,
            "ema20_4h": ema20_4h,
            "ema50_4h": ema50_4h,
            "atr_15m": atr,
            "break_depth_atr": breakout_depth_atr,
            # Both stop candidates, so which one bound is recoverable after the frame.
            "atr_stop": atr_stop,
            "structural_stop": structural_stop,
            "stop_price": stop_price,
            "stop_is_structural": stop_price == structural_stop,
            "bounce_vol_pct": vol_state.vol_pct,
            "setup_volume_decayed": volume_decayed,
            (
                "setup_bearish_pattern"
                if self.side is Side.SHORT
                else "setup_bullish_pattern"
            ): reversal_pattern,
            "approach_character": approach.character if approach is not None else "none",
            "trigger_close_time": trigger.close_time.isoformat(),
        }
        if self.side is Side.SHORT:
            # Persisted/report consumers still use the historical names.
            facts["bounce_low"] = pullback_extreme
            facts["breakdown_depth_atr"] = breakout_depth_atr
        else:
            facts["pullback_high"] = pullback_extreme
            facts["breakout_depth_atr"] = breakout_depth_atr
        return detection(
            context,
            detector_id=self.detector_id,
            side=self.side,
            group=self.evidence_group,
            # strength 형상(바닥 + 붕괴 깊이) 다이얼 — 하드코드 0.55/0.20 승격(N9/N10).
            strength=clamp01(
                parameter(context, "a6_strength_base", 0.55, lower=0.0, upper=1.0)
                + parameter(context, "a6_strength_span", 0.20, lower=0.0, upper=1.0)
                * min(breakout_depth_atr, 1.0)
            ),
            reliability=parameter(context, "a6_reliability", 0.60, lower=0.0, upper=1.0),
            facts=facts,
            reason=(
                "1h downtrend with a 15m dead-cat rejection of the EMA20 and a closed breakdown below it"
                if self.side is Side.SHORT
                else "1h uptrend with a 15m pullback rejection of the EMA20 and a closed breakout above it"
            ),
            anchor_id=None,
            micro_anchors=(leg_anchor, stop_anchor),
            invalidation_hint=(
                "a closed 15m bar recovers above the breakdown stop "
                "(the farther of the ATR buffer and the rejected bounce high)"
                if self.side is Side.SHORT
                else "a closed 15m bar loses the breakout stop "
                "(the farther of the ATR buffer and the rejected pullback low)"
            ),
            expires_at=expires_at,
        )


@dataclass(frozen=True)
class BreakdownShortStructureDetector(_DirectionalA6StructureDetector):
    """1h downtrend + 15m dead-cat rejection + closed breakdown."""

    side: ClassVar[Side] = Side.SHORT
    detector_id: str = "a6_breakdown_short_structure"


@dataclass(frozen=True)
class BreakoutLongStructureDetector(_DirectionalA6StructureDetector):
    """Price-reflected 1h uptrend + 15m pullback rejection + closed breakout."""

    side: ClassVar[Side] = Side.LONG
    detector_id: str = "a6_breakout_long_structure"


__all__ = ["BreakdownShortStructureDetector", "BreakoutLongStructureDetector"]
