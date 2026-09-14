"""S1 — the charter's CENSUS half: it is journalled, and it moves no decision by itself.

This is the S1 completion condition, asserted two ways:

* the elected decision + assembled directive are IDENTICAL with and without a charter on the frame,
  for elections that read no R at all (a kill flatten, a structural invalidation, a bare hold) and a
  charter resolved at the Turtle anchor (``kappa == 2``). ⚠️ S2 (2026-07-27) wired the THRESHOLD half,
  so this is no longer "nothing reads it": it is now the statement that the census normalizers alone
  change nothing, and the per-consumer threshold direction lives in ``test_charter_thresholds.py``.
* the journal row gains exactly the five census keys and nothing else, so a row WITHOUT a charter is
  byte-identical to a pre-slice row — which is what keeps every already-stored ``payload_digest`` (and
  the 09 ledger's ``record_digest`` links to it) valid without a rewrite.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from auto_trade.position.charter import (
    CharterBook,
    charter_digest,
    resolve_management_charter,
)
from auto_trade.position.journal import (
    ManageDecisionRecord,
    _SPARSE_KEYS,
    build_decision_record,
    decision_record_digest,
    deserialize_decision_record,
    serialize_decision_record,
)
from auto_trade.position.models import Situation
from auto_trade.setup.models import ExitStyle, ManagementCharterSpec, ThesisKind
from tests.auto_trade.position.test_service import _frame, _position, _run

_BOOK = CharterBook(
    proof_r=0.5,
    giveback_cap_r=0.5,
    be_earn_r=1.0,
    min_bars_before_breakeven=3,
    noise_floor_atr_mult=0.5,
    noise_floor_fee_mult=1.0 / 0.33,
    round_trip_cost_fraction=0.0012,
    manage_timeframe_seconds=180,
)

_CENSUS_KEYS = (
    "charter_digest",
    "charter_kappa",
    "charter_rho",
    "charter_phi",
    "charter_floor_r",
)


def _record(position, **frame_kwargs) -> ManageDecisionRecord:
    """The durable record the app lane would write for this frame's elected decision."""
    frame = _frame(position, **frame_kwargs)
    plan = _run(frame)
    return build_decision_record(
        decision=plan.decision,
        frame=frame,
        directive=plan.directive,
        add_intent=plan.add_intent,
        reason=plan.reason,
        favorable_r=0.4,
        max_favorable_r=0.9,
    )


def _charter():
    spec = ManagementCharterSpec(
        thesis_kind=ThesisKind.CONTINUATION,
        exit_style=ExitStyle.SWING,
        kind_giveback_mult=1.4,
        add_units=3,
        add_size_ratios=(1.0, 0.5, 0.25),
        thesis_timeframe="1h",
        thesis_atr=2.5,
        atr_period=14,
        birth_regime="trend",
        max_holding_seconds=14400,
    )
    charter = resolve_management_charter(
        spec, _BOOK, entry_price=100.0, stop_distance=5.0, invalidation_boundary=95.0
    )
    assert charter is not None
    return charter


# ── behaviour diff 0 ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "position_kwargs, frame_kwargs",
    [
        # a kill flatten (P1), a structural invalidation (P2), and a plain hold — three different
        # elections, none of which reads an R threshold, so none may notice the charter (S2: the
        # threshold consumers are all R- or bar-gated; these paths are hard-fact only).
        ({}, {"kill_exit_required": True}),
        ({"invalidation_price": 98.0}, {"mark_price": 97.0}),
        ({}, {}),
    ],
)
def test_the_charter_changes_no_decision(position_kwargs, frame_kwargs) -> None:
    bare = _position(**position_kwargs)
    chartered = dataclasses.replace(bare, charter=_charter())

    without = _run(_frame(bare, **frame_kwargs))
    with_charter = _run(_frame(chartered, **frame_kwargs))

    assert with_charter.decision == without.decision
    assert with_charter.directive == without.directive
    assert with_charter.add_intent == without.add_intent
    assert with_charter.reason == without.reason
    assert with_charter.add_lane_deferred == without.add_lane_deferred
    assert with_charter.decision.decision_id == without.decision.decision_id
    assert isinstance(with_charter.decision.situation, Situation)


def test_only_the_census_keys_differ_in_the_journal_row() -> None:
    bare = _position(invalidation_price=98.0)
    chartered = dataclasses.replace(bare, charter=_charter())

    without = _record(bare, mark_price=97.0)
    with_charter = _record(chartered, mark_price=97.0)

    differing = {
        field.name
        for field in dataclasses.fields(ManageDecisionRecord)
        if getattr(with_charter, field.name) != getattr(without, field.name)
    }
    assert differing == set(_CENSUS_KEYS)


# ── the census content itself ─────────────────────────────────────────────────────────────────────


def test_the_record_carries_the_birth_normalizers_and_the_document_digest() -> None:
    charter = _charter()
    entry = _record(dataclasses.replace(_position(), charter=charter))

    assert entry.charter_digest == charter_digest(charter)
    assert entry.charter_kappa == pytest.approx(charter.kappa)
    assert entry.charter_rho == pytest.approx(charter.rho)
    assert entry.charter_phi == pytest.approx(charter.phi)
    assert entry.charter_floor_r == pytest.approx(charter.floor_r)


def test_a_record_without_a_charter_serializes_to_the_pre_slice_key_set() -> None:
    entry = _record(_position())

    payload = json.loads(serialize_decision_record(entry))

    assert not [key for key in payload if key.startswith("charter_")]
    assert entry.charter_digest is None


def test_the_census_keys_are_sparse_and_round_trip() -> None:
    for key in _CENSUS_KEYS:
        assert key in _SPARSE_KEYS

    entry = _record(dataclasses.replace(_position(), charter=_charter()))
    payload = json.loads(serialize_decision_record(entry))

    assert all(key in payload for key in _CENSUS_KEYS)
    assert deserialize_decision_record(serialize_decision_record(entry)) == entry


def test_the_census_is_inside_the_content_digest() -> None:
    # A decision re-recorded under a DIFFERENT charter is a genuine divergence, not benign process
    # drift (the charter is immutable by mechanism, so it cannot change for a benign reason).
    bare = _record(_position())
    chartered = _record(dataclasses.replace(_position(), charter=_charter()))

    assert decision_record_digest(chartered) != decision_record_digest(bare)


def test_a_pre_slice_row_still_decodes_and_keeps_its_digest() -> None:
    entry = _record(_position())
    encoded = serialize_decision_record(entry)

    restored = deserialize_decision_record(encoded)

    assert restored == entry
    assert decision_record_digest(restored) == decision_record_digest(entry)


def test_a_half_recorded_census_is_rejected() -> None:
    entry = _record(dataclasses.replace(_position(), charter=_charter()))

    with pytest.raises(ValueError, match="charter census"):
        dataclasses.replace(entry, charter_kappa=None)
    with pytest.raises(ValueError, match="charter census"):
        dataclasses.replace(entry, charter_digest=None)


def test_a_nonpositive_normalizer_is_rejected() -> None:
    entry = _record(dataclasses.replace(_position(), charter=_charter()))

    with pytest.raises(ValueError):
        dataclasses.replace(entry, charter_kappa=0.0)
    # rho MAY be zero (entry sitting on its own invalidation boundary is degenerate but real).
    assert dataclasses.replace(entry, charter_rho=0.0).charter_rho == 0.0
