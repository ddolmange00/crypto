"""Deterministic public-book shadow fills with no network effect capability."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Tuple

from auto_trade.execution.lifecycle import ExecutionEvent, ExecutionProjection, ExecutionStatus
from auto_trade.execution.models import ApprovedOrder, OrderAction, OrderKind, WorkingType
from auto_trade.market_data.models import CandleBar, validate_closed_candles
from auto_trade.strategies.models import Side


# v2 (2026-07-27, B4 S2-1): the fill model changed — λ adverse move + carried taker fee on the
# FILLED leg. The version token partitions pre-λ and post-λ protective closes for 09 (same
# economics regime = same cohort) and guards event-id identity across the model change.
_PROTECTIVE_TRIGGER_MODEL_VERSION = "protective-trigger-v2"


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _source_sequence(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("source_sequence must be a positive integer")
    return value


@dataclass(frozen=True)
class PublicTrade:
    symbol: str
    trade_id: str
    price: float
    quantity: float
    event_time: datetime
    source_sequence: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        object.__setattr__(self, "trade_id", _text(self.trade_id, "trade_id"))
        if not math.isfinite(self.price) or self.price <= 0:
            raise ValueError("trade price must be finite and positive")
        if not math.isfinite(self.quantity) or self.quantity <= 0:
            raise ValueError("trade quantity must be finite and positive")
        _aware(self.event_time, "event_time")
        _source_sequence(self.source_sequence)

    @property
    def source_id(self) -> str:
        return f"trade:{self.trade_id}"

    @property
    def observed_at(self) -> datetime:
        return self.event_time


@dataclass(frozen=True)
class PublicCandle:
    symbol: str
    source_frame_id: str
    candle: CandleBar
    coherent_watermark: datetime
    source_sequence: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        object.__setattr__(
            self,
            "source_frame_id",
            _text(self.source_frame_id, "source_frame_id"),
        )
        if not isinstance(self.candle, CandleBar):
            raise ValueError("candle must be a CandleBar")
        _aware(self.coherent_watermark, "coherent_watermark")
        validate_closed_candles((self.candle,), watermark=self.coherent_watermark)
        _source_sequence(self.source_sequence)

    @property
    def source_id(self) -> str:
        return (
            f"candle:{self.source_frame_id}:{self.candle.open_time.isoformat()}:"
            f"{self.candle.close_time.isoformat()}"
        )

    @property
    def observed_at(self) -> datetime:
        return self.candle.close_time


@dataclass(frozen=True)
class ProtectivePositionSnapshot:
    scenario_id: str
    leg_id: str
    symbol: str
    side: Side
    quantity: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "scenario_id", _text(self.scenario_id, "scenario_id"))
        object.__setattr__(self, "leg_id", _text(self.leg_id, "leg_id"))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        if not isinstance(self.side, Side):
            raise ValueError("position side must be LONG or SHORT")
        if not math.isfinite(self.quantity) or self.quantity <= 0:
            raise ValueError("position quantity must be finite and positive")


@dataclass(frozen=True)
class ShadowLevel:
    price: float
    quantity: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.price) or self.price <= 0:
            raise ValueError("shadow level price must be finite and positive")
        if not math.isfinite(self.quantity) or self.quantity <= 0:
            raise ValueError("shadow level quantity must be finite and positive")


@dataclass(frozen=True)
class ShadowBook:
    bids: Tuple[ShadowLevel, ...]
    asks: Tuple[ShadowLevel, ...]
    source_frame_id: str
    # Coherent-field watermark: when this depth snapshot was captured. A fill
    # simulated against a book captured AFTER order acceptance would inject future
    # liquidity into a past decision (lookahead), so the fill simulators fail
    # closed on ``as_of > accepted_at`` (R6 discipline extended to the book).
    as_of: datetime

    def __post_init__(self) -> None:
        bids = tuple(self.bids)
        asks = tuple(self.asks)
        if not bids or not asks:
            raise ValueError("shadow book requires both bid and ask depth")
        if any(left.price < right.price for left, right in zip(bids, bids[1:])):
            raise ValueError("bids must be sorted descending")
        if any(left.price > right.price for left, right in zip(asks, asks[1:])):
            raise ValueError("asks must be sorted ascending")
        if bids[0].price >= asks[0].price:
            raise ValueError("shadow book is crossed")
        if not self.source_frame_id.strip():
            raise ValueError("source frame id must be non-empty")
        _aware(self.as_of, "as_of")
        object.__setattr__(self, "bids", bids)
        object.__setattr__(self, "asks", asks)

    @property
    def content_digest(self) -> str:
        payload = {
            "source_frame_id": self.source_frame_id,
            "as_of": self.as_of.isoformat(),
            "bids": [(item.price, item.quantity) for item in self.bids],
            "asks": [(item.price, item.quantity) for item in self.asks],
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()


@dataclass(frozen=True)
class ShadowFill:
    requested_quantity: float
    filled_quantity: float
    unfilled_quantity: float
    average_fill_price: float
    filled_notional: float
    fee_quote: float
    # Execution-cost convention: positive = adverse to us (taker pays up walking
    # the book). X7 maker 쪽은 signed worst_markout_bps(PassiveTapeState — 음수=불리)
    # 를 들고 있으므로 09 는 max(0, -markout) 으로 같은 부호 관례에 맞춰 소비한다.
    slippage_bps: float
    source_frame_id: str
    benchmark_price: float
    book_digest: str
    # E-6 (2026-09-03 관측 갭): 이 체결을 만든 북의 top-of-book. ``slippage_bps`` 는
    # ``benchmark_price``(=밴드 reference) 대비라서 "시장이 선언 좌표에서 얼마나 벗어났나"를
    # 재는 값이지 실행 슬리피지가 아니다 — 두 성분(시장 변위 = best quote - benchmark,
    # 실행분 = 체결가 - best quote)은 이 두 필드가 있어야 사후 분리된다. ``ShadowBook`` 이
    # 양쪽 depth 비어있음·crossed 를 거부하므로 taker 경로에서는 항상 채워진다.
    book_best_bid: float
    book_best_ask: float

    @property
    def partial(self) -> bool:
        return 0 < self.filled_quantity < self.requested_quantity


def simulate_aggressive_fill(
    *,
    side: Side,
    requested_quantity: float,
    reference_price: float,
    book: ShadowBook,
    accepted_at: datetime,
    taker_fee_rate: float,
    latency_adverse_move_bps: float,
) -> ShadowFill:
    for name, value in (
        ("requested_quantity", requested_quantity),
        ("reference_price", reference_price),
    ):
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive")
    _aware(accepted_at, "accepted_at")
    if book.as_of > accepted_at:
        raise ValueError("shadow book as_of cannot follow order acceptance (lookahead)")
    if not math.isfinite(taker_fee_rate) or not 0 <= taker_fee_rate < 1:
        raise ValueError("taker fee rate must be in [0, 1)")
    if not math.isfinite(latency_adverse_move_bps) or latency_adverse_move_bps < 0:
        raise ValueError("latency adverse move must be finite and non-negative")

    levels = book.asks if side is Side.LONG else book.bids
    adverse_multiplier = (
        1 + latency_adverse_move_bps / 10_000
        if side is Side.LONG
        else 1 - latency_adverse_move_bps / 10_000
    )
    if adverse_multiplier <= 0:
        raise ValueError("latency adverse move produces a non-positive price")

    remaining = requested_quantity
    notional = 0.0
    filled = 0.0
    for level in levels:
        take = min(remaining, level.quantity)
        if take <= 0:
            break
        effective_price = level.price * adverse_multiplier
        notional += take * effective_price
        filled += take
        remaining -= take
        if remaining <= 1e-15:
            remaining = 0.0
            break
    if filled <= 0:
        raise ValueError("visible depth produced no fill")
    average = notional / filled
    slippage = (
        (average / reference_price - 1) * 10_000
        if side is Side.LONG
        else (1 - average / reference_price) * 10_000
    )
    return ShadowFill(
        requested_quantity=requested_quantity,
        filled_quantity=filled,
        unfilled_quantity=remaining,
        average_fill_price=average,
        filled_notional=notional,
        fee_quote=notional * taker_fee_rate,
        slippage_bps=slippage,
        source_frame_id=book.source_frame_id,
        benchmark_price=reference_price,
        book_digest=book.content_digest,
        book_best_bid=book.bids[0].price,
        book_best_ask=book.asks[0].price,
    )


def _position_side(order: ApprovedOrder) -> Side:
    return Side.SHORT if order.side is Side.LONG else Side.LONG


def _trigger_fill_price(
    order: ApprovedOrder,
    source: PublicTrade | PublicCandle,
) -> float | None:
    if order.order_kind is OrderKind.STOP_MARKET:
        trigger_price = order.stop_price
    elif order.order_kind is OrderKind.TAKE_PROFIT_MARKET:
        trigger_price = order.take_profit_price
    else:
        raise ValueError("protective trigger simulator requires STOP/TP market orders")
    if trigger_price is None:
        raise ValueError("protective trigger price is unavailable")

    sell_close = order.side is Side.SHORT
    stop = order.order_kind is OrderKind.STOP_MARKET
    triggers_below = (stop and sell_close) or (not stop and not sell_close)
    if isinstance(source, PublicTrade):
        crossed = source.price <= trigger_price if triggers_below else source.price >= trigger_price
        if not crossed:
            return None
        # Stops keep the through price (worse fill = conservative). A TP gap
        # or outlier print through the target would fill BETTER than the
        # target — crediting that windfall inflates net-R and contaminates
        # cell graduation, so TP fills clamp to the trigger price.
        return source.price if stop else trigger_price

    candle = source.candle
    crossed = candle.low <= trigger_price if triggers_below else candle.high >= trigger_price
    if not crossed:
        return None
    open_through = candle.open <= trigger_price if triggers_below else candle.open >= trigger_price
    if not open_through:
        return trigger_price
    return candle.open if stop else trigger_price


def _opened_through(order: ApprovedOrder, source: PublicTrade | PublicCandle) -> bool:
    """True when a CANDLE opened already beyond this order's trigger (a gap-through open).

    Only meaningful for candles (a point trade has no open/gap concept). Mirrors the
    ``open_through`` branch of ``_trigger_fill_price``: the open is on the filled side of the
    trigger, so the order would have filled at the open before any later intrabar print.
    """
    if not isinstance(source, PublicCandle):
        return False
    if order.order_kind is OrderKind.STOP_MARKET:
        trigger_price = order.stop_price
    elif order.order_kind is OrderKind.TAKE_PROFIT_MARKET:
        trigger_price = order.take_profit_price
    else:
        return False
    if trigger_price is None:
        return False
    sell_close = order.side is Side.SHORT
    stop = order.order_kind is OrderKind.STOP_MARKET
    triggers_below = (stop and sell_close) or (not stop and not sell_close)
    open_price = source.candle.open
    return open_price <= trigger_price if triggers_below else open_price >= trigger_price


def _event_id(
    order: ApprovedOrder,
    source: PublicTrade | PublicCandle,
    status: ExecutionStatus,
) -> str:
    identity = "|".join(
        (
            _PROTECTIVE_TRIGGER_MODEL_VERSION,
            source.source_id,
            order.client_order_id,
            status.value,
        )
    )
    return f"shadow-{hashlib.sha256(identity.encode()).hexdigest()[:32]}"


def _execution_event(
    order: ApprovedOrder,
    projection: ExecutionProjection,
    source: PublicTrade | PublicCandle,
    status: ExecutionStatus,
    *,
    fill_price: float | None = None,
    fill_quantity: float | None = None,
    fee_quote: float | None = None,
    liquidity_role: str | None = None,
    available_at: datetime | None = None,
    slippage_bps: float | None = None,
    source_frame_id: str | None = None,
    book_observed_at: datetime | None = None,
    book_available_at: datetime | None = None,
    benchmark_price: float | None = None,
    book_digest: str | None = None,
) -> ExecutionEvent:
    filled = status is ExecutionStatus.FILLED
    if filled != (fill_price is not None and fill_quantity is not None):
        raise ValueError("fill price and quantity must exist exactly for FILLED events")
    event_id = _event_id(order, source, status)
    exchange_order_id = projection.exchange_order_id
    # Per-leg observed_at monotonicity under BACKDATED sources (the gap back-fill replays hours-old
    # bars). The FILLED leg keeps the bar's own instant — the activation gate guarantees the bar
    # opened at/after that leg's ``last_observed_at``, so a fill can never regress. A sibling
    # CANCELED/REJECTED leg has NO such guarantee: an 08 re-arm minted it with a wall-clock
    # ``observed_at`` that may follow the replayed bar, and stamping the cancel at the old bar
    # would trip the projection's "observed_at cannot regress" guard — failing the WHOLE close
    # batch every tick, forever (the cancel is mandatory batch material). The cancel is OCO
    # bookkeeping, not a market fact of that bar, so it is clamped to the leg's own clock.
    observed_at = source.observed_at
    if not filled and projection.last_observed_at is not None:
        observed_at = max(observed_at, projection.last_observed_at)
    return ExecutionEvent(
        event_id=event_id,
        client_order_id=order.client_order_id,
        exchange_order_id=exchange_order_id,
        status=status,
        cumulative_filled_quantity=(
            projection.cumulative_filled_quantity + fill_quantity
            if filled and fill_quantity is not None
            else projection.cumulative_filled_quantity
        ),
        average_fill_price=fill_price,
        source_sequence=projection.last_source_sequence + 1,
        observed_at=observed_at,
        fee_quote=fee_quote,
        liquidity_role=liquidity_role,
        available_at=available_at,
        slippage_bps=slippage_bps,
        source_frame_id=source_frame_id,
        book_observed_at=book_observed_at,
        book_available_at=book_available_at,
        benchmark_price=benchmark_price,
        book_digest=book_digest,
    )


def simulate_protective_triggers(
    orders: Tuple[ApprovedOrder, ...],
    source: PublicTrade | PublicCandle,
    *,
    projections: Tuple[ExecutionProjection, ...],
    position: ProtectivePositionSnapshot,
    taker_fee_rate: float,
    latency_adverse_move_bps: float,
    available_at: datetime | None = None,
) -> tuple[ExecutionEvent, ...]:
    """Produce deterministic lifecycle events from one contract-price market fact.

    The function consumes a whole protective bracket so candle ambiguity is
    resolved once, independent of caller iteration order. MARK_PRICE is a valid
    order contract but is rejected until a normalized mark stream is wired.

    B4 감사 S2-1 (2026-07-27): a live STOP/TP-MARKET crosses the book like any taker order, so the
    FILLED leg pays the SAME adverse latency move (λ) every aggressive lane already charges and
    carries its own taker fee — before this, the protective (dominant settlement) lane filled at
    the exact trigger price with a blended-rate fee fallback, so every BE stop-out booked ≈ +2λ
    of phantom net-R (≈ λ/D per stop, D = stop distance) while ``app.fees`` and the net-BE noise
    floor already priced λ on BOTH legs. λ is applied to the ADVERSE side of the CLOSE (a sell
    close fills lower, a buy close fills higher), on top of — never instead of — the gap rules
    below (a gapped stop still fills at the worse open, then pays impact).
    """

    if not isinstance(source, (PublicTrade, PublicCandle)):
        raise ValueError("source must be a public trade or closed candle")
    if available_at is not None:
        _aware(available_at, "available_at")
        if available_at < source.observed_at:
            raise ValueError("available_at must not precede the market source")
    if not math.isfinite(taker_fee_rate) or not 0 <= taker_fee_rate < 1:
        raise ValueError("taker fee rate must be in [0, 1)")
    if not math.isfinite(latency_adverse_move_bps) or latency_adverse_move_bps < 0:
        raise ValueError("latency adverse move must be finite and non-negative")
    normalized = tuple(orders)
    normalized_projections = tuple(projections)
    if not normalized:
        if normalized_projections:
            raise ValueError("projections cannot exist without protective orders")
        return ()
    if not isinstance(position, ProtectivePositionSnapshot):
        raise ValueError("position must be a ProtectivePositionSnapshot")
    client_ids = {order.client_order_id for order in normalized}
    if len(client_ids) != len(normalized):
        raise ValueError("protective orders must have unique client_order_id values")
    projection_by_id = {
        projection.client_order_id: projection for projection in normalized_projections
    }
    if len(projection_by_id) != len(normalized_projections):
        raise ValueError("protective projections must have unique client_order_id values")
    if set(projection_by_id) != client_ids:
        raise ValueError("every protective order requires its current projection")
    identity = None
    for order in normalized:
        if not isinstance(order, ApprovedOrder):
            raise ValueError("orders must contain ApprovedOrder values")
        if order.action is not OrderAction.PROTECT or not order.reduce_only:
            raise ValueError("protective trigger simulator accepts PROTECT orders only")
        if order.order_kind not in (OrderKind.STOP_MARKET, OrderKind.TAKE_PROFIT_MARKET):
            raise ValueError("protective trigger simulator requires STOP/TP market orders")
        if order.symbol != source.symbol:
            raise ValueError("protective order and market source symbol mismatch")
        order_identity = (
            order.scenario_id,
            order.leg_id,
            order.symbol,
            _position_side(order),
        )
        if identity is None:
            identity = order_identity
        elif order_identity != identity:
            raise ValueError("protective bracket orders must reference one position")
        projection = projection_by_id[order.client_order_id]
        if projection.close_position is not order.close_position:
            raise ValueError("protective projection close-position contract mismatch")
        if projection.terminal:
            raise ValueError("terminal protective projection cannot be triggered")
        if order.working_type is WorkingType.CONTRACT_PRICE:
            if projection.status is not ExecutionStatus.NEW:
                raise ValueError("contract-price protective order must be NEW before trigger")
            if projection.exchange_order_id is None:
                raise ValueError("contract-price NEW order requires an exchange order id")
            if projection.last_observed_at is None:
                raise ValueError("protective order activation time is unavailable")

    position_identity = (
        position.scenario_id,
        position.leg_id,
        position.symbol,
        position.side,
    )
    if identity != position_identity:
        raise ValueError("protective bracket and position snapshot identity mismatch")

    events = [
        _execution_event(
            order,
            projection_by_id[order.client_order_id],
            source,
            ExecutionStatus.REJECTED,
            available_at=available_at,
        )
        for order in sorted(normalized, key=lambda item: item.client_order_id)
        if order.working_type is WorkingType.MARK_PRICE
    ]
    contract_orders = tuple(
        order for order in normalized if order.working_type is WorkingType.CONTRACT_PRICE
    )
    if contract_orders and isinstance(source, PublicTrade):
        # A point trade that predates ANY leg's activation is a stale-trade lookahead the
        # caller must never feed (the exit lane drives candles, not trades); fail closed.
        activation_times = tuple(
            projection_by_id[order.client_order_id].last_observed_at
            for order in contract_orders
        )
        if any(
            activation is None or source.event_time < activation
            for activation in activation_times
        ):
            raise ValueError("public trade predates protective order activation")
    triggered = []
    for order in contract_orders:
        # Per-leg activation gate (candles): a leg armed AFTER this candle opened was not live
        # for the whole bar, so its price action cannot trigger it (lookahead). Excluding only
        # THAT leg — rather than skipping the whole bracket (the old any()-guard bug) — lets an
        # already-active sibling (e.g. the STOP) still fill on this candle; the inactive leg
        # stays NEW for a later bar, and if an active leg does fill, the inactive leg is
        # canceled below as the OCO sibling (so the recorded batch is still the complete active
        # bracket the effect-store completeness contract requires — no assert change needed).
        if isinstance(source, PublicCandle):
            activation = projection_by_id[order.client_order_id].last_observed_at
            if activation is None or source.candle.open_time < activation:
                continue
        fill_price = _trigger_fill_price(order, source)
        if fill_price is not None:
            triggered.append((order, fill_price))
    if not triggered:
        return tuple(events)

    position_side = identity[3] if identity is not None else None
    # Physical intrabar ordering for a candle that triggers BOTH legs. Default is STOP-first
    # (conservative — a within-bar TP cannot be proven to have printed before the stop, so we
    # never credit a win we cannot order). EXCEPTION: a candle whose OPEN already gapped through
    # the take-profit filled the TP at the open, before any intrabar stop could print — that TP
    # wins physical priority. (A stop-side gap needs no special case: the STOP-first default
    # already selects the stop, which fills at the gapped open via ``_trigger_fill_price``.)
    tp_gapped_open = any(
        order.order_kind is OrderKind.TAKE_PROFIT_MARKET and _opened_through(order, source)
        for order, _ in triggered
    )

    def _selection_rank(order: ApprovedOrder) -> int:
        is_stop = order.order_kind is OrderKind.STOP_MARKET
        if tp_gapped_open:
            return 1 if is_stop else 0
        return 0 if is_stop else 1

    triggered.sort(
        key=lambda item: (
            _selection_rank(item[0]),
            item[1] if position_side is Side.LONG else -item[1],
            item[0].client_order_id,
        )
    )
    selected, fill_price = triggered[0]
    # Both bracket legs close the SAME position side (identity guard above), so the adverse
    # direction is one multiplier for the whole batch: a sell close (LONG position) slips DOWN,
    # a buy close (SHORT position) slips UP. Applied after selection — the multiplier is common
    # and monotone, so the worst-price tie-break above is unaffected.
    sell_close = selected.side is Side.SHORT
    adverse_multiplier = (
        1 - latency_adverse_move_bps / 10_000
        if sell_close
        else 1 + latency_adverse_move_bps / 10_000
    )
    if adverse_multiplier <= 0:
        raise ValueError("latency adverse move produces a non-positive price")
    effective_price = fill_price * adverse_multiplier
    events.append(
        _execution_event(
            selected,
            projection_by_id[selected.client_order_id],
            source,
            ExecutionStatus.FILLED,
            fill_price=effective_price,
            fill_quantity=position.quantity,
            fee_quote=position.quantity * effective_price * taker_fee_rate,
            liquidity_role="taker",
            available_at=available_at,
            slippage_bps=(
                (effective_price / fill_price - 1) * 10_000
                if not sell_close
                else (1 - effective_price / fill_price) * 10_000
            ),
            source_frame_id=source.source_id,
            book_observed_at=source.observed_at,
            book_available_at=available_at or source.observed_at,
            benchmark_price=fill_price,
            book_digest=hashlib.sha256(
                f"protective-source:{source.source_id}:{source.observed_at.isoformat()}".encode()
            ).hexdigest(),
        )
    )
    events.extend(
        _execution_event(
            order,
            projection_by_id[order.client_order_id],
            source,
            ExecutionStatus.CANCELED,
            available_at=available_at,
        )
        for order in sorted(contract_orders, key=lambda item: item.client_order_id)
        if order.client_order_id != selected.client_order_id
    )
    events.sort(
        key=lambda event: (
            0 if event.status is ExecutionStatus.FILLED else 1,
            event.client_order_id,
            event.status.value,
        )
    )
    return tuple(events)


__all__ = [
    "PublicCandle",
    "PublicTrade",
    "ProtectivePositionSnapshot",
    "ShadowBook",
    "ShadowFill",
    "ShadowLevel",
    "simulate_aggressive_fill",
    "simulate_protective_triggers",
]
