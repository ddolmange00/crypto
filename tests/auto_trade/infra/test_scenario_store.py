"""I-3b SqliteScenarioStore: durable scenario persistence + leg CAS + TTL reaper.

Mirrors the effect_store durability contract (BEGIN IMMEDIATE, rowcount==1 CAS,
TTL reaper) for the scenario/watch mutation lane. The codec round-trip tests lock
the frozen ScenarioCandidate / LegRuntime contract (byte-identical re-serialize).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.entry.idempotency import (
    build_entry_intent,
    expected_entry_intent_payload_digest,
)
from auto_trade.entry.lifecycle import (
    EntryEvent,
    EntryEventType,
    LegRuntime,
    LegState,
    reduce_leg,
)
from auto_trade.entry.models import EntryIntent, TriggerEvidence
from auto_trade.infra import scenario_store as _store_mod
from auto_trade.infra.scenario_store import (
    SqliteScenarioStore,
    StoredLeg,
    StoredScenario,
    deserialize_candidate,
    deserialize_intent,
    deserialize_runtime,
    serialize_candidate,
    serialize_intent,
    serialize_runtime,
)
from auto_trade.scenario.edge import CellKey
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
    market_overlays: tuple = (),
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
        market_overlays=market_overlays,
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


def test_overlay_stamp_survives_the_durable_round_trip() -> None:
    """The overlay stamp must reach the DB, or conditioning net-R on it later is impossible.

    This is the persistence half of the VOL_SHOCK demotion (observe/models.OBSERVE_ONLY_OVERLAYS):
    the overlay stops gating, so the ONLY way the information survives is this column.
    """
    candidate = _candidate(market_overlays=("vol_shock",))
    encoded = serialize_candidate(candidate)
    assert '"market_overlays":["vol_shock"]' in encoded
    decoded = deserialize_candidate(encoded)
    assert decoded.market_overlays == ("vol_shock",)
    assert serialize_candidate(decoded) == encoded


def test_legacy_row_without_the_overlay_stamp_still_decodes() -> None:
    """Rows written before the field existed must stay readable (they decode to no overlays).

    Honest reading: every pre-demotion stored scenario provably had no gating overlay active,
    because the old gate DEFERRED those frames outright.
    """
    payload = json.loads(serialize_candidate(_candidate()))
    payload.pop("market_overlays")
    decoded = deserialize_candidate(json.dumps(payload))
    assert decoded.market_overlays == ()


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


def test_active_scenarios_surfaces_expired_scenario_in_include_set(tmp_path) -> None:
    # 42i-e join-gap fix: a scenario held by a live position (in the reaper's protect-set) survives
    # past expiry, but the plain expiry filter would still hide it from the manage join. The
    # include_scenario_ids carve-out surfaces exactly that expired-but-protected scenario so the
    # manage tick keeps reading its thesis/SL/TP spec — the same open-position SSOT the reaper uses.
    store = _store(tmp_path)
    held = _candidate(scenario_id="scn-held", created_at=NOW - timedelta(hours=3), ttl_hours=1.0)
    orphan = _candidate(
        scenario_id="scn-orphan",
        symbol="ETHUSDT",
        created_at=NOW - timedelta(hours=3),
        ttl_hours=1.0,
    )
    store.write_candidate(held)
    store.write_candidate(orphan)

    # Both are expired at NOW. Without the include set the join is empty (pure expiry semantics).
    assert store.active_scenarios(NOW) == ()
    # With the held scenario in the include set it is surfaced; the unprotected orphan stays hidden.
    surfaced = store.active_scenarios(NOW, include_scenario_ids=frozenset({"scn-held"}))
    assert {s.candidate.scenario_id for s in surfaced} == {"scn-held"}
    # The surfaced scenario carries its full thesis spec (disqualifiers reach the manage tick).
    assert surfaced[0].candidate.thesis_plan.disqualifiers


def test_active_scenarios_include_set_does_not_duplicate_live_scenario(tmp_path) -> None:
    # A still-active scenario whose id is ALSO in the include set is returned exactly once (the
    # expiry branch and the include branch must not both admit it).
    store = _store(tmp_path)
    live = _candidate(scenario_id="scn-live", ttl_hours=2.0)
    store.write_candidate(live)
    surfaced = store.active_scenarios(NOW, include_scenario_ids=frozenset({"scn-live"}))
    assert [s.candidate.scenario_id for s in surfaced] == ["scn-live"]


def test_reap_expired_skips_scenarios_with_a_live_open_position(tmp_path) -> None:
    # A scenario with a live shadow position (in protected_scenario_ids) must survive the TTL
    # reaper even when expired: the exit/manage lanes still read its SL/TP/invalidation while
    # the position is open. Its expired sibling with no open position is still reaped.
    store = _store(tmp_path)
    held = _candidate(
        scenario_id="scn-held",
        created_at=NOW - timedelta(hours=3),
        ttl_hours=1.0,
    )
    orphan = _candidate(
        scenario_id="scn-orphan",
        symbol="ETHUSDT",
        created_at=NOW - timedelta(hours=3),
        ttl_hours=1.0,
    )
    store.write_candidate(held)
    store.write_candidate(orphan)

    reaped = store.reap_expired(NOW, protected_scenario_ids=frozenset({"scn-held"}))
    assert reaped == 1

    # Row survival is what the protection guarantees (active_scenarios still filters expired
    # regardless of reaping): the protected scenario's rows remain readable for the exit/manage
    # lanes, the unprotected orphan's rows are deleted.
    assert store.read_leg("scn-held", "leg-1") is not None
    assert store.read_leg("scn-orphan", "leg-1") is None


# ── durable intent outbox (I-3c) ──


def _intent_for(candidate: ScenarioCandidate, leg_id: str = "leg-1") -> EntryIntent:
    leg = next(item for item in candidate.legs if item.leg_id == leg_id)
    evidence = TriggerEvidence(
        frame_id=candidate.frame_id,
        observed_at=candidate.created_at + timedelta(minutes=1),
        evidence_refs=("vpvr_poc", "swing_low"),
        facts={"reclaim": True, "rvol": 2.5, "levels": 3},
    )
    cell_key = CellKey(
        strategy_id=candidate.strategy_id,
        regime="trend",
        side=candidate.side,
        style=candidate.style,
    )
    return build_entry_intent(
        candidate, leg, evidence, decision_id="dec-1", cell_key=cell_key
    )


def _approach(leg_id: str = "leg-1") -> EntryEvent:
    return EntryEvent(
        event_id=f"e-approach-{leg_id}",
        scenario_id="scn-1",
        leg_id=leg_id,
        kind=EntryEventType.APPROACHED,
        revision=1,
        occurred_at=NOW + timedelta(minutes=1),
    )


def test_intent_round_trip_is_byte_identical_and_preserves_digest() -> None:
    intent = _intent_for(_candidate())
    encoded = serialize_intent(intent)
    decoded = deserialize_intent(encoded)
    assert decoded == intent
    assert decoded.payload_digest == intent.payload_digest
    # Deterministic ordering keeps the reconstructed intent byte-identical through the DB.
    assert serialize_intent(decoded) == encoded


def test_intent_payload_covers_every_dataclass_field() -> None:
    # Coverage lock: every field of EntryIntent (and the nested CellKey / TriggerEvidence)
    # must have a payload key, else a new defaulted field would silently round-trip to its
    # default (quiet data loss).
    intent = _intent_for(_candidate())
    assert set(_store_mod._intent_payload(intent)) == {
        f.name for f in fields(EntryIntent)
    }
    assert set(_store_mod._cell_key_payload(intent.cell_key)) == {
        f.name for f in fields(CellKey)
    }
    assert set(_store_mod._trigger_evidence_payload(intent.trigger_evidence)) == {
        f.name for f in fields(TriggerEvidence)
    }


def test_landed_cas_persists_the_intent_atomically(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    leg = store.read_leg("scn-1", "leg-1")
    advanced = reduce_leg(leg.runtime, _approach())

    assert store.apply_leg_event(
        "scn-1", "leg-1", advanced, expected_revision=0, intent=intent
    ) is True

    ready = store.read_ready_intents()
    assert len(ready) == 1
    assert ready[0] == intent


def test_lost_cas_writes_no_intent(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    leg = store.read_leg("scn-1", "leg-1")
    advanced = reduce_leg(leg.runtime, _approach())

    # An unrelated writer advances the leg to revision 1 first (no intent).
    assert store.apply_leg_event("scn-1", "leg-1", advanced, expected_revision=0) is True
    # The intent-carrying frame still expects revision 0 -> loses the CAS -> no outbox row.
    assert store.apply_leg_event(
        "scn-1", "leg-1", advanced, expected_revision=0, intent=intent
    ) is False
    assert store.read_ready_intents() == ()


def test_intent_must_belong_to_the_advancing_leg(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate, leg_id="leg-1")
    leg2 = store.read_leg("scn-1", "leg-2")
    advanced_leg2 = reduce_leg(leg2.runtime, _approach("leg-2"))

    with pytest.raises(ValueError, match="belong"):
        store.apply_leg_event(
            "scn-1", "leg-2", advanced_leg2, expected_revision=0, intent=intent
        )
    # Failed transaction leaves no outbox row and no leg advance.
    assert store.read_ready_intents() == ()
    assert store.read_leg("scn-1", "leg-2").revision == 0


def test_mark_consumed_is_an_exactly_once_cas(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    leg = store.read_leg("scn-1", "leg-1")
    advanced = reduce_leg(leg.runtime, _approach())
    store.apply_leg_event("scn-1", "leg-1", advanced, expected_revision=0, intent=intent)

    assert len(store.read_ready_intents()) == 1
    assert store.mark_consumed(intent.intent_id) is True
    assert store.read_ready_intents() == ()
    # A second consume (or an unknown id) is a no-op CAS.
    assert store.mark_consumed(intent.intent_id) is False
    assert store.mark_consumed("entry-does-not-exist") is False


def test_reap_intents_prunes_expired_ready_but_keeps_live_ones(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    leg = store.read_leg("scn-1", "leg-1")
    advanced = reduce_leg(leg.runtime, _approach())
    store.apply_leg_event("scn-1", "leg-1", advanced, expected_revision=0, intent=intent)

    # A READY intent before its expiry survives the reaper.
    assert store.reap_intents(intent.created_at) == 0
    assert len(store.read_ready_intents()) == 1

    # Past its expiry, an unconsumed READY intent is pruned (the order lane never took it).
    assert store.reap_intents(intent.expires_at + timedelta(seconds=1)) == 1
    assert store.read_ready_intents() == ()


def test_reap_intents_preserves_a_protected_ready_intent_past_expiry(tmp_path) -> None:
    # S1-5: a filled-but-unprotected entry keeps its intent past expiry so a later tick can
    # place the deferred stop — pruning it would strand an unprotected shadow position.
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    leg = store.read_leg("scn-1", "leg-1")
    advanced = reduce_leg(leg.runtime, _approach())
    store.apply_leg_event("scn-1", "leg-1", advanced, expected_revision=0, intent=intent)

    # Past expiry but flagged as protection-owing: preserved, not pruned.
    reaped = store.reap_intents(
        intent.expires_at + timedelta(seconds=1),
        protected_intent_ids=frozenset({intent.intent_id}),
    )
    assert reaped == 0
    assert len(store.read_ready_intents()) == 1

    # Once protection is credited (no longer in the preserve set), the reaper prunes it.
    assert store.reap_intents(intent.expires_at + timedelta(seconds=1)) == 1
    assert store.read_ready_intents() == ()


def test_reap_intents_prunes_a_consumed_intent_regardless_of_expiry(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    leg = store.read_leg("scn-1", "leg-1")
    advanced = reduce_leg(leg.runtime, _approach())
    store.apply_leg_event("scn-1", "leg-1", advanced, expected_revision=0, intent=intent)
    assert store.mark_consumed(intent.intent_id) is True

    # A CONSUMED intent is history; it is pruned even though its expiry has not passed.
    assert store.reap_intents(intent.created_at) == 1
    assert store.reap_intents(intent.created_at) == 0


def test_replayed_intent_insert_is_idempotent(tmp_path) -> None:
    # A crash-recovery replay of the same emitted intent must not duplicate the outbox row
    # (INSERT OR IGNORE on the intent_id PK). Simulated via a direct duplicate CAS lane by
    # re-seeding the leg to revision 0 and re-applying the identical intent.
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    leg = store.read_leg("scn-1", "leg-1")
    advanced = reduce_leg(leg.runtime, _approach())
    assert store.apply_leg_event(
        "scn-1", "leg-1", advanced, expected_revision=0, intent=intent
    ) is True

    connection = sqlite3.connect(tmp_path / "scenarios.db")
    try:
        connection.execute(
            "UPDATE scenario_legs SET runtime_json = ?, revision = 0 "
            "WHERE scenario_id = ? AND leg_id = ?",
            (serialize_runtime(leg.runtime), "scn-1", "leg-1"),
        )
        connection.commit()
    finally:
        connection.close()

    assert store.apply_leg_event(
        "scn-1", "leg-1", advanced, expected_revision=0, intent=intent
    ) is True
    assert len(store.read_ready_intents()) == 1


def test_conflicting_payload_for_same_intent_id_raises_and_rolls_back_cas(tmp_path):
    # Crash-replay defense: a same-intent_id row carrying a DIFFERENT payload_digest is a
    # divergence. INSERT OR IGNORE would silently keep the stale row while the CAS lands,
    # breaking the "a landed CAS means THIS payload was recorded" contract. The conflict
    # must raise and roll the whole transaction back (CAS included).
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    leg = store.read_leg("scn-1", "leg-1")
    advanced = reduce_leg(leg.runtime, _approach())
    assert store.apply_leg_event(
        "scn-1", "leg-1", advanced, expected_revision=0, intent=intent
    ) is True

    # Re-seed the leg to revision 0 so the CAS could land again on replay.
    connection = sqlite3.connect(tmp_path / "scenarios.db")
    try:
        connection.execute(
            "UPDATE scenario_legs SET runtime_json = ?, revision = 0 "
            "WHERE scenario_id = ? AND leg_id = ?",
            (serialize_runtime(leg.runtime), "scn-1", "leg-1"),
        )
        connection.commit()
    finally:
        connection.close()

    # Same intent_id (logical key unchanged), different payload -> different digest.
    forged = replace(intent, allocation_frac=intent.allocation_frac / 2)
    forged = replace(
        forged, payload_digest=expected_entry_intent_payload_digest(forged)
    )
    assert forged.intent_id == intent.intent_id
    assert forged.payload_digest != intent.payload_digest

    with pytest.raises(ValueError, match="payload digest conflict"):
        store.apply_leg_event(
            "scn-1", "leg-1", advanced, expected_revision=0, intent=forged
        )

    # Rollback: the CAS did not land (leg still at revision 0) and the outbox still holds
    # only the original payload — the forged one never touched the store.
    assert store.read_leg("scn-1", "leg-1").revision == 0
    ready = store.read_ready_intents()
    assert len(ready) == 1
    assert ready[0] == intent
