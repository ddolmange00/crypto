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

import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID
from auto_trade.app.manage_execution import ManageExecutionPipeline, _favorable_r
from auto_trade.execution.lifecycle import ExecutionStatus
from auto_trade.execution.models import OrderKind
from auto_trade.research.learn.events import build_event
from auto_trade.research.learn.ledger import EventConflict
from auto_trade.structure.models import LevelBookQuality
from auto_trade.position.conviction import Conviction
from auto_trade.position.evidence import MANAGE_CANDLE_WINDOW_BARS
from auto_trade.position.intent import DUST_RESIDUAL_FRACTION
from auto_trade.position.payoff import PayoffConfig, runner_trail_stop
from auto_trade.position.ports import ManageFrame, PositionSnapshot
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.risk.models import RiskLimits
from auto_trade.strategies.models import Side

from tests.auto_trade.app.test_exit_execution import (
    _EXIT_NOW,
    _STOP_PRICE,
    _candle_snapshot,
    _open_bracketed_position,
)
from tests.auto_trade.app.test_manage_add_execution import (
    _SynthGapBackfill,
    _attach_target_charter,
)
from tests.auto_trade.scan_fixtures import BASE

_WATERMARK = BASE + timedelta(minutes=6)  # == _EXIT_NOW; the fixture scenario expires at +30m


def _open_targeted_position(tmp_path):
    """Open the shared fixture and declare the target required for quantity realization."""
    opened = _open_bracketed_position(tmp_path)
    assembled, intent, *_ = opened
    _attach_target_charter(assembled, intent, second_entry="NONE")
    return opened


def _safe_hold_mark(assembled) -> float:
    """Return a mark above the durable stop and below entry for the shared LONG fixture."""
    position = assembled.effect_store.read_open_protective_positions()[0]
    stops = [
        leg.stop_price
        for leg in position.protective_legs
        if leg.stop_price is not None and leg.projection.status is ExecutionStatus.NEW
    ]
    assert stops
    current_stop = max(stops)
    assert current_stop < position.average_entry_price
    return current_stop + (position.average_entry_price - current_stop) * 0.5


def _mark_snapshot(
    symbol,
    mark,
    *,
    regime=MarketRegime.TREND,
    captured_at=None,
    funding=None,
    funding_quality=FieldQuality.VALID,
    extra_candles=None,
):
    """A coherent SymbolSnapshot carrying a VALID mark + one closed M3 candle.

    Hard facts read only the mark field (the closed candle feeds the deferred soft payoff-stop
    routes), so the candle OHLC is a fixed valid range independent of the mark.

    ``regime`` defaults to TREND to MATCH the entry fixture's open-time regime (``_open_bracketed_
    position`` opens in 'trend'), so that with birth_regime now wired (42i-d) the REGIME_TRANSITION
    soft fact stays SILENT for the tests that exercise other facts (TP1 / crash / wrong-side-TP).
    A caller that wants to drive a live regime shift passes a different regime explicitly.

    ``captured_at`` (default ``_WATERMARK``) bumps ONLY the capture instant so a second publish for
    the same symbol replaces the first (``snapshot_registry.publish`` drops a snapshot whose
    ``captured_at <= existing``); the coherent watermark stays ``_WATERMARK`` so the frame identity
    and the closed-bar guard are unchanged. A multi-tick test uses it to publish a fresh snapshot.
    """
    captured_at = captured_at or _WATERMARK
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
    fields = {"mark": Observed(value=mark, meta=meta)}
    if funding is not None:
        # A funding_rate field so the 42i-e funding_extreme_normalized disqualifier can read it
        # (FUNDING_FIELD == "funding_rate"). ``funding_quality`` lets a test drive a STALE grade so
        # _valid_field_value returns None and the predicate abstains (결측=발화 없음).
        funding_meta = replace(meta, quality=funding_quality)
        fields["funding_rate"] = Observed(value=funding, meta=funding_meta)
    return SymbolSnapshot(
        frame_id=f"manage-frame:{symbol}",
        symbol=symbol,
        captured_at=captured_at,
        coherent_watermark=_WATERMARK,
        fields=fields,
        # extra_candles lets a test add the invalidation TF (leg trigger TF, default H1) so the
        # closed-bar STRUCTURAL_INVALIDATION path (2026-07-23) is exercised end-to-end, not just the
        # M3-only case that always falls back to the mark.
        candles={Timeframe.M3: (candle,), **(extra_candles or {})},
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            regime, frozenset(), ("manage-test",), BASE, 1
        ),
    )


class _RaisingBracket:
    """A bracket source that fails so the liquidation guard abstains (EXCHANGE_DEGRADED path)."""

    def current(self, symbol, now):
        raise RuntimeError("venue bracket unavailable")


def _manage_pipeline(
    assembled, *, bracket_source=None, disqualifier_config=None, flow_reads_source=None,
    capture_manifest=None,
):
    # ``capture_manifest`` defaults to None (no coordinator) like most unit scopes; pass the real
    # manifest to exercise the capture-receipt lanes the composition root always wires.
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
        disqualifier_config=disqualifier_config,
        flow_reads_source=flow_reads_source,
        capture_manifest=capture_manifest,
    )


class _AdverseFlow:
    """A flow source whose reads fire ADVERSE_LIQUIDITY_SHIFT (P2 PARTIAL_EXIT) for a LONG.

    Two co-firing factors (OI unwind + taker flip, both price-adverse) meet ``adverse_min_factors``.
    ADVERSE is the conviction-INDEPENDENT partial driver (no ``conviction_action`` in the lattice), so
    it isolates the conviction effect on the SCALE-OUT FRACTION from the conviction effect on the
    elected ACTION (REGIME_TRANSITION would soften to a TIGHTEN under a live conviction).
    """

    def read(self, symbol, as_of):
        from auto_trade.position.flow_facts import FlowReads

        return FlowReads(
            oi_delta_z=-3.0,
            price_change_frac=-0.01,
            taker_ratio_run_signed=-4,
            taker_ratio_z=-2.0,
        )


def _open_protective_count(assembled) -> int:
    return len(assembled.effect_store.read_open_protective_positions())


def _macro_context_at(resolved_at):
    from auto_trade.market_data.macro_calendar import resolve_event_context
    from auto_trade.market_data.market_context import MacroField, MarketContext, UsMarketContext
    from auto_trade.market_data.us_session import MacroFreshness, UsSessionState

    field = MacroField(
        name="SPY", kind="etf", value=100.0, event_time=resolved_at,
        freshness=MacroFreshness.FRESH, change_pct=2.0, prev_close=100.0,
    )
    us = UsMarketContext(
        resolved_at=resolved_at, session_state=UsSessionState.REGULAR, fields={"SPY": field}
    )
    return MarketContext(
        resolved_at=resolved_at, us_market=us, events=resolve_event_context(resolved_at)
    )


def test_manage_reads_the_published_macro_context_pit_and_staleness_guarded(tmp_path) -> None:
    # B4 app read: the manage pipeline reads the latest published MarketContext, PIT- and staleness-
    # guarded. A pipeline with NO holder reads None (기존 거동); with a fresh publish it reads it; a
    # future-dated or ancient publish is refused.
    from datetime import timedelta

    from auto_trade.market_data.latest_context import LatestMarketContextHolder

    assembled, *_ = _open_bracketed_position(tmp_path)
    holder = LatestMarketContextHolder()
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        market_context_holder=holder,
        macro_context_max_age_seconds=600.0,
    )
    # Nothing published yet -> None.
    assert pipeline._latest_macro_context(_WATERMARK) is None
    # A fresh publish (resolved just before now) is read.
    fresh = _macro_context_at(_WATERMARK - timedelta(seconds=30))
    holder.publish(fresh)
    assert pipeline._latest_macro_context(_WATERMARK) is fresh
    # A future-dated context (clock skew) is refused (lookahead guard).
    holder.publish(_macro_context_at(_WATERMARK + timedelta(seconds=30)))
    assert pipeline._latest_macro_context(_WATERMARK) is None
    # An ancient context (older than max age) is refused.
    holder.publish(_macro_context_at(_WATERMARK - timedelta(seconds=1200)))
    assert pipeline._latest_macro_context(_WATERMARK) is None
    # A pipeline with no holder always reads None (byte-identical to the pre-B4 tick).
    assert _manage_pipeline(assembled)._latest_macro_context(_WATERMARK) is None


def _stored_with_add_leg(state):
    from types import SimpleNamespace

    from auto_trade.setup.models import LegRole, LegSpec, PriceBand, TriggerSpec

    add_spec = LegSpec(
        leg_id="add-1",
        role=LegRole.ADD,
        anchor_id="anchor",
        band=PriceBand(low=90.0, high=95.0, reference=92.0),
        trigger=TriggerSpec(event="e", confirmation="c", max_wait_seconds=60),
        allocation_frac=0.5,
        on_fail="skip",
    )
    leg1_spec = LegSpec(
        leg_id="leg-1",
        role=LegRole.LEG1,
        anchor_id="entry-anchor",
        band=PriceBand(low=98.0, high=102.0, reference=100.0),
        trigger=TriggerSpec(event="e", confirmation="c", max_wait_seconds=60),
        allocation_frac=0.5,
        on_fail="skip",
    )
    return SimpleNamespace(
        candidate=SimpleNamespace(
            legs=(leg1_spec, add_spec),
            payoff=SimpleNamespace(
                exit_policy=None,
                targets=(
                    SimpleNamespace(
                        band=PriceBand(low=105.0, high=110.0, reference=107.5)
                    ),
                ),
            ),
        ),
        legs=(SimpleNamespace(leg_id="add-1", runtime=SimpleNamespace(state=state)),),
    )


def test_planned_add_leg_reopens_clean_cancel_and_blocks_inflight(tmp_path) -> None:
    # batch-2: the 08 rung-consumption SSOT is the DURABLE effect store (a filled ADD order), NOT the
    # scenario LegRuntime. With NO filled ADD order for this position, a rung is available in every
    # pre-order state AND after a CANCELLED (the clean-cancel re-open — relaxing the 42i-f fail-CLOSED).
    # Every in-flight / genuine-terminal 05-lane state still blocks (dormant guard for the future 05
    # LEG2 wiring); a durably-filled rung is blocked by the effect-store check (tested in the ADD
    # execution keystone, not here — this fixture has no ADD orders).
    from auto_trade.entry.lifecycle import LegState

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _manage_pipeline(assembled)  # empty durable ADD set (no ADD orders)

    for reopen in (
        LegState.WAITING,
        LegState.APPROACHING,
        LegState.ARMED,
        LegState.CANCELLED,  # clean-cancel re-open (zero-fill, durable set empty)
    ):
        assert (
            pipeline._planned_add_leg(_stored_with_add_leg(reopen), position) is not None
        )
    for blocked in (
        LegState.INTENT_EMITTED,
        LegState.APPROVED,
        LegState.SUBMISSION_PENDING,
        LegState.WORKING,
        LegState.CANCEL_PENDING,
        LegState.PARTIALLY_FILLED,
        LegState.FILLED,
        LegState.REJECTED,
        LegState.EXPIRED,
        LegState.INVALIDATED,
    ):
        assert pipeline._planned_add_leg(_stored_with_add_leg(blocked), position) is None


def test_planned_add_leg_carries_persisted_conservative_target_edge(tmp_path) -> None:
    from auto_trade.entry.lifecycle import LegState

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _manage_pipeline(assembled)
    stored = _stored_with_add_leg(LegState.WAITING)

    long_plan = pipeline._planned_add_leg(stored, replace(position, tp1_consumed=True))
    short_plan = pipeline._planned_add_leg(
        stored,
        replace(position, position_side=Side.SHORT, tp1_consumed=True),
    )

    assert long_plan is not None and long_plan.target_near_edge == pytest.approx(105.0)
    assert short_plan is not None and short_plan.target_near_edge == pytest.approx(110.0)


def _stored_no_add_leg(thesis_kind):
    """A stored scenario with NO fee-covered LegRole.ADD rung, carrying a payoff.exit_policy."""
    from types import SimpleNamespace

    exit_policy = None if thesis_kind is None else SimpleNamespace(thesis_kind=thesis_kind)
    return SimpleNamespace(
        candidate=SimpleNamespace(legs=(), payoff=SimpleNamespace(exit_policy=exit_policy)),
        legs=(),
    )


def test_planned_add_leg_synthesizes_a_pyramid_permission_for_momentum_continuation(tmp_path) -> None:
    # #1-body 불타기 부활: a MOMENTUM/CONTINUATION scenario with NO fee-covered ladder rung still yields
    # a PERMISSION-ONLY plan (band None, synthetic pyramid leg_id) so the winner can PYRAMID off its own
    # dynamic band. MEAN_REVERSION (adverse late-chase) and a policy-less scenario yield NO plan.
    from auto_trade.setup.models import ThesisKind

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _manage_pipeline(assembled)  # empty durable ADD set (no filled pyramid yet)

    for kind in (ThesisKind.MOMENTUM, ThesisKind.CONTINUATION):
        plan = pipeline._planned_add_leg(_stored_no_add_leg(kind), position)
        assert plan is not None, f"{kind} should get a pyramid permission"
        assert plan.band is None, "a permission-only plan carries no ladder band"
        # PYR-1: the id is SEQUENCED by the units already on (none here -> unit 0), so the Turtle unit
        # cap can let the next unit through without breaking 06's per-rung idempotency.
        assert plan.leg_id == f"pyramid:{position.scenario_id}:0"

    # MEAN_REVERSION and a policy-less scenario get NO plan (no pyramiding):
    assert pipeline._planned_add_leg(_stored_no_add_leg(ThesisKind.MEAN_REVERSION), position) is None
    assert pipeline._planned_add_leg(_stored_no_add_leg(None), position) is None


def test_planned_add_leg_stops_at_the_turtle_unit_cap_but_never_caps_a_ladder(tmp_path) -> None:
    # PYR-1: the pyramid permission is bounded by UNIT COUNT (AddConfig.pyramid_max_adds), counted off
    # the DURABLE consumed-rung set — so the 4th pyramid is refused. A LADDER rung is a scenario-planned
    # leg and is NOT subject to that cap (it stays available with the pyramid budget fully spent).
    from auto_trade.entry.lifecycle import LegState
    from auto_trade.position.adds import AddConfig, pyramid_permission
    from auto_trade.setup.models import ThesisKind

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _manage_pipeline(assembled)
    config = pipeline._add_config
    stored = _stored_no_add_leg(ThesisKind.MOMENTUM)

    # With an EMPTY durable set the live producer issues unit 0 (its own read of the effect store).
    assert pipeline._planned_add_leg(stored, position).leg_id == f"pyramid:{position.scenario_id}:0"

    # Walk the cap on the SAME pure decision the producer delegates to, feeding back each consumed rung.
    consumed = set()
    for unit in range(config.pyramid_max_adds):
        plan = pyramid_permission(position.scenario_id, frozenset(consumed), config)
        assert plan is not None and plan.leg_id.endswith(f":{unit}")
        consumed.add(plan.leg_id)
    assert pyramid_permission(position.scenario_id, frozenset(consumed), config) is None

    # A LADDER rung is untouched by the pyramid cap (different branch, scenario-planned leg id).
    ladder = pipeline._planned_add_leg(_stored_with_add_leg(LegState.WAITING), position)
    assert ladder is not None and ladder.leg_id == "add-1" and ladder.band == (90.0, 95.0)
    assert AddConfig().pyramid_max_adds == 3  # LEG1 + 3 adds = the 4-unit Turtle maximum


def test_pyramid_permission_is_latched_to_one_issue_per_frame(tmp_path) -> None:
    # PYR-1 S2-2 (safety lens): a frozen frame (same coherent watermark for ~30s of ticks) must not
    # issue a CHAIN of units — the cushion bound caps a unit's SIZE, not how many small 06-approved
    # units one observation window can stack (each paying its own taker round trip).
    from auto_trade.setup.models import ThesisKind

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _manage_pipeline(assembled)
    stored = _stored_no_add_leg(ThesisKind.MOMENTUM)

    issued = [
        pipeline._planned_add_leg(stored, position, "frame-A") for _ in range(3)
    ]
    assert issued[0] is not None
    assert issued[1] is None and issued[2] is None, "one pyramid permission per (position, frame)"

    # A NEW frame (a fresh scan window, hence fresh reads) re-opens exactly one permission.
    assert pipeline._planned_add_leg(stored, position, "frame-B") is not None
    assert pipeline._planned_add_leg(stored, position, "frame-B") is None

    # The latch is pyramid-scoped: a real LADDER rung is unaffected (its own consumption SSOT gates it).
    from auto_trade.entry.lifecycle import LegState

    ladder_stored = _stored_with_add_leg(LegState.WAITING)
    assert pipeline._planned_add_leg(ladder_stored, position, "frame-B") is not None
    assert pipeline._planned_add_leg(ladder_stored, position, "frame-B") is not None


def test_cancel_resting_retires_a_pyramid_permission_visibly_and_stops_reissue(tmp_path, caplog) -> None:
    # PYR-1 S2-3 (safety lens): a pyramid permission has NO scenario leg row, so the scenario-store CAS
    # cannot retire it and the directive used to fall through as a SILENT no-op. It must now be
    # journaled AND actually stop the re-issue (a retirement that leaves no trace is indistinguishable
    # from one that never fired).
    import logging

    from auto_trade.position.intent import CancelRestingDirective
    from auto_trade.setup.models import ThesisKind

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    pipeline = _manage_pipeline(assembled)
    stored = _stored_no_add_leg(ThesisKind.MOMENTUM)

    permission = pipeline._planned_add_leg(stored, position, "frame-A")
    assert permission is not None
    directive = CancelRestingDirective(
        scenario_id=position.scenario_id,
        planned_add_leg_id=permission.leg_id,
        position_id=pipeline._position_id(position),
        decision_id="manage-cr-decision",
        idempotency_key="mng-cr-idem",
        reason="cancel_resting_assembled",
    )

    with caplog.at_level(logging.INFO, logger="auto_trade.app.manage_execution"):
        assert pipeline._execute_cancel_resting(directive, _WATERMARK) is True
    assert any("retired_pyramid_permission" in record.message for record in caplog.records)

    # Re-issue is 0 on every later frame (the retirement is not silently re-derived away).
    assert pipeline._planned_add_leg(stored, position, "frame-B") is None
    assert pipeline._planned_add_leg(stored, position, "frame-C") is None


def test_favorable_r_denominator_stays_original_entry_risk_after_add() -> None:
    # 42i-f judgment 1 LOCK: the manage-side favorable_r denominator is the ORIGINAL entry per-unit
    # risk (initial_risk_cash / initial_quantity), FIXED even after an ADD moves avg_entry — R is
    # never re-based to the post-ADD blended risk.
    initial_risk_cash = 20.0  # entry qty 2 @ per-unit stop distance 10
    initial_quantity = 2.0
    # Pre-ADD: avg_entry 100, mark 110 -> (110 - 100) / 10 = +1.0 R.
    assert _favorable_r(Side.LONG, 110.0, 100.0, initial_risk_cash, initial_quantity) == pytest.approx(1.0)
    # After an ADD blends avg_entry up to 105: the DENOMINATOR is unchanged (10), so R re-reads only
    # from the moved avg_entry -> (110 - 105) / 10 = +0.5 R. A denominator re-based to the post-ADD
    # blended risk would have spuriously reset a proven runner's R.
    assert _favorable_r(Side.LONG, 110.0, 105.0, initial_risk_cash, initial_quantity) == pytest.approx(0.5)
    # The denominator is provably the original per-unit risk: dR/dmark = 1 / stop_distance = 0.1,
    # independent of avg_entry.
    r_hi = _favorable_r(Side.LONG, 120.0, 105.0, initial_risk_cash, initial_quantity)
    r_lo = _favorable_r(Side.LONG, 110.0, 105.0, initial_risk_cash, initial_quantity)
    assert (r_hi - r_lo) / (120.0 - 110.0) == pytest.approx(0.1)
    # SHORT symmetry (favorable move is a price fall).
    assert _favorable_r(Side.SHORT, 90.0, 100.0, initial_risk_cash, initial_quantity) == pytest.approx(1.0)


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


def _invalidation_tf_candle(boundary: float, close: float):
    # A CLOSED H1 bar (the fixture leg's trigger TF is "1h") whose LOW pierces the durable
    # invalidation intra-bar but whose CLOSE is the caller's value. close_time == the M3 bar's.
    return {
        Timeframe.H1: (
            CandleBar(
                open_time=BASE + timedelta(minutes=3) - timedelta(hours=1),
                close_time=BASE + timedelta(minutes=3),
                open=boundary + 100.0,
                high=max(close, boundary) + 200.0,
                low=boundary - 200.0,
                close=close,
                volume=10.0,
            ),
        )
    }


def test_invalidation_wick_that_bar_closes_above_does_NOT_flatten(tmp_path) -> None:
    # The invalidation-TF wick pierces the durable boundary, but both its close and the recovered live
    # mark are above it. STRUCTURAL_INVALIDATION therefore does not fire.
    assembled, intent, _client_order_id, _ = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    boundary = next(leg.stop_price for leg in position.protective_legs if leg.stop_price is not None)
    recovered_mark = _safe_hold_mark(assembled)
    assembled.snapshot_registry.publish(
        _mark_snapshot(
            intent.symbol,
            recovered_mark,
            extra_candles=_invalidation_tf_candle(boundary, recovered_mark),
        )
    )

    report = _manage_pipeline(assembled).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.flattened == 0  # NOT flattened — closed bar confirmed the thesis is still alive
    assert assembled.effect_store.read_shadow_account().open_positions != ()


def test_invalidation_confirmed_by_closed_bar_flattens(tmp_path) -> None:
    # Counterpart: the H1 bar closes below the durable boundary even though the live mark recovered.
    assembled, intent, _client_order_id, _ = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    boundary = next(leg.stop_price for leg in position.protective_legs if leg.stop_price is not None)
    assembled.snapshot_registry.publish(
        _mark_snapshot(
            intent.symbol,
            _safe_hold_mark(assembled),
            extra_candles=_invalidation_tf_candle(boundary, boundary - 10.0),
        )
    )

    report = _manage_pipeline(assembled).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.flattened == 1  # closed bar confirmed the break -> flattened
    assert assembled.effect_store.read_shadow_account().open_positions == ()


