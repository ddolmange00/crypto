"""Manifest for the active A6_breakdown_short_swing weapon (first H4 requirement).

``candle_requirements`` declares the H4 timeframe for the first time in the
arsenal: the 4h alignment gate (legacy breakdown_signal.py:162-171, promoted from a
clear-uptrend block to a downtrend requirement by WPN-1) needs a 4h EMA20/EMA50, so
this weapon owns the H4 contract. The 4h producer is not yet
wired in Observe — that supply is deferred to Stage 3 (mirroring the M5 pattern in
BM3). Until it is wired, the requirement gate emits ``required_candles_insufficient:4h``
and the detector fails closed; there is deliberately no silent fallback.

Inherited thresholds are the *live* YAML cells (config/profiles/tier_thresholds.yaml),
not the engine fallback constants (breakdown_signal.py:43-46), which are a dead
resolver-failure path the slice brief forbids porting. WPN-1 (2026-07-27) additionally
replaces the price-fraction dials with ATR-normalised ones — a live cell records what
legacy did, it does not justify keeping a threshold that filters nothing.
"""

from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.indicators import wilder_lookback
from auto_trade.market_data.models import TREND_FACT_VERSION, MarketRegime, Timeframe
from auto_trade.market_data.source_fields import SOURCE_NAME
from auto_trade.strategies.manifest import WeaponManifest
from auto_trade.strategies.models import EvidenceGroup, Side
from auto_trade.strategies.primitives import ema_lookback
from auto_trade.strategies.spec import (
    CandleRequirement,
    DerivedOrgan,
    EvidenceRole,
    EvidenceStatus,
    ExecutionProfile,
    FamilyId,
    FieldValueKind,
    GapPolicy,
    OrganRequirement,
    StrategyFamily,
    StrategyFieldRequirement,
    StrategySpec,
    StrategyState,
)

from .blueprint import BreakdownShortSwingBlueprint
from .detectors import (
    A6_BOUNCE_LOOKBACK_BARS_DEFAULT,
    A6_DETECTION_TTL_BARS_DEFAULT,
    A6_LOOKBACK_BARS_15M_DEFAULT,
    A6_LOOKBACK_BARS_15M_SECONDS,
    BreakdownShortStructureDetector,
    BreakoutLongStructureDetector,
)
from .evaluators import INVALIDATION_EVALUATORS, TRIGGER_EVALUATORS


# EMA periods, and the bar counts they oblige. ``ema`` computes over exactly
# ``ema_lookback(period)`` observations (3x warm-up truncation, strategy/primitives.py) and
# raises below that, so the declared windows are derived from the helper — never a literal
# multiple. The 15m lookback stays the calibrated ATR/RSI/bounce window (50) and its EMA is
# fed the wider warm-up series inside the detector, so only the M15 *requirement* is lifted;
# the 1h/4h slices feed nothing but their EMAs, so their lookbacks carry the warm-up window.
_EMA_PERIOD_15M = 20
_EMA_PERIOD_1H = 20
_EMA_FAST_4H = 20
_EMA_SLOW_4H = 50
# U9-c: 1h/4h 창의 **floor** 도 시간 선언이다(값 불변 — 50봉 @H1 = 50h, 50봉 @H4 = 200h).
# 두 창의 실효값은 EMA warm-up(P 계급)이 이기지만, 그렇다고 floor 를 봉 리터럴로 두면 TF 가
# 바뀔 때 그 floor 가 뜻하는 시간이 조용히 달라진다 — 지는 쪽도 단위를 갖는다.
_LOOKBACK_1H_FLOOR_SECONDS = 50 * 60 * 60
_LOOKBACK_4H_FLOOR_SECONDS = 200 * 60 * 60
_LOOKBACK_1H = max(
    bars_in(_LOOKBACK_1H_FLOOR_SECONDS, Timeframe.H1), ema_lookback(_EMA_PERIOD_1H)
)
_LOOKBACK_4H = max(
    bars_in(_LOOKBACK_4H_FLOOR_SECONDS, Timeframe.H4), ema_lookback(_EMA_SLOW_4H)
)

