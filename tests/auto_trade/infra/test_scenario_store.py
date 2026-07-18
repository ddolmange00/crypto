"""I-3b SqliteScenarioStore: durable scenario persistence + leg CAS + TTL reaper.

Mirrors the effect_store durability contract (BEGIN IMMEDIATE, rowcount==1 CAS,
TTL reaper) for the scenario/watch mutation lane. The codec round-trip tests lock
the frozen ScenarioCandidate / LegRuntime contract (byte-identical re-serialize).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import fields
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.entry.lifecycle import (
    EntryEvent,
    EntryEventType,
    LegRuntime,
    LegState,
    reduce_leg,
)
from auto_trade.infra import scenario_store as _store_mod
from auto_trade.infra.scenario_store import (
    SqliteScenarioStore,
    StoredLeg,
    StoredScenario,
    deserialize_candidate,
    deserialize_runtime,
    serialize_candidate,
    serialize_runtime,
)
from auto_trade.scenario.models import (
    AllocationPlan,
    InvalidationSpec,
    LegRole,
    LegSpec,
    PayoffPlan,
    PriceBand,
    ScenarioCandidate,
    TargetSpec,
    ThesisPlan,
    TriggerSpec,
)
from auto_trade.strategy.models import Side


NOW = datetime(2026, 7, 18, 12, 0, 0, tzinfo=timezone.utc)


def _candidate(
    *,
    scenario_id: str = "scn-1",
    symbol: str = "BTCUSDT",
    created_at: datetime = NOW,
    ttl_hours: float = 1.0,
) -> ScenarioCandidate:
    """Two-leg candidate exercising every nested frozen contract + Optional not_before."""
    leg1 = LegSpec(
        leg_id="leg-1",
        role=LegRole.LEG1,
        anchor_id="poc-anchor",
        band=PriceBand(low=63000.0, high=64000.0, reference=63500.0),
        trigger=TriggerSpec(
            event="reclaim",
            confirmation="close",
            max_wait_seconds=3600,
            timeframe="1h",
        ),
        allocation_frac=0.6,
        on_fail="abort",
    )
    leg2 = LegSpec(
        leg_id="leg-2",
        role=LegRole.LEG2,
        anchor_id="deep-anchor",
        band=PriceBand(low=62000.0, high=63000.0, reference=62500.0),
        trigger=TriggerSpec(
            event="reclaim",
            confirmation="close",
            max_wait_seconds=1800,
            timeframe="15m",
            not_before=created_at + timedelta(minutes=5),
        ),
        allocation_frac=0.4,
        on_fail="hold_leg1",
    )
    return ScenarioCandidate(
        scenario_id=scenario_id,
        input_digest="digest-1",
        strategy_id="A_pullback_swing",
        blueprint_id="A_PULLBACK_SWING_V1",
        blueprint_version=1,
        opinion_id="op-1",
        frame_id="frame-1",
        symbol=symbol,
        side=Side.LONG,
        style="swing",
        created_at=created_at,
        expires_at=created_at + timedelta(hours=ttl_hours),
        legs=(leg1, leg2),
        invalidation=InvalidationSpec(
            anchor_id="poc-anchor",
            boundary=61000.0,
            observation_rule="close_below",
            noise_buffer=10.0,
        ),
        payoff=PayoffPlan(
            targets=(
                TargetSpec(
                    target_id="t1",
                    anchor_id="target-anchor",
                    band=PriceBand(low=66000.0, high=67000.0, reference=66500.0),
                    exit_frac=0.5,
                ),
                TargetSpec(
                    target_id="t2",
                    anchor_id="target-anchor-2",
                    band=PriceBand(low=68000.0, high=69000.0, reference=68500.0),
                    exit_frac=0.5,
                ),
            ),
            runner_policy="trail_structure",
            max_holding_seconds=7200,
        ),
        allocation=AllocationPlan(
            leg_fractions={LegRole.LEG1: 0.6, LegRole.LEG2: 0.4},
            add_reserve_frac=0.0,
            reason="two_leg_split",
        ),
        thesis_plan=ThesisPlan(
            thesis_id="th-1",
            claim="poc magnet reclaim",
            evidence_refs=("vpvr_poc", "swing_low"),
            disqualifiers=("regime_flip",),
            eligibility_conditions=("healthy", "trend"),
            geometry_refs=("leg-1", "leg-2"),
            expected_path="reclaim_and_run",
            invalidation_ref="close_below",
        ),
    )


def _store(tmp_path) -> SqliteScenarioStore:
    return SqliteScenarioStore(tmp_path / "scenarios.db")


# ── codec round-trip (frozen contract byte-identical) ──


def test_candidate_round_trip_is_byte_identical_and_equal() -> None:
    candidate = _candidate()
    encoded = serialize_candidate(candidate)
    decoded = deserialize_candidate(encoded)
    assert decoded == candidate
    # Re-serializing the reconstructed candidate must be byte-identical (deterministic
    # ordering); otherwise the frozen contract was not preserved through the DB.
    assert serialize_candidate(decoded) == encoded


def test_runtime_round_trip_preserves_seen_event_ids_frozenset() -> None:
    runtime = LegRuntime(
        scenario_id="scn-1",
        leg_id="leg-1",
        state=LegState.APPROACHING,
        revision=3,
        last_occurred_at=NOW + timedelta(minutes=2),
        seen_event_ids=frozenset({"e-3", "e-1", "e-2"}),
    )
    encoded = serialize_runtime(runtime)
    decoded = deserialize_runtime(encoded)
    assert decoded == runtime
    assert decoded.seen_event_ids == frozenset({"e-1", "e-2", "e-3"})
    # Deterministic (sorted) seen-id ordering keeps re-serialize byte-identical.
    assert serialize_runtime(decoded) == encoded
    assert '["e-1","e-2","e-3"]' in encoded


def test_codec_payload_covers_every_dataclass_field() -> None:
    # Coverage lock (quant #4): every field of every frozen contract the codec serializes
    # must have a matching payload key. A new defaulted field added to any of these without
    # a codec update would silently round-trip to its default (quiet data loss) — comparing
    # payload keys to dataclasses.fields() fails loudly here instead.
    candidate = _candidate()
    cases = [
        (_store_mod._candidate_payload(candidate), ScenarioCandidate),
        (_store_mod._leg_payload(candidate.legs[1]), LegSpec),  # leg-2 sets not_before
        (_store_mod._trigger_payload(candidate.legs[1].trigger), TriggerSpec),
        (_store_mod._band_payload(candidate.legs[0].band), PriceBand),
        (_store_mod._invalidation_payload(candidate.invalidation), InvalidationSpec),
        (_store_mod._target_payload(candidate.payoff.targets[0]), TargetSpec),
        (_store_mod._payoff_payload(candidate.payoff), PayoffPlan),
        (_store_mod._allocation_payload(candidate.allocation), AllocationPlan),
        (_store_mod._thesis_payload(candidate.thesis_plan), ThesisPlan),
    ]
    for payload, cls in cases:
        assert set(payload) == {f.name for f in fields(cls)}, cls.__name__

    # LegRuntime's payload is built inline in serialize_runtime — parse it back and compare.
    runtime = LegRuntime(
        scenario_id="scn-1",
        leg_id="leg-1",
        state=LegState.APPROACHING,
        revision=2,
        last_occurred_at=NOW + timedelta(minutes=1),
        seen_event_ids=frozenset({"e-1"}),
    )
    runtime_payload = json.loads(serialize_runtime(runtime))
    assert set(runtime_payload) == {f.name for f in fields(LegRuntime)}


# ── write / replay-safety ──


def test_write_candidate_persists_scenario_and_initial_legs(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate()

    assert store.write_candidate(candidate) is True

    stored = store.active_scenarios(NOW)
    assert len(stored) == 1
    assert isinstance(stored[0], StoredScenario)
    assert stored[0].candidate == candidate
    legs = stored[0].legs
    assert {leg.leg_id for leg in legs} == {"leg-1", "leg-2"}
    for leg in legs:
        assert isinstance(leg, StoredLeg)
        assert leg.runtime.state is LegState.WAITING
        assert leg.runtime.revision == 0
        assert leg.runtime.seen_event_ids == frozenset()
        assert leg.revision == 0


def test_duplicate_write_is_replay_safe_and_preserves_advanced_legs(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    assert store.write_candidate(candidate) is True

    # Advance leg-1 one revision, then a duplicate scan write of the same scenario must
    # NOT reset it back to WAITING/revision 0 (UNIQUE conflict -> keep existing).
    leg = next(l for l in store.active_scenarios(NOW)[0].legs if l.leg_id == "leg-1")
    event = EntryEvent(
        event_id="e-approach",
        scenario_id="scn-1",
        leg_id="leg-1",
        kind=EntryEventType.APPROACHED,
        revision=1,
        occurred_at=NOW + timedelta(minutes=1),
    )
    advanced = reduce_leg(leg.runtime, event)
    assert store.apply_leg_event(
        "scn-1", "leg-1", advanced, expected_revision=0
    ) is True

    assert store.write_candidate(candidate) is False  # duplicate -> ignored

    leg_after = next(
        l for l in store.active_scenarios(NOW)[0].legs if l.leg_id == "leg-1"
    )
    assert leg_after.runtime.state is LegState.APPROACHING
    assert leg_after.runtime.revision == 1
    assert leg_after.revision == 1


# ── revision CAS ──


def test_apply_leg_event_conflict_returns_false_and_leaves_row(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    leg = next(l for l in store.active_scenarios(NOW)[0].legs if l.leg_id == "leg-1")
    event = EntryEvent(
        event_id="e-approach",
        scenario_id="scn-1",
        leg_id="leg-1",
        kind=EntryEventType.APPROACHED,
        revision=1,
        occurred_at=NOW + timedelta(minutes=1),
    )
    advanced = reduce_leg(leg.runtime, event)

    # First CAS on revision 0 wins.
    assert store.apply_leg_event("scn-1", "leg-1", advanced, expected_revision=0) is True
    # A stale racer that still expects revision 0 loses (rowcount 0 -> skip), and the
    # row is left at revision 1 (at-least-once safe: the racer re-reads next tick).
    assert store.apply_leg_event("scn-1", "leg-1", advanced, expected_revision=0) is False
    leg_after = next(
        l for l in store.active_scenarios(NOW)[0].legs if l.leg_id == "leg-1"
    )
    assert leg_after.revision == 1


def test_apply_leg_event_rejects_non_monotonic_revision(tmp_path) -> None:
    store = _store(tmp_path)
    store.write_candidate(_candidate())
    leg = next(l for l in store.active_scenarios(NOW)[0].legs if l.leg_id == "leg-1")
    # A runtime whose revision is not exactly expected+1 violates the +1 monotonic
    # CAS contract (reduce_leg advances by exactly one) -> reject before touching DB.
    stale = LegRuntime(
        scenario_id="scn-1",
        leg_id="leg-1",
        state=LegState.APPROACHING,
        revision=5,
        last_occurred_at=NOW + timedelta(minutes=1),
        seen_event_ids=frozenset({"e-approach"}),
    )
    with pytest.raises(ValueError, match="monotonic"):
        store.apply_leg_event("scn-1", "leg-1", stale, expected_revision=0)


def test_read_raises_when_revision_column_diverges_from_runtime(tmp_path) -> None:
    # The revision column and runtime.revision are written together under one CAS; a
    # divergence means out-of-band corruption. Reads must surface it (raise) rather than
    # return a leg whose stale column would jam every future CAS — a silently stuck leg.
    store = _store(tmp_path)
    store.write_candidate(_candidate())

    connection = sqlite3.connect(tmp_path / "scenarios.db")
    try:
        connection.execute(
            "UPDATE scenario_legs SET revision = 9 WHERE scenario_id = ? AND leg_id = ?",
            ("scn-1", "leg-1"),
        )
        connection.commit()
    finally:
        connection.close()

    # runtime_json still says revision 0 while the column now says 9.
    with pytest.raises(ValueError, match="revision mismatch"):
        store.read_leg("scn-1", "leg-1")
    # active_scenarios reads the same rows and must surface the same break.
    with pytest.raises(ValueError, match="revision mismatch"):
        store.active_scenarios(NOW)


# ── TTL reaper ──


def test_reaper_deletes_expired_scenarios_and_their_legs(tmp_path) -> None:
    store = _store(tmp_path)
    fresh = _candidate(scenario_id="scn-fresh", created_at=NOW, ttl_hours=2.0)
    stale = _candidate(
        scenario_id="scn-stale",
        symbol="ETHUSDT",
        created_at=NOW - timedelta(hours=3),
        ttl_hours=1.0,
    )
    store.write_candidate(fresh)
    store.write_candidate(stale)

    reaped = store.reap_expired(NOW)
    assert reaped == 1

    remaining = {s.candidate.scenario_id for s in store.active_scenarios(NOW)}
    assert remaining == {"scn-fresh"}
    # Legs of the reaped scenario are gone (row deletion caps seen_event_ids growth).
    assert store.read_leg("scn-stale", "leg-1") is None
    assert store.read_leg("scn-fresh", "leg-1") is not None


def test_active_scenarios_excludes_expired_without_reaping(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate(ttl_hours=1.0)
    store.write_candidate(candidate)
    # At/after expiry the scenario is not returned as active even before the reaper runs.
    assert store.active_scenarios(NOW + timedelta(hours=2)) == ()
