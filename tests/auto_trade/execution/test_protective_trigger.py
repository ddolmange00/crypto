from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import partial
from importlib import import_module

import pytest

from auto_trade.execution.lifecycle import (
    ExecutionEvent,
    ExecutionProjection,
    ExecutionStatus,
    apply_execution_event,
)
from auto_trade.execution.models import ManagementApproval, OrderAction, PositionRef
from auto_trade.market_data.models import CandleBar
from auto_trade.strategies.models import Side


NOW = datetime(2026, 7, 17, 9, 0, tzinfo=timezone.utc)


def _api():
    models = import_module("auto_trade.execution.models")
    shadow = import_module("auto_trade.execution.shadow")
    return (
        models.OrderKind,
        models.WorkingType,
        models.build_protective_order,
        shadow.PublicCandle,
        shadow.PublicTrade,
        # Legacy mechanics tests pin trigger/gap/OCO behavior with NEUTRAL economics (λ=0, fee=0)
        # so their exact-price assertions stay meaningful; the B4 S2-1 taker economics get their
        # own dedicated tests below (call shadow.simulate_protective_triggers directly).
        partial(
            shadow.simulate_protective_triggers,
            taker_fee_rate=0.0,
            latency_adverse_move_bps=0.0,
        ),
    )


def _projection(position_side: Side) -> ExecutionProjection:
    projection = ExecutionProjection.new(
        f"entry-{position_side.value}", requested_quantity=1.0
    )
    return apply_execution_event(
        projection,
        ExecutionEvent(
            event_id=f"entry-fill-{position_side.value}",
            client_order_id=projection.client_order_id,
            exchange_order_id=f"shadow-entry-{position_side.value}",
            status=ExecutionStatus.FILLED,
            cumulative_filled_quantity=1.0,
            average_fill_price=100.0,
            source_sequence=1,
            observed_at=NOW,
        ),
    )


def _order(
    position_side: Side,
    *,
    kind: str,
    working_type: str = "CONTRACT_PRICE",
):
    OrderKind, WorkingType, build_protective_order, *_ = _api()
    stop = 90.0 if position_side is Side.LONG else 110.0
    take_profit = 110.0 if position_side is Side.LONG else 90.0
    approval = ManagementApproval(
        management_approval_id=f"{position_side.value}-{kind}-{working_type}",
        position_ref=PositionRef(
            scenario_id=f"scenario-{position_side.value}",
            leg_id="leg1",
            symbol="BTCUSDT",
            side=position_side,
        ),
        action=OrderAction.PROTECT,
        quantity=None,
        close_position=True,
        stop_price=stop if kind == "stop" else None,
        take_profit_price=take_profit if kind == "take_profit" else None,
        issued_at=NOW,
        expires_at=NOW + timedelta(hours=1),
    )
    order = build_protective_order(
        approval,
        _projection(position_side),
        client_order_id=f"{position_side.value}-{kind}-{working_type}",
        working_type=WorkingType(working_type),
    )
    expected_kind = (
        OrderKind.STOP_MARKET if kind == "stop" else OrderKind.TAKE_PROFIT_MARKET
    )
    assert order.order_kind is expected_kind
    return order


def _working_projection(order, *, activation=NOW, source_sequence: int = 1):
    projection = ExecutionProjection.new(
        order.client_order_id,
        requested_quantity=order.quantity,
        close_position=order.close_position,
    )
    return apply_execution_event(
        projection,
        ExecutionEvent(
            event_id=f"new:{order.client_order_id}",
            client_order_id=order.client_order_id,
            exchange_order_id=f"shadow:{order.client_order_id}",
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=source_sequence,
            observed_at=activation,
        ),
    )


def _position_snapshot(order, *, quantity: float = 1.0):
    shadow = import_module("auto_trade.execution.shadow")
    return shadow.ProtectivePositionSnapshot(
        order.scenario_id,
        order.leg_id,
        order.symbol,
        Side.SHORT if order.side is Side.LONG else Side.LONG,
        quantity,
    )


