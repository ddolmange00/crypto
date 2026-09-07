"""Immutable leaf models for normalized market facts."""

from __future__ import annotations

import math
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from types import MappingProxyType
from typing import Iterable, Mapping, Optional, Tuple

from auto_trade.observe.health import (
    FUTURE_SKEW_TOLERANCE_SECONDS,
    DataHealth,
    DataHealthState,
)
from auto_trade.observe.quality import Observed, ReceptionStatus
from auto_trade.observe.source_fields import validate_source_identity

TREND_FACT_VERSION = "trend_fixed_suffix_v2"
BAR_FLOW_FACT_VERSION = "bar_flow_prior_baseline_v1"
RANGE_VOL_FACT_VERSION = "range_vol_prior_baseline_v1"
DERIVED_FACT_CUTOFF_LATEST = "include_latest_closed"


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _finite_non_negative(value: float, name: str) -> None:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative")


class Timeframe(str, Enum):
    M1 = "1m"
    M3 = "3m"
    M5 = "5m"
    M15 = "15m"
    M30 = "30m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"
    W1 = "1w"
    MO1 = "1M"


_TIMEFRAME_SECONDS = {
    Timeframe.M1: 60,
    Timeframe.M3: 180,
    Timeframe.M5: 300,
    Timeframe.M15: 900,
    Timeframe.M30: 1800,
    Timeframe.H1: 3600,
    Timeframe.H4: 14400,
    Timeframe.D1: 86400,
    Timeframe.W1: 604800,
}


def timeframe_seconds(timeframe: Timeframe) -> int:
    """Cadence length of a closed bar, in seconds (SSOT for close_time derivation).

    Shares the ``_TIMEFRAME_SECONDS`` map that ``candle_cadence_errors`` grades
    against, so a converter that stamps ``close_time = open_time + interval`` and the
    cadence validator can never disagree. Timeframes without a fixed cadence length
    (e.g. calendar month ``MO1``) raise — a fixed close_time cannot be derived, so
    fail closed rather than guess.
    """
    seconds = _TIMEFRAME_SECONDS.get(timeframe)
    if seconds is None:
        raise ValueError(f"timeframe has no fixed cadence length: {timeframe.value}")
    return seconds


class MarketRegime(str, Enum):
    TREND = "trend"
    RANGE = "range"
    TRANSITION = "transition"
    UNKNOWN = "unknown"


class MarketOverlay(str, Enum):
    VOL_SHOCK = "vol_shock"
    LIQUIDITY_DROUGHT = "liquidity_drought"
    LIQUIDATION_CASCADE = "liquidation_cascade"
    DERIVATIVE_DISLOCATION = "derivative_dislocation"
    CONTAGION = "contagion"
    EVENT_WINDOW = "event_window"
    DATA_DEGRADED = "data_degraded"
    EXCHANGE_DEGRADED = "exchange_degraded"


# ── Overlay gating policy SSOT (대표님 2026-07-21: "섀도우 모드고 보수적으로 갈 필요가 없다") ──
#
# An overlay listed here is DEMOTED from "gate" to "record": it is still detected, still carried on
# the snapshot, and still stamped onto every scenario it was active for
# (``ScenarioCandidate.market_overlays``) — but it can no longer make a detector abstain (03) or a
# materialization DEFER (04).
#
# Why VOL_SHOCK. observe/conditions.py:101-103 derives it as a ROLLING PERCENTILE of ATR%/price over
# the trailing ``_VOL_LOOKBACK`` (=100) bars — a purely RELATIVE rank with no absolute volatility
# anchor, so a fixed fraction of all bars is "shock" by construction (measured duty cycle 20~24%,
# with 4 of 6 symbols sitting near the MEDIAN of their own 986-bar distribution while flagged). Its
# V2 ancestor (``trade/observe/analysis/vol_state.py``, purged in 5dbc104) fed the same thresholds
# into SL/TP geometry MULTIPLIERS — a soft dial. V3 repurposed them as a BINARY veto, which is what
# turned a median-volatility bar into a scenario blackout: ``defer:market_state_unsupported`` was
# the sole reason scenarios stopped accumulating, and the net-R needed to decide which weapon is
# actually unprofitable under VOL_SHOCK cannot be collected while VOL_SHOCK blocks collection. This
# demotion breaks that circular dependency; the recorded stamp is what makes the answer derivable.
#
# Why EVENT_WINDOW (P2-O6, 2026-07-26). The scheduled-macro window (FOMC/CPI/NFP) became a REAL
# published fact in this slice (``observe/event_window.py``), and the doctrine for it — settled
# 2026-07-15 and encoded in ``risk/event_window_policy.py`` — is "발표 당일에만, 차단이 아니라
# 사이즈 축소": it is a SIZE dial (×0.5 on the notional policy), never an entry veto. Every weapon
# blanket-declares EVENT_WINDOW in its blocked set (a declaration written while the overlay could
# never fire), so activating the fact WITHOUT this demotion would silence the whole arsenal for
# ~4-7 hours around each release — turning a size dial into a blackout, which is exactly the
# VOL_SHOCK mistake above. Demoted = the window is recorded on the snapshot and the scenario and
# priced by 06 sizing, while the firing surface is unchanged.
#
# NOT demoted: DERIVATIVE_DISLOCATION (an ABSOLUTE |funding| >= 0.003 threshold — a real, rare,
# unambiguous state) and the remaining unimplemented overlays
# (``conditions._UNIMPLEMENTED_OVERLAYS``), which stay fail-closed for whenever their feeds get built.
#
# REVERSAL POINT: this frozenset is the single switch. Emptying it restores the pre-2026-07-21
# blocking behaviour at BOTH layers at once (no env toggle — 방식 개편은 코드 상수 SSOT로).
OBSERVE_ONLY_OVERLAYS: frozenset["MarketOverlay"] = frozenset(
    {MarketOverlay.VOL_SHOCK, MarketOverlay.EVENT_WINDOW}
)


