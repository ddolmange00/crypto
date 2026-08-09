"""The 06 verdict plane CONTRACT: three verdicts, join keys, candidate map, replay identity.

This plane is the denominator every later sizing/threshold campaign will read (why did an ADD never
happen? which cap was empty?), so its contract is asserted directly, not only through the lanes:

1. All THREE verdicts are storable and readable — ``allowed`` / ``deny`` / ``no_inputs``. The third
   exists because a lane that stops short of 06 previously vanished entirely.
2. A row cannot lie about its verdict: an allowed row must carry its approval identity and quantity,
   a refused row must carry reasons and NO approval (the ``RiskDecision`` contract, mirrored).
3. The min-combine candidate map + winner survive the return, and a binding must be one of the
   recorded candidates.
4. Replay is keyed on WHOLE-row content: a byte-identical re-record is a no-op, any divergence stays
   visible as a second row instead of being silently dropped.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.learn.risk_decisions import (
    RiskDecisionRecord,
    RiskLane,
    RiskVerdict,
    SqliteRiskDecisionStore,
)
from auto_trade.learn.capture_completeness import (
    CaptureStatus,
    SqliteCaptureCompletenessManifest,
)
from auto_trade.scenario.edge import CellKey
from auto_trade.strategy.models import Side


BASE = datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc)


def _cell_key() -> CellKey:
    return CellKey(strategy_id="A_pullback_swing", regime="trend", side=Side.LONG, style="swing")


def _record(**overrides) -> RiskDecisionRecord:
    payload = dict(
        lane=RiskLane.ENTRY,
        verdict=RiskVerdict.DENY,
        symbol="BTCUSDT",
        side=Side.LONG,
        cell_key=_cell_key(),
        intent_id="intent-1",
        decision_id="decision-1",
        scenario_id="scenario-1",
        evaluated_at=BASE,
        available_at=BASE,
        reasons=("kill_entries",),
    )
    payload.update(overrides)
    return RiskDecisionRecord(**payload)


def _allowed(**overrides) -> RiskDecisionRecord:
    payload = dict(
        verdict=RiskVerdict.ALLOWED,
        reasons=(),
        approval_id="approval-1",
        reservation_id="reservation-1",
        arming_state="armed_tiered",
        policy_version="style-band-edge-gated-heat-budget-v4",
        sizing_outcome="resolved",
        sizing_candidates={"trade_risk": 1000.0, "symbol_notional": 2500.0},
        bindings=("trade_risk",),
        quantity=10.0,
        notional=1000.0,
        risk_cash=100.0,
        leverage=5.0,
        initial_margin=200.0,
    )
    payload.update(overrides)
    return _record(**payload)


def _store(tmp_path) -> SqliteRiskDecisionStore:
    return SqliteRiskDecisionStore(tmp_path / "risk_decisions.sqlite3")


def test_risk_source_receipts_distinguish_write_duplicate_and_logical_conflict(
    tmp_path,
) -> None:
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    store = SqliteRiskDecisionStore(
        tmp_path / "risk_decisions.sqlite3",
        capture_manifest=manifest,
        capture_runtime_id="runtime-risk",
    )
    first = _record()
    assert store.record(first) is True
    assert store.record(first) is False
    assert store.record(_record(reasons=("portfolio_heat",))) is True

    results = manifest.results(
        as_of=BASE + timedelta(days=365),
        runtime_id="runtime-risk",
        worker="risk-decision",
    )
    assert [item.status for item in results] == [
        CaptureStatus.COMPLETE,
        CaptureStatus.COMPLETE,
        CaptureStatus.CONFLICT,
    ]
    assert [item.receipt.written for item in results] == [1, 0, 0]
    assert [item.receipt.duplicate for item in results] == [0, 1, 0]
    assert [item.receipt.conflict for item in results] == [0, 0, 1]


def test_pre_effect_capture_expectation_exposes_effect_to_risk_crash_gap(tmp_path) -> None:
    manifest = SqliteCaptureCompletenessManifest(tmp_path / "capture.sqlite3")
    store = SqliteRiskDecisionStore(
        tmp_path / "risk_decisions.sqlite3",
        capture_manifest=manifest,
        capture_runtime_id="runtime-risk",
    )
    record = _allowed()

    expectation = store.begin_capture(record)
    assert expectation is not None
    # Simulated process death after effect prepare: no risk source transaction/receipt follows.
    result = manifest.result(
        expectation.attempt_id,
        as_of=BASE + timedelta(days=365),
    )

    assert result is not None
    assert result.status is CaptureStatus.GAP
    assert result.receipt is None


# ===================== verdict axis ==========================================


def test_all_three_verdicts_round_trip_through_the_plane(tmp_path) -> None:
    store = _store(tmp_path)

    assert store.record(_allowed())
    assert store.record(_record())
    assert store.record(
        _record(
            lane=RiskLane.ADD,
            verdict=RiskVerdict.NO_INPUTS,
            intent_id="manage-intent-1",
            reasons=("position_unprotected",),
            position_id="position-1",
        )
    )

    stored = store.records()
    assert [item.verdict for item in stored] == [
        RiskVerdict.ALLOWED,
        RiskVerdict.DENY,
        RiskVerdict.NO_INPUTS,
    ]
    assert store.count() == 3
    # A refusal carries the reason; an allowance carries the approval identity + sized quantity.
    assert stored[1].reasons == ("kill_entries",)
    assert stored[0].approval_id == "approval-1"
    assert stored[0].quantity == pytest.approx(10.0)
    assert stored[2].lane is RiskLane.ADD
    assert stored[2].position_id == "position-1"


def test_reads_filter_by_lane_verdict_and_intent(tmp_path) -> None:
    store = _store(tmp_path)
    store.record(_allowed())
    store.record(_record(lane=RiskLane.ADD, intent_id="manage-intent-1"))

    assert [item.intent_id for item in store.records(lane=RiskLane.ADD)] == [
        "manage-intent-1"
    ]
    assert [item.intent_id for item in store.records(verdict=RiskVerdict.ALLOWED)] == [
        "intent-1"
    ]
    assert [item.lane for item in store.records(intent_id="manage-intent-1")] == [
        RiskLane.ADD
    ]


# ===================== the row cannot lie ====================================


def test_allowed_verdict_without_its_approval_identity_is_refused() -> None:
    with pytest.raises(ValueError, match="approval identity"):
        _record(verdict=RiskVerdict.ALLOWED, reasons=())


def test_allowed_verdict_cannot_carry_denial_reasons() -> None:
    with pytest.raises(ValueError, match="cannot carry reasons"):
        _allowed(reasons=("kill_entries",))


def test_refused_verdict_requires_a_typed_reason_and_no_approval() -> None:
    with pytest.raises(ValueError, match="at least one typed reason"):
        _record(reasons=())
    with pytest.raises(ValueError, match="cannot carry an approval"):
        _record(approval_id="approval-1")


def test_no_input_verdict_never_carries_a_candidate_map() -> None:
    # "06 was never asked" and "sizing ran" are different facts; a candidate map on a no-input row
    # would claim the min-combine happened.
    with pytest.raises(ValueError, match="never reached sizing"):
        _record(
            verdict=RiskVerdict.NO_INPUTS,
            reasons=("depth_unavailable",),
            sizing_candidates={"trade_risk": 0.0},
        )


def test_side_must_agree_with_the_cell_key_and_clock_must_be_aware() -> None:
    with pytest.raises(ValueError, match="side mismatch"):
        _record(side=Side.SHORT)
    for name in ("evaluated_at", "available_at"):
        with pytest.raises(ValueError, match="timezone-aware"):
            _record(**{name: BASE.replace(tzinfo=None)})


def test_availability_may_follow_the_judgment_but_never_precede_it(tmp_path) -> None:
    # A verdict informed by a book RECEIVED after the tick clock is available only at that later
    # instant — legal, and the PIT axis a consumer must filter on.
    store = _store(tmp_path)
    later = BASE + timedelta(seconds=5)
    assert store.record(_record(available_at=later))
    assert store.records()[0].available_at == later
    assert store.records()[0].evaluated_at == BASE

    with pytest.raises(ValueError, match="must not precede"):
        _record(available_at=BASE - timedelta(seconds=1))


def test_availability_is_part_of_row_identity(tmp_path) -> None:
    # Two rows identical except for the availability clock are two different facts (one consumed a
    # later book), so the replay key must not collapse them.
    store = _store(tmp_path)
    assert store.record(_record())
    assert store.record(_record(available_at=BASE + timedelta(seconds=5)))
    assert store.count() == 2


# ===================== candidate map / winner ================================


def test_candidate_map_and_winner_survive_the_round_trip(tmp_path) -> None:
    store = _store(tmp_path)
    store.record(
        _record(
            lane=RiskLane.ADD,
            reasons=("no_addable_quantity",),
            sizing_outcome="no_addable_quantity",
            sizing_candidates={"trade_risk": 0.0, "symbol_notional": 500.0},
            bindings=("trade_risk",),
        )
    )

    stored = store.records()[0]
    assert stored.sizing_outcome == "no_addable_quantity"
    assert dict(stored.sizing_candidates) == {"trade_risk": 0.0, "symbol_notional": 500.0}
    assert stored.bindings == ("trade_risk",)


def test_a_binding_must_be_one_of_the_recorded_candidates() -> None:
    with pytest.raises(ValueError, match="not one of the recorded candidates"):
        _record(sizing_candidates={"trade_risk": 0.0}, bindings=("symbol_notional",))
    with pytest.raises(ValueError, match="require the candidate map"):
        _record(bindings=("trade_risk",))


def test_non_finite_candidate_is_refused_rather_than_laundered() -> None:
    with pytest.raises(ValueError, match="must be finite"):
        _record(sizing_candidates={"trade_risk": float("inf")})


# ===================== replay identity =======================================


def test_byte_identical_replay_is_a_no_op_and_divergence_stays_visible(tmp_path) -> None:
    store = _store(tmp_path)
    record = _record()

    assert store.record(record) is True
    assert store.record(_record()) is False  # same content = the same evaluation, re-recorded
    assert store.count() == 1

    # Same intent + same instant, DIFFERENT verdict content: a real anomaly, kept as a second row so
    # a consumer can see it (never an overwrite, never a silent drop).
    assert store.record(_record(reasons=("kill_entries", "drawdown_limit"))) is True
    assert store.count() == 2
    assert [item.reasons for item in store.records(intent_id="intent-1")] == [
        ("kill_entries",),
        ("kill_entries", "drawdown_limit"),
    ]


def test_the_plane_is_durable_across_reopen(tmp_path) -> None:
    path = tmp_path / "risk_decisions.sqlite3"
    SqliteRiskDecisionStore(path).record(_allowed())

    reopened = SqliteRiskDecisionStore(path)
    assert reopened.count() == 1
    stored = reopened.records()[0]
    assert stored.evaluated_at == BASE
    assert stored.cell_key == _cell_key()
    assert stored.policy_version == "style-band-edge-gated-heat-budget-v4"
    # A later evaluation of the same intent at a later clock is a NEW observation, not a replay.
    later = BASE + timedelta(seconds=30)
    assert reopened.record(_allowed(evaluated_at=later, available_at=later)) is True
    assert reopened.count() == 2


def test_store_rejects_a_foreign_payload(tmp_path) -> None:
    with pytest.raises(TypeError, match="RiskDecisionRecord"):
        _store(tmp_path).record({"verdict": "allowed"})


def test_the_add_1_dust_refusal_reasons_land_in_the_verdict_plane(tmp_path) -> None:
    """ADD-1: the two new refusal causes are readable back off the durable plane.

    The plane keeps reason codes as free-form typed strings (no allowlist), which is what lets a new
    gate become measurable the day it ships — but "no allowlist" is only useful if it is ASSERTED, so
    the next campaign can count ``below_venue_minimum`` / ``add_below_min_unit`` without a schema
    change. Both are ADD-lane refusals, so the lane label rides along.
    """
    store = SqliteRiskDecisionStore(tmp_path / "risk_decisions.sqlite3")
    for reason in ("below_venue_minimum", "add_below_min_unit"):
        assert store.record(
            _record(
                lane=RiskLane.ADD,
                intent_id=f"intent-{reason}",
                reasons=(reason,),
                sizing_outcome=reason,
                sizing_candidates={"proof_cushion": 0.16, "trade_risk": 8_900.0},
                bindings=("proof_cushion",),
            )
        )
    rows = store.records(lane=RiskLane.ADD)
    stored = {row.reasons[0] for row in rows}
    assert {"below_venue_minimum", "add_below_min_unit"} <= stored
    assert all(row.lane is RiskLane.ADD for row in rows)
