"""P2-D0-b — every 06 verdict is durable BEFORE it surfaces, on both lanes.

The gap this closes (audit §4.3): an entry deny left a cell-grained ``binding_telemetry`` row with no
join keys and no sizing evidence, and the whole 08 ADD lane — deny AND "inputs absent" — left only a
``logger.info``. That is why the 2026-07-26 ADD-starvation diagnosis had to count
``no_addable_quantity`` refusals by grepping stdout (396 per that campaign's report — a log count, not
a stored one) and still could not say WHICH budget was empty.

What is asserted here:

1. Both lanes record ``allowed`` / ``deny``, and the ADD lane records its typed ``no_inputs`` causes —
   the states that previously vanished.
2. A denial that never reached sizing carries NO candidate map, while one that died inside the
   min-combine carries the map AND the winner: ``no_addable_quantity`` now names the empty cap
   (``trade_risk`` vs ``symbol_notional`` — the two live shapes of that reason).
3. The capture is fail-soft and the judgment is byte-identical with, without, and against a broken
   store (the risk decision may not move by one field because evidence is being written).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.app.entry_service import EntryPreparationAction, EntryPreparationService
from auto_trade.app.manage_execution import ManageExecutionPipeline
from auto_trade.research.learn.risk_decisions import (
    RiskLane,
    RiskVerdict,
    SqliteRiskDecisionStore,
)
from auto_trade.position.payoff import PayoffConfig
from auto_trade.market_data.models import OrderBookSnapshot
from auto_trade.risk.management import evaluate_management_intent
from auto_trade.risk.models import PositionRisk, RiskLimits
from auto_trade.risk.sizing import SizingTrace
from auto_trade.strategies.models import Side

from tests.auto_trade.app.test_entry_service import CalibrationStoreSpy, EffectStoreSpy
from tests.auto_trade.app.test_manage_add_execution import (
    _ADD_LIMITS,
    _ADD_MARK,
    _ADD_NOW,
    _FakeCalibration,
    _add_intent,
    _lease,
    _publish_mark,
    _open_bracketed_position,
    _FixtureClockSource,
    _FutureDepth,
)
from tests.auto_trade.risk.test_engine import (
    NOW,
    _add_intent as _entry_add_intent,
    _bracket,
    _edge,
    _feasibility,
    _intent,
    _portfolio,
)
from tests.auto_trade.risk.test_management_intent import (
    _edge as _add_edge,
    _feasibility as _add_feasibility,
    _bracket as _add_bracket,
    _intent as _mng_intent,
    _portfolio as _add_portfolio,
    _position as _add_position,
    _position_risk,
)
from auto_trade.app.bootstrap import _ENTRY_LEASE_OWNER_ID


# ============================ entry lane =====================================


def _entry_service(store, *, effect_store=None):
    return EntryPreparationService(
        effect_store=effect_store or EffectStoreSpy([], []),
        calibration_store=CalibrationStoreSpy(_edge(), []),
        risk_decision_store=store,
    )


def _prepare(service, **overrides):
    values = dict(
        intent=_intent(),
        feasibility=_feasibility(),
        portfolio=_portfolio(),
        bracket=_bracket(),
        limits=RiskLimits(),
        now=NOW,
    )
    values.update(overrides)
    return service.prepare(**values)


def test_entry_allowed_verdict_is_durable_with_join_keys_and_binding_winner(tmp_path) -> None:
    store = SqliteRiskDecisionStore(tmp_path / "risk_decisions.sqlite3")

    result = _prepare(_entry_service(store))

    assert result.action is EntryPreparationAction.PREPARED
    row = store.records()[0]
    assert (row.lane, row.verdict) == (RiskLane.ENTRY, RiskVerdict.ALLOWED)
    assert row.reasons == ()
    # Join closure (§4.3): the row joins upstream to the scan/scenario and downstream to the effect.
    intent = _intent()
    approval = result.decision.approval
    assert (row.intent_id, row.decision_id, row.scenario_id, row.leg_id) == (
        intent.intent_id,
        intent.decision_id,
        intent.scenario_id,
        intent.leg_id,
    )
    assert row.intent_payload_digest == intent.payload_digest
    assert row.approval_id == approval.approval_id
    assert row.reservation_id == approval.reservation_id
    assert row.symbol == intent.symbol and row.cell_key == intent.cell_key
    # Sizing evidence: the approved numbers and the winning cap(s) the approval itself declares.
    assert row.quantity == pytest.approx(approval.quantity)
    assert row.notional == pytest.approx(approval.notional)
    assert row.risk_cash == pytest.approx(approval.risk_cash)
    assert row.leverage == pytest.approx(approval.leverage)
    assert row.initial_margin == pytest.approx(approval.initial_margin)
    assert row.bindings == approval.constraint_bindings
    assert row.sizing_outcome == "resolved"
    assert set(row.bindings) <= set(row.sizing_candidates)
    assert row.arming_state == "armed_tiered"
    assert row.policy_version == approval.policy_version
    # PIT: the judgment clock, not a fresh wall clock.
    assert row.evaluated_at == NOW


def test_entry_deny_before_sizing_records_reasons_and_no_candidate_map(tmp_path) -> None:
    store = SqliteRiskDecisionStore(tmp_path / "risk_decisions.sqlite3")

    result = _prepare(_entry_service(store), portfolio=_portfolio(kill=True))

    assert result.action is EntryPreparationAction.RISK_DENIED
    row = store.records()[0]
    assert row.verdict is RiskVerdict.DENY
    assert "kill_entries" in row.reasons
    assert row.reasons == result.decision.reasons  # the FULL list, never the first only
    # The eligibility phase denied, so the min-combine never ran: an empty map means exactly that.
    assert row.sizing_outcome is None
    assert dict(row.sizing_candidates) == {}
    assert row.bindings == ()
    assert row.quantity is None and row.approval_id is None


def test_entry_deny_inside_the_min_combine_names_the_binding_cap(tmp_path) -> None:
    store = SqliteRiskDecisionStore(tmp_path / "verdicts.sqlite3")
    # An ADD leg whose symbol already carries its whole notional allowance: the eligibility phase
    # passes (own-setup attribution) and the MIN-COMBINE is what refuses — the shape that used to
    # return a bare reason string with its candidate map discarded.
    existing = PositionRisk(
        "position-1", "BTCUSDT", Side.LONG, 10.0, 100.0, 100.0, 99.0, 10, "btc-beta"
    )
    result = _prepare(
        _entry_service(store),
        intent=_entry_add_intent(),
        portfolio=_portfolio(positions=(existing,)),
        limits=RiskLimits(max_symbol_notional_fraction=0.10),
    )

    assert result.action is EntryPreparationAction.RISK_DENIED
    row = store.records()[0]
    # The reason string alone under-explains here: a fully consumed symbol allowance leaves a ZERO
    # notional cap, which the leverage/buffer solver then reports as ``liquidation_buffer_unavailable``.
    # The candidate map adds what the reason omits — ``symbol_notional`` was the empty cap.
    # Causal boundary (S2-1): the binding is the cause here ONLY because its value is 0. Under the
    # same reason with a POSITIVE binding the cause would be the solver, not that cap, and the
    # binding would be context only — ``sizing_outcome`` owns the cause in every case.
    assert row.reasons == ("liquidation_buffer_unavailable",)
    assert row.sizing_outcome == "liquidation_buffer_unavailable"
    assert "symbol_notional" in row.bindings
    assert row.sizing_candidates["symbol_notional"] == pytest.approx(0.0)
    assert row.sizing_candidates["trade_risk"] > 0  # the caps that were NOT the problem
    assert "margin_capacity" not in row.sizing_candidates  # died before the margin candidate


def test_entry_allowed_row_is_written_after_the_effect_prepare(tmp_path) -> None:
    """codex S1: the evidence commit must not sit between the judgment and the durable effect."""
    store = SqliteRiskDecisionStore(tmp_path / "verdicts.sqlite3")

    class OrderingSpy(EffectStoreSpy):
        rows_seen_at_prepare = None

        def prepare(self, order, reservation):
            OrderingSpy.rows_seen_at_prepare = store.count()
            return super().prepare(order, reservation)

    result = _prepare(_entry_service(store, effect_store=OrderingSpy([], [])))

    assert result.action is EntryPreparationAction.PREPARED
    assert OrderingSpy.rows_seen_at_prepare == 0  # nothing written before the effect
    assert store.count() == 1  # …and written right after it
    assert store.records()[0].verdict is RiskVerdict.ALLOWED


def test_entry_deny_row_is_written_although_no_effect_is_ever_prepared(tmp_path) -> None:
    # The deny keeps the "durable before it surfaces" contract: it delays nothing (no downstream work).
    store = SqliteRiskDecisionStore(tmp_path / "verdicts.sqlite3")
    spy = EffectStoreSpy([], [])

    result = _prepare(
        _entry_service(store, effect_store=spy), portfolio=_portfolio(kill=True)
    )

    assert result.action is EntryPreparationAction.RISK_DENIED
    assert spy.calls == []  # prepare never ran
    assert [row.verdict for row in store.records()] == [RiskVerdict.DENY]


def test_entry_availability_follows_a_book_received_after_the_judgment(tmp_path) -> None:
    """codex S0: a verdict informed by a later book must not be stamped as known earlier."""
    store = SqliteRiskDecisionStore(tmp_path / "verdicts.sqlite3")
    late = NOW + timedelta(seconds=5)

    _prepare(_entry_service(store), book_received_at=late)
    _prepare(_entry_service(store), book_received_at=NOW - timedelta(seconds=1))

    rows = store.records()
    assert rows[0].evaluated_at == NOW and rows[0].available_at == late
    # An EARLIER book cannot pull availability below the judgment clock (max, not assignment).
    assert rows[1].available_at == NOW


def test_entry_pipeline_threads_the_decision_books_receive_clock(tmp_path) -> None:
    # End of the wiring: the pipeline's feasibility depth is what bounds the row's availability.
    from tests.auto_trade.app.test_entry_execution import (
        NOW as PIPE_NOW,
        _build as _build_entry_harness,
        _deep_book,
    )

    late = PIPE_NOW + timedelta(seconds=5)
    harness = _build_entry_harness(
        tmp_path, depth_books=[_deep_book(received_at=late), _deep_book()]
    )
    store = SqliteRiskDecisionStore(tmp_path / "verdicts.sqlite3")
    harness.pipeline._entry_service._risk_decision_store = store

    harness.pipeline.run_once(PIPE_NOW)

    rows = store.records(lane=RiskLane.ENTRY)
    assert len(rows) == 1
    assert rows[0].evaluated_at == late
    assert rows[0].available_at == late


def test_entry_verdict_capture_never_changes_or_breaks_the_decision(tmp_path) -> None:
    class BrokenStore:
        def __init__(self):
            self.calls = 0

        def record(self, record):
            self.calls += 1
            raise RuntimeError("disk gone")

    broken = BrokenStore()
    untraced = _prepare(_entry_service(None))
    traced = _prepare(_entry_service(broken))
    stored = _prepare(
        _entry_service(SqliteRiskDecisionStore(tmp_path / "risk_decisions.sqlite3"))
    )

    assert broken.calls == 1  # the sink was called and its fault swallowed
    # Byte-identical judgment across "no capture" / "capture raised" / "capture stored".
    for other in (traced, stored):
        assert other.action is untraced.action
        assert other.decision == untraced.decision
        assert other.order == untraced.order


# ============================ ADD lane: the empty cap ========================


def _evaluate_add(**overrides):
    """Run the REAL blended ADD evaluator with a trace attached."""
    trace = SizingTrace()
    kwargs = dict(
        intent=_mng_intent(),
        position=_add_position(),
        edge=_add_edge(),
        feasibility=_add_feasibility(),
        portfolio=_add_portfolio(),
        bracket=_add_bracket(),
        limits=RiskLimits(),
        now=NOW,
    )
    kwargs.update(overrides)
    return evaluate_management_intent(**kwargs, sizing_trace=trace), trace


def test_no_addable_quantity_from_an_exhausted_per_trade_r_names_trade_risk() -> None:
    # The reproduction of the live case: open risk 20 * |100-95| = 100 == per-trade R, so the blended
    # position already owns its whole budget. Pre-trace this was an unattributable string.
    decision, trace = _evaluate_add(
        intent=_mng_intent(add_band=(96.0, 100.0)),
        position=_add_position(open_quantity=20.0, current_stop=95.0),
        portfolio=_add_portfolio(
            positions=(_position_risk(quantity=20.0, stop_price=95.0),)
        ),
    )

    assert not decision.allowed and "no_addable_quantity" in decision.reasons
    assert trace.outcome == "no_addable_quantity"
    # BOTH per-trade budgets are empty here and the row says so: the same open risk that fills the
    # per-trade R also fills the group R (one setup, one budget). Naming both is the honest answer —
    # a single-winner claim would hide the second empty cap.
    assert set(trace.bindings) == {"trade_risk", "group_budget"}
    assert trace.candidates["trade_risk"] == pytest.approx(0.0)
    assert trace.candidates["symbol_notional"] > 0
    # Pre-margin refusal: the margin candidate had not been added yet, and that absence is the fact.
    assert "margin_capacity" not in trace.candidates


def test_no_addable_quantity_from_a_full_symbol_cap_names_symbol_notional() -> None:
    decision, trace = _evaluate_add(
        intent=_mng_intent(add_band=(99.5, 100.0)),
        position=_add_position(open_quantity=20.0, current_stop=99.0),
        portfolio=_add_portfolio(
            positions=(_position_risk(quantity=20.0, stop_price=99.0),)
        ),
        limits=RiskLimits(max_symbol_notional_fraction=0.20),
    )

    assert not decision.allowed and "no_addable_quantity" in decision.reasons
    assert trace.outcome == "no_addable_quantity"
    assert trace.bindings == ("symbol_notional",)
    assert trace.candidates["symbol_notional"] == pytest.approx(0.0)
    assert trace.candidates["trade_risk"] > 0


def test_an_allowed_add_traces_the_same_winner_the_approval_declares() -> None:
    decision, trace = _evaluate_add()

    assert decision.allowed
    assert trace.outcome == "resolved"
    assert trace.bindings == decision.approval.constraint_bindings
    assert set(trace.bindings) <= set(trace.candidates)


def test_the_add_evaluator_is_byte_identical_with_and_without_a_trace() -> None:
    with_trace, _ = _evaluate_add()
    without_trace = evaluate_management_intent(
        _mng_intent(),
        _add_position(),
        _add_edge(),
        _add_feasibility(),
        _add_portfolio(),
        _add_bracket(),
        RiskLimits(),
        NOW,
    )

    assert with_trace == without_trace


# ============================ ADD lane: through the pipeline =================


class _EmptyDepth:
    def depth(self, symbol, limit):
        return OrderBookSnapshot(
            last_update_id=1, bids=(), asks=(), received_at=_ADD_NOW
        )


class _RaisingDepth:
    def depth(self, symbol, limit):
        raise RuntimeError("transport down")


def _add_pipeline(assembled, store, *, book_source=None, calibration=True):
    return ManageExecutionPipeline(
        effect_store=assembled.effect_store,
        scenario_store=assembled.scenario_store,
        snapshot_source=assembled.snapshot_registry,
        book_source=_FixtureClockSource(
            book_source or _FutureDepth(assembled.source, _ADD_NOW), assembled),
        bracket_source=assembled.bracket_port,
        lease_store=assembled.ownership_store,
        lease_owner_id=_ENTRY_LEASE_OWNER_ID,
        limits=_ADD_LIMITS,
        payoff_config=PayoffConfig(),
        taker_fee_rate=0.0,
        latency_adverse_move_bps=0.0,
        calibration_store=_FakeCalibration() if calibration else None,
        portfolio_port=assembled.portfolio_store if calibration else None,
        risk_decision_store=store,
        add_admission=assembled.ticks._manage_pipeline._add_admission,
        knowledge_clock=assembled.ticks._exchange_clock.now,
    )


def _run(assembled, pipeline, intent):
    _publish_mark(assembled, _ADD_MARK, _ADD_NOW)
    return pipeline._execute_add(intent, _ADD_MARK, _lease(assembled), _ADD_NOW)


def test_pipeline_add_records_the_allowed_verdict_with_position_join(tmp_path) -> None:
    assembled, _entry, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    store = SqliteRiskDecisionStore(tmp_path / "verdicts.sqlite3")
    intent = _add_intent(position)

    assert _run(assembled, _add_pipeline(assembled, store), intent) is True

    rows = store.records(lane=RiskLane.ADD)
    assert [row.verdict for row in rows] == [RiskVerdict.ALLOWED]
    row = rows[0]
    assert row.intent_id == intent.manage_intent_id
    assert row.position_id == intent.position_id
    assert row.planned_add_leg_id == intent.planned_add_leg_id
    assert row.decision_id == intent.decision_id
    assert row.quantity is not None and row.quantity > 0
    assert row.sizing_outcome == "resolved"
    assert row.bindings and set(row.bindings) <= set(row.sizing_candidates)
    assert row.evaluated_at == _ADD_NOW


def test_pipeline_add_records_the_deny_verdict_that_used_to_be_a_log_line(tmp_path) -> None:
    assembled, _entry, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    store = SqliteRiskDecisionStore(tmp_path / "verdicts.sqlite3")
    # A band that straddles the live stop (62000) — F3 refuses the whole add.
    intent = _add_intent(position, add_band=(61000.0, 64500.0))

    assert _run(assembled, _add_pipeline(assembled, store), intent) is False

    row = store.records(lane=RiskLane.ADD)[0]
    assert row.verdict is RiskVerdict.DENY
    assert "add_band_crosses_stop" in row.reasons
    assert row.approval_id is None and row.quantity is None
    assert row.sizing_outcome is None  # refused before the min-combine


@pytest.mark.parametrize(
    "kwargs, expected_reason",
    [
        ({"book_source": _EmptyDepth()}, "depth_incomplete"),
        ({"book_source": _RaisingDepth()}, "depth_unavailable"),
        ({"calibration": False}, "add_lane_unwired"),
    ],
)
def test_pipeline_add_records_typed_no_inputs_causes(tmp_path, kwargs, expected_reason) -> None:
    assembled, _entry, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    store = SqliteRiskDecisionStore(tmp_path / "verdicts.sqlite3")
    intent = _add_intent(position)

    assert _run(assembled, _add_pipeline(assembled, store, **kwargs), intent) is False

    rows = store.records(lane=RiskLane.ADD)
    assert [row.verdict for row in rows] == [RiskVerdict.NO_INPUTS]
    assert rows[0].reasons == (expected_reason,)
    assert rows[0].position_id == intent.position_id
    assert dict(rows[0].sizing_candidates) == {}


@pytest.mark.parametrize(
    "band, position_id, expected_reason",
    [
        # The band is resolved against the fixture's live stop below; equality => zero risk unit.
        ("at_live_stop", None, "add_band_risk_per_unit_invalid"),
        (None, "position-does-not-exist", "position_gone"),
    ],
)
def test_pipeline_add_records_the_remaining_no_input_causes(
    tmp_path, band, position_id, expected_reason
) -> None:
    assembled, _entry, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    store = SqliteRiskDecisionStore(tmp_path / "verdicts.sqlite3")
    if band == "at_live_stop":
        stop = next(
            leg.stop_price for leg in position.protective_legs if leg.stop_price is not None
        )
        band = (stop - 100.0, stop)
    intent = _add_intent(position) if band is None else _add_intent(position, add_band=band)
    if position_id is not None:
        intent = replace(intent, position_id=position_id)

    assert _run(assembled, _add_pipeline(assembled, store), intent) is False

    rows = store.records(lane=RiskLane.ADD)
    assert [row.verdict for row in rows] == [RiskVerdict.NO_INPUTS]
    assert rows[0].reasons == (expected_reason,)


def test_add_availability_follows_a_depth_received_after_the_judgment(tmp_path) -> None:
    """codex S0 on the ADD lane: the sizing book can arrive after the tick clock."""
    from tests.auto_trade.app.test_manage_add_execution import _FutureDepth

    assembled, _entry, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    store = SqliteRiskDecisionStore(tmp_path / "verdicts.sqlite3")
    late = _ADD_NOW + timedelta(seconds=5)
    pipeline = _add_pipeline(
        assembled, store, book_source=_FutureDepth(assembled.source, late)
    )

    assert _run(assembled, pipeline, _add_intent(position)) is True

    row = store.records(lane=RiskLane.ADD)[0]
    assert row.evaluated_at == late
    assert row.available_at == late


def test_the_add_evaluator_alone_never_records_an_allowed_verdict(tmp_path) -> None:
    # The ordering contract at unit level (codex S1): 06's approval becomes durable only after the
    # caller has prepared the effect, so the evaluator itself must leave nothing behind on that path.
    assembled, _entry, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    store = SqliteRiskDecisionStore(tmp_path / "verdicts.sqlite3")
    pipeline = _add_pipeline(assembled, store)
    _publish_mark(assembled, _ADD_MARK, _ADD_NOW)

    allowed = pipeline._evaluate_add(_add_intent(position), position, _ADD_NOW)
    assert allowed is not None and allowed.allowed
    assert store.count() == 0

    denied = pipeline._evaluate_add(
        _add_intent(position, add_band=(61000.0, 64500.0)), position, _ADD_NOW
    )
    assert denied is not None and not denied.allowed
    assert [row.verdict for row in store.records()] == [RiskVerdict.DENY]


def test_pipeline_add_records_no_inputs_for_an_unprotected_position(tmp_path) -> None:
    # The live-common cause: no active STOP leg, so the ADD lane refuses to even build 06's inputs.
    assembled, _entry, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    store = SqliteRiskDecisionStore(tmp_path / "verdicts.sqlite3")
    intent = _add_intent(position)

    decision = _add_pipeline(assembled, store)._evaluate_add(
        intent, replace(position, protective_legs=()), _ADD_NOW
    )

    assert decision is None
    rows = store.records(lane=RiskLane.ADD)
    assert [row.reasons for row in rows] == [("position_unprotected",)]
    assert rows[0].verdict is RiskVerdict.NO_INPUTS


def test_pipeline_add_capture_fault_never_aborts_the_manage_tick(tmp_path) -> None:
    class BrokenStore:
        def __init__(self):
            self.calls = 0

        def record(self, record):
            self.calls += 1
            raise RuntimeError("disk gone")

    assembled, _entry, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    broken = BrokenStore()
    intent = _add_intent(position)

    # The ADD still fills: a protective/risk lane may not be held hostage by an evidence append.
    assert _run(assembled, _add_pipeline(assembled, broken), intent) is True
    assert broken.calls == 1


def test_pipeline_add_verdict_capture_is_idempotent_on_a_replayed_tick(tmp_path) -> None:
    assembled, _entry, _coid, _ep = _open_bracketed_position(tmp_path)
    position = assembled.effect_store.read_open_protective_positions()[0]
    store = SqliteRiskDecisionStore(tmp_path / "verdicts.sqlite3")
    intent = _add_intent(position, add_band=(61000.0, 64500.0))
    pipeline = _add_pipeline(assembled, store)

    assert _run(assembled, pipeline, intent) is False
    assert _run(assembled, pipeline, intent) is False

    # The same refusal at the same clock is ONE durable fact, not two.
    assert store.count() == 1


def test_the_runtime_wired_plane_captures_a_real_entry_tick_verdict(tmp_path) -> None:
    # End-to-end: the composed runtime's OWN plane (not an injected test store) holds the entry
    # verdict for the position the entry tick actually filled — the wiring reaches production paths.
    assembled, entry_intent, _coid, _ep = _open_bracketed_position(tmp_path)

    plane = assembled.risk_decision_store
    assert plane is not None
    rows = plane.records(lane=RiskLane.ENTRY, intent_id=entry_intent.intent_id)
    assert [row.verdict for row in rows] == [RiskVerdict.ALLOWED]
    assert rows[0].scenario_id == entry_intent.scenario_id
    assert rows[0].quantity is not None and rows[0].quantity > 0
    assert rows[0].bindings and set(rows[0].bindings) <= set(rows[0].sizing_candidates)


def test_bootstrap_wires_one_verdict_plane_into_both_lanes(tmp_path) -> None:
    from tests.auto_trade.app.test_shadow_e2e_smoke import _build

    assembled, _weapons, _transport = _build(tmp_path)

    assert assembled.risk_decision_store is not None
    assert (tmp_path / "risk_decisions.sqlite3").exists()
    # ONE plane, both lanes (no per-lane fork).
    assert (
        assembled.ticks._entry_pipeline._entry_service._risk_decision_store
        is assembled.risk_decision_store
    )
    assert (
        assembled.ticks._manage_pipeline._risk_decision_store
        is assembled.risk_decision_store
    )