def test_manage_holds_on_stale_frame_instead_of_acting(tmp_path) -> None:
    # Fix #12: with the mark-freshness policy wired, the manage tick refuses to act on a frame whose
    # coherent watermark is older than the freshness bound (layer parity with the watch tick). The
    # SAME invalidation-breach mark that flattens on a fresh frame HOLDs on a stale one — the stale
    # frame never reaches classification.
    from auto_trade.app.bootstrap import _mark_freshness_policy

    policy = _mark_freshness_policy()
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    # A frame whose coherent_watermark == _WATERMARK, with a mark that would flatten if fresh.
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61000.0))
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        mark_freshness_policy=policy,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )
    # Decision clock far beyond the frame's coherent watermark -> frame age exceeds the bound.
    stale_now = _WATERMARK + timedelta(
        seconds=policy.max_transport_age_seconds + 60.0
    )

    report = pipeline.run_once(stale_now)

    assert report.position_errors == ()
    assert report.open_positions == 1
    assert report.flattened == 0  # stale frame -> HOLD (no flatten despite the breach mark)
    assert report.held == 1
    # The position remains open and protected (nothing was acted on).
    assert assembled.effect_store.read_shadow_account().open_positions != ()


def test_manage_holds_on_future_frame_instead_of_acting(tmp_path) -> None:
    # Future-frame symmetry (mirrors ``snapshot_registry.current()``'s coherent_watermark <= watermark
    # guard): the manage tick reads ``latest()`` (no future filter), so a frame whose coherent
    # watermark LEADS the decision clock (negative age) must HOLD too — acting on it would consume
    # evidence from the future of the decision (a lookahead). The SAME breach mark that flattens on a
    # fresh frame HOLDs when the decision clock is BEFORE the frame's watermark.
    from auto_trade.app.bootstrap import _mark_freshness_policy

    policy = _mark_freshness_policy()
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61000.0))
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        mark_freshness_policy=policy,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )
    # Decision clock BEFORE the frame's coherent watermark -> negative frame age (a future frame).
    future_now = _WATERMARK - timedelta(seconds=5)

    report = pipeline.run_once(future_now)

    assert report.position_errors == ()
    assert report.open_positions == 1
    assert report.flattened == 0  # future frame -> HOLD (no flatten despite the breach mark)
    assert report.held == 1
    assert assembled.effect_store.read_shadow_account().open_positions != ()


def test_cap_partial_reduce_add_intervention_raises_allowed_but_holds_floor() -> None:
    # §3-J honest bound for ``_cap_partial_reduce``: the runner-FLOOR (safety) invariant ALWAYS holds
    # (cumulative TP1 reduction can never push open below the durable floor), but an 08 ADD that fills
    # between the first TP1 fire and a retry raises ``open_now`` by add_qty — and the first-write-wins
    # floor scalar does not track it — so the absolute-target bound loosens by add_qty. This locks
    # that documented real behavior so it can never silently drift.
    from types import SimpleNamespace

    from auto_trade.app.manage_execution import ManageExecutionPipeline
    from auto_trade.execution.models import ManagementApproval, OrderAction, PositionRef

    pipeline = object.__new__(ManageExecutionPipeline)  # _cap_partial_reduce reads no instance state

    def _tp1_reduce_approval(quantity: float) -> ManagementApproval:
        return ManagementApproval(
            management_approval_id="mnga-tp1",
            position_ref=PositionRef(
                scenario_id="s", leg_id="l", symbol="BTCUSDT", side=Side.LONG
            ),
            action=OrderAction.REDUCE,
            quantity=quantity,
            close_position=False,
            stop_price=None,
            take_profit_price=None,
            issued_at=_WATERMARK,
            expires_at=_WATERMARK + timedelta(minutes=1),
        )

    # Floor pinned at 3.0 (open_at_first_fire 5.0 - target 2.0). No ADD: open stays 5.0 -> allowed is
    # exactly the absolute target (2.0); a larger directive caps down to it (never over-close).
    no_add = SimpleNamespace(tp1_residual_floor=3.0, open_quantity=5.0)
    approval, floor_to_persist, exhausted = pipeline._cap_partial_reduce(
        no_add, _tp1_reduce_approval(2.0)
    )
    assert not exhausted and floor_to_persist is None  # floor already pinned (not the first fire)
    assert approval.quantity == pytest.approx(2.0)  # allowed == target (absolute target respected)
    capped, _, _ = pipeline._cap_partial_reduce(no_add, _tp1_reduce_approval(9.9))
    assert capped.quantity == pytest.approx(2.0)  # over-large directive capped to the target

    # An ADD of 1.0 grew open to 6.0. allowed == open - floor == 3.0 == target(2) + add_qty(1): the
    # documented loosened bound. But the runner FLOOR still holds exactly (open - allowed == floor).
    with_add = SimpleNamespace(tp1_residual_floor=3.0, open_quantity=6.0)
    grown, _, _ = pipeline._cap_partial_reduce(with_add, _tp1_reduce_approval(9.9))
    assert grown.quantity == pytest.approx(3.0)  # loosened by add_qty (ADD units joined the runner)
    assert with_add.open_quantity - grown.quantity == pytest.approx(3.0)  # runner floor never breached


def test_partial_reduces_and_rearms_the_residual(tmp_path) -> None:
    # A PARTIAL_EXIT reduces and re-arms a STOP for the residual runner. S3 (2026-07-27): the driver
    # is a real judgment fact (REGIME_TRANSITION — the fixture opens in 'trend', the tick reads RANGE),
    # not the bare TP1 price touch, which is now a P4 HOLD observation.
    assembled, intent, client_order_id, entry_projection = _open_targeted_position(tmp_path)
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0, regime=MarketRegime.RANGE)
    )

    report = _manage_pipeline(assembled).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.reduced == 1
    assert report.rearmed == 1  # F9: the residual STOP re-arm is observable
    # The position is still open but smaller (a partial was banked).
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


def test_latching_partial_exit_never_zeno_loops_into_dust() -> None:
    # ZENO REGRESSION (2026-07-20 live incident, BNBUSDT scenario-5e12dc1babfed77d21e2): a LATCHING
    # situation (SCENARIO_EXPIRED — permanently true once the expiry instant passes) resolves to a
    # FRACTIONAL PARTIAL_EXIT (``exit_fraction * open_quantity``, recomputed against the CURRENT
    # residual every tick). With no episode-consumption bound the reduce quantity decays
    # geometrically (q_n = f(1-f)^n * Q0) and never reaches zero, minting one dust fill per watch
    # tick forever — 47 sub-1e-6 fills vs 49 real ones in the live ledger. The #6 tp1_residual_floor
    # cap did NOT bound it because that cap was gated on TP1_REACHED being the firing situation.
    #
    # Contract locked: the durable partial-exit runner floor is pinned on the FIRST partial of ANY
    # situation and caps every later partial, so repeated latching ticks exhaust to HOLD instead of
    # nibbling. The fixture scenario expires at BASE+30m (see _WATERMARK), so a decision clock past
    # it latches SCENARIO_EXPIRED on every tick.
    # Driven at the defective seam (``_execute_plan``'s ReduceDirective branch) with the live
    # incident's exact numbers: exit_fraction 0.4826 against BNBUSDT's 34.671-unit open. The venue
    # side is stubbed (no store/book needed) and the durable floor is threaded tick-to-tick exactly
    # as ``_fill_reduce``'s first-write-wins marker persists it.
    from types import SimpleNamespace

    from auto_trade.execution.models import ManagementApproval, OrderAction, PositionRef
    from auto_trade.position.intent import BracketSupersede, ReduceDirective, SupersedeScope
    from auto_trade.position.models import MANAGE_POLICY_VERSION, Situation

    exit_fraction = 0.4826
    open_quantity = 34.671
    original_open = open_quantity
    durable_floor = None  # the position row's tp1_residual_floor (None until first pinned)
    reduced_quantities: list[float] = []

    pipeline = object.__new__(ManageExecutionPipeline)
    # Stub the venue side: record the quantity the lane actually sends, report a full fill, and
    # skip the residual re-arm (returning no coids short-circuits before ``_supersede``).
    def _record_reduce(plan, approval, position, mark, lease, now, **kwargs):
        reduced_quantities.append(approval.quantity)
        _record_reduce.floor = kwargs.get("partial_floor")
        return "full"

    pipeline._market_reduce = _record_reduce
    pipeline._arm_residual_stop = lambda *a, **k: ()

    for _ in range(12):
        approval = ManagementApproval(
            management_approval_id="mnga-expired",
            position_ref=PositionRef(
                scenario_id="s", leg_id="l", symbol="BNBUSDT", side=Side.LONG
            ),
            action=OrderAction.REDUCE,
            quantity=exit_fraction * open_quantity,  # the per-tick re-application (intent.py:575)
            close_position=False,
            stop_price=None,
            take_profit_price=None,
            issued_at=_WATERMARK,
            expires_at=_WATERMARK + timedelta(minutes=1),
        )
        plan = SimpleNamespace(
            directive=ReduceDirective(
                approval=approval,
                supersede=BracketSupersede(
                    reason="partial reduce residual re-arm",
                    residual_quantity=open_quantity - approval.quantity,
                    full_close=False,
                    scope=SupersedeScope.ALL_PROTECTIVE_LEGS,
                ),
            ),
            # The LATCHING driver: SCENARIO_EXPIRED, never TP1 (elected or suppressed). The
            # ``policy_version`` is the LATTICE's own stamp — the Zeno cap is bypassed only for the
            # absolute-target producers (SIGNAL_DECAY / the declarative playbook), so a stub without
            # it would exercise a decision shape the real resolver never emits.
            decision=SimpleNamespace(
                situation=Situation.SCENARIO_EXPIRED,
                suppressed_situations=frozenset(),
                idempotency_key="mng-expired",
                policy_version=MANAGE_POLICY_VERSION,
            ),
        )
        position = SimpleNamespace(
            open_quantity=open_quantity,
            tp1_residual_floor=durable_floor,
            entry_client_order_id="v3e-zeno",
            # 2026-08-05 partial gap guard 가 읽는 실물 필드 — 빈 튜플 = 살아있는 STOP 레그
            # 없음 → 가드 미적용(이 테스트의 관심사인 Zeno 루프 판정만 남긴다).
            protective_legs=(),
        )
        _record_reduce.floor = None
        before = len(reduced_quantities)
        pipeline._execute_plan(plan, position, 573.1, object(), _WATERMARK)
        if len(reduced_quantities) > before:
            open_quantity -= reduced_quantities[-1]
            if durable_floor is None and _record_reduce.floor is not None:
                durable_floor = _record_reduce.floor  # first-write-wins, as the marker persists it

    # The Zeno signature: one ever-shrinking reduce per tick, forever. Before the fix this is 12
    # reduces decaying to 3e-5 of the original; after it the partial episode is bounded to one.
    assert len(reduced_quantities) <= 1, f"zeno partial loop: {reduced_quantities}"
    # No reduce may be economically meaningless relative to the position it is reducing.
    for quantity in reduced_quantities:
        assert quantity > original_open * DUST_RESIDUAL_FRACTION, (
            f"dust reduce {quantity} against open {original_open}: {reduced_quantities}"
        )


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
        backfill_source=_SynthGapBackfill(),
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        taker_fee_rate=assembled.effect_store.shadow_fee_rate,
        latency_adverse_move_bps=0.0,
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
        backfill_source=_SynthGapBackfill(),
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        taker_fee_rate=assembled.effect_store.shadow_fee_rate,
        latency_adverse_move_bps=0.0,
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
    assembled, intent, client_order_id, _ = _open_targeted_position(tmp_path)
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0, regime=MarketRegime.RANGE)
    )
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
    assembled, intent, client_order_id, _ = _open_targeted_position(tmp_path)
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0, regime=MarketRegime.RANGE)
    )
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


class _FutureDepth:
    """Stamps the depth's receive time into a FIXED future instant, so the book the fill consumes
    was received AFTER the tick's ``now``. The recorded fill's observed_at must equal that receive
    instant (book.as_of), never the earlier tick ``now`` — stamping ``now`` would backdate future
    market data into the past (PIT/learning lookahead)."""

    def __init__(self, inner, received_at):
        self._inner = inner
        self._received_at = received_at

    def depth(self, symbol, limit):
        return replace(self._inner.depth(symbol, limit), received_at=self._received_at)


def _reduce_fill_observed_at(effect_store) -> datetime:
    with sqlite3.connect(effect_store._path) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT last_observed_at FROM execution_projections "
            "WHERE client_order_id LIKE 'mng-reduce:%'"
        ).fetchone()
    assert row is not None and row["last_observed_at"] is not None
    return datetime.fromisoformat(row["last_observed_at"])


def test_reduce_fill_observed_at_is_the_consumed_book_receive_time_not_tick_now(
    tmp_path,
) -> None:
    # Lookahead fix: a REDUCE fill consumes a book received LATER in the tick (future received_at).
    # The recorded ExecutionEvent.observed_at must equal that book.as_of (the honest fill clock),
    # never the tick-start ``now`` — the old code stamped ``now``, backdating future data.
    assembled, intent, _client_order_id, _ = _open_targeted_position(tmp_path)
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0, regime=MarketRegime.RANGE)
    )
    # A book received a few seconds INTO the tick (after the tick-start ``now``) — the realistic
    # bug shape. Kept inside the manage lease TTL (60s) so the effect fence (which reads
    # observed_at) still validates; the point under test is the recorded observed_at, not leasing.
    future_receive = _WATERMARK + timedelta(seconds=5)
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=_FutureDepth(assembled.source, future_receive),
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
    assert report.reduced == 1
    observed_at = _reduce_fill_observed_at(assembled.effect_store)
    assert observed_at == future_receive  # == book.as_of (consumed receive time)
    assert observed_at != _WATERMARK  # NOT the tick-start now (the old lookahead bug)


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
    assembled, intent, client_order_id, _ = _open_targeted_position(tmp_path)
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0, regime=MarketRegime.RANGE)
    )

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
    from auto_trade.setup.models import PriceBand

    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, _safe_hold_mark(assembled)))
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
    monkeypatch.setattr(
        pipeline._scenario_store,
        "active_scenarios",
        lambda now, include_scenario_ids=None: (wrong,),
    )

    report = pipeline.run_once(_WATERMARK)

    assert report.position_errors == ()  # abstained, never crash-skipped
    assert report.held == 1
    assert len(assembled.effect_store.read_shadow_account().open_positions) == 1


def test_frame_carries_scenario_exit_policy(tmp_path, monkeypatch) -> None:
    # S2 (2026-07-22): the assembled manage frame must carry the birth scenario's ExitPolicy onto the
    # snapshot so the single manage path can read it (thesis_kind/style parameterization for the
    # signal-exit slices S3/S4). Delivery only — unconsumed here, so behaviour is unchanged; this
    # locks the wiring. When the scenario declares NO policy the snapshot field stays None.
    from auto_trade.setup.models import ExitPolicy, ExitStyle, ThesisKind

    assembled, intent, _client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))
    stored = assembled.scenario_store.active_scenarios(BASE)[0]

    # Default fixture scenario declares no exit policy -> field is None (byte-identical delivery).
    assert stored.candidate.payoff.exit_policy is None

    policy = ExitPolicy(
        thesis_kind=ThesisKind.MOMENTUM,
        style=ExitStyle.SCALP,
        runner_fraction=0.3,
        structural_ceiling=stored.candidate.payoff.targets[0].band,
    )
    seeded = replace(
        stored,
        candidate=replace(
            stored.candidate,
            payoff=replace(stored.candidate.payoff, exit_policy=policy),
        ),
    )
    pipeline = _manage_pipeline(assembled)
    monkeypatch.setattr(
        pipeline._scenario_store,
        "active_scenarios",
        lambda now, include_scenario_ids=None: (seeded,),
    )

    captured: list[ManageFrame] = []
    original = pipeline._assemble_frame

    def _spy(*args, **kwargs):
        frame = original(*args, **kwargs)
        captured.append(frame)
        return frame

    monkeypatch.setattr(pipeline, "_assemble_frame", _spy)

    pipeline.run_once(_WATERMARK)

    assert captured, "the manage tick assembled a frame for the open position"
    assert captured[0].position.exit_policy == policy
    expected_judgment = (
        seeded.candidate.invalidation.boundary
        + seeded.candidate.invalidation.noise_buffer
    )
    assert captured[0].position.invalidation_judgment_price == pytest.approx(
        expected_judgment
    )


def test_pre_target_signal_decay_never_enters_the_partial_cap_lane(tmp_path, monkeypatch) -> None:
    # S1-prime: signal decay before the declared target may tighten protection but cannot realize
    # quantity. Consequently the partial cap lane is not consulted and inventory stays unchanged.
    import auto_trade.position.service as svc
    from auto_trade.setup.models import ExitPolicy, ExitStyle, ThesisKind

    assembled, intent, _client_order_id, _ = _open_bracketed_position(tmp_path)
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    stored = assembled.scenario_store.active_scenarios(BASE)[0]
    policy = ExitPolicy(
        thesis_kind=ThesisKind.CONTINUATION, style=ExitStyle.SWING, runner_fraction=0.2
    )
    seeded = replace(
        stored,
        candidate=replace(
            stored.candidate,
            payoff=replace(stored.candidate.payoff, exit_policy=policy),
        ),
    )
    # Winning mark -> favorable_r above the proof floor; forced health 0.3 (below the CONTINUATION
    # hold-full band 0.45) -> a decayed signal. 2026-07-23 PRICE-PEAK gate: a CONTINUATION SIGNAL_DECAY
    # also needs price to have GIVEN BACK from its peak, so inject a (favorable_r, max_favorable_r) pair
    # with a give-back (fav 1.0R, peak 2.0R -> giveback 1.0R >= g1 0.75 -> full price_confirm) so the
    # peak-gated ratchet fires. (Isolating the _cap_partial_reduce bypass is this test's point.)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 64500.0))
    monkeypatch.setattr(svc, "signal_health", lambda *a, **k: 0.3)
    pipeline = _manage_pipeline(assembled)
    monkeypatch.setattr(pipeline, "_favorable_r_pair", lambda position, mark: (1.0, 2.0))
    monkeypatch.setattr(
        pipeline._scenario_store,
        "active_scenarios",
        lambda now, include_scenario_ids=None: (seeded,),
    )
    cap_calls: list[int] = []
    original_cap = pipeline._cap_partial_reduce

    def _spy_cap(position, approval):
        cap_calls.append(1)
        return original_cap(position, approval)

    monkeypatch.setattr(pipeline, "_cap_partial_reduce", _spy_cap)

    report = pipeline.run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.reduced == 0
    assert cap_calls == []
    open_after = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    assert open_after == open_before


# ============================ 42i-a/b R/MFE wiring ============================


def _reduce_fills(assembled):
    return [
        f
        for f in assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
        if f.action.value == "reduce"
    ]


def test_a_partial_at_the_tp1_coordinate_banks_the_marker_exactly_once(tmp_path) -> None:
    # 42i-a repeated-TP1 fix, S3 semantics (2026-07-27): a partial taken while the mark sits at/past
    # the take-profit coordinate banks the tp1_consumed marker ONCE (the touch itself is a P4 HOLD
    # observation; the partial is driven by REGIME_TRANSITION here and TP1_REACHED rides suppressed).
    # The durable marker then suppresses the target on the next tick (a fresh frame_id would otherwise
    # re-fire TP1_REACHED forever).
    assembled, intent, client_order_id, _ = _open_targeted_position(tmp_path)
    pipeline = _manage_pipeline(assembled)

    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0, regime=MarketRegime.RANGE)
    )
    first = pipeline.run_once(_WATERMARK)
    assert first.position_errors == ()
    assert first.reduced == 1
    assert len(_reduce_fills(assembled)) == 1
    assert assembled.effect_store.read_open_protective_positions()[0].tp1_consumed is True

    # Second tick, mark still at the target and the regime back at birth (so the partial driver is
    # silent): tp1_consumed abstains the target — no fact, no second partial.
    assembled.snapshot_registry.publish(
        _mark_snapshot(
            intent.symbol,
            67000.0,
            regime=MarketRegime.TREND,
            captured_at=_WATERMARK + timedelta(seconds=5),
        )
    )
    second = pipeline.run_once(_WATERMARK + timedelta(seconds=5))
    assert second.position_errors == ()
    assert second.reduced == 0
    assert second.flattened == 0
    assert len(_reduce_fills(assembled)) == 1  # still exactly one banked partial


class _FractionalDepth:
    """Wraps a depth source and caps the closing side to a FIXED absolute quantity, so a TP1 reduce
    fills a LARGE chunk of the target but NOT all of it — the near-complete partial (codex 0.49/0.5
    shape) that re-fires and, without the #6 cap, would over-close past the target."""

    def __init__(self, inner, bid_quantity: float):
        self._inner = inner
        self._bid_quantity = bid_quantity

    def depth(self, symbol, limit):
        book = self._inner.depth(symbol, limit)
        capped = (replace(book.bids[0], quantity=self._bid_quantity),)
        return replace(book, bids=capped)


def test_partial_refire_never_over_closes_past_the_target(tmp_path) -> None:
    # #6: a partial that re-fires each tick (here the level-triggered REGIME_TRANSITION, which stays
    # true while the live regime differs from birth) must NOT accumulate past the original target. The
    # durable runner floor (open_at_first_fire - target), pinned on the first partial, caps every
    # retry to the remaining quantity, so the position never closes below the floor (winner-runner).
    assembled, intent, _client_order_id, _ = _open_targeted_position(tmp_path)
    open_before = assembled.effect_store.read_open_protective_positions()[0].open_quantity
    # A per-tick fill of 0.2*open — below the scale-out target (fraction >= 0.3) so tick 1 is a genuine
    # partial, big enough that a few re-fires would over-close WITHOUT the cap.
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=_FractionalDepth(assembled.source, 0.2 * open_before),
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
    )
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0, regime=MarketRegime.RANGE)
    )

    first = pipeline.run_once(_WATERMARK)
    assert first.position_errors == ()
    assert first.partial == 1  # a near-complete partial (thin cap), NOT a full reduce

    position = assembled.effect_store.read_open_protective_positions()[0]
    floor = position.tp1_residual_floor
    assert floor is not None  # the runner floor was pinned durably on the first partial
    assert 0.0 < floor < open_before
    target = open_before - floor  # the episode's fixed target quantity

    # Re-fire the partial repeatedly; the position must never close below the floor.
    for i in range(1, 8):
        assembled.snapshot_registry.publish(
            _mark_snapshot(
                intent.symbol,
                67000.0,
                regime=MarketRegime.RANGE,
                captured_at=_WATERMARK + timedelta(seconds=5 * i),
            )
        )
        report = pipeline.run_once(_WATERMARK + timedelta(seconds=5 * i))
        assert report.position_errors == ()
        current = assembled.effect_store.read_open_protective_positions()[0]
        assert current.open_quantity >= floor - 1e-9  # never over-closes past the target

    final = assembled.effect_store.read_open_protective_positions()[0]
    # The runner floor is retained EXACTLY (cumulative reduction == target, never more), and the TP1
    # coordinate is banked so the touch no longer re-fires.
    assert final.open_quantity == pytest.approx(floor, abs=1e-9)
    assert final.tp1_consumed is True
    total_reduced = sum(f.quantity for f in _reduce_fills(assembled))
    assert total_reduced == pytest.approx(target, abs=1e-9)


