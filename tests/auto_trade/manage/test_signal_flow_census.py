"""S7 — the SignalFlow census on the decision row: journalled, and it moves no decision.

The S7 completion condition, asserted three ways:

* **거동 diff 0** — a frame carrying signal arrivals elects the identical decision / directive / add
  intent as one that carries none, for three different elections. Structurally it cannot do otherwise
  (``run_manage_tick`` receives nothing from this plane and the app records it AFTER the plan exists),
  so this pins the contract at the level a future wiring would have to break on purpose.
* the journal row gains exactly the four census keys and nothing else, and a row without a census is
  byte-identical to a pre-slice one — which is what keeps every already-stored ``payload_digest`` (and
  the 09 ledger's ``record_digest`` links) valid without a rewrite;
* the census is CONTENT, not provenance (§8.3-1), and half a census is refused.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timezone

import pytest

from auto_trade.manage.journal import (
    ManageDecisionRecord,
    _PROVENANCE_KEYS,
    _SPARSE_KEYS,
    build_decision_record,
    decision_record_digest,
    deserialize_decision_record,
    serialize_decision_record,
)
from auto_trade.manage.models import Situation
from auto_trade.manage.signal_flow import SignalFlowCensus
from tests.auto_trade.manage.test_service import _frame, _position, _run

_CENSUS_KEYS = (
    "signal_same_count",
    "signal_same_weapons",
    "signal_opposite_count",
    "signal_opposite_weapons",
)
_AS_OF = datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc)


def _census(
    *, same=(3, 2), opposite=(1, 1), window_seconds: float = 6000.0
) -> SignalFlowCensus:
    return SignalFlowCensus(
        as_of=_AS_OF,
        window_seconds=window_seconds,
        same_count=same[0],
        same_weapons=same[1],
        opposite_count=opposite[0],
        opposite_weapons=opposite[1],
    )


def _record(position, *, signal_flow=None, **frame_kwargs) -> ManageDecisionRecord:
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
        signal_flow=signal_flow,
    )


# ── behaviour diff 0 ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "position_kwargs, frame_kwargs",
    [
        ({}, {"kill_exit_required": True}),
        ({"invalidation_price": 98.0}, {"mark_price": 97.0}),
        ({}, {}),
    ],
)
def test_the_signal_census_changes_no_decision(position_kwargs, frame_kwargs) -> None:
    # Same frame, same plan: the plane is an instrument, and S8 is the slice that gives it a consumer.
    plan = _run(_frame(_position(**position_kwargs), **frame_kwargs))

    without = _record(_position(**position_kwargs), **frame_kwargs)
    with_flow = _record(
        _position(**position_kwargs), signal_flow=_census(), **frame_kwargs
    )

    assert with_flow.decision_id == without.decision_id == plan.decision.decision_id
    assert with_flow.situation == without.situation
    assert with_flow.action == without.action
    assert with_flow.directive_action == without.directive_action
    assert with_flow.add_planned_leg_id == without.add_planned_leg_id
    assert with_flow.reason == without.reason
    assert isinstance(plan.decision.situation, Situation)


def test_only_the_census_keys_differ_in_the_journal_row() -> None:
    without = _record(_position(invalidation_price=98.0), mark_price=97.0)
    with_flow = _record(
        _position(invalidation_price=98.0), signal_flow=_census(), mark_price=97.0
    )

    differing = {
        field.name
        for field in dataclasses.fields(ManageDecisionRecord)
        if getattr(with_flow, field.name) != getattr(without, field.name)
    }
    assert differing == set(_CENSUS_KEYS)


# ── the census content ────────────────────────────────────────────────────────────────────────────


def test_the_record_carries_both_sides_arrival_and_weapon_counts() -> None:
    entry = _record(_position(), signal_flow=_census(same=(5, 3), opposite=(2, 2)))

    assert entry.signal_same_count == 5
    assert entry.signal_same_weapons == 3
    assert entry.signal_opposite_count == 2
    assert entry.signal_opposite_weapons == 2


def test_a_zero_flow_is_recorded_as_zero_not_as_absent() -> None:
    # "no scenario agreed with this position in its window" is a MEASUREMENT; dropping it would make it
    # indistinguishable from "the plane could not answer" (a legacy row / an unwired sink).
    entry = _record(_position(), signal_flow=_census(same=(0, 0), opposite=(0, 0)))

    payload = json.loads(serialize_decision_record(entry))
    assert all(payload[key] == 0 for key in _CENSUS_KEYS)


def test_a_record_without_a_census_serializes_to_the_pre_slice_key_set() -> None:
    entry = _record(_position())

    payload = json.loads(serialize_decision_record(entry))

    assert not [key for key in payload if key.startswith("signal_")]
    assert entry.signal_same_count is None


def test_the_census_keys_are_sparse_and_round_trip() -> None:
    for key in _CENSUS_KEYS:
        assert key in _SPARSE_KEYS

    entry = _record(_position(), signal_flow=_census())
    payload = json.loads(serialize_decision_record(entry))

    assert all(key in payload for key in _CENSUS_KEYS)
    assert deserialize_decision_record(serialize_decision_record(entry)) == entry


def test_the_census_is_provenance_so_a_re_record_is_not_a_phantom_conflict() -> None:
    # 🔴 A MEASURED correction to 설계 §8.3-1 (which put every ``signal_*`` key inside the content
    # digest). The census is read from a DURABLE plane that advances between two ticks of ONE frozen
    # frame — manage runs ~5s against a ~30s scan window and the arrivals write is downstream of
    # execution, so tick 1 reads an empty plane and tick 2 reads its own rows (reproduced: 0 then 1).
    # The journal is keyed by ``decision_id`` (frame + version + facts + action, all identical across
    # those ticks), so digesting the census would report every position's first frame as a
    # DecisionJournalConflict. Excluded, the re-record is the idempotent no-op it actually is.
    for key in _CENSUS_KEYS:
        assert key in _PROVENANCE_KEYS

    bare = _record(_position())
    flowed = _record(_position(), signal_flow=_census())
    later_in_the_same_frame = _record(_position(), signal_flow=_census(same=(9, 4)))

    assert decision_record_digest(flowed) == decision_record_digest(bare)
    assert decision_record_digest(later_in_the_same_frame) == decision_record_digest(flowed)


def test_the_census_still_survives_the_row_and_the_round_trip() -> None:
    # Excluding it from the DIGEST does not exclude it from the PAYLOAD: the numbers are still durable
    # (that is the whole point of the slice), they are just not part of the decision's identity.
    entry = _record(_position(), signal_flow=_census(same=(4, 2), opposite=(1, 1)))

    payload = json.loads(serialize_decision_record(entry))

    assert payload["signal_same_count"] == 4
    assert payload["signal_opposite_weapons"] == 1
    assert deserialize_decision_record(serialize_decision_record(entry)) == entry


def test_a_half_recorded_census_is_rejected() -> None:
    entry = _record(_position(), signal_flow=_census())

    for key in _CENSUS_KEYS:
        with pytest.raises(ValueError, match="signal census"):
            dataclasses.replace(entry, **{key: None})


def test_a_negative_or_impossible_census_is_rejected() -> None:
    entry = _record(_position(), signal_flow=_census())

    with pytest.raises(ValueError, match="signal_same_count"):
        dataclasses.replace(entry, signal_same_count=-1)
    with pytest.raises(ValueError, match="signal_same_weapons cannot exceed"):
        dataclasses.replace(entry, signal_same_weapons=99)
    with pytest.raises(ValueError, match="signal_opposite_weapons cannot exceed"):
        dataclasses.replace(entry, signal_opposite_weapons=99)


def test_a_pre_slice_row_still_decodes_and_keeps_its_digest() -> None:
    entry = _record(_position())
    encoded = serialize_decision_record(entry)

    restored = deserialize_decision_record(encoded)

    assert restored == entry
    assert decision_record_digest(restored) == decision_record_digest(entry)