@pytest.mark.parametrize(
    ("position_side", "kind", "boundary", "miss", "through", "expected_fill"),
    (
        # Stops fill at the through print (worse = conservative); TP clamps to
        # the trigger so a favorable gap/outlier print cannot inflate net-R.
        (Side.LONG, "stop", 90.0, 90.01, 85.0, 85.0),
        (Side.LONG, "take_profit", 110.0, 109.99, 115.0, 110.0),
        (Side.SHORT, "stop", 110.0, 109.99, 115.0, 115.0),
        (Side.SHORT, "take_profit", 90.0, 90.01, 85.0, 90.0),
    ),
)
def test_public_trade_trigger_is_boundary_inclusive_symmetric_and_fills_through_price(
    position_side, kind, boundary, miss, through, expected_fill
) -> None:
    *_, PublicTrade, simulate = _api()
    order = _order(position_side, kind=kind)

    missed = PublicTrade("BTCUSDT", "miss", miss, 1.0, NOW, 2)
    exact = PublicTrade("BTCUSDT", "exact", boundary, 1.0, NOW, 3)
    crossed = PublicTrade("BTCUSDT", "through", through, 1.0, NOW, 4)
    projection = _working_projection(order)
    position = _position_snapshot(order)

    assert simulate(
        (order,), missed, projections=(projection,), position=position
    ) == ()
    exact_events = simulate(
        (order,), exact, projections=(projection,), position=position
    )
    through_events = simulate(
        (order,), crossed, projections=(projection,), position=position
    )
    assert len(exact_events) == len(through_events) == 1
    assert exact_events[0].status is ExecutionStatus.FILLED
    assert exact_events[0].average_fill_price == boundary
    assert through_events[0].average_fill_price == expected_fill


@pytest.mark.parametrize("position_side", (Side.LONG, Side.SHORT))
def test_same_candle_stop_and_take_profit_is_stop_first_independent_of_input_order(
    position_side,
) -> None:
    *_, PublicCandle, _, simulate = _api()
    stop = _order(position_side, kind="stop")
    take_profit = _order(position_side, kind="take_profit")
    candle = PublicCandle(
        "BTCUSDT",
        "both-sides",
        CandleBar(
            open_time=NOW,
            close_time=NOW + timedelta(minutes=1),
            open=100.0,
            high=111.0,
            low=89.0,
            close=100.0,
            volume=10.0,
        ),
        NOW + timedelta(minutes=1),
        5,
    )

    projections = (_working_projection(stop), _working_projection(take_profit))
    position = _position_snapshot(stop)
    forward = simulate(
        (stop, take_profit), candle, projections=projections, position=position
    )
    reverse = simulate(
        (take_profit, stop), candle, projections=projections, position=position
    )

    for events in (forward, reverse):
        filled = [event for event in events if event.status is ExecutionStatus.FILLED]
        canceled = [event for event in events if event.status is ExecutionStatus.CANCELED]
        assert len(filled) == len(canceled) == 1
        assert filled[0].client_order_id == stop.client_order_id
        assert filled[0].average_fill_price == stop.stop_price
        assert canceled[0].client_order_id == take_profit.client_order_id
    assert forward == reverse


@pytest.mark.parametrize(
    ("position_side", "kind", "open_price", "high", "low", "expected"),
    (
        # Gap opens: stop keeps the worse open price; TP clamps to trigger.
        (Side.LONG, "stop", 85.0, 95.0, 80.0, 85.0),
        (Side.LONG, "take_profit", 115.0, 120.0, 105.0, 110.0),
        (Side.SHORT, "stop", 115.0, 120.0, 105.0, 115.0),
        (Side.SHORT, "take_profit", 85.0, 95.0, 80.0, 90.0),
    ),
)
def test_candle_gap_through_fills_at_open_price(
    position_side, kind, open_price, high, low, expected
) -> None:
    *_, PublicCandle, _, simulate = _api()
    order = _order(position_side, kind=kind)
    source = PublicCandle(
        "BTCUSDT",
        "gap",
        CandleBar(
            open_time=NOW,
            close_time=NOW + timedelta(minutes=1),
            open=open_price,
            high=high,
            low=low,
            close=open_price,
            volume=10.0,
        ),
        NOW + timedelta(minutes=1),
        6,
    )

    event = simulate(
        (order,),
        source,
        projections=(_working_projection(order),),
        position=_position_snapshot(order),
    )[0]
    assert event.average_fill_price == expected


def test_mark_price_order_is_rejected_without_contract_price_substitution() -> None:
    *_, PublicTrade, simulate = _api()
    order = _order(Side.LONG, kind="stop", working_type="MARK_PRICE")
    source = PublicTrade("BTCUSDT", "mark-unavailable", 80.0, 1.0, NOW, 7)

    prepared = ExecutionProjection.new(
        order.client_order_id,
        requested_quantity=order.quantity,
        close_position=True,
    )
    events = simulate(
        (order,), source, projections=(prepared,), position=_position_snapshot(order)
    )

    assert len(events) == 1
    event = events[0]
    assert event.status is ExecutionStatus.REJECTED
    assert event.cumulative_filled_quantity == 0.0
    assert event.average_fill_price is None
    projection = apply_execution_event(
        prepared,
        event,
    )
    assert projection.status is ExecutionStatus.REJECTED


