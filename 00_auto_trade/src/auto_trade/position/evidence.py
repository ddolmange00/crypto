"""Pure soft-conviction evidence producer for the four in-scope groups (slice 42i-c).

This is the missing producer that feeds :func:`auto_trade.position.conviction.synthesize_conviction`.
Until this slice the manage tick injected a neutral conviction (``delta=0, n_groups=0``); the soft
42d alternate seam was therefore dormant. Here we read the *already-observed* coherent market facts
(the mark, the closed candles, the positioning fields, the VPVR level book) and emit one
``GroupEvidence`` per group, each a single thesis-oriented scalar in ``[-1, +1]`` (``+1`` supports
holding the position, ``-1`` against). The synthesizer owns the weighted blend, missingness
renormalization and freshness decay — this module owns only the per-group normalization math.

## Scope (plan.md MF2, 165 — six groups; this slice = four)

``momentum / structure / volume_flow / derivatives`` are produced here. ``liquidity`` and ``event``
are deliberately **out of scope** (liquidity needs a depth-freshness contract; event needs the O6
feed). They are simply absent from the returned mapping, so the synthesizer renormalizes over the
present groups only (a missing group never dilutes the blend toward zero — conviction.py doctrine).

## No intuited magic (0-A)

Every normalization anchor is either a V2-validated prior (``trade/manage/manage_conviction.py``,
reference only — never imported) or a documented external convention (Wilder ADX threshold, Hurst
persistence band, statistical 2-sigma). Each anchor cites its source at the constant. These are
forward-reweight/tuning targets (09 IC), not final constants — parity with the conviction weight
priors.

## Neutral on a bare frame (regression safety, latent-coupling guard §3-J)

Momentum needs an HTF trend (ADX/EMA/Hurst over many closed bars); structure needs confirmed swings
or a VPVR book (both candle-derived); volume_flow/derivatives need the positioning fields. A minimal
frame (one candle, mark-only) therefore yields **all four groups ``value=None`` -> a neutral
conviction** and the hard-fact judgment path is byte-unchanged. The invalidation-room refinement is
*not* a standalone structural signal — the binary invalidation breach is a HARD fact (classifier),
so room only refines an already-present candle/level structure reading (it never fires alone from
position geometry). This is what keeps a bare frame neutral while a real market frame is expressive.

## Side symmetry + no lookahead

Every group is an odd function of a side-mirrored input: reflecting the market around a center price
and flipping every positioning field around its neutral point, together with the SHORT side, returns
the identical group value (locked by tests). No wall-clock, disk or mutable state; the snapshot
fields are the coherent-watermark-gated reads (their lookahead is already bounded upstream) and the
candles are the closed (confirmed) bars the caller sliced — passing an unclosed bar would be a
lookahead-class error, so the caller owns that contract (documented at the call site).
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Mapping, Optional, Tuple

from auto_trade.structure.models import LevelBook, LevelBookQuality, LevelKind
from auto_trade.structure.query import (
    STRUCTURAL_MIN_TIMEFRAME,
    nearest_resistance,
    nearest_support,
)
from auto_trade.position.conviction import ConvictionGroup, GroupEvidence
from auto_trade.position.ports import ManageFrame
from auto_trade.market_data.capture import FUNDING_FIELD
from auto_trade.market_data.horizons import PER_BAR_CONVENTIONS, PIVOT_K
from auto_trade.market_data.indicators import (
    confirmed_swing_highs,
    confirmed_swing_lows,
    hurst_from_closes,
    wilder_adx_lookback,
    wilder_adx,
    wilder_lookback,
    wilder_atr,
)
from auto_trade.market_data.models import CandleBar, Timeframe
from auto_trade.market_data.quality import FieldQuality, Observed
from auto_trade.market_data.sources.binance_rest import CROWD_TOP_DIVERGENCE_Z_FIELD
from auto_trade.strategies.models import Side

# Canonical snapshot field keys (producer SSOT = observe/sources/binance_rest.py CORE_FIELD_NAMES;
# capture.py stores them verbatim under these names). ``FUNDING_FIELD`` and the divergence-z name
# are imported symbols; the two CORE ratios have no exported per-name constant, so they are declared
# here and drift-locked by a unit test asserting membership in CORE_FIELD_NAMES.
_TAKER_FIELD = "taker_buy_sell_ratio"
_LSR_FIELD = "long_short_ratio"

# Production manage runs on M3 irrespective of the selected weapon bundle.  Keep its
# closed-candle suffix and fetch floor outside the weapon roster so single-weapon replay
# cannot silently remove or resize the management evidence window.
#
# 계급 = **P**(봉단위 관례의 warm-up)이지 시간 지평이 아니다: 이 창의 길이는 "몇 시간을 볼까"가
# 아니라 "재귀 지표가 수렴하는 데 몇 봉이 필요한가"로 정해진다. 그래서 기간을 정책 등록부
# (``horizons.PER_BAR_CONVENTIONS``)에서 읽어 warm-up 규칙에 넣는다 — 값은 종전과 같은 140 이고,
# 사라진 것은 여기 적혀 있던 리터럴 14 뿐이다.
_MANAGE_ATR_PERIOD = PER_BAR_CONVENTIONS["atr"].bar_periods[0]
_MANAGE_ADX_PERIOD = PER_BAR_CONVENTIONS["adx"].bar_periods[0]
MANAGE_CANDLE_WINDOW_BARS = max(
    wilder_lookback(_MANAGE_ATR_PERIOD), wilder_adx_lookback(_MANAGE_ADX_PERIOD)
)

# Only VPVR high-volume nodes are "major" enough to anchor a structural read (parity with
# payoff.py::_MAJOR_ANCHOR_KINDS — thinner kinds are noise). POC was carried here as a "harmless
# forward hook", but a dead member that reads as live is exactly the drift class the B6 audit
# flagged (선언 vs 배치) — dropped 2026-07-28; rationale and the promotion procedure live at
# payoff.py::_MAJOR_ANCHOR_KINDS, and the consumer-set ⊆ surface-kinds contract is locked in
# tests/auto_trade/structure/test_architecture.py.
_MAJOR_ANCHOR_KINDS = frozenset({LevelKind.VPVR_HVN})


@dataclass(frozen=True)
class ManageEvidenceConfig:
    """Validated, replayable evidence tuning (LevelConfig/PayoffConfig pattern).

    Every default cites its source. All are forward-reweight/tuning targets (09 IC), NOT final
    constants — the same discipline as the conviction weight priors. A malformed config fails at
    construction so a bad dial can never silently distort a soft score.
    """

    # Timeframes: momentum trend strength is an HTF concept ("H1 ADX"); structural pivots for
    # position management are read on the same HTF so the two orthogonal axes share one horizon.
    momentum_timeframe: Timeframe = Timeframe.H1
    structure_timeframe: Timeframe = Timeframe.H1
    # Wilder standard periods — P 계급 관례이므로 정책 등록부에서 읽는다(값 14, 종전과 동일;
    # the ATR/ADX organ SSOT: observe/indicators.py; PayoffConfig also 14).
    adx_period: int = PER_BAR_CONVENTIONS["adx"].bar_periods[0]
    atr_period: int = PER_BAR_CONVENTIONS["atr"].bar_periods[0]
    # EMA slope pair — V2 conviction_from_candles(ema_fast=9, ema_slow=21) directional momentum.
    ema_fast: int = 9
    ema_slow: int = 21
    # Confirmed-swing half-window — 이제 **구조 TF 의 정책 k** 다(``horizons.PIVOT_K``). 이 설정의
    # 구조 축은 H1(``structure_timeframe`` 기본값)이고 R3 §3 은 1h/4h 에 k=4 를 준다: 구 값 2 는
    # 1m/3m 용 반폭이라 H1 에서는 지나치게 국소적인 봉을 피벗이라 불렀다. 관리 M3 봉을 읽는
    # payoff/adds 는 ``PIVOT_K[M3]`` = 2 로 종전과 같다(피벗 어휘는 여전히 한 정책에서 온다).
    swing_pivot_k: int = PIVOT_K[Timeframe.H1]
    # Directional-momentum tanh scale — V2 conviction_from_candles(mom_scale=0.5).
    momentum_scale: float = 0.5
    # Structure tanh scale — V2 conviction_from_candles(struct_scale=3.0): a ~3-ATR swing shift
    # saturates the structural read.
    struct_scale: float = 3.0
    # ADX trend threshold — Wilder's canonical "trending market" boundary (ADX >= 25 = strong trend);
    # scales momentum quality to [0, 1].
    adx_trend_ref: float = 25.0
    # Hurst persistence band — observe/indicators.py::hurst_exponent docstring (H=0.5 random walk,
    # H>0.55 persistent/trending): maps [0.5, 0.55] -> [0, 1] trend quality.
    hurst_random: float = 0.5
    hurst_trend: float = 0.55
    # Funding "extreme" anchor — V2 _FUND_EXTREME 0.003 (palette_factors funding normalization).
    funding_extreme: float = 0.003
    # Crowd/smart-money divergence z scale — 2-sigma = conventional statistical significance (~95%).
    divergence_z_scale: float = 2.0
    # Ratio log-normalization scale. A positioning ratio ``r`` is normalized as
    # ``tanh(log(r)/ratio_log_scale)`` so ``r`` and ``1/r`` are an odd pair (a 2x buy and a 2x sell
    # carry equal magnitude — the additive ``tanh(r-1)`` form was asymmetric). Default ``log(2)``
    # keeps ``r=2 -> tanh(1)=0.76``, i.e. byte-equivalent to the old additive anchor AT r=2.
    ratio_log_scale: float = math.log(2.0)
    # Positioning-field freshness half-life. The taker/LSR/divergence fields are 5-minute bucket
    # snapshots (binance_rest _DEFAULT_RATIO_PERIOD "5m" = 300s), matching the observe-layer regime
    # cache TTL (300s): a read one bucket old is half-weighted. Forward-tuning dial.
    field_half_life_sec: float = 300.0
    # Candle-group freshness half-life. A momentum/structure read is anchored on the last confirmed
    # bar's close; it should not carry full weight indefinitely if the tick outpaces bar closes.
    # Default = the evidence TF cadence (H1 = 3600s) x2 = a gentle decay that only bites when a read
    # is more than one bar-close stale (TF-proportional convention). Forward-tuning dial. The
    # closed-bar validation elsewhere is a *lookahead* guard; this decay is a separate staleness axis.
    candle_half_life_sec: float = 7200.0
    # Trend-quality prior when NEITHER ADX nor Hurst is computable (degraded/short-window path only;
    # in production the H1 window is ~268 bars so ADX always resolves). 0.5 = an uninformative
    # neutral prior (not a fail-open 1.0 that would trust a choppy tape at full weight).
    quality_floor: float = 0.5

    def __post_init__(self) -> None:
        if not isinstance(self.momentum_timeframe, Timeframe) or not isinstance(
            self.structure_timeframe, Timeframe
        ):
            raise ValueError("timeframes must be Timeframe members")
        for name in ("adx_period", "atr_period", "ema_fast", "ema_slow", "swing_pivot_k"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be an integer of at least one")
        if self.adx_period < 2 or self.atr_period < 2:
            raise ValueError("adx_period/atr_period must be at least two (organ contract)")
        if self.ema_fast >= self.ema_slow:
            raise ValueError("ema_fast must be below ema_slow")
        for name in (
            "momentum_scale",
            "struct_scale",
            "adx_trend_ref",
            "divergence_z_scale",
            "funding_extreme",
            "ratio_log_scale",
            "field_half_life_sec",
            "candle_half_life_sec",
        ):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be finite and positive")
        if (
            isinstance(self.quality_floor, bool)
            or not isinstance(self.quality_floor, (int, float))
            or not math.isfinite(self.quality_floor)
            or not 0 <= self.quality_floor <= 1
        ):
            raise ValueError("quality_floor must be in [0, 1]")
        for name in ("hurst_random", "hurst_trend"):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0 <= value <= 1
            ):
                raise ValueError(f"{name} must be in [0, 1]")
        if self.hurst_random >= self.hurst_trend:
            raise ValueError("hurst_random must be below hurst_trend")


# ---------------------------------------------------------------- pure helpers


def _tanh(x: float, scale: float) -> float:
    """Threshold-anchored smooth normalization to (-1, 1) (V2 tanh_norm: tanh(x/scale))."""
    return math.tanh(x / scale)


def _ratio_log_norm(ratio: float, log_scale: float) -> Optional[float]:
    """Log-symmetric ratio normalization to (-1, 1): ``tanh(log(ratio)/log_scale)``.

    Odd in ``log(ratio)`` so ``ratio`` and ``1/ratio`` map to equal-magnitude opposite values (a 2x
    buy and a 2x sell are symmetric — the additive ``tanh(ratio-1)`` form was not). ``None`` for a
    non-positive ratio (a degenerate payload the producer already grades INVALID upstream)."""
    if ratio <= 0:
        return None
    return math.tanh(math.log(ratio) / log_scale)


def _candle_age_sec(candles: Sequence[CandleBar], observed_at: datetime) -> Optional[float]:
    """Seconds from the last confirmed bar's close to the observation instant (>= 0), or ``None``
    when there is no bar. This is the staleness axis for a candle-derived group (distinct from the
    closed-bar lookahead guard): a read anchored on a bar that closed hours ago must decay."""
    if not candles:
        return None
    return max(0.0, (observed_at - candles[-1].close_time).total_seconds())


def _clip_unit(x: float) -> float:
    return -1.0 if x < -1.0 else 1.0 if x > 1.0 else x


def _clip01(x: float) -> float:
    return 0.0 if x < 0.0 else 1.0 if x > 1.0 else x


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def _ema_last(values: Sequence[float], span: float) -> float:
    """Full-series EMA ending at the last value (byte-identical to V2 _ema_last).

    Deliberately NOT the shared EMA organ (``observe/indicators.py::ema_series``, DC-4), and
    the divergence is recorded here rather than left to be "discovered" later (§3-J). Two
    numerical differences, either of which alone breaks byte-parity:

    1. Seed — this one starts at ``values[0]`` (so the earliest bar keeps a residual weight);
       the organ seeds on the simple mean of the first ``span`` values (Wilder-style init,
       the convention every weapon uses).
    2. Update form — ``ema += alpha * (value - ema)`` is algebraically equal to the organ's
       ``alpha * value + (1 - alpha) * ema`` but not equal in floating point.

    Swapping to the organ would therefore move the soft conviction score of every open
    position, which is a *measured* behaviour change (own slice, own before/after ledger
    comparison) — not something a shared-organ refactor may do silently. Until then this is
    the one intentional EMA dialect in the tree; ``span`` is also float-typed here (V2
    parity) whereas the organ contracts an integer period.
    """
    alpha = 2.0 / (span + 1.0)
    ema = values[0]
    for value in values:
        ema += alpha * (value - ema)
    return ema


def _side_sign(side: Side) -> float:
    return 1.0 if side is Side.LONG else -1.0


def _field_value_and_age(
    fields: Mapping[str, Observed[object]], name: str, observed_at: datetime
) -> Optional[Tuple[float, float]]:
    """(finite value, non-negative age_sec) for a VALID field, else ``None``.

    A STALE/MISSING field is absent by key (capture.py drops non-VALID uncontracted fields), so a
    plain ``.get`` miss and a non-VALID grade both map to ``None`` (the group excludes the
    component). ``age_sec`` = ``observed_at - event_time`` clamped at 0 (a tiny negative from the
    upstream future-skew tolerance is treated as fresh, never as corrupt freshness).
    """
    observed = fields.get(name)
    if observed is None:
        return None
    meta = observed.meta
    if meta.quality is not FieldQuality.VALID:
        return None
    value = observed.value
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    event_time = meta.event_time
    if event_time is None:
        return None
    age = (observed_at - event_time).total_seconds()
    if not math.isfinite(age):
        return None
    return float(value), max(0.0, age)


# ------------------------------------------------------------ group producers


def _momentum_evidence(
    candles: Sequence[CandleBar],
    observed_at: datetime,
    side_sign: float,
    config: ManageEvidenceConfig,
) -> GroupEvidence:
    """Thesis-direction momentum: EMA-slope direction (V2) scaled by trend quality (ADX + Hurst).

    ``d = tanh( sign·(ema_fast - ema_slow)/ATR / momentum_scale )`` is the directional core (V2
    conviction_from_candles). It is discounted by a ``[0, 1]`` trend-quality factor = mean of the
    present quality reads (ADX vs Wilder's 25 threshold, Hurst vs the 0.5/0.55 persistence band), so
    a strong direction in a choppy (low-ADX / random-walk) tape carries less conviction. When NEITHER
    quality read resolves (degraded/short window) the ``quality_floor`` prior applies rather than a
    fail-open 1.0. The evidence carries a real staleness age (from the last confirmed bar) with the
    candle half-life, so a stale HTF read decays. Abstains (``value=None``) when the volatility scale
    (ATR) or the EMA window is unavailable (an HTF trend cannot be read from a bare frame).
    """
    atr = wilder_atr(candles, config.atr_period)
    if atr is None:
        return GroupEvidence(value=None)
    closes = [candle.close for candle in candles]
    if len(closes) < config.ema_slow + 1:
        return GroupEvidence(value=None)
    slope = (_ema_last(closes, config.ema_fast) - _ema_last(closes, config.ema_slow)) / atr
    directional = _tanh(side_sign * slope, config.momentum_scale)

    quals: List[float] = []
    adx = wilder_adx(candles, config.adx_period)
    if adx is not None:
        quals.append(_clip01(adx / config.adx_trend_ref))
    # PRICE LEVELS -> LOG RETURNS (2026-08-10). This call passed ``closes`` straight in, which is the
    # category error ``indicators.py`` warns about at its own docstring and which ``conditions.py``
    # had already fixed: R/S on an integrated series saturates, so this read was ~1.0 for every
    # dynamic and the quality term below was pinned at exactly 1.0 in 300/300 draws — a dead constant
    # dressed as a measurement, silently fail-OPEN (it always claimed maximum trend quality).
    # ``hurst_from_closes`` owns the conversion and the lag policy so a fourth call site cannot
    # reintroduce it. The 0.5/0.55 band below only became meaningful with the same day's Anis-Lloyd
    # correction; before it the estimator's i.i.d. zero point was ~0.58, above the band's top.
    hurst = hurst_from_closes(closes)
    if hurst is not None:
        quals.append(
            _clip01((hurst - config.hurst_random) / (config.hurst_trend - config.hurst_random))
        )
    quality = _mean(quals) if quals else config.quality_floor
    return GroupEvidence(
        value=_clip_unit(directional * quality),
        age_sec=_candle_age_sec(candles, observed_at),
        half_life_sec=config.candle_half_life_sec,
    )


def _vpvr_signal(
    book: LevelBook, mark: float, side: Side, atr: Optional[float], struct_scale: float
) -> Optional[float]:
    """Mark's relation to the nearest MAJOR VPVR support/resistance, oriented to the thesis.

    Favorable structure = a support below (LONG) / a resistance above (SHORT); unfavorable = the
    opposite side. With both present the sign is the *relative proximity* (price sitting on the
    favorable level -> +, capped under the unfavorable one -> -), magnitude = mean base strength —
    this branch is already distance-aware and scale-free. A one-sided read (only a cushion OR only a
    cap) is half strength AND distance-decayed by ``tanh(struct_scale·ATR / distance)`` (reusing the
    struct ATR scale, no new constant) so a level one tick away and one tens-of-ATR away no longer
    read identically; without an ATR length scale a one-sided read abstains (no confident anchor).
    Abstains when the book is unusable or no major level brackets the mark.
    """
    if book.quality is LevelBookQuality.UNUSABLE:
        return None
    support = nearest_support(
        book, mark, kinds=_MAJOR_ANCHOR_KINDS, min_timeframe=STRUCTURAL_MIN_TIMEFRAME
    )
    resistance = nearest_resistance(
        book, mark, kinds=_MAJOR_ANCHOR_KINDS, min_timeframe=STRUCTURAL_MIN_TIMEFRAME
    )
    if side is Side.LONG:
        favorable, unfavorable = support, resistance
    else:
        favorable, unfavorable = resistance, support
    if favorable is None and unfavorable is None:
        return None
    if favorable is not None and unfavorable is not None:
        d_fav = abs(mark - favorable.mid) / mark
        d_unfav = abs(mark - unfavorable.mid) / mark
        total = d_fav + d_unfav
        if total <= 0:
            return None
        closer = (d_unfav - d_fav) / total
        strength = (favorable.base_strength + unfavorable.base_strength) / 2.0
        return _clip_unit(closer * strength)
    if atr is None:
        return None  # a one-sided read needs a length scale to weight distance — abstain otherwise
    level = favorable if favorable is not None else unfavorable
    distance = abs(mark - level.mid)
    decay = 1.0 if distance <= 0 else math.tanh(struct_scale * atr / distance)
    sign = 0.5 if favorable is not None else -0.5
    return _clip_unit(sign * level.base_strength * decay)


def _invalidation_room_signal(frame: ManageFrame, side: Side) -> Optional[float]:
    """Soft cushion to the structural invalidation, in the position's own risk (R) unit.

    ``room_fraction = (mark - invalidation)/(entry - invalidation)`` (LONG; mirror for SHORT) = 1.0
    at entry, >1 as the mark runs favorable, <1 as it retreats toward invalidation. ``tanh(room-1)``
    -> 0 at entry, + with room, - with proximity. Self-anchored (the R distance is the anchor, no
    external magic). This is a *refinement* of a present structural read (see the assembler), not a
    standalone signal: the binary invalidation breach is a HARD fact owned by the classifier.
    """
    invalidation = frame.position.invalidation_price
    if invalidation is None:
        return None
    entry = frame.position.entry_price
    mark = frame.mark_price
    if side is Side.LONG:
        denominator = entry - invalidation
        if denominator <= 0:
            return None
        room_fraction = (mark - invalidation) / denominator
    else:
        denominator = invalidation - entry
        if denominator <= 0:
            return None
        room_fraction = (invalidation - mark) / denominator
    return _tanh(room_fraction - 1.0, 1.0)


def _structure_evidence(
    frame: ManageFrame,
    candles: Sequence[CandleBar],
    observed_at: datetime,
    book: LevelBook,
    side: Side,
    config: ManageEvidenceConfig,
) -> GroupEvidence:
    """Market-structure health: confirmed swing trend (HL/LH) + VPVR relation, refined by room.

    LONG: a rising last-two confirmed swing lows (higher-low intact) is +, a lower-low is -; the
    VPVR read adds the mark's relation to major support/resistance. SHORT mirrors (lower-highs = +).
    The invalidation-room cushion is folded in ONLY when at least one candle/level structural
    component is already present, so a bare frame (no swings, no VPVR) yields ``value=None`` rather
    than a geometry-only score. Carries the candle staleness age (last confirmed bar) with the candle
    half-life, so a stale structural read decays.
    """
    components: List[float] = []
    atr = wilder_atr(candles, config.atr_period)
    if atr is not None:
        if side is Side.LONG:
            lows = confirmed_swing_lows(candles, config.swing_pivot_k)
            if len(lows) >= 2:
                components.append(
                    _tanh((lows[-1][1] - lows[-2][1]) / atr, config.struct_scale)
                )
        else:
            highs = confirmed_swing_highs(candles, config.swing_pivot_k)
            if len(highs) >= 2:
                components.append(
                    _tanh((highs[-2][1] - highs[-1][1]) / atr, config.struct_scale)
                )
    vpvr = _vpvr_signal(book, frame.mark_price, side, atr, config.struct_scale)
    if vpvr is not None:
        components.append(vpvr)
    if components:
        room = _invalidation_room_signal(frame, side)
        if room is not None:
            components.append(room)
    if not components:
        return GroupEvidence(value=None)
    return GroupEvidence(
        value=_clip_unit(_mean(components)),
        age_sec=_candle_age_sec(candles, observed_at),
        half_life_sec=config.candle_half_life_sec,
    )


def _volume_flow_evidence(
    fields: Mapping[str, Observed[object]],
    observed_at: datetime,
    side_sign: float,
    config: ManageEvidenceConfig,
) -> GroupEvidence:
    """Order-flow: taker buy/sell aggressor pressure + crowd-vs-smart-money divergence (contrarian).

    ``taker_buy_sell_ratio`` >1 = net taker buying (bullish) -> ``sign·tanh(log(taker)/log2)`` (V2
    anchor: taker=2 is byte-equivalent to the old ``tanh(taker-1)`` at r=2; log form makes 2x buy /
    2x sell symmetric). ``crowd_top_divergence_z`` >0 = crowd more long than smart money (euphoria)
    -> a contrarian bearish read -> ``-sign·tanh(z/2σ)``. Group age = max component age
    (conservative); half-life = the 5m positioning cadence. Abstains when no flow field is present.

    Mixed polarity (42i-d note): taker (trend-following) and divergence (contrarian) can partially
    self-cancel in a strong-direction tape with an over-crowded crowd — a deliberate modelling
    choice here (both are genuine orthogonal flow reads). Whether they warrant separate groups is a
    42i-d group-classification decision (a conviction.py weight-scheme change, out of this slice).
    """
    components: List[float] = []
    ages: List[float] = []
    taker = _field_value_and_age(fields, _TAKER_FIELD, observed_at)
    if taker is not None:
        value, age = taker
        norm = _ratio_log_norm(value, config.ratio_log_scale)
        if norm is not None:
            components.append(_clip_unit(side_sign * norm))
            ages.append(age)
    divergence = _field_value_and_age(fields, CROWD_TOP_DIVERGENCE_Z_FIELD, observed_at)
    if divergence is not None:
        value, age = divergence
        components.append(_clip_unit(-side_sign * _tanh(value, config.divergence_z_scale)))
        ages.append(age)
    if not components:
        return GroupEvidence(value=None)
    return GroupEvidence(
        value=_clip_unit(_mean(components)),
        age_sec=max(ages),
        half_life_sec=config.field_half_life_sec,
    )


def _derivatives_evidence(
    fields: Mapping[str, Observed[object]],
    observed_at: datetime,
    side_sign: float,
    config: ManageEvidenceConfig,
) -> GroupEvidence:
    """Derivatives positioning (crowd-contrarian): funding + long/short account ratio extremes.

    Extreme funding / crowd positioning is an over-crowding / mean-reversion warning (established
    crypto microstructure): funding opposite the thesis side is favorable, funding *with* an
    over-crowded thesis side is a squeeze risk. ``funding_rate`` -> ``-sign·tanh(f/0.003)`` (V2
    _FUND_EXTREME); ``long_short_ratio`` (retail crowd, 1.0 neutral) -> ``-sign·tanh(log(lsr)/log2)``
    (log-symmetric so a 2x-long and 2x-short crowd are symmetric). Open interest carries no change
    axis in a single snapshot, so that component is excluded (no series -> no estimate). The
    contrarian SIGN is a forward-IC tuning assumption (V2 palette_factors deferred it), consistent
    with the weight priors being forward-reweight targets. Abstains when no derivatives field is
    present.
    """
    components: List[float] = []
    ages: List[float] = []
    funding = _field_value_and_age(fields, FUNDING_FIELD, observed_at)
    if funding is not None:
        value, age = funding
        components.append(_clip_unit(-side_sign * _tanh(value, config.funding_extreme)))
        ages.append(age)
    lsr = _field_value_and_age(fields, _LSR_FIELD, observed_at)
    if lsr is not None:
        value, age = lsr
        norm = _ratio_log_norm(value, config.ratio_log_scale)
        if norm is not None:
            components.append(_clip_unit(-side_sign * norm))
            ages.append(age)
    if not components:
        return GroupEvidence(value=None)
    return GroupEvidence(
        value=_clip_unit(_mean(components)),
        age_sec=max(ages),
        half_life_sec=config.field_half_life_sec,
    )


def build_group_evidence(
    frame: ManageFrame,
    snapshot_fields: Mapping[str, Observed[object]],
    candles_by_tf: Mapping[Timeframe, Sequence[CandleBar]],
    level_book: LevelBook,
    config: ManageEvidenceConfig,
) -> Mapping[ConvictionGroup, GroupEvidence]:
    """Assemble the four in-scope soft groups for one position on one coherent tick (pure, no I/O).

    ``side`` is read from ``frame.position.side`` (single SSOT) rather than passed separately, so a
    caller cannot desynchronize the thesis side from the frame's position. Each group is emitted
    (possibly ``value=None`` when its inputs are absent); ``liquidity`` / ``event`` are out of scope
    and simply omitted, so :func:`synthesize_conviction` renormalizes over the present groups only.
    """
    if not isinstance(frame, ManageFrame):
        raise ValueError("frame must be a ManageFrame")
    if not isinstance(level_book, LevelBook):
        raise ValueError("level_book must be a LevelBook")
    if not isinstance(config, ManageEvidenceConfig):
        raise ValueError("config must be a ManageEvidenceConfig")
    side = frame.position.side
    sign = _side_sign(side)
    observed_at = frame.observed_at
    momentum_candles = candles_by_tf.get(config.momentum_timeframe, ())
    structure_candles = candles_by_tf.get(config.structure_timeframe, ())

    evidence: Dict[ConvictionGroup, GroupEvidence] = {
        ConvictionGroup.MOMENTUM: _momentum_evidence(
            momentum_candles, observed_at, sign, config
        ),
        ConvictionGroup.STRUCTURE: _structure_evidence(
            frame, structure_candles, observed_at, level_book, side, config
        ),
        ConvictionGroup.VOLUME_FLOW: _volume_flow_evidence(
            snapshot_fields, observed_at, sign, config
        ),
        ConvictionGroup.DERIVATIVES: _derivatives_evidence(
            snapshot_fields, observed_at, sign, config
        ),
    }
    return evidence


__all__ = [
    "MANAGE_CANDLE_WINDOW_BARS",
    "ManageEvidenceConfig",
    "build_group_evidence",
]
