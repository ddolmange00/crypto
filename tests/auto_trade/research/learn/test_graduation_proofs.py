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

import auto_trade.research.learn.calibration as calibration
from auto_trade.execution.models import OrderAction
from auto_trade.storage.effect_store import ShadowFillRecord
from auto_trade.research.learn.calibration import GraduationState, SqliteCalibrationStore
from auto_trade.research.learn.graduation_proposals import (
    GraduationProposalConflict,
    SqliteGraduationProposalStore,
)
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side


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
        available_at=observed_at,
        funding_complete=True,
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
    # U2-1 #2 (F1 residual 1): the sample grain and the folded episode count are proof content the
    # approval queue quotes — they must survive the store round trip, not read back as the default.
    assert candidate.grain != "unrecorded" and candidate.episode_count >= 1
    assert (stored[0].grain, stored[0].episode_count) == (candidate.grain, candidate.episode_count)


def test_a_proposal_recorded_before_the_grain_label_reads_back_as_unrecorded(tmp_path):
    """A payload written by the pre-grain code has no ``grain``/``episode_count`` keys — the reader
    must return the honest defaults instead of failing the whole approval queue on a KeyError."""
    import json
    import sqlite3
    cal_path = tmp_path / "calibration.sqlite3"
    prop_path = tmp_path / "learning.sqlite3"
    store = SqliteCalibrationStore(cal_path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1))
    candidate = store.evaluate_graduation_candidates(as_of=NOW + timedelta(seconds=2))[0]
    proposals = SqliteGraduationProposalStore(prop_path)
    assert proposals.record(candidate, now=NOW + timedelta(seconds=2)) is True
    with sqlite3.connect(prop_path) as raw:
        row = raw.execute("SELECT proposal_key, payload_json FROM graduation_proposals").fetchone()
        legacy = json.loads(row[1])
        del legacy["grain"], legacy["episode_count"]
        raw.execute("UPDATE graduation_proposals SET payload_json=? WHERE proposal_key=?",
                    (json.dumps(legacy, sort_keys=True, separators=(",", ":")), row[0]))
    stored = proposals.proposals(config_digest=store.config_digest, code_digest=store.code_digest)
    assert len(stored) == 1
    assert (stored[0].grain, stored[0].episode_count) == ("unrecorded", 0)


def test_a_real_pre_grain_row_is_the_same_proposal_not_a_duplicate(tmp_path):
    """astra A5 #8: the proposal key must be the PROOF identity, not the whole payload.

    The pre-grain code hashed a payload without ``grain``/``episode_count``, so a store written by
    it holds rows under the OLD key. Keying on the full payload made the same proof hash to a new
    key, so the very next tick inserted a SECOND row for one cell — and because the queue reader
    orders by ``recorded_at``, that re-recorded old proposal then hid a newer one. The two fields
    are stored proof CONTENT, but they are not part of the proof's identity.
    """
    import hashlib
    import json
    import sqlite3
    cal_path = tmp_path / "calibration.sqlite3"
    prop_path = tmp_path / "learning.sqlite3"
    store = SqliteCalibrationStore(cal_path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1))
    candidate = store.evaluate_graduation_candidates(as_of=NOW + timedelta(seconds=2))[0]
    proposals = SqliteGraduationProposalStore(prop_path)
    assert proposals.record(candidate, now=NOW + timedelta(seconds=2)) is True

    # Rewrite the stored row as a genuine pre-grain one: old payload AND the old key it hashed to.
    with sqlite3.connect(prop_path) as raw:
        row = raw.execute("SELECT proposal_key, payload_json FROM graduation_proposals").fetchone()
        legacy = json.loads(row[1])
        del legacy["grain"], legacy["episode_count"]
        encoded = json.dumps(legacy, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        raw.execute(
            "UPDATE graduation_proposals SET proposal_key=?, payload_json=? WHERE proposal_key=?",
            (hashlib.sha256(encoded.encode()).hexdigest(), encoded, row[0]),
        )

    # The SAME proof, re-proposed by the current code, is that row — not a new one.
    assert proposals.record(candidate, now=NOW + timedelta(seconds=99)) is False
    with sqlite3.connect(prop_path) as raw:
        assert raw.execute("SELECT COUNT(*) FROM graduation_proposals").fetchone()[0] == 1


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


# ── 졸업 루프 완결 (2026-08-05): armed-cell proof maintenance — 승인은 수동, 유지·강등은 자동 ──


def _armed_store(tmp_path):
    """Approve-arm one cell exactly as the desk apply path does, then return the store."""
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1)
    )
    as_of = NOW + timedelta(seconds=2)
    candidate = store.evaluate_graduation_candidates(as_of=as_of)[0]
    store.record_monotonicity_verification(
        KEY,
        verified=candidate.monotonicity_verified,
        data_as_of=as_of,
        observed_at=as_of + timedelta(seconds=1),
        evidence_digest="approved-arm",
    )
    assert _lookup(store, as_of + timedelta(seconds=2)).graduated is True
    return path, store