def test_time_budget_exhausted_thesis_alive_holds_not_flattens(tmp_path, monkeypatch, caplog) -> None:
    # 42i-b time budget wiring: entry_fill_instant + max_holding_seconds is the deadline. A benign
    # mark (above invalidation, below TP, above the liq guard, fully protected) fires no other hard
    # fact — so the thesis is structurally ALIVE.
    # S3 (2026-07-25 대표님 A "무효화선이 진짜 손절선, 시간은 손절선 아님"): TIME_BUDGET_EXHAUSTED on a
    # thesis-alive position no longer FLATTENS on the clock — it softens to the TIGHTEN_STOP trail
    # (which here abstains for want of an anchor → HOLD-equivalent), so the position stays OPEN instead
    # of being clock-culled and immediately re-entered (the 86% soft-exit churn this slice removes). A
    # thesis-DEAD (death fact out-ranks) or unevaluable-R or beyond-−1R position still flattens.
    from dataclasses import replace as _replace

    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 64500.0))
    stored = assembled.scenario_store.active_scenarios(BASE)[0]
    # Shrink the holding budget so the deadline (fill @ BASE + 60s) precedes the tick watermark
    # (BASE + 6m); expires_at stays far, so SCENARIO_EXPIRED never preempts.
    short_budget = _replace(
        stored,
        candidate=_replace(
            stored.candidate,
            payoff=_replace(stored.candidate.payoff, max_holding_seconds=60),
        ),
    )
    pipeline = _manage_pipeline(assembled)
    monkeypatch.setattr(
        pipeline._scenario_store,
        "active_scenarios",
        lambda now, include_scenario_ids=None: (short_budget,),
    )

    with caplog.at_level("INFO", logger="auto_trade.app.manage_execution"):
        report = pipeline.run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.flattened == 0  # S3: thesis-alive → not clock-flattened
    assert report.held == 1  # trail abstained (no anchor) → HOLD-equivalent, position kept
    assert "time_budget_exhausted" in caplog.text
    assert "tighten_stop" in caplog.text  # softened from FULL_EXIT to the trail
    assert assembled.effect_store.read_shadow_account().open_positions != ()  # still open


def test_declared_funding_disqualifier_flattens_through_the_pipeline(
    tmp_path, monkeypatch, caplog
) -> None:
    # 42i-e: the scenario's DECLARED thesis disqualifier is evaluated by the manage tick end to end.
    # A VALID funding_rate that has normalized (abs < 0.0005) fires the declared
    # "funding_extreme_normalized" P1 -> FULL_EXIT. This exercises the REAL app-layer wiring:
    # declared_disqualifiers (from the scenario thesis) + the VALID positioning-field read.
    from dataclasses import replace as _replace

    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    stored = assembled.scenario_store.active_scenarios(BASE)[0]
    tweaked = _replace(
        stored,
        candidate=_replace(
            stored.candidate,
            thesis_plan=_replace(
                stored.candidate.thesis_plan,
                disqualifiers=("funding_extreme_normalized",),
            ),
        ),
    )
    # A benign mark (above invalidation 62000, below TP 66500, above the liq guard) fires no other
    # hard fact; the funding field is VALID and deeply normalized (0.0002 < 0.5*0.0005) so only the
    # disqualifier can flatten. min_dwell_bars=0 isolates the WIRING (the dwell/hysteresis gates are
    # unit-tested in test_disqualifiers.py; the fixture's ~2 bars would otherwise block the dwell).
    from auto_trade.position.disqualifiers import DisqualifierConfig

    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 64500.0, funding=0.0002))
    pipeline = _manage_pipeline(
        assembled, disqualifier_config=DisqualifierConfig(min_dwell_bars=0)
    )
    monkeypatch.setattr(
        pipeline._scenario_store,
        "active_scenarios",
        lambda now, include_scenario_ids=None: (tweaked,),
    )

    with caplog.at_level("INFO", logger="auto_trade.app.manage_execution"):
        report = pipeline.run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.flattened == 1
    assert "thesis_disqualifier_fired" in caplog.text
    assert assembled.effect_store.read_shadow_account().open_positions == ()


def test_stale_positioning_field_abstains_the_disqualifier(tmp_path, monkeypatch) -> None:
    # 42i-e: a STALE funding field must NOT drive a P1. _valid_field_value gates on FieldQuality.VALID
    # (same as the mark read), so a STALE grade -> None -> the disqualifier abstains and the position
    # is HELD, not flattened (결측=발화 없음, end-to-end through the real pipeline).
    from dataclasses import replace as _replace

    from auto_trade.position.disqualifiers import DisqualifierConfig

    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    stored = assembled.scenario_store.active_scenarios(BASE)[0]
    tweaked = _replace(
        stored,
        candidate=_replace(
            stored.candidate,
            thesis_plan=_replace(
                stored.candidate.thesis_plan,
                disqualifiers=("funding_extreme_normalized",),
            ),
        ),
    )
    # Same deeply-normalized funding value, but STALE grade -> the read returns None -> abstain.
    assembled.snapshot_registry.publish(
        _mark_snapshot(
            intent.symbol,
            _safe_hold_mark(assembled),
            funding=0.0002,
            funding_quality=FieldQuality.STALE,
        )
    )
    pipeline = _manage_pipeline(
        assembled, disqualifier_config=DisqualifierConfig(min_dwell_bars=0)
    )
    monkeypatch.setattr(
        pipeline._scenario_store,
        "active_scenarios",
        lambda now, include_scenario_ids=None: (tweaked,),
    )

    report = pipeline.run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.flattened == 0
    assert report.held == 1  # abstained -> held, never flattened
    assert len(assembled.effect_store.read_shadow_account().open_positions) == 1


def test_stale_manage_decision_is_rejected_by_the_real_position_version(tmp_path) -> None:
    # 42i-a CAS is real now (was pinned at 0): a fill advances position_version, so a tighten
    # decision computed at the stale version is CAS-rejected while the current-version one is not.
    from auto_trade.position.intent import build_tighten_directive
    from auto_trade.position.models import ProposedGeometry, Situation
    from tests.auto_trade.position.test_intent import (
        NOW as _INTENT_NOW,
        _decision,
        _frame as _intent_frame,
        _position as _intent_position,
    )

    assembled, intent, client_order_id, _ = _open_targeted_position(tmp_path)
    v1 = assembled.effect_store.read_open_protective_positions()[0].position_version
    assert v1 == 1

    # A manage partial advances the version through a real reduce fill.
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0, regime=MarketRegime.RANGE)
    )
    _manage_pipeline(assembled).run_once(_WATERMARK)
    v2 = assembled.effect_store.read_open_protective_positions()[0].position_version
    assert v2 == v1 + 1

    frame_v2 = _intent_frame(
        _intent_position(side=intent.side, current_stop=95.0, position_version=v2)
    )
    stale = _decision(
        Situation.BREAKEVEN_EARNED,
        position_version=v1,
        geometry=ProposedGeometry(stop_price=96.0),
    )
    rejected = build_tighten_directive(stale, frame_v2, issued_at=_INTENT_NOW, ttl_sec=60)
    assert rejected.directive is None
    assert rejected.reason == "stale_version"

    fresh = _decision(
        Situation.BREAKEVEN_EARNED,
        position_version=v2,
        geometry=ProposedGeometry(stop_price=96.0),
    )
    accepted = build_tighten_directive(fresh, frame_v2, issued_at=_INTENT_NOW, ttl_sec=60)
    assert accepted.directive is not None
    assert accepted.reason == "accepted"


def test_favorable_r_is_a_quantity_independent_r_multiple() -> None:
    # F2: R is price-based (Turtle R unit) — stop_distance = initial_risk_cash / initial_quantity,
    # favorable_r = sign·(price−entry)/stop_distance. No open-quantity term (partial-invariant).
    from auto_trade.app.manage_execution import _favorable_r
    from auto_trade.strategies.models import Side

    # stop_distance = 100/10 = 10.  LONG +8 -> 0.8 ; SHORT favorable is a price drop -> 0.8 ;
    # LONG adverse -> -0.5.
    assert _favorable_r(Side.LONG, 108.0, 100.0, 100.0, 10.0) == pytest.approx(0.8)
    assert _favorable_r(Side.SHORT, 92.0, 100.0, 100.0, 10.0) == pytest.approx(0.8)
    assert _favorable_r(Side.LONG, 95.0, 100.0, 100.0, 10.0) == pytest.approx(-0.5)
    # Same per-unit risk (10) at half the absolute size -> identical R (grok's halving repro guard).
    assert _favorable_r(Side.LONG, 108.0, 100.0, 100.0, 10.0) == _favorable_r(
        Side.LONG, 108.0, 100.0, 50.0, 5.0
    )
    # Abstain when the risk denominator is unavailable / non-positive.
    assert _favorable_r(Side.LONG, 108.0, 100.0, None, 10.0) is None
    assert _favorable_r(Side.LONG, 108.0, 100.0, 0.0, 10.0) is None
    assert _favorable_r(Side.LONG, 108.0, 100.0, 100.0, None) is None
    assert _favorable_r(Side.LONG, 108.0, 100.0, 100.0, 0.0) is None


def test_pipeline_wires_favorable_r_from_the_position_and_mark(tmp_path, monkeypatch) -> None:
    # End-to-end wiring: the pipeline computes favorable_r from the real position + coherent mark
    # and threads it into run_manage_tick (max_favorable_r never below favorable_r).
    import auto_trade.app.manage_execution as me

    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    pos = assembled.effect_store.read_open_protective_positions()[0]
    mark = 67000.0
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, mark))

    captured = {}
    real = me.run_manage_tick

    def _spy(frame, **kwargs):
        captured["favorable_r"] = kwargs.get("favorable_r")
        captured["max_favorable_r"] = kwargs.get("max_favorable_r")
        return real(frame, **kwargs)

    monkeypatch.setattr(me, "run_manage_tick", _spy)
    _manage_pipeline(assembled).run_once(_WATERMARK)

    stop_distance = pos.initial_risk_cash / pos.initial_quantity
    expected = (mark - pos.average_entry_price) / stop_distance
    assert captured["favorable_r"] == pytest.approx(expected)
    assert captured["max_favorable_r"] >= captured["favorable_r"]


def test_favorable_r_is_invariant_across_a_partial_reduce(tmp_path, monkeypatch) -> None:
    # F2 keystone: a partial reduce drops open quantity, but favorable_r at the SAME mark is
    # UNCHANGED (price-based R). The quantity-polluted form would halve it (lifecycle reversal —
    # grok repro). Two ticks at 67000: the first banks a partial, the second re-reads.
    import auto_trade.app.manage_execution as me

    assembled, intent, client_order_id, _ = _open_targeted_position(tmp_path)
    captured = []
    real = me.run_manage_tick

    def _spy(frame, **kwargs):
        captured.append(kwargs.get("favorable_r"))
        return real(frame, **kwargs)

    monkeypatch.setattr(me, "run_manage_tick", _spy)
    pipeline = _manage_pipeline(assembled)

    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0, regime=MarketRegime.RANGE)
    )
    first = pipeline.run_once(_WATERMARK)
    assert first.reduced == 1  # a partial banked -> open quantity halved

    assembled.snapshot_registry.publish(
        _mark_snapshot(
            intent.symbol,
            67000.0,
            regime=MarketRegime.RANGE,
            captured_at=_WATERMARK + timedelta(seconds=5),
        )
    )
    pipeline.run_once(_WATERMARK + timedelta(seconds=5))

    assert len(captured) == 2
    assert captured[0] is not None
    assert captured[1] == pytest.approx(captured[0])  # invariant despite the reduced quantity


def test_tp1_marker_is_atomic_across_a_crash_after_the_reduce(tmp_path, monkeypatch) -> None:
    # F1 (직후-crash case): the tp1_consumed marker rides the reduce fill's transaction, so a crash
    # right AFTER the atomic reduce+marker commit (here inside the residual re-arm) still leaves
    # the marker set — a recovered re-run does NOT re-partial (no lost-marker window).
    assembled, intent, client_order_id, _ = _open_targeted_position(tmp_path)
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0, regime=MarketRegime.RANGE)
    )
    pipeline = _manage_pipeline(assembled)

    original = pipeline._arm_residual_stop

    def _crashing(*args, **kwargs):
        raise RuntimeError("crash right after the reduce+marker commit")

    monkeypatch.setattr(pipeline, "_arm_residual_stop", _crashing)
    first = pipeline.run_once(_WATERMARK)
    assert first.position_errors  # the crash was captured (per-position isolation)
    # The reduce fill AND its marker committed together (fill present, tp1_consumed set).
    assert len(_reduce_fills(assembled)) == 1
    assert assembled.effect_store.read_open_protective_positions()[0].tp1_consumed is True

    # Recovered re-run (regime back at birth so the partial driver is silent): the marker suppresses
    # TP1 -> no second partial.
    monkeypatch.setattr(pipeline, "_arm_residual_stop", original)
    assembled.snapshot_registry.publish(
        _mark_snapshot(
            intent.symbol,
            67000.0,
            regime=MarketRegime.TREND,
            captured_at=_WATERMARK + timedelta(seconds=5),
        )
    )
    second = pipeline.run_once(_WATERMARK + timedelta(seconds=5))
    assert second.reduced == 0
    assert len(_reduce_fills(assembled)) == 1


# ==================== 42i-c conviction evidence + real level book ====================


def _rich_snapshot(symbol, mark, *, bullish, with_m3=False):
    """A coherent snapshot with an HTF trend + positioning fields so the 4 soft groups fire.

    40 closed H1 bars (a clean trend with pullbacks -> ADX/EMA/confirmed swings), plus the mark and
    the four positioning fields oriented bullish or bearish. build_level_book turns the volume
    profile into a real VPVR book (>= minimum_candles). When ``with_m3`` the snapshot also carries an
    M3 window — the timeframe the manage tick's ``_closed_candles`` feeds the payoff trail (ATR/swing)
    — so the trail can be exercised through the real wired candle source, not a manual H1 hand-off.
    """
    n = 40
    if bullish:
        closes = [61000.0 + i * 150.0 + (100.0 if i % 4 < 2 else -100.0) for i in range(n)]
        ratios = dict(taker=1.4, divz=-1.0, funding=-0.001, lsr=0.8)
    else:
        # Keep the bearish evidence window above the shared fixture's durable invalidation. The old
        # 150-point slope ended below it and converted this conviction test into a structural exit.
        closes = [68000.0 - i * 75.0 + (100.0 if i % 4 < 2 else -100.0) for i in range(n)]
        ratios = dict(taker=0.6, divz=1.0, funding=0.001, lsr=1.2)

    def _bars(count, cadence, series):
        out = []
        for i, close in enumerate(series):
            open_time = BASE - cadence * (count - i)
            out.append(
                CandleBar(
                    open_time=open_time,
                    close_time=open_time + cadence,
                    open=close,
                    high=close + 220.0,
                    low=close - 220.0,
                    close=close,
                    volume=50.0,
                )
            )
        return tuple(out)

    candles = {Timeframe.H1: _bars(n, timedelta(hours=1), closes)}
    if with_m3:
        # An M3 window (rising, so a confirmed swing low sits below the mark) ending at the
        # watermark — the ATR/swing source the trail reads via _closed_candles.
        m3_closes = [64000.0 + i * 60.0 for i in range(MANAGE_CANDLE_WINDOW_BARS)]
        candles[Timeframe.M3] = _bars(
            MANAGE_CANDLE_WINDOW_BARS, timedelta(minutes=3), m3_closes
        )

    def _obs(value):
        return Observed(
            value=value,
            meta=FieldMeta(
                source="rich-test",
                event_time=_WATERMARK,
                received_time=_WATERMARK,
                received_monotonic=1.0,
                sequence=1,
                quality=FieldQuality.VALID,
            ),
        )

    fields = {
        "mark": _obs(mark),
        "taker_buy_sell_ratio": _obs(ratios["taker"]),
        "crowd_top_divergence_z": _obs(ratios["divz"]),
        "funding_rate": _obs(ratios["funding"]),
        "long_short_ratio": _obs(ratios["lsr"]),
    }
    return SymbolSnapshot(
        frame_id=f"rich-frame:{symbol}",
        symbol=symbol,
        captured_at=_WATERMARK,
        coherent_watermark=_WATERMARK,
        fields=fields,
        candles=candles,
        data_health=DataHealth(DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            MarketRegime.TREND, frozenset(), ("rich-test",), BASE, 1
        ),
    )


def _spy_conviction(monkeypatch):
    """Capture the conviction threaded into run_manage_tick (list of the delta/n_groups seen)."""
    import auto_trade.app.manage_execution as me

    captured = []
    real = me.run_manage_tick

    def _spy(frame, **kwargs):
        captured.append(kwargs.get("conviction"))
        return real(frame, **kwargs)

    monkeypatch.setattr(me, "run_manage_tick", _spy)
    return captured


def test_favorable_conviction_softens_the_adverse_partial_to_the_trail(tmp_path, monkeypatch) -> None:
    # ① S4 (실현 액션 판단층): favorable evidence -> conviction alive -> the ADVERSE flow partial
    # SOFTENS to the protective TIGHTEN trail (priority.py conviction_action) — the runner is kept
    # WHOLE, not merely scaled less. The pre-S4 contract ("smaller scale-out") is subsumed: the
    # judgment layer now decides degree-zero (no bank at all) when the thesis evidence is alive.
    # (The delta->fraction modulation itself stays unit-locked in payoff's tp1_scaleout tests and
    # exercised by the adverse-conviction path below, where no soften applies.)
    assembled, intent, _, _ = _open_bracketed_position(tmp_path)
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    assembled.snapshot_registry.publish(_rich_snapshot(intent.symbol, 67000.0, bullish=True))
    captured = _spy_conviction(monkeypatch)

    report = _manage_pipeline(assembled, flow_reads_source=_AdverseFlow()).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.reduced == 0  # no partial banked — the runner survives intact
    # quant REFUTE S2, honest form: "still risk-reducing" here means the runner stays behind REAL
    # protection while the forced reduce is softened. In THIS fixture the trail lane runs but
    # abstains (the snapshot book carries no major VPVR anchor -> no_stop_candidate:no_anchor), so
    # the proof is (a) the position keeps its standing protective STOP leg — never unprotected —
    # and (b) the tick is a HOLD with the abstain attributed, not a silent no-op. A fixture WITH an
    # anchor re-arms (the service-level trail suite covers that); the residual "proven winner +
    # no anchor -> no ratchet this tick" window is the documented S4 limit (priority.py REVERSAL
    # note) — the standing bracket stop governs it.
    assert report.held == 1
    positions = assembled.effect_store.read_open_protective_positions()
    assert len(positions) == 1
    stop_legs = [
        leg
        for leg in positions[0].protective_legs
        if leg.order_kind is OrderKind.STOP_MARKET
        and leg.projection.status is ExecutionStatus.NEW
    ]
    assert stop_legs  # the runner is still behind a live protective stop
    assert captured and captured[0].n_groups > 0
    assert captured[0].delta > 0.0
    residual = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    assert residual == pytest.approx(open_before)  # position untouched (trail lane only)


def test_adverse_conviction_banks_more_on_a_partial(tmp_path, monkeypatch) -> None:
    # ② Adverse evidence -> conviction.delta < 0 -> a larger scale-out (bank more), residual LESS
    # than the neutral half. Same conviction-independent ADVERSE flow driver as ①.
    assembled, intent, _, _ = _open_bracketed_position(tmp_path)
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    # Stay below the declared scenario target so the P2 flow reduction, not TP1, owns the quantity.
    assembled.snapshot_registry.publish(_rich_snapshot(intent.symbol, 64500.0, bullish=False))
    captured = _spy_conviction(monkeypatch)

    report = _manage_pipeline(assembled, flow_reads_source=_AdverseFlow()).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.reduced == 1 and report.rearmed == 1
    assert captured and captured[0].n_groups > 0
    assert captured[0].delta < 0.0
    residual = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    assert (1.0 - residual / open_before) > 0.5  # banked more than the neutral base


def test_absent_evidence_is_neutral_and_matches_the_hard_fact_path(tmp_path, monkeypatch) -> None:
    # ③ A bare frame (mark-only, one M3 candle) -> every group abstains -> neutral conviction
    # (n_groups == 0, delta == 0) -> the scale-out is exactly the declared target fraction.
    assembled, intent, _, _ = _open_targeted_position(tmp_path)
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0, regime=MarketRegime.RANGE)
    )
    captured = _spy_conviction(monkeypatch)

    report = _manage_pipeline(assembled).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.reduced == 1 and report.rearmed == 1
    assert captured and captured[0].n_groups == 0
    assert captured[0].delta == pytest.approx(0.0)
    residual = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    assert (1.0 - residual / open_before) == pytest.approx(0.4)