def test_trigger_events_are_deterministic_and_symbol_mismatch_fails_closed() -> None:
    *_, PublicTrade, simulate = _api()
    order = _order(Side.LONG, kind="stop")
    source = PublicTrade("BTCUSDT", "deterministic", 85.0, 1.0, NOW, 8)

    projection = _working_projection(order)
    position = _position_snapshot(order)
    first = simulate((order,), source, projections=(projection,), position=position)
    second = simulate((order,), source, projections=(projection,), position=position)

    assert first == second
    assert first[0].digest == second[0].digest
    with pytest.raises(ValueError, match="symbol"):
        simulate(
            (order,),
            PublicTrade("ETHUSDT", "wrong-symbol", 85.0, 1.0, NOW, 9),
            projections=(projection,),
            position=position,
        )


def test_trigger_continues_existing_new_order_identity_and_sequence() -> None:
    shadow = import_module("auto_trade.execution.shadow")
    order = _order(Side.LONG, kind="stop")
    prepared = ExecutionProjection.new(
        order.client_order_id,
        requested_quantity=order.quantity,
        close_position=True,
    )
    working = apply_execution_event(
        prepared,
        ExecutionEvent(
            event_id="stop-new",
            client_order_id=order.client_order_id,
            exchange_order_id="venue-stop-42",
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=10,
            observed_at=NOW,
        ),
    )
    source = shadow.PublicTrade(
        "BTCUSDT", "independent-sequence", 85.0, 1.0, NOW + timedelta(seconds=1), 2
    )
    position = shadow.ProtectivePositionSnapshot(
        scenario_id=order.scenario_id,
        leg_id=order.leg_id,
        symbol=order.symbol,
        side=Side.LONG,
        quantity=1.0,
    )

    event = shadow.simulate_protective_triggers(
        (order,), source, projections=(working,), position=position,
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )[0]

    assert event.exchange_order_id == "venue-stop-42"
    assert event.source_sequence == 11
    assert apply_execution_event(working, event).status is ExecutionStatus.FILLED


@pytest.mark.parametrize("current_quantity", (0.6, 1.6))
def test_close_position_trigger_fills_current_position_not_stale_plan_quantity(
    current_quantity,
) -> None:
    shadow = import_module("auto_trade.execution.shadow")
    order = _order(Side.LONG, kind="stop")
    prepared = ExecutionProjection.new(
        order.client_order_id,
        requested_quantity=order.quantity,
        close_position=True,
    )
    working = apply_execution_event(
        prepared,
        ExecutionEvent(
            event_id="close-position-new",
            client_order_id=order.client_order_id,
            exchange_order_id="venue-close-position",
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=1,
            observed_at=NOW,
        ),
    )
    position = shadow.ProtectivePositionSnapshot(
        order.scenario_id, order.leg_id, order.symbol, Side.LONG, current_quantity
    )

    event = shadow.simulate_protective_triggers(
        (order,),
        shadow.PublicTrade(
            order.symbol, "reduced-position-stop", 85.0, 1.0, NOW + timedelta(seconds=1), 99
        ),
        projections=(working,),
        position=position,
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )[0]

    assert event.status is ExecutionStatus.FILLED
    assert event.cumulative_filled_quantity == current_quantity
    assert apply_execution_event(working, event).terminal


def test_candle_cannot_use_price_action_before_order_activation() -> None:
    shadow = import_module("auto_trade.execution.shadow")
    order = _order(Side.LONG, kind="stop")
    prepared = ExecutionProjection.new(
        order.client_order_id,
        requested_quantity=order.quantity,
        close_position=True,
    )
    activated = apply_execution_event(
        prepared,
        ExecutionEvent(
            event_id="midbar-new",
            client_order_id=order.client_order_id,
            exchange_order_id="venue-midbar",
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=1,
            observed_at=NOW + timedelta(seconds=30),
        ),
    )
    position = shadow.ProtectivePositionSnapshot(
        order.scenario_id, order.leg_id, order.symbol, Side.LONG, 1.0
    )
    midbar = shadow.PublicCandle(
        order.symbol,
        "midbar-lookahead",
        CandleBar(
            open_time=NOW,
            close_time=NOW + timedelta(minutes=1),
            open=100.0,
            high=101.0,
            low=85.0,
            close=95.0,
            volume=10.0,
        ),
        NOW + timedelta(minutes=1),
        2,
    )

    assert shadow.simulate_protective_triggers(
        (order,), midbar, projections=(activated,), position=position,
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    ) == ()
    with pytest.raises(ValueError, match="activation"):
        shadow.simulate_protective_triggers(
            (order,),
            shadow.PublicTrade(
                order.symbol,
                "pre-activation",
                85.0,
                1.0,
                NOW + timedelta(seconds=29),
                3,
            ),
            projections=(activated,),
            position=position,
            taker_fee_rate=0.0,
            latency_adverse_move_bps=0.0,
        )