def gating_overlays(
    active: Iterable["MarketOverlay"],
    blocked: Iterable["MarketOverlay"],
) -> frozenset["MarketOverlay"]:
    """The active overlays that actually gate a decision, after the observe-only demotion.

    Single funnel for every overlay veto in the system (03 detectors, 04 materializer, C-family
    common gates). Routing all of them through one function is what makes ``OBSERVE_ONLY_OVERLAYS``
    a true SSOT: a demotion cannot be honoured at one layer and silently ignored at another, which
    is exactly the drift that made blueprint-level ``allowed_overlays`` declarations a no-op for the
    weapons whose detector had already abstained.

    There is deliberately NO per-caller opt-out parameter: a demotion-override channel with zero
    declared consumers would be a new BLOCKING capability nobody asked for (P2-O6 review, 2026-07-26).
    If a weapon ever needs to stand down inside a demoted overlay rather than merely size smaller,
    that is its own designed slice — contract and evidence first, then the mechanism.
    """
    return (frozenset(active) & frozenset(blocked)) - OBSERVE_ONLY_OVERLAYS


@dataclass(frozen=True)
class MarketConditionSet:
    primary_regime: MarketRegime
    overlays: frozenset[MarketOverlay]
    evidence: Tuple[str, ...]
    entered_at: datetime
    revision: int

    def __post_init__(self) -> None:
        _aware(self.entered_at, "entered_at")
        if self.revision < 0:
            raise ValueError("condition revision must be non-negative")
        if any(not item.strip() for item in self.evidence):
            raise ValueError("condition evidence must be non-empty strings")


@dataclass(frozen=True)
class CandleBar:
    open_time: datetime
    close_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    # ── Additive per-bar order-flow block (optional, default absent) ───────────
    # The same Binance USD-M kline response that carries OHLCV already carries these
    # four aggregates (wire indices 7..10), so they cost zero extra requests. They are
    # additive and default ``None`` — every pre-existing six-field construction stays
    # valid, and ``None`` means "the source did not carry it", never 0.0 (a 0.0 taker
    # buy volume is a real, fully sell-side bar and must stay distinguishable from an
    # unknown one). Derived reads (taker delta / CVD / average trade size) live in
    # ``observe/indicators.py``; this model owns only the value invariants.
    quote_volume: Optional[float] = None
    trade_count: Optional[int] = None
    taker_buy_volume: Optional[float] = None
    taker_buy_quote_volume: Optional[float] = None

    def __post_init__(self) -> None:
        _aware(self.open_time, "open_time")
        _aware(self.close_time, "close_time")
        if self.close_time <= self.open_time:
            raise ValueError("close_time must be after open_time")
        prices = (self.open, self.high, self.low, self.close)
        if any(not math.isfinite(value) or value <= 0 for value in prices):
            raise ValueError("OHLC prices must be finite and positive")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("high must be the greatest OHLC value")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("low must be the least OHLC value")
        _finite_non_negative(self.volume, "volume")
        for name in ("quote_volume", "taker_buy_volume", "taker_buy_quote_volume"):
            value = getattr(self, name)
            if value is not None:
                _finite_non_negative(value, name)
        if self.trade_count is not None and (
            isinstance(self.trade_count, bool)
            or not isinstance(self.trade_count, int)
            or self.trade_count < 0
        ):
            raise ValueError("trade_count must be a non-negative integer")
        # Taker buys are a subset of the bar's total volume on both axes, so an
        # excess is physically impossible — reject it here (same stance as the OHLC
        # coherence guard) rather than let it reach the delta math, where it would
        # read as more buying than there was trading. The kline parser drops such a
        # field to ``None`` before construction, so a well-formed feed never trips this.
        if self.taker_buy_volume is not None and self.taker_buy_volume > self.volume:
            raise ValueError("taker_buy_volume cannot exceed volume")
        if (
            self.taker_buy_quote_volume is not None
            and self.quote_volume is not None
            and self.taker_buy_quote_volume > self.quote_volume
        ):
            raise ValueError("taker_buy_quote_volume cannot exceed quote_volume")


def candle_admission_bound(
    watermark: datetime, received: Optional[datetime]
) -> datetime:
    """The instant a timeframe's closed window was actually observable — the SSOT bound.

    A bar may be trusted as closed only if it had already closed when its kline window was
    RECEIVED, not merely by the later single capture clock (``observe/builder.py`` truncates on
    exactly this bound, and ``SymbolSnapshot`` re-validates against it). Because that same bound
    is what decides which bar the snapshot *carries*, it is also the only honest reference for
    judging whether that bar is stale: measuring the newest closed bar's age against the capture
    clock instead compares the series to an instant it was never allowed to see, and reports the
    pipeline's own admission latency as a data fault (``strategy/requirements.py``).
    ``received is None`` = the producer supplied no transport clock, so the watermark alone bounds
    admission (byte-identical to the pre-2026-09 behaviour).
    """
    _aware(watermark, "watermark")
    if received is None:
        return watermark
    _aware(received, "klines_received_time")
    return min(watermark, received)


def validate_closed_candles(candles: Iterable[CandleBar], *, watermark: datetime) -> None:
    _aware(watermark, "watermark")
    previous_open = None
    for candle in candles:
        if candle.close_time > watermark:
            raise ValueError("closed candle extends beyond coherent watermark")
        if previous_open is not None and candle.open_time <= previous_open:
            raise ValueError("candle open_time must be strictly increasing")
        previous_open = candle.open_time


def candle_cadence_errors(
    candles: Iterable[CandleBar], timeframe: Timeframe
) -> Tuple[str, ...]:
    series = tuple(candles)
    expected_seconds = _TIMEFRAME_SECONDS.get(timeframe)
    if expected_seconds is None:
        return ()
    errors = []
    if any(left.close_time != right.open_time for left, right in zip(series, series[1:])):
        errors.append("gapped")
    if any(
        (candle.close_time - candle.open_time).total_seconds() != expected_seconds
        for candle in series
    ):
        errors.append("wrong_duration")
    if expected_seconds <= 14400 and any(
        candle.open_time.microsecond != 0
        or int(candle.open_time.timestamp()) % expected_seconds != 0
        for candle in series
    ):
        errors.append("misaligned")
    return tuple(errors)


