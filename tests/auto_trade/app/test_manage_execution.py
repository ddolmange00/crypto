"""Slice 42h manage tick: the 08 hard-fact judgment lane closes the loop end-to-end.

Drives the REAL wired ports (``build_runtime``) to an open shadow LONG position with a STOP+TP
bracket (via the exit-lane fixture), publishes a controlled coherent snapshot (a valid mark + a
closed M3 candle), and runs ``ManageExecutionPipeline.run_once``:

  * a mark that breaches the 04 invalidation flattens the position (market REDUCE close);
  * a mark at the take-profit partially reduces it and re-arms the STOP for the residual;
  * an unavailable liquidation guard degrades to EXCHANGE_DEGRADED -> re-arm (fail-safe);
  * the exit lane and the manage lane never double-close (serialization + claim residual bound);
  * a re-run is idempotent (a closed position is excluded).

Safety: no real venue, no signing. Every reduce fill is a public-book aggressive-fill simulation
of an already-open position; nothing here can place a real order, widen a stop, or ask 06.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID
from auto_trade.app.manage_execution import ManageExecutionPipeline
from auto_trade.execute.lifecycle import ExecutionStatus
from auto_trade.execute.models import OrderKind
from auto_trade.manage.payoff import PayoffConfig
from auto_trade.observe.health import DataHealth, DataHealthState
from auto_trade.observe.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.observe.quality import FieldMeta, FieldQuality, Observed
from auto_trade.risk.models import RiskLimits

from tests.auto_trade.app.test_exit_execution import (
    _EXIT_NOW,
    _STOP_PRICE,
    _candle_snapshot,
    _open_bracketed_position,
)
from tests.auto_trade.scan_fixtures import BASE

_WATERMARK = BASE + timedelta(minutes=6)  # == _EXIT_NOW; the fixture scenario expires at +30m


def _mark_snapshot(symbol, mark):
    """A coherent SymbolSnapshot carrying a VALID mark + one closed M3 candle.

    Hard facts read only the mark field (the closed candle feeds the deferred soft payoff-stop
    routes), so the candle OHLC is a fixed valid range independent of the mark.
    """
    meta = FieldMeta(
        source="manage-test",
        event_time=_WATERMARK,
        received_time=_WATERMARK,
        received_monotonic=1.0,
        sequence=1,
        quality=FieldQuality.VALID,
    )
    candle = CandleBar(
        open_time=BASE,
        close_time=BASE + timedelta(minutes=3),
        open=64000.0,
        high=68000.0,
        low=60000.0,
        close=64000.0,
        volume=10.0,
    )
    return SymbolSnapshot(
        frame_id=f"manage-frame:{symbol}",
        symbol=symbol,
        captured_at=_WATERMARK,
        coherent_watermark=_WATERMARK,
        fields={"mark": Observed(value=mark, meta=meta)},
        candles={Timeframe.M3: (candle,)},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.RANGE, frozenset(), ("manage-test",), BASE, 1
        ),
    )


class _RaisingBracket:
    """A bracket source that fails so the liquidation guard abstains (EXCHANGE_DEGRADED path)."""

    def current(self, symbol, now):
        raise RuntimeError("venue bracket unavailable")


def _manage_pipeline(assembled, *, bracket_source=None):
    return ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=assembled.source,
        bracket_source=bracket_source or assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )


def _open_protective_count(assembled) -> int:
    return len(assembled.effect_store.read_open_protective_positions())


def test_invalidation_breach_flattens_the_position(tmp_path) -> None:
    # A mark below the 04 invalidation (62000) resolves STRUCTURAL_INVALIDATION -> FULL_EXIT.
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61000.0))

    report = _manage_pipeline(assembled).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.open_positions == 1
    assert report.flattened == 1
    # The position is fully closed and its bracket is gone (a settled REDUCE close).
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    assert _open_protective_count(assembled) == 0


def test_take_profit_partial_reduces_and_rearms_the_residual(tmp_path) -> None:
    # A mark at the take-profit (66500) resolves TP1_REACHED -> PARTIAL_EXIT, then re-arms a STOP
    # for the residual runner.
    assembled, intent, client_order_id, entry_projection = _open_bracketed_position(tmp_path)
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0)
    )

    report = _manage_pipeline(assembled).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.reduced == 1
    assert report.rearmed == 1  # F9: the residual STOP re-arm is observable
    # The position is still open but smaller (a partial banked at TP1).
    open_after = assembled.effect_store.read_shadow_account().open_positions
    assert len(open_after) == 1
    residual = open_after[0].quantity
    assert residual < open_before
    # A fresh protective STOP was re-armed for the residual (the runner stays protected); the old
    # legs were superseded (only the new STOP remains active).
    positions = assembled.effect_store.read_open_protective_positions()
    assert len(positions) == 1
    stop_legs = [
        leg
        for leg in positions[0].protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET
        and leg.projection.status is ExecutionStatus.NEW
    ]
    assert len(stop_legs) == 1
    # F1: the exit lane would close the residual (current open), not the entry-filled snapshot.
    assert positions[0].open_quantity == pytest.approx(residual)


def test_unavailable_guard_degrades_to_a_protected_no_change(tmp_path) -> None:
    # No liquidation guard (bracket source fails) -> EXCHANGE_DEGRADED (P0) -> PROTECT_OR_EXIT.
    # F6: the armed STOP already sits at the target, so it is valid protection — no cancel+rearm
    # churn, a no_change (held). The position stays open and protected (never flattened).
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))
    stop_before = assembled.effect_store.read_projection(f"protect:{client_order_id}")

    report = _manage_pipeline(assembled, bracket_source=_RaisingBracket()).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.held == 1
    assert report.rearmed == 0  # F6: no churn — the existing STOP was untouched
    assert len(assembled.effect_store.read_shadow_account().open_positions) == 1
    # The original STOP is still armed at its recorded price (never canceled/re-placed).
    stop_after = assembled.effect_store.read_projection(f"protect:{client_order_id}")
    assert stop_after.status is ExecutionStatus.NEW
    assert stop_after == stop_before
    positions = assembled.effect_store.read_open_protective_positions()
    assert any(
        leg.order_kind is OrderKind.STOP_MARKET and leg.stop_price == _STOP_PRICE
        for leg in positions[0].protective_legs
    )


def test_exit_close_then_manage_is_no_double_close(tmp_path) -> None:
    # 이중청산 충돌쌍 #1: the exit lane's bracket trigger settles the position first (reducer
    # serialization); the manage lane then finds nothing to close (excluded by the reader).
    from auto_trade.app.exit_execution import ExitExecutionPipeline

    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    # A candle whose low crosses the stop (62000) closes it via the exit lane.
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, open_=63000.0, high=63500.0, low=61000.0, close=61500.0)
    )
    exit_pipeline = ExitExecutionPipeline(
        effect_store=assembled.effect_store,
        snapshot_source=assembled.snapshot_registry,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
    )
    exit_report = exit_pipeline.run_once(_EXIT_NOW)
    assert exit_report.closed == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()

    # The manage lane now sees no open protected position — no double close.
    manage_report = _manage_pipeline(assembled).run_once(_EXIT_NOW + timedelta(seconds=1))
    assert manage_report.open_positions == 0
    assert manage_report.flattened == 0
    assert manage_report.position_errors == ()


def test_flatten_then_rerun_is_idempotent(tmp_path) -> None:
    # Crash idempotency: a flatten closes the position; a re-run against the same snapshot finds
    # nothing to close (the settled position is excluded) — no double effect.
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61000.0))
    pipeline = _manage_pipeline(assembled)

    first = pipeline.run_once(_WATERMARK)
    assert first.flattened == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()

    second = pipeline.run_once(_WATERMARK + timedelta(seconds=5))
    assert second.open_positions == 0
    assert second.flattened == 0
    assert second.position_errors == ()
    # Exactly one close fill was ever recorded for this position.
    fills = assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
    reduce_fills = [f for f in fills if f.action.value == "reduce"]
    assert len(reduce_fills) == 1


def _exit_pipeline(assembled):
    from auto_trade.app.exit_execution import ExitExecutionPipeline

    return ExitExecutionPipeline(
        effect_store=assembled.effect_store,
        snapshot_source=assembled.snapshot_registry,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
    )


def _late_stop_candle(symbol, *, low):
    """A closed M3 candle whose open_time == the manage re-arm instant (so the residual STOP,
    armed at _WATERMARK, is active for it) and whose low crosses the residual STOP."""
    open_time = _WATERMARK
    close_time = _WATERMARK + timedelta(minutes=3)
    candle = CandleBar(
        open_time=open_time,
        close_time=close_time,
        open=63000.0,
        high=63500.0,
        low=low,
        close=61500.0,
        volume=10.0,
    )
    return SymbolSnapshot(
        frame_id=f"late-exit:{symbol}",
        symbol=symbol,
        captured_at=close_time,
        coherent_watermark=close_time,
        fields={},
        candles={Timeframe.M3: (candle,)},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.RANGE, frozenset(), ("late-exit",), BASE, 1
        ),
    )


def test_residual_stop_after_partial_closes_the_residual(tmp_path) -> None:
    # F1 keystone (grok repro ① inverted): after a TP1 partial the re-armed STOP protects the
    # RESIDUAL; a candle crossing it closes exactly the residual (a stale entry-filled snapshot
    # would trip the close-position full-equality guard and become un-closeable).
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 67000.0))
    _manage_pipeline(assembled).run_once(_WATERMARK)
    residual = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    assert residual > 0

    # A later candle crosses the residual STOP (62000) -> the exit lane closes the residual.
    assembled.snapshot_registry.publish(_late_stop_candle(intent.symbol, low=61000.0))
    report = _exit_pipeline(assembled).run_once(_WATERMARK + timedelta(minutes=3))

    assert report.position_errors == ()
    assert report.closed == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()


def test_partial_crash_before_supersede_stays_protected_and_converges(
    tmp_path, monkeypatch
) -> None:
    # F2 crash-window: a crash after reduce+rearm but before the old-leg supersede leaves the
    # residual protected (old + new legs) and re-running converges with no double reduce.
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 67000.0))
    pipeline = _manage_pipeline(assembled)

    original = pipeline._supersede
    calls = {"n": 0}

    def crashing(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("crash before supersede commit")
        return original(*args, **kwargs)

    monkeypatch.setattr(pipeline, "_supersede", crashing)
    first = pipeline.run_once(_WATERMARK)
    assert first.position_errors  # the crash was captured (per-position isolation)
    # The residual is still protected (a live STOP remains — old and/or new).
    positions = assembled.effect_store.read_open_protective_positions()
    assert any(
        leg.order_kind is OrderKind.STOP_MARKET and leg.projection.status is ExecutionStatus.NEW
        for leg in positions[0].protective_legs
    )

    # Re-run (recovered) converges: supersede completes, exactly one reduce fill total.
    monkeypatch.setattr(pipeline, "_supersede", original)
    second = pipeline.run_once(_WATERMARK + timedelta(seconds=1))
    assert second.position_errors == ()
    reduce_fills = [
        f
        for f in assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
        if f.action.value == "reduce"
    ]
    assert len(reduce_fills) == 1  # no double reduce across the crash
    still = assembled.effect_store.read_open_protective_positions()
    assert any(
        leg.order_kind is OrderKind.STOP_MARKET and leg.projection.status is ExecutionStatus.NEW
        for leg in still[0].protective_legs
    )


class _ThinDepth:
    """Wraps a depth source and scales the closing side down so a reduce only partially fills."""

    def __init__(self, inner):
        self._inner = inner

    def depth(self, symbol, limit):
        book = self._inner.depth(symbol, limit)
        # A single dust-sized bid level (keeps the best price, so the book stays valid vs asks) so
        # a close-side SELL fills only a tiny fraction of the open — a genuine partial.
        thin = (replace(book.bids[0], quantity=1e-5),)
        return replace(book, bids=thin)


def test_thin_book_partial_fill_keeps_protection_and_reports_partial(tmp_path) -> None:
    # F3 (thin-book honesty): a reduce that only partially fills reports ``partial`` (not a
    # success) and keeps the old bracket protecting the residual.
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61000.0))
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=_ThinDepth(assembled.source),
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )

    report = pipeline.run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.partial == 1
    assert report.flattened == 0  # a thin partial is NOT a completed flatten
    # The position is still open (a residual) and still protected by the original bracket.
    assert len(assembled.effect_store.read_shadow_account().open_positions) == 1
    positions = assembled.effect_store.read_open_protective_positions()
    assert any(
        leg.order_kind is OrderKind.STOP_MARKET and leg.projection.status is ExecutionStatus.NEW
        for leg in positions[0].protective_legs
    )


def test_partial_supersedes_the_old_take_profit_leg(tmp_path) -> None:
    # F8: when the 08 partial wins, the entry lane's full-close TP is canceled so the runner runs
    # on the STOP (a re-armed runner TP is deferred to 42i — asserted here to prevent baked-in
    # silence about the double mechanism).
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 67000.0))

    _manage_pipeline(assembled).run_once(_WATERMARK)

    take_profit = assembled.effect_store.read_projection(f"take-profit:{client_order_id}")
    assert take_profit.status is ExecutionStatus.CANCELED
    positions = assembled.effect_store.read_open_protective_positions()
    assert all(
        leg.order_kind is not OrderKind.TAKE_PROFIT_MARKET
        or leg.projection.status is not ExecutionStatus.NEW
        for leg in positions[0].protective_legs
    )


def test_manage_flatten_then_exit_is_no_double_close(tmp_path) -> None:
    # F9 reverse order: the manage lane flattens first; the exit lane then finds no open position
    # and its (now-canceled) bracket cannot re-trigger a second close.
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61000.0))

    manage_report = _manage_pipeline(assembled).run_once(_WATERMARK)
    assert manage_report.flattened == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()

    # A candle that would have crossed the (now-canceled) stop cannot re-close the gone position.
    assembled.snapshot_registry.publish(
        _candle_snapshot(intent.symbol, open_=63000.0, high=63500.0, low=61000.0, close=61500.0)
    )
    exit_report = _exit_pipeline(assembled).run_once(_EXIT_NOW + timedelta(seconds=1))
    assert exit_report.open_positions == 0
    assert exit_report.closed == 0
    assert exit_report.position_errors == ()


def test_wrong_side_take_profit_abstains_instead_of_crash_skipping(tmp_path, monkeypatch) -> None:
    # F5: a scenario target on the WRONG side of entry (a corrupt/mismatched scenario) must not
    # raise in PositionSnapshot and crash-skip the whole position every tick — the frame abstains
    # (take_profit_1=None) and the position is still managed (a benign HOLD here).
    from auto_trade.scenario.models import PriceBand

    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))
    stored = assembled.scenario_store.active_scenarios(BASE)[0]
    # Force the LONG target BELOW entry (wrong side) — PositionSnapshot would otherwise reject it.
    wrong = replace(
        stored,
        candidate=replace(
            stored.candidate,
            payoff=replace(
                stored.candidate.payoff,
                targets=(
                    replace(
                        stored.candidate.payoff.targets[0],
                        band=PriceBand(60000.0, 61000.0, 60500.0),
                    ),
                ),
            ),
        ),
    )
    pipeline = _manage_pipeline(assembled)
    monkeypatch.setattr(pipeline._scenario_store, "active_scenarios", lambda now: (wrong,))

    report = pipeline.run_once(_WATERMARK)

    assert report.position_errors == ()  # abstained, never crash-skipped
    assert report.held == 1
    assert len(assembled.effect_store.read_shadow_account().open_positions) == 1