def test_contract_trigger_requires_existing_new_exchange_identity() -> None:
    shadow = import_module("auto_trade.execution.shadow")
    order = _order(Side.LONG, kind="stop")
    projection = apply_execution_event(
        ExecutionProjection.new(
            order.client_order_id,
            requested_quantity=order.quantity,
            close_position=True,
        ),
        ExecutionEvent(
            event_id="new-without-exchange-id",
            client_order_id=order.client_order_id,
            exchange_order_id=None,
            status=ExecutionStatus.NEW,
            cumulative_filled_quantity=0.0,
            average_fill_price=None,
            source_sequence=1,
            observed_at=NOW,
        ),
    )

    with pytest.raises(ValueError, match="exchange order id"):
        shadow.simulate_protective_triggers(
            (order,),
            shadow.PublicTrade(
                order.symbol,
                "missing-exchange-id",
                order.stop_price,
                1.0,
                NOW + timedelta(seconds=1),
                2,
            ),
            projections=(projection,),
            position=_position_snapshot(order),
            taker_fee_rate=0.0,
            latency_adverse_move_bps=0.0,
        )


def test_public_candle_must_be_closed_by_its_coherent_watermark() -> None:
    shadow = import_module("auto_trade.execution.shadow")
    candle = CandleBar(
        open_time=NOW,
        close_time=NOW + timedelta(minutes=1),
        open=100.0,
        high=101.0,
        low=99.0,
        close=100.0,
        volume=1.0,
    )

    with pytest.raises(ValueError, match="coherent watermark"):
        shadow.PublicCandle(
            "BTCUSDT",
            "future-candle",
            candle,
            NOW + timedelta(seconds=59),
            1,
        )


# ── B4 감사 S2-1 (2026-07-27): 보호 청산 레인의 taker 경제 ──────────────────────────────
# 라이브 STOP/TP-MARKET 은 여느 taker 주문처럼 호가창을 관통한다 — FILLED 보호 이벤트는 진입/관리
# 레인과 같은 λ(불리 방향)와 자기 수수료를 싣는다. 이전엔 정확 트리거가 + 원장 blended 폴백이라
# BE 스톱아웃마다 ≈+2λ 의 유령 net-R 이 쌓였다 (지배적 정산 레인의 상방 편향).


@pytest.mark.parametrize(
    ("position_side", "expected_mult"),
    (
        (Side.LONG, 1.0 - 10.0 / 10_000),   # sell close → λ 는 아래로
        (Side.SHORT, 1.0 + 10.0 / 10_000),  # buy close → λ 는 위로
    ),
)
def test_protective_fill_pays_adverse_lambda_and_carries_taker_fee(
    position_side, expected_mult
) -> None:
    shadow = import_module("auto_trade.execution.shadow")
    _, _, _, _, PublicTrade, _ = _api()
    order = _order(position_side, kind="stop")
    stop = order.stop_price
    projection = _working_projection(order)
    position = _position_snapshot(order)

    events = shadow.simulate_protective_triggers(
        (order,),
        PublicTrade("BTCUSDT", "econ-stop", stop, 1.0, NOW, 3),
        projections=(projection,),
        position=position,
        taker_fee_rate=0.0005,
        latency_adverse_move_bps=10.0,
    )

    assert len(events) == 1
    event = events[0]
    assert event.status is ExecutionStatus.FILLED
    expected_price = stop * expected_mult
    assert event.average_fill_price == pytest.approx(expected_price, rel=1e-12)
    # 불리 방향 검산: LONG 청산(매도)은 트리거보다 낮게, SHORT 청산(매수)은 높게.
    if position_side is Side.LONG:
        assert event.average_fill_price < stop
    else:
        assert event.average_fill_price > stop
    assert event.liquidity_role == "taker"
    assert event.fee_quote == pytest.approx(1.0 * expected_price * 0.0005, rel=1e-12)