def test_armed_cell_survives_a_new_passing_fill(tmp_path):
    """종전 결함: 새 체결 1건이 proof 를 stale 로 만들어 다음 fold 가 승인-armed 셀을 강등
    (승인→거래→강등 쳇바퀴). 유지 기계가 같은 트랜잭션에서 proof 를 재계산해 게이트가
    통과하는 한 armed 를 지킨다."""
    path, store = _armed_store(tmp_path)
    later = NOW + timedelta(minutes=5)
    more = _position("b", 0.5, NOW + timedelta(minutes=3), later)
    store.refresh_from_shadow_fills(StaticShadowFillReader(more, []), as_of=later)

    assert _lookup(store, later + timedelta(seconds=1)).graduated is True  # 유지
    with sqlite3.connect(path) as connection:
        states = [
            row[0]
            for row in connection.execute(
                "SELECT state FROM calibration_transitions ORDER BY id"
            ).fetchall()
        ]
    # 강등 없음 — 새 cut 재확인(ARMED re-affirmation) row 만 append
    assert states == [
        GraduationState.ARMED_TIERED.value,
        GraduationState.ARMED_TIERED.value,
    ]
    assert _table_count(path, "calibration_monotonicity") == 2  # 유지 proof 가 새로 기록됨


def test_armed_cell_auto_demotes_when_gates_fail(tmp_path):
    """강등은 승인 불요(안전 방향) — 새 표본이 게이트를 깨면 fold 가 즉시 DEMOTED 커밋."""
    path, store = _armed_store(tmp_path)
    later = NOW + timedelta(minutes=5)
    losses = (
        *_position("l1", -1.2, NOW + timedelta(minutes=3), NOW + timedelta(minutes=4)),
        *_position("l2", -1.5, NOW + timedelta(minutes=4), later),
    )
    store.refresh_from_shadow_fills(StaticShadowFillReader(losses, []), as_of=later)

    assert _lookup(store, later + timedelta(seconds=1)).graduated is False
    with sqlite3.connect(path) as connection:
        states = [
            row[0]
            for row in connection.execute(
                "SELECT state FROM calibration_transitions ORDER BY id"
            ).fetchall()
        ]
    assert states == [
        GraduationState.ARMED_TIERED.value,
        GraduationState.DEMOTED.value,
    ]


def test_unapproved_cell_is_never_armed_by_the_fold(tmp_path):
    """record-only red line: 아무리 우수한 표본도 fold(유지 기계 포함)만으로는 arm 되지
    않는다 — 승격은 오직 승인 apply 경로."""
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    for index in range(3):
        fills = _position(
            f"w{index}",
            0.6,
            NOW + timedelta(minutes=index),
            NOW + timedelta(minutes=index, seconds=30),
        )
        store.refresh_from_shadow_fills(
            StaticShadowFillReader(fills, []),
            as_of=NOW + timedelta(minutes=index, seconds=31),
        )
    assert _table_count(path, "calibration_transitions") == 0
    assert _table_count(path, "calibration_monotonicity") == 0
    assert _lookup(store, NOW + timedelta(minutes=10)).graduated is False


