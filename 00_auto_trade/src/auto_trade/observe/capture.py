"""Single-symbol SymbolSnapshot assembly — the I-2 production capture call-site.

This is the seam that turns injected public GET responses into one coherent
:class:`SymbolSnapshot`: fetch the fixed per-timeframe kline windows, call the six
core/derived field producers, wire the O5 market-condition classifier over the same
watermark-truncated closed H1 window the builder will store, and mint the snapshot.

Two cross-boundary reconciliations live here (both documented, both locked by tests):

1. Field naming (O2 slice-19 deferred coder D-item). The producer emits the price
   anchor as ``mark_price`` (binance_rest.py ``CORE_FIELD_NAMES``), but every real
   downstream consumer — the level book (levels/book.py:92-104), the weapon blueprints,
   the entry trigger/watcher, the portfolio reducer — reads ``snapshot.fields["mark"]``.
   The assembly is the single place that reconciles the two: the producer's
   ``mark_price`` is stored under the canonical snapshot key ``mark``.

2. Weapon-owned freshness (I-1a slice-30 deferred safety review). The five point-in-time
   positioning ratios lag the capture clock by up to one 5m bucket, so registering any of
   them as a *builder* ``FieldRequirement`` drags the coherent watermark back and evicts
   fresh candles (locked by tests/auto_trade/observe/test_lsr_requirement_contract.py).
   ``assert_no_weapon_owned_freshness_requirements`` is the call-site guard that fails
   loudly if a future edit wires one.

Deferred to the I-3/I-4 mutation lane (surfaced here so the follow-up owner sees them):

- Entry-lane ``mark.meta.quality`` trust. ``mark`` is the one required builder field, so a
  STALE mark forces the snapshot non-HEALTHY and the materializer DEFERs. But a mark that
  is VALID-yet-borderline-fresh (inside the 90s age ceiling below) is trusted as-is by any
  downstream entry-lane consumer that reads ``mark.meta.quality`` directly. Re-asserting
  mark freshness against the *entry* clock (not just the capture clock) is an I-3/I-4
  obligation, not this observe seam's.
- Interval dial not wired. This seam has no notion of the scan cadence; ``_MARK_MAX_AGE_
  SECONDS`` hard-codes 3x the V2 default (30s). Threading the live ``scan_interval`` dial
  (infra.config ``APP_SCAN_INTERVAL_KEY``) into the mark age ceiling is an I-3/I-4 wiring
  task — capture stays cadence-agnostic until then.
"""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Mapping, Optional, Tuple

from auto_trade.observe.builder import build_symbol_snapshot, coherent_watermark
from auto_trade.observe.conditions import classify_market_conditions
from auto_trade.observe.cascade import (
    CASCADE_ATR15_PERIOD,
    CASCADE_ATR15_WINDOW_BARS,
    classify_liquidation_cascade,
)
from auto_trade.observe.event_window import EventWindowFact
import logging

from auto_trade.observe.indicators import warmed_wilder_atr
from auto_trade.observe.sources.binance_ws import ForceOrderRead
from auto_trade.observe.health import FieldRequirement
from auto_trade.observe.models import CandleBar, SymbolSnapshot, Timeframe
from auto_trade.observe.quality import FieldQuality, Observed
from auto_trade.observe.sources.binance_rest import (
    WEAPON_OWNED_FRESHNESS_FIELDS,
    BinancePublicRestSource,
)


# Producer field name -> canonical snapshot field name (D-item reconciliation, above).
_PRODUCER_MARK_FIELD = "mark_price"
MARK_FIELD = "mark"
FUNDING_FIELD = "funding_rate"