def test_real_level_book_is_usable_and_trail_consumable(tmp_path) -> None:
    # ④ The manage tick now rebuilds the REAL VPVR level book (not the removed UNUSABLE placeholder):
    # it is usable with populated levels, and the payoff trail anchors on it. The trail is fed the
    # SAME candle source the wired tick uses (``_closed_candles`` = M3), so the M3/H1 cross-lane
    # dependency is exercised for real (not a manual H1 hand-off that would mask an M3-empty tick).
    assembled, intent, _, _ = _open_bracketed_position(tmp_path)
    snapshot = _rich_snapshot(intent.symbol, 67000.0, bullish=True, with_m3=True)
    pipeline = _manage_pipeline(assembled)

    book = pipeline._level_book(snapshot)
    assert book.quality is not LevelBookQuality.UNUSABLE
    assert book.supports or book.resistances  # real VPVR structure, not an empty placeholder

    candles = pipeline._closed_candles(snapshot)  # the M3 window the wired trail actually reads
    assert candles  # the real trail candle source is present (an M3-empty tick would abstain)
    frame = ManageFrame(
        frame_id="trail-frame",
        observed_at=_WATERMARK,
        mark_price=67000.0,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=PositionSnapshot(
            position_id="pos-trail",
            position_version=1,
            symbol=intent.symbol,
            side=Side.LONG,
            entry_price=63500.0,
            open_quantity=1.0,
            scenario_id="scn-trail",
            leg_id="leg-trail",
            current_stop=62000.0,
        ),
    )
    trail = runner_trail_stop(frame, book, candles, Conviction(delta=0.0, n_groups=1), PayoffConfig())
    assert trail is not None
    assert 62000.0 < trail < 67000.0  # improves on the current stop, below the mark


def test_manage_candle_window_fails_closed_until_recursive_warmup_is_complete(tmp_path) -> None:
    assembled, intent, _, _ = _open_bracketed_position(tmp_path)
    snapshot = _rich_snapshot(intent.symbol, 67000.0, bullish=True, with_m3=True)
    pipeline = _manage_pipeline(assembled)

    short = replace(
        snapshot,
        candles={
            **snapshot.candles,
            Timeframe.M3: snapshot.candles[Timeframe.M3][-(MANAGE_CANDLE_WINDOW_BARS - 1) :],
        },
    )

    assert pipeline._closed_candles(short) == ()
    assert len(pipeline._closed_candles(snapshot)) == MANAGE_CANDLE_WINDOW_BARS


def test_regime_from_stored_maps_the_taxonomy_and_abstains_on_absent_or_unknown() -> None:
    # 42i-d mapping helper: the durable birth-regime string round-trips through the enum; a legacy /
    # absent stamp OR an unrecognized string maps to None so REGIME_TRANSITION abstains (판정 불가).
    from auto_trade.app.manage_execution import _regime_from_stored

    assert _regime_from_stored("trend") is MarketRegime.TREND
    assert _regime_from_stored("range") is MarketRegime.RANGE
    assert _regime_from_stored("unknown") is MarketRegime.UNKNOWN
    assert _regime_from_stored(None) is None  # legacy / pre-CellKey stamp -> abstain
    assert _regime_from_stored("garbage") is None  # unrecognized -> abstain


def test_pipeline_threads_the_open_time_birth_regime_and_fires_on_a_shift(
    tmp_path, monkeypatch
) -> None:
    # 42i-d wiring (S2 gap): the entry order's CellKey.regime (bound at OPEN from
    # snapshot.market_conditions.primary_regime.value) is joined onto OpenProtectedPosition and
    # threaded to run_manage_tick as birth_regime — no longer hardcoded None (REGIME_TRANSITION was
    # permanently SILENT at runtime). The fixture opens in 'trend'; a benign mark under a SHIFTED
    # current regime (RANGE) now fires the live REGIME_TRANSITION. S1-prime keeps that pre-target
    # warning protective-only, so this wiring test must observe the fact without expecting a reduce.
    import auto_trade.app.manage_execution as me

    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    pos = assembled.effect_store.read_open_protective_positions()[0]
    # The open-time regime is persisted on the position (joined from the immutable entry order fact).
    assert pos.birth_regime == "trend"

    captured = {}
    real = me.run_manage_tick

    def _spy(frame, **kwargs):
        captured["birth_regime"] = kwargs.get("birth_regime")
        captured["current_regime"] = kwargs.get("current_regime")
        return real(frame, **kwargs)

    monkeypatch.setattr(me, "run_manage_tick", _spy)
    # Benign mark (above the 04 invalidation, below TP) with current regime shifted TREND -> RANGE.
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 63500.0, regime=MarketRegime.RANGE)
    )
    report = _manage_pipeline(assembled).run_once(_WATERMARK)

    # The stored 'trend' string round-trips through the enum and is threaded (not None); current is
    # the shifted RANGE — so REGIME_TRANSITION is live, but cannot realize quantity pre-target.
    assert captured["birth_regime"] is MarketRegime.TREND
    assert captured["current_regime"] is MarketRegime.RANGE
    assert report.reduced == 0


def test_regime_partial_at_tp1_banks_the_marker_so_tp1_never_double_fires(
    tmp_path, monkeypatch
) -> None:
    # 42i-a TP1 원자 멱등 ∩ 42i-d REGIME_TRANSITION (batch-3): at the TP1 target WITH a regime shift,
    # both TP1_REACHED and REGIME_TRANSITION fire (P3 + PARTIAL_EXIT); the resolver elects
    # REGIME_TRANSITION (alphabetical), SUPPRESSING TP1_REACHED. The reduce still executes, so
    # tp1_consumed MUST bank (TP1 observed + a partial happened) — else the next tick re-fires TP1
    # into a SECOND partial (the멱등 계약 violation this fixes).
    from auto_trade.position.models import Situation
    import auto_trade.app.manage_execution as me

    assembled, intent, client_order_id, _ = _open_targeted_position(tmp_path)

    plans = []
    real = me.run_manage_tick

    def _spy(frame, **kwargs):
        plan = real(frame, **kwargs)
        plans.append(plan)
        return plan

    monkeypatch.setattr(me, "run_manage_tick", _spy)

    # Tick 1: at the TP1 target (67000 >= 66500) with the current regime shifted away from birth.
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 67000.0, regime=MarketRegime.RANGE)
    )
    first = _manage_pipeline(assembled).run_once(_WATERMARK)

    # The explicit charter target owns the reduction; the regime warning cannot steal attribution.
    assert plans[-1].decision.situation is Situation.TARGET_ZONE_REACHED
    assert Situation.REGIME_TRANSITION in plans[-1].decision.suppressed_situations
    assert first.reduced == 1
    pos_after = assembled.effect_store.read_open_protective_positions()[0]
    assert pos_after.tp1_consumed is True  # banked despite the REGIME_TRANSITION attribution label

    # Tick 2 (same TP1 target, regime back to birth so REGIME is silent — a fresh capture instant so
    # the registry accepts the replace): TP1 is frame-suppressed by the banked marker, so there is NO
    # second partial — the double-fire is closed.
    assembled.snapshot_registry.publish(
        _mark_snapshot(
            intent.symbol,
            67000.0,
            regime=MarketRegime.TREND,
            captured_at=_WATERMARK + timedelta(seconds=5),
        )
    )
    second = _manage_pipeline(assembled).run_once(_WATERMARK + timedelta(seconds=5))
    assert second.reduced == 0
    # TP1_REACHED did not re-fire (neither elected nor suppressed) — the banked marker nulled the
    # frame target, so it is absent from the firing situations entirely.
    tick2 = plans[-1].decision
    assert Situation.TP1_REACHED is not tick2.situation
    assert Situation.TP1_REACHED not in tick2.suppressed_situations


def test_regime_warning_below_target_does_not_bank_the_marker(tmp_path) -> None:
    # S1-prime negative control: a regime warning below the declared target does not reduce and does
    # not bank the target marker. A later genuine target touch therefore remains actionable.
    assembled, intent, client_order_id, _ = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, _safe_hold_mark(assembled), regime=MarketRegime.RANGE)
    )
    report = _manage_pipeline(assembled).run_once(_WATERMARK)
    assert report.reduced == 0
    pos_after = assembled.effect_store.read_open_protective_positions()[0]
    assert pos_after.tp1_consumed is False  # TP1 not observed -> marker not banked


# ── M9-a/M9-b durable attribution wiring (slice M9) ──


def _recording_pipeline(assembled, *, decision_journal=None, event_ledger=None):
    """A manage pipeline wired to the durable decision journal + 09 event ledger (M9-a/M9-b)."""
    return ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        decision_journal=decision_journal if decision_journal is not None else assembled.decision_journal,
        event_ledger=event_ledger if event_ledger is not None else assembled.event_ledger,
        runtime_config_digest="test-runtime-config",
    )


def test_bootstrap_exposes_the_durable_attribution_plane(tmp_path) -> None:
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    # gate 1: the 09 evidence plane is durable + assembled (was InMemory / runtime import 0).
    assert assembled.decision_journal is not None
    assert assembled.event_ledger is not None
    # Nothing recorded before any manage tick runs.
    assert assembled.decision_journal.records() == ()
    assert assembled.event_ledger.events() == ()


def test_manage_tick_durably_records_the_elected_decision_and_reference_event(tmp_path) -> None:
    from auto_trade.position.journal import decision_record_digest

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    # A mark below the 04 invalidation resolves STRUCTURAL_INVALIDATION -> FULL_EXIT (an elected exit).
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61000.0))

    report = _recording_pipeline(assembled).run_once(_WATERMARK)
    assert report.flattened == 1

    # M9-a: the durable journal holds exactly the elected decision (content SSOT).
    records = assembled.decision_journal.records()
    assert len(records) == 1
    record = records[0]
    assert record.situation == "structural_invalidation"
    assert record.action == "full_exit"
    assert record.route == "risk_reduce"
    assert record.directive_action == "reduce"
    assert record.directive_full_close is True
    context = assembled.decision_journal.read_context(record.decision_id)
    assert context is not None
    assert context.runtime_config_digest == "test-runtime-config"
    assert context.policy_version
    assert context.flow_reads.source_status == "unwired"
    assert {fact.situation for fact in context.firing_facts} >= {
        record.situation,
        *record.suppressed_situations,
    }

    # M9-b: the 09 event ledger holds ONE point-in-time reference event — the digest link back to the
    # M9-a record (no content copy = the dualization boundary) + routing labels + decision reference.
    events = assembled.event_ledger.events()
    assert len(events) == 1
    event = events[0]
    assert event.event_type == "manage.decision"
    assert event.decision_id == record.decision_id
    assert event.payload["record_digest"] == decision_record_digest(record)
    assert event.payload["action"] == "full_exit"
    # Point-in-time: the event observed the frame instant and is available at record time.
    assert event.observed_at == _WATERMARK
    # The 09 event carries NO copy of the SSOT-only content (suppressed set / R coordinates).
    assert "suppressed_situations" not in event.payload
    assert "favorable_r" not in event.payload


def test_manage_tick_journals_the_restored_lifecycle_and_pending_provenance(tmp_path) -> None:
    # M10: the three literals the service used to pass are now DURABLE reads, and their provenance is
    # journaled. A first tick has no earlier observation -> ``no_prior``; the pending lane reports the
    # position's real (absent) exit effect and its real protection version.
    from auto_trade.position.lifecycle import TRANSITION_NO_PRIOR

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))  # HOLD tick
    _recording_pipeline(assembled).run_once(_WATERMARK)

    records = assembled.decision_journal.records()
    assert len(records) == 1
    record = records[0]
    assert record.lifecycle_after is not None  # the reduced state is now attributable
    assert record.lifecycle_before is None  # first observation -> no durable prior
    assert record.transition_reason == TRANSITION_NO_PRIOR
    assert record.resume_disposition == "no_pending"  # no unsettled REDUCE effect exists
    assert record.pending_effect_id is None
    assert record.pending_action is None
    # The protection version is the position's durable protection-event count (>=1: the bracket armed).
    assert record.protection_version is not None
    assert record.protection_version >= 1


def test_a_later_observation_restores_the_prior_lifecycle_state(tmp_path) -> None:
    # The closed loop: tick 1 journals ``lifecycle_after``; a LATER frame (a new watermark — the same
    # thing a restart sees) restores it as ``lifecycle_before``.
    from auto_trade.position.lifecycle import TRANSITION_UNCHANGED

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    hold_mark = _safe_hold_mark(assembled)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, hold_mark))
    pipeline = _recording_pipeline(assembled)
    pipeline.run_once(_WATERMARK)
    first = assembled.decision_journal.records()[0]

    # A LATER coherent observation. In production ``frame_id`` is a content fingerprint that FOLDS
    # captured_at + watermark (observe/builder.py), so a new observation is always a new frame — the
    # hand-built fixture id is bumped here to mirror that (a fixed id would make two different
    # observations share one decision_id, which the fixture, not the runtime, would be modelling).
    later = _WATERMARK + timedelta(minutes=1)
    assembled.snapshot_registry.publish(
        replace(
                _mark_snapshot(intent.symbol, hold_mark, captured_at=later),
            frame_id=f"manage-frame:{intent.symbol}:t2",
            captured_at=later,
            coherent_watermark=later,
        )
    )
    pipeline.run_once(later)
    records = assembled.decision_journal.records()
    assert len(records) == 2
    resumed = records[1]
    assert resumed.decision_id != first.decision_id  # a new observation = a new decision identity
    assert resumed.lifecycle_before == first.lifecycle_after
    assert resumed.lifecycle_after == first.lifecycle_after  # unchanged inputs -> fixpoint
    assert resumed.transition_reason == TRANSITION_UNCHANGED


def test_exit_pending_freshness_is_bounded_and_fails_open(tmp_path) -> None:
    # M10 S0-1 gate input. Freshness is PROVABLE only inside the protection window; every unprovable
    # case is False so an orphaned effect can never seal this position's exits. (2026-08-05 부터
    # stale orphan 은 _lifecycle_pending 의 recovery sweep 이 봉인하므로 이 fail-open 은 fail-soft
    # 잔여 경로다 — test_stale_in_flight_exit_is_swept_not_failed_open 참조.)
    from auto_trade.storage.effect_store import (
        PENDING_EXIT_CLAIMED_UNFILLED,
        PENDING_EXIT_PARTIALLY_SETTLED,
        EffectState,
        PendingExitEffect,
    )
    from auto_trade.execution.lifecycle import ExecutionStatus

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _recording_pipeline(assembled)
    window = pipeline._protection_expiry

    def _effect(*, since, in_flight=True, disposition=PENDING_EXIT_CLAIMED_UNFILLED):
        return PendingExitEffect(
            client_order_id="mng-reduce:x",
            action="reduce",
            effect_state=EffectState.CLAIMED,
            projection_status=ExecutionStatus.PREPARED,
            disposition=disposition,
            in_flight=in_flight,
            filled_quantity=0.0,
            since=since,
        )

    now = _WATERMARK
    assert pipeline._exit_pending_fresh(None, now) is False
    assert pipeline._exit_pending_fresh(_effect(since=None), now) is False  # age unknown
    assert pipeline._exit_pending_fresh(_effect(since=now), now) is True
    assert pipeline._exit_pending_fresh(_effect(since=now - window), now) is True  # boundary
    assert (
        pipeline._exit_pending_fresh(
            _effect(since=now - window - timedelta(seconds=1)), now
        )
        is False  # orphaned -> reissue permitted
    )
    assert (
        pipeline._exit_pending_fresh(_effect(since=now + timedelta(seconds=30)), now)
        is False  # clock skew is not proof of freshness
    )
    assert (
        pipeline._exit_pending_fresh(
            _effect(since=now, in_flight=False, disposition=PENDING_EXIT_PARTIALLY_SETTLED),
            now,
        )
        is False  # settled-partial: nothing is working
    )


def test_protection_version_is_monotonic_across_the_active_leg_view(tmp_path) -> None:
    # S2: the version must be counted over the position's FUNDED parents (append-only), not over the
    # parents visible through currently-ACTIVE protective legs — an ADD parent whose last leg is
    # retired drops out of the active view and would make a "version" DECREASE.
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _recording_pipeline(assembled)
    (position,) = assembled.effect_store.read_open_protective_positions()
    baseline = pipeline._protection_version(position)
    assert baseline is not None and baseline >= 1
    # The same position with NO active protective legs (every leg retired) still reports the same
    # count, because the funded-parent set is unchanged.
    stripped = replace(position, protective_legs=())
    assert pipeline._protection_version(stripped) == baseline

    class _FailingStore:
        def read_position_funded_orders(self, *args, **kwargs):
            raise RuntimeError("durable read unavailable")

    pipeline._effect_store = _FailingStore()
    assert pipeline._protection_version(position) is None  # unknown, never fabricated


def test_pending_provenance_never_defers_availability_and_stays_retry_idempotent(
    tmp_path,
) -> None:
    """HF-2 item 4: ``pending_since`` is recorded but must NOT move ``available_at``.

    It briefly did (a claim landing mid-frame is stamped past the frozen watermark, so folding it in
    looked like the right PIT correction). That broke crash-retry idempotency: the FIRST write of a
    decision has no pending effect (available_at = watermark) while a retry of the SAME decision_id —
    after its own claim landed — computed available_at = pending_since. Content digest identical,
    availability column different = a conflict on a perfectly normal retry.

    Both halves are asserted here: availability stays at the watermark, and a re-tick that NOW sees a
    pending effect is an idempotent no-op with zero divergence events.
    """
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))
    pipeline = _recording_pipeline(assembled)
    pipeline.run_once(_WATERMARK)
    first = assembled.decision_journal.records()[0]
    assert first.available_at == _WATERMARK
    assert first.pending_since is None

    # The retry of the SAME frame, now with a pending exit effect whose durable instant is LATER than
    # the watermark (exactly the mid-frame claim case).
    claimed_at = _WATERMARK + timedelta(seconds=5)
    real_pending = pipeline._lifecycle_pending

    def _with_pending(position, **kwargs):
        facts, prior_outlook_revision = real_pending(position, **kwargs)
        return (
            replace(
                facts,
                exit_pending=True,
                pending_effect_id="mng-reduce:mid-frame",
                pending_action="reduce",
                pending_since=claimed_at,
            ),
            prior_outlook_revision,
        )

    pipeline._lifecycle_pending = _with_pending
    retry = pipeline.run_once(_WATERMARK)

    # 검수 F2: per-position isolation swallowed a broken monkeypatch here once (tuple contract) and
    # the row-count assertions below stayed green while the WHOLE tick was dying — assert the tick
    # actually survived so this test can never go vacuous again.
    assert retry.position_errors == ()
    records = assembled.decision_journal.records()
    assert len(records) == 1  # idempotent no-op: no second row, no conflict
    assert records[0] == first  # the first tick's payload is preserved verbatim
    assert records[0].available_at == _WATERMARK  # provenance never deferred availability
    divergences = [
        event
        for event in assembled.event_ledger.events()
        if "divergence" in event.event_type
    ]
    assert divergences == []


def test_manage_tick_recording_is_idempotent_across_a_crash_resume(tmp_path) -> None:
    # A re-run of the SAME frame (same coherent watermark) yields the SAME decision_id, so the durable
    # record + 09 event are idempotent no-ops — a HOLD tick (guard degraded) re-runs cleanly.
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))
    pipeline = _recording_pipeline(assembled)

    pipeline.run_once(_WATERMARK)
    first_records = assembled.decision_journal.records()
    first_events = assembled.event_ledger.events()
    assert len(first_records) == 1
    assert len(first_events) == 1

    # Re-run the identical frame (position still open): same decision_id -> no duplicate rows.
    pipeline.run_once(_WATERMARK)
    assert assembled.decision_journal.records() == first_records
    assert assembled.event_ledger.events() == first_events


class _RaisingJournal:
    """A decision journal whose write always fails — proves fail-soft (the tick must not abort)."""

    def record(self, record):
        raise RuntimeError("durable journal is unavailable")


def test_a_failing_decision_journal_never_aborts_the_manage_tick(tmp_path) -> None:
    # fail-soft: a durable attribution fault is logged and swallowed; the protective action still runs.
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61000.0))

    report = _recording_pipeline(
        assembled, decision_journal=_RaisingJournal()
    ).run_once(_WATERMARK)

    # The tick completed and flattened the position despite the journal raising.
    assert report.position_errors == ()
    assert report.flattened == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    # F9 contract: the 09 reference event is a DIGEST link to the journalled record. When the journal
    # write purely failed (no record persisted), the digest event is NOT appended — it would dangle
    # against a record the content SSOT never stored. So the ledger holds ZERO manage events here.
    assert assembled.event_ledger.events() == ()


class _ConflictingJournal:
    """A journal reporting the executed decision diverged from the journalled one (crash-replay)."""

    def record(self, record):
        from auto_trade.storage.decision_journal import DecisionJournalConflict

        raise DecisionJournalConflict("decision_id already recorded with a different payload")

    def read(self, decision_id):
        return None


def test_decision_journal_conflict_is_surfaced_as_a_divergence_event(tmp_path) -> None:
    # S1-2: a DecisionJournalConflict is NOT swallowed silently — it is logged + recorded as a
    # point-in-time ``manage.decision_divergence`` 09 event, and the tick continues (fail-soft).
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61000.0))

    report = _recording_pipeline(
        assembled, decision_journal=_ConflictingJournal()
    ).run_once(_WATERMARK)

    # fail-soft: the divergence never aborts the protective tick.
    assert report.position_errors == ()
    assert report.flattened == 1

    events = assembled.event_ledger.events()
    divergences = [e for e in events if e.event_type == "manage.decision_divergence"]
    assert len(divergences) == 1
    assert divergences[0].payload["new_digest"]  # the divergent record's digest is recorded
    # #3: the stored record cannot be read (read -> None), so the manage.decision DIGEST event is
    # OMITTED rather than published with a link to a record the journal does not hold. Pre-fix it was
    # appended carrying the UNSTORED divergent payload's digest — a dangling reference.
    assert not any(e.event_type == "manage.decision" for e in events)


class _ContextConflictingJournal:
    """A stable parent whose separately-digested DC1 child diverges."""

    def __init__(self) -> None:
        self.parent = None
        self.stored_context = None

    def record_bundle(self, record, context):
        from auto_trade.storage.decision_journal import DecisionContextConflict

        self.parent = record
        self.stored_context = replace(context, runtime_config_digest="stored-config")
        raise DecisionContextConflict("decision context differs")

    def read_context(self, decision_id):
        return self.stored_context