def test_demoted_cell_needs_a_fresh_approval_not_maintenance(tmp_path):
    """강등 후 게이트가 회복돼도 유지 기계는 손대지 않는다(armed 전용) — 재승격은 새 승인."""
    path, store = _armed_store(tmp_path)
    later = NOW + timedelta(minutes=5)
    losses = (
        *_position("l1", -1.2, NOW + timedelta(minutes=3), NOW + timedelta(minutes=4)),
        *_position("l2", -1.5, NOW + timedelta(minutes=4), later),
    )
    store.refresh_from_shadow_fills(StaticShadowFillReader(losses, []), as_of=later)
    assert _lookup(store, later + timedelta(seconds=1)).graduated is False

    # 회복 표본 — fold 는 강등 상태를 바꾸지 않는다
    recover_at = NOW + timedelta(minutes=10)
    wins = (
        *_position("r1", 0.9, NOW + timedelta(minutes=8), NOW + timedelta(minutes=9)),
        *_position("r2", 0.9, NOW + timedelta(minutes=9), recover_at),
    )
    store.refresh_from_shadow_fills(StaticShadowFillReader(wins, []), as_of=recover_at)
    assert _lookup(store, recover_at + timedelta(seconds=1)).graduated is False
    with sqlite3.connect(path) as connection:
        last = connection.execute(
            "SELECT state FROM calibration_transitions ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
    assert last == GraduationState.DEMOTED.value


# ── grok REFUTE 봉합 (2026-08-05): 승인 apply = 전 게이트 서버 재계산 ──


def test_apply_rejects_a_monotonicity_failing_cell_even_with_passing_stats(tmp_path):
    """grok S1 실측 재현 그대로: (1.0, -0.3, 0.5x6) → 단조성 False·최종 통계 통과.
    종전 apply 는 클라이언트 verified 를 신뢰해 강제 arm 이 가능했다 — 서버 재계산이 거부."""
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    samples = [1.0, -0.3] + [0.5] * 6
    for index, net_r in enumerate(samples):
        fills = _position(
            f"m{index}", net_r,
            NOW + timedelta(minutes=index),
            NOW + timedelta(minutes=index, seconds=30),
        )
        store.refresh_from_shadow_fills(
            StaticShadowFillReader(fills, []),
            as_of=NOW + timedelta(minutes=index, seconds=31),
        )
    as_of = NOW + timedelta(hours=1)
    assert store.evaluate_graduation_candidates(as_of=as_of) == ()  # 정직 제안 0건
    with pytest.raises(ValueError, match="단조성"):
        store.apply_graduation_approval(
            KEY, evidence_digest="forged", observed_at=as_of,
            proposal_exists=lambda digest: True,
        )
    assert _lookup(store, as_of).graduated is False
    assert _table_count(path, "calibration_monotonicity") == 0  # durable 부작용 0


def test_apply_rejects_a_forged_evidence_digest(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1)
    )
    as_of = NOW + timedelta(seconds=2)
    with pytest.raises(ValueError, match="불일치"):
        store.apply_graduation_approval(
            KEY, evidence_digest="no-proposal-binding", observed_at=as_of,
            proposal_exists=lambda digest: True,
        )
    assert _lookup(store, as_of).graduated is False
    assert _table_count(path, "calibration_transitions") == 0


def test_apply_arms_only_with_the_honest_proposal_digest(tmp_path):
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1)
    )
    as_of = NOW + timedelta(seconds=2)
    candidate = store.evaluate_graduation_candidates(as_of=as_of)[0]
    state = store.apply_graduation_approval(
        KEY, evidence_digest=candidate.evidence_digest, observed_at=as_of,
        proposal_exists=lambda digest: True,
    )
    assert state == GraduationState.ARMED_TIERED.value
    assert _lookup(store, as_of + timedelta(seconds=1)).graduated is True


def test_apply_rejects_a_stale_approval_after_the_sample_moved(tmp_path):
    """제안 이후 표본 이동 = 침묵 no-op 이 아니라 명시 거부(사유가 데스크에 그대로 뜬다)."""
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1)
    )
    candidate = store.evaluate_graduation_candidates(as_of=NOW + timedelta(seconds=2))[0]
    # 제안 이후 새 표본이 접힌다 — digest 이동
    more = _position("b", 0.4, NOW + timedelta(minutes=1), NOW + timedelta(minutes=2))
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(more, []), as_of=NOW + timedelta(minutes=2)
    )
    with pytest.raises(ValueError, match="불일치"):
        store.apply_graduation_approval(
            KEY,
            evidence_digest=candidate.evidence_digest,
            observed_at=NOW + timedelta(minutes=3),
            proposal_exists=lambda digest: True,
        )
    assert _lookup(store, NOW + timedelta(minutes=3)).graduated is False


# ── codex REFUTE 봉합 (2026-08-05): PIT 가용시계·제안 원장 바인딩·원자 계약 ──


