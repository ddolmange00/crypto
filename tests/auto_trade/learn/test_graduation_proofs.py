"""Record-only graduation proof runner + proposals store (auto-adjust slice 1).

Safety invariants under test (learning-loop, S0-adjacent):
  * the proof runner is READ-ONLY on the calibration store — it writes NO ``calibration_monotonicity``
    / ``calibration_transitions`` row, so ``lookup`` stays byte-identically ungraduated (no promotion
    applied); applying is a SEPARATE, approval-gated path;
  * point-in-time — a proof at ``as_of`` sees only outcomes confirmed (closed) at/before ``as_of``;
  * the walk-forward monotonicity proof rejects an edge that appeared then vanished;
  * proposals round-trip durably, append-only + idempotent, and feed no decision path.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

import auto_trade.learn.calibration as calibration
from auto_trade.execute.models import OrderAction
from auto_trade.infra.effect_store import ShadowFillRecord
from auto_trade.learn.calibration import GraduationState, SqliteCalibrationStore
from auto_trade.learn.graduation_proposals import (
    GraduationProposalConflict,
    SqliteGraduationProposalStore,
)
from auto_trade.scenario.edge import CellKey
from auto_trade.strategy.models import Side


NOW = datetime(2026, 7, 17, 10, tzinfo=timezone.utc)
KEY = CellKey("A_pullback_swing", "trend", Side.LONG, "swing")


@dataclass
class StaticShadowFillReader:
    fills: tuple[ShadowFillRecord, ...]
    calls: list

    def read_shadow_fills(self, *, as_of: datetime):
        self.calls.append(as_of)
        return self.fills


def _fill(
    event_id: str,
    action: OrderAction,
    quantity: float,
    observed_at: datetime,
    *,
    net_r: float | None,
    position_id: str,
    correlation_cluster: str = "btc-beta",
    initial_risk_cash: float = 100.0,
) -> ShadowFillRecord:
    return ShadowFillRecord(
        event_id=event_id,
        client_order_id=f"order-{event_id}",
        position_id=position_id,
        action=action,
        side=Side.LONG if action is OrderAction.ENTRY else Side.SHORT,
        strategy_id=KEY.strategy_id,
        regime=KEY.regime,
        position_side=Side.LONG,
        style=KEY.style,
        correlation_cluster=correlation_cluster,
        quantity=quantity,
        price=100.0,
        realized_pnl=0.0,
        fee_quote=0.0,
        initial_risk_cash=initial_risk_cash,
        allocated_entry_fee_quote=0.0,
        net_pnl=None if net_r is None else net_r * initial_risk_cash,
        net_r=net_r,
        observed_at=observed_at,
    )


def _position(suffix: str, net_r: float, opened_at: datetime, closed_at: datetime):
    position_id = f"scenario-{suffix}:leg1:BTCUSDT:LONG"
    return (
        _fill(
            f"entry-{suffix}", OrderAction.ENTRY, 1.0, opened_at, net_r=None, position_id=position_id
        ),
        _fill(
            f"close-{suffix}", OrderAction.PROTECT, 1.0, closed_at, net_r=net_r, position_id=position_id
        ),
    )


def _config():
    return calibration.CalibrationConfig(
        prior_net_r=0.0,
        shrinkage_k=1.0,
        minimum_cell_n_eff=1.0,
        band_a_min=0.20,
        band_b_min=0.10,
        band_c_min=0.0,
        model_version="test-graduation-v1",
    )


def _lookup(store, now: datetime):
    return store.lookup(
        KEY,
        now,
        scenario_id="scenario-live-1",
        liquidity_state="normal",
        expires_at=now + timedelta(hours=1),
        capacity_notional=50_000.0,
    )


def _table_count(path, table: str) -> int:
    with sqlite3.connect(path) as connection:
        return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# ── proof runner: read-only, no promotion applied ────────────────────────────


def test_proof_runner_is_read_only_and_lookup_stays_ungraduated(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1))

    as_of = NOW + timedelta(seconds=2)
    # Baseline: the cell is ungraduated before any proof (fail-closed).
    assert _lookup(store, as_of).graduated is False
    monotonicity_before = _table_count(path, "calibration_monotonicity")
    transitions_before = _table_count(path, "calibration_transitions")

    candidates = store.evaluate_graduation_candidates(as_of=as_of)

    # A positive cell produces exactly one ARMED proposal that PASSES every gate...
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.cell_key == KEY
    assert candidate.current_state == GraduationState.BOOTSTRAP.value
    assert candidate.proposed_state == GraduationState.ARMED_TIERED.value
    assert candidate.eligible is True
    assert candidate.monotonicity_verified is True
    assert candidate.gate_failures == ()
    assert candidate.shrunk_lcb > 0
    assert candidate.observation_count == 1

    # ...but NOTHING was written to the calibration store, so the live edge is byte-identical.
    assert _table_count(path, "calibration_monotonicity") == monotonicity_before == 0
    assert _table_count(path, "calibration_transitions") == transitions_before == 0
    assert _lookup(store, as_of).graduated is False

    # Re-running the record-only runner still applies nothing (idempotent on the store).
    store.evaluate_graduation_candidates(as_of=as_of + timedelta(seconds=1))
    assert _table_count(path, "calibration_transitions") == 0
    assert _lookup(store, as_of + timedelta(seconds=2)).graduated is False


def test_applying_the_proof_is_a_separate_path_that_does_graduate(tmp_path):
    """The proposal PREDICTS the transition; the SEPARATE explicit apply is what changes behaviour."""
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1))
    as_of = NOW + timedelta(seconds=2)

    candidate = store.evaluate_graduation_candidates(as_of=as_of)[0]
    assert candidate.proposed_state == GraduationState.ARMED_TIERED.value
    assert _lookup(store, as_of).graduated is False  # record-only: still ungraduated

    # The follow-up APPLY path (NOT part of this slice) commits the proof → the machine arms the cell,
    # proving the proposal's prediction was accurate and that record-only alone changed nothing.
    store.record_monotonicity_verification(
        KEY,
        verified=candidate.monotonicity_verified,
        data_as_of=as_of,
        observed_at=as_of + timedelta(seconds=1),
        evidence_digest="applied-proof-v1",
    )
    assert _table_count(path, "calibration_transitions") == 1
    assert _lookup(store, as_of + timedelta(seconds=2)).graduated is True


def test_negative_cell_yields_no_arming_proposal(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    fills = _position("a", -0.3, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1))

    candidates = store.evaluate_graduation_candidates(as_of=NOW + timedelta(seconds=2))
    # Ineligible AND currently bootstrap → proposed == current → no actionable proposal recorded.
    assert candidates == ()


# ── point-in-time: only confirmed (closed) samples inform a proof ────────────


def test_proof_is_point_in_time_over_confirmed_samples(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    early = _position("early", 0.5, NOW, NOW + timedelta(seconds=1))
    late = _position("late", 0.5, NOW + timedelta(seconds=5), NOW + timedelta(seconds=6))
    reader = StaticShadowFillReader(early + late, [])

    # Fold at a cut BEFORE the late position closes: only the early outcome is confirmed.
    store.refresh_from_shadow_fills(reader, as_of=NOW + timedelta(seconds=2))
    candidate = store.evaluate_graduation_candidates(as_of=NOW + timedelta(seconds=2))[0]
    assert candidate.observation_count == 1  # the late (future) close is NOT seen

    # Even if the late outcome is now folded, a proof cut BEFORE its close still cannot see it.
    store.refresh_from_shadow_fills(reader, as_of=NOW + timedelta(seconds=6))
    at_earlier_cut = store.evaluate_graduation_candidates(as_of=NOW + timedelta(seconds=3))[0]
    assert at_earlier_cut.observation_count == 1
    at_later_cut = store.evaluate_graduation_candidates(as_of=NOW + timedelta(seconds=7))[0]
    assert at_later_cut.observation_count == 2


# ── walk-forward monotonicity ────────────────────────────────────────────────


def test_monotonicity_rejects_edge_that_appeared_then_vanished(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    # Sequential, non-overlapping outcomes: a strong early positive prefix qualifies, then a large loss
    # drags the CUMULATIVE shrunk edge below the band-C floor at a qualifying mid cut → not monotonic,
    # even though the final cut recovers positive. The proof must fail closed.
    fills = (
        _position("p1", 0.5, NOW, NOW + timedelta(seconds=1))
        + _position("p2", -0.9, NOW + timedelta(seconds=2), NOW + timedelta(seconds=3))
        + _position("p3", 0.9, NOW + timedelta(seconds=4), NOW + timedelta(seconds=5))
    )
    store.refresh_from_shadow_fills(StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=5))

    candidates = store.evaluate_graduation_candidates(as_of=NOW + timedelta(seconds=6))
    # The final cumulative edge is positive, but the mid dip breaks monotonicity → no arming proposal.
    assert candidates == ()


def test_monotonic_sustained_edge_is_verified(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    fills = (
        _position("p1", 0.5, NOW, NOW + timedelta(seconds=1))
        + _position("p2", 0.4, NOW + timedelta(seconds=2), NOW + timedelta(seconds=3))
        + _position("p3", 0.6, NOW + timedelta(seconds=4), NOW + timedelta(seconds=5))
    )
    store.refresh_from_shadow_fills(StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=5))

    candidate = store.evaluate_graduation_candidates(as_of=NOW + timedelta(seconds=6))[0]
    assert candidate.monotonicity_verified is True
    assert candidate.eligible is True
    assert candidate.proposed_state == GraduationState.ARMED_TIERED.value


# ── proposals store: durable, append-only, idempotent, isolated ──────────────


def test_proposals_round_trip_and_idempotent(tmp_path):
    cal_path = tmp_path / "calibration.sqlite3"
    prop_path = tmp_path / "learning.sqlite3"
    store = SqliteCalibrationStore(cal_path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1))
    candidate = store.evaluate_graduation_candidates(as_of=NOW + timedelta(seconds=2))[0]

    proposals = SqliteGraduationProposalStore(prop_path)
    assert proposals.record(candidate, now=NOW + timedelta(seconds=2)) is True
    # Same proof identity re-recorded (a later tick, same data) → idempotent no-op, not a duplicate.
    assert proposals.record(candidate, now=NOW + timedelta(seconds=99)) is False

    stored = proposals.proposals(
        config_digest=store.config_digest, code_digest=store.code_digest
    )
    assert len(stored) == 1
    assert stored[0].cell_key == KEY
    assert stored[0].proposed_state == GraduationState.ARMED_TIERED.value
    assert stored[0].eligible is True
    assert stored[0].monotonicity_verified is True


def test_record_candidates_batch_returns_new_row_count(tmp_path):
    cal_path = tmp_path / "calibration.sqlite3"
    prop_path = tmp_path / "learning.sqlite3"
    store = SqliteCalibrationStore(cal_path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1))
    candidates = store.evaluate_graduation_candidates(as_of=NOW + timedelta(seconds=2))

    proposals = SqliteGraduationProposalStore(prop_path)
    assert proposals.record_candidates(candidates, now=NOW + timedelta(seconds=2)) == 1
    # Re-recording the same batch writes nothing new (idempotent).
    assert proposals.record_candidates(candidates, now=NOW + timedelta(seconds=3)) == 0


def test_divergent_payload_under_existing_key_conflicts(tmp_path):
    cal_path = tmp_path / "calibration.sqlite3"
    prop_path = tmp_path / "learning.sqlite3"
    store = SqliteCalibrationStore(cal_path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1))
    candidate = store.evaluate_graduation_candidates(as_of=NOW + timedelta(seconds=2))[0]

    proposals = SqliteGraduationProposalStore(prop_path)
    assert proposals.record(candidate, now=NOW + timedelta(seconds=2)) is True

    # Corrupt the stored payload for this key: a re-record must fail closed rather than overwrite an
    # immutable proposal (defensive hash-collision guard).
    with sqlite3.connect(prop_path) as connection:
        connection.execute("UPDATE graduation_proposals SET payload_json = '{\"tampered\": true}'")
        connection.commit()
    with pytest.raises(GraduationProposalConflict):
        proposals.record(candidate, now=NOW + timedelta(seconds=3))


def test_approval_queue_hides_proposals_judged_under_superseded_dials(tmp_path):
    """A rebind must not leave old-contract candidates sitting in the approval queue.

    The proposals table is append-only, so a candidate judged eligible under the OLD sample floor
    survives verbatim after the calibration contract is re-theorised. Showing it for approval would
    ask 대표님 to arm a cell whose verdict the current math no longer produces.
    """
    cal_path = tmp_path / "calibration.sqlite3"
    prop_path = tmp_path / "learning.sqlite3"
    store = SqliteCalibrationStore(cal_path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1)
    )
    as_of = NOW + timedelta(seconds=2)
    proposals = SqliteGraduationProposalStore(prop_path)
    proposals.record_candidates(
        store.evaluate_graduation_candidates(as_of=as_of), now=as_of
    )
    assert len(
        proposals.proposals(
            config_digest=store.config_digest, code_digest=store.code_digest
        )
    ) == 1

    # No graduation evidence was committed, so a re-theorised config rebinds the calibration store.
    rebound = SqliteCalibrationStore(
        cal_path,
        config=calibration.CalibrationConfig(
            prior_net_r=0.0,
            shrinkage_k=150.0,
            minimum_cell_n_eff=100.0,
            band_a_min=0.20,
            band_b_min=0.10,
            band_c_min=0.0,
            model_version="test-graduation-v2",
        ),
    )
    assert rebound.config_digest != store.config_digest

    assert proposals.proposals(
        config_digest=rebound.config_digest, code_digest=rebound.code_digest
    ) == ()
    # The row is not deleted — it is simply no longer presented as current.
    assert _table_count(prop_path, "graduation_proposals") == 1
    with pytest.raises(ValueError, match="must be non-empty"):
        proposals.proposals(config_digest=" ", code_digest=rebound.code_digest)


def test_proof_runner_and_recorder_leave_lookup_untouched_end_to_end(tmp_path):
    """The full record-only lane (evaluate → record_candidates) applies nothing to the live edge."""
    cal_path = tmp_path / "calibration.sqlite3"
    prop_path = tmp_path / "learning.sqlite3"
    store = SqliteCalibrationStore(cal_path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1))
    as_of = NOW + timedelta(seconds=2)

    proposals = SqliteGraduationProposalStore(prop_path)
    proposals.record_candidates(store.evaluate_graduation_candidates(as_of=as_of), now=as_of)

    assert len(
        proposals.proposals(
            config_digest=store.config_digest, code_digest=store.code_digest
        )
    ) == 1
    assert _table_count(cal_path, "calibration_transitions") == 0
    assert _table_count(cal_path, "calibration_monotonicity") == 0
    assert _lookup(store, as_of + timedelta(seconds=1)).graduated is False