def test_context_conflict_has_its_own_durable_divergence_event(tmp_path, caplog) -> None:
    from auto_trade.position.journal import decision_context_semantic_digest

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))
    journal = _ContextConflictingJournal()

    report = _recording_pipeline(assembled, decision_journal=journal).run_once(_WATERMARK)
    assembled.snapshot_registry.publish(
        _mark_snapshot(
            intent.symbol, 63500.0, captured_at=_WATERMARK + timedelta(seconds=30)
        )
    )
    second = _recording_pipeline(assembled, decision_journal=journal).run_once(
        _WATERMARK + timedelta(seconds=60)
    )

    assert report.position_errors == ()
    assert second.position_errors == ()
    events = assembled.event_ledger.events()
    context_events = [
        event for event in events if event.event_type == "manage.decision_context_divergence"
    ]
    assert len(context_events) == 1
    event = context_events[0]
    assert event.payload["conflict_kind"] == "different_child"
    assert event.payload["existing_context_digest"] == decision_context_semantic_digest(
        journal.stored_context
    )
    assert event.payload["new_context_digest"] != event.payload["existing_context_digest"]
    assert event.payload["context_digest_scope"] == "semantic_without_availability"
    assert not any(event.event_type == "manage.decision_divergence" for event in events)
    assert "context conflict surfacing failed" not in caplog.text


def test_context_omitted_retries_emit_one_semantic_missing_event(tmp_path, caplog) -> None:
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    hold_mark = _safe_hold_mark(assembled)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, hold_mark))
    pipeline = _recording_pipeline(assembled)
    first = pipeline.run_once(_WATERMARK)
    assert first.position_errors == ()
    assert assembled.decision_journal.read_context(
        assembled.decision_journal.records()[0].decision_id
    ) is not None

    # Simulate a later DC1 assembly outage after an atomic parent+child already exists. A retry
    # under the SAME decision_id only reaches the journal after the hold-window memo let go of the
    # window (a restart / memo eviction — 2026-09-06: same-window re-ticks are collapsed before the
    # write), so that is what each retry models.
    pipeline._runtime_config_digest = None
    for seconds in (30, 60):
        pipeline._hold_window_memo.clear()
        assembled.snapshot_registry.publish(
            _mark_snapshot(
                intent.symbol, hold_mark, captured_at=_WATERMARK + timedelta(seconds=seconds)
            )
        )
        assert pipeline.run_once(_WATERMARK + timedelta(seconds=seconds)).position_errors == ()

    missing = [
        event
        for event in assembled.event_ledger.events()
        if event.event_type == "manage.decision_context_missing"
    ]
    assert len(missing) == 1
    assert missing[0].payload["conflict_kind"] == "omitted_retry"
    assert "context conflict surfacing failed" not in caplog.text


class _ConflictingJournalWithStored:
    """A journal whose STORED record for this decision_id diverges from the one being written; the
    stored (content-SSOT) record is returned by ``read`` so a valid digest link exists."""

    def __init__(self) -> None:
        self.stored = None

    def record(self, record):
        from dataclasses import replace

        from auto_trade.storage.decision_journal import DecisionJournalConflict

        # A DIFFERENT payload is already journalled under this decision_id (divergence).
        self.stored = replace(record, reason=f"{record.reason}|stored-variant")
        raise DecisionJournalConflict("decision_id already recorded with a different payload")

    def read(self, decision_id):
        return self.stored


def test_decision_journal_conflict_digest_event_references_the_stored_record(tmp_path) -> None:
    # #3 참조 무결: on a conflict the digest event must link to the STORED record (content SSOT), NOT the
    # divergent payload we failed to write. When the stored record is readable, the manage.decision
    # digest event IS appended and its ``record_digest`` matches the STORED record's digest (pre-fix it
    # carried the unstored divergent payload's digest — a dangling link).
    from auto_trade.position.journal import decision_record_digest

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61000.0))
    journal = _ConflictingJournalWithStored()

    report = _recording_pipeline(assembled, decision_journal=journal).run_once(_WATERMARK)

    assert report.position_errors == ()
    events = assembled.event_ledger.events()
    digest_events = [e for e in events if e.event_type == "manage.decision"]
    assert len(digest_events) == 1
    assert journal.stored is not None
    # The published digest is the STORED record's — a valid link, never the divergent payload's.
    assert digest_events[0].payload["record_digest"] == decision_record_digest(journal.stored)
    # C: the ROUTING LABELS are the stored record's too (digest + labels describe one consistent
    # content SSOT). The stored variant diverges on ``reason`` — the event carries the STORED reason,
    # not the rejected payload's (pre-fix the labels came from the divergent payload).
    assert digest_events[0].payload["reason"] == journal.stored.reason
    assert digest_events[0].payload["situation"] == journal.stored.situation
    assert digest_events[0].payload["action"] == journal.stored.action
    assert digest_events[0].payload["route"] == journal.stored.route


def test_manage_decision_event_identity_is_watermark_derived_not_wallclock(tmp_path) -> None:
    # S1-3: the 09 event's clocks are the frame watermark (the decision instant), NOT wall-clock now,
    # so a crash-resume at a LATER wall-clock is a TRUE idempotent no-op (no now-driven EventConflict).
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))  # a HOLD (stays open)
    pipeline = _recording_pipeline(assembled)

    pipeline.run_once(_WATERMARK + timedelta(seconds=1))
    events_first = assembled.event_ledger.events()
    assert len(events_first) == 1
    event = events_first[0]
    # All three write clocks equal the watermark — wall-clock now is excluded from event identity.
    assert event.observed_at == _WATERMARK
    assert event.ingested_at == _WATERMARK
    assert event.available_at == _WATERMARK

    # Re-run the SAME frame at a much later wall-clock (bump only the capture instant so the fresh
    # snapshot is accepted; the coherent watermark stays _WATERMARK).
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 63500.0, captured_at=_WATERMARK + timedelta(seconds=30))
    )
    pipeline.run_once(_WATERMARK + timedelta(seconds=60))
    # Byte-identical ledger — the later now produced no new event and no swallowed conflict.
    assert assembled.event_ledger.events() == events_first


# --------------------------------------------- 건의 2026-07-20 판정: manual flatten + would-flatten 관찰


def _kill_exit_pipeline(
    assembled,
    *,
    event_ledger=None,
    kill_exit_source=None,
    book_source=None,
    taker_fee_rate=0.0,
    latency_adverse_move_bps=0.0,
):
    """A manage pipeline wired with the concrete kill-exit axis + the 09 ledger.

    Defaults = the APPROVED policy (2026-07-26 P2-KX 승격): ``manual:`` / ``drawdown:`` /
    ``daily_loss:`` all FLATTEN, nothing is observed-but-dormant. A caller overrides
    ``kill_exit_source`` to exercise the dormant observe seam, and the fee/latency dials to price the
    kill-exit valuation with real execution costs.
    """
    from auto_trade.app.manage_execution import AuthorityKillExitSource

    return ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=book_source if book_source is not None else assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=taker_fee_rate,
        latency_adverse_move_bps=latency_adverse_move_bps,
        kill_exit_source=(
            kill_exit_source
            if kill_exit_source is not None
            else AuthorityKillExitSource(assembled.authority_store)
        ),
        event_ledger=event_ledger if event_ledger is not None else assembled.event_ledger,
    )


def _would_flatten_events(ledger):
    return [e for e in ledger.events() if e.event_type == "kill_exit.would_flatten"]


def test_manual_kill_trip_flattens_every_open_position(tmp_path) -> None:
    # 건의 2026-07-20 e2e: an operator manual trip (``manual:`` reason) demands exit on the account-wide
    # kill; the manage tick turns it into KILL_EXIT_REQUIRED (P1) -> FULL_EXIT and flattens the open
    # position through the UNCHANGED reduce consumption path.
    from auto_trade.storage.kill import trip_manual

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    trip_manual(assembled.authority_store, "operator drill")
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))  # benign mark

    report = _kill_exit_pipeline(assembled).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.flattened == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    assert _open_protective_count(assembled) == 0
    # A manual reason FLATTENS (a real exit) -> it is NOT recorded as a would-flatten counterfactual.
    assert _would_flatten_events(assembled.event_ledger) == []


def test_manual_kill_flattens_even_on_a_stale_frame(tmp_path) -> None:
    # #7 구조확정 2 (탈출은 kill/게이트가 차단하지 않는다): the frame-age gate must NOT block an operator
    # manual flatten. With mark-freshness wired AND a manual kill active, a decision clock far beyond the
    # frame's coherent watermark (a STALE frame) still flattens the position — pre-fix the frame-age HOLD
    # fired BEFORE the kill authority was read, stranding the CLI flatten (contract: flatten before the
    # next manage tick) indefinitely. A risk-INCREASING action would still HOLD (KILL_EXIT_REQUIRED is a
    # P1 FULL_EXIT that dominates), but the exit is a risk-REDUCING safety path that the gate never blocks.
    from auto_trade.app.bootstrap import _mark_freshness_policy
    from auto_trade.app.manage_execution import AuthorityKillExitSource
    from auto_trade.storage.kill import trip_manual

    policy = _mark_freshness_policy()
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    # Slice-9 (S0 no-lookahead): trip the manual kill at a DETERMINISTIC wall-clock STRICTLY AFTER the
    # frame watermark (the kill did not exist yet at the frame's observation instant). The durable
    # ``manual_tripped_at`` is this exact instant.
    trip_instant = _WATERMARK + timedelta(seconds=1)
    trip_manual(assembled.authority_store, "operator drill", now=trip_instant)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))  # benign mark
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        mark_freshness_policy=policy,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        kill_exit_source=AuthorityKillExitSource(assembled.authority_store),
        event_ledger=assembled.event_ledger,
    )
    # Decision clock far beyond the frame's coherent watermark -> the frame is STALE.
    stale_now = _WATERMARK + timedelta(seconds=policy.max_transport_age_seconds + 60.0)

    report = pipeline.run_once(stale_now)

    assert report.position_errors == ()
    assert report.flattened == 1  # the manual flatten fires despite the stale frame (pre-fix: 0)
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    # A (S0 no-lookahead): the manage.decision 09 event's event_time/observed_at/ingested_at stay at the
    # STALE frame watermark for crash-retry idempotency, but its AVAILABILITY is anchored at
    # max(watermark, manual_tripped_at) = the trip instant. Pre-Slice-9 available_at == the (backdated)
    # watermark, so a point-in-time replay at any time in [watermark, trip_instant) would have seen this
    # flatten decision BEFORE the kill tripped (a lookahead). The stable kill epoch is also recorded.
    decision_events = [
        e for e in assembled.event_ledger.events() if e.event_type == "manage.decision"
    ]
    assert len(decision_events) == 1
    kill_event = decision_events[0]
    assert kill_event.payload["situation"] == "kill_exit_required"
    assert kill_event.payload["kill_epoch"] == assembled.authority_store.read().kill_epoch
    # The availability is the durable trip instant — STRICTLY AFTER the frame watermark (the no-lookahead
    # fix; pre-fix it equaled the backdated watermark) and still well before the decision clock.
    assert kill_event.observed_at == _WATERMARK  # decision observed the stale frame
    assert kill_event.available_at == trip_instant  # max(watermark, manual_tripped_at)
    assert kill_event.available_at > _WATERMARK  # no longer replay-visible before the kill tripped
    assert kill_event.available_at < stale_now


# The static fixture book is 63999 bid / 64001 ask; its MID is the only mark for which the
# mark-vs-executable delta is a pure execution cost (an arbitrary mark decoupled from the book would
# measure the fixture's price gap instead).
_BOOK_MID = 64000.0


def _flatten_estimate_events(ledger):
    return [e for e in ledger.events() if e.event_type == "kill_exit.flatten_estimate"]


def _observe_pipeline(assembled, *, observe_prefix="drawdown:", **overrides):
    """A pipeline whose kill policy keeps ``observe_prefix`` DORMANT (the counterfactual seam).

    After the 2026-07-26 promotion no APPROVED reason is dormant any more, so the observe lane is
    exercised through an explicit policy override — the seam itself (and its cost-honest valuation)
    must keep working for any future dormant reason.
    """
    from auto_trade.app.manage_execution import AuthorityKillExitSource

    return _kill_exit_pipeline(
        assembled,
        kill_exit_source=AuthorityKillExitSource(
            assembled.authority_store,
            exit_reason_prefixes=frozenset({"manual:"}),
            observe_reason_prefixes=frozenset({observe_prefix}),
        ),
        **overrides,
    )


def test_drawdown_kill_is_observed_not_flattened_under_the_default_policy(tmp_path) -> None:
    # KILL-2 규율 (2026-07-27): the 2026-07-26 ``drawdown:`` promotion is WITHDRAWN end-to-end — the
    # axis has no release path (no ``release_prefix`` arm, operator-clear rejected, all-time durable
    # equity peak), so a flatten would have been an unrecoverable deadlock. It blocks entries and is
    # SHADOW-observed instead: the position survives and the cost-honest counterfactual still accrues,
    # which is the evidence a future (release-path-first) promotion has to be decided on.
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    trip_instant = _WATERMARK + timedelta(seconds=1)
    assembled.authority_store.trip("drawdown:limit", now=trip_instant)
    # A mark at the fixture book's MID (63999/64001) — a realistic decoupling-free frame, so the
    # mark-vs-executable comparison below measures execution cost and nothing else.
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, _BOOK_MID))

    report = _kill_exit_pipeline(
        assembled, taker_fee_rate=0.0005, latency_adverse_move_bps=1.0
    ).run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.flattened == 0
    assert report.held == 1
    account = assembled.effect_store.read_shadow_account()
    assert account.open_positions[0].quantity == pytest.approx(open_before)
    # No real-exit record; the would-flatten counterfactual is the evidence lane for this axis.
    assert _flatten_estimate_events(assembled.event_ledger) == []
    events = _would_flatten_events(assembled.event_ledger)
    assert len(events) == 1
    payload = events[0].payload
    assert payload["reason"] == "drawdown:limit"
    assert payload["disposition"] == "observed"
    assert payload["open_quantity"] == pytest.approx(open_before)
    assert payload["kill_epoch"] == assembled.authority_store.read().kill_epoch
    # COST HONESTY: the counterfactual is priced on the real opposite-side book + taker fee + latency,
    # so it is strictly WORSE than the mark-only seed the pre-slice lane recorded.
    assert payload["mark"] == pytest.approx(_BOOK_MID)
    assert payload["executable_price"] < payload["mark"]  # a LONG exits by selling into the bids
    assert payload["fee_quote"] > 0.0
    assert payload["net_r"] < payload["mark_only_net_r"]
    assert payload["cost_r"] == pytest.approx(
        payload["mark_only_net_r"] - payload["net_r"]
    )
    assert payload["cost_r"] > 0.0
    # Book identity + the policy that priced it (evidence from different dispositions never pools).
    assert payload["book_frame_id"]
    assert payload["book_as_of"]
    assert payload["fill_model"] == "public_book_taker"
    assert events[0].policy_version == (
        "kill_exit;flatten=daily_loss:+manual:;observe=drawdown:"
    )
    # PIT: write clocks stay at the frame watermark; availability is anchored past the kill trip.
    assert events[0].observed_at == _WATERMARK
    assert events[0].available_at >= trip_instant


def test_flatten_cost_is_measured_after_the_exit_not_in_front_of_it(tmp_path) -> None:
    # S0 (구조확정 2 — 측정은 탈출 앞을 막지 않는다): the kill-exit valuation does a LIVE public depth
    # GET (up to the transport's 10s timeout) plus a durable write. Running it BEFORE the flatten put
    # that latency directly in front of a kill-demanded, risk-REDUCING exit. It now runs AFTER.
    #
    # The probe is the shadow ACCOUNT state observed at each depth read: the exit's own fill reads the
    # book while the position is still open (1), and the valuation's read must therefore see a FLAT
    # account (0). Pre-fix the order was reversed and the LAST read saw an open position.
    class _AccountWatchingDepth:
        def __init__(self, inner, effect_store):
            self._inner = inner
            self._effect_store = effect_store
            self.open_at_read: list[int] = []

        def depth(self, symbol, limit):
            self.open_at_read.append(
                len(self._effect_store.read_shadow_account().open_positions)
            )
            return self._inner.depth(symbol, limit)

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    trip_instant = _WATERMARK + timedelta(seconds=1)
    assembled.authority_store.trip("daily_loss:2026-07-26", now=trip_instant)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, _BOOK_MID))
    watcher = _AccountWatchingDepth(assembled.source, assembled.effect_store)

    report = _kill_exit_pipeline(
        assembled, book_source=watcher, taker_fee_rate=0.0005, latency_adverse_move_bps=1.0
    ).run_once(_WATERMARK)

    assert report.flattened == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    assert watcher.open_at_read[0] == 1  # the EXIT priced its own fill first (position still open)
    assert watcher.open_at_read[-1] == 0  # the measurement ran only after the book was flat
    events = _flatten_estimate_events(assembled.event_ledger)
    assert len(events) == 1
    payload = events[0].payload
    # The record still describes the exit that happened: pre-exit quantity + frame mark, and the
    # LATER book's own clock is persisted and anchors availability (no-lookahead survives reordering).
    assert payload["disposition"] == "flattened"
    assert payload["open_quantity"] > 0.0
    assert payload["mark"] == pytest.approx(_BOOK_MID)
    assert events[0].observed_at == _WATERMARK
    assert events[0].available_at >= datetime.fromisoformat(payload["book_as_of"])
    assert events[0].available_at >= trip_instant


def test_observe_lane_cost_is_also_measured_after_the_directive(tmp_path) -> None:
    # S0 (codex REFUTE 2026-07-27): the first revision kept the OBSERVE counterfactual in FRONT of
    # ``_execute_plan`` on the reasoning that "an observed kill flattens nothing". Wrong — a dormant
    # ``drawdown:`` kill does not stop the SAME tick from electing a liquidation exit, a structural
    # full-exit or a stop tighten, and exit/manage share one reducer executor, so the valuation's live
    # depth GET (10s transport timeout) delayed those account-wide. Both lanes now measure AFTER.
    #
    # Ordering is asserted DIRECTLY (a marker per side) rather than through an engineered reduce, so
    # the lock holds for every directive the tick could elect, not just the one a fixture can produce.
    calls: list[str] = []

    class _MarkingDepth:
        def __init__(self, inner):
            self._inner = inner

        def depth(self, symbol, limit):
            calls.append("depth")
            return self._inner.depth(symbol, limit)

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    trip_instant = _WATERMARK + timedelta(seconds=1)
    assembled.authority_store.trip("drawdown:limit", now=trip_instant)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, _BOOK_MID))
    pipeline = _observe_pipeline(
        assembled,
        book_source=_MarkingDepth(assembled.source),
        taker_fee_rate=0.0005,
        latency_adverse_move_bps=1.0,
    )
    inner_execute = pipeline._execute_plan

    def _marking_execute(*args, **kwargs):
        calls.append("execute_plan")
        return inner_execute(*args, **kwargs)

    pipeline._execute_plan = _marking_execute

    report = pipeline.run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.held == 1  # a dormant kill still holds the position
    assert calls[0] == "execute_plan"  # the directive ran BEFORE any measurement I/O
    assert "depth" in calls
    assert calls.index("execute_plan") < calls.index("depth")
    # ...and the counterfactual is still recorded (moving it must not lose the evidence).
    events = _would_flatten_events(assembled.event_ledger)
    assert len(events) == 1
    assert events[0].payload["disposition"] == "observed"
    assert events[0].available_at >= datetime.fromisoformat(
        events[0].payload["book_as_of"]
    )


def test_flatten_disposition_is_an_execution_fact_not_a_demand(tmp_path) -> None:
    # S2 (codex REFUTE 2026-07-27): a flatten DEMAND is not a flatten. A refused claim, a directive
    # the tick elected instead (EXCHANGE_DEGRADED -> REARM), or a suppressed exit all left
    # ``kill_exit != None`` — and the record said ``flattened`` anyway. Because the dedup key is per
    # kill EPOCH, the real close later in the same episode could never correct it, and the 09 join
    # PREFERS a ``flattened`` episode as "the decision that ended the position" (FIX-3): a refused
    # claim would outrank the true exit in the learning plane.
    from auto_trade.app.manage_execution import KillExitFlatten, _Outcome

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _kill_exit_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]
    demand = KillExitFlatten(
        reason="daily_loss:2026-07-26",
        kill_epoch=1,
        manual_origin=False,
        tripped_at=_WATERMARK,
    )

    # Executed -> an evidence record (full close or a partial fill both really moved the position).
    for executed in (_Outcome(flattened=True), _Outcome(partial=True)):
        case = pipeline._kill_exit_estimate_case(position, demand, _WATERMARK, executed)
        assert case is not None and case[0] == "flattened"
    # NOT executed -> no record at all, so the memo is not consumed and the NEXT tick's real exit
    # can still be captured under the same kill epoch.
    for refused in (
        _Outcome(held=True),  # claim denied / exit suppressed -> HOLD
        _Outcome(rearmed=True),  # a metric flatten that yielded to EXCHANGE_DEGRADED
        _Outcome(reduced=True, rearmed=True),  # some other protective directive won the election
    ):
        assert pipeline._kill_exit_estimate_case(position, demand, _WATERMARK, refused) is None


def test_a_deferred_flatten_records_nothing_and_the_next_tick_records_the_real_exit(
    tmp_path,
) -> None:
    # The FIX-12 rule end-to-end, using the FIX-5 deferral as a real non-executing tick: the deferred
    # tick must leave NO evidence (and must not burn the per-episode memo), and the following tick —
    # same kill, same epoch — records the exit that actually happened.
    from auto_trade.app.bootstrap import _mark_freshness_policy
    from auto_trade.app.manage_execution import AuthorityKillExitSource

    policy = _mark_freshness_policy()
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.authority_store.trip("daily_loss:2026-07-26", now=_WATERMARK)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, _BOOK_MID))
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        mark_freshness_policy=policy,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0005,
        latency_adverse_move_bps=1.0,
        kill_exit_source=AuthorityKillExitSource(assembled.authority_store),
        event_ledger=assembled.event_ledger,
    )

    deferred = pipeline.run_once(
        _WATERMARK + timedelta(seconds=policy.max_transport_age_seconds + 60.0)
    )
    assert deferred.flattened == 0
    assert _flatten_estimate_events(assembled.event_ledger) == []  # no phantom 'flattened' row

    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, _BOOK_MID, captured_at=_WATERMARK + timedelta(seconds=30))
    )
    resumed = pipeline.run_once(_WATERMARK + timedelta(seconds=1))

    assert resumed.flattened == 1
    events = _flatten_estimate_events(assembled.event_ledger)
    assert len(events) == 1  # the memo was NOT burned by the deferred tick
    payload = events[0].payload
    assert payload["disposition"] == "flattened"
    assert payload["complete"] is True
    # Measured against the durable account, not simulated: the whole position left.
    assert payload["executed_quantity"] == pytest.approx(payload["open_quantity"])
    assert assembled.effect_store.read_shadow_account().open_positions == ()