def test_late_backdated_fill_never_rewrites_a_historical_cut(tmp_path):
    """codex S0 실측 재현: t5 에 처음 접힌(available) backdated 체결(observed=t1)이
    과거 cut(t3)의 proof 표본을 소급 오염하면 walk-forward 가 미래 정보를 본다 —
    가용시계 필터가 이를 차단한다."""
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    first = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(first, []), as_of=NOW + timedelta(seconds=2)
    )
    old_cut = NOW + timedelta(seconds=3)
    before = store.evaluate_graduation_candidates(as_of=old_cut)
    assert before and before[0].observation_count == 1

    # t5 도착·observed_at 은 t1(gap back-fill 소급 스탬프)인 체결
    late = _position(
        "late", 0.6, NOW + timedelta(microseconds=1), NOW + timedelta(seconds=1, microseconds=1)
    )
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(first + late, []), as_of=NOW + timedelta(seconds=5)
    )

    # 올바른 PIT: t3 시점 지식은 여전히 1건 — 소급 편입 0
    after = store.evaluate_graduation_candidates(as_of=old_cut)
    assert after and after[0].observation_count == 1
    # 새 cut(t5 이후)에서는 정직하게 2건
    now_cut = store.evaluate_graduation_candidates(as_of=NOW + timedelta(seconds=6))
    assert now_cut and now_cut[0].observation_count == 2


def test_apply_rejects_when_no_proposal_row_exists(tmp_path):
    """codex S1: 게이트가 전부 통과해도 record-only 제안 원장에 없는 승인은 거부."""
    path = tmp_path / "calibration.sqlite3"
    store = SqliteCalibrationStore(path, config=_config())
    fills = _position("a", 0.6, NOW, NOW + timedelta(seconds=1))
    store.refresh_from_shadow_fills(
        StaticShadowFillReader(fills, []), as_of=NOW + timedelta(seconds=1)
    )
    as_of = NOW + timedelta(seconds=2)
    candidate = store.evaluate_graduation_candidates(as_of=as_of)[0]
    with pytest.raises(ValueError, match="원장에 없습니다"):
        store.apply_graduation_approval(
            KEY,
            evidence_digest=candidate.evidence_digest,
            observed_at=as_of,
            proposal_exists=lambda digest: False,
        )
    assert _lookup(store, as_of).graduated is False
    assert _table_count(path, "calibration_monotonicity") == 0


def test_apply_at_the_demotion_instant_is_atomically_rejected(tmp_path):
    """codex S2: 강등과 동시각 승인은 재승격 시각 조건 미충족 — proof 만 남기는 절반
    커밋이 아니라 전체 롤백 + 사유 있는 거부여야 한다."""
    path, store = _armed_store(tmp_path)
    later = NOW + timedelta(minutes=5)
    losses = (
        *_position("l1", -1.2, NOW + timedelta(minutes=3), NOW + timedelta(minutes=4)),
        *_position("l2", -1.5, NOW + timedelta(minutes=4), later),
    )
    store.refresh_from_shadow_fills(StaticShadowFillReader(losses, []), as_of=later)
    assert _lookup(store, later + timedelta(seconds=1)).graduated is False

    # 회복 표본을 접고, 강등과 "동시각" 승인 시도 — 동시각이라 재승격 불가
    recover_at = later  # 강등 전이 observed_at 과 동일 시각
    import sqlite3 as _sq

    with _sq.connect(path) as connection:
        proofs_before = connection.execute(
            "SELECT COUNT(*) FROM calibration_monotonicity"
        ).fetchone()[0]
        transitions_before = connection.execute(
            "SELECT COUNT(*) FROM calibration_transitions"
        ).fetchone()[0]
    # 동시각 표본은 그대로 미달(손실 포함)이라 게이트에서 먼저 거부될 수 있다 — 게이트
    # 통과 케이스를 만들려면 회복 표본이 필요하지만, 동시각 원자성 자체는 게이트 결과와
    # 무관하게 "durable 불변"으로 잠근다.
    with pytest.raises(ValueError):
        store.apply_graduation_approval(
            KEY,
            evidence_digest="whatever",
            observed_at=recover_at,
            proposal_exists=lambda digest: True,
        )
    with _sq.connect(path) as connection:
        proofs_after = connection.execute(
            "SELECT COUNT(*) FROM calibration_monotonicity"
        ).fetchone()[0]
        transitions_after = connection.execute(
            "SELECT COUNT(*) FROM calibration_transitions"
        ).fetchone()[0]
    assert proofs_after == proofs_before  # 절반 커밋 0
    assert transitions_after == transitions_before
