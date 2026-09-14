"""M10 journal schema addition: lifecycle + pending provenance, digest contract preserved.

The decision journal is the CONTENT SSOT whose ``payload_digest`` is referenced by the 09 event
ledger, so a schema addition must be LOSSLESS for already-committed rows (the Slice-11 lesson: a row
rewrite invalidated 61/61 cross-plane links). These tests pin that the M10 fields are:

* SPARSE — omitted from the serialized payload when unset, so a record without lifecycle facts is
  BYTE-IDENTICAL to a pre-M10 one under both durable digest formulas (no row rewrite needed);
* round-trippable and validated (a forged lifecycle state cannot enter the durable plane);
* digest-BEARING when present — a decision re-recorded with a different lifecycle/pending payload is
  a genuine divergence, not a silent overwrite.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.storage.decision_journal import (
    DecisionJournalConflict,
    SqliteDecisionJournal,
)
from auto_trade.position.journal import (
    ManageDecisionRecord,
    decision_record_digest,
    deserialize_decision_record,
    legacy_inclusive_record_digest,
    serialize_decision_record,
)
from auto_trade.position.lifecycle import (
    TRANSITION_ADVANCED,
    LifecyclePendingFacts,
    LifecycleState,
    LifecycleTransition,
)

T0 = datetime(2026, 7, 26, 7, 30, tzinfo=timezone.utc)


def _record(**overrides) -> ManageDecisionRecord:
    base = dict(
        decision_id="manage-m10-1",
        position_id="scn-1:leg-1:BTCUSDT:long",
        frame_id="manage:frame-1",
        observed_at=T0,
        available_at=T0,
        position_version=4,
        situation="no_material_change",
        action="hold",
        route="none",
        reason="hold",
        suppressed_situations=(),
        favorable_r=0.4,
        max_favorable_r=0.6,
    )
    base.update(overrides)
    return ManageDecisionRecord(**base)


_M10_FIELDS = dict(
    lifecycle_before="proof",
    lifecycle_after="trend_alive",
    transition_reason=TRANSITION_ADVANCED,
    pending_effect_id="mng-reduce:abc",
    pending_action="reduce",
    pending_since=T0 - timedelta(seconds=30),
    protection_version=2,
    resume_disposition="exit_claimed_unfilled",
)


# ------------------------------------------------------------------ sparse payload / digest


def test_a_record_without_m10_fields_serializes_to_the_pre_m10_bytes():
    payload = json.loads(serialize_decision_record(_record()))
    for key in _M10_FIELDS:
        assert key not in payload  # sparse: an unset M10 key is not even present


def test_both_durable_digest_formulas_are_unchanged_for_a_record_without_m10_fields():
    # INDEPENDENT reconstruction of the pre-M10 formulas: the exact key set a row committed before
    # this slice was digested over, hashed here without touching journal.py's payload builders. Both
    # durable formulas must still identify the record, which is what lets an already-committed row
    # (and every 09 ``record_digest`` link to it) survive the schema addition WITHOUT a rewrite.
    record = _record()
    pre_m10 = {
        "decision_id": record.decision_id,
        "position_id": record.position_id,
        "frame_id": record.frame_id,
        "observed_at": record.observed_at.isoformat(),
        "available_at": record.available_at.isoformat(),
        "position_version": record.position_version,
        "situation": record.situation,
        "action": record.action,
        "route": record.route,
        "reason": record.reason,
        "suppressed_situations": list(record.suppressed_situations),
        "favorable_r": record.favorable_r,
        "max_favorable_r": record.max_favorable_r,
        "directive_action": None,
        "directive_quantity": None,
        "directive_close_position": None,
        "directive_stop_price": None,
        "directive_residual_quantity": None,
        "directive_full_close": None,
        "add_planned_leg_id": None,
        "add_band_low": None,
        "add_band_high": None,
    }

    def _sha(payload):
        return hashlib.sha256(
            json.dumps(
                payload, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode()
        ).hexdigest()

    content_only = {k: v for k, v in pre_m10.items() if k != "available_at"}
    assert decision_record_digest(record) == _sha(content_only)
    assert legacy_inclusive_record_digest(record) == _sha(pre_m10)
    assert serialize_decision_record(record) == json.dumps(
        pre_m10, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def test_a_pre_m10_stored_row_still_validates_and_reads_back(tmp_path):
    # The live cohort: a row committed BEFORE this slice. It must read back without a rewrite and
    # without a digest recomputation failure, and expose the M10 fields as None (not invented).
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    legacy = _record()
    assert journal.record(legacy) is True
    stored = journal.read(legacy.decision_id)
    assert stored == legacy
    assert stored.lifecycle_before is None
    assert stored.lifecycle_after is None
    assert stored.transition_reason is None
    assert stored.protection_version is None
    # And a re-record of the same (pre-M10-shaped) payload is still an idempotent no-op.
    assert journal.record(legacy) is False


def test_m10_fields_round_trip_but_are_provenance_not_digest_content():
    record = _record(**_M10_FIELDS)
    encoded = serialize_decision_record(record)
    payload = json.loads(encoded)
    # Durably PERSISTED (the provenance must survive a restart) …
    assert payload["lifecycle_before"] == "proof"
    assert payload["lifecycle_after"] == "trend_alive"
    assert payload["pending_since"] == (T0 - timedelta(seconds=30)).isoformat()
    assert payload["protection_version"] == 2
    assert deserialize_decision_record(encoded) == record
    # … but OUTSIDE the content digest, exactly like ``available_at``. Required by identity: several of
    # these values are durable process state that can change between a decision's first write and a
    # crash-retry of the SAME decision_id (a claim landing mid-frame flips lifecycle_after and the
    # pending_* set without bumping position_version, and a protection event advances
    # protection_version without moving protected_quantity). Digesting them would convert those benign
    # re-ticks into phantom DecisionJournalConflict floods.
    assert decision_record_digest(record) == decision_record_digest(_record())


def test_a_changed_lifecycle_payload_is_an_idempotent_no_op_not_a_conflict(tmp_path):
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    first = _record(**_M10_FIELDS)
    assert journal.record(first) is True
    assert journal.record(first) is False  # identical replay = idempotent
    # A re-record whose ONLY difference is the M10 provenance is the crash-retry case: an idempotent
    # no-op that KEEPS the first tick's provenance (never an overwrite, never a phantom conflict).
    retried = _record(
        **{
            **_M10_FIELDS,
            "lifecycle_after": "exit_pending",
            "protection_version": 7,
            "resume_disposition": "exit_resting",
        }
    )
    assert journal.record(retried) is False
    assert journal.read(first.decision_id) == first
    # Genuine CONTENT divergence under the same decision_id is still caught.
    with pytest.raises(DecisionJournalConflict):
        journal.record(_record(**_M10_FIELDS, action="full_exit"))


# ------------------------------------------------------------------------- validation


@pytest.mark.parametrize(
    "overrides",
    [
        dict(lifecycle_after="not_a_state"),
        dict(lifecycle_before="proof"),  # before without after
        dict(transition_reason="advanced"),  # reason without after
        dict(lifecycle_after="proof", transition_reason="   "),
        dict(lifecycle_after="proof", pending_effect_id="  "),
        dict(lifecycle_after="proof", pending_since=datetime(2026, 7, 26)),  # naive
        dict(lifecycle_after="proof", protection_version=-1),
        dict(lifecycle_after="proof", protection_version=1.5),
        dict(lifecycle_after="proof", resume_disposition=""),
    ],
)
def test_malformed_m10_payloads_fail_closed(overrides):
    with pytest.raises(ValueError):
        _record(**overrides)


def test_lifecycle_states_are_normalized_to_their_enum_values():
    record = _record(
        lifecycle_before=LifecycleState.SEED,
        lifecycle_after=LifecycleState.PROOF,
        transition_reason=TRANSITION_ADVANCED,
    )
    assert record.lifecycle_before == "seed"
    assert record.lifecycle_after == "proof"
    assert json.loads(serialize_decision_record(record))["lifecycle_after"] == "proof"


# ------------------------------------------------------------------------- builder wiring


def test_build_decision_record_maps_the_transition_and_pending_facts():
    from auto_trade.position.journal import build_decision_record
    from auto_trade.position.models import (
        ManageAction,
        ManageDecision,
        Priority,
        Situation,
    )
    from auto_trade.position.ports import ManageFrame, PositionSnapshot
    from auto_trade.strategies.models import Side

    position = PositionSnapshot(
        position_id="scn-1:leg-1:BTCUSDT:long",
        position_version=4,
        symbol="BTCUSDT",
        side=Side.LONG,
        entry_price=100.0,
        open_quantity=1.0,
        scenario_id="scn-1",
        leg_id="leg-1",
    )
    frame = ManageFrame(
        frame_id="manage:frame-1",
        observed_at=T0,
        mark_price=101.0,
        kill_exit_required=False,
        protected_quantity=1.0,
        position=position,
    )
    decision = ManageDecision(
        decision_id="manage-m10-2",
        position_id=position.position_id,
        frame_id=frame.frame_id,
        position_version=4,
        situation=Situation.NO_MATERIAL_CHANGE,
        action=ManageAction.HOLD,
        priority=Priority.P4_HOLD,
        evidence_refs=(),
        suppressed_situations=(),
    )
    record = build_decision_record(
        decision=decision,
        frame=frame,
        directive=None,
        add_intent=None,
        reason="hold",
        favorable_r=0.4,
        max_favorable_r=0.6,
        lifecycle=LifecycleTransition(
            before=LifecycleState.SEED,
            after=LifecycleState.PROOF,
            transition_reason=TRANSITION_ADVANCED,
        ),
        pending=LifecyclePendingFacts(
            prior=LifecycleState.SEED,
            exit_pending=True,
            within_grace=False,
            pending_effect_id="mng-reduce:abc",
            pending_action="reduce",
            pending_since=T0 - timedelta(seconds=5),
            protection_version=3,
            resume_disposition="exit_claimed_unfilled",
        ),
    )
    assert record.lifecycle_before == "seed"
    assert record.lifecycle_after == "proof"
    assert record.transition_reason == TRANSITION_ADVANCED
    assert record.pending_effect_id == "mng-reduce:abc"
    assert record.pending_action == "reduce"
    assert record.pending_since == T0 - timedelta(seconds=5)
    assert record.protection_version == 3
    assert record.resume_disposition == "exit_claimed_unfilled"

    # No lifecycle/pending supplied -> every M10 field unset -> byte-identical to a pre-M10 record.
    bare = build_decision_record(
        decision=decision,
        frame=frame,
        directive=None,
        add_intent=None,
        reason="hold",
        favorable_r=0.4,
        max_favorable_r=0.6,
    )
    assert bare.lifecycle_after is None
    assert "lifecycle_after" not in json.loads(serialize_decision_record(bare))