def test_a_partial_flatten_is_recorded_as_incomplete_with_the_measured_quantity(
    tmp_path,
) -> None:
    # A thin book only partially closes the position. The record must not claim a whole-position
    # flatten: ``complete`` is False (so the 09 comparability gate stays fail-closed) and
    # ``executed_quantity`` is the MEASURED durable delta, not the valuation's simulated fill.
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    assembled.authority_store.trip("daily_loss:2026-07-26", now=_WATERMARK)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, _BOOK_MID))

    report = _kill_exit_pipeline(
        assembled,
        book_source=_ThinDepth(assembled.source),
        taker_fee_rate=0.0005,
        latency_adverse_move_bps=1.0,
    ).run_once(_WATERMARK)

    assert report.partial == 1
    assert report.flattened == 0
    events = _flatten_estimate_events(assembled.event_ledger)
    assert len(events) == 1
    payload = events[0].payload
    assert payload["disposition"] == "flattened"  # the exit really moved the position...
    assert payload["complete"] is False  # ...but it did NOT cover the whole of it
    executed = payload["executed_quantity"]
    assert 0.0 < executed < open_before
    remaining = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    assert executed == pytest.approx(open_before - remaining)


def test_metric_kill_flatten_is_deferred_on_an_unfresh_frame(tmp_path) -> None:
    # S1 (2026-07-27): the kill TICK may compute equity/drawdown/daily_pnl from a last-good mark up to
    # 900s old (risk/portfolio_reducer DEFAULT_MARK_HOLD_MAX_AGE_SECONDS) — harmless while a metric kill
    # only blocked entries, load-bearing once it can LIQUIDATE. The trip stays fail-closed; only the
    # EXECUTION waits for a frame that is fresh under the SAME 90s mark contract the entry lane uses.
    # This deferral has a release path by construction: the next fresh tick flattens.
    from auto_trade.app.bootstrap import _mark_freshness_policy
    from auto_trade.app.manage_execution import AuthorityKillExitSource

    policy = _mark_freshness_policy()
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.authority_store.trip("daily_loss:2026-07-26", now=_WATERMARK)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        mark_freshness_policy=policy,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        kill_exit_source=AuthorityKillExitSource(assembled.authority_store),
        event_ledger=assembled.event_ledger,
    )
    stale_now = _WATERMARK + timedelta(seconds=policy.max_transport_age_seconds + 60.0)

    deferred = pipeline.run_once(stale_now)

    assert deferred.position_errors == ()
    assert deferred.flattened == 0  # NOT liquidated on evidence the entry lane would refuse
    assert len(assembled.effect_store.read_shadow_account().open_positions) == 1
    # 기계적 바닥은 유지: the protective STOP is still armed (the exit lane still triggers it).
    assert any(
        leg.order_kind is OrderKind.STOP_MARKET
        and leg.projection.status is ExecutionStatus.NEW
        for leg in assembled.effect_store.read_open_protective_positions()[0].protective_legs
    )
    # RELEASE PATH: a fresh frame on the very next tick executes the same kill (no latch, no operator).
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 63500.0, captured_at=_WATERMARK + timedelta(seconds=30))
    )
    resumed = pipeline.run_once(_WATERMARK + timedelta(seconds=1))

    assert resumed.flattened == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()


def test_daily_loss_kill_flattens_after_the_promotion(tmp_path) -> None:
    # The second promoted financial axis. ``daily_loss:<KST day>`` was fully dormant (neither
    # flattened nor observed) before 2026-07-26.
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.authority_store.trip("daily_loss:2026-07-26", now=_WATERMARK)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))

    report = _kill_exit_pipeline(assembled).run_once(_WATERMARK)

    assert report.flattened == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    assert len(_flatten_estimate_events(assembled.event_ledger)) == 1


def test_forbidden_kill_reasons_still_never_flatten_after_the_promotion(tmp_path) -> None:
    # The financial promotion must not widen the code-hard veto: a freq-kill / degradation reason
    # still holds the position (건의 2026-07-19-01 불변식) and produces no exit evidence.
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.authority_store.trip("entry_rate:burst", now=_WATERMARK)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, _safe_hold_mark(assembled)))

    report = _kill_exit_pipeline(assembled).run_once(_WATERMARK)

    assert report.flattened == 0
    assert len(assembled.effect_store.read_shadow_account().open_positions) == 1
    assert _flatten_estimate_events(assembled.event_ledger) == []


def test_promoted_flatten_is_idempotent_across_a_repeated_tick(tmp_path) -> None:
    # 멱등: the same kill epoch must not flatten (or re-record) twice. The position is gone after the
    # first tick, so the second is a no-op — and the evidence stays exactly one row.
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.authority_store.trip("daily_loss:2026-07-26", now=_WATERMARK)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))
    pipeline = _kill_exit_pipeline(assembled)

    first = pipeline.run_once(_WATERMARK)
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 63600.0, captured_at=_WATERMARK + timedelta(seconds=30))
    )
    second = pipeline.run_once(_WATERMARK)

    assert first.flattened == 1
    assert second.flattened == 0
    assert second.open_positions == 0
    reduce_fills = [
        f
        for f in assembled.effect_store.read_shadow_fills(as_of=BASE + timedelta(days=1))
        if f.action.value == "reduce"
    ]
    assert len(reduce_fills) == 1  # no double close on the promoted axis
    assert len(_flatten_estimate_events(assembled.event_ledger)) == 1


def test_promoted_flatten_retries_after_a_thin_book_partial(tmp_path) -> None:
    # 부분 체결에서 고착되지 않는다: a thin book only partially closes the position, the OLD bracket
    # keeps protecting the residual, and the NEXT tick (kill still tripped) resumes the exit instead
    # of leaving the position stranded in a half-flattened state.
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.authority_store.trip("daily_loss:2026-07-26", now=_WATERMARK)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))
    thin = _kill_exit_pipeline(assembled, book_source=_ThinDepth(assembled.source))

    partial_report = thin.run_once(_WATERMARK)

    assert partial_report.position_errors == ()
    assert partial_report.flattened == 0
    open_positions = assembled.effect_store.read_shadow_account().open_positions
    assert len(open_positions) == 1  # residual still open AND still protected
    assert any(
        leg.order_kind is OrderKind.STOP_MARKET
        and leg.projection.status is ExecutionStatus.NEW
        for leg in assembled.effect_store.read_open_protective_positions()[0].protective_legs
    )
    # Book recovers -> the very next tick completes the exit (no stuck state, no operator step).
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 63500.0, captured_at=_WATERMARK + timedelta(seconds=30))
    )
    resumed = _kill_exit_pipeline(assembled).run_once(_WATERMARK + timedelta(seconds=1))
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    assert resumed.position_errors == ()


def test_manual_kill_lane_records_no_estimate_event(tmp_path) -> None:
    # The audited operator lane stays byte-identical: a ``manual:`` flatten is a command, not a policy
    # disposition needing cost evidence, so it appends NO kill_exit.* evidence (pre-slice behaviour).
    from auto_trade.storage.kill import trip_manual

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    trip_manual(assembled.authority_store, "operator drill")
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))

    report = _kill_exit_pipeline(assembled).run_once(_WATERMARK)

    assert report.flattened == 1
    assert _would_flatten_events(assembled.event_ledger) == []
    assert _flatten_estimate_events(assembled.event_ledger) == []


def test_dormant_kill_records_a_cost_honest_would_flatten_counterfactual(tmp_path) -> None:
    # The observe seam (now reached via an explicit policy override): a DORMANT kill holds the
    # position and records what flattening WOULD have cost — priced on the executable book, not the
    # mark. That difference is the whole point of P2-KX.
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    open_before = assembled.effect_store.read_shadow_account().open_positions[0].quantity
    trip_instant = _WATERMARK + timedelta(seconds=1)
    assembled.authority_store.trip("drawdown:limit", now=trip_instant)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, _BOOK_MID))

    report = _observe_pipeline(
        assembled, taker_fee_rate=0.0005, latency_adverse_move_bps=1.0
    ).run_once(_WATERMARK)

    assert report.flattened == 0
    assert report.held == 1
    account = assembled.effect_store.read_shadow_account()
    assert account.open_positions[0].quantity == pytest.approx(open_before)
    events = _would_flatten_events(assembled.event_ledger)
    assert len(events) == 1
    payload = events[0].payload
    assert payload["reason"] == "drawdown:limit"
    assert payload["disposition"] == "observed"
    assert payload["mark"] == pytest.approx(_BOOK_MID)
    assert payload["open_quantity"] == pytest.approx(open_before)
    assert payload["filled_quantity"] == pytest.approx(open_before)
    assert payload["complete"] is True
    assert payload["net_r"] < payload["mark_only_net_r"]
    assert payload["cost_r"] > 0.0
    assert events[0].observed_at == _WATERMARK
    assert events[0].available_at >= trip_instant


def test_kill_exit_estimate_is_deduped_per_kill_epoch(tmp_path) -> None:
    # Spam guard: one record per (reason, position, kill epoch). A later tick's differing
    # point-in-time snapshot (a new mark) collides on the deterministic source_sequence and is
    # swallowed, so the episode is captured ONCE (at the first observing tick).
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.authority_store.trip("drawdown:limit")
    pipeline = _observe_pipeline(assembled)

    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))
    pipeline.run_once(_WATERMARK)
    # A second tick at a DIFFERENT mark (same kill epoch) — bump only the capture instant so the fresh
    # snapshot is accepted while the coherent watermark (frame identity) stays _WATERMARK.
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 63600.0, captured_at=_WATERMARK + timedelta(seconds=30))
    )
    pipeline.run_once(_WATERMARK)

    events = _would_flatten_events(assembled.event_ledger)
    assert len(events) == 1  # deduped across the two ticks
    # Captured at the FIRST observing tick (the first mark), not overwritten by the later tick.
    assert events[0].payload["mark"] == pytest.approx(63500.0)


def test_kill_estimate_availability_is_anchored_past_the_book_that_priced_it(tmp_path) -> None:
    # PIT (S0 class): the record now carries BOOK knowledge as well as kill knowledge, so its
    # availability must sit at or after the instant that book was received. Pre-slice the payload had
    # no book, so anchoring only on (watermark, kill trip) was sufficient; a valuation priced on a
    # later book and stamped at the watermark would be replay-visible before its own inputs existed.
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.authority_store.trip("drawdown:limit", now=_WATERMARK)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, _BOOK_MID))
    book_received_at = _WATERMARK + timedelta(minutes=5)

    _observe_pipeline(
        assembled, book_source=_FutureDepth(assembled.source, book_received_at)
    ).run_once(_WATERMARK)

    events = _would_flatten_events(assembled.event_ledger)
    assert len(events) == 1
    assert events[0].observed_at == _WATERMARK  # write clocks stay on the frame (crash-retry id)
    assert events[0].available_at == book_received_at
    assert events[0].payload["book_as_of"] == book_received_at.isoformat()


def test_unavailable_depth_degrades_to_the_mark_only_seed(tmp_path) -> None:
    # Fail-soft: a book fault must not lose the episode NOR fabricate a price. The seed is recorded
    # with the executable keys ABSENT (결측을 값으로 위장하지 않는다), and the position is untouched.
    class _BrokenDepth:
        def depth(self, symbol, limit):
            raise RuntimeError("depth unavailable")

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.authority_store.trip("drawdown:limit")
    hold_mark = _safe_hold_mark(assembled)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, hold_mark))

    report = _observe_pipeline(assembled, book_source=_BrokenDepth()).run_once(_WATERMARK)

    assert report.position_errors == ()
    events = _would_flatten_events(assembled.event_ledger)
    assert len(events) == 1
    payload = events[0].payload
    assert payload["mark"] == pytest.approx(hold_mark)
    assert "executable_price" not in payload
    assert "net_r" not in payload


# ------------------------- codex pass4 Slice-7: fail-soft + PIT hardening -------------------------


class _ReadFailingConflictJournal:
    """record() raises a conflict; the conflict re-read read() then raises too (a corrupted/locked
    row). The manage tick's fail-soft contract requires the tick — including a manual flatten — to
    survive BOTH, so a durable-attribution fault never blocks a risk-reducing exit."""

    def record(self, record):
        from auto_trade.storage.decision_journal import DecisionJournalConflict

        raise DecisionJournalConflict("divergent payload under decision_id")

    def read(self, decision_id):
        from auto_trade.storage.decision_journal import DecisionJournalCorruption

        raise DecisionJournalCorruption("row digest mismatch (out-of-band tamper)")


def test_journal_conflict_reread_failure_does_not_abort_manual_flatten(tmp_path) -> None:
    # A (S0): the 2nd journal.read() in the conflict handler was OUTSIDE the fail-soft guard, so a
    # DecisionJournalCorruption/lock there propagated out of _record_decision (called BEFORE the
    # flatten) -> the per-position isolation caught it -> the manual flatten was skipped and retried
    # forever while the row stayed corrupt. The re-read must be fail-soft: the flatten still fires.
    from auto_trade.app.manage_execution import AuthorityKillExitSource
    from auto_trade.storage.kill import trip_manual

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    trip_manual(assembled.authority_store, "operator drill")
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))
    pipeline = ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        kill_exit_source=AuthorityKillExitSource(assembled.authority_store),
        decision_journal=_ReadFailingConflictJournal(),
        event_ledger=assembled.event_ledger,
    )

    report = pipeline.run_once(_WATERMARK)

    assert report.position_errors == ()
    assert report.flattened == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()


class _MutationSpyStore:
    """Wraps a real effect store and counts the two durable state mutations a future/stale frame
    must NOT perform under a manual flatten: the MFE high-water note + the funding accrual."""

    def __init__(self, inner):
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "mark_notes", 0)
        object.__setattr__(self, "funding_accruals", 0)

    def note_position_mark(self, *args, **kwargs):
        self.mark_notes += 1
        return self._inner.note_position_mark(*args, **kwargs)

    def accrue_position_funding(self, *args, **kwargs):
        self.funding_accruals += 1
        return self._inner.accrue_position_funding(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def test_manual_flatten_on_future_frame_skips_mfe_and_funding_mutation(tmp_path) -> None:
    # B (S0): the Slice-6 kill-exit bypass skips the freshness gate, but then applied the FUTURE
    # frame's mark to the durable MFE high-water + funding accrual BEFORE flattening (recorded at the
    # current observed_at) -> a PIT lookahead into the MFE/funding ledgers. The flatten must still
    # fire (risk-reducing safety path) while those durable state mutations are skipped on a future/
    # stale frame.
    from auto_trade.app.bootstrap import _mark_freshness_policy
    from auto_trade.app.manage_execution import AuthorityKillExitSource
    from auto_trade.storage.kill import trip_manual

    policy = _mark_freshness_policy()
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    trip_manual(assembled.authority_store, "operator drill")
    # A funding_rate is present so the accrual path would be ENTERED if not skipped.
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, 63500.0, funding=0.0001)
    )
    spy = _MutationSpyStore(assembled.effect_store)
    pipeline = ManageExecutionPipeline(
        effect_store=spy,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        mark_freshness_policy=policy,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        kill_exit_source=AuthorityKillExitSource(assembled.authority_store),
    )
    # Decision clock BEFORE the frame's coherent watermark -> a future frame (negative age).
    future_now = _WATERMARK - timedelta(seconds=5)

    report = pipeline.run_once(future_now)

    assert report.position_errors == ()
    assert report.flattened == 1
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    # The future frame's mark never contaminated the durable MFE / funding ledgers.
    assert spy.mark_notes == 0
    assert spy.funding_accruals == 0


def test_arm_stop_completes_placement_after_a_prepare_crash(tmp_path, monkeypatch) -> None:
    # E: a crash BETWEEN prepare_management and the NEW execution record leaves the protective leg with
    # an effect-outbox row but a merely PREPARED projection — NOT armed. Pre-fix ``_arm_one_stop``
    # short-circuited on the outbox row alone and treated it as armed, so a boot re-arm was a false
    # no-op and the position stayed unprotected. The re-arm must instead COMPLETE the (idempotent)
    # placement so the leg reaches NEW.
    import hashlib

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]
    parent = pipeline._funded_stop_parents(position)[0]
    parent_tag = hashlib.sha256(parent.client_order_id.encode()).hexdigest()[:12]
    stop_coid = f"mng-protect:e-rearm-key:{parent_tag}"

    stop_price = 62000.0  # loss-side of the mark for the LONG fixture
    mark = 63000.0
    quantity = position.open_quantity
    lease = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _WATERMARK, timedelta(seconds=60)
    )

    # Crash right after prepare_management writes the outbox + PREPARED projection: the NEW execution
    # record never lands on this first arm.
    real_batch = assembled.effect_store.record_execution_batch
    calls = {"n": 0}

    def _crashing_batch(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash after prepare, before NEW record")
        return real_batch(*args, **kwargs)

    monkeypatch.setattr(assembled.effect_store, "record_execution_batch", _crashing_batch)

    with pytest.raises(RuntimeError, match="simulated crash"):
        pipeline._arm_stop("e-rearm-key", position, stop_price, quantity, mark, lease, _WATERMARK)

    # The genuine prepare-crash state: an outbox row exists, but the leg is only PREPARED (not armed).
    assert assembled.effect_store.outbox_state(stop_coid) is not None
    assert (
        assembled.effect_store.read_projection(stop_coid).status
        is ExecutionStatus.PREPARED
    )
    assert pipeline._leg_is_armed(stop_coid) is False

    # Re-arm (the boot / next-tick path) with the SAME idempotency key: it must NOT short-circuit on
    # the stale outbox row — it completes the placement to a real armed NEW stop.
    lease2 = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _WATERMARK, timedelta(seconds=60)
    )
    armed = pipeline._arm_stop(
        "e-rearm-key", position, stop_price, quantity, mark, lease2, _WATERMARK
    )

    assert stop_coid in armed
    assert (
        assembled.effect_store.read_projection(stop_coid).status is ExecutionStatus.NEW
    )
    assert pipeline._leg_is_armed(stop_coid) is True


def test_arm_stop_reuses_approval_window_on_a_late_resume(tmp_path, monkeypatch) -> None:
    # D: a prepare-crash leaves the protective leg PREPARED, then a boot re-arm happens at a LATER
    # wall-clock. Pre-fix ``_arm_one_stop`` minted a fresh ``now``-based issued_at/expires_at, so the
    # rebuilt approval's payload_digest differed from the stored one and prepare_management raised
    # ApprovalConflict — the leg could never be re-driven to a real armed stop. Anchoring the approval
    # window to the parent's durable fill instant makes the late re-arm a byte-identical replay.
    import hashlib

    from auto_trade.execution.approval import ApprovalConflict

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]
    parent = pipeline._funded_stop_parents(position)[0]
    parent_tag = hashlib.sha256(parent.client_order_id.encode()).hexdigest()[:12]
    stop_coid = f"mng-protect:d-late-key:{parent_tag}"

    stop_price = 62000.0
    quantity = position.open_quantity
    lease = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _WATERMARK, timedelta(seconds=60)
    )

    real_batch = assembled.effect_store.record_execution_batch
    calls = {"n": 0}

    def _crashing_batch(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash after prepare, before NEW record")
        return real_batch(*args, **kwargs)

    monkeypatch.setattr(assembled.effect_store, "record_execution_batch", _crashing_batch)
    with pytest.raises(RuntimeError, match="simulated crash"):
        pipeline._arm_stop("d-late-key", position, stop_price, quantity, 63000.0, lease, _WATERMARK)
    assert (
        assembled.effect_store.read_projection(stop_coid).status
        is ExecutionStatus.PREPARED
    )

    # Re-arm the SAME idempotency key 30 minutes LATER (a real reboot happens after the prepare). Pre-fix
    # this raises ApprovalConflict; the durable-anchor fix makes it a clean replay to a real armed stop.
    late_now = _WATERMARK + timedelta(minutes=30)
    lease2 = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, late_now, timedelta(seconds=60)
    )
    try:
        armed = pipeline._arm_stop(
            "d-late-key", position, stop_price, quantity, 63000.0, lease2, late_now
        )
    except ApprovalConflict as exc:  # pragma: no cover - the pre-fix failure mode
        pytest.fail(f"late resume must not conflict on a durable-anchored approval: {exc}")

    assert stop_coid in armed
    assert (
        assembled.effect_store.read_projection(stop_coid).status is ExecutionStatus.NEW
    )


def test_leg_is_armed_is_false_for_a_terminal_leg_and_rearm_declines_it(
    tmp_path, monkeypatch
) -> None:
    # E: ``_leg_is_armed`` must be True only for a LIVE resting order (NEW / PARTIALLY_FILLED). Pre-fix
    # it returned True for ANY non-PREPARED status, so a RETIRED leg (CANCELED / EXPIRED / FILLED) was
    # mistaken for live protection and the re-arm short-circuited as a false no-op, crediting a dead
    # leg. The re-arm must instead DECLINE a terminal leg (it cannot be revived under its own
    # deterministic coid — a fresh-coid REARM recovers the debt), never crash on an illegal placement.
    import hashlib

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]
    parent = pipeline._funded_stop_parents(position)[0]
    parent_tag = hashlib.sha256(parent.client_order_id.encode()).hexdigest()[:12]
    stop_coid = f"mng-protect:e-term-key:{parent_tag}"

    lease = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _WATERMARK, timedelta(seconds=60)
    )
    armed = pipeline._arm_stop(
        "e-term-key", position, 62000.0, position.open_quantity, 63000.0, lease, _WATERMARK
    )
    assert stop_coid in armed  # live NEW stop

    # Force the leg's projection to a TERMINAL (CANCELED) state at the read seam the guards use.
    real_read = assembled.effect_store.read_projection
    live = real_read(stop_coid)
    terminal = replace(live, status=ExecutionStatus.CANCELED)

    def _read(coid):
        return terminal if coid == stop_coid else real_read(coid)

    monkeypatch.setattr(assembled.effect_store, "read_projection", _read)

    # A terminal leg is neither armed nor revivable under this coid.
    assert pipeline._leg_is_armed(stop_coid) is False  # pre-fix: True (any non-PREPARED)
    assert pipeline._leg_is_terminal(stop_coid) is True

    # Re-arm with the SAME idempotency key: the terminal parent is DECLINED (not credited, not crashed).
    lease2 = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _WATERMARK, timedelta(seconds=60)
    )
    rearmed = pipeline._arm_stop(
        "e-term-key", position, 62000.0, position.open_quantity, 63000.0, lease2, _WATERMARK
    )
    assert stop_coid not in rearmed  # dead leg declined; fresh-coid REARM recovers the debt