@dataclass(frozen=True)
class TrendFacts:
    """Per-timeframe direction facts of one closed-bar window: EMA stack + 빗각 (DC-4).

    Values only — the *ordering* of the stack and the sign of the slope are facts; whether
    either supports a side is a judgment owned by 03/08. Produced by
    ``observe/indicators.py::build_trend_facts`` (the single EMA/slope definition); every
    member abstains independently with ``None`` so a short window is a well-formed fact
    with absent members, never a fabricated number.

    ``slope_atr_per_bar`` is dimensionless (least-squares price slope per bar divided by
    the window's own Wilder ATR), so it is comparable across symbols and timeframes.
    """

    ema_periods: Tuple[int, ...]
    ema_values: Tuple[Optional[float], ...]
    slope_lookback: int
    slope_atr_per_bar: Optional[float]
    prior_ema_values: Tuple[Optional[float], ...] = ()
    formula_version: str = TREND_FACT_VERSION
    cutoff_policy: str = DERIVED_FACT_CUTOFF_LATEST

    def __post_init__(self) -> None:
        periods = tuple(self.ema_periods)
        if not periods:
            raise ValueError("trend facts must declare at least one EMA period")
        for period in periods:
            if isinstance(period, bool) or not isinstance(period, int) or period < 2:
                raise ValueError("trend facts EMA periods must be integers of at least two")
        if any(left >= right for left, right in zip(periods, periods[1:])):
            raise ValueError("trend facts EMA periods must be strictly ascending")
        values = tuple(self.ema_values)
        if len(values) != len(periods):
            raise ValueError("trend facts EMA values must align 1:1 to the periods")
        for value in values:
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError("trend facts EMA values must be finite and positive")
        prior_values = tuple(self.prior_ema_values)
        if prior_values and len(prior_values) != len(periods):
            raise ValueError("trend facts prior EMA values must align 1:1 to the periods")
        for value in prior_values:
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError("trend facts prior EMA values must be finite and positive")
        if (
            isinstance(self.slope_lookback, bool)
            or not isinstance(self.slope_lookback, int)
            or self.slope_lookback < 2
        ):
            raise ValueError("trend facts slope_lookback must be an integer of at least two")
        if self.slope_atr_per_bar is not None and not math.isfinite(self.slope_atr_per_bar):
            raise ValueError("trend facts slope_atr_per_bar must be finite when present")
        version = self.formula_version.strip()
        cutoff = self.cutoff_policy.strip()
        if not version or not cutoff:
            raise ValueError("trend facts formula_version and cutoff_policy must be non-empty")
        object.__setattr__(self, "ema_periods", periods)
        object.__setattr__(self, "ema_values", values)
        object.__setattr__(self, "prior_ema_values", prior_values)
        object.__setattr__(self, "formula_version", version)
        object.__setattr__(self, "cutoff_policy", cutoff)

    def ema(
        self, period: int, *, cutoff_policy: str = DERIVED_FACT_CUTOFF_LATEST
    ) -> Optional[float]:
        """The current EMA of ``period``, or ``None`` when the window was too short.

        Raises for a period this fact does not carry: an undeclared period is a wiring
        error, and returning ``None`` for it would be indistinguishable from "declared but
        not yet seeded" (fail-closed rather than silently neutral).
        """
        if cutoff_policy == DERIVED_FACT_CUTOFF_LATEST:
            values = self.ema_values
        elif cutoff_policy == "prior_prefix":
            if not self.prior_ema_values:
                return None
            values = self.prior_ema_values
        else:
            raise ValueError(f"unsupported trend EMA cutoff policy {cutoff_policy}")
        for declared, value in zip(self.ema_periods, values):
            if declared == period:
                return value
        raise ValueError(f"trend facts carry no EMA period {period}")


@dataclass(frozen=True)
class BarFlowFacts:
    """Per-timeframe order-flow facts of one closed-bar window: taker delta + CVD reads (DC-2).

    Values only — whether "price made a high the flow did not confirm" *matters* is a judgment owned
    by 03/08; this fact carries only the measured readings. Produced by
    ``observe/indicators.py::build_bar_flow_facts`` from the DC-1 per-bar taker aggregates (the same
    kline response that carries OHLCV), so a consumer never re-derives the delta math. Every member
    abstains independently with ``None`` — a window whose source carried no taker aggregate, or one
    shorter than ``lookback``, is a well-formed fact with absent members, never a fabricated 0.0
    (0.0 delta is a REAL perfectly-balanced bar and must stay distinguishable from an unknown one).

    Every member is dimensionless, so the readings are comparable across symbols and timeframes:

    * ``delta_ratio`` — the newest bar's taker imbalance ``delta / volume`` in ``[-1, +1]``
      (-1 = every contract traded into the bid, +1 = into the ask).
    * ``delta_z`` — robust (median/MAD) z of the newest bar's taker delta against the STRICTLY
      EARLIER bars of the window (no self-inclusion), gated by a min-n floor.
    * ``delta_z_baseline_bars`` — how many earlier bars that z actually standardized against. NOT
      decoration: the supplied window length varies by timeframe and by whatever the deployed arsenal
      requires (``app/scan.py::_derive_fetch_limits``), so pooling z values measured against baselines
      of different sizes compares differently-scaled statistics. Recording it beside the z is what makes
      a later pooled measurement valid — and it cannot be reconstructed after the fact, so an
      unrecorded sample size is a permanent loss. Present even when ``delta_z`` is ``None`` (it then
      explains WHY: below the min-n floor).
    * ``cvd_slope`` — least-squares slope per bar of the cumulative volume delta over ``lookback``
      bars, in units of that window's own mean bar volume.
    * ``divergence`` — the rank gap ``price_rank - cvd_rank`` in ``[-1, +1]``, each rank being the
      min-max position of the last value inside its own ``lookback`` window: positive = price sits
      higher in its range than the CVD does in its (a high unconfirmed by flow), negative = the
      mirror. No threshold is applied — the gap is the fact.
    """

    lookback: int
    delta_ratio: Optional[float]
    delta_z: Optional[float]
    delta_z_baseline_bars: int
    cvd_slope: Optional[float]
    divergence: Optional[float]
    formula_version: str = BAR_FLOW_FACT_VERSION
    cutoff_policy: str = DERIVED_FACT_CUTOFF_LATEST

    def __post_init__(self) -> None:
        if (
            isinstance(self.lookback, bool)
            or not isinstance(self.lookback, int)
            or self.lookback < 2
        ):
            raise ValueError("bar flow facts lookback must be an integer of at least two")
        if (
            isinstance(self.delta_z_baseline_bars, bool)
            or not isinstance(self.delta_z_baseline_bars, int)
            or self.delta_z_baseline_bars < 0
        ):
            raise ValueError(
                "bar flow facts delta_z_baseline_bars must be a non-negative integer"
            )
        for name in ("delta_ratio", "delta_z", "cvd_slope", "divergence"):
            value = getattr(self, name)
            if value is not None and not math.isfinite(value):
                raise ValueError(f"bar flow facts {name} must be finite when present")
        # Both of these are BOUNDED ratios by construction (an imbalance share and a rank gap), so an
        # out-of-band value is a wiring/derivation defect rather than an extreme market — fail closed
        # here (same stance as the OHLC coherence guard) instead of letting it reach a consumer that
        # would read, say, a 1.5 imbalance as "more one-sided than fully one-sided".
        for name in ("delta_ratio", "divergence"):
            value = getattr(self, name)
            if value is not None and not -1.0 <= value <= 1.0:
                raise ValueError(f"bar flow facts {name} must lie in [-1, +1]")
        version = self.formula_version.strip()
        cutoff = self.cutoff_policy.strip()
        if not version or not cutoff:
            raise ValueError("bar flow facts formula_version and cutoff_policy must be non-empty")
        object.__setattr__(self, "formula_version", version)
        object.__setattr__(self, "cutoff_policy", cutoff)