def test_gap_through_stop_pays_lambda_on_top_of_the_worse_open() -> None:
    """갭 관통 스톱은 (더 나쁜) 시가 체결 규칙 위에 λ 를 추가로 낸다 — 대신이 아니라 위에."""
    shadow = import_module("auto_trade.execution.shadow")
    order = _order(Side.LONG, kind="stop")  # stop 90
    projection = _working_projection(order)
    candle = shadow.PublicCandle(
        "BTCUSDT",
        "gap-open",
        CandleBar(
            open_time=NOW,
            close_time=NOW + timedelta(minutes=1),
            open=85.0,  # opened already through the 90 stop
            high=95.0,
            low=80.0,
            close=94.0,
            volume=10.0,
        ),
        NOW + timedelta(minutes=1),
        4,
    )

    events = shadow.simulate_protective_triggers(
        (order,),
        candle,
        projections=(projection,),
        position=_position_snapshot(order),
        taker_fee_rate=0.0005,
        latency_adverse_move_bps=10.0,
    )

    filled = [event for event in events if event.status is ExecutionStatus.FILLED]
    assert len(filled) == 1
    assert filled[0].average_fill_price == pytest.approx(85.0 * (1.0 - 0.001), rel=1e-12)


def test_protective_economics_validation_fails_closed() -> None:
    _, _, _, _, PublicTrade, _ = _api()
    shadow = import_module("auto_trade.execution.shadow")
    order = _order(Side.LONG, kind="stop")
    projection = _working_projection(order)
    trade = PublicTrade("BTCUSDT", "bad-econ", 90.0, 1.0, NOW, 3)

    with pytest.raises(ValueError, match="taker fee rate"):
        shadow.simulate_protective_triggers(
            (order,),
            trade,
            projections=(projection,),
            position=_position_snapshot(order),
            taker_fee_rate=-0.1,
            latency_adverse_move_bps=0.0,
        )
    with pytest.raises(ValueError, match="latency adverse move"):
        shadow.simulate_protective_triggers(
            (order,),
            trade,
            projections=(projection,),
            position=_position_snapshot(order),
            taker_fee_rate=0.0005,
            latency_adverse_move_bps=float("nan"),
        )


def test_backdated_bar_clamps_sibling_cancel_to_its_own_leg_clock() -> None:
    """Gap back-fill regression (2026-07-27 quant S1): a TP crossed on a BACKDATED bar while the
    STOP leg was armed LATER (an 08 re-arm mints a fresh leg stamped at wall-clock now). The
    sibling CANCEL is mandatory batch material; stamped at the old bar it would REGRESS the
    re-armed projection's ``observed_at`` and fail the whole close batch on apply — every tick,
    forever. The cancel is OCO bookkeeping, not a market fact of that bar, so it clamps to the
    leg's own clock while the FILLED leg keeps the bar's instant (backdating is the point)."""
    _, _, _, PublicCandle, _, simulate = _api()
    take_profit = _order(Side.LONG, kind="take_profit")
    stop = _order(Side.LONG, kind="stop")
    bar_open = NOW + timedelta(minutes=30)
    bar_close = bar_open + timedelta(minutes=3)
    rearm_at = NOW + timedelta(hours=2)  # the STOP was (re)armed AFTER the replayed bar closed
    tp_projection = _working_projection(take_profit)  # armed at NOW, before the bar
    stop_projection = _working_projection(stop, activation=rearm_at)
    candle = PublicCandle(
        "BTCUSDT",
        "backfilled-bar",
        CandleBar(
            open_time=bar_open,
            close_time=bar_close,
            open=100.0,
            high=111.0,  # crosses the 110 take-profit
            low=99.0,  # never reaches the 90 stop
            close=110.5,
            volume=3.0,
        ),
        rearm_at + timedelta(minutes=5),
        7,
    )

    events = simulate(
        (take_profit, stop),
        candle,
        projections=(tp_projection, stop_projection),
        position=_position_snapshot(take_profit),
    )

    filled = next(event for event in events if event.status is ExecutionStatus.FILLED)
    canceled = next(event for event in events if event.status is ExecutionStatus.CANCELED)
    assert filled.client_order_id == take_profit.client_order_id
    assert filled.observed_at == bar_close  # the market fact stays backdated
    assert canceled.client_order_id == stop.client_order_id
    assert canceled.observed_at == rearm_at  # clamped — never regresses the re-armed leg
    # THE regression: both events must be applyable to their own projections (pre-fix the cancel
    # tripped "observed_at cannot regress" and rolled back the entire close batch).
    apply_execution_event(tp_projection, filled)
    apply_execution_event(stop_projection, canceled)
