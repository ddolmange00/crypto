"""P2-D0-c journal schema addition: the birth attribution CellKey axes, digest contract preserved.

손익 귀속 사슬(P&L attribution chain) 봉합: a manage decision row said WHAT was decided but never WHICH
WEAPON owned the position, and the ``scenarios`` row that could answer it is reaped. These tests pin the
four ``cell_*`` axes onto the durable record with the SAME sparse-key discipline M10 used:

* SPARSE — omitted from the serialized payload when unset, so a record without cell axes is
  BYTE-IDENTICAL to a pre-slice one under BOTH durable digest formulas (no row rewrite, so every 09
  ``record_digest`` link keeps resolving — the Slice-11 lesson);
* validated through the ``CellKey`` contract itself (one normalization dialect, not a second one) and
  all-four-or-none (a half cell is a wiring defect, not a partial label);
* digest-BEARING when present — a decision re-recorded under a different cell is a real divergence.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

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
from auto_trade.setup.edge import CellKey
from auto_trade.strategies.models import Side

T0 = datetime(2026, 7, 26, 7, 30, tzinfo=timezone.utc)

_CELL_FIELDS = dict(
    cell_strategy_id="A6_breakdown_short_swing",
    cell_regime="trend",
    cell_side="short",
    cell_style="swing",
)


def _record(**overrides) -> ManageDecisionRecord:
    base = dict(
        decision_id="manage-cell-1",
        position_id="scn-1:leg-1:BTCUSDT:long",
        frame_id="manage:frame-1",
        observed_at=T0,
        available_at=T0,
        position_version=4,
        situation="structural_invalidation",
        action="full_exit",
        route="exit",
        reason="invalidation",
        suppressed_situations=(),
        favorable_r=0.4,
        max_favorable_r=0.6,
    )
    base.update(overrides)
    return ManageDecisionRecord(**base)


# ------------------------------------------------------------------ sparse payload / digest


def test_a_record_without_cell_axes_serializes_to_the_pre_slice_bytes():
    payload = json.loads(serialize_decision_record(_record()))
    for key in _CELL_FIELDS:
        assert key not in payload  # sparse: an unset cell axis is not even present


def test_both_durable_digest_formulas_are_unchanged_without_cell_axes():
    # INDEPENDENT reconstruction of the pre-slice key set (hashed here without touching journal.py's
    # payload builders). Both durable formulas must still identify the record — that is what lets an
    # already-committed row and its 09 digest links survive this addition WITHOUT a rewrite.
    record = _record()
    pre_slice = {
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

    content_only = {k: v for k, v in pre_slice.items() if k != "available_at"}
    assert decision_record_digest(record) == _sha(content_only)
    assert legacy_inclusive_record_digest(record) == _sha(pre_slice)
    assert serialize_decision_record(record) == json.dumps(
        pre_slice, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def test_a_pre_slice_stored_row_still_validates_and_reads_back(tmp_path):
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    legacy = _record()
    assert journal.record(legacy) is True
    stored = journal.read(legacy.decision_id)
    assert stored == legacy
    assert stored.cell_strategy_id is None
    assert stored.cell_regime is None
    assert stored.cell_side is None
    assert stored.cell_style is None
    assert journal.record(legacy) is False  # idempotent replay


def test_cell_axes_round_trip_and_are_digest_bearing():
    record = _record(**_CELL_FIELDS)
    encoded = serialize_decision_record(record)
    payload = json.loads(encoded)
    assert payload["cell_strategy_id"] == "A6_breakdown_short_swing"
    assert payload["cell_regime"] == "trend"
    assert payload["cell_side"] == "short"
    assert payload["cell_style"] == "swing"
    assert deserialize_decision_record(encoded) == record
    assert decision_record_digest(record) != decision_record_digest(_record())


def test_a_changed_cell_payload_is_a_conflict_not_a_silent_overwrite(tmp_path):
    journal = SqliteDecisionJournal(tmp_path / "learning.sqlite3")
    first = _record(**_CELL_FIELDS)
    assert journal.record(first) is True
    assert journal.record(first) is False
    diverged = _record(**{**_CELL_FIELDS, "cell_strategy_id": "A5_htf_day_pullback"})
    with pytest.raises(DecisionJournalConflict):
        journal.record(diverged)
    assert journal.read(first.decision_id) == first


# ------------------------------------------------------------------------- validation


@pytest.mark.parametrize(
    "overrides",
    [
        dict(cell_strategy_id="A6_breakdown_short_swing"),  # strategy alone
        dict(cell_regime="trend"),  # regime alone
        {**_CELL_FIELDS, "cell_side": None},  # missing one axis
        {**_CELL_FIELDS, "cell_side": "sideways"},  # not a Side
        {**_CELL_FIELDS, "cell_strategy_id": "  "},  # blank axis
        {**_CELL_FIELDS, "cell_style": ""},
    ],
)
def test_malformed_cell_axes_fail_closed(overrides):
    with pytest.raises(ValueError):
        _record(**overrides)


def test_cell_axes_are_normalized_through_the_cellkey_contract():
    # regime/style are lowercase namespaces (a case variant would split one cell's history in two);
    # strategy_id keeps its exact roster casing. Normalization is the CellKey's own, not a second one.
    record = _record(
        cell_strategy_id=" A6_breakdown_short_swing ",
        cell_regime="TREND",
        cell_side=Side.SHORT,
        cell_style=" Swing ",
    )
    assert record.cell_strategy_id == "A6_breakdown_short_swing"
    assert record.cell_regime == "trend"
    assert record.cell_side == "short"
    assert record.cell_style == "swing"
    assert json.loads(serialize_decision_record(record))["cell_side"] == "short"


# ------------------------------------------------------------------------- builder wiring


def _frame_and_decision():
    from auto_trade.position.models import ManageAction, ManageDecision, Priority, Situation
    from auto_trade.position.ports import ManageFrame, PositionSnapshot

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
        decision_id="manage-cell-2",
        position_id=position.position_id,
        frame_id=frame.frame_id,
        position_version=4,
        situation=Situation.NO_MATERIAL_CHANGE,
        action=ManageAction.HOLD,
        priority=Priority.P4_HOLD,
        evidence_refs=(),
        suppressed_situations=(),
    )
    return frame, decision


def test_build_decision_record_maps_the_birth_cell_key():
    from auto_trade.position.journal import build_decision_record

    frame, decision = _frame_and_decision()
    record = build_decision_record(
        decision=decision,
        frame=frame,
        directive=None,
        add_intent=None,
        reason="hold",
        favorable_r=0.4,
        max_favorable_r=0.6,
        cell_key=CellKey(
            strategy_id="A6_breakdown_short_swing",
            regime="trend",
            side=Side.SHORT,
            style="swing",
        ),
    )
    assert record.cell_strategy_id == "A6_breakdown_short_swing"
    assert record.cell_regime == "trend"
    assert record.cell_side == "short"
    assert record.cell_style == "swing"

    # No cell_key supplied -> every axis unset -> byte-identical to a pre-slice record.
    bare = build_decision_record(
        decision=decision,
        frame=frame,
        directive=None,
        add_intent=None,
        reason="hold",
        favorable_r=0.4,
        max_favorable_r=0.6,
    )
    assert bare.cell_strategy_id is None
    assert "cell_strategy_id" not in json.loads(serialize_decision_record(bare))