def test_rearm_declines_an_unknown_leg_fail_closed_instead_of_blind_placing(
    tmp_path, monkeypatch
) -> None:
    # Slice-9 (S3 fail-closed): an UNKNOWN (unproven-ack) leg is neither armed nor terminal, so pre-fix
    # it fell through to a blind placement whose source_sequence=1 NEW conflicts with the UNKNOWN
    # projection's already-advanced last_source_sequence (execute/lifecycle.py "source sequence must
    # increase") — a crash-skip of the position's tick. The re-arm must DECLINE an UNKNOWN leg (defer:
    # boot reconcile terminalizes UNKNOWN, a fresh-coid REARM recovers the debt), never blind-place.
    import hashlib

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]
    parent = pipeline._funded_stop_parents(position)[0]
    parent_tag = hashlib.sha256(parent.client_order_id.encode()).hexdigest()[:12]
    stop_coid = f"mng-protect:e-unknown-key:{parent_tag}"

    lease = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _WATERMARK, timedelta(seconds=60)
    )
    armed = pipeline._arm_stop(
        "e-unknown-key", position, 62000.0, position.open_quantity, 63000.0, lease, _WATERMARK
    )
    assert stop_coid in armed  # live NEW stop (source_sequence advanced past 0)

    # Force the leg's projection to the UNKNOWN (unproven-ack) state at the read seam the guards use.
    real_read = assembled.effect_store.read_projection
    live = real_read(stop_coid)
    unknown = replace(live, status=ExecutionStatus.UNKNOWN)

    def _read(coid):
        return unknown if coid == stop_coid else real_read(coid)

    monkeypatch.setattr(assembled.effect_store, "read_projection", _read)

    # An UNKNOWN leg is neither armed nor terminal — it is explicitly classified UNKNOWN.
    assert pipeline._leg_is_armed(stop_coid) is False
    assert pipeline._leg_is_terminal(stop_coid) is False
    assert pipeline._leg_is_unknown(stop_coid) is True

    # Re-arm with the SAME idempotency key: the UNKNOWN parent is DECLINED (no blind placement, no
    # source-sequence conflict crash). The stop_coid is not re-credited; a fresh-coid REARM recovers.
    lease2 = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _WATERMARK, timedelta(seconds=60)
    )
    rearmed = pipeline._arm_stop(
        "e-unknown-key", position, 62000.0, position.open_quantity, 63000.0, lease2, _WATERMARK
    )
    assert stop_coid not in rearmed


# ============================ Slice-10 (codex pass7): kill-authority availability class ============================
# Unified rule: available_at = max(frame watermark, max active-axis tripped_at) for every
# record/event whose payload carries kill-authority knowledge (reason/epoch/flatten/counterfactual).


def _full_kill_recording_pipeline(assembled, *, mark_freshness_policy=None):
    """A manage pipeline wired with BOTH the durable decision journal AND the kill-exit axis +
    the bracket source (needed so LIQUIDATION_IMMINENT can resolve a liquidation guard)."""
    from auto_trade.app.manage_execution import AuthorityKillExitSource

    return ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        mark_freshness_policy=mark_freshness_policy,
        book_source=assembled.source,
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=RiskLimits(),
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        kill_exit_source=AuthorityKillExitSource(assembled.authority_store),
        decision_journal=assembled.decision_journal,
        event_ledger=assembled.event_ledger,
    )


def test_slice10_journal_record_carries_corrected_available_at(tmp_path) -> None:
    # SURFACE 1: the durable ManageDecisionRecord itself (the M9-c content SSOT that attribution reads
    # DIRECTLY, bypassing the 09 event) must carry the no-lookahead availability, not just the event.
    from auto_trade.app.bootstrap import _mark_freshness_policy
    from auto_trade.storage.kill import trip_manual

    policy = _mark_freshness_policy()
    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    trip_instant = _WATERMARK + timedelta(seconds=1)
    trip_manual(assembled.authority_store, "operator drill", now=trip_instant)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))
    stale_now = _WATERMARK + timedelta(seconds=policy.max_transport_age_seconds + 60.0)

    report = _full_kill_recording_pipeline(
        assembled, mark_freshness_policy=policy
    ).run_once(stale_now)

    assert report.flattened == 1
    records = assembled.decision_journal.records()
    assert len(records) == 1
    rec = records[0]
    assert rec.situation == "kill_exit_required"
    assert rec.observed_at == _WATERMARK  # the record observed the stale frame
    # The RECORD's availability is anchored at the durable trip instant (no-lookahead), > watermark.
    assert rec.available_at == trip_instant
    assert rec.available_at > rec.observed_at


def test_slice10_epoch_time_pairing_uses_max_active_axis_trip(tmp_path) -> None:
    # SURFACE 2: manual axis tripped at t1, then metric axis at t2 (bumping the GLOBAL epoch to E2). A
    # manual-origin flatten carries epoch E2, so its availability must be >= t2 (the epoch's real bump
    # time) — pre-fix it was max(watermark, manual_tripped_at=t1) < t2, exposing E2 in [t1, t2).
    from auto_trade.storage.kill import trip_manual

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    t1 = _WATERMARK + timedelta(seconds=1)
    t2 = _WATERMARK + timedelta(seconds=5)
    trip_manual(assembled.authority_store, "operator drill", now=t1)  # manual axis, epoch E1
    assembled.authority_store.trip("drawdown:limit", now=t2)  # metric axis, epoch bumped E2
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))

    report = _full_kill_recording_pipeline(assembled).run_once(t2 + timedelta(seconds=1))

    assert report.flattened == 1
    decision_events = [
        e for e in assembled.event_ledger.events() if e.event_type == "manage.decision"
    ]
    assert len(decision_events) == 1
    ev = decision_events[0]
    snap = assembled.authority_store.read()
    assert ev.payload["situation"] == "kill_exit_required"
    assert ev.payload["kill_epoch"] == snap.kill_epoch  # the bumped (E2) global epoch
    assert ev.available_at >= t2  # covers the epoch's real bump time
    # The record likewise anchors on the max active-axis trip.
    rec = assembled.decision_journal.records()[0]
    assert rec.available_at >= t2


def test_slice11_epoch_time_pairing_survives_an_axis_clear(tmp_path) -> None:
    # Slice-11 (S0): the epoch OUTLIVES the axis that bumped it. manual t1 (E1) -> metric t2 (E2) ->
    # metric CLEAR nulls kill_tripped_at but KEEPS kill_epoch=E2, so anchoring on active-axis stamps
    # alone fell back to the manual t1 while the payload still carried E2 — a [t1, t2) lookahead.
    # ``epoch_bumped_at`` (never cleared, like the epoch it dates) must hold the anchor at >= t2.
    from auto_trade.storage.kill import trip_manual

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    t1 = _WATERMARK + timedelta(seconds=1)
    t2 = _WATERMARK + timedelta(seconds=5)
    trip_manual(assembled.authority_store, "operator drill", now=t1)  # manual axis, epoch E1
    assembled.authority_store.trip("drawdown:limit", now=t2)  # metric axis, epoch bumped to E2
    assert assembled.authority_store.clear_if_reason("drawdown:") is True  # metric axis released
    snap = assembled.authority_store.read()
    # Pre-condition of the bug: the metric stamp is gone, the manual stamp is the earlier t1, and the
    # global epoch is still the one metric bumped at t2.
    assert snap.kill_tripped_at is None
    assert snap.manual_tripped_at == t1
    assert snap.kill_entries is True  # manual axis still holds the effective flag
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 63500.0))

    report = _full_kill_recording_pipeline(assembled).run_once(t2 + timedelta(seconds=1))

    assert report.flattened == 1
    decision_events = [
        e for e in assembled.event_ledger.events() if e.event_type == "manage.decision"
    ]
    assert len(decision_events) == 1
    ev = decision_events[0]
    assert ev.payload["kill_epoch"] == snap.kill_epoch  # still the E2 the metric trip bumped
    assert ev.available_at >= t2  # never visible before the epoch it carries was bumped
    rec = assembled.decision_journal.records()[0]
    assert rec.available_at >= t2


def test_slice11_conflict_events_adopt_the_stored_records_availability(tmp_path) -> None:
    # Slice-11 (S0): on a journal conflict the 09 events describe the STORED record (its digest +
    # labels). Pre-fix they kept THIS decision's availability, so a stored record whose kill knowledge
    # only became durable at t2 was published as available at the (earlier) watermark — a lookahead on
    # both the digest event and the divergence event.
    from dataclasses import replace

    stored_available_at = _WATERMARK + timedelta(seconds=30)

    class _StoredIsLaterAvailable:
        def __init__(self) -> None:
            self.stored = None

        def record(self, record):
            from auto_trade.storage.decision_journal import DecisionJournalConflict

            self.stored = replace(
                record,
                reason=f"{record.reason}|stored-variant",
                available_at=stored_available_at,
            )
            raise DecisionJournalConflict("decision_id already recorded with a different payload")

        def read(self, decision_id):
            return self.stored

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61000.0))
    journal = _StoredIsLaterAvailable()

    report = _recording_pipeline(assembled, decision_journal=journal).run_once(_WATERMARK)

    assert report.position_errors == ()  # still fail-soft
    events = assembled.event_ledger.events()
    digest_events = [e for e in events if e.event_type == "manage.decision"]
    divergences = [e for e in events if e.event_type == "manage.decision_divergence"]
    assert len(digest_events) == 1 and len(divergences) == 1
    # Both events carry the stored record's identity, so both inherit its availability.
    assert digest_events[0].available_at == stored_available_at
    assert divergences[0].available_at == stored_available_at
    # The write clocks stay at the watermark (crash-retry idempotency) — only availability defers.
    assert digest_events[0].observed_at == _WATERMARK
    assert divergences[0].observed_at == _WATERMARK


def test_slice10_suppressed_kill_still_corrects_availability(tmp_path) -> None:
    # SURFACE 3: LIQUIDATION_IMMINENT (P0 rank 0) wins election and KILL_EXIT_REQUIRED is demoted to
    # suppressed_situations. The kill knowledge is STILL in the record payload (suppressed set), so the
    # availability correction must apply even though the ELECTED situation is not the kill flatten.
    from auto_trade.storage.kill import trip_manual

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    trip_instant = _WATERMARK + timedelta(seconds=1)
    trip_manual(assembled.authority_store, "operator drill", now=trip_instant)
    # A mark far below any liquidation guard -> LIQUIDATION_IMMINENT fires (P0 rank 0).
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 1.0))

    report = _full_kill_recording_pipeline(assembled).run_once(
        trip_instant + timedelta(seconds=1)
    )

    assert report.flattened == 1
    rec = assembled.decision_journal.records()[0]
    assert rec.situation == "liquidation_imminent"  # elected P0, not the kill
    assert "kill_exit_required" in rec.suppressed_situations  # kill knowledge is in the payload
    # SURFACE 3: availability corrected despite the kill being suppressed (not elected).
    assert rec.available_at == trip_instant
    assert rec.available_at > rec.observed_at


# ── F7 (SL-1): the no-effect protective tick is EVIDENCE, not silence ──


def _no_effect_plan(*, reason, decision_id="dec-noeffect-1", action=None):
    """A ManageTickPlan-shaped stand-in for a protective tick that assembled NO directive."""
    from types import SimpleNamespace

    from auto_trade.position.models import DownstreamRoute, ManageAction, Situation

    return SimpleNamespace(
        directive=None,
        reason=reason,
        decision=SimpleNamespace(
            decision_id=decision_id,
            position_id="pos-noeffect",
            position_version=1,
            situation=Situation.BREAKEVEN_EARNED,
            action=action or ManageAction.TIGHTEN_STOP,
            required_downstream_route=DownstreamRoute.RISK_REDUCE,
            policy_version="",
        ),
    )


def _no_effect_frame():
    from types import SimpleNamespace

    return SimpleNamespace(frame_id="frame-noeffect", observed_at=_WATERMARK)


def _stop_no_effect_events(assembled):
    return [
        e for e in assembled.event_ledger.events() if e.event_type == "manage.stop_no_effect"
    ]


def test_a_no_effect_tighten_tick_is_recorded_as_evidence(tmp_path) -> None:
    # Pre-F7 this tick returned before every sink, so "the stop did not advance" — the most common
    # protective outcome — left NO trace and could not be aggregated at all.
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _recording_pipeline(assembled)

    pipeline._record_decision(
        _no_effect_plan(reason="no_stop_candidate:below_proof"),
        _no_effect_frame(),
        0.2,
        0.3,
    )

    events = _stop_no_effect_events(assembled)
    assert len(events) == 1
    assert events[0].payload["reason"] == "no_stop_candidate:below_proof"
    assert events[0].payload["situation"] == "breakeven_earned"
    assert events[0].payload["action"] == "tighten_stop"
    assert events[0].position_id == "pos-noeffect"
    assert events[0].observed_at == _WATERMARK  # point-in-time = the frame watermark
    # The decision journal (EXECUTED-decision content SSOT) is untouched: writing a no-effect payload
    # under the same decision_id is exactly the DecisionJournalConflict this lane must not cause.
    assert assembled.decision_journal.records() == ()


def test_repeated_no_effect_ticks_on_one_frame_record_once(tmp_path) -> None:
    # The DIVERGENCE-flood geometry: ~6 manage ticks re-process ONE frozen frame under the SAME
    # decision_id. The dedup must collapse them to a single row (both layers: the memo and the
    # content-identical event_id).
    class _CountingLedger:
        def __init__(self, inner) -> None:
            self._inner = inner
            self.appends = 0

        def append(self, event):
            self.appends += 1
            return self._inner.append(event)

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    ledger = _CountingLedger(assembled.event_ledger)
    pipeline = _recording_pipeline(assembled, event_ledger=ledger)
    plan = _no_effect_plan(reason="no_stop_candidate:no_improvement")

    for _ in range(6):
        pipeline._record_decision(plan, _no_effect_frame(), 0.2, 0.3)

    assert len(_stop_no_effect_events(assembled)) == 1
    # The memo short-circuits BEFORE the store: the repeats never even reach sqlite (the identical
    # event_id would make them harmless no-ops, but 6 writes per frame per position is the volume
    # this dedup exists to remove).
    assert ledger.appends == 1


def test_a_changed_no_effect_reason_is_recorded_again(tmp_path) -> None:
    # Dedup must not swallow a genuine TRANSITION: the same position moving from "not proven yet"
    # to "no-retreat blocked it" is exactly the census this slice exists to collect.
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _recording_pipeline(assembled)

    pipeline._record_decision(
        _no_effect_plan(reason="no_stop_candidate:below_proof"), _no_effect_frame(), 0.2, 0.3
    )
    pipeline._record_decision(
        _no_effect_plan(reason="no_stop_candidate:no_improvement"), _no_effect_frame(), 0.2, 0.3
    )

    reasons = [e.payload["reason"] for e in _stop_no_effect_events(assembled)]
    assert reasons == ["no_stop_candidate:below_proof", "no_stop_candidate:no_improvement"]


def test_a_no_effect_rearm_tick_is_recorded_too(tmp_path) -> None:
    from auto_trade.position.models import ManageAction

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _recording_pipeline(assembled)

    pipeline._record_decision(
        _no_effect_plan(
            reason="no_improvement",
            decision_id="dec-noeffect-rearm",
            action=ManageAction.REARM_PROTECTION,
        ),
        _no_effect_frame(),
        None,
        None,
    )

    events = _stop_no_effect_events(assembled)
    assert len(events) == 1
    assert events[0].payload["action"] == "rearm_protection"


def test_a_failing_ledger_never_aborts_the_no_effect_record(tmp_path) -> None:
    class _RaisingLedger:
        def append(self, event):
            raise RuntimeError("ledger unavailable")

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _recording_pipeline(assembled, event_ledger=_RaisingLedger())

    # fail-soft: swallowed, never raised out of the tick.
    pipeline._record_decision(
        _no_effect_plan(reason="no_stop_candidate:no_anchor"), _no_effect_frame(), 0.2, 0.3
    )


# ── HF-1 (codex S0/S2): PIT availability + memo-after-success on the no-effect census ──


def test_no_effect_event_defers_availability_to_the_tick_clock(tmp_path) -> None:
    # codex S0: the no-effect outcome is NOT a pure function of the frozen frame — ``current_stop`` is
    # re-read each tick, so a tick-2 ``no_improvement`` can depend on a stop that tick-1 moved AFTER
    # the watermark. Stamping availability at the watermark backdates that knowledge (learning-plane
    # lookahead). The WRITE clocks stay at the watermark; only ``available_at`` defers.
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _recording_pipeline(assembled)
    evaluated_at = _WATERMARK + timedelta(seconds=20)

    pipeline._record_decision(
        _no_effect_plan(reason="no_stop_candidate:no_improvement", decision_id="dec-pit-late"),
        _no_effect_frame(),
        0.2,
        0.3,
        None,
        evaluated_at=evaluated_at,
    )

    late = _stop_no_effect_events(assembled)[-1]
    assert late.available_at == evaluated_at
    assert late.event_time == _WATERMARK
    assert late.observed_at == _WATERMARK
    assert late.ingested_at == _WATERMARK
    assert late.observed_at <= late.ingested_at <= late.available_at  # ledger clock order holds


def test_no_effect_availability_never_precedes_the_watermark(tmp_path) -> None:
    # MAX, never a step back: an ``evaluated_at`` at or before the watermark (a same-instant tick, or
    # a clock that ran backwards) leaves availability exactly at the watermark.
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _recording_pipeline(assembled)

    for index, evaluated_at in enumerate(
        (_WATERMARK, _WATERMARK - timedelta(seconds=5), None)
    ):
        pipeline._record_decision(
            _no_effect_plan(
                reason="no_stop_candidate:below_proof", decision_id=f"dec-pit-early-{index}"
            ),
            _no_effect_frame(),
            0.2,
            0.3,
            None,
            evaluated_at=evaluated_at,
        )

    events = _stop_no_effect_events(assembled)
    assert len(events) == 3
    assert all(event.available_at == _WATERMARK for event in events)


def test_a_transient_append_failure_is_retried_on_the_next_tick(tmp_path) -> None:
    # codex S2: memoizing BEFORE the append turned one transient sqlite lock into a PERMANENT census
    # hole for that (decision, reason) — the memo suppressed every later retry. The memo must arm only
    # after the row is durable.
    class _FlakyLedger:
        def __init__(self, inner) -> None:
            self._inner = inner
            self.attempts = 0

        def append(self, event):
            self.attempts += 1
            if self.attempts == 1:
                raise sqlite3.OperationalError("database is locked")
            return self._inner.append(event)

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    ledger = _FlakyLedger(assembled.event_ledger)
    pipeline = _recording_pipeline(assembled, event_ledger=ledger)
    plan = _no_effect_plan(reason="no_stop_candidate:no_anchor", decision_id="dec-retry")

    pipeline._record_decision(plan, _no_effect_frame(), 0.2, 0.3, None, evaluated_at=_WATERMARK)
    assert _stop_no_effect_events(assembled) == []  # fail-soft: swallowed, nothing durable yet

    pipeline._record_decision(plan, _no_effect_frame(), 0.2, 0.3, None, evaluated_at=_WATERMARK)

    assert ledger.attempts == 2  # the memo did NOT suppress the retry
    events = _stop_no_effect_events(assembled)
    assert len(events) == 1
    assert events[0].payload["reason"] == "no_stop_candidate:no_anchor"


def test_an_event_conflict_arms_the_memo_instead_of_retry_flooding(tmp_path) -> None:
    # An EventConflict means the census row is ALREADY durable under this (source, source_sequence)
    # — typically a memo eviction re-emitting the same (decision, reason) with a later availability.
    # Treat it as success: re-arm the memo so the ~5s tick loop does not retry-flood forever.
    class _ConflictingLedger:
        def __init__(self) -> None:
            self.attempts = 0

        def append(self, event):
            self.attempts += 1
            raise EventConflict("source sequence payload conflict")

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    ledger = _ConflictingLedger()
    pipeline = _recording_pipeline(assembled, event_ledger=ledger)
    plan = _no_effect_plan(reason="no_stop_candidate:rung_preserved", decision_id="dec-conflict")

    for _ in range(4):
        pipeline._record_decision(plan, _no_effect_frame(), 0.2, 0.3, None, evaluated_at=_WATERMARK)

    assert ledger.attempts == 1  # armed after the conflict — no flood


def test_the_decision_path_availability_must_stay_replay_stable(tmp_path) -> None:
    """WHY the HF-1 PIT deferral is NOT generalized to the elected-decision path (safety S2-6).

    The no-effect census defers ``available_at`` to the tick clock (``max(watermark, evaluated_at)``)
    because that outcome is not a pure function of the frozen frame. The same treatment on
    :meth:`_record_decision` looks symmetric but is NOT safe, because that path writes the CONTENT
    SSOT as well, and both of its sinks key idempotency on the availability clock:

    * the decision journal raises ``DecisionJournalConflict`` for identical content presented with a
      DIFFERENT ``available_at`` — an explicit Slice-11 decision (``decision_journal.record``:
      "identical content presented with a DIFFERENT availability is still a replay divergence");
    * the 09 event folds all four clocks into ``event_id`` while ``(source, source_sequence)`` is
      ``("manage", decision_id)`` UNIQUE, so a later clock yields a new id under a taken sequence.

    A wall-clock anchor therefore turns EVERY crash-retry of the same decision into a recorded
    divergence (error log + a ``manage.decision_divergence`` event), which both re-creates the flood
    the intra-frame suppression removed AND destroys divergence as a crash-replay detector — a real
    divergence would be indistinguishable from routine clock drift. The kill path can defer only
    because its anchor (``kill_exit.tripped_at``) is DURABLE and immutable within the episode, so a
    retry reproduces the same value; no equivalent durable "the stop became this at" instant exists on
    ``OpenProtectedPosition`` today.

    NOTE ``test_manage_tick_recording_is_idempotent_across_a_crash_resume`` re-runs with the SAME
    ``now``, so ``max(watermark, now)`` collapses to the watermark there — it would NOT catch this
    regression. This test pins the two conflict behaviours the generalization would trip.
    """
    from auto_trade.storage.decision_journal import DecisionJournalConflict

    assembled, intent, _coid, _ep = _open_bracketed_position(tmp_path)
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, 61000.0))
    _recording_pipeline(assembled).run_once(_WATERMARK)

    record = assembled.decision_journal.records()[0]
    assert record.available_at == record.observed_at  # replay-stable: the frame watermark

    # (1) content SSOT: a later availability under the same decision_id is a DIVERGENCE, not a no-op.
    with pytest.raises(DecisionJournalConflict, match="different available_at"):
        assembled.decision_journal.record(
            replace(record, available_at=record.available_at + timedelta(seconds=20))
        )

    # (2) 09 index: the clock is inside event_id, and the source sequence is already taken.
    event = [
        e for e in assembled.event_ledger.events() if e.event_type == "manage.decision"
    ][0]
    deferred = build_event(
        event_type=event.event_type,
        source=event.source,
        source_sequence=event.source_sequence,
        payload=dict(event.payload),
        event_time=event.event_time,
        observed_at=event.observed_at,
        ingested_at=event.ingested_at,
        available_at=event.available_at + timedelta(seconds=20),
        schema_version=event.schema_version,
        decision_id=event.decision_id,
        position_id=event.position_id,
        frame_id=event.frame_id,
        policy_version=event.policy_version or None,
    )
    assert deferred.event_id != event.event_id  # availability is part of the identity
    with pytest.raises(EventConflict, match="source sequence"):
        assembled.event_ledger.append(deferred)