# ── kline fetch limits (structural dials — not tuning knobs) ─────────────────────────
# The per-timeframe kline fetch limits are NOT owned here: capture must not know the
# strategy layer, so ScanPipeline derives them from the assembled arsenal's active
# ``CandleRequirement`` set and injects them as ``fetch_limits`` (app/scan.py::
# _derive_fetch_limits). That keeps the fetched window auto-tracking any future weapon
# that raises a timeframe's bar requirement. Two structural constants the derivation folds
# in live here, because they are capture/O5 concerns rather than strategy concerns:
#
#   CLOSED_BAR_FETCH_MARGIN — extra bars covering the still-forming last bar the builder
#     truncates against the coherent watermark (builder.py:99-102).
#   O5_H1_MIN_HISTORY_BARS  — an H1-only history floor for the O5 classifier, applied independent
#     of weapon requirements. Two consumers set it and the LARGER wins:
#       * VOL_SHOCK reconstruction — conditions.py "Wiring contract" #2 puts the bare minimum at
#         ~160 closed H1 (percentile prior 100 + ATR period 14 + margin) and recommends feeding
#         more, so a shock that entered before the window is still reconstructable.
#       * the Hurst regime axis — ``conditions._HURST_RETURN_WINDOW`` (480 returns = 481 closed
#         bars) is a PINNED suffix, and the axis abstains below it rather than being judged
#         against a band calibrated for a different length.
#     495 is the Hurst pin plus headroom for gaps; +CLOSED_BAR_FETCH_MARGIN lands the raw fetch on
#     exactly 500, which is also the top of Binance's cheapest kline weight tier (limit <= 500 costs
#     weight 2; 501..1000 costs 5), so the longer window is free in rate-limit terms.
#     WAS 264 until 2026-08-10. At that length the corrected Hurst estimator's null sigma is 0.063
#     and 44% of pure random walks earn a non-random label — the window, not the threshold, is the
#     first-order lever on that axis. Both other H1 organs are suffix-pinned (warmed ADX/ATR), so
#     raising this moves the Hurst axis and the VOL_SHOCK seed depth and nothing else.
CLOSED_BAR_FETCH_MARGIN = 5
O5_H1_MIN_HISTORY_BARS = 495

# ── mark price freshness (the single universal builder requirement) ──────────────────
# The mark price is the one field the whole pipeline structurally needs (the level book
# returns UNUSABLE without it, levels/book.py:92-104), and its premiumIndex event_time
# tracks the capture clock (~now), so requiring it never drags the coherent watermark
# (contrast the 5m-lagging positioning ratios). The age ceiling is 3x the default 30s
# scan cadence (config/settings.py ``scan_interval_seconds=30``, the V2 SSOT): a mark
# older than this means the price anchor is genuinely stale, not merely between scans.
# Every other field's freshness is owned by the consuming weapon's
# StrategyFieldRequirement, so none of them are builder requirements.
_MARK_MAX_AGE_SECONDS = 90.0



logger = logging.getLogger(__name__)

def assert_no_weapon_owned_freshness_requirements(
    requirements: Tuple[FieldRequirement, ...],
) -> None:
    """Fail loudly if any weapon-owned positioning field is wired as a builder
    ``FieldRequirement`` (binance_rest.py:65-93 — I-2 call-site obligation).

    Registering one drags the coherent watermark back to its stale 5m bucket and
    truncates fresh candles / blocks every weapon (locked by
    tests/auto_trade/observe/test_lsr_requirement_contract.py). This guard rejects such
    an edit at assembly time rather than letting it degrade production silently.
    """
    weapon_owned = frozenset(WEAPON_OWNED_FRESHNESS_FIELDS)
    offenders = tuple(
        sorted(
            requirement.name
            for requirement in requirements
            if requirement.name in weapon_owned
        )
    )
    if offenders:
        raise ValueError(
            "weapon-owned freshness fields must not be builder requirements: "
            + ", ".join(offenders)
        )


def builder_requirements() -> Tuple[FieldRequirement, ...]:
    """The builder ``FieldRequirement`` tuple: mark only (the universal price anchor).

    Every other produced field rides along unassessed at the builder layer — their
    freshness is weapon-owned. The weapon-owned guard is asserted before returning so the
    contract can never drift.
    """
    requirements = (
        FieldRequirement(
            MARK_FIELD, _MARK_MAX_AGE_SECONDS, _MARK_MAX_AGE_SECONDS, required=True
        ),
    )
    assert_no_weapon_owned_freshness_requirements(requirements)
    return requirements


def _include_field(name: str, observed: Observed[object]) -> bool:
    """Whether a produced field belongs in the assembled snapshot.

    ``mark`` is always included — it is the contracted required field, so its failure
    correctly forces UNUSABLE via the requirement path. Every *uncontracted* field must
    carry a verifiable, non-future event_time or the builder's temporal-integrity guard
    (builder.py:52-60) forces the entire snapshot UNUSABLE, which would block every weapon
    on one field's transient failure. A transiently-failed positioning field should only
    abstain the weapons that require it (the requirement gate), so failed uncontracted
    fields are dropped here rather than carried as None-time placeholders.
    """
    if name == MARK_FIELD:
        return True
    return (
        observed.meta.quality is FieldQuality.VALID
        and observed.value is not None
        and observed.meta.event_time is not None
    )


