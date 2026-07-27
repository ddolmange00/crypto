"""Slice 41 exit tick: the protective-close lane closes open positions on a closed candle.

Drives the REAL wired ports (``build_runtime``) so a scenario walks the whole chain to an open
shadow position with a STOP+TP bracket, then publishes a closed M3 candle that crosses one
bracket leg and runs ``ExitExecutionPipeline.run_once``:

  * a candle that crosses the take-profit closes the position at a WINNING net_r (>0) — the
    loss-only calibration-sample bias this slice fixes (before it, only stop-outs could settle);
  * a candle that crosses the invalidation stop closes it at a LOSING net_r (<0);
  * either way the OCO sibling leg is CANCELED in the SAME batch and the ledger auto-settles;
  * re-applying the same candle after the close is a no-op (the closed position is excluded).

Safety: no real venue, no signing. Every close is a public-book candle simulation of an
already-armed protective bracket; nothing here can place a real order, widen a stop, or ask 06.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID
from auto_trade.app.entry_service import _client_order_id
from auto_trade.app.exit_execution import ExitExecutionPipeline
from auto_trade.execute.lifecycle import ExecutionStatus
from auto_trade.execute.models import OrderAction, OrderKind
from auto_trade.observe.health import DataHealth, DataHealthState
from auto_trade.observe.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.strategy.models import Side

from tests.auto_trade.app.test_shadow_e2e_smoke import (
    _boot,
    _build,
    _config,
    _run_pinned_scan,
    _walk_leg_to_intent,
)
from tests.auto_trade.scan_fixtures import BASE

# The materialized fixture scenario is LONG with these coordinates (scan_fixtures
# SatisfiableAnchorBlueprint): entry band ~63500, invalidation stop 62000, payoff target 66500.
_STOP_PRICE = 62000.0
_TARGET_PRICE = 66500.0
_EXIT_NOW = BASE + timedelta(minutes=6)


def _open_bracketed_position(tmp_path):
    """Open one real shadow LONG position with its STOP+TP bracket armed (whole chain)."""
    config = _config()
    assembled, weapons, _transport = _build(tmp_path)
    _boot(assembled)
    _run_pinned_scan(assembled, weapons, config)
    snapshots = assembled.snapshot_registry.latest()
    intents = _walk_leg_to_intent(assembled, weapons, snapshots)
    assert len(intents) == 1
    intent = intents[0]
    report = assembled.ticks._entry_pipeline.run_once(BASE)
    assert report.filled == 1
    client_order_id = _client_order_id(intent)
    entry_projection = assembled.effect_store.read_projection(client_order_id)
    assert entry_projection.status is ExecutionStatus.FILLED
    # Both bracket legs are armed NEW (the loss-only bias fix places a TP alongside the stop).
    stop = assembled.effect_store.read_projection(f"protect:{client_order_id}")
    take_profit = assembled.effect_store.read_projection(f"take-profit:{client_order_id}")
    assert stop.status is ExecutionStatus.NEW
    assert take_profit.status is ExecutionStatus.NEW
    return assembled, intent, client_order_id, entry_projection


def _candle_snapshot(symbol, *, open_, high, low, close):
    """A SymbolSnapshot carrying one closed M3 candle (open_time>=fill activation @ BASE)."""
    candle = CandleBar(
        open_time=BASE,
        close_time=BASE + timedelta(minutes=3),
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=12.0,
    )
    watermark = BASE + timedelta(minutes=6)
    return SymbolSnapshot(
        frame_id=f"exit-frame:{symbol}",
        symbol=symbol,
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={},
        candles={Timeframe.M3: (candle,)},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.RANGE, frozenset(), ("exit-test",), BASE, 1
        ),
    )


def _exit_pipeline(assembled, *, latency_adverse_move_bps: float = 0.0):
    # Mechanics tests pin trigger/settlement behavior with λ=0 so exact-price assertions stay
    # meaningful; the B4 S2-1 protective taker economics (λ + carried fee/role) have their own
    # dedicated test below with an explicit λ.
    return ExitExecutionPipeline(
        effect_store=assembled.effect_store,
        snapshot_source=assembled.snapshot_registry,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        taker_fee_rate=assembled.effect_store.shadow_fee_rate,
        latency_adverse_move_bps=latency_adverse_move_bps,
    )


def test_take_profit_candle_closes_position_at_a_winning_net_r(tmp_path) -> None:
    # THE bias-fix evidence: a take-profit exit is now recordable (net_r>0), not only stops.
    assembled, intent, client_order_id, entry_projection = _open_bracketed_position(tmp_path)

    # A candle whose high crosses the target (66500) but whose low never reaches the stop.
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, open_=64500.0, high=67000.0, low=64000.0, close=66800.0)
    )

    report = _exit_pipeline(assembled).run_once(_EXIT_NOW)
    assert report.position_errors == ()
    assert report.open_positions == 1
    assert report.closed == 1

    # LEDGER: the position is fully closed; the take-profit leg settled a WINNING net_r.
    account = assembled.effect_store.read_shadow_account()
    assert account.open_positions == ()
    fills = assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
    close_fill = next(
        item
        for item in fills
        if item.client_order_id == f"take-profit:{client_order_id}"
    )
    assert close_fill.action is OrderAction.PROTECT
    assert close_fill.net_r is not None
    assert close_fill.net_r > 0
    # The TP clamps to the trigger price (windfall-free), so it fills at the target, not the
    # candle high.
    assert close_fill.price == pytest.approx(_TARGET_PRICE)

    # The stop sibling was CANCELED in the same batch (OCO), never filled.
    stop = assembled.effect_store.read_projection(f"protect:{client_order_id}")
    assert stop.status is ExecutionStatus.CANCELED
    assert stop.cumulative_filled_quantity == 0.0


def test_stop_candle_closes_position_at_a_losing_net_r(tmp_path) -> None:
    assembled, intent, client_order_id, entry_projection = _open_bracketed_position(tmp_path)

    # A candle whose low crosses the stop (62000) but whose high never reaches the target.
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, open_=63000.0, high=63500.0, low=61000.0, close=61500.0)
    )

    report = _exit_pipeline(assembled).run_once(_EXIT_NOW)
    assert report.closed == 1

    account = assembled.effect_store.read_shadow_account()
    assert account.open_positions == ()
    fills = assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
    close_fill = next(
        item for item in fills if item.client_order_id == f"protect:{client_order_id}"
    )
    assert close_fill.action is OrderAction.PROTECT
    assert close_fill.net_r is not None
    assert close_fill.net_r < 0

    # The take-profit sibling was CANCELED in the same batch (OCO), never filled.
    take_profit = assembled.effect_store.read_projection(f"take-profit:{client_order_id}")
    assert take_profit.status is ExecutionStatus.CANCELED
    assert take_profit.cumulative_filled_quantity == 0.0


def test_reapplying_the_same_candle_is_idempotent_no_double_close(tmp_path) -> None:
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, open_=64500.0, high=67000.0, low=64000.0, close=66800.0)
    )
    pipeline = _exit_pipeline(assembled)

    first = pipeline.run_once(_EXIT_NOW)
    assert first.closed == 1

    # The position is now closed (its legs are terminal), so the reader excludes it: a second
    # tick against the same latest candle finds nothing to close — no double settlement.
    second = pipeline.run_once(_EXIT_NOW + timedelta(seconds=5))
    assert second.open_positions == 0
    assert second.closed == 0
    account = assembled.effect_store.read_shadow_account()
    assert account.open_positions == ()
    winning_fills = [
        item
        for item in assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
        if item.client_order_id == f"take-profit:{client_order_id}"
    ]
    assert len(winning_fills) == 1


def test_non_triggering_candle_leaves_the_position_open(tmp_path) -> None:
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    # A candle strictly inside the bracket (never reaches stop or target).
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, open_=63800.0, high=64200.0, low=63400.0, close=63900.0)
    )

    report = _exit_pipeline(assembled).run_once(_EXIT_NOW)
    assert report.open_positions == 1
    assert report.closed == 0
    account = assembled.effect_store.read_shadow_account()
    assert len(account.open_positions) == 1
    # The bracket stays armed (both legs still NEW).
    assert (
        assembled.effect_store.read_projection(f"protect:{client_order_id}").status
        is ExecutionStatus.NEW
    )
    assert (
        assembled.effect_store.read_projection(f"take-profit:{client_order_id}").status
        is ExecutionStatus.NEW
    )


def test_reader_returns_the_full_bracket_material(tmp_path) -> None:
    assembled, intent, client_order_id, entry_projection = _open_bracketed_position(tmp_path)
    positions = assembled.effect_store.read_open_protective_positions()
    assert len(positions) == 1
    position = positions[0]
    assert position.entry_client_order_id == client_order_id
    assert position.scenario_id == intent.scenario_id
    assert position.symbol == intent.symbol
    assert position.position_side is Side.LONG
    kinds = {leg.order_kind for leg in position.protective_legs}
    assert kinds == {OrderKind.STOP_MARKET, OrderKind.TAKE_PROFIT_MARKET}
    stop_leg = next(
        leg for leg in position.protective_legs if leg.order_kind is OrderKind.STOP_MARKET
    )
    tp_leg = next(
        leg
        for leg in position.protective_legs
        if leg.order_kind is OrderKind.TAKE_PROFIT_MARKET
    )
    assert stop_leg.stop_price == pytest.approx(_STOP_PRICE)
    assert tp_leg.take_profit_price == pytest.approx(_TARGET_PRICE)


def test_no_open_positions_is_a_clean_no_op(tmp_path) -> None:
    assembled, _weapons, _transport = _build(tmp_path)
    _boot(assembled)
    report = _exit_pipeline(assembled).run_once(_EXIT_NOW)
    assert report.open_positions == 0
    assert report.closed == 0
    assert report.position_errors == ()


def _funding_pnl(effect_store) -> float:
    import sqlite3

    connection = sqlite3.connect(effect_store._path)
    try:
        connection.row_factory = sqlite3.Row
        return float(
            connection.execute(
                "SELECT funding_pnl FROM shadow_account_state WHERE singleton_id = 1"
            ).fetchone()["funding_pnl"]
        )
    finally:
        connection.close()


def _far_future_close_snapshot(
    symbol, *, open_, high, low, close, mark, funding, mark_event_time=None
):
    """A closing candle 8h+ after the entry (crosses a funding boundary), carrying mark + funding.

    ``mark_event_time`` is the market-observation instant stamped on the mark/rate fields. It defaults
    to the candle's close instant so the funding catch-up's no-lookahead gate (mark observed <= close)
    passes; a value AFTER the close_time exercises the SKIP branch (a post-close mark is a lookahead).
    """
    from auto_trade.observe.quality import FieldMeta, FieldQuality, Observed

    far_open = BASE + timedelta(hours=8, minutes=1)
    close_time = far_open + timedelta(minutes=3)
    candle = CandleBar(
        open_time=far_open,
        close_time=close_time,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=12.0,
    )
    watermark = far_open + timedelta(minutes=6)
    event_time = close_time if mark_event_time is None else mark_event_time
    meta = FieldMeta(
        source="exit-test",
        event_time=event_time,
        received_time=watermark,
        received_monotonic=1.0,
        sequence=1,
        quality=FieldQuality.VALID,
    )
    return SymbolSnapshot(
        frame_id=f"exit-frame:{symbol}",
        symbol=symbol,
        captured_at=watermark,
        coherent_watermark=watermark,
        fields={
            "mark": Observed(value=mark, meta=meta),
            "funding_rate": Observed(value=funding, meta=meta),
        },
        candles={Timeframe.M3: (candle,)},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.RANGE, frozenset(), ("exit-test",), BASE, 1
        ),
    )


def test_exit_close_catches_up_funding_boundary_before_retiring_position(tmp_path) -> None:
    # F: the exit worker and the manage worker run on independent loops, so a funding boundary crossed
    # just before a protective close may not have been accrued by a manage tick yet. Once the close
    # retires the position row the accrual no-ops forever and that boundary's funding is lost. The exit
    # close must catch up any boundary <= the close instant FIRST (idempotent). Here a LONG position
    # is held from BASE across an 8h boundary and then take-profit-closed with a positive funding rate;
    # the boundary funding (LONG pays a positive rate) must land in the durable equity ledger.
    assembled, intent, client_order_id, _ep = _open_bracketed_position(tmp_path)
    assert _funding_pnl(assembled.effect_store) == pytest.approx(0.0)

    snapshot = _far_future_close_snapshot(
        intent.symbol, open_=64500.0, high=67000.0, low=64000.0, close=66800.0,
        mark=64000.0, funding=0.0001,
    )
    assembled.snapshot_registry.publish(snapshot)
    now = snapshot.coherent_watermark

    report = _exit_pipeline(assembled).run_once(now)

    assert report.position_errors == ()
    assert report.closed == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    # The crossed boundary's funding was settled BEFORE the close retired the position (pre-fix it was
    # lost -> 0.0). LONG pays a positive funding rate, so the equity ledger moves negative.
    assert _funding_pnl(assembled.effect_store) < 0.0


def test_exit_close_skips_funding_catch_up_when_mark_observed_after_close(tmp_path) -> None:
    # C (S0 no-lookahead): the exit close replays a PAST candle, so the coherent snapshot's mark/rate
    # is normally observed AFTER that backdated close. Settling the crossed boundary with such a
    # post-close mark and stamping it at the close would fold future market information into the close's
    # net-R. The catch-up must SKIP when the mark's market ``event_time`` is after the close instant —
    # an honest under-count. Pre-fix this settled the boundary anyway (funding_pnl < 0); the gate now
    # leaves the equity ledger untouched.
    assembled, intent, _client_order_id, _ep = _open_bracketed_position(tmp_path)
    assert _funding_pnl(assembled.effect_store) == pytest.approx(0.0)

    far_open = BASE + timedelta(hours=8, minutes=1)
    snapshot = _far_future_close_snapshot(
        intent.symbol, open_=64500.0, high=67000.0, low=64000.0, close=66800.0,
        mark=64000.0, funding=0.0001,
        # Mark observed 3 minutes AFTER the candle closed -> a post-close (lookahead) mark.
        mark_event_time=far_open + timedelta(minutes=6),
    )
    assembled.snapshot_registry.publish(snapshot)

    report = _exit_pipeline(assembled).run_once(snapshot.coherent_watermark)

    assert report.position_errors == ()
    assert report.closed == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    # No lookahead settlement: the boundary funding is honestly under-counted, not fabricated at close.
    assert _funding_pnl(assembled.effect_store) == pytest.approx(0.0)


def test_protective_close_pays_adverse_lambda_and_carries_taker_fee_end_to_end(tmp_path) -> None:
    """B4 감사 S2-1 e2e 잠금 (grok): λ≠0 이 파이프라인→시뮬→record_execution_batch→원장까지
    흐른다 — TP 트리거 clamp 가격 위에 λ 불리(매도청산=아래로)가 실리고, 원장 수수료는 폴백이
    아니라 이벤트 자신의 taker fee 다 (λ 반영 체결가 기준이라 두 값이 미세하게 다르다)."""
    assembled, intent, client_order_id, entry_projection = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, open_=64500.0, high=67000.0, low=64000.0, close=66800.0)
    )

    report = _exit_pipeline(assembled, latency_adverse_move_bps=10.0).run_once(_EXIT_NOW)
    assert report.position_errors == ()
    assert report.closed == 1

    fills = assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
    close_fill = next(
        item for item in fills if item.client_order_id == f"take-profit:{client_order_id}"
    )
    expected_price = _TARGET_PRICE * (1.0 - 10.0 / 10_000)
    assert close_fill.price == pytest.approx(expected_price, rel=1e-12)
    assert close_fill.price < _TARGET_PRICE  # 매도 청산: λ 는 항상 불리(아래) 방향
    assert close_fill.fee_quote == pytest.approx(
        close_fill.quantity * expected_price * assembled.effect_store.shadow_fee_rate,
        rel=1e-9,
    )