def test_a_chartered_position_folds_its_conformance_trough_without_error(tmp_path) -> None:
    # S9 소비 계약 lock (S0 재발 방지 — 검수 실사고): the app fold path once read
    # ``position.position_id`` off ``OpenProtectedPosition`` (no such attribute) — the AttributeError
    # recurred INSIDE its own except handler and aborted the protective tick for every CHARTERED
    # position, a cohort no app test covered (every fixture ran charter-less -> the block never
    # executed). This test stamps a real charter, runs the REAL ``run_once`` lane, and asserts the
    # tick survived AND the trough actually landed (producer + consumer, one assertion pair).
    assembled, intent, _, _ = _open_bracketed_position(tmp_path)
    _attach_target_charter(assembled, intent, second_entry="NONE")
    store_path = assembled.effect_store._path
    assembled.snapshot_registry.publish(_mark_snapshot(intent.symbol, _safe_hold_mark(assembled)))

    report = _manage_pipeline(assembled).run_once(_WATERMARK)

    assert report.position_errors == ()
    connection = sqlite3.connect(store_path)
    try:
        row = connection.execute(
            "SELECT conformance_trough FROM shadow_account_positions"
        ).fetchone()
    finally:
        connection.close()
    assert row is not None and row[0] is not None
    assert -1.0 <= row[0] <= 1.0


def test_stale_in_flight_exit_is_swept_not_failed_open(tmp_path) -> None:
    """M10 stale-exit recovery sweep (T4 투어 2026-08-05): 보호창을 넘긴 CLAIMED+PREPARED reduce
    orphan 은 종전엔 게이트가 fail-open 만 했다("sweep 이 없다") — 이제 lifecycle facts 를 만들
    때 orphan 을 DENIED 로 봉인하고 no-pending 사실을 낸다. 봉인된 orphan 은 같은 idempotency
    key 가 재발화해도 resume 게이트(DENIED→denied)에서 끊겨 이중 청산이 불가능하다."""
    import sqlite3 as _sq
    from datetime import timedelta as _td

    from auto_trade.execution.approval import ApprovalContext
    from auto_trade.execution.models import ManagementApproval, OrderAction, PositionRef
    from auto_trade.execution.models import build_reduce_order
    from auto_trade.storage.effect_store import EffectState

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _recording_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]

    reduce_coid = "mng-reduce:stale-orphan"
    approval = ManagementApproval(
        management_approval_id=f"reduce-{reduce_coid}",
        position_ref=PositionRef(
            scenario_id=position.scenario_id,
            leg_id=position.leg_id,
            symbol=position.symbol,
            side=position.position_side,
        ),
        action=OrderAction.REDUCE,
        quantity=position.open_quantity * 0.5,
        close_position=False,
        stop_price=None,
        take_profit_price=None,
        issued_at=_WATERMARK,
        expires_at=_WATERMARK + _td(minutes=5),
    )
    order = build_reduce_order(
        approval,
        position.entry_projection,
        client_order_id=reduce_coid,
        close_reason="manage:partial_exit",
    )
    assembled.effect_store.prepare_management(order)
    lease = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _WATERMARK, _td(minutes=10)
    )
    context = ApprovalContext(
        now=_WATERMARK,
        portfolio_version=order.portfolio_version,
        reservation_version=order.reservation_version,
        bracket_version=order.bracket_version,
        health_version=order.health_version,
        kill_epoch=order.kill_epoch,
        kill_entries=False,
    )
    assert assembled.effect_store.claim(order, context, lease).acquired

    # 보호창(pipeline._protection_expiry)보다 오래된 claim 으로 backdate — orphan 상태 재현
    stale_at = _WATERMARK - pipeline._protection_expiry - _td(minutes=5)
    with _sq.connect(assembled.effect_store._path) as connection:
        connection.execute(
            "UPDATE effect_outbox SET claimed_at = ? WHERE client_order_id = ?",
            (stale_at.isoformat(), reduce_coid),
        )

    facts, _revision = pipeline._lifecycle_pending(
        position,
        frame_id="sweep-frame",
        observed_at=_WATERMARK,
        now=_WATERMARK,
        bars_held=0,
        has_unknown_orders=False,
        lease=lease,
    )

    assert facts.exit_pending is False  # 봉인 후 사실은 no-pending
    assert (
        assembled.effect_store.outbox_state(reduce_coid) is EffectState.DENIED
    )  # orphan 은 영구 봉인 — resume fill 불가
    # lease 없이(레거시 호출) 는 봉인하지 않고 종전 거동(사실 그대로) 유지
    facts_again, _ = pipeline._lifecycle_pending(
        position,
        frame_id="sweep-frame-2",
        observed_at=_WATERMARK,
        now=_WATERMARK,
        bars_held=0,
        has_unknown_orders=False,
    )
    assert facts_again.exit_pending is False  # 이미 봉인됐으므로 pending 자체가 없다


def test_protective_eval_gap_predicate_branches(tmp_path) -> None:
    """re-arm gap guard 입력(2026-08-05): 행 없음=신생(무-gap) · 최신=무-gap · 2스텝 초과=gap ·
    미지 cadence=fail-soft 무-gap. 워터마크 행이 cadence 를 자기서술하므로 파이프라인 간
    timeframe 주입 없이 판정한다."""
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]
    position_id = pipeline._position_id(position)

    assert pipeline._protective_eval_gap_exists(position, _WATERMARK) is False  # 행 없음

    assembled.effect_store.advance_protective_eval_watermark(
        position_id, "3m", _WATERMARK - timedelta(seconds=90)
    )
    assert pipeline._protective_eval_gap_exists(position, _WATERMARK) is False  # 1스텝 안

    assembled.effect_store.advance_protective_eval_watermark(
        position_id, "3m", _WATERMARK - timedelta(seconds=90)
    )
    late = _WATERMARK + timedelta(seconds=2 * 180 + 100)  # lag > 2×180s
    assert pipeline._protective_eval_gap_exists(position, late) is True

    import sqlite3 as _sq
    with _sq.connect(assembled.effect_store._path) as connection:
        connection.execute(
            "UPDATE protective_eval_watermarks SET timeframe = ? WHERE position_id = ?",
            ("weird", position_id),
        )
    assert pipeline._protective_eval_gap_exists(position, late) is False  # 미지 cadence fail-soft


def test_rearm_defers_while_exit_eval_gap_unconsumed(tmp_path) -> None:
    """T4 codex S1-2 봉합: 미소진 exit-eval hole 이 증명되는 동안 supersede 를 DEFER — 구 STOP 이
    살아남아 gap 봉의 관통 판정자가 보존된다. hole 소진 후 같은 re-arm 은 그대로 진행."""
    from types import SimpleNamespace as _NS

    from auto_trade.execution.models import ManagementApproval, OrderAction, PositionRef
    from auto_trade.position.intent import BracketSupersede, RearmDirective, SupersedeScope

    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]
    position_id = pipeline._position_id(position)
    lease = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _WATERMARK, timedelta(minutes=5)
    )

    # 미소진 hole: 워터마크가 1시간 전 봉에 동결
    assembled.effect_store.advance_protective_eval_watermark(
        position_id, "3m", _WATERMARK - timedelta(hours=1)
    )
    live_legs_before = [
        leg.projection.client_order_id
        for leg in position.protective_legs
        if not leg.projection.terminal
    ]

    approval = ManagementApproval(
        management_approval_id="mnga-gap-rearm",
        position_ref=PositionRef(
            scenario_id=position.scenario_id,
            leg_id=position.leg_id,
            symbol=position.symbol,
            side=position.position_side,
        ),
        action=OrderAction.PROTECT,
        quantity=None,
        close_position=True,
        stop_price=61000.0,
        take_profit_price=None,
        issued_at=_WATERMARK,
        expires_at=_WATERMARK + timedelta(minutes=5),
    )
    directive = RearmDirective(
        approval=approval,
        supersede=BracketSupersede(
            reason="gap-guard test rearm",
            residual_quantity=position.open_quantity,
            full_close=False,
            scope=SupersedeScope.STOP_LEG_ONLY,
        ),
    )
    plan = _NS(decision=_NS(idempotency_key="gap-rearm-key"))

    outcome = pipeline._rearm(plan, position, directive, 63000.0, lease, _WATERMARK)
    assert outcome.rearmed is False  # DEFER
    for coid in live_legs_before:
        projection = assembled.effect_store.read_projection(coid)
        assert not projection.terminal  # 구 STOP 생존 — 관통 판정자 보존

    # hole 소진(워터마크 최신화) 후엔 같은 re-arm 이 진행된다
    assembled.effect_store.advance_protective_eval_watermark(
        position_id, "3m", _WATERMARK - timedelta(seconds=90)
    )
    outcome2 = pipeline._rearm(plan, position, directive, 63000.0, lease, _WATERMARK)
    assert outcome2.rearmed is True


def test_gap_predicate_rowless_position_bounds_by_leg_activation(tmp_path) -> None:
    """grok REFUTE S1(2026-08-05): 워터마크 행이 영영 안 생긴(성공 no-trigger 런 0) 장기
    포지션은 '행 없음=무-gap' 가정의 맹점이었다 — 행이 없으면 최초 레그 활성 시각으로
    바운드한다(exit 레인 _resume_from 과 동일 앵커)."""
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]

    # 행 없음 + 활성 최근 → 무-gap (기존 신생 거동 유지)
    assert pipeline._protective_eval_gap_exists(position, _WATERMARK) is False
    # 행 없음 + 활성이 2×step(=2×180s) 초과 과거 → gap
    late = _WATERMARK + timedelta(seconds=2 * 180 + 60)
    assert pipeline._protective_eval_gap_exists(position, late) is True


def test_boot_rearm_defers_on_gap_but_arms_an_orphan_immediately(tmp_path) -> None:
    """grok REFUTE S1(2026-08-05): boot supersede 도 같은 클래스 — 살아있는 구 STOP 이 있고
    미소진 hole 이면 DEFER(구 STOP 이 보호+판정자 유지), 고아(살아있는 STOP 0)는 취소할
    판정자가 없으므로 gap 이어도 즉시 무장(지연=무보호 연장 방지)."""
    assembled, _intent, _coid, _ep = _open_bracketed_position(tmp_path)
    pipeline = _manage_pipeline(assembled)
    position = assembled.effect_store.read_open_protective_positions()[0]
    position_id = pipeline._position_id(position)
    lease = assembled.ownership_store.acquire(
        "effect-outbox", _ENTRY_LEASE_OWNER_ID, _WATERMARK, timedelta(minutes=5)
    )
    assembled.effect_store.advance_protective_eval_watermark(
        position_id, "3m", _WATERMARK - timedelta(hours=2)
    )
    assert pipeline._has_live_stop_leg(position) is True

    before = {
        leg.projection.client_order_id for leg in position.protective_legs
    }
    pipeline._boot_arm_stop(position, 61000.0, lease, _WATERMARK)
    position_after = assembled.effect_store.read_open_protective_positions()[0]
    after = {
        leg.projection.client_order_id
        for leg in position_after.protective_legs
        if not leg.projection.terminal
    }
    assert before <= after  # 구 레그 생존(취소 0) — DEFER 됨
    assert not any(coid.startswith("mng-protect:boot-rearm:") for coid in after - before)

    # 고아 재현: 살아있는 STOP 레그가 없는 포지션 뷰 → 같은 gap 에서도 즉시 무장
    from dataclasses import replace as _rp

    orphan_legs = tuple(
        _rp(leg, projection=_rp(leg.projection, status=ExecutionStatus.CANCELED))
        for leg in position_after.protective_legs
    )
    orphan_view = _rp(position_after, protective_legs=orphan_legs)
    assert pipeline._has_live_stop_leg(orphan_view) is False
    pipeline._boot_arm_stop(orphan_view, 61000.0, lease, _WATERMARK)
    rearmed = assembled.effect_store.read_open_protective_positions()[0]
    live_now = {
        leg.projection.client_order_id
        for leg in rearmed.protective_legs
        if not leg.projection.terminal
    }
    assert any(coid.startswith("mng-protect:boot-rearm:") for coid in live_now)


def _m3_window(*, high: float, low: float, close: float, bars: int = None):
    """A full confirmed M3 suffix ending at the watermark (``_closed_candles`` needs the whole one).

    The LAST bar carries the favorable wick; every earlier bar is flat and unremarkable, so the
    assertion below can only be satisfied by the wick, never by the filler.
    """
    from auto_trade.position.evidence import MANAGE_CANDLE_WINDOW_BARS

    count = bars or MANAGE_CANDLE_WINDOW_BARS
    series = []
    for index in range(count):
        end = _WATERMARK - timedelta(minutes=3 * (count - 1 - index))
        last = index == count - 1
        series.append(
            CandleBar(
                open_time=end - timedelta(minutes=3),
                close_time=end,
                open=close,
                high=high if last else close,
                low=low if last else close,
                close=close,
                volume=10.0,
            )
        )
    return tuple(series)


def test_the_favorable_peak_reads_the_confirmed_bars_not_only_the_sampled_mark(tmp_path):
    """관측 비대칭 봉합 (2026-08-11): 이익 쪽도 손실 쪽과 **같은 가격 경로**로 재야 한다.

    보호 스톱은 확정봉의 low/high 로 결판난다(``execute/shadow.py`` — 봉 안 꼬리 하나면 손실이
    실현된다). 그런데 ``max_favorable_r`` 은 스캔이 45초마다 발행하는 mark 점표본의 최댓값만으로
    만들어졌다. 두 축을 다른 경로로 재면 모든 트레일이 늦는다 — peak 이 트레일의 proof 문턱을
    쥐고 있으므로, 스캔과 스캔 사이에 일어난 유리한 이탈은 **존재한 적 없는 일**이 된다.

    같은 확정봉을 접으면 그 비대칭이 사라진다. 룩어헤드가 아니다: 스톱 레인이 판정하는 바로 그
    워터마크 절단 확정봉이다.
    """
    assembled, intent, _client_order_id, _ = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    assert position.position_side is Side.LONG  # 전제: 이 픽스처는 LONG 이다

    mark = 67000.0
    wick_high = 69000.0  # 스캔이 한 번도 보지 못한 유리한 이탈
    assembled.snapshot_registry.publish(
        _mark_snapshot(
            intent.symbol,
            mark,
            extra_candles={
                Timeframe.M3: _m3_window(high=wick_high, low=66000.0, close=mark)
            },
        )
    )

    _manage_pipeline(assembled).run_once(_EXIT_NOW)

    peak = assembled.effect_store.read_open_protective_positions()[0].peak_favorable_price
    assert peak == pytest.approx(wick_high), (
        "peak 이 mark 점표본에 머물렀다 — 확정봉의 유리한 극값이 접히지 않았다"
    )


def test_a_favorable_excursion_from_before_the_entry_fill_is_not_this_positions_mfe(tmp_path):
    """진입 **전** 이탈은 이 포지션의 MFE 가 아니다.

    manage suffix 는 140 M3봉 = 약 7시간이라, 그 위의 극값을 그대로 접으면 포지션이 존재하지도
    않던 시간의 가격을 MFE 로 크레딧하게 된다. MFE 는 트레일의 proof 문턱을 쥐고 있으므로 그건
    겪은 적 없는 이탈로 스톱을 조이는 것이다 — 진입 체결(``first_fill_at``) 이후 **열린** 봉만 센다
    (체결에 걸친 봉은 고가가 진입 전에 찍혔을 수 있으므로 통째로 버린다 = fail-closed).
    """
    assembled, intent, _client_order_id, _ = _open_bracketed_position(tmp_path)
    mark = 67000.0
    stale_high = 69000.0  # 진입 전 구간에서만 발생한 이탈

    window = list(_m3_window(high=mark, low=66000.0, close=mark))
    # 가장 오래된 봉(= 진입보다 한참 전)에만 유리한 꼬리를 둔다.
    window[0] = replace(window[0], high=stale_high)
    assembled.snapshot_registry.publish(
        _mark_snapshot(intent.symbol, mark, extra_candles={Timeframe.M3: tuple(window)})
    )

    _manage_pipeline(assembled).run_once(_EXIT_NOW)

    peak = assembled.effect_store.read_open_protective_positions()[0].peak_favorable_price
    assert peak == pytest.approx(mark), (
        f"진입 전 이탈 {stale_high} 이 MFE 로 새어 들어왔다 (peak={peak})"
    )


def test_declared_htf_flip_disqualifier_reads_the_frames_own_trend_facts(
    tmp_path, monkeypatch, caplog
) -> None:
    """2026-09-05: the BM1-declared ``trend_alignment_ended`` (1h EMA20/50 order) is judged on the
    coherent frame's own H1 trend facts — the manage tick now consumes the structure organ the market
    view already reads, in its HELD form (the flipped order must also stand on the prior closed bar).
    A LONG whose 1h stack has turned DOWN full-exits; the same position with an UP stack (the premise
    still holds), an ambiguous stack (order and slope disagree) or an unconfirmed flip holds. A5's
    ``htf_trend_bias_flipped`` additionally needs A5's separation floor, which a one-bar H1 window
    cannot supply an ATR for — so it stays UNEVALUABLE here (locked in test_disqualifiers.py).
    """
    from dataclasses import replace as _replace

    from auto_trade.position.disqualifiers import DisqualifierConfig
    from auto_trade.market_data.models import TrendFacts

    def _h1_snapshot(symbol, *, fast, slow, slope, prior=None):
        h1 = CandleBar(
            open_time=BASE - timedelta(hours=1),
            close_time=BASE,
            open=64000.0,
            high=64100.0,
            low=63900.0,
            close=64000.0,
            volume=10.0,
        )
        base = _mark_snapshot(symbol, 64500.0, extra_candles={Timeframe.H1: (h1,)})
        facts = TrendFacts(
            ema_periods=(20, 50),
            ema_values=(fast, slow),
            prior_ema_values=(fast, slow) if prior is None else prior,
            slope_lookback=14,
            slope_atr_per_bar=slope,
        )
        return _replace(base, trend_facts={Timeframe.H1: facts})

    def _run(snapshot, subdir, label="trend_alignment_ended"):
        # Each case composes its OWN runtime directory: the first case flattens its position, and a
        # second composition over the same durable stores would inherit that history.
        assembled, intent, _coid, _ = _open_bracketed_position(tmp_path / subdir)
        stored = assembled.scenario_store.active_scenarios(BASE)[0]
        tweaked = _replace(
            stored,
            candidate=_replace(
                stored.candidate,
                thesis_plan=_replace(stored.candidate.thesis_plan, disqualifiers=(label,)),
            ),
        )
        assembled.snapshot_registry.publish(snapshot(intent.symbol))
        pipeline = _manage_pipeline(
            assembled, disqualifier_config=DisqualifierConfig(min_dwell_bars=0)
        )
        monkeypatch.setattr(
            pipeline._scenario_store,
            "active_scenarios",
            lambda now, include_scenario_ids=None: (tweaked,),
        )
        with caplog.at_level("INFO", logger="auto_trade.app.manage_execution"):
            report = pipeline.run_once(_WATERMARK)
        assert report.position_errors == ()
        return report, assembled

    # (1) the 1h stack turned DOWN (fast < slow, negative slope) against the LONG -> P1 full exit
    report, assembled = _run(
        lambda s: _h1_snapshot(s, fast=63800.0, slow=64200.0, slope=-0.4), "flipped"
    )
    assert report.flattened == 1
    assert "thesis_disqualifier_fired" in caplog.text
    assert assembled.effect_store.read_shadow_account().open_positions == ()
    assembled.close()
    caplog.clear()

    # (2) the premise still holds (UP stack) -> no flatten
    report, assembled = _run(
        lambda s: _h1_snapshot(s, fast=64200.0, slow=63800.0, slope=0.4), "aligned"
    )
    assert report.flattened == 0 and report.open_positions == 1
    assembled.close()

    # (3) an ambiguous stack (order DOWN, slope UP) -> structure None -> abstain, no flatten
    report, assembled = _run(
        lambda s: _h1_snapshot(s, fast=63800.0, slow=64200.0, slope=0.4), "ambiguous"
    )
    assert report.flattened == 0 and report.open_positions == 1
    assembled.close()

    # (4) the flip is FRESH (prior closed bar still UP) -> not held -> abstain, no flatten
    report, assembled = _run(
        lambda s: _h1_snapshot(
            s, fast=63800.0, slow=64200.0, slope=-0.4, prior=(64200.0, 63800.0)
        ),
        "unheld",
    )
    assert report.flattened == 0 and report.open_positions == 1
    assembled.close()

    # (5) A5's label on the same held flip: a one-bar H1 window yields no ATR -> separation unknown
    #     -> UNEVALUABLE -> no flatten (the floor is part of A5's inverse, not decoration)
    report, assembled = _run(
        lambda s: _h1_snapshot(s, fast=63800.0, slow=64200.0, slope=-0.4),
        "a5_no_atr",
        label="htf_trend_bias_flipped",
    )
    assert report.flattened == 0 and report.open_positions == 1
    assembled.close()