@dataclass(frozen=True)
class RangeVolFacts:
    """Per-timeframe OHLC RANGE volatility facts of one closed-bar window (S1a).

    Values only — how WIDE the bars are is a fact; what a wide tape means for size or for a gate is a
    judgment owned by 06/03. Produced by ``observe/indicators.py::build_range_vol_facts`` from the
    Garman-Klass and Rogers-Satchell single-bar estimators, which read the high and the low a
    close-to-close volatility discards. Every member abstains independently with ``None`` — a window
    shorter than the smoothing period is a well-formed fact with absent members, never a fabricated
    0.0 (0.0 is a REAL zero-range reading and must stay distinguishable from an unknown one, the same
    rule :class:`BarFlowFacts` carries).

    * ``gk_vol`` — ``sqrt(mean(GK variance))`` over the newest ``samples`` bars, in log-return units
      (dimensionless), so it is comparable across symbols and price levels. Per-BAR, not annualized.
    * ``rs_vol`` — the same smoothing of the Rogers-Satchell estimator, which stays unbiased under a
      drift where GK does not; recorded beside GK because their GAP is the drift information.
    * ``gk_pct`` — midrank percentile (0..100) of ``gk_vol`` inside its own prior distribution: the
      preceding ``baseline_bars`` smoothed GK readings, the current one EXCLUDED. "Wide" only means
      something against the instrument's own history, and the absolute level cannot supply that.
    * ``samples`` — how many bars the smoothing actually consumed. NOT decoration: it is the horizon
      the reading was measured over, so it is exactly what makes two readings poolable (the same
      argument :class:`BarFlowFacts` records ``delta_z_baseline_bars`` for — an unrecorded window is
      unrecoverable once the frame is gone). Present even when the estimators abstained, where it
      then explains WHY (it fell short of the period).
    * ``baseline_bars`` — how many prior smoothed readings were AVAILABLE to rank against, the same
      pooling-validity contract as ``samples``. Recorded even when ``gk_pct`` abstained, because the
      pairing explains WHY: a small ``baseline_bars`` beside an absent percentile is the min-sample
      floor, a full one is a zero-dispersion prior (every prior reading equal — rank undefined). It
      is 0 only when no prior smoothed reading existed at all.
    """

    gk_vol: Optional[float]
    rs_vol: Optional[float]
    gk_pct: Optional[float]
    samples: int
    baseline_bars: int
    formula_version: str = RANGE_VOL_FACT_VERSION
    cutoff_policy: str = DERIVED_FACT_CUTOFF_LATEST

    def __post_init__(self) -> None:
        for name in ("samples", "baseline_bars"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(
                    f"range vol facts {name} must be a non-negative integer"
                )
        # A volatility is a root of a mean of non-negative variances, so a negative reading is a
        # derivation defect rather than an extreme market — fail closed here (same stance as the OHLC
        # coherence guard) instead of letting it reach a consumer that would size off a negative width.
        for name in ("gk_vol", "rs_vol"):
            value = getattr(self, name)
            if value is not None and (not math.isfinite(value) or value < 0):
                raise ValueError(
                    f"range vol facts {name} must be finite and non-negative when present"
                )
        if self.gk_pct is not None:
            if not math.isfinite(self.gk_pct) or not 0.0 <= self.gk_pct <= 100.0:
                raise ValueError("range vol facts gk_pct must be a percentile in [0, 100]")
            # A percentile without a baseline is not a weak reading, it is an impossible one: the
            # producer gates on a min-sample floor, so this pairing can only arrive from a wiring
            # defect that would otherwise persist a rank nothing ranked.
            if self.baseline_bars <= 0:
                raise ValueError(
                    "range vol facts gk_pct cannot be present with an empty baseline"
                )
        version = self.formula_version.strip()
        cutoff = self.cutoff_policy.strip()
        if not version or not cutoff:
            raise ValueError("range vol facts formula_version and cutoff_policy must be non-empty")
        object.__setattr__(self, "formula_version", version)
        object.__setattr__(self, "cutoff_policy", cutoff)


@dataclass(frozen=True)
class BookLevel:
    price: float
    quantity: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.price) or self.price <= 0:
            raise ValueError("book price must be finite and positive")
        if not math.isfinite(self.quantity) or self.quantity <= 0:
            raise ValueError("book quantity must be finite and positive")


def _strictly_descending(levels: Tuple[BookLevel, ...]) -> bool:
    return all(left.price > right.price for left, right in zip(levels, levels[1:]))


