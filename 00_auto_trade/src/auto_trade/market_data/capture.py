"""Single-symbol SymbolSnapshot assembly — the I-2 production capture call-site.

This is the seam that turns injected public GET responses into one coherent
:class:`SymbolSnapshot`: fetch the fixed per-timeframe kline windows, call the five
core/derived field producers, wire the O5 market-condition classifier over the same
watermark-truncated closed H1 window the builder will store, and mint the snapshot.

Two cross-boundary reconciliations live here (both documented, both locked by tests):

1. Field naming (O2 slice-19 deferred coder D-item). The producer emits the price
   anchor as ``mark_price`` (binance_rest.py ``CORE_FIELD_NAMES``), but every real
   downstream consumer — the level book (levels/book.py:92-104), the weapon blueprints,
   the entry trigger/watcher, the portfolio reducer — reads ``snapshot.fields["mark"]``.
   The assembly is the single place that reconciles the two: the producer's
   ``mark_price`` is stored under the canonical snapshot key ``mark``.

2. Consumer-owned freshness.  Every produced scalar has a policy in
   ``observe/source_fields.py``, but only mark is universal/coherent.  Registering a lagged
   consumer-owned field as a *builder* ``FieldRequirement`` would drag the watermark back
   and evict fresh candles. ``assert_no_weapon_owned_freshness_requirements`` retains the
   positioning-specific regression guard; registry completeness locks the broader rule.

Deferred to the I-3/I-4 mutation lane (surfaced here so the follow-up owner sees them):

- Entry-lane ``mark.meta.quality`` trust. ``mark`` is the one required builder field, so a
  STALE mark forces the snapshot non-HEALTHY and the materializer DEFERs. But a mark that
  is VALID-yet-borderline-fresh (inside the 90s age ceiling below) is trusted as-is by any
  downstream entry-lane consumer that reads ``mark.meta.quality`` directly. Re-asserting
  mark freshness against the *entry* clock (not just the capture clock) is an I-3/I-4
  obligation, not this observe seam's.
- Mark age is injected by ScanPipeline from the live scan cadence and capped by the central
  policy. Direct capture callers retain the policy cap default for deterministic fixtures.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Callable, Mapping, Optional, Sequence, Tuple

if TYPE_CHECKING:  # pragma: no cover - typing only (keeps observe free of an infra import at runtime)
    from auto_trade.storage.candle_history import CandleHistoryPort

from auto_trade.market_data.builder import build_symbol_snapshot, coherent_watermark
from auto_trade.market_data.conditions import classify_market_conditions
from auto_trade.market_data.cascade import (
    CASCADE_ATR15_PERIOD,
    CASCADE_ATR15_WINDOW_BARS,
    classify_liquidation_cascade,
)
from auto_trade.market_data.event_window import EventWindowFact
import logging
import math
import time

from auto_trade.market_data.indicators import warmed_wilder_atr
from auto_trade.market_data.sources.binance_ws import ForceOrderRead
from auto_trade.market_data.health import FieldRequirement, describe_field_fault
from auto_trade.market_data.models import (
    CandleBar,
    SymbolSnapshot,
    Timeframe,
    candle_admission_bound,
)
from auto_trade.market_data.orderbook_imbalance import (
    OBI_DEPTH_LIMIT,
    REASON_FETCH_FAILED as OBI_REASON_FETCH_FAILED,
    REASON_DERIVATION_FAILED as OBI_REASON_DERIVATION_FAILED,
    build_orderbook_imbalance,
    unavailable as obi_unavailable,
)
from auto_trade.market_data.quality import FieldQuality, Observed
from auto_trade.market_data.source_fields import (
    INDEX_PRICE_FIELD,
    MARK_FIELD,
    PRODUCER_MARK_FIELD,
    SOURCE_FIELD_POLICIES,
    field_freshness_policy,
)
from auto_trade.market_data.sources.binance_rest import (
    BinancePublicRestSource,
)
from auto_trade.market_data.sources.base import CooldownRequired


# Producer field name -> canonical snapshot field name (D-item reconciliation, above).
# The names themselves live beside the central per-field freshness registry.
_PRODUCER_MARK_FIELD = PRODUCER_MARK_FIELD
FUNDING_FIELD = "funding_rate"
_TAKER_FIELD = "taker_buy_sell_ratio"
_OI_FIELD = "open_interest"
#: Snapshot field -> U4 kinetics tick series it is the NEWEST observation of. The durable
#: history the reader supplies always stops one tick short (this frame's flow row is written
#: AFTER capture returns), so without this the level a consumer reads from the kinetics block
#: would disagree with the level it reads from ``snapshot.fields`` on the very same frame.
_KINETICS_LIVE_FIELDS = {
    _OI_FIELD: "open_interest",
    _TAKER_FIELD: "taker_ratio",
    FUNDING_FIELD: "funding_estimated",
}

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
# U9-b1 성능 계측 임계 — 한 TF 의 (동기화 + 창 읽기)가 이보다 오래 걸리면 WARNING.
# 스캔 틱 예산(40s)을 6TF x 심볼이 나눠 쓰므로, TF 당 0.5s 를 넘기 시작하면 그 자체가 사건이다.
CANDLE_HISTORY_SLOW_SECONDS = 0.5

logger = logging.getLogger(__name__)

def assert_no_weapon_owned_freshness_requirements(
    requirements: Tuple[FieldRequirement, ...],
) -> None:
    """Fail loudly if any weapon-owned positioning field is wired as a builder
    ``FieldRequirement`` (binance_rest.py:65-93 — I-2 call-site obligation).

    Registering one drags the coherent watermark back to its stale 5m bucket and
    truncates fresh candles / blocks every weapon (locked by
    tests/auto_trade/market_data/test_lsr_requirement_contract.py). This guard rejects such
    an edit at assembly time rather than letting it degrade production silently.
    """
    # The legacy positioning tuple remains a compatibility export, but D8 broadens
    # the guard to every registry member that is not the universal coherent anchor.
    weapon_owned = frozenset(
        name for name, policy in SOURCE_FIELD_POLICIES.items() if not policy.coherent_required
    )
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


def builder_requirements(
    mark_max_age_seconds: Optional[float] = None,
) -> Tuple[FieldRequirement, ...]:
    """The builder ``FieldRequirement`` tuple: mark only (the universal price anchor).

    Every other produced field rides along unassessed at the builder layer — their
    freshness is weapon-owned. The weapon-owned guard is asserted before returning so the
    contract can never drift.
    """
    policy = field_freshness_policy(MARK_FIELD)
    max_age = (
        policy.max_event_age_seconds
        if mark_max_age_seconds is None
        else float(mark_max_age_seconds)
    )
    if not math.isfinite(max_age) or max_age <= 0.0 or max_age > policy.max_event_age_seconds:
        raise ValueError(
            "mark_max_age_seconds must be positive and no greater than the policy ceiling"
        )
    requirements = (
        FieldRequirement(
            MARK_FIELD, max_age, max_age, required=True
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


def dropped_field_reasons(
    produced: Mapping[str, Observed[object]], *, captured_at: datetime
) -> Tuple[Tuple[str, str], ...]:
    """``(field, why)`` for every produced field :func:`_include_field` will drop (D-5).

    The drop itself is correct (see :func:`_include_field`), but it was also SILENT: a
    positioning endpoint could fail on every tick for days and the only trace was the field's
    absence, which reads downstream as "this weapon has no opinion" rather than "we never saw
    the data". Absence and failure are different facts and a census cannot tell them apart after
    the fact, so the reason is captured HERE, before the value is discarded.

    Reasons come from :func:`observe.health.describe_field_fault` — the same vocabulary the
    health-report path already uses, so a drop reads identically to a graded fault (no second
    private dialect). Sorted for a stable log line.

    Deliberately NOT a health input: the returned tuple is pure evidence. The snapshot's health
    grade, the requirement gate, the watermark and every entry decision are byte-identical with
    or without this call — instrumenting a failure must not become a new way to fail.
    """
    return tuple(
        sorted(
            (name, describe_field_fault(observed, now=captured_at))
            for name, observed in produced.items()
            if not _include_field(name, observed)
        )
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
    trend_ema_periods: Optional[Mapping[Timeframe, Sequence[int]]] = None,
    mark_max_age_seconds: Optional[float] = None,
    kinetics_history_reader: Optional[
        Callable[[str, datetime], Mapping[str, Sequence[Tuple[float, Optional[float]]]]]
    ] = None,
    candle_history: Optional["CandleHistoryPort"] = None,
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
    #
    # U9-b1: when a durable candle history is wired the window comes from THAT store —
    # ``sync`` pulls only the bars closed since the last stored one (plus the revision
    # re-fetch), and ``window`` serves the last ``limit`` CLOSED bars from disk. The REST
    # window of a single ``limit`` can never hold the horizon policy's L windows (15m 3주 =
    # 2,016봉), and re-fetching them every tick would burn weight 5 per timeframe per symbol.
    # The isolation contract is UNCHANGED: a failed sync = that timeframe's window is ABSENT
    # this frame (never a stale stored window served as fresh — no silent fallback).
    fetched = {}
    for timeframe, limit in fetch_limits.items():
        try:
            if candle_history is None:
                fetched[timeframe] = source.klines_with_received_time(symbol, timeframe, limit)
            else:
                started = time.monotonic()
                report = candle_history.sync(symbol, timeframe, source=source, bars=limit)
                window = candle_history.window(
                    symbol, timeframe, bars=limit, as_of=report.received_at
                )
                elapsed = time.monotonic() - started
                if elapsed > CANDLE_HISTORY_SLOW_SECONDS:
                    logger.warning(
                        "slow candle history symbol=%s timeframe=%s elapsed=%.3fs "
                        "limit=%d served=%d",
                        symbol, timeframe.value, elapsed, report.requested_limit,
                        len(window.bars),
                    )
                if window.reason is not None:
                    # 부족은 조용히 넘기지 않는다 — 서빙 상한 = 보유량이고, 그 사실을 말한다.
                    logger.info(
                        "candle history short symbol=%s %s", symbol, window.reason
                    )
                if not window.bars or window.received_at is None:
                    raise ValueError(
                        f"candle history served no closed bars for {symbol} {timeframe.value}"
                    )
                fetched[timeframe] = (window.bars, window.received_at)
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
    produced.update(source.taker_buy_sell_ratio_field(symbol))
    # D-2 (2026-09-05): ONE GET per ratio endpoint. ``long_short_ratio`` and the
    # ``crowd_top_divergence`` pair both read /globalLongShortAccountRatio, and calling
    # ``long_short_ratio_field`` (limit=1) beside ``positioning_divergence_fields`` (limit=288)
    # requested that endpoint TWICE per symbol per tick for the same bucket — the limit=1 row is
    # by construction ``rows[-1]`` of the 288 window. ``positioning_fields`` derives both from one
    # fetch with byte-identical grading (see its docstring for the single pathological difference).
    # U4: take the 288-row LSR windows the SAME responses already carry (zero extra GETs) when the
    # source exposes them. Duck-typed on purpose — an injected/legacy source that only implements
    # ``positioning_fields`` keeps working byte-identically and simply contributes no window.
    positioning_windows: dict = {}
    positioning_with_windows = getattr(source, "positioning_fields_with_windows", None)
    if callable(positioning_with_windows):
        positioning_fields, positioning_windows = positioning_with_windows(symbol)
        produced.update(positioning_fields)
    else:
        produced.update(source.positioning_fields(symbol))

    # U4: the venue's OWN open-interest history (one extra public GET per symbol per tick — the
    # budget the slice was allowed). It replaces self-accumulated tick samples as the OI kinetics
    # input when it arrives, because a restart or a degraded tick leaves gaps the venue does not
    # have. Optional and duck-typed: a source without the producer, or a failed fetch, simply keeps
    # the durable tick samples (absent history, never a fabricated one). A cooldown still
    # propagates — the whole symbol batch is the retry unit, not this one call.
    open_interest_history: Tuple[Tuple[datetime, float], ...] = ()
    history_reader = getattr(source, "open_interest_history", None)
    if callable(history_reader):
        try:
            open_interest_history = tuple(history_reader(symbol))
        except CooldownRequired:
            raise
        except Exception:  # noqa: BLE001 — optional observation plane, fail closed
            logger.warning("open interest history fetch failed symbol=%s", symbol, exc_info=True)
            open_interest_history = ()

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

    # D6 samples every configured symbol independently of opportunity/position state. Reusing
    # entry/manage depth would select only fired setups and bias the census. This optional public
    # snapshot never invalidates the coherent mark frame: failure becomes a typed unavailable fact.
    #
    # WS-FIRST CENSUS (2026-09-05 관측 밀도 슬라이스). The band this census measures is a PRICE
    # distance (+-10bp), but a REST ``depth`` request buys a LEVEL COUNT, and on a fine-tick symbol
    # 500 levels span ~4.5bp — so BTC graded ``depth_band_truncated`` structurally
    # (orderbook_imbalance.py:17-32). When the public depth-diff plane holds a SYNCHRONIZED local
    # book for this symbol it is a FULL book, so the band is measurable instead of truncated. The
    # seam is a duck-typed reader on the source (``observe/sources/binance_streams.py``
    # ``StreamBackedPublicSource.local_book_census``): a source without it, or a book that is not
    # synced, returns nothing and the REST GET below runs exactly as before — the census keeps ONE
    # band definition and ONE fact shape, only the book it measures gets deeper.
    depth_snapshot = None
    depth_source = "none"   # provenance recorded on the fact (models.OBI_SOURCES)
    depth_book_kind = "unavailable"
    depth_sync_state = "unavailable"
    depth_gap_count = 0
    depth_resync_count = 0
    local_book_status = getattr(source, "local_book_status", None)
    if callable(local_book_status):
        try:
            status = local_book_status(symbol)
            depth_sync_state = status.state.value
            depth_gap_count = status.gap_count
            depth_resync_count = status.resync_count
        except Exception:  # noqa: BLE001
            logger.warning("local book status read failed symbol=%s", symbol, exc_info=True)
    local_book_census = getattr(source, "local_book_census", None)
    if callable(local_book_census):
        try:
            depth_snapshot = local_book_census(symbol)
            if depth_snapshot is not None:
                depth_source = "local_book"
                depth_book_kind = "incremental_local_book"
                depth_sync_state = "synced"
        except Exception:  # noqa: BLE001 — the observation plane never pre-empts the REST path
            logger.warning("local book census failed symbol=%s", symbol, exc_info=True)
            depth_snapshot = None
    if depth_snapshot is None:
        try:
            depth_snapshot = source.depth(symbol, OBI_DEPTH_LIMIT)
            depth_source = "rest_depth"
            depth_book_kind = "partial_snapshot"
            if depth_sync_state == "unavailable":
                depth_sync_state = "snapshot_only"
        except CooldownRequired:
            raise
        except Exception:  # noqa: BLE001 — optional observation plane, fail closed
            logger.warning("depth census fetch failed symbol=%s", symbol, exc_info=True)
            depth_snapshot = None

    # Funding for O5: pass the raw observation regardless of grade (classify_market_
    # conditions handles a non-VALID sample by not firing DERIVATIVE_DISLOCATION), so the
    # overlay decision is independent of whether funding is kept in the snapshot fields.
    funding_observed = produced.get(FUNDING_FIELD)

    captured_at, monotonic_now = clock()
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise ValueError("clock captured_at must be timezone-aware")
    if depth_snapshot is None:
        orderbook_imbalance = obi_unavailable(
            symbol, captured_at, OBI_REASON_FETCH_FAILED, requested_limit=OBI_DEPTH_LIMIT,
            source="none",
            book_kind="unavailable", sync_state=depth_sync_state,
            gap_count=depth_gap_count, resync_count=depth_resync_count,
        )
    else:
        try:
            orderbook_imbalance = build_orderbook_imbalance(
                symbol,
                depth_snapshot,
                as_of=captured_at,
                requested_limit=OBI_DEPTH_LIMIT,
                source=depth_source,
                book_kind=depth_book_kind,
                sync_state=depth_sync_state,
                gap_count=depth_gap_count,
                resync_count=depth_resync_count,
            )
        except (ArithmeticError, ValueError):
            logger.warning("depth census derivation failed symbol=%s", symbol, exc_info=True)
            orderbook_imbalance = obi_unavailable(
                symbol,
                captured_at,
                OBI_REASON_DERIVATION_FAILED,
                book=depth_snapshot,
                requested_limit=OBI_DEPTH_LIMIT,
                source=depth_source,
                book_kind=depth_book_kind,
                sync_state=depth_sync_state,
                gap_count=depth_gap_count,
                resync_count=depth_resync_count,
            )

    undeclared = set(produced) - set(SOURCE_FIELD_POLICIES)
    if undeclared:
        raise RuntimeError(
            "produced snapshot fields have no freshness policy: "
            + ", ".join(sorted(undeclared))
        )
    # D-5: name the drops BEFORE discarding them — a silently absent field is
    # indistinguishable downstream from a field nobody asked for. Evidence only; the
    # ``fields`` mapping and therefore every health/requirement/watermark outcome below is
    # unchanged by this block.
    dropped = dropped_field_reasons(produced, captured_at=captured_at)
    if dropped:
        logger.warning(
            "snapshot fields dropped symbol=%s %s",
            symbol,
            "; ".join(f"{name}={reason}" for name, reason in dropped),
        )
    fields = {
        name: observed
        for name, observed in produced.items()
        if _include_field(name, observed)
    }

    requirements = builder_requirements(mark_max_age_seconds)
    watermark = coherent_watermark(fields, requirements, captured_at)
    # Same bound the builder applies to H1 (min of the watermark and the H1 receive clock) so the
    # H1 handed to the O5 classifier stays byte-identical to the H1 the snapshot stores.
    h1_bound = candle_admission_bound(watermark, klines_received.get(Timeframe.H1))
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
        m1_bound = candle_admission_bound(watermark, klines_received.get(Timeframe.M1))
        truncated_m1 = tuple(
            candle
            for candle in candles.get(Timeframe.M1, ())
            if candle.close_time <= m1_bound
        )
        m15_bound = candle_admission_bound(watermark, klines_received.get(Timeframe.M15))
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
    # (4) D-4: the H1 admission bound travels WITH the window it bounds. The classifier judges
    # its own input's staleness against the instant that window was observable — the same bound
    # that decided which bars it carries (models.candle_admission_bound) — never against
    # captured_at, which is read after every later GET and would charge the frame's own assembly
    # latency to the feed (models.py:234-245).
    market_conditions = classify_market_conditions(
        candles_1h=truncated_h1,
        funding=funding_observed,
        captured_at=captured_at,
        dials=conditions_dials,
        event_window=event_window,
        liquidation_cascade=liquidation_cascade,
        h1_observed_at=h1_bound,
    )

    # U4 kinetics input. The durable PIT history (OI / taker / funding-estimate / OBI / basis) is
    # read here, AFTER the capture clock exists, so the reader can apply this frame's own decision
    # cutoff — a row committed after ``captured_at`` must be invisible to it. Fail-soft: a history
    # read that fails costs the frame its change-rates, never its mark. The in-tick positioning
    # windows are merged on top (they came from this frame's own responses and cost nothing).
    kinetics_tick_series: dict = {}
    if kinetics_history_reader is not None:
        try:
            kinetics_tick_series.update(kinetics_history_reader(symbol, captured_at) or {})
        except Exception:  # noqa: BLE001 — an observation reader never aborts capture
            logger.warning("kinetics history read failed symbol=%s", symbol, exc_info=True)
    for name, window in positioning_windows.items():
        kinetics_tick_series[name] = tuple(
            (event_time.timestamp(), value) for event_time, value in window
        )
    if open_interest_history:
        kinetics_tick_series["open_interest"] = tuple(
            (event_time.timestamp(), value)
            for event_time, value in open_interest_history
            if event_time <= captured_at
        )
    # This frame's OWN observations, appended as the newest point of each series. Each carries its
    # SOURCE event time — the same coordinate the durable rows are deduplicated on — so a point the
    # history already holds collapses rather than counting twice, and a genuinely new bucket extends
    # the series. Only fields that survived the quality/temporal gate above are used.
    for field_name, series_name in _KINETICS_LIVE_FIELDS.items():
        observed = fields.get(field_name)
        if observed is None or observed.value is None or observed.meta.event_time is None:
            continue
        if observed.meta.quality is not FieldQuality.VALID:
            continue
        kinetics_tick_series[series_name] = tuple(kinetics_tick_series.get(series_name, ())) + (
            (observed.meta.event_time.timestamp(), float(observed.value)),
        )
    # The two series with no flow column of their own: both are recorded per tick on the
    # observation-snapshot plane against the coherent WATERMARK, so the live point uses the same
    # coordinate rather than a second clock the history would not line up with.
    mark_observed = fields.get(MARK_FIELD)
    index_observed = fields.get(INDEX_PRICE_FIELD)
    if (
        mark_observed is not None and index_observed is not None
        and mark_observed.meta.quality is FieldQuality.VALID
        and index_observed.meta.quality is FieldQuality.VALID
        and isinstance(index_observed.value, (int, float))
        and float(index_observed.value) > 0
    ):
        # The SAME definition the source catalog registers as ``basis_fraction`` — one formula.
        kinetics_tick_series["basis"] = tuple(kinetics_tick_series.get("basis", ())) + (
            (
                watermark.timestamp(),
                (float(mark_observed.value) - float(index_observed.value))
                / float(index_observed.value),
            ),
        )
    if (
        orderbook_imbalance is not None
        and orderbook_imbalance.usable
        and orderbook_imbalance.imbalance is not None
    ):
        kinetics_tick_series["orderbook_imbalance"] = tuple(
            kinetics_tick_series.get("orderbook_imbalance", ())
        ) + ((watermark.timestamp(), float(orderbook_imbalance.imbalance)),)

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
        orderbook_imbalance=orderbook_imbalance,
        trend_ema_periods=trend_ema_periods,
        kinetics_tick_series=kinetics_tick_series,
    )


__all__ = [
    "CANDLE_HISTORY_SLOW_SECONDS",
    "CLOSED_BAR_FETCH_MARGIN",
    "MARK_FIELD",
    "O5_H1_MIN_HISTORY_BARS",
    "assert_no_weapon_owned_freshness_requirements",
    "build_symbol_frame",
    "builder_requirements",
    "dropped_field_reasons",
]