SPEC = StrategySpec(
    strategy_id="A6_breakdown_short_swing",
    family_id=FamilyId.TREND_RESUME,
    variant_id="EMA_REJECTION_RESUME",
    evidence_role=EvidenceRole.EXECUTABLE,
    execution_profile=ExecutionProfile.SWING,
    location_type="EMA20",
    trigger_type="REJECTION_BREAK",
    legacy_strategy_id="A6_breakdown_short_swing",
    label="Direction-symmetric EMA pullback rejection and continuation",
    family=StrategyFamily.TREND_CONTINUATION_EXPANSION,
    variant="breakdown_short_structure",
    mechanism=(
        "1h 추세 방향으로 15m EMA 가 거부된 뒤의 종가 이탈은 그 추세의 재개다(부호대칭이라 롱·숏 같은 커널)."
    ),
    evidence_status=EvidenceStatus.OPERATIONAL,
    style="swing",
    detector_ids=("a6_breakdown_short_structure", "a6_breakout_long_structure"),
    blueprint_id="A6_BREAKDOWN_SHORT_SWING_V1",
    required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
    state=StrategyState.ACTIVE,
    supported_sides=frozenset({Side.LONG, Side.SHORT}),
    allowed_regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
    field_requirements=(
        StrategyFieldRequirement(
            name="funding_rate",
            allowed_sources=frozenset({SOURCE_NAME}),
            max_event_age_seconds=180.0,
            max_receive_age_seconds=180.0,
            value_kind=FieldValueKind.NUMBER,
        ),
    ),
    candle_requirements=(
        # Legacy minimum bars, lifted to the EMA warm-up window where it binds;
        # freshness = one closed bar of each timeframe.
        CandleRequirement(
            Timeframe.M15,
            # The 15m EMA20 warm-up (60) exceeds the 50-bar analysis lookback, so the
            # requirement — not the lookback parameter — carries it.
            max(ema_lookback(_EMA_PERIOD_15M), wilder_lookback(14) + 1),
            900.0,
            GapPolicy.REJECT,
            lookback_parameter="a6_lookback_bars_15m",
            lookback_seconds=A6_LOOKBACK_BARS_15M_SECONDS,
            indicator_period_parameters=("a6_atr_period", "a6_rsi_period"),
            trigger_excluded_indicator_parameters=("a6_atr_period",),
        ),
        CandleRequirement(
            Timeframe.H1,
            _LOOKBACK_1H,
            3600.0,
            GapPolicy.REJECT,
            lookback_parameter="a6_lookback_bars_1h",
        ),
        # First H4 declaration in the arsenal — needed for the 4h EMA20/50 gate, whose
        # slow EMA50 obliges 150 closed 4h bars. Supply is auto-derived from
        # candle_requirements (see module docstring); short windows fail closed.
        CandleRequirement(
            Timeframe.H4,
            _LOOKBACK_4H,
            14400.0,
            GapPolicy.REJECT,
            lookback_parameter="a6_lookback_bars_4h",
        ),
    ),
    organ_requirements=(
        OrganRequirement(
            DerivedOrgan.TREND,
            Timeframe.M15,
            frozenset(),
            TREND_FACT_VERSION,
            ema_period_parameters=("a6_ema_period_15m",),
        ),
        OrganRequirement(
            DerivedOrgan.TREND,
            Timeframe.H1,
            frozenset(),
            TREND_FACT_VERSION,
            ema_period_parameters=("a6_ema_period_1h",),
        ),
        OrganRequirement(
            DerivedOrgan.TREND,
            Timeframe.H4,
            frozenset(),
            TREND_FACT_VERSION,
            ema_period_parameters=("a6_ema_fast_4h", "a6_ema_slow_4h"),
        ),
    ),
    parameters={
        # Was ``a6_max_funding_rate`` (breakdown_signal.py:88, "current" mode) — a SHORT
        # block above this rate. 2026-09-05 게이트 감사 demoted it to evidence: the block
        # fired in exactly the crowd state the short thesis wants (positive funding = a
        # crowded long side, which also pays the short to hold) and existed on one side
        # only. Same number, new job — it is now the boundary of the "crowded" LABEL that
        # goes into the detection facts, applied symmetrically to both signs, and it
        # blocks nothing. The sign question is still open and still belongs to a
        # measurement (split realised R by funding sign using
        # shadow_account_fills.allocated_funding_quote), which the evidence facts now feed.
        "a6_funding_crowded_rate": 0.0005,
        "a6_ema_period_15m": float(_EMA_PERIOD_15M),  # :146 ema_series(closes_15m, 20)
        "a6_ema_period_1h": float(_EMA_PERIOD_1H),  # :121 ema_series(closes_1h, 20)
        # :165-166 ema20_4h/ema50_4h. WPN-1 turns the legacy strong-uptrend BLOCK into a
        # downtrend REQUIREMENT (close < EMA20 AND EMA20 < EMA50) — 44.9% vs 83.4%.
        "a6_ema_fast_4h": float(_EMA_FAST_4H),
        "a6_ema_slow_4h": float(_EMA_SLOW_4H),
        "a6_atr_period": 14.0,  # :224 wilder_atr(..., 14)
        "a6_rsi_period": 14.0,  # :158 calc_rsi(closes_15m, 14)
        # ── WPN-1 (2026-07-27) dead-cat premise dials ──────────────────────────────────
        # Evidence: 1500 closed 15m bars x the six core symbols, replayed against this
        # weapon's own chain (breakdown bar + 1h downtrend, 3079 bars). The legacy live
        # cell (tier_thresholds.yaml:57 btc.scalp.neutral.ema_pullback_pct = 1.00%,
        # breakdown_signal.py:126-139) admitted 96.4% of them — a fixed 1% of price is
        # 2~4x a 15m ATR14, so it selected nothing. Replacements, with the share of
        # breakdown bars each admits on its own:
        #   pullback_tolerance_atr 1.0  the rejection body may sit at most one ATR under
        #                               the mean; a straight collapse is not a rejection.
        #   ema_touch_atr          0.25 the bounce high must actually reach the mean.
        #                               0.1~0.5 is the arsenal's touch-tolerance band
        #                               (L3 trendline_touch_tolerance_atr = 0.1,
        #                               C1 pattern_neckline_tolerance_atr = 0.05); the
        #                               EMA20 is a softer line than a fitted trendline,
        #                               so the looser end of that band is used (31.4%).
        #   bounce_lookback_bars   10   the swing-low window the bounce is measured from —
        #                               the same 10 bars the volume organ already calls the
        #                               "recent" window (_SHORT_BOUNCE_RECENT_WINDOW).
        #   min_bounce_atr         1.0  a rally of at least one ATR into that high; this is
        #                               an EXISTENCE bar, not a size filter (84.7% alone,
        #                               median observed leg 1.55 ATR).
        # Together the four admit 24.4%, and with the 4h downtrend requirement 11.5%.
        "a6_pullback_tolerance_atr": 1.0,
        "a6_ema_touch_atr": 0.25,
        "a6_bounce_lookback_bars": float(A6_BOUNCE_LOOKBACK_BARS_DEFAULT),
        "a6_min_bounce_atr": 1.0,
        # Magnitude of the legacy healthy-bounce volume decay (reversal_candle.py:213
        # vol_pct <= -10%), expressed as a positive dial because the detector compares
        # against its negation. Passes 61.5% of the bars clearing the new chain, so it
        # remains a live discriminator rather than the vacuous verdict it replaced.
        "a6_bounce_vol_decay_pct": 10.0,
        # tier_thresholds.yaml:56 btc.scalp.neutral.rsi_short[0] = 30 (live cell).
        "a6_rsi_short_min": 30.0,
        # LONG mirror: overbought breakout exhaustion ceiling. (Funding is advisory-only on
        # BOTH sides since 2026-09-05 — the asymmetry that made this note necessary is gone.)
        "a6_rsi_long_max": 70.0,
        # tier_thresholds.yaml:59,105 btc.{scalp,swing}.neutral.atr_sl_mult = 1.50 (both
        # neutral cells; only the "off" regime is 1.80). The slice brief cited "1.80",
        # but that value is the engine fallback _DEFAULT_ATR_SL_MULT_SWING (:45), whose
        # own comment mislabels it as btc.swing.neutral; porting the fallback is what the
        # brief's doctrine forbids, so the live neutral cell (1.50) is used. Flagged to
        # the lead for confirmation.
        "a6_atr_sl_mult": 1.50,
        # Buffer past the rejected dead-cat extreme before that extreme counts as reclaimed
        # (2026-09-05 게이트 감사 — the stop is now the farther of this structural line and
        # the ATR buffer above). NOT a new invented magnitude: it is the same touch
        # tolerance the rejection premise already applies to the same geometry
        # (``a6_ema_touch_atr`` = 0.25, whose evidence is the replay note above), so a wick
        # that merely grazes the bounce extreme does not read as a reclaim.
        "a6_structure_stop_buffer_atr": 0.25,
        # 15m = the calibrated ATR/RSI/bounce analysis window (unchanged by the EMA
        # warm-up contract); 1h/4h = the warm-up windows their EMAs oblige.
        "a6_lookback_bars_15m": float(A6_LOOKBACK_BARS_15M_DEFAULT),
        "a6_lookback_bars_1h": float(_LOOKBACK_1H),
        "a6_lookback_bars_4h": float(_LOOKBACK_4H),
        "a6_detection_ttl_bars": float(A6_DETECTION_TTL_BARS_DEFAULT),  # 5 * 900s = 4500s swing patience (C1/C2 mirror)
        "a6_reliability": 0.60,  # C2 bear-family mirror (pattern_reliability 0.60)
        # 검출 strength 형상 — detectors.py 하드코드 0.55/0.20 승격(N9/N10, 2026-08-16).
        "a6_strength_base": 0.55,
        "a6_strength_span": 0.20,
        "max_frame_age_seconds": 900.0,  # A5/C1/C2 swing frame dial
    },
)

WEAPON = WeaponManifest(
    strategy_id=SPEC.strategy_id,
    spec=SPEC,
    detectors=(BreakdownShortStructureDetector(), BreakoutLongStructureDetector()),
    blueprint=BreakdownShortSwingBlueprint(),
    trigger_evaluators=TRIGGER_EVALUATORS,
    invalidation_evaluators=INVALIDATION_EVALUATORS,
)


__all__ = ["WEAPON"]