def _strictly_ascending(levels: Tuple[BookLevel, ...]) -> bool:
    return all(left.price < right.price for left, right in zip(levels, levels[1:]))


@dataclass(frozen=True)
class OrderBookSnapshot:
    last_update_id: int
    bids: Tuple[BookLevel, ...]
    asks: Tuple[BookLevel, ...]
    # Local wall-clock instant the book was received (the fetcher stamps it from
    # ``TransportResponse.received_time``). A shadow fill anchors its acceptance and
    # lookahead guard to this real receive time — never a re-labelled tick clock — so a
    # book that arrived AFTER a decision cannot masquerade as coincident with it. Left
    # ``None`` only by non-fill producers that never feed the lookahead-sensitive fill path;
    # the fill assembler fails closed on a ``None`` here. The WS diff-stream view
    # (``observe/orderbook.LocalOrderBook.view``) leaves it ``None`` by default and stamps it
    # only when its caller supplies the LOCAL receipt of the last applied diff — the D6 depth
    # census does, because it grades staleness; nothing on the fill path reads that view today.
    received_at: Optional[datetime] = None

    def __post_init__(self) -> None:
        if self.last_update_id < 0:
            raise ValueError("last_update_id must be non-negative")
        if not _strictly_descending(self.bids):
            raise ValueError("bids must be strictly descending and unique")
        if not _strictly_ascending(self.asks):
            raise ValueError("asks must be strictly ascending and unique")
        if self.bids and self.asks and self.bids[0].price >= self.asks[0].price:
            raise ValueError("crossed order book")
        if self.received_at is not None:
            _aware(self.received_at, "received_at")


#: Which book an OBI census measured — see ``OrderBookImbalanceFact.source``.
OBI_SOURCES = frozenset({"rest_depth", "local_book", "none"})
OBI_BOOK_KINDS = frozenset({"partial_snapshot", "incremental_local_book", "unavailable"})
OBI_SYNC_STATES = frozenset(
    {"snapshot_only", "empty", "buffering", "synced", "gapped", "resyncing", "unavailable"}
)


@dataclass(frozen=True)
class OrderBookImbalanceFact:
    """Sign-free D6 depth census fact over one symmetric mid-price band."""

    symbol: str
    usable: bool
    reason: str
    formula_version: str
    window_bps: float
    bid_notional: Optional[float]
    ask_notional: Optional[float]
    imbalance: Optional[float]
    spread_bps: Optional[float]
    bid_levels: int
    ask_levels: int
    last_update_id: Optional[int]
    received_at: Optional[datetime]
    available_at: datetime
    fresh_until: Optional[datetime]
    requested_limit: int = 100
    bid_band_covered: bool = False
    ask_band_covered: bool = False
    # PROVENANCE (2026-09-05 quant REFUTE S3-3 → 대표님 지시로 생산자에 추가): which book this
    # census measured. ``rest_depth`` = the REST ``depth`` photograph (``requested_limit`` levels),
    # ``local_book`` = the synchronized public diff-stream book (full depth; ``requested_limit`` is
    # then only the REST fallback size, not what was measured), ``none`` = no book at all (fetch
    # failed). Before this field a consumer could only GUESS from ``bid_levels > requested_limit``.
    source: str = "rest_depth"
    book_kind: str = "partial_snapshot"
    sync_state: str = "snapshot_only"
    gap_count: int = 0
    resync_count: int = 0
    coverage: str = "symmetric_price_band"
    reception_status: ReceptionStatus = ReceptionStatus.DELIVERED

    def __post_init__(self) -> None:
        symbol = self.symbol.strip().upper()
        reason = self.reason.strip()
        version = self.formula_version.strip()
        if not symbol or not reason or not version:
            raise ValueError("OBI symbol, reason and formula_version must be non-empty")
        if self.source not in OBI_SOURCES:
            raise ValueError(f"OBI source must be one of {sorted(OBI_SOURCES)}")
        if self.book_kind not in OBI_BOOK_KINDS:
            raise ValueError(f"OBI book_kind must be one of {sorted(OBI_BOOK_KINDS)}")
        if self.sync_state not in OBI_SYNC_STATES:
            raise ValueError(f"OBI sync_state must be one of {sorted(OBI_SYNC_STATES)}")
        if not self.coverage.strip():
            raise ValueError("OBI coverage must be non-empty")
        if not isinstance(self.reception_status, ReceptionStatus):
            object.__setattr__(
                self, "reception_status", ReceptionStatus(self.reception_status)
            )
        if not math.isfinite(self.window_bps) or self.window_bps <= 0:
            raise ValueError("OBI window_bps must be finite and positive")
        for name in (
            "bid_levels",
            "ask_levels",
            "requested_limit",
            "gap_count",
            "resync_count",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"OBI {name} must be an integer")
        if min(self.bid_levels, self.ask_levels, self.gap_count, self.resync_count) < 0 or self.requested_limit <= 0:
            raise ValueError("OBI level counts must be non-negative")
        if not isinstance(self.bid_band_covered, bool) or not isinstance(
            self.ask_band_covered, bool
        ):
            raise ValueError("OBI band coverage flags must be bools")
        _aware(self.available_at, "available_at")
        if self.received_at is not None:
            _aware(self.received_at, "received_at")
        if self.fresh_until is not None:
            _aware(self.fresh_until, "fresh_until")
        if self.last_update_id is not None and (
            isinstance(self.last_update_id, bool)
            or not isinstance(self.last_update_id, int)
            or self.last_update_id < 0
        ):
            raise ValueError("OBI last_update_id must be a non-negative integer")
        numeric = (self.bid_notional, self.ask_notional, self.imbalance, self.spread_bps)
        if any(value is not None and not math.isfinite(value) for value in numeric):
            raise ValueError("OBI numeric values must be finite or None")
        if self.imbalance is not None and not -1.0 <= self.imbalance <= 1.0:
            raise ValueError("OBI imbalance must be in [-1, 1]")
        if self.bid_notional is not None and self.bid_notional < 0:
            raise ValueError("OBI bid_notional must be non-negative")
        if self.ask_notional is not None and self.ask_notional < 0:
            raise ValueError("OBI ask_notional must be non-negative")
        if self.spread_bps is not None and self.spread_bps < 0:
            raise ValueError("OBI spread_bps must be non-negative")
        if (
            self.received_at is not None
            and self.fresh_until is not None
            and self.fresh_until < self.received_at
        ):
            raise ValueError("OBI fresh_until cannot precede received_at")
        if self.usable:
            if any(value is None for value in numeric):
                raise ValueError("usable OBI fact requires every numeric value")
            if self.received_at is None or self.fresh_until is None or self.last_update_id is None:
                raise ValueError("usable OBI fact requires sequence and freshness coordinates")
            if self.available_at != self.received_at:
                raise ValueError("REST OBI availability must equal physical receive time")
            if self.reason != "observed":
                raise ValueError("usable OBI reason must be observed")
            if not self.bid_band_covered or not self.ask_band_covered:
                raise ValueError("usable OBI requires full symmetric-band coverage")
            if (self.bid_notional or 0.0) + (self.ask_notional or 0.0) <= 0.0:
                raise ValueError("usable OBI requires positive total notional")
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "reason", reason)
        object.__setattr__(self, "formula_version", version)