def build_symbol_frame(
    source: BinancePublicRestSource,
    symbol: str,
    *,
    clock: Callable[[], Tuple[datetime, float]],
    fetch_limits: Mapping[Timeframe, int],
    conditions_dials: Optional[Mapping[str, float]] = None,
    event_window: Optional[EventWindowFact] = None,
    force_order_reader: Optional[Callable[[str, datetime], "ForceOrderRead"]] = None,
) -> SymbolSnapshot:
    """Assemble one coherent :class:`SymbolSnapshot` for ``symbol`` from public GETs.

    ``fetch_limits`` is the per-timeframe kline window (bars) the scheduler derived from the
    active arsenal + the O5 H1 floor + margin (app/scan.py::_derive_fetch_limits) — capture
    stays strategy-layer-agnostic and just fetches what it is told. ``clock`` is read
    exactly once, *after* every fetch completes, to obtain the single
    ``(captured_at, monotonic_now)`` pair for this tick — so no field's event_time can
    lead the capture clock (no lookahead) and the cache-age is well defined. Blocking
    transport I/O runs on the calling thread; the scan scheduler bridges it to asyncio.

    ``event_window`` is the symbol-INDEPENDENT macro-event reading for this frame (P2-O6), read once
    per scan tick by the caller and passed unchanged for every symbol so one frame carries one
    revision. Capture does not resolve it itself — a per-symbol resolution would let two symbols of
    the same tick disagree about the macro window (the V2 IMP-361 drift, in a new coat).
    """
    # Fetch each kline window with its transport receive clock. A bar still forming when its window
    # was RECEIVED must not be promoted to a closed bar by the later single capture clock (repaint) —
    # both the O5 H1 truncation below and the builder's candle admission cap on this receive time.
    # 안전 렌즈 S2-4 (per-timeframe isolation): an OPTIONAL window's fetch failure (the B1-added
    # M1 GET on a flaky fapi day) must degrade to an ABSENT window (the cascade abstains
    # window_absent), never invalidate the whole frame the exit lane's mark depends on. A REQUIRED
    # window's absence still fails the frame downstream at the builder requirements gate — same
    # terminal outcome, so nothing required got softer.
    fetched = {}
    for timeframe, limit in fetch_limits.items():
        try:
            fetched[timeframe] = source.klines_with_received_time(symbol, timeframe, limit)
        except Exception:  # noqa: BLE001
            logger.warning(
                "kline fetch failed symbol=%s timeframe=%s — window absent this frame",
                symbol,
                timeframe.value,
                exc_info=True,
            )
    candles = {timeframe: series for timeframe, (series, _received) in fetched.items()}
    klines_received = {
        timeframe: received for timeframe, (_series, received) in fetched.items()
    }

    produced: dict = {}
    for name, observed in source.premium_index_fields(symbol).items():
        produced[MARK_FIELD if name == _PRODUCER_MARK_FIELD else name] = observed
    produced.update(source.open_interest_field(symbol))
    produced.update(source.long_short_ratio_field(symbol))
    produced.update(source.taker_buy_sell_ratio_field(symbol))
    produced.update(source.top_long_short_ratio_field(symbol))
    produced.update(source.positioning_divergence_fields(symbol))

    # Exact funding-charge facts are optional accounting evidence.  They never pull
    # the coherent market watermark backwards and a transport/parser failure degrades
    # to an empty batch (funding accrual defers rather than pricing a past boundary with
    # the current premiumIndex value).
    try:
        funding_settlements = source.funding_rate_history(symbol)
    except Exception:  # noqa: BLE001 - optional accounting plane, fail closed
        logger.warning(
            "funding history fetch failed symbol=%s — settlement accrual deferred",
            symbol,
            exc_info=True,
        )
        funding_settlements = ()
    try:
        schedule_reader = getattr(source, "funding_schedule", None)
        funding_schedule = (
            schedule_reader(symbol, funding_settlements)
            if callable(schedule_reader)
            else None
        )
    except Exception:  # noqa: BLE001 - optional accounting plane, fail closed
        logger.warning(
            "funding schedule fetch failed symbol=%s — completeness remains unknown",
            symbol,
            exc_info=True,
        )
        funding_schedule = None

    # Funding for O5: pass the raw observation regardless of grade (classify_market_
    # conditions handles a non-VALID sample by not firing DERIVATIVE_DISLOCATION), so the
    # overlay decision is independent of whether funding is kept in the snapshot fields.
    funding_observed = produced.get(FUNDING_FIELD)

    captured_at, monotonic_now = clock()
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise ValueError("clock captured_at must be timezone-aware")

    fields = {
        name: observed
        for name, observed in produced.items()
        if _include_field(name, observed)
    }

    requirements = builder_requirements()
    watermark = coherent_watermark(fields, requirements, captured_at)
    # Same bound the builder applies to H1 (min of the watermark and the H1 receive clock) so the
    # H1 handed to the O5 classifier stays byte-identical to the H1 the snapshot stores.
    h1_received = klines_received.get(Timeframe.H1)
    h1_bound = watermark if h1_received is None else min(watermark, h1_received)
    truncated_h1: Tuple[CandleBar, ...] = tuple(
        candle
        for candle in candles.get(Timeframe.H1, ())
        if candle.close_time <= h1_bound
    )

    # B1 (2026-07-27): the cascade judgment, computed HERE because this is where the truncated
    # closed-bar windows live — the same watermark discipline as the H1 the O5 classifier gets.
    # Absent M1/M15 windows or an unwired collector degrade to an abstaining fact with a reason,
    # never a silent inactive overlay.
    liquidation_cascade = None
    if force_order_reader is not None:
        try:
            force_order_read = force_order_reader(symbol, captured_at)
        except Exception:  # noqa: BLE001 — an observation reader never aborts capture
            logger.warning("force-order read failed symbol=%s", symbol, exc_info=True)
            force_order_read = None
        m1_received = klines_received.get(Timeframe.M1)
        m1_bound = watermark if m1_received is None else min(watermark, m1_received)
        truncated_m1 = tuple(
            candle
            for candle in candles.get(Timeframe.M1, ())
            if candle.close_time <= m1_bound
        )
        m15_received = klines_received.get(Timeframe.M15)
        m15_bound = watermark if m15_received is None else min(watermark, m15_received)
        truncated_m15 = tuple(
            candle
            for candle in candles.get(Timeframe.M15, ())
            if candle.close_time <= m15_bound
        )
        liquidation_cascade = classify_liquidation_cascade(
            force_order_read,
            candles_1m=truncated_m1,
            # PINNED window (퀀트 S2-2): the last CASCADE_ATR15_WINDOW_BARS bars only, so the
            # yardstick does not drift with the arsenal's M15 requirement (replay-stable).
            atr_15m=warmed_wilder_atr(
                truncated_m15[-CASCADE_ATR15_WINDOW_BARS:], CASCADE_ATR15_PERIOD
            )
            if truncated_m15
            else None,
            captured_at=captured_at,
        )

    # O5 wiring contract: (1) closed H1 truncated to the coherent watermark only,
    # (2) the injected fixed-length window fetched every frame (fetch_limits), and
    # (3) funding passed as the per-interval fraction (lastFundingRate, unscaled).
    market_conditions = classify_market_conditions(
        candles_1h=truncated_h1,
        funding=funding_observed,
        captured_at=captured_at,
        dials=conditions_dials,
        event_window=event_window,
        liquidation_cascade=liquidation_cascade,
    )

    return build_symbol_snapshot(
        symbol=symbol,
        fields=fields,
        candles=candles,
        requirements=requirements,
        market_conditions=market_conditions,
        captured_at=captured_at,
        monotonic_now=monotonic_now,
        klines_received_times=klines_received,
        funding_settlements=funding_settlements,
        funding_schedule=funding_schedule,
    )


__all__ = [
    "CLOSED_BAR_FETCH_MARGIN",
    "MARK_FIELD",
    "O5_H1_MIN_HISTORY_BARS",
    "assert_no_weapon_owned_freshness_requirements",
    "build_symbol_frame",
    "builder_requirements",
]