@dataclass(frozen=True)
class PublicAggregateTrade:
    """One ``/fapi/v1/aggTrades`` row — Binance 의 100ms 압축 체결 (maker 캠페인 슬라이스 A).

    개별 프린트(:class:`~auto_trade.execute.shadow.PublicTrade`)와 **다른 계약**이다
    (설계 SSOT = 01_flow_V3/07_execute/MAKER_WIRING_DESIGN.md §② — 1개 프린트로 포장 기각):
    같은 가격·같은 taker 방향의 100ms 체결 묶음이라 ①aggressor 방향(``buyer_is_maker``)이
    큐 차감 판정에 필수고(LONG bid 는 seller-taker 만, SHORT ask 는 buyer-taker 만 큐를
    먹는다) ②``first_trade_id..last_trade_id`` 범위 안의 내부 순서는 소실돼 있다(cancel
    race 는 보수 방향으로만 판정 가능). ``aggregate_id`` 연속성이 tape 무결성의 축.
    """

    symbol: str
    aggregate_id: int
    first_trade_id: int
    last_trade_id: int
    price: float
    quantity: float
    event_time: datetime
    #: True = 매수자가 maker = **매도자가 taker** (seller-aggressor).
    buyer_is_maker: bool
    source: str = "binance_usdm_public_rest"
    market: str = "usdm_futures"
    available_at: Optional[datetime] = None

    def __post_init__(self) -> None:
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("aggregate trade symbol must be non-empty")
        object.__setattr__(self, "symbol", symbol)
        for name in ("aggregate_id", "first_trade_id", "last_trade_id"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        if self.last_trade_id < self.first_trade_id:
            raise ValueError("last_trade_id cannot precede first_trade_id")
        if not math.isfinite(self.price) or self.price <= 0:
            raise ValueError("aggregate trade price must be finite and positive")
        if not math.isfinite(self.quantity) or self.quantity <= 0:
            raise ValueError("aggregate trade quantity must be finite and positive")
        _aware(self.event_time, "event_time")
        if not isinstance(self.buyer_is_maker, bool):
            raise ValueError("buyer_is_maker must be a boolean")
        validate_source_identity(
            "aggregate_trade", source=self.source, market=self.market
        )
        if self.available_at is not None:
            _aware(self.available_at, "available_at")


_NO_TREND_FACTS: Mapping[Timeframe, "TrendFacts"] = MappingProxyType({})
_NO_BAR_FLOW_FACTS: Mapping[Timeframe, "BarFlowFacts"] = MappingProxyType({})
_NO_RANGE_VOL_FACTS: Mapping[Timeframe, "RangeVolFacts"] = MappingProxyType({})
_NO_KLINES_RECEIVED: Mapping[Timeframe, datetime] = MappingProxyType({})


@dataclass(frozen=True)
class FundingSettlementFact:
    """One venue-published funding charge with its exact charge mark and knowledge clock."""

    settlement_at: datetime
    funding_rate: float
    mark_price: float
    available_at: datetime
    source: str = "binance_usdm_funding_history"

    def __post_init__(self) -> None:
        _aware(self.settlement_at, "settlement_at")
        _aware(self.available_at, "available_at")
        if self.available_at + timedelta(seconds=FUTURE_SKEW_TOLERANCE_SECONDS) < self.settlement_at:
            raise ValueError("funding settlement cannot be available before its event")
        if not math.isfinite(self.funding_rate):
            raise ValueError("funding_rate must be finite")
        if not math.isfinite(self.mark_price) or self.mark_price <= 0:
            raise ValueError("mark_price must be finite and positive")
        source = self.source.strip()
        if not source:
            raise ValueError("source must be non-empty")
        object.__setattr__(self, "source", source)

    @property
    def digest(self) -> str:
        encoded = json.dumps(
            {
                "settlement_at": self.settlement_at.isoformat(),
                "funding_rate": self.funding_rate,
                "mark_price": self.mark_price,
                "source": self.source,
            },
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class FundingScheduleFact:
    """Venue funding cadence anchored to the newest published settlement.

    Binance's public ``fundingInfo`` response carries the current per-symbol interval but no
    source event clock.  ``available_at`` is therefore the physical response clock, while
    ``anchor_settlement_at`` is an exact event from ``fundingRate`` history.  Consumers may use
    the pair to enumerate settlements that *should* exist; they must never invent a rate or mark.
    """

    interval_hours: int
    anchor_settlement_at: datetime
    available_at: datetime
    historical_settlements: Tuple[datetime, ...] = ()
    source: str = "binance_usdm_funding_info"

    def __post_init__(self) -> None:
        if isinstance(self.interval_hours, bool) or not isinstance(self.interval_hours, int):
            raise ValueError("funding interval_hours must be an integer")
        if not 1 <= self.interval_hours <= 24:
            raise ValueError("funding interval_hours must be in [1, 24]")
        _aware(self.anchor_settlement_at, "anchor_settlement_at")
        _aware(self.available_at, "available_at")
        normalized_history = tuple(self.historical_settlements)
        if any(item.tzinfo is None or item.utcoffset() is None for item in normalized_history):
            raise ValueError("historical funding settlements must be timezone-aware")
        if tuple(sorted(set(normalized_history))) != normalized_history:
            raise ValueError("historical funding settlements must be unique and ascending")
        if normalized_history and normalized_history[-1] != self.anchor_settlement_at:
            raise ValueError("funding schedule anchor must equal the newest historical settlement")
        object.__setattr__(self, "historical_settlements", normalized_history)
        source = self.source.strip()
        if not source:
            raise ValueError("source must be non-empty")
        object.__setattr__(self, "source", source)

    @property
    def digest(self) -> str:
        encoded = json.dumps(
            {
                "interval_hours": self.interval_hours,
                "anchor_settlement_at": self.anchor_settlement_at.isoformat(),
                "historical_settlements": tuple(
                    item.isoformat() for item in self.historical_settlements
                ),
                "source": self.source,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def expected_between(self, opened_at: datetime, closed_at: datetime) -> Tuple[datetime, ...]:
        """Enumerate venue boundaries in ``[opened_at, closed_at]`` without pricing them.

        Historical boundaries come from the exact funding-history response, so a past cadence
        change is never rewritten using today's interval.  The current interval is used only to
        project forward from the newest published settlement.  Legacy/test facts without a
        history retain the former single-cadence behavior but are not produced by the live source.
        """
        _aware(opened_at, "opened_at")
        _aware(closed_at, "closed_at")
        if closed_at < opened_at:
            raise ValueError("closed_at cannot precede opened_at")
        if self.historical_settlements:
            if self.historical_settlements[0] > opened_at:
                raise ValueError("funding history does not cover the position open time")
            expected = [
                item
                for item in self.historical_settlements
                if opened_at <= item <= closed_at
            ]
            step = timedelta(hours=self.interval_hours)
            boundary = self.historical_settlements[-1] + step
            for _ in range(4096):
                if boundary > closed_at:
                    break
                expected.append(boundary)
                boundary += step
            else:  # pragma: no cover - defensive bound
                raise ValueError("funding schedule exceeds supported forward horizon")
            return tuple(expected)
        step = timedelta(hours=self.interval_hours)
        boundary = self.anchor_settlement_at
        # One public history page supplies far more than a normal paper-shadow holding horizon,
        # but keep malformed/extreme inputs bounded and fail loudly rather than loop forever.
        for _ in range(4096):
            if boundary < opened_at:
                boundary += step
                break
            boundary -= step
        else:  # pragma: no cover - defensive bound
            raise ValueError("funding schedule exceeds supported history horizon")
        expected: list[datetime] = []
        for _ in range(4096):
            if boundary > closed_at:
                break
            expected.append(boundary)
            boundary += step
        else:  # pragma: no cover - defensive bound
            raise ValueError("funding schedule exceeds supported forward horizon")
        return tuple(expected)


@dataclass(frozen=True)
class SymbolSnapshot:
    frame_id: str
    symbol: str
    captured_at: datetime
    coherent_watermark: datetime
    fields: Mapping[str, Observed[object]]
    candles: Mapping[Timeframe, Tuple[CandleBar, ...]]
    data_health: DataHealth
    market_conditions: MarketConditionSet
    # ── Additive derived direction block (DC-4, optional, default absent) ──────
    # One :class:`TrendFacts` per timeframe the snapshot carries candles for, derived by
    # ``observe/builder.py`` from the SAME watermark-truncated closed window stored above
    # (so a consumer can never read a stack computed over a different window than the bars
    # it sees). Additive with an empty default: every pre-DC-4 construction stays valid and
    # an empty mapping means "this producer did not derive them", never "flat trend".
    # NOT part of the frame_id fingerprint — see the rationale in builder.py's identity dict.
    trend_facts: Mapping[Timeframe, "TrendFacts"] = _NO_TREND_FACTS
    # ── Additive derived order-flow block (DC-2, optional, default absent) ─────
    # One :class:`BarFlowFacts` per timeframe with candles, derived by ``observe/builder.py`` from the
    # SAME watermark-truncated closed window as ``trend_facts`` above (same mount contract, same
    # anti-lookahead guarantee) out of the DC-1 per-bar taker aggregates. Additive with an empty
    # default: an empty mapping means "this producer did not derive them", never "balanced flow".
    # Also OUTSIDE the frame_id fingerprint (same rationale as the trend block).
    bar_flow_facts: Mapping[Timeframe, "BarFlowFacts"] = _NO_BAR_FLOW_FACTS
    # ── Additive derived range-volatility block (S1a, optional, default absent) ─
    # One :class:`RangeVolFacts` per timeframe with candles, derived by ``observe/builder.py`` from the
    # SAME watermark-truncated closed window as the two blocks above (same mount contract, same
    # anti-lookahead guarantee) out of the bars' own OHLC. Additive with an empty default: an empty
    # mapping means "this producer did not derive them", never "a calm tape".
    # Also OUTSIDE the frame_id fingerprint (same rationale as the trend block).
    range_vol_facts: Mapping[Timeframe, "RangeVolFacts"] = _NO_RANGE_VOL_FACTS
    # ── Per-timeframe kline transport receive clock (optional, default absent) ─
    # The instant each closed window was RECEIVED. It is the producer's half of the admission
    # bound the builder already truncates on (``candle_admission_bound``) — carried here so a
    # consumer can ask the same question the builder answered: "at the moment this window was
    # observable, was its newest closed bar the current one?". Without it, freshness could only be
    # judged against ``captured_at`` (read AFTER every later field GET), which charges the frame's
    # own assembly latency to the market data. An absent entry means "this producer supplied no
    # transport clock", never "received now" — the watermark alone then bounds admission, which is
    # byte-identical to the pre-2026-09 behaviour. Deliberately OUTSIDE the frame_id fingerprint:
    # a transport clock is not market data, and ``captured_at`` already discriminates two frames
    # over the same window.
    klines_received_times: Mapping[Timeframe, datetime] = _NO_KLINES_RECEIVED
    funding_settlements: Tuple[FundingSettlementFact, ...] = ()
    funding_schedule: Optional[FundingScheduleFact] = None
    orderbook_imbalance: Optional[OrderBookImbalanceFact] = None

    def __post_init__(self) -> None:
        frame_id = self.frame_id.strip()
        if not frame_id:
            raise ValueError("frame_id must be non-empty")
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("symbol must be non-empty")
        _aware(self.captured_at, "captured_at")
        _aware(self.coherent_watermark, "coherent_watermark")
        if self.captured_at < self.coherent_watermark:
            raise ValueError("captured_at cannot precede coherent_watermark")
        if self.market_conditions.entered_at > self.captured_at:
            raise ValueError("market condition entered_at cannot follow captured_at")

        copied_fields = dict(self.fields)
        if any(not name.strip() for name in copied_fields):
            raise ValueError("field names must be non-empty")
        # R6 불변식: a HEALTHY snapshot must not carry a field whose event_time is
        # unknown (temporally unverifiable) or later than captured_at plus the shared
        # future-skew tolerance (lookahead). Candles are truncated to the watermark;
        # fields are point-in-time, so coherence is enforced against captured_at
        # (+skew, same constant the quality contract accepts as normal clock skew).
        if self.data_health.state is DataHealthState.HEALTHY:
            no_lookahead_boundary = self.captured_at + timedelta(
                seconds=FUTURE_SKEW_TOLERANCE_SECONDS
            )
            for name, observed in copied_fields.items():
                event_time = observed.meta.event_time
                if event_time is None or event_time > no_lookahead_boundary:
                    raise ValueError(
                        f"healthy snapshot field '{name}' violates the no-lookahead "
                        "boundary: event_time must be known and at most captured_at "
                        f"+ {FUTURE_SKEW_TOLERANCE_SECONDS}s future-skew tolerance"
                    )
        copied_candles = {timeframe: tuple(series) for timeframe, series in self.candles.items()}
        copied_received = dict(self.klines_received_times)
        for timeframe, received in copied_received.items():
            if not isinstance(timeframe, Timeframe):
                raise ValueError("klines_received_times keys must be Timeframe")
            _aware(received, "klines_received_time")
        for timeframe, series in copied_candles.items():
            # Validate on the SAME bound the builder truncated with, not the watermark alone:
            # ``strategy/requirements.py`` measures candle freshness from this instant, so an
            # inconsistent construction (a bar newer than its own window's receive clock) must be
            # rejected here rather than surfacing later as a negative age.
            validate_closed_candles(
                series,
                watermark=candle_admission_bound(
                    self.coherent_watermark, copied_received.get(timeframe)
                ),
            )

        copied_trend = dict(self.trend_facts)
        for timeframe, facts in copied_trend.items():
            if not isinstance(facts, TrendFacts):
                raise ValueError("trend_facts values must be TrendFacts")
            if timeframe not in copied_candles:
                raise ValueError(
                    f"trend_facts carry timeframe '{timeframe.value}' with no candles"
                )

        copied_flow = dict(self.bar_flow_facts)
        for timeframe, flow_facts in copied_flow.items():
            if not isinstance(flow_facts, BarFlowFacts):
                raise ValueError("bar_flow_facts values must be BarFlowFacts")
            if timeframe not in copied_candles:
                raise ValueError(
                    f"bar_flow_facts carry timeframe '{timeframe.value}' with no candles"
                )

        copied_range_vol = dict(self.range_vol_facts)
        for timeframe, range_vol_facts in copied_range_vol.items():
            if not isinstance(range_vol_facts, RangeVolFacts):
                raise ValueError("range_vol_facts values must be RangeVolFacts")
            if timeframe not in copied_candles:
                raise ValueError(
                    f"range_vol_facts carry timeframe '{timeframe.value}' with no candles"
                )

        copied_funding = tuple(self.funding_settlements)
        if tuple(sorted(copied_funding, key=lambda item: item.settlement_at)) != copied_funding:
            raise ValueError("funding_settlements must be ordered by settlement_at")
        if len({item.digest for item in copied_funding}) != len(copied_funding):
            raise ValueError("funding_settlements must be unique")
        if any(item.available_at > self.captured_at for item in copied_funding):
            raise ValueError("funding settlement cannot be known after snapshot capture")
        if self.funding_schedule is not None:
            if not isinstance(self.funding_schedule, FundingScheduleFact):
                raise ValueError("funding_schedule must be FundingScheduleFact")
            if self.funding_schedule.available_at > self.captured_at:
                raise ValueError("funding schedule cannot be known after snapshot capture")
        if self.orderbook_imbalance is not None:
            if not isinstance(self.orderbook_imbalance, OrderBookImbalanceFact):
                raise ValueError("orderbook_imbalance must be an OrderBookImbalanceFact")
            if self.orderbook_imbalance.symbol != symbol:
                raise ValueError("orderbook_imbalance symbol differs from snapshot")
            if self.orderbook_imbalance.available_at > self.captured_at:
                raise ValueError("orderbook_imbalance is future-dated")

        object.__setattr__(self, "frame_id", frame_id)
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "fields", MappingProxyType(copied_fields))
        object.__setattr__(self, "candles", MappingProxyType(copied_candles))
        object.__setattr__(self, "trend_facts", MappingProxyType(copied_trend))
        object.__setattr__(self, "bar_flow_facts", MappingProxyType(copied_flow))
        object.__setattr__(self, "range_vol_facts", MappingProxyType(copied_range_vol))
        object.__setattr__(
            self, "klines_received_times", MappingProxyType(copied_received)
        )
        object.__setattr__(self, "funding_settlements", copied_funding)

    def candle_observed_at(self, timeframe: Timeframe) -> datetime:
        """The instant this timeframe's closed window was observable (its admission bound).

        Every bar in ``candles[timeframe]`` closed at or before this instant (the invariant above
        enforces it), so it is the point-in-time reference a freshness judgment must use. Consumers
        that measure age from ``captured_at`` instead charge the frame's own assembly latency to
        the market data.
        """
        return candle_admission_bound(
            self.coherent_watermark, self.klines_received_times.get(timeframe)
        )
