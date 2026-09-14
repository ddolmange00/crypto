"""I-3b SqliteScenarioStore: durable scenario persistence + leg CAS + TTL reaper.

Mirrors the effect_store durability contract (BEGIN IMMEDIATE, rowcount==1 CAS,
TTL reaper) for the scenario/watch mutation lane. The codec round-trip tests lock
the frozen ScenarioCandidate / LegRuntime contract (byte-identical re-serialize).
"""

from __future__ import annotations

import json
import hashlib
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
from auto_trade.entry.models import EntryIntent, TriggerEvidence, ValidationCursor
from auto_trade.infra import scenario_store as _store_mod
from auto_trade.infra.scenario_store import (
    WRITE_INSERTED,
    WRITE_REPLAY_NOOP,
    WRITE_SKIPPED_PROGRESS,
    WRITE_SUPERSEDED,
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
    ScenarioHypothesis,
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
    strategy_id: str = None,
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
        # 04-6 dedup(2026-08-05): setup key 기본값을 scenario_id 에서 유도 — 이 파일의 다수
        # 테스트가 "복수 시나리오 공존"을 전제하는데, 같은 setup 키면 dedup 이 정리해버린다.
        # 같은 setup 의 dedup 거동 자체는 전용 테스트가 명시 strategy_id 로 검증한다.
        strategy_id=strategy_id or f"strat:{scenario_id}",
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


def test_s1x_read_charter_spec_preserves_entry_declarations(tmp_path) -> None:
    from auto_trade.scenario.models import ManagementCharterSpec, ThesisKind, ExitStyle

    target = TargetSpec("tp1", "entry-target", PriceBand(110.0, 110.0, 110.0), 0.60)
    spec = ManagementCharterSpec(
        ThesisKind.CONTINUATION, ExitStyle.SWING, 1.0, 1, (1.0,),
        "3m", 2.5, 14, "trend", 3600, second_entry="BOTH",
        tp1_target=target, breakeven_min_r=1.5, runner_policy="trail_structure",
    )
    base = _candidate()
    candidate = replace(
        base, charter_spec=spec, second_entry="BOTH",
        payoff=replace(base.payoff, targets=(target,), runner_policy=spec.runner_policy),
    )
    store = _store(tmp_path)
    assert store.write_candidate(candidate) == WRITE_INSERTED
    restored = store.read_charter_spec(candidate.scenario_id)
    assert restored.tp1_target == target
    assert restored.tp1_target.exit_frac == 0.60
    assert restored.breakeven_min_r == 1.5
    assert restored.runner_policy == spec.runner_policy
    assert restored.second_entry == "BOTH"
    assert serialize_candidate(deserialize_candidate(serialize_candidate(candidate))) == serialize_candidate(candidate)

    # The absent pre-S1' declarations retain both their defaults and payload bytes.
    legacy_payload = {
        key: value for key, value in json.loads(serialize_candidate(candidate))["charter_spec"].items()
        if key not in {"tp1_target", "breakeven_min_r", "runner_policy", "second_entry"}
    }
    legacy = _store_mod._charter_spec_from(legacy_payload)
    assert (legacy.tp1_target, legacy.breakeven_min_r, legacy.runner_policy, legacy.second_entry) == (
        None, 1.0, "structure_trail", "NONE",
    )
    assert json.dumps(_store_mod._charter_spec_payload(legacy), sort_keys=True) == json.dumps(legacy_payload, sort_keys=True)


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
    candidate = replace(_candidate(), closed_setup_source_digest="closed-setup-window",
                        closed_setup_at=NOW)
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
        expected = {f.name for f in fields(cls)}
        # S2′ (2026-09-14): ``second_entry`` is CONDITIONAL like the intent's ``premise`` — the
        # candidate payload is compared byte-for-byte against stored rows, so it is emitted only
        # when the blueprint declared it (``None`` = pre-S2′ row, restored as the charter's value).
        if cls is ScenarioCandidate and candidate.second_entry is None:
            expected -= {"second_entry"}
        assert set(payload) == expected, cls.__name__
    declared = replace(candidate, second_entry="BOTH")
    assert "second_entry" in _store_mod._candidate_payload(declared)
    assert deserialize_candidate(serialize_candidate(declared)) == declared

    assert deserialize_candidate(serialize_candidate(candidate)) == candidate
    legacy = _candidate()
    assert "closed_setup_at" not in json.loads(serialize_candidate(legacy))
    assert deserialize_candidate(serialize_candidate(legacy)) == legacy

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

    assert store.write_candidate(candidate) == WRITE_INSERTED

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
    assert store.write_candidate(candidate) == WRITE_INSERTED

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

    assert store.write_candidate(candidate) == WRITE_REPLAY_NOOP  # duplicate -> ignored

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
    #
    # ``premise`` (U3) is the ONE deliberately CONDITIONAL key, and the lock is strengthened
    # rather than relaxed for it: it must be present whenever the field is set, and absent
    # exactly when the field is ``None``. ``serialize_intent`` output is compared byte-for-byte
    # against stored rows in three places, so always emitting ``"premise": null`` would make
    # every PRE-U3 stored intent fail its own re-derivation after the upgrade.
    candidate = _candidate()
    intent = _intent_for(candidate)
    assert intent.premise is None
    # ``planned_add`` (S2′, 2026-09-14) follows the same conditional contract as ``premise``:
    # present iff the LEG1 intent carries a sibling ADD reference, absent for a pre-S2′ row.
    assert intent.planned_add is None
    assert set(_store_mod._intent_payload(intent)) == {
        f.name for f in fields(EntryIntent)
    } - {"premise", "planned_add"}

    from auto_trade.entry.premise import build_premise_set
    from auto_trade.observe.models import MarketConditionSet, MarketRegime

    leg = next(item for item in candidate.legs if item.leg_id == intent.leg_id)
    premised = replace(intent, premise=build_premise_set(
        candidate, leg,
        MarketConditionSet(MarketRegime.TREND, frozenset(), ("fixture",), intent.created_at, 1),
        confirmed_beyond_band=intent.trigger_evidence.confirmed_beyond_band,
        validation_contract_digest=None,
        validated_through=intent.created_at,
    ))
    assert set(_store_mod._intent_payload(premised)) == {
        f.name for f in fields(EntryIntent)
    } - {"planned_add"}
    assert deserialize_intent(serialize_intent(premised)).premise == premised.premise
    assert set(_store_mod._cell_key_payload(intent.cell_key)) == {
        f.name for f in fields(CellKey)
    }
    assert set(_store_mod._trigger_evidence_payload(intent.trigger_evidence)) == {
        f.name for f in fields(TriggerEvidence)
    }


def test_intent_round_trip_preserves_the_trigger_confirmation_placement() -> None:
    """트리거가 선언한 확정 위치는 durable outbox 를 건너서도 살아남아야 한다 — 이 사실이
    복원되지 않으면 재시작 후 reclaim 확정 intent 가 inside-band 영역으로 재판정된다(영구 보류)."""
    candidate = _candidate()
    leg = next(item for item in candidate.legs if item.leg_id == "leg-1")
    evidence = replace(
        _intent_for(candidate).trigger_evidence, confirmed_beyond_band=True
    )
    intent = build_entry_intent(
        candidate,
        leg,
        evidence,
        decision_id="dec-1",
        cell_key=CellKey(
            strategy_id=candidate.strategy_id,
            regime="trend",
            side=candidate.side,
            style=candidate.style,
        ),
    )

    decoded = deserialize_intent(serialize_intent(intent))

    assert decoded.trigger_evidence.confirmed_beyond_band is True
    assert decoded == intent
    assert serialize_intent(decoded) == serialize_intent(intent)


def test_stored_intent_without_the_placement_key_reads_as_inside_band() -> None:
    """구 durable outbox 호환: 키 없는 저장 intent = 보수적 inside-band 로 복원(넓은 쪽 추정 금지)."""
    intent = _intent_for(_candidate())
    legacy_payload = json.loads(serialize_intent(intent))
    legacy_payload["trigger_evidence"].pop("confirmed_beyond_band")

    legacy = deserialize_intent(json.dumps(legacy_payload))

    assert legacy.trigger_evidence.confirmed_beyond_band is False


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


def test_unreadable_ready_intent_is_quarantined_without_blocking_valid_work(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    leg = store.read_leg("scn-1", "leg-1")
    advanced = reduce_leg(leg.runtime, _approach())
    store.apply_leg_event("scn-1", "leg-1", advanced, expected_revision=0, intent=intent)
    with sqlite3.connect(store._path) as connection:
        connection.execute(
            "INSERT INTO intents (intent_id, intent_json, state, created_at) "
            "VALUES ('intent-poison', 'NOT-JSON', 'ready', ?)",
            (NOW.isoformat(),),
        )

    # Production order is reap_intents -> read_ready_intents. The first call must quarantine
    # poison itself, otherwise read_ready_intents is never reached by the entry tick.
    assert store.reap_intents(NOW) == 0
    assert store.read_ready_intents() == (intent,)
    with sqlite3.connect(store._path) as connection:
        state = connection.execute(
            "SELECT state FROM intents WHERE intent_id='intent-poison'"
        ).fetchone()[0]
    assert state == "quarantined"
    assert store.read_ready_intents() == (intent,)  # restart/tick retry never re-parses poison


def test_resolve_intent_atomically_consumes_and_terminalizes_owning_leg(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _reap_candidate("scn-resolve")
    store.write_candidate(candidate)
    intent = _intent_for(candidate, "leg-0")
    _force_leg(
        store,
        candidate,
        "leg-0",
        LegState.INTENT_EMITTED,
        occurred_at=NOW,
        intent=intent,
    )

    assert store.resolve_intent(
        intent.intent_id,
        event_kind=EntryEventType.INVALIDATED,
        occurred_at=NOW + timedelta(seconds=1),
    ) is True
    assert store.read_ready_intents() == ()
    resolved = store.read_leg(candidate.scenario_id, "leg-0")
    assert resolved.runtime.state is LegState.INVALIDATED
    assert resolved.runtime.revision == 2
    assert store.resolve_intent(
        intent.intent_id,
        event_kind=EntryEventType.INVALIDATED,
        occurred_at=NOW + timedelta(seconds=2),
    ) is False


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
    assert store.read_leg("scn-1", "leg-1").runtime.state is LegState.EXPIRED


def test_reap_intents_preserves_watcher_invalidation_cause_at_ttl_boundary(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _reap_candidate("scn-invalidated-before-intent-expiry")
    store.write_candidate(candidate)
    intent = _intent_for(candidate, "leg-0")
    _force_leg(
        store,
        candidate,
        "leg-0",
        LegState.INTENT_EMITTED,
        occurred_at=NOW,
        intent=intent,
    )
    current = store.read_leg(candidate.scenario_id, "leg-0")
    invalidated = reduce_leg(
        current.runtime,
        EntryEvent(
            event_id="closed-bar-before-ttl",
            scenario_id=candidate.scenario_id,
            leg_id="leg-0",
            kind=EntryEventType.INVALIDATED,
            revision=current.revision + 1,
            occurred_at=intent.expires_at,
        ),
    )
    assert store.apply_leg_event(
        candidate.scenario_id,
        "leg-0",
        invalidated,
        expected_revision=current.revision,
    )

    assert store.reap_intents(intent.expires_at) == 1
    assert store.read_ready_intents() == ()
    assert (
        store.read_leg(candidate.scenario_id, "leg-0").runtime.state
        is LegState.INVALIDATED
    )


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
    assert store.read_leg("scn-1", "leg-1").runtime.state is LegState.EXPIRED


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


# ── reap efficiency / lock-error surfacing (chronic 'database is locked' regression) ──


def test_reap_never_deletes_no_clock_expiry_scenario(tmp_path) -> None:
    # A no-clock-expiry setup (candidate.expires_at is None) stores the _NO_CLOCK_EXPIRY_SENTINEL
    # (year 9999) and must NEVER be reaped by the clock — only invalidation kills it. The fast-reap
    # SQL pre-filter (``WHERE expires_at <= now``) must exclude that sentinel even far in the future
    # while a real-expiry sibling at the same instant IS reaped. This is the row class that
    # accumulated to ~25k rows in production (nothing reaps it), whose full-table Python scan inside
    # BEGIN IMMEDIATE held the write lock long enough to starve every concurrent write_candidate.
    store = _store(tmp_path)
    immortal = replace(
        _candidate(scenario_id="scn-immortal", created_at=NOW), expires_at=None
    )
    mortal = _candidate(
        scenario_id="scn-mortal", symbol="ETHUSDT", created_at=NOW, ttl_hours=1.0
    )
    store.write_candidate(immortal)
    store.write_candidate(mortal)

    far_future = NOW + timedelta(days=3650)  # decade later, still far below the 9999 sentinel
    reaped = store.reap_expired(far_future)
    assert reaped == 1  # the mortal one only

    remaining = {s.candidate.scenario_id for s in store.active_scenarios(far_future)}
    assert remaining == {"scn-immortal"}
    assert store.read_leg("scn-immortal", "leg-1") is not None
    assert store.read_leg("scn-mortal", "leg-1") is None
    # The surviving row round-trips as a genuine no-expiry candidate (the 9999 column is storage
    # plumbing; candidate_json stays the source of truth and keeps expires_at None).
    assert store.active_scenarios(far_future)[0].candidate.expires_at is None


def test_write_candidate_surfaces_real_lock_error_not_rollback_mask(tmp_path) -> None:
    # When BEGIN IMMEDIATE fails because another writer holds the lock past the busy timeout, the
    # except handler must re-raise the REAL "database is locked" — not mask it behind an
    # unconditional ROLLBACK's "cannot rollback - no transaction is active". Regression for the live
    # chronic failure whose surfaced exception hid the true cause on every starved candidate write.
    db = tmp_path / "scenarios.db"
    store = SqliteScenarioStore(db)

    # Force the store's own connections to give up fast (instead of the 10s production timeout).
    def _fast_connect() -> sqlite3.Connection:
        conn = sqlite3.connect(str(db), timeout=0.2, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    store._connect = _fast_connect  # type: ignore[method-assign]

    # A separate connection holds the write lock so the store's BEGIN IMMEDIATE times out.
    holder = sqlite3.connect(str(db), timeout=5, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute(
        "INSERT INTO scenarios (scenario_id, candidate_json, created_at, expires_at, status) "
        "VALUES ('lock-holder', '{}', 't', 't', 'active')"
    )
    try:
        with pytest.raises(sqlite3.OperationalError) as excinfo:
            store.write_candidate(_candidate())
        message = str(excinfo.value)
        assert "locked" in message, message
        assert "cannot rollback" not in message, message  # the masking bug is fixed
    finally:
        holder.execute("ROLLBACK")
        holder.close()


def test_write_candidate_normalizes_non_utc_expiry_to_utc_column(tmp_path) -> None:
    # The reap-path lexical ``WHERE expires_at <= now`` filter is correct only when every stored
    # expires_at shares the UTC ``+00:00`` offset (ISO-8601 lexical order == chronological order
    # within one offset). ScenarioCandidate enforces tz-aware but NOT UTC, so write_candidate
    # normalizes the column to UTC at the write boundary. A candidate whose expires_at is a +09:00
    # instant must (a) land in the column as a ``+00:00`` string and (b) reap at the true
    # chronological instant — never late, never early — regardless of the source offset.
    store = _store(tmp_path)
    kst = timezone(timedelta(hours=9))
    expiry_kst = datetime(2026, 7, 18, 22, 0, 0, tzinfo=kst)  # == 2026-07-18T13:00:00+00:00 (NOW+1h)
    cand = replace(_candidate(scenario_id="scn-kst"), expires_at=expiry_kst)
    store.write_candidate(cand)

    raw = (
        sqlite3.connect(str(tmp_path / "scenarios.db"))
        .execute("SELECT expires_at FROM scenarios WHERE scenario_id = 'scn-kst'")
        .fetchone()[0]
    )
    assert raw == expiry_kst.astimezone(timezone.utc).isoformat()  # '...T13:00:00+00:00'
    assert raw.endswith("+00:00"), raw

    just_before = expiry_kst - timedelta(seconds=1)
    assert store.reap_expired(just_before) == 0
    assert {s.candidate.scenario_id for s in store.active_scenarios(just_before)} == {"scn-kst"}
    just_after = expiry_kst + timedelta(seconds=1)
    assert store.reap_expired(just_after) == 1


# ── reap_dead_scenarios (Layer-0 state-based reaper) ─────────────────────────
#
# The clock reaper (reap_expired) cannot touch a no-clock-expiry setup (year-9999 sentinel), and a
# leg that emitted its intent / expired / invalidated freezes non-watchable while its scenarios row
# stays status='active' forever (26k live-measured, 83% of legs terminal). This reaper is the
# state-based sweep those rows need. KEEP if ANY of: (A) protected open position, (B) a non-ADD leg
# is watchable, (C) a READY intent references it, (D) fresh within grace. Reap only when NONE hold.

# _REAP_LATER is > the 30-min freshness grace after NOW, so a dead row created at NOW is reapable.
_REAP_LATER = NOW + timedelta(days=1)


def _reap_candidate(
    scenario_id: str,
    *,
    roles: tuple = (LegRole.LEG1,),
    created_at: datetime = NOW,
    no_clock_expiry: bool = True,
) -> ScenarioCandidate:
    """A minimal valid candidate with one leg per role. Default = single-leg, no-clock-expiry — the
    exact shape single_leg.py materializes and the accumulation the reaper must eventually collect."""
    frac = round(1.0 / len(roles), 6)
    legs = tuple(
        LegSpec(
            leg_id=f"leg-{i}",
            role=role,
            anchor_id=f"anchor-{i}",
            band=PriceBand(low=63000.0, high=64000.0, reference=63500.0),
            trigger=TriggerSpec(
                event="reclaim", confirmation="close", max_wait_seconds=900, timeframe="15m"
            ),
            allocation_frac=frac,
            on_fail="cancel_leg",
        )
        for i, role in enumerate(roles)
    )
    return ScenarioCandidate(
        scenario_id=scenario_id,
        input_digest=f"digest-{scenario_id}",
        strategy_id=f"strat:{scenario_id}",  # 04-6 dedup: 공존 전제 픽스처는 setup 키 분리
        blueprint_id="A_PULLBACK_SWING_V1",
        blueprint_version=1,
        opinion_id="op-1",
        frame_id=f"frame-{scenario_id}",
        symbol="BTCUSDT",
        side=Side.LONG,
        style="swing",
        created_at=created_at,
        expires_at=None if no_clock_expiry else created_at + timedelta(hours=1),
        legs=legs,
        invalidation=InvalidationSpec(
            anchor_id="anchor-0",
            boundary=61000.0,
            observation_rule="closed_bar_beyond_boundary",
            noise_buffer=10.0,
        ),
        payoff=PayoffPlan(
            targets=(
                TargetSpec(
                    target_id="t1",
                    anchor_id="target-anchor",
                    band=PriceBand(low=66000.0, high=67000.0, reference=66500.0),
                    exit_frac=0.6,
                ),
            ),
            runner_policy="trail_structure",
            max_holding_seconds=7200,
        ),
        allocation=AllocationPlan(
            leg_fractions={role: frac for role in roles},
            add_reserve_frac=0.0,
            reason="reap test",
        ),
        thesis_plan=ThesisPlan(
            thesis_id="th-1",
            claim="c",
            evidence_refs=("vpvr_poc",),
            disqualifiers=("regime_flip",),
            eligibility_conditions=("healthy",),
            geometry_refs=("anchor-0",),
            expected_path="reclaim_and_run",
            invalidation_ref="anchor-0",
        ),
    )


def _force_leg(
    store: SqliteScenarioStore,
    candidate: ScenarioCandidate,
    leg_id: str,
    state: LegState,
    *,
    occurred_at: datetime = NOW,
    intent: EntryIntent = None,
) -> None:
    """Jump a persisted leg to ``state`` via a single CAS (apply_leg_event enforces the +1 revision
    and identity, not the legal transition graph — so a test can set any target state directly)."""
    current = store.read_leg(candidate.scenario_id, leg_id)
    advanced = LegRuntime(
        scenario_id=candidate.scenario_id,
        leg_id=leg_id,
        state=state,
        revision=current.revision + 1,
        last_occurred_at=occurred_at,
        seen_event_ids=frozenset(),
    )
    assert store.apply_leg_event(
        candidate.scenario_id,
        leg_id,
        advanced,
        expected_revision=current.revision,
        intent=intent,
    )


def test_reap_removes_intent_emitted_scenario_with_no_open_position(tmp_path) -> None:
    # The dominant accumulation (67% of live legs): a single-leg setup whose leg emitted its intent
    # and whose intent has since resolved (no READY intent, no open position). It froze non-watchable
    # and status='active' forever — this reaper is the ONLY path that removes it.
    store = _store(tmp_path)
    cand = _reap_candidate("scn-dead")
    store.write_candidate(cand)
    _force_leg(store, cand, "leg-0", LegState.INTENT_EMITTED, occurred_at=NOW)
    assert store.reap_dead_scenarios(_REAP_LATER) == 1
    assert store.active_scenarios(_REAP_LATER) == ()
    # legs deleted too — no orphan leg rows left behind.
    assert store.read_leg("scn-dead", "leg-0") is None


def test_reap_removes_expired_and_invalidated_scenarios(tmp_path) -> None:
    store = _store(tmp_path)
    exp = _reap_candidate("scn-exp")
    store.write_candidate(exp)
    _force_leg(store, exp, "leg-0", LegState.EXPIRED, occurred_at=NOW)
    inv = _reap_candidate("scn-inv")
    store.write_candidate(inv)
    _force_leg(store, inv, "leg-0", LegState.INVALIDATED, occurred_at=NOW)
    assert store.reap_dead_scenarios(_REAP_LATER) == 2
    assert store.active_scenarios(_REAP_LATER) == ()


def test_reap_keeps_watchable_scenario(tmp_path) -> None:
    store = _store(tmp_path)
    cand = _reap_candidate("scn-live")
    store.write_candidate(cand)  # leg seeded WAITING
    before_deadline = NOW + timedelta(minutes=10)
    assert store.reap_dead_scenarios(before_deadline) == 0
    for state in (LegState.APPROACHING, LegState.ARMED):
        _force_leg(store, cand, "leg-0", state, occurred_at=NOW)
        assert store.reap_dead_scenarios(before_deadline) == 0
    assert {s.candidate.scenario_id for s in store.active_scenarios(before_deadline)} == {"scn-live"}


def test_reap_removes_watchable_state_after_its_trigger_deadline(tmp_path) -> None:
    """A missing market snapshot must not leave a WAITING row immortal past max_wait."""
    store = _store(tmp_path)
    store.write_candidate(_reap_candidate("scn-deadline"))

    assert store.reap_dead_scenarios(_REAP_LATER) == 1
    assert store.read_leg("scn-deadline", "leg-0") is None


def test_reap_keeps_intent_emitted_scenario_while_intent_is_ready(tmp_path) -> None:
    # The order-lane safety edge: an emitted intent still READY in the outbox can FILL and open a
    # position. The scenario MUST survive until the intent resolves (mark_consumed only lands after
    # the position row exists — so a READY intent or an open position always covers the scenario).
    store = _store(tmp_path)
    cand = _reap_candidate("scn-inflight")
    store.write_candidate(cand)
    intent = _intent_for(cand, "leg-0")
    _force_leg(store, cand, "leg-0", LegState.INTENT_EMITTED, occurred_at=NOW, intent=intent)
    assert store.reap_dead_scenarios(_REAP_LATER) == 0  # READY intent references it → kept
    # once consumed (order resolved, no position opened), the scenario becomes reapable.
    assert store.mark_consumed(intent.intent_id) is True
    assert store.reap_dead_scenarios(_REAP_LATER) == 1


def test_reap_never_deletes_a_protected_open_position_scenario(tmp_path) -> None:
    # The manage/boot lanes read a live position's scenario for its SL/TP/invalidation; deleting it
    # strands the position on a mark-only bracket. Protect-set = the same open_position set the clock
    # reaper uses. Even a fully-terminal, past-grace, no-intent scenario is kept while protected.
    store = _store(tmp_path)
    cand = _reap_candidate("scn-open")
    store.write_candidate(cand)
    _force_leg(store, cand, "leg-0", LegState.INTENT_EMITTED, occurred_at=NOW)
    protected = frozenset({"scn-open"})
    assert store.reap_dead_scenarios(_REAP_LATER, protected_scenario_ids=protected) == 0
    surviving = store.active_scenarios(_REAP_LATER, include_scenario_ids=protected)
    assert {s.candidate.scenario_id for s in surviving} == {"scn-open"}


def test_reap_respects_freshness_grace_then_reaps_after_it(tmp_path) -> None:
    store = _store(tmp_path)
    cand = _reap_candidate("scn-fresh")
    store.write_candidate(cand)
    _force_leg(store, cand, "leg-0", LegState.EXPIRED, occurred_at=NOW)
    # Within the default 1800s grace → kept (a resting-order late-fill could still open its position).
    assert store.reap_dead_scenarios(NOW + timedelta(seconds=600)) == 0
    # Past grace → reaped.
    assert store.reap_dead_scenarios(NOW + timedelta(seconds=1801)) == 1


def test_reap_excludes_waiting_add_leg_from_liveness(tmp_path) -> None:
    # An ADD rung sits WAITING until the manage lane fires it and only matters under an open position.
    # A WAITING ADD must NOT keep an otherwise-dead scenario alive (else a smaller residual leak).
    store = _store(tmp_path)
    cand = _reap_candidate("scn-add", roles=(LegRole.LEG1, LegRole.ADD))
    store.write_candidate(cand)
    _force_leg(store, cand, "leg-0", LegState.EXPIRED, occurred_at=NOW)  # LEG1 terminal
    # leg-1 (ADD) stays WAITING, no open position → still reaped.
    assert store.reap_dead_scenarios(_REAP_LATER) == 1
    assert store.active_scenarios(_REAP_LATER) == ()


def test_reap_keeps_scenario_while_any_entry_leg_is_watchable(tmp_path) -> None:
    store = _store(tmp_path)
    cand = _reap_candidate("scn-leg2", roles=(LegRole.LEG1, LegRole.LEG2))
    store.write_candidate(cand)
    _force_leg(store, cand, "leg-0", LegState.EXPIRED, occurred_at=NOW)  # LEG1 terminal
    # leg-1 (LEG2) still WAITING → watchable → kept.
    before_deadline = NOW + timedelta(minutes=10)
    assert store.reap_dead_scenarios(before_deadline) == 0
    _force_leg(store, cand, "leg-1", LegState.INVALIDATED, occurred_at=NOW)  # now both terminal
    assert store.reap_dead_scenarios(_REAP_LATER) == 1


def test_reap_batches_large_doomed_set(tmp_path) -> None:
    store = _store(tmp_path)
    for i in range(7):
        c = _reap_candidate(f"scn-{i}")
        store.write_candidate(c)
        _force_leg(store, c, "leg-0", LegState.EXPIRED, occurred_at=NOW)
    # A small batch_size forces several short transactions; every doomed row is still deleted.
    assert store.reap_dead_scenarios(_REAP_LATER, batch_size=2) == 7
    assert store.active_scenarios(_REAP_LATER) == ()


def test_reap_returns_zero_when_nothing_is_doomed(tmp_path) -> None:
    store = _store(tmp_path)
    store.write_candidate(_reap_candidate("scn-live"))  # WAITING → kept
    assert store.reap_dead_scenarios(NOW + timedelta(minutes=10)) == 0


def test_reap_max_delete_caps_per_call_and_drains_over_calls(tmp_path) -> None:
    # A large backlog must drain over several bounded calls (worst-case lock-contention bound), never
    # one long burst. The cap deletes at most max_delete per call; repeated calls clear the rest.
    store = _store(tmp_path)
    for i in range(5):
        c = _reap_candidate(f"scn-{i}")
        store.write_candidate(c)
        _force_leg(store, c, "leg-0", LegState.EXPIRED, occurred_at=NOW)
    assert store.reap_dead_scenarios(_REAP_LATER, max_delete=2) == 2  # capped
    assert store.reap_dead_scenarios(_REAP_LATER, max_delete=2) == 2  # capped again
    assert store.reap_dead_scenarios(_REAP_LATER, max_delete=2) == 1  # remainder
    assert store.reap_dead_scenarios(_REAP_LATER, max_delete=2) == 0  # drained
    assert store.active_scenarios(_REAP_LATER) == ()


def test_reap_requires_timezone_aware_now(tmp_path) -> None:
    store = _store(tmp_path)
    with pytest.raises(ValueError):
        store.reap_dead_scenarios(datetime(2026, 7, 18, 12, 0, 0))  # naive


def test_reap_rejects_non_positive_batch_size(tmp_path) -> None:
    store = _store(tmp_path)
    for bad in (0, -1):
        with pytest.raises(ValueError):
            store.reap_dead_scenarios(_REAP_LATER, batch_size=bad)


def test_reap_keeps_a_scenario_whose_row_is_unparseable_and_reaps_the_rest(tmp_path) -> None:
    # Per-row isolation: a single corrupt candidate_json must NOT abort the pass (which would let the
    # table silently regrow) NOR cause the corrupt scenario to be reaped (it might still be live).
    store = _store(tmp_path)
    good = _reap_candidate("scn-good")
    store.write_candidate(good)
    _force_leg(store, good, "leg-0", LegState.EXPIRED, occurred_at=NOW)  # dead → reapable
    bad = _reap_candidate("scn-bad")
    store.write_candidate(bad)
    _force_leg(store, bad, "leg-0", LegState.EXPIRED, occurred_at=NOW)
    # Corrupt the bad scenario's candidate_json out-of-band.
    raw = sqlite3.connect(str(tmp_path / "scenarios.db"))
    raw.execute("UPDATE scenarios SET candidate_json = ? WHERE scenario_id = ?", ("{not json", "scn-bad"))
    raw.commit()
    raw.close()
    # The good one is reaped; the unreadable one is KEPT (fail-safe), pass not aborted.
    assert store.reap_dead_scenarios(_REAP_LATER) == 1
    remaining = {r[0] for r in sqlite3.connect(str(tmp_path / "scenarios.db")).execute("SELECT scenario_id FROM scenarios")}
    assert remaining == {"scn-bad"}


def test_reap_keeps_a_scenario_with_a_naive_timestamp_and_does_not_abort(tmp_path) -> None:
    # A naive-but-parseable timestamp (out-of-band corruption) parses fine but would crash the
    # `<= fresh_after` compare; it must be caught as unreadable → the scenario is KEPT, pass not
    # aborted (the good one still reaps).
    store = _store(tmp_path)
    good = _reap_candidate("scn-good")
    store.write_candidate(good)
    _force_leg(store, good, "leg-0", LegState.EXPIRED, occurred_at=NOW)
    naive = _reap_candidate("scn-naive")
    store.write_candidate(naive)
    _force_leg(store, naive, "leg-0", LegState.EXPIRED, occurred_at=NOW)
    raw = sqlite3.connect(str(tmp_path / "scenarios.db"))
    raw.execute(
        "UPDATE scenarios SET created_at = ? WHERE scenario_id = ?",
        ("2026-07-18T12:00:00", "scn-naive"),  # no offset → naive
    )
    raw.commit()
    raw.close()
    assert store.reap_dead_scenarios(_REAP_LATER) == 1  # scn-good only; no crash
    remaining = {r[0] for r in sqlite3.connect(str(tmp_path / "scenarios.db")).execute("SELECT scenario_id FROM scenarios")}
    assert remaining == {"scn-naive"}


def test_reap_mixed_population_keeps_live_reaps_dead(tmp_path) -> None:
    # One pass over a mixed table: live/in-flight/protected survive, resolved-dead are reaped.
    store = _store(tmp_path)
    store.write_candidate(_reap_candidate("scn-dead-wait"))  # WAITING but deadline elapsed
    d1 = _reap_candidate("scn-d1")
    store.write_candidate(d1)
    _force_leg(store, d1, "leg-0", LegState.INTENT_EMITTED, occurred_at=NOW)  # resolved, dead
    d2 = _reap_candidate("scn-d2")
    store.write_candidate(d2)
    _force_leg(store, d2, "leg-0", LegState.EXPIRED, occurred_at=NOW)  # dead
    inflight = _reap_candidate("scn-if")
    store.write_candidate(inflight)
    _force_leg(
        store, inflight, "leg-0", LegState.INTENT_EMITTED,
        occurred_at=NOW, intent=_intent_for(inflight, "leg-0"),  # READY intent (C)
    )
    open_pos = _reap_candidate("scn-open")
    store.write_candidate(open_pos)
    _force_leg(store, open_pos, "leg-0", LegState.INTENT_EMITTED, occurred_at=NOW)  # protected (A)

    reaped = store.reap_dead_scenarios(
        _REAP_LATER, protected_scenario_ids=frozenset({"scn-open"})
    )
    assert reaped == 3  # scn-dead-wait, scn-d1, scn-d2
    survivors = {
        s.candidate.scenario_id
        for s in store.active_scenarios(
            _REAP_LATER, include_scenario_ids=frozenset({"scn-open"})
        )
    }
    assert survivors == {"scn-if", "scn-open"}


# ── 04-6 setup dedup (2026-08-05 — codex 설계조사 전이 규칙 잠금) ──


def _setup_pair(scenario_id: str, *, boundary: float = 61000.0):
    """같은 setup(같은 strategy_id 명시)의 후보 — boundary 로 기하만 흔든다."""
    base = _candidate(scenario_id=scenario_id, strategy_id="A_pullback_swing")
    return replace(
        base,
        invalidation=replace(base.invalidation, boundary=boundary),
    )


def test_same_setup_same_geometry_is_a_replay_noop_across_frames(tmp_path) -> None:
    store = _store(tmp_path)
    assert store.write_candidate(_setup_pair("scn-f1")) == WRITE_INSERTED
    # 다른 프레임(다른 scenario_id)·같은 setup·같은 기하 → 기존 row 유지, 신규 미삽입
    assert store.write_candidate(_setup_pair("scn-f2")) == WRITE_REPLAY_NOOP
    rows = store.active_scenarios(NOW)
    assert [row.candidate.scenario_id for row in rows] == ["scn-f1"]  # created_at 불변(대기창 유지)


@pytest.mark.parametrize(
    "change",
    ["disqualifiers", "eligibility_conditions", "blueprint_id", "blueprint_version",
     "on_fail", "allocation"],
)
def test_same_geometry_semantic_revision_replaces_pristine_after_restart(
    tmp_path, change
) -> None:
    original = _setup_pair("semantic-old")
    if change == "allocation":
        original = replace(
            original,
            legs=(replace(original.legs[0], allocation_frac=0.5), original.legs[1]),
            allocation=replace(original.allocation, leg_fractions={LegRole.LEG1: 0.5, LegRole.LEG2: 0.4}),
        )
    revised = replace(original, scenario_id="semantic-new", created_at=NOW + timedelta(seconds=1))
    if change in {"disqualifiers", "eligibility_conditions"}:
        revised = replace(
            revised,
            thesis_plan=replace(revised.thesis_plan, **{change: (
                "htf_trend_bias_flipped" if change == "disqualifiers" else "risk_overlays_absent",
            )}),
        )
    elif change == "blueprint_id":
        revised = replace(revised, blueprint_id="A_PULLBACK_SWING_V2")
    elif change == "blueprint_version":
        revised = replace(revised, blueprint_version=2)
    elif change == "on_fail":
        revised = replace(revised, legs=(replace(revised.legs[0], on_fail="cancel_leg"), revised.legs[1]))
    else:
        revised = replace(revised, allocation=replace(
            revised.allocation,
            add_reserve_frac=0.1,
        ))
    assert _store_mod.geometry_digest_from_payload(json.loads(serialize_candidate(original))) == (
        _store_mod.geometry_digest_from_payload(json.loads(serialize_candidate(revised)))
    )
    store = _store(tmp_path)
    assert store.write_candidate(original) == WRITE_INSERTED
    reopened = SqliteScenarioStore(store._path)
    assert reopened.write_candidate(revised) == WRITE_SUPERSEDED
    persisted = SqliteScenarioStore(store._path).active_scenarios(revised.created_at)
    assert [row.candidate for row in persisted] == [revised]
    assert all(leg.runtime.state is LegState.WAITING and leg.revision == 0 for leg in persisted[0].legs)
    with sqlite3.connect(store._path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM scenario_legs WHERE scenario_id = ?", (original.scenario_id,)
        ).fetchone()[0] == 0
    assert reopened.write_candidate(revised) == WRITE_REPLAY_NOOP


def test_semantic_observation_wording_and_clock_refresh_preserves_wait_window(tmp_path) -> None:
    original = _setup_pair("semantic-birth")
    original = replace(original, thesis_plan=replace(
        original.thesis_plan, disqualifiers=("regime_flip", "htf_trend_bias_flipped"),
    ))
    revised = replace(
        original, scenario_id="semantic-refresh", input_digest="next-input",
        frame_id="next-frame", opinion_id="next-opinion",
        created_at=NOW + timedelta(minutes=1), expires_at=NOW + timedelta(hours=2),
        thesis_plan=replace(
            original.thesis_plan, thesis_id="next-thesis", claim="new explanation",
            expected_path="new wording", evidence_refs=("new-observation",),
            geometry_refs=("new-anchor-ref",), invalidation_ref="new-anchor-ref",
            eligibility_conditions=("trend", "healthy", "healthy"),
            disqualifiers=("htf_trend_bias_flipped", "regime_flip", "regime_flip"),
        ),
        legs=tuple(replace(leg, trigger=replace(
            leg.trigger, not_before=NOW + timedelta(minutes=2), max_wait_seconds=7200,
        )) for leg in original.legs),
        invalidation=replace(original.invalidation, noise_buffer=11.0),
        allocation=replace(original.allocation, reason="new allocation explanation"),
        payoff=replace(original.payoff, max_holding_seconds=14400),
        market_overlays=("VOL_SHOCK",),
    )
    store = _store(tmp_path)
    store.write_candidate(original)
    before = store.active_scenarios(NOW)
    reopened = SqliteScenarioStore(store._path)
    assert reopened.write_candidate(revised) == WRITE_REPLAY_NOOP
    assert reopened.active_scenarios(revised.created_at) == before


@pytest.mark.parametrize("state", [
    LegState.APPROACHING, LegState.ARMED, LegState.INTENT_EMITTED,
    LegState.SUBMISSION_PENDING, LegState.WORKING, LegState.PARTIALLY_FILLED,
    LegState.CANCEL_PENDING, LegState.CANCELLED, LegState.REJECTED, LegState.FILLED,
    LegState.PROTECTIVE_RECONCILE_REQUIRED,
])
def test_semantic_revision_preserves_progress_and_partial_after_restart(tmp_path, state) -> None:
    original = _setup_pair("semantic-progress")
    revised = replace(original, scenario_id="semantic-revised", thesis_plan=replace(
        original.thesis_plan, disqualifiers=("htf_trend_bias_flipped",),
    ))
    store = _store(tmp_path)
    store.write_candidate(original)
    _force_leg(store, original, "leg-1", state)
    before = store.active_scenarios(NOW)
    reopened = SqliteScenarioStore(store._path)
    assert reopened.write_candidate(revised) == WRITE_SKIPPED_PROGRESS
    assert reopened.active_scenarios(NOW) == before


def test_semantic_revision_preserves_ready_intent_with_pristine_legs_on_restart(tmp_path) -> None:
    original = _setup_pair("semantic-ready")
    revised = replace(original, scenario_id="semantic-ready-new", blueprint_version=2)
    store = _store(tmp_path)
    store.write_candidate(original)
    intent = _intent_for(original)
    encoded = serialize_intent(intent)
    with sqlite3.connect(store._path) as connection:
        connection.execute(
            "INSERT INTO intents (intent_id, intent_json, state, created_at) VALUES (?, ?, 'ready', ?)",
            (intent.intent_id, encoded, NOW.isoformat()),
        )
    before = store.active_scenarios(NOW)
    reopened = SqliteScenarioStore(store._path)
    assert reopened.write_candidate(revised) == WRITE_SKIPPED_PROGRESS
    assert reopened.active_scenarios(NOW) == before
    with sqlite3.connect(store._path) as connection:
        assert connection.execute("SELECT intent_json, state FROM intents").fetchall() == [(encoded, "ready")]


@pytest.mark.parametrize("with_intent", [False, True])
def test_semantic_same_id_collision_is_explicit_and_preserves_immutable_outbox(
    tmp_path, with_intent
) -> None:
    original = _setup_pair("semantic-immutable-id")
    revised = replace(original, thesis_plan=replace(
        original.thesis_plan, disqualifiers=("htf_trend_bias_flipped",),
    ))
    store = _store(tmp_path)
    store.write_candidate(original)
    if with_intent:
        intent = _intent_for(original)
        _force_leg(store, original, "leg-1", LegState.INTENT_EMITTED, intent=intent)
    reopened = SqliteScenarioStore(store._path)
    with sqlite3.connect(store._path) as connection:
        before = list(connection.iterdump())
    with pytest.raises(ValueError, match="scenario_id semantic conflict"):
        reopened.write_candidate(revised)
    with sqlite3.connect(store._path) as connection:
        assert list(connection.iterdump()) == before
    assert reopened.write_candidate(original) == WRITE_REPLAY_NOOP
    assert reopened.active_scenarios(NOW)[0].candidate == original


@pytest.mark.parametrize("damage", ["missing_thesis", "invalid_conditions"])
def test_semantic_unreadable_sibling_is_preserved_fail_closed(tmp_path, damage) -> None:
    original = _setup_pair("semantic-damaged")
    store = _store(tmp_path)
    store.write_candidate(original)
    payload = json.loads(serialize_candidate(original))
    if damage == "missing_thesis":
        del payload["thesis_plan"]
    else:
        payload["thesis_plan"]["disqualifiers"] = None
    encoded = json.dumps(payload)
    with sqlite3.connect(store._path) as connection:
        connection.execute("UPDATE scenarios SET candidate_json = ?", (encoded,))
    reopened = SqliteScenarioStore(store._path)
    assert reopened.write_candidate(_setup_pair("semantic-damaged-new")) == WRITE_SKIPPED_PROGRESS
    with sqlite3.connect(store._path) as connection:
        assert connection.execute("SELECT scenario_id, candidate_json FROM scenarios").fetchall() == [
            (original.scenario_id, encoded),
        ]


def test_same_setup_geometry_drift_supersedes_the_pristine_row(tmp_path) -> None:
    store = _store(tmp_path)
    assert store.write_candidate(_setup_pair("scn-g1", boundary=61000.0)) == WRITE_INSERTED
    assert (
        store.write_candidate(_setup_pair("scn-g2", boundary=60500.0)) == WRITE_SUPERSEDED
    )
    rows = store.active_scenarios(NOW)
    assert [row.candidate.scenario_id for row in rows] == ["scn-g2"]  # 최신 기하 1개만
    assert rows[0].candidate.invalidation.boundary == 60500.0
    # 교체된 row 의 레그도 함께 사라진다(고아 레그 0) — 레그 테이블 직접 확인
    import sqlite3 as _sq

    with _sq.connect(store._path) as connection:
        orphan = connection.execute(
            "SELECT COUNT(*) FROM scenario_legs WHERE scenario_id = 'scn-g1'"
        ).fetchone()[0]
    assert orphan == 0


def test_same_setup_progressed_row_is_preserved_and_new_skipped(tmp_path) -> None:
    store = _store(tmp_path)
    store.write_candidate(_setup_pair("scn-p1"))
    leg = next(l for l in store.active_scenarios(NOW)[0].legs if l.leg_id == "leg-1")
    event = EntryEvent(
        event_id="e-p1",
        scenario_id="scn-p1",
        leg_id="leg-1",
        kind=EntryEventType.APPROACHED,
        revision=1,
        occurred_at=NOW + timedelta(minutes=1),
    )
    assert store.apply_leg_event(
        "scn-p1", "leg-1", reduce_leg(leg.runtime, event), expected_revision=0
    )
    # pristine 형제 하나 더(낡은 기하) — 진행 row 와 공존하는 backlog 재현
    assert store.write_candidate(_setup_pair("scn-p0", boundary=60900.0)) == WRITE_SKIPPED_PROGRESS
    # 신규 후보: 진행 보존 + pristine 형제는 보수 정리
    assert store.write_candidate(_setup_pair("scn-p2", boundary=60500.0)) == WRITE_SKIPPED_PROGRESS
    ids = sorted(row.candidate.scenario_id for row in store.active_scenarios(NOW))
    assert ids == ["scn-p1"]  # 진행 row 만 생존 — 임의 collapse 없음


def test_same_setup_terminal_sibling_does_not_starve_fresh_candidate(tmp_path) -> None:
    """Resolved legs without READY intent/open position are dead, not progressed blockers."""
    store = _store(tmp_path)
    terminal = _setup_pair("scn-dead", boundary=61000.0)
    assert store.write_candidate(terminal) == WRITE_INSERTED
    for leg in terminal.legs:
        _force_leg(store, terminal, leg.leg_id, LegState.EXPIRED)

    assert (
        store.write_candidate(_setup_pair("scn-fresh", boundary=60500.0))
        == WRITE_SUPERSEDED
    )
    rows = store.active_scenarios(NOW)
    assert [row.candidate.scenario_id for row in rows] == ["scn-fresh"]


def test_same_geometry_terminal_sibling_is_replaced_not_replayed(tmp_path) -> None:
    """A renewed identical setup is fresh work once every prior leg is terminal."""
    store = _store(tmp_path)
    terminal = _setup_pair("scn-dead-same", boundary=61000.0)
    assert store.write_candidate(terminal) == WRITE_INSERTED
    for leg in terminal.legs:
        _force_leg(store, terminal, leg.leg_id, LegState.EXPIRED)

    fresh = _setup_pair("scn-fresh-same", boundary=61000.0)
    assert store.write_candidate(fresh) == WRITE_SUPERSEDED
    rows = store.active_scenarios(NOW)
    assert [row.candidate.scenario_id for row in rows] == ["scn-fresh-same"]


def test_same_geometry_past_deadline_waiting_sibling_is_replaced_immediately(
    tmp_path,
) -> None:
    """The reaper grace preserves evidence; it must not extend an expired entry window."""
    store = _store(tmp_path)
    stale = _setup_pair("scn-deadline-same")
    assert store.write_candidate(stale) == WRITE_INSERTED

    fresh = _setup_pair("scn-fresh-after-deadline")
    fresh = replace(
        fresh,
        created_at=NOW + timedelta(seconds=3601),
        expires_at=NOW + timedelta(seconds=7201),
        legs=tuple(
            replace(
                leg,
                trigger=replace(
                    leg.trigger,
                    not_before=(
                        None
                        if leg.trigger.not_before is None
                        else leg.trigger.not_before + timedelta(seconds=3601)
                    ),
                ),
            )
            for leg in fresh.legs
        ),
    )
    assert store.write_candidate(fresh) == WRITE_SUPERSEDED
    assert [
        row.candidate.scenario_id
        for row in store.active_scenarios(NOW + timedelta(seconds=3601))
    ] == ["scn-fresh-after-deadline"]


def test_created_at_index_column_is_normalized_to_utc(tmp_path) -> None:
    store = _store(tmp_path)
    offset_now = NOW.astimezone(timezone(timedelta(hours=9)))
    store.write_candidate(_candidate(scenario_id="scn-offset", created_at=offset_now))
    with sqlite3.connect(store._path) as connection:
        stored = connection.execute(
            "SELECT created_at FROM scenarios WHERE scenario_id='scn-offset'"
        ).fetchone()[0]
    assert stored == NOW.isoformat()


def test_legacy_offset_created_at_is_backfilled_to_utc_on_reopen(tmp_path) -> None:
    store = _store(tmp_path)
    store.write_candidate(_candidate(scenario_id="scn-legacy-offset"))
    legacy = NOW.astimezone(timezone(timedelta(hours=9))).isoformat()
    with sqlite3.connect(store._path) as connection:
        connection.execute(
            "UPDATE scenarios SET created_at=? WHERE scenario_id='scn-legacy-offset'",
            (legacy,),
        )
    SqliteScenarioStore(store._path)
    with sqlite3.connect(store._path) as connection:
        stored = connection.execute(
            "SELECT created_at FROM scenarios WHERE scenario_id='scn-legacy-offset'"
        ).fetchone()[0]
    assert stored == NOW.isoformat()


@pytest.mark.parametrize("corruption", ["missing_row", "runtime_identity"])
def test_setup_write_preserves_corrupt_sibling_instead_of_mutating_around_it(
    tmp_path, corruption
) -> None:
    store = _store(tmp_path)
    original = _setup_pair("scn-corrupt-write")
    store.write_candidate(original)
    with sqlite3.connect(store._path) as connection:
        if corruption == "missing_row":
            connection.execute(
                "DELETE FROM scenario_legs WHERE scenario_id=? AND leg_id='leg-2'",
                (original.scenario_id,),
            )
        else:
            row = connection.execute(
                "SELECT runtime_json FROM scenario_legs WHERE scenario_id=? AND leg_id='leg-1'",
                (original.scenario_id,),
            ).fetchone()
            payload = json.loads(row[0])
            payload["scenario_id"] = "wrong-owner"
            connection.execute(
                "UPDATE scenario_legs SET runtime_json=? WHERE scenario_id=? AND leg_id='leg-1'",
                (json.dumps(payload, sort_keys=True, separators=(",", ":")), original.scenario_id),
            )
    assert (
        store.write_candidate(_setup_pair("scn-fresh-corrupt", boundary=60500.0))
        == WRITE_SKIPPED_PROGRESS
    )
    with sqlite3.connect(store._path) as connection:
        ids = [row[0] for row in connection.execute("SELECT scenario_id FROM scenarios")]
    assert ids == [original.scenario_id]


def test_legacy_rows_are_backfilled_and_join_the_dedup(tmp_path) -> None:
    """구세대 row(컬럼 NULL — 12k backlog 재현)가 마이그레이션 백필로 setup 조회에 걸린다."""
    import sqlite3 as _sq

    store = _store(tmp_path)
    store.write_candidate(_setup_pair("scn-old"))
    with _sq.connect(store._path) as connection:
        connection.execute(
            "UPDATE scenarios SET symbol = NULL, strategy_id = NULL, side = NULL, "
            "geometry_digest = NULL WHERE scenario_id = 'scn-old'"
        )
    reopened = SqliteScenarioStore(store._path)  # 재기동 = _initialize 가 백필
    assert (
        reopened.write_candidate(_setup_pair("scn-new", boundary=60500.0))
        == WRITE_SUPERSEDED
    )
    rows = reopened.active_scenarios(NOW)
    assert [row.candidate.scenario_id for row in rows] == ["scn-new"]


# ── codex 구현검수 반영 (2026-08-05 — S1·S2 잠금) ──


def test_progressed_sibling_prunes_even_the_same_geometry_pristine(tmp_path) -> None:
    """codex S2: 진행 형제가 있으면 same-geometry pristine 도 NOOP 생존이 아니라 정리 대상.

    공존 상태(progressed P + pristine W, 같은 setup)는 현행 API 로는 못 만들고 dedup 이전
    12k backlog 가 실제 출처다 — 다른 setup 으로 넣은 뒤 컬럼을 직접 맞춰 재현한다.
    """
    store = _store(tmp_path)
    pristine = _setup_pair("scn-w", boundary=61000.0)
    assert store.write_candidate(pristine) == WRITE_INSERTED
    progressed = _candidate(scenario_id="scn-p", strategy_id="B_breakout")
    progressed = replace(
        progressed, invalidation=replace(progressed.invalidation, boundary=60000.0)
    )
    assert store.write_candidate(progressed) == WRITE_INSERTED
    with sqlite3.connect(store._path) as connection:
        connection.execute(
            "UPDATE scenarios SET strategy_id = 'A_pullback_swing' "
            "WHERE scenario_id = 'scn-p'"
        )
    _force_leg(store, progressed, "leg-1", LegState.APPROACHING)

    # 신규 후보 = pristine W 와 같은 기하. 종전 버그면 REPLAY_NOOP + W 생존(이중 잔존).
    assert store.write_candidate(_setup_pair("scn-x", boundary=61000.0)) == (
        WRITE_SKIPPED_PROGRESS
    )
    ids = sorted(row.candidate.scenario_id for row in store.active_scenarios(NOW))
    assert ids == ["scn-p"]  # 진행 row 만 — pristine 은 same-geometry 라도 정리


def test_ready_intent_protects_a_pristine_legged_sibling_from_prune(tmp_path) -> None:
    """codex S1: 레그가 WAITING/rev0 이어도 READY intent 가 참조하면 절대 prune 금지.

    정상 경로에선 CAS+intent 가 원자라 이 상태가 안 생긴다 — crash 복구/레거시 DB 수술이
    출처이므로 intents row 를 직접 심어 재현한다(가드가 읽는 것도 이 row 뿐이다).
    """
    store = _store(tmp_path)
    protected = _setup_pair("scn-r1", boundary=61000.0)
    assert store.write_candidate(protected) == WRITE_INSERTED
    intent = _intent_for(protected, protected.legs[0].leg_id)
    with sqlite3.connect(store._path) as connection:
        connection.execute(
            "INSERT INTO intents (intent_id, intent_json, state, created_at) "
            "VALUES (?, ?, 'ready', ?)",
            (intent.intent_id, serialize_intent(intent), NOW.isoformat()),
        )
    # 기하 드리프트 후보 — 보호 대상이므로 교체가 아니라 SKIPPED, row 생존
    assert store.write_candidate(_setup_pair("scn-r2", boundary=60500.0)) == (
        WRITE_SKIPPED_PROGRESS
    )
    # same-geometry 재생도 NOOP 유지가 아니라 진행 취급(일관)
    assert store.write_candidate(_setup_pair("scn-r3", boundary=61000.0)) == (
        WRITE_SKIPPED_PROGRESS
    )
    ids = [row.candidate.scenario_id for row in store.active_scenarios(NOW)]
    assert ids == ["scn-r1"]


def test_trigger_identity_change_is_not_the_same_trade(tmp_path) -> None:
    """codex S2: 좌표가 같아도 트리거 술어(event/confirmation)가 다르면 다른 트레이드 —
    false NOOP 로 낡은 실행자를 유지하면 안 된다."""
    store = _store(tmp_path)
    assert store.write_candidate(_setup_pair("scn-t1")) == WRITE_INSERTED
    shifted = _setup_pair("scn-t2")
    shifted = replace(
        shifted,
        legs=tuple(
            replace(leg, trigger=replace(leg.trigger, event="mark_inside_band"))
            for leg in shifted.legs
        ),
    )
    assert store.write_candidate(shifted) == WRITE_SUPERSEDED
    rows = store.active_scenarios(NOW)
    assert [row.candidate.scenario_id for row in rows] == ["scn-t2"]
    assert rows[0].candidate.legs[0].trigger.event == "mark_inside_band"


def test_corrupt_row_is_sentinel_marked_and_reads_stay_alive(tmp_path) -> None:
    """codex S2: 손상 row 는 ①매 기동 재파싱 대상에서 빠지고(sentinel) ②active_scenarios
    전체 read 를 무너뜨리지 않는다(per-row 격리)."""
    store = _store(tmp_path)
    assert store.write_candidate(_setup_pair("scn-ok")) == WRITE_INSERTED
    future = (NOW + timedelta(days=1)).isoformat()
    with sqlite3.connect(store._path) as connection:
        connection.execute(
            "INSERT INTO scenarios (scenario_id, candidate_json, created_at, expires_at, "
            "status) VALUES ('scn-bad', 'NOT-JSON', ?, ?, 'active')",
            (NOW.isoformat(), future),
        )
    reopened = SqliteScenarioStore(store._path)  # 재기동 = 백필이 손상 row 를 만난다
    with sqlite3.connect(store._path) as connection:
        marked = connection.execute(
            "SELECT symbol FROM scenarios WHERE scenario_id = 'scn-bad'"
        ).fetchone()[0]
        unfilled = connection.execute(
            "SELECT COUNT(*) FROM scenarios WHERE symbol IS NULL"
        ).fetchone()[0]
    assert marked == "__unreadable__"
    assert unfilled == 0  # 다음 기동의 백필 쿼리에 다시 걸리는 row 없음
    # 손상 row 는 미래 expires_at 라 expiry 필터를 통과해 역직렬화까지 온다 — 그래도 read 생존
    rows = reopened.active_scenarios(NOW)
    assert [row.candidate.scenario_id for row in rows] == ["scn-ok"]


# ── grok 구현검수 반영 (2026-08-05 — S1·S2 잠금) ──


def test_frame_derived_exit_style_flip_is_still_the_same_trade(tmp_path) -> None:
    """grok S1: exit_policy.style/structural_ceiling 은 birth-frame 파생(VOL_SHOCK·HTF 정렬)
    — 지문에 넣으면 swing/day setup 이 쇼크 경계마다 SUPERSEDE 폭주·대기창 리셋된다.
    같은 좌표·같은 무기 선언에서 style 만 뒤집힌 후보는 REPLAY_NOOP 이어야 한다."""
    from auto_trade.scenario.models import ExitPolicy, ExitStyle, PriceBand, ThesisKind

    def _with_style(scenario_id: str, style: ExitStyle):
        base = _setup_pair(scenario_id)
        return replace(
            base,
            payoff=replace(
                base.payoff,
                exit_policy=ExitPolicy(
                    thesis_kind=ThesisKind.MOMENTUM,
                    style=style,
                    runner_fraction=0.25,
                    structural_ceiling=(
                        PriceBand(low=64950.0, high=65050.0, reference=65000.0)
                        if style is ExitStyle.SWING
                        else None
                    ),
                ),
            ),
        )

    store = _store(tmp_path)
    assert store.write_candidate(_with_style("scn-s1", ExitStyle.SWING)) == WRITE_INSERTED
    # VOL_SHOCK 프레임: style swing→scalp + ceiling 소멸 — 좌표·선언 동일 → 같은 트레이드
    assert (
        store.write_candidate(_with_style("scn-s2", ExitStyle.SCALP)) == WRITE_REPLAY_NOOP
    )
    rows = store.active_scenarios(NOW)
    assert [row.candidate.scenario_id for row in rows] == ["scn-s1"]  # 대기창 보존


def test_old_format_digest_columns_are_rehashed_in_place_on_upgrade(tmp_path) -> None:
    """grok S2: 구 포맷 digest 가 컬럼에 남으면 업그레이드 직후 동일 기하가 '드리프트'로
    오판돼 전 setup 이 1회 SUPERSEDE(대기창 리셋)된다 — user_version 마이그레이션이 전
    row 를 in-place 재해시해 이를 차단한다."""
    store = _store(tmp_path)
    assert store.write_candidate(_setup_pair("scn-v1")) == WRITE_INSERTED
    with sqlite3.connect(store._path) as connection:
        # 구세대 코드가 채운 좌표-only digest 를 재현
        connection.execute(
            "UPDATE scenarios SET geometry_digest = 'old-format-digest' "
            "WHERE scenario_id = 'scn-v1'"
        )
        connection.execute("PRAGMA user_version = 0")
    reopened = SqliteScenarioStore(store._path)  # 재기동 = 버전 마이그레이션이 재해시
    # 동일 기하 재제시 — 재해시가 없었다면 SUPERSEDED(대기창 리셋 웨이브)였을 지점
    assert reopened.write_candidate(_setup_pair("scn-v2")) == WRITE_REPLAY_NOOP
    rows = reopened.active_scenarios(NOW)
    assert [row.candidate.scenario_id for row in rows] == ["scn-v1"]
    with sqlite3.connect(store._path) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
    assert version >= 3  # 다음 기동부터 재해시 스캔 0회


def test_poison_ready_intent_row_does_not_halt_setup_writes(tmp_path) -> None:
    """grok S2: 손상 READY intent 1건이 write_candidate 보호 스캔을 터뜨리면 전 심볼의
    setup 쓰기가 전역 정지한다 — per-row 스킵으로 쓰기는 계속되고 경고만 남는다."""
    store = _store(tmp_path)
    with sqlite3.connect(store._path) as connection:
        connection.execute(
            "INSERT INTO intents (intent_id, intent_json, state, created_at) "
            "VALUES ('it-poison', 'NOT-JSON', 'ready', ?)",
            (NOW.isoformat(),),
        )
    assert store.write_candidate(_setup_pair("scn-alive")) == WRITE_INSERTED
    assert (
        store.write_candidate(_setup_pair("scn-alive2", boundary=60500.0))
        == WRITE_SUPERSEDED
    )
    with sqlite3.connect(store._path) as connection:
        assert connection.execute(
            "SELECT state FROM intents WHERE intent_id='it-poison'"
        ).fetchone()[0] == "quarantined"


def test_poison_ready_intent_row_does_not_halt_dead_scenario_reaper(tmp_path) -> None:
    """A malformed READY row is quarantined per row; unrelated dead state still drains."""
    store = _store(tmp_path)
    dead = _reap_candidate("scn-dead-poison")
    store.write_candidate(dead)
    _force_leg(store, dead, "leg-0", LegState.EXPIRED, occurred_at=NOW)
    with sqlite3.connect(store._path) as connection:
        connection.execute(
            "INSERT INTO intents (intent_id, intent_json, state, created_at) "
            "VALUES ('it-poison-reap', 'NOT-JSON', 'ready', ?)",
            (NOW.isoformat(),),
        )

    assert store.reap_dead_scenarios(_REAP_LATER) == 1
    with sqlite3.connect(store._path) as connection:
        assert connection.execute(
            "SELECT state FROM intents WHERE intent_id='it-poison-reap'"
        ).fetchone()[0] == "quarantined"


def test_reaper_isolates_candidate_leg_identity_mismatch_and_reaps_other_rows(
    tmp_path,
) -> None:
    store = _store(tmp_path)
    mismatched = _reap_candidate("scn-mismatch")
    store.write_candidate(mismatched)
    ghost = LegRuntime(
        scenario_id=mismatched.scenario_id,
        leg_id="leg-ghost",
        state=LegState.WAITING,
        revision=0,
        last_occurred_at=NOW,
        seen_event_ids=frozenset(),
    )
    with sqlite3.connect(store._path) as connection:
        connection.execute(
            "INSERT INTO scenario_legs (scenario_id, leg_id, runtime_json, revision) "
            "VALUES (?, ?, ?, 0)",
            (mismatched.scenario_id, ghost.leg_id, serialize_runtime(ghost)),
        )
    dead = _reap_candidate("scn-valid-dead")
    store.write_candidate(dead)
    _force_leg(store, dead, "leg-0", LegState.EXPIRED, occurred_at=NOW)

    assert store.reap_dead_scenarios(_REAP_LATER) == 1
    assert store.read_leg("scn-mismatch", "leg-ghost") is not None
    assert store.read_leg("scn-valid-dead", "leg-0") is None


@pytest.mark.parametrize("corruption", ["missing_row", "runtime_identity"])
def test_reaper_preserves_scenario_when_leg_coverage_or_runtime_identity_is_corrupt(
    tmp_path, corruption
) -> None:
    store = _store(tmp_path)
    candidate = _reap_candidate(
        "scn-corrupt-coverage", roles=(LegRole.LEG1, LegRole.LEG2)
    )
    store.write_candidate(candidate)
    _force_leg(store, candidate, "leg-0", LegState.EXPIRED, occurred_at=NOW)
    with sqlite3.connect(store._path) as connection:
        if corruption == "missing_row":
            connection.execute(
                "DELETE FROM scenario_legs WHERE scenario_id=? AND leg_id='leg-1'",
                (candidate.scenario_id,),
            )
        else:
            row = connection.execute(
                "SELECT runtime_json FROM scenario_legs WHERE scenario_id=? AND leg_id='leg-1'",
                (candidate.scenario_id,),
            ).fetchone()
            payload = json.loads(row[0])
            payload["leg_id"] = "wrong-inside-runtime"
            connection.execute(
                "UPDATE scenario_legs SET runtime_json=? WHERE scenario_id=? AND leg_id='leg-1'",
                (json.dumps(payload), candidate.scenario_id),
            )

    assert store.reap_dead_scenarios(_REAP_LATER) == 0
    with sqlite3.connect(store._path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM scenarios WHERE scenario_id=?",
            (candidate.scenario_id,),
        ).fetchone()[0] == 1


def test_execution_preference_change_is_not_the_same_trade(tmp_path):
    """maker 슬라이스 D (digest v4): 같은 좌표라도 집행 성격 선언이 다르면 다른 트레이드 —
    false NOOP 로 낡은 선언을 유지하면 안 된다."""
    from auto_trade.scenario.models import EntryExecutionPreference

    store = _store(tmp_path)
    assert store.write_candidate(_setup_pair("scn-e1")) == WRITE_INSERTED
    shifted = _setup_pair("scn-e2")
    shifted = replace(
        shifted,
        legs=tuple(
            replace(
                leg,
                execution_preference=EntryExecutionPreference.PASSIVE_PREFERRED,
            )
            for leg in shifted.legs
        ),
    )
    assert store.write_candidate(shifted) == WRITE_SUPERSEDED
    rows = store.active_scenarios(NOW)
    assert [row.candidate.scenario_id for row in rows] == ["scn-e2"]


# ── L2 blob 질의 인덱스 (2026-08-17) — leg 상태가 SQL 로 걸러지게 한다 ──


def test_initialize_installs_the_leg_state_expression_index(tmp_path) -> None:
    """추가 전용 DDL: runtime_json.state 표현식 인덱스가 멱등하게 생긴다."""
    store = _store(tmp_path)
    SqliteScenarioStore(store._path)  # 재구성 = CREATE INDEX IF NOT EXISTS no-op

    with sqlite3.connect(store._path) as connection:
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='scenario_legs'"
            )
        }
    assert "idx_scenario_legs_state" in indexes


def test_watchable_leg_filter_uses_the_state_index(tmp_path) -> None:
    """데스크 도면 투영의 상태 필터(waiting/approaching/armed)가 인덱스를 탄다."""
    store = _store(tmp_path)
    query = (
        "SELECT s.scenario_id FROM scenarios s JOIN scenario_legs l "
        "ON l.scenario_id = s.scenario_id WHERE s.status='active' "
        "AND json_extract(iif(json_valid(l.runtime_json), l.runtime_json, '{}'),'$.state') "
        "IN ('waiting','approaching','armed')"
    )
    with sqlite3.connect(store._path) as connection:
        plan = " ".join(str(row[-1]) for row in connection.execute(f"EXPLAIN QUERY PLAN {query}"))
    assert "idx_scenario_legs_state" in plan


def test_a_malformed_leg_blob_cannot_break_store_construction(tmp_path) -> None:
    """손상 leg blob 한 행이 부팅을 막지 않는다(맨 json_extract 인덱스면 CREATE INDEX 가 죽는다).

    실측(sqlite 3.49.1): 손상 JSON 행이 하나만 있어도 맨 ``json_extract`` 표현식 인덱스는
    "malformed JSON" 으로 생성 실패한다 → 이 store 를 만드는 봇이 뜨지 못한다.
    """
    store = _store(tmp_path)
    with sqlite3.connect(store._path) as connection:
        connection.execute(
            "INSERT INTO scenario_legs (scenario_id, leg_id, runtime_json, revision) "
            "VALUES ('broken','leg-1','{broken',1)"
        )

    SqliteScenarioStore(store._path)  # 재구성(=봇 부팅 경로)이 손상 행에도 살아남는다

    with sqlite3.connect(store._path) as connection:
        rows = connection.execute(
            "SELECT json_extract(iif(json_valid(runtime_json), runtime_json, '{}'),'$.state') "
            "FROM scenario_legs"
        ).fetchall()
    assert rows == [(None,)]  # 손상 = 상태 NULL(투영에서 제외)이지 질의 전체 실패가 아니다


def _validation(*, digest="predicate-v1", timeframe="15m", through=10, available=20):
    return ValidationCursor(
        contract_digest=digest, timeframe=timeframe,
        evaluated_through=NOW + timedelta(minutes=through),
        available_at=NOW + timedelta(minutes=available),
    )


def test_validation_codec_round_trip_preserves_aware_proof() -> None:
    proof = _validation()
    encoded = _store_mod.serialize_validation(proof)
    assert _store_mod.deserialize_validation(encoded) == proof
    assert _store_mod.serialize_validation(_store_mod.deserialize_validation(encoded)) == encoded
    assert set(json.loads(encoded)) == {field.name for field in fields(ValidationCursor)}
    with pytest.raises(ValueError, match="ValidationCursor"):
        _store_mod.serialize_validation(None)


def test_validation_additive_migration_retains_legacy_runtime_and_ready(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    _force_leg(store, candidate, "leg-1", LegState.INTENT_EMITTED, intent=intent)
    prior = store.active_scenarios(NOW)
    store.close()
    with sqlite3.connect(store._path) as connection:
        connection.execute("ALTER TABLE scenario_legs DROP COLUMN validation_json")
        before = connection.execute("SELECT * FROM intents").fetchall()
    for _ in range(2):
        reopened = SqliteScenarioStore(store._path)
        assert reopened.active_scenarios(NOW) == prior
        assert reopened.read_leg(candidate.scenario_id, "leg-1").validation is None
        assert reopened.read_ready_intents() == (intent,)
        reopened.close()
    with sqlite3.connect(store._path) as connection:
        columns = {row[1]: row for row in connection.execute("PRAGMA table_info(scenario_legs)")}
        assert columns["validation_json"][3] == 0  # nullable, no fabricated historical proof
        assert connection.execute("SELECT validation_json FROM scenario_legs").fetchall() == [(None,), (None,)]
        assert connection.execute("SELECT * FROM intents").fetchall() == before


@pytest.mark.parametrize("encoded", [
    None, "{broken", "{}", "null", "[]",
    '{"contract_digest":"v1","timeframe":"15m","evaluated_through":"2026-07-18T12:00:00","available_at":"2026-07-18T12:01:00+00:00"}',
    '{"contract_digest":"v1","timeframe":"15m","evaluated_through":"2026-07-18T12:02:00+00:00","available_at":"2026-07-18T12:01:00+00:00"}',
])
def test_validation_unknown_reads_preserve_runtime_ready_and_allow_explicit_repair(tmp_path, encoded) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    _force_leg(store, candidate, "leg-1", LegState.INTENT_EMITTED, intent=intent)
    prior = store.active_scenarios(NOW)
    with sqlite3.connect(store._path) as connection:
        connection.execute("UPDATE scenario_legs SET validation_json = ? WHERE leg_id = 'leg-1'", (encoded,))
        before = list(connection.iterdump())
    reopened = SqliteScenarioStore(store._path)
    assert reopened.active_scenarios(NOW) == prior
    assert reopened.read_leg(candidate.scenario_id, "leg-1").validation is None
    assert reopened.read_ready_intents() == (intent,)
    with sqlite3.connect(store._path) as connection:
        assert list(connection.iterdump()) == before
    proof = _validation()
    assert reopened.apply_leg_validation(
        candidate.scenario_id, "leg-1", proof, expected_revision=1, expected_validation=None,
    )
    recovered = SqliteScenarioStore(store._path)
    leg = recovered.read_leg(candidate.scenario_id, "leg-1")
    assert leg.validation == proof
    assert leg.runtime == prior[0].legs[0].runtime
    assert leg.revision == 1
    assert recovered.active_scenarios(NOW)[0].legs[0] == leg
    assert recovered.read_ready_intents() == (intent,)


def test_validation_cursor_cas_compares_decoded_values_at_unchanged_revision(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    second = SqliteScenarioStore(store._path)
    proof = _validation()
    assert store.apply_leg_validation("scn-1", "leg-1", proof, expected_revision=0, expected_validation=None)
    before = second.read_leg("scn-1", "leg-1")
    assert not second.apply_leg_validation("scn-1", "leg-1", _validation(through=11), expected_revision=0, expected_validation=None)
    assert not second.apply_leg_validation("scn-1", "leg-1", proof, expected_revision=1, expected_validation=proof)
    assert not second.apply_leg_validation("scn-1", "missing", proof, expected_revision=0, expected_validation=None)
    assert second.read_leg("scn-1", "leg-1") == before
    # SQL raw bytes differ, but equal instants in an offset timezone represent the same proof.
    payload = json.loads(_store_mod.serialize_validation(proof))
    offset = timezone(timedelta(hours=9))
    payload["evaluated_through"] = proof.evaluated_through.astimezone(offset).isoformat()
    payload["available_at"] = proof.available_at.astimezone(offset).isoformat()
    with sqlite3.connect(store._path) as connection:
        connection.execute("UPDATE scenario_legs SET validation_json = ? WHERE leg_id = 'leg-1'", (json.dumps(payload, indent=2),))
    advanced = _validation(through=11)
    assert second.apply_leg_validation("scn-1", "leg-1", advanced, expected_revision=0, expected_validation=proof)
    assert second.read_leg("scn-1", "leg-1") == replace(before, validation=advanced)


@pytest.mark.parametrize("event", [False, True])
@pytest.mark.parametrize("proof,allowed", [
    (_validation(), True),
    (_validation(through=11, available=21), True),
    (_validation(through=9), False),
    (_validation(available=19), False),
    (_validation(digest="predicate-v2", through=1), True),
    (_validation(digest="predicate-v2", through=1, available=19), False),
    (_validation(timeframe="1h", through=1), True),
])
def test_validation_monotonicity_and_contract_reset(tmp_path, proof, allowed, event) -> None:
    store = _store(tmp_path)
    store.write_candidate(_candidate())
    old = _validation()
    assert store.apply_leg_validation("scn-1", "leg-1", old, expected_revision=0, expected_validation=None)
    before = store.read_leg("scn-1", "leg-1")
    def apply():
        if event:
            return store.apply_leg_event(
                "scn-1", "leg-1", reduce_leg(before.runtime, _approach()),
                expected_revision=0, validation=proof, expected_validation=old,
            )
        return store.apply_leg_validation("scn-1", "leg-1", proof, expected_revision=0, expected_validation=old)
    if allowed:
        assert apply()
        current = store.read_leg("scn-1", "leg-1")
        assert current.validation == proof
        assert current.revision == int(event)
    else:
        with pytest.raises(ValueError, match="must not retreat"):
            apply()
        assert store.read_leg("scn-1", "leg-1") == before


def test_validation_event_intent_evidence_commit_and_cursor_conflict_are_atomic(tmp_path) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    before = store.read_leg("scn-1", "leg-1")
    proof = _validation()
    event = reduce_leg(before.runtime, _approach())
    assert store.apply_leg_validation("scn-1", "leg-1", proof, expected_revision=0, expected_validation=None)
    # A second watcher saw the same leg revision but evaluated from a stale cursor.
    with sqlite3.connect(store._path) as connection:
        prior_dump = list(connection.iterdump())
    assert not store.apply_leg_event(
        "scn-1", "leg-1", event, expected_revision=0, intent=intent,
        validation=_validation(through=11), expected_validation=None,
    )
    with sqlite3.connect(store._path) as connection:
        assert list(connection.iterdump()) == prior_dump
    assert store.read_ready_intents() == ()
    advanced = _validation(through=11)
    assert store.apply_leg_event(
        "scn-1", "leg-1", event, expected_revision=0, intent=intent,
        validation=advanced, expected_validation=proof,
    )
    reopened = SqliteScenarioStore(store._path)
    assert reopened.read_leg("scn-1", "leg-1") == replace(before, runtime=event, revision=1, validation=advanced)
    assert reopened.read_ready_intents() == (intent,)
    with sqlite3.connect(store._path) as connection:
        assert connection.execute("SELECT intent_json FROM entry_evidence").fetchall() == [(serialize_intent(intent),)]


@pytest.mark.parametrize("failure", ["outbox_conflict", "evidence_insert"])
def test_validation_rolls_back_with_event_intent_and_evidence_failure(tmp_path, failure) -> None:
    store = _store(tmp_path)
    candidate = _candidate()
    store.write_candidate(candidate)
    intent = _intent_for(candidate)
    before = store.read_leg("scn-1", "leg-1")
    with sqlite3.connect(store._path) as connection:
        if failure == "outbox_conflict":
            forged = replace(intent, allocation_frac=intent.allocation_frac / 2)
            forged = replace(forged, payload_digest=expected_entry_intent_payload_digest(forged))
            connection.execute("INSERT INTO intents (intent_id, intent_json, state, created_at) VALUES (?, ?, 'ready', ?)",
                               (forged.intent_id, serialize_intent(forged), NOW.isoformat()))
        else:
            connection.execute("CREATE TRIGGER fail_validation_archive BEFORE INSERT ON entry_evidence BEGIN SELECT RAISE(ABORT, 'archive failure'); END")
        prior_dump = list(connection.iterdump())
    with pytest.raises((ValueError, sqlite3.IntegrityError), match="conflict|archive failure"):
        store.apply_leg_event(
            "scn-1", "leg-1", reduce_leg(before.runtime, _approach()), expected_revision=0,
            intent=intent, validation=_validation(), expected_validation=None,
        )
    assert store.read_leg("scn-1", "leg-1") == before
    with sqlite3.connect(store._path) as connection:
        assert list(connection.iterdump()) == prior_dump


@pytest.mark.parametrize("encoded", ["{corrupt", _store_mod.serialize_validation(_validation())])
def test_validation_none_keeps_legacy_event_cas_and_cursor_bytes(tmp_path, encoded) -> None:
    store = _store(tmp_path)
    store.write_candidate(_candidate())
    before = store.read_leg("scn-1", "leg-1")
    with sqlite3.connect(store._path) as connection:
        connection.execute("UPDATE scenario_legs SET validation_json = ? WHERE leg_id = 'leg-1'", (encoded,))
    assert store.apply_leg_event(
        "scn-1", "leg-1", reduce_leg(before.runtime, _approach()), expected_revision=0,
        validation=None, expected_validation=_validation(digest="ignored-legacy-expectation"),
    )
    with sqlite3.connect(store._path) as connection:
        assert connection.execute("SELECT validation_json FROM scenario_legs WHERE leg_id = 'leg-1'").fetchone()[0] == encoded


# First irreversible execution-declaration withdrawal (same immutable scenario episode).

def _declaration_rows(path):
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(
            "SELECT * FROM entry_declaration_withdrawals ORDER BY scenario_id"
        )]


def _declaration_sources(path):
    with sqlite3.connect(path) as connection:
        return {name: connection.execute(f"SELECT * FROM {name} ORDER BY 1, 2").fetchall()
                for name in ("scenarios", "scenario_legs", "intents", "entry_evidence")}


@pytest.fixture
def declaration_case(tmp_path):
    clock = [NOW + timedelta(minutes=10)]
    store = SqliteScenarioStore(tmp_path / "declaration.db", knowledge_clock=lambda: clock[0])
    original = _setup_pair("declaration-original")
    proposed = replace(original, scenario_id="declaration-proposed", blueprint_version=2,
                       created_at=NOW + timedelta(seconds=1))
    store.write_candidate(original)
    _force_leg(store, original, "leg-1", LegState.ARMED)
    try:
        yield store, original, proposed, clock
    finally:
        store.close()


@pytest.mark.parametrize("protected", ["ready", "partial"])
@pytest.mark.parametrize("change", ["blueprint_version", "blueprint_id", "disqualifiers",
                                    "eligibility_conditions", "on_fail", "allocation"])
def test_declaration_protected_root_withdraws_and_keeps_raw_sources(tmp_path, protected, change):
    clock = NOW + timedelta(minutes=10)
    store = SqliteScenarioStore(tmp_path / "raw.db", knowledge_clock=lambda: clock)
    original = _setup_pair("original")
    if change == "allocation":
        original = replace(original, legs=(replace(original.legs[0], allocation_frac=0.5), original.legs[1]),
                           allocation=replace(original.allocation,
                               leg_fractions={LegRole.LEG1: 0.5, LegRole.LEG2: 0.4}))
    proposed = replace(original, scenario_id="proposed", created_at=NOW + timedelta(seconds=1))
    if change in {"disqualifiers", "eligibility_conditions"}:
        proposed = replace(proposed, thesis_plan=replace(proposed.thesis_plan, **{change: ("revised",)}))
    elif change == "blueprint_version":
        proposed = replace(proposed, blueprint_version=2)
    elif change == "blueprint_id":
        proposed = replace(proposed, blueprint_id="new-blueprint")
    elif change == "on_fail":
        proposed = replace(proposed, legs=(replace(proposed.legs[0], on_fail="cancel_leg"), proposed.legs[1]))
    else:
        proposed = replace(proposed, allocation=replace(proposed.allocation, add_reserve_frac=0.1))
    try:
        store.write_candidate(original)
        raw = json.dumps(json.loads(serialize_candidate(original)), indent=3, ensure_ascii=False) + "\n"
        intent = _intent_for(original)
        with sqlite3.connect(store._path) as connection:
            connection.execute("UPDATE scenarios SET candidate_json = ?", (raw,))
            if protected == "ready":
                connection.execute("INSERT INTO intents (intent_id,intent_json,state,created_at) VALUES (?,?,'ready',?)",
                                   (intent.intent_id, serialize_intent(intent), intent.created_at.isoformat()))
        if protected == "partial":
            _force_leg(store, original, "leg-1", LegState.PARTIALLY_FILLED, intent=intent)
        before = _declaration_sources(store._path)
        assert store.write_candidate(proposed) == WRITE_SKIPPED_PROGRESS
        assert _declaration_sources(store._path) == before
        row, = _declaration_rows(store._path)
        assert row["original_candidate_json"] == raw
        assert row["proposed_candidate_json"] == serialize_candidate(proposed)
        for prefix in ("original", "proposed"):
            assert row[f"{prefix}_candidate_sha256"] == hashlib.sha256(
                row[f"{prefix}_candidate_json"].encode()).hexdigest()
        assert row["original_geometry_digest"] == row["proposed_geometry_digest"]
        assert row["original_semantic_digest"] != row["proposed_semantic_digest"]
        assert store.read_entry_declaration_denial(original.scenario_id, decision_as_of=clock) == "intent_semantic_stale"
    finally:
        store.close()


@pytest.mark.parametrize("change", ["observation", "geometry", "older", "lower_version", "owner", "symbol", "side"])
def test_declaration_no_false_withdrawal(declaration_case, change):
    store, original, proposed, clock = declaration_case
    if change == "observation":
        proposed = replace(original, scenario_id="observation-only", frame_id="new-frame", input_digest="new-input",
            opinion_id="new-opinion", created_at=NOW + timedelta(seconds=1), market_overlays=("VOL_SHOCK",),
            thesis_plan=replace(original.thesis_plan, claim="new prose", expected_path="new path",
                disqualifiers=("regime_flip", "regime_flip"), eligibility_conditions=("trend", "healthy", "trend")),
            allocation=replace(original.allocation, reason="new wording"),
            legs=tuple(replace(leg, trigger=replace(leg.trigger, max_wait_seconds=7200,
                not_before=NOW + timedelta(minutes=2))) for leg in original.legs))
    elif change == "geometry":
        proposed = replace(proposed, invalidation=replace(proposed.invalidation, boundary=60500))
    elif change == "older":
        proposed = replace(proposed, created_at=original.created_at - timedelta(microseconds=1))
    elif change == "lower_version":
        # A newer episode was born on version 2; version 1 must not withdraw it.
        store.close()
        with sqlite3.connect(store._path) as connection:
            payload = json.loads(serialize_candidate(original))
            payload["blueprint_version"] = 2
            connection.execute("UPDATE scenarios SET candidate_json = ?", (json.dumps(payload),))
        proposed = replace(proposed, blueprint_version=1)
    elif change == "owner":
        proposed = replace(proposed, strategy_id="different-owner")
    elif change == "symbol":
        proposed = replace(proposed, symbol="ETHUSDT")
    else:
        proposed = replace(proposed, side=Side.SHORT)
    store.write_candidate(proposed)
    assert _declaration_rows(store._path) == []
    assert store.read_entry_declaration_denial(original.scenario_id, decision_as_of=clock[0]) is None


def test_declaration_aba_restart_reaping_and_new_episode(declaration_case):
    store, original, proposed, clock = declaration_case
    assert store.write_candidate(proposed) == WRITE_SKIPPED_PROGRESS
    row, = _declaration_rows(store._path)
    assert store.write_candidate(original) == WRITE_REPLAY_NOOP
    assert store.write_candidate(replace(original, scenario_id="old-declaration-again")) == WRITE_SKIPPED_PROGRESS
    assert store.write_candidate(replace(proposed, scenario_id="third-declaration", blueprint_version=3)) == WRITE_SKIPPED_PROGRESS
    assert _declaration_rows(store._path) == [row]
    with sqlite3.connect(store._path) as connection:
        before = list(connection.iterdump())
    with pytest.raises(ValueError, match="scenario_id semantic conflict"):
        store.write_candidate(replace(proposed, scenario_id=original.scenario_id))
    with sqlite3.connect(store._path) as connection:
        assert list(connection.iterdump()) == before
    store.close()
    clock[0] += timedelta(hours=2)
    reopened = SqliteScenarioStore(store._path, knowledge_clock=lambda: clock[0])
    try:
        assert _declaration_rows(store._path) == [row]
        assert reopened.reap_expired(clock[0]) == 1
        assert _declaration_rows(store._path) == [row]
        # A reaped episode's permanent record still rejects same-ID semantic reuse.
        with sqlite3.connect(store._path) as connection:
            reaped_dump = list(connection.iterdump())
        with pytest.raises(ValueError, match="scenario_id semantic conflict"):
            reopened.write_candidate(replace(proposed, scenario_id=original.scenario_id))
        with sqlite3.connect(store._path) as connection:
            assert list(connection.iterdump()) == reaped_dump
        fresh = replace(original, scenario_id="fresh-episode", created_at=clock[0], expires_at=clock[0]+timedelta(hours=1))
        assert reopened.write_candidate(fresh) == WRITE_INSERTED
        assert reopened.read_entry_declaration_denial(fresh.scenario_id, decision_as_of=clock[0]) is None
        assert reopened.read_entry_declaration_denial(original.scenario_id, decision_as_of=clock[0]) == "intent_semantic_stale"
    finally:
        reopened.close()


def test_declaration_physical_commit_and_two_owner_fences(declaration_case, monkeypatch):
    store, original, proposed, clock = declaration_case
    connect = store._connect
    recorded = clock[0]
    visible = recorded + timedelta(minutes=5)
    committed = []
    samples = []
    other = SqliteScenarioStore(store._path, knowledge_clock=lambda: clock[0])

    def knowledge_clock():
        with sqlite3.connect(store._path, timeout=0) as writer:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                writer.execute("BEGIN IMMEDIATE")
        samples.append(clock[0])
        return clock[0]

    class DelayedCommit:
        def __init__(self, connection):
            self.connection = connection
        def __getattr__(self, name):
            return getattr(self.connection, name)
        def execute(self, sql, *args):
            if sql == "COMMIT" and not committed:
                assert other.read_entry_declaration_denial(original.scenario_id, decision_as_of=visible) is None
                assert _declaration_rows(store._path) == []
                clock[0] = visible
                result = self.connection.execute(sql, *args)
                committed.append("source")
                assert other.read_entry_declaration_denial(original.scenario_id, decision_as_of=visible) == "entry_declaration_unsealed"
                return result
            return self.connection.execute(sql, *args)
    monkeypatch.setattr(store, "_connect", lambda: DelayedCommit(connect()))
    monkeypatch.setattr(store, "_knowledge_clock", knowledge_clock)
    try:
        assert store.write_candidate(proposed) == WRITE_SKIPPED_PROGRESS
        assert samples == [recorded, visible]
        row, = _declaration_rows(store._path)
        assert row["recorded_at_us"] == _store_mod._evidence_time_us(recorded, "recorded")
        assert row["visible_at_us"] == _store_mod._evidence_time_us(visible, "visible")
        for cutoff in (recorded - timedelta(microseconds=1), recorded, visible - timedelta(microseconds=1)):
            assert other.read_entry_declaration_denial(original.scenario_id, decision_as_of=cutoff) == "entry_declaration_clock_stale"
        assert other.read_entry_declaration_denial(original.scenario_id, decision_as_of=visible) == "intent_semantic_stale"
    finally:
        other.close()


@pytest.mark.parametrize("failure", ["seal", "clock", "logger"])
def test_declaration_failed_seal_is_durable_and_restart_uses_present(declaration_case, monkeypatch, caplog, failure):
    store, original, proposed, clock = declaration_case
    before = _declaration_sources(store._path)
    if failure == "clock":
        times = iter([clock[0], clock[0] - timedelta(microseconds=1)])
        monkeypatch.setattr(store, "_knowledge_clock", lambda: next(times))
    else:
        monkeypatch.setattr(store, "_seal_entry_declaration", lambda _: (_ for _ in ()).throw(RuntimeError("seal failed")))
    if failure == "logger":
        monkeypatch.setattr(_store_mod._LOG, "warning", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("logger failed")))
    assert store.write_candidate(proposed) == WRITE_SKIPPED_PROGRESS
    assert _declaration_sources(store._path) == before
    row, = _declaration_rows(store._path)
    assert row["visible_at_us"] is None
    assert store.read_entry_declaration_denial(original.scenario_id, decision_as_of=NOW) == "entry_declaration_unsealed"
    if failure != "logger":
        assert "original preserved" in caplog.text
    store.close()
    clock[0] += timedelta(hours=2)
    recovered = SqliteScenarioStore(store._path, knowledge_clock=lambda: clock[0])
    try:
        sealed, = _declaration_rows(store._path)
        assert sealed == dict(row, visible_at_us=_store_mod._evidence_time_us(clock[0], "present"))
        assert recovered.read_entry_declaration_denial(original.scenario_id, decision_as_of=clock[0]-timedelta(microseconds=1)) == "entry_declaration_clock_stale"
        assert recovered.read_entry_declaration_denial(original.scenario_id, decision_as_of=clock[0]) == "intent_semantic_stale"
    finally:
        recovered.close()


@pytest.mark.parametrize("failure", ["insert", "commit", "recorded_clock"])
def test_declaration_source_failure_rolls_back_every_mutation(declaration_case, monkeypatch, failure):
    store, original, proposed, clock = declaration_case
    if failure == "insert":
        with sqlite3.connect(store._path) as connection:
            connection.execute("CREATE TRIGGER declaration_insert_failure BEFORE INSERT ON entry_declaration_withdrawals BEGIN SELECT RAISE(ABORT, 'source failure'); END")
    elif failure == "recorded_clock":
        clock[0] = proposed.created_at - timedelta(microseconds=1)
    else:
        connect = store._connect
        class FailedCommit:
            def __init__(self, connection):
                self.connection = connection
            def __getattr__(self, name):
                return getattr(self.connection, name)
            def execute(self, sql, *args):
                if sql == "COMMIT":
                    raise sqlite3.OperationalError("source failure")
                return self.connection.execute(sql, *args)
        monkeypatch.setattr(store, "_connect", lambda: FailedCommit(connect()))
    with sqlite3.connect(store._path) as connection:
        before = list(connection.iterdump())
    with pytest.raises((ValueError, sqlite3.DatabaseError), match="source failure|clock precedes"):
        store.write_candidate(proposed)
    with sqlite3.connect(store._path) as connection:
        assert list(connection.iterdump()) == before


@pytest.mark.parametrize("unsealed", [False, True])
@pytest.mark.parametrize("mutation", ["delete", "replace", "identity", "json", "hash", "clock", "unseal"])
def test_declaration_sql_immutability(declaration_case, monkeypatch, unsealed, mutation):
    store, _, proposed, _ = declaration_case
    if unsealed:
        monkeypatch.setattr(store, "_seal_entry_declaration", lambda _: False)
    store.write_candidate(proposed)
    before = _declaration_rows(store._path)
    sql = {
        "delete": "DELETE FROM entry_declaration_withdrawals",
        "replace": "INSERT OR REPLACE INTO entry_declaration_withdrawals SELECT * FROM entry_declaration_withdrawals",
        "identity": "UPDATE entry_declaration_withdrawals SET proposed_scenario_id='changed', visible_at_us=recorded_at_us",
        "json": "UPDATE entry_declaration_withdrawals SET original_candidate_json='{}', visible_at_us=recorded_at_us",
        "hash": "UPDATE entry_declaration_withdrawals SET proposed_semantic_digest='wrong', visible_at_us=recorded_at_us",
        "clock": "UPDATE entry_declaration_withdrawals SET recorded_at_us=recorded_at_us+1, visible_at_us=recorded_at_us+2",
        "unseal": "UPDATE entry_declaration_withdrawals SET visible_at_us=NULL",
    }[mutation]
    with sqlite3.connect(store._path) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="entry declaration"):
            connection.execute(sql)
    assert _declaration_rows(store._path) == before


@pytest.mark.parametrize("field,value", [
    ("schema_version", 2), ("geometry_version", 3), ("proposed_scenario_id", "forged"),
    ("original_candidate_sha256", "0"*64), ("proposed_candidate_sha256", "0"*64),
    ("original_semantic_digest", "0"*64), ("proposed_geometry_digest", "0"*64),
    ("recorded_at_us", 0), ("visible_at_us", "bad"), ("original_candidate_json", "{}"),
])
def test_declaration_guard_rejects_corruption_without_swallowing(declaration_case, field, value):
    store, original, proposed, clock = declaration_case
    store.write_candidate(proposed)
    with sqlite3.connect(store._path) as connection:
        connection.execute("DROP TRIGGER entry_declaration_seal_only")
        connection.execute("PRAGMA ignore_check_constraints=ON")
        connection.execute(f"UPDATE entry_declaration_withdrawals SET {field}=?", (value,))
    with pytest.raises(ValueError):
        store.read_entry_declaration_denial(original.scenario_id, decision_as_of=clock[0])


def test_declaration_missing_legacy_and_connection_transaction_are_unchanged(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE legacy(value TEXT)")
        connection.execute("INSERT INTO legacy VALUES ('uncommitted')")
        assert connection.in_transaction
        assert _store_mod.entry_declaration_denial(connection, "old", decision_as_of=NOW) is None
        assert connection.row_factory is None
        assert connection.in_transaction
        assert connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("legacy",)]
        with pytest.raises(ValueError, match="timezone-aware"):
            _store_mod.entry_declaration_denial(connection, "old", decision_as_of=NOW.replace(tzinfo=None))


@pytest.mark.parametrize("state", [LegState.APPROACHING, LegState.ARMED])
@pytest.mark.parametrize("seal", [True, False])
def test_declaration_fences_stale_watch_intent_without_cas_or_cursor_mutation(declaration_case, monkeypatch, state, seal):
    store, original, proposed, clock = declaration_case
    _force_leg(store, original, "leg-1", state)
    before = store.read_leg(original.scenario_id, "leg-1")
    intent = _intent_for(original)
    runtime = replace(before.runtime, revision=before.revision+1, state=LegState.INTENT_EMITTED)
    if not seal:
        monkeypatch.setattr(store, "_seal_entry_declaration", lambda _: False)
    store.write_candidate(proposed)
    sources = _declaration_sources(store._path)
    assert not store.apply_leg_event(original.scenario_id, "leg-1", runtime,
        expected_revision=before.revision, intent=intent, validation=_validation(), expected_validation=None)
    assert _declaration_sources(store._path) == sources
    # The following watch tick may terminalize the old episode without manufacturing an intent.
    terminal = replace(before.runtime, revision=before.revision+1, state=LegState.RISK_DENIED)
    assert store.apply_leg_event(original.scenario_id, "leg-1", terminal, expected_revision=before.revision)
    assert store.read_leg(original.scenario_id, "leg-1").runtime.state is LegState.RISK_DENIED


def test_declaration_concurrent_owners_keep_first_complete_record(declaration_case):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    store, original, proposed, clock = declaration_case
    other = SqliteScenarioStore(store._path, knowledge_clock=lambda: clock[0])
    barrier = Barrier(2)
    third = replace(proposed, scenario_id="another-proposal", blueprint_version=3)
    def write(owner, candidate):
        barrier.wait(timeout=5)
        return owner.write_candidate(candidate)
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(write, store, proposed), executor.submit(write, other, third)]
            assert [future.result(timeout=15) for future in futures] == [WRITE_SKIPPED_PROGRESS]*2
        row, = _declaration_rows(store._path)
        assert row["proposed_candidate_json"] in (serialize_candidate(proposed), serialize_candidate(third))
        assert row["visible_at_us"] is not None
        assert store.read_entry_declaration_denial(original.scenario_id, decision_as_of=clock[0]) == "intent_semantic_stale"
    finally:
        other.close()


@pytest.mark.parametrize("boundary", ["update", "commit_before", "commit_after"])
def test_declaration_seal_sql_failure_keeps_actual_durable_result(declaration_case, monkeypatch, boundary):
    store, original, proposed, clock = declaration_case
    seal = store._seal_entry_declaration
    connect = store._connect
    class BrokenSeal:
        def __init__(self, connection):
            self.connection = connection
        def __getattr__(self, name):
            return getattr(self.connection, name)
        def execute(self, sql, *args):
            if boundary == "update" and sql.startswith("UPDATE entry_declaration_withdrawals"):
                raise sqlite3.OperationalError("seal update failure")
            if boundary.startswith("commit") and sql == "COMMIT":
                if boundary == "commit_after":
                    self.connection.execute(sql, *args)
                raise sqlite3.OperationalError("seal commit failure")
            return self.connection.execute(sql, *args)
    def break_seal(scenario_id):
        with monkeypatch.context() as local:
            local.setattr(store, "_connect", lambda: BrokenSeal(connect()))
            return seal(scenario_id)
    monkeypatch.setattr(store, "_seal_entry_declaration", break_seal)
    before = _declaration_sources(store._path)
    assert store.write_candidate(proposed) == WRITE_SKIPPED_PROGRESS
    assert _declaration_sources(store._path) == before
    row, = _declaration_rows(store._path)
    landed = boundary == "commit_after"
    assert (row["visible_at_us"] is not None) is landed
    assert store.read_entry_declaration_denial(original.scenario_id, decision_as_of=clock[0]) == (
        "intent_semantic_stale" if landed else "entry_declaration_unsealed")
    # A second owner recovers only missing seals at its real present, never re-seals landed ones.
    clock[0] += timedelta(minutes=5)
    other = SqliteScenarioStore(store._path, knowledge_clock=lambda: clock[0])
    try:
        recovered, = _declaration_rows(store._path)
        assert recovered["visible_at_us"] == (row["visible_at_us"] if landed else
            _store_mod._evidence_time_us(clock[0], "present"))
    finally:
        other.close()


def test_declaration_one_proposal_covers_all_matching_protected_roots(declaration_case):
    store, original, proposed, clock = declaration_case
    # Historical DBs may contain multiple protected siblings. Preserve each root and its intent.
    sibling = replace(original, scenario_id="second-protected-root")
    encoded = serialize_candidate(sibling)
    payload = json.loads(encoded)
    with sqlite3.connect(store._path) as connection:
        connection.execute("INSERT INTO scenarios (scenario_id,candidate_json,created_at,expires_at,status,symbol,strategy_id,side,geometry_digest) VALUES (?,?,?,?,'active',?,?,?,?)",
            (sibling.scenario_id, encoded, sibling.created_at.isoformat(), sibling.expires_at.isoformat(),
             sibling.symbol, sibling.strategy_id, sibling.side.value, _store_mod.geometry_digest_from_payload(payload)))
        for leg in sibling.legs:
            runtime = LegRuntime(sibling.scenario_id, leg.leg_id, LegState.PARTIALLY_FILLED, 1, NOW, frozenset())
            connection.execute("INSERT INTO scenario_legs (scenario_id,leg_id,runtime_json,revision) VALUES (?,?,?,1)",
                (sibling.scenario_id, leg.leg_id, serialize_runtime(runtime)))
    before = _declaration_sources(store._path)
    assert store.write_candidate(proposed) == WRITE_SKIPPED_PROGRESS
    assert _declaration_sources(store._path) == before
    assert {row["scenario_id"] for row in _declaration_rows(store._path)} == {original.scenario_id, sibling.scenario_id}
    for candidate in (original, sibling):
        assert store.read_entry_declaration_denial(candidate.scenario_id, decision_as_of=clock[0]) == "intent_semantic_stale"


@pytest.mark.parametrize("state", ["ready", "progressed"])
def test_declaration_unreadable_protected_original_cannot_generate_proof(declaration_case, state):
    store, original, proposed, clock = declaration_case
    if state == "ready":
        intent = _intent_for(original)
        with sqlite3.connect(store._path) as connection:
            connection.execute("INSERT INTO intents (intent_id,intent_json,state,created_at) VALUES (?,?,'ready',?)",
                (intent.intent_id, serialize_intent(intent), intent.created_at.isoformat()))
    with sqlite3.connect(store._path) as connection:
        connection.execute("UPDATE scenarios SET candidate_json='{}'")
    before = _declaration_sources(store._path)
    assert store.write_candidate(proposed) == WRITE_SKIPPED_PROGRESS
    assert _declaration_sources(store._path) == before
    assert _declaration_rows(store._path) == []


def test_declaration_add_intent_and_existing_protection_update_are_outside_rule(tmp_path):
    clock = NOW + timedelta(minutes=10)
    store = SqliteScenarioStore(tmp_path / "add.db", knowledge_clock=lambda: clock)
    original = _setup_pair("has-add")
    original = replace(original,
        legs=(original.legs[0], replace(original.legs[1], role=LegRole.ADD)),
        allocation=replace(original.allocation, leg_fractions={LegRole.LEG1:0.6, LegRole.ADD:0.4}))
    try:
        store.write_candidate(original)
        _force_leg(store, original, "leg-1", LegState.PARTIALLY_FILLED)
        assert store.write_candidate(replace(original, scenario_id="new-add-declaration", blueprint_version=2)) == WRITE_SKIPPED_PROGRESS
        assert store.read_entry_declaration_denial(original.scenario_id, decision_as_of=clock) == "intent_semantic_stale"
        _force_leg(store, original, "leg-2", LegState.INTENT_EMITTED, intent=_intent_for(original, "leg-2"))
        _force_leg(store, original, "leg-1", LegState.PROTECTIVE_RECONCILE_REQUIRED)
        assert store.read_ready_intents() == (_intent_for(original, "leg-2"),)
        assert store.read_leg(original.scenario_id, "leg-1").runtime.state is LegState.PROTECTIVE_RECONCILE_REQUIRED
    finally:
        store.close()


# ── hypothesis_sets retention reaper (U6 self-reported risk: the journal had no reaper) ──


def _hypothesis(at: datetime, *, state: str = "active", symbol: str = "BTCUSDT",
                key: str = "episode-1") -> ScenarioHypothesis:
    return ScenarioHypothesis(
        "hypothesis-" + key, key, symbol, "continuation", Side.LONG, "day", None, state,
        at, at + timedelta(hours=1), ("premise",), ("ref-1",), "digest-" + key,
        "policy/hypothesis-v2", "A", ("opinion-1",), "initial_hypothesis",
    )


def _write_history(store: SqliteScenarioStore, clock: list, *, count: int,
                   first_at: datetime, step: timedelta, symbol: str = "BTCUSDT") -> None:
    """``count`` DISTINCT revisions — each digest must differ or the store no-ops the write."""
    previous: tuple = ()
    for index in range(count):
        at = first_at + step * index
        clock[0] = at
        current = (replace(_hypothesis(first_at, symbol=symbol),
                           source_state_digest="digest-%03d" % index),)
        assert store.record_hypotheses(symbol, current, as_of=at, previous=previous)
        previous = current


def _set_count(path, symbol: str = "BTCUSDT") -> int:
    with sqlite3.connect(path) as connection:
        return connection.execute(
            "SELECT COUNT(*) FROM hypothesis_sets WHERE symbol=?", (symbol,)).fetchone()[0]


def test_hypothesis_reaper_trims_history_past_retention(tmp_path) -> None:
    path = tmp_path / "hypotheses.db"
    clock = [NOW]
    store = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    try:
        _write_history(store, clock, count=6, first_at=NOW, step=timedelta(days=10))
        assert _set_count(path) == 6
        now = NOW + timedelta(days=50)
        clock[0] = now
        # Rows sit at days 0/10/20/30/40/50 and the cutoff is day 20. Retention is inclusive at its
        # boundary (``as_of_us < cutoff``), so days 20+ stay; day 10 stays too as the BASELINE that
        # answers a read inside the window (astra A4 item 3), leaving only day 0 to trim.
        assert store.reap_hypothesis_sets(now, retention_seconds=30 * 86400.0) == 1
        assert _set_count(path) == 5
        assert store.reap_hypothesis_sets(now, retention_seconds=30 * 86400.0) == 0
        assert store.read_hypotheses("BTCUSDT", as_of=now)[0].source_state_digest == "digest-005"
        # A cutoff inside the window is still answered — by the retained baseline.
        assert store.read_hypotheses(
            "BTCUSDT", as_of=NOW + timedelta(days=15))[0].source_state_digest == "digest-001"
    finally:
        store.close()


def test_hypothesis_reaper_never_takes_the_row_the_runtime_reads(tmp_path) -> None:
    """The newest row per symbol IS the live episode state — reaping it would restart every
    ledger, revive terminal episodes and break the next write's CAS baseline."""
    path = tmp_path / "hypotheses.db"
    clock = [NOW]
    store = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    try:
        _write_history(store, clock, count=3, first_at=NOW, step=timedelta(days=1))
        # Later clocks: the store's visibility clock is monotonic per scope and never regresses.
        _write_history(store, clock, count=2, first_at=NOW + timedelta(days=10),
                       step=timedelta(days=1), symbol="ETHUSDT")
        now = NOW + timedelta(days=400)
        clock[0] = now
        # Every row is far past retention, yet one per symbol survives.
        assert store.reap_hypothesis_sets(now, retention_seconds=60.0) == 3
        assert (_set_count(path), _set_count(path, "ETHUSDT")) == (1, 1)
        survivor = store.read_hypotheses("BTCUSDT", as_of=now)
        assert survivor and survivor[0].source_state_digest == "digest-002"
        # The CAS baseline still matches, so the runtime's next write is accepted.
        following = (replace(survivor[0], source_state_digest="digest-next"),)
        assert store.record_hypotheses("BTCUSDT", following, as_of=now, previous=survivor)
    finally:
        store.close()


def test_hypothesis_reaper_caps_one_pass_and_drains_the_backlog(tmp_path) -> None:
    path = tmp_path / "hypotheses.db"
    clock = [NOW]
    store = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    try:
        _write_history(store, clock, count=5, first_at=NOW, step=timedelta(days=1))
        now = NOW + timedelta(days=400)
        clock[0] = now
        assert store.reap_hypothesis_sets(now, retention_seconds=60.0, max_delete=2) == 2
        assert store.reap_hypothesis_sets(now, retention_seconds=60.0, max_delete=2) == 2
        assert store.reap_hypothesis_sets(now, retention_seconds=60.0, max_delete=2) == 0
        assert _set_count(path) == 1
        for bad in ({"retention_seconds": 0.0}, {"max_delete": 0}):
            with pytest.raises(ValueError):
                store.reap_hypothesis_sets(now, **bad)
        with pytest.raises(ValueError, match="aware"):
            store.reap_hypothesis_sets(now.replace(tzinfo=None))
    finally:
        store.close()


def test_hypothesis_reaper_keeps_every_row_the_runtime_could_resolve(tmp_path) -> None:
    """M4-B: ``MAX(seq)`` is not the row a cutoff read resolves — retention is what covers the rest.

    ``read_hypotheses`` returns the newest row at or before ITS cutoff, which for a historical
    cutoff is an older row than ``MAX(seq)``. Keeping only ``MAX(seq)`` would be unsound alone; the
    delete is also filtered to rows past retention, so every row inside the window survives too.
    The runtime always reads at ~now, so the row it resolves is always retained.
    """
    path = tmp_path / "hypotheses.db"
    clock = [NOW]
    store = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    try:
        _write_history(store, clock, count=5, first_at=NOW, step=timedelta(days=1))
        now = NOW + timedelta(days=4)
        clock[0] = now
        resolvable = {
            offset: store.read_hypotheses("BTCUSDT", as_of=NOW + timedelta(days=offset))[0]
            .source_state_digest
            for offset in range(5)
        }
        assert resolvable == {0: "digest-000", 1: "digest-001", 2: "digest-002",
                              3: "digest-003", 4: "digest-004"}
        # Retention covers the whole span: nothing is reapable, MAX(seq) rule never consulted.
        assert store.reap_hypothesis_sets(now, retention_seconds=30 * 86400.0) == 0
        for offset, digest in resolvable.items():
            assert store.read_hypotheses(
                "BTCUSDT", as_of=NOW + timedelta(days=offset))[0].source_state_digest == digest
        # Past retention only HISTORY is trimmed; the row a read at ~now resolves still stands, and
        # so does the baseline immediately preceding the window.
        assert store.reap_hypothesis_sets(now, retention_seconds=60.0) == 3
        assert store.read_hypotheses("BTCUSDT", as_of=now)[0].source_state_digest == "digest-004"
        assert store.read_hypotheses(
            "BTCUSDT", as_of=NOW + timedelta(days=3, hours=12))[0].source_state_digest == "digest-003"
    finally:
        store.close()


def test_hypothesis_reaper_is_a_no_op_on_an_untouched_store(tmp_path) -> None:
    store = SqliteScenarioStore(tmp_path / "empty.db")
    try:
        assert store.reap_hypothesis_sets(NOW) == 0
    finally:
        store.close()


def test_hypothesis_reaper_keeps_the_baseline_that_precedes_the_retention_window(tmp_path) -> None:
    """astra A4 item 3 — a cutoff INSIDE retention still reads a row written before it.

    ``hypothesis_set_history`` resolves the newest row at or before its cutoff, so a query at
    day 20 is answered by the last write BEFORE day 20 — day 0 here. Keeping ``MAX(seq)`` plus the
    rows inside the window deleted exactly that answer: day 20 is inside a 30-day retention window
    yet returned empty. The row immediately preceding the window is part of the window's history.
    """
    path = tmp_path / "baseline.db"
    clock = [NOW]
    store = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    try:
        # Two writes 40 days apart, CAS-chained (a second _write_history would restart from ()).
        day0 = (replace(_hypothesis(NOW), source_state_digest="digest-000"),)
        assert store.record_hypotheses("BTCUSDT", day0, as_of=NOW, previous=())
        clock[0] = NOW + timedelta(days=40)
        day40 = (replace(_hypothesis(NOW), source_state_digest="digest-040"),)
        assert store.record_hypotheses("BTCUSDT", day40, as_of=clock[0], previous=day0)
        now = NOW + timedelta(days=40)
        clock[0] = now
        assert _set_count(path) == 2
        assert store.reap_hypothesis_sets(now, retention_seconds=30 * 86400.0) == 0
        # day 20 is inside retention and is answered by the day-0 row.
        inside = store.read_hypotheses("BTCUSDT", as_of=NOW + timedelta(days=20))
        assert inside and inside[0].source_state_digest == "digest-000"
        assert store.read_hypotheses("BTCUSDT", as_of=now)[0].source_state_digest == "digest-040"
    finally:
        store.close()


def test_hypothesis_reaper_keeps_the_newest_visible_row_when_the_newest_is_unsealed(tmp_path) -> None:
    """A crash between write and seal must not leave every sealed read empty."""
    path = tmp_path / "unsealed.db"
    clock = [NOW]
    store = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    try:
        _write_history(store, clock, count=2, first_at=NOW, step=timedelta(days=1))
        # Forge the crash window on the OPEN store: reopening would re-seal it (``_seal_hypotheses``).
        with sqlite3.connect(path) as connection:
            connection.execute(
                "UPDATE hypothesis_sets SET visible_at_us=NULL WHERE seq=(SELECT MAX(seq) "
                "FROM hypothesis_sets WHERE symbol='BTCUSDT')")
        now = NOW + timedelta(days=400)  # every row is far past retention
        assert store.reap_hypothesis_sets(now, retention_seconds=60.0) == 0
        with sqlite3.connect(path) as connection:
            rows = connection.execute(
                "SELECT seq, visible_at_us FROM hypothesis_sets WHERE symbol='BTCUSDT' "
                "ORDER BY seq").fetchall()
        # Both survive: MAX(seq) because it is newest, the other because it is the newest VISIBLE —
        # deleting it would leave every sealed read empty until the crash row is sealed.
        assert len(rows) == 2
        assert [visible is None for _, visible in rows] == [False, True]
    finally:
        store.close()


def _seal_matrix(db_path):
    """The reviewer's 3-row table, run against one database: (unsealed reason edit, reason edit
    riding the first seal, post-seal reason edit) -> (blocked, blocked, blocked)."""
    import sqlite3 as _sqlite3

    results = {}
    with _sqlite3.connect(db_path) as connection:
        connection.execute(
            "INSERT INTO scenario_leg_runtime_receipts_v1 "
            "(scenario_id,leg_id,revision,runtime_json,runtime_digest,written_at_us,"
            " visible_at_us,schema_version,disposition_reason) VALUES (?,?,?,?,?,?,?,?,?)",
            ("s", "l", 1, "{}", "d", 10, None, 1, "premise_invalidated:birth:x"),
        )
        for name, sql, args in (
            ("unsealed_reason_only",
             "UPDATE scenario_leg_runtime_receipts_v1 SET disposition_reason=? WHERE revision=1",
             ("rewritten",)),
            ("reason_rides_the_first_seal",
             "UPDATE scenario_leg_runtime_receipts_v1 SET disposition_reason=?, visible_at_us=? "
             "WHERE revision=1", ("rewritten", 20)),
        ):
            try:
                connection.execute(sql, args)
            except _sqlite3.IntegrityError:
                results[name] = "blocked"
            else:
                results[name] = "ALLOWED"
                connection.rollback()
        connection.execute(
            "UPDATE scenario_leg_runtime_receipts_v1 SET visible_at_us=? WHERE revision=1", (20,)
        )
        try:
            connection.execute(
                "UPDATE scenario_leg_runtime_receipts_v1 SET disposition_reason=? WHERE revision=1",
                ("rewritten",),
            )
        except _sqlite3.IntegrityError:
            results["after_seal"] = "blocked"
        else:
            results["after_seal"] = "ALLOWED"
    return results


def test_the_durable_disposition_cannot_be_rewritten_by_the_first_seal(tmp_path) -> None:
    """astra A7 S2: 봉인 불변식의 열 목록에 새 ``disposition_reason`` 이 빠져 있었다.

    실패 형태: "reason 변경 + 최초 visible_at_us 봉인" 을 한 UPDATE 로 하면 **허용**됐다 —
    영구 증거의 유일한 가변 필드가 봉인과 함께 바뀔 수 있었다는 뜻이다. 새 DB 와 **구 스키마에
    migration 을 적용한 DB** 양쪽에서 같은 표가 나와야 한다(`CREATE TRIGGER IF NOT EXISTS` 는
    기존 트리거를 갱신하지 못하므로 migration 이 드롭 후 재생성한다).
    """
    import sqlite3 as _sqlite3

    fresh = tmp_path / "fresh.sqlite3"
    SqliteScenarioStore(fresh)
    assert _seal_matrix(fresh) == {
        "unsealed_reason_only": "blocked",
        "reason_rides_the_first_seal": "blocked",
        "after_seal": "blocked",
    }

    # A database created by the PREVIOUS schema (no column, older trigger), then migrated.
    legacy = tmp_path / "legacy.sqlite3"
    with _sqlite3.connect(legacy) as connection:
        connection.executescript(
            """
            CREATE TABLE scenario_leg_runtime_receipts_v1 (
                scenario_id TEXT NOT NULL, leg_id TEXT NOT NULL,
                revision INTEGER NOT NULL CHECK(typeof(revision)='integer' AND revision>=0),
                runtime_json TEXT NOT NULL, runtime_digest TEXT NOT NULL,
                written_at_us INTEGER NOT NULL CHECK(typeof(written_at_us)='integer'),
                visible_at_us INTEGER CHECK(visible_at_us IS NULL OR
                    (typeof(visible_at_us)='integer' AND visible_at_us>=written_at_us)),
                schema_version INTEGER NOT NULL DEFAULT 1 CHECK(schema_version=1),
                PRIMARY KEY (scenario_id,leg_id,revision));
            CREATE TRIGGER leg_runtime_receipt_seal_only
            BEFORE UPDATE ON scenario_leg_runtime_receipts_v1
            WHEN OLD.visible_at_us IS NOT NULL OR NEW.visible_at_us IS NULL
                OR NEW.runtime_json IS NOT OLD.runtime_json
            BEGIN SELECT RAISE(ABORT, 'leg runtime receipt permits only its first seal'); END;
            """
        )
    SqliteScenarioStore(legacy)
    assert _seal_matrix(legacy) == {
        "unsealed_reason_only": "blocked",
        "reason_rides_the_first_seal": "blocked",
        "after_seal": "blocked",
    }


def test_a_premise_refresh_that_cannot_advance_takes_no_write_lock(tmp_path) -> None:
    """A7c S2: 같은 시각·후퇴 시각의 재검증은 반환값만 False 가 아니라 **잠금도 잡지 않는다**.

    U3c 는 매 호출마다 ``BEGIN IMMEDIATE``/``COMMIT`` 을 열었다 — no-op 이 main DB 의 writer
    잠금을 소비했다. 저장된 시각을 먼저 읽고, 전진하지 못하는 호출은 트랜잭션 없이 반환한다.
    (UPDATE 의 술어는 그대로 남아 있으므로 이 읽기는 최적화이지 보장이 아니다.)
    """
    from datetime import timedelta

    store = SqliteScenarioStore(tmp_path / "premise-lock.sqlite3", knowledge_clock=lambda: NOW)
    try:
        with sqlite3.connect(store._path) as connection:
            connection.execute(
                "INSERT INTO intents (intent_id, intent_json, state, created_at) "
                "VALUES (?, ?, ?, ?)",
                ("intent-lock", "{}", _store_mod.INTENT_READY, NOW.isoformat()),
            )

        statements: list[str] = []
        original_connect = store._connect

        def _tracing_connect():
            connection = original_connect()
            connection.set_trace_callback(statements.append)
            return connection

        store._connect = _tracing_connect
        results = [
            store.record_premise_revalidation("intent-lock", NOW + timedelta(seconds=n))
            for n in (10, 10, 5)
        ]
        store._connect = original_connect

        assert results == [True, False, False]
        begins = [item for item in statements if item.strip().upper().startswith("BEGIN IMMEDIATE")]
        assert len(begins) == 1, f"only the advancing call may take the write lock: {statements}"
        assert store.read_premise_revalidation("intent-lock") == NOW + timedelta(seconds=10)
    finally:
        store.close()


def test_a_tick_of_premise_refreshes_takes_one_write_lock(tmp_path) -> None:
    """A7d §7: N 개 READY intent 의 재검증이 N 개 트랜잭션이면 burst 에서 서로 경쟁한다.

    평균 처리량이 아니라 **동시 도착**이 문제였다(entry·exit·kill 이 같은 reducer 와 10초
    busy timeout 을 공유한다). 한 틱의 전진을 한 트랜잭션으로 커밋한다.
    """
    from datetime import timedelta

    store = SqliteScenarioStore(tmp_path / "premise-batch.sqlite3", knowledge_clock=lambda: NOW)
    try:
        with sqlite3.connect(store._path) as connection:
            for index in range(5):
                connection.execute(
                    "INSERT INTO intents (intent_id, intent_json, state, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (f"intent-{index}", "{}", _store_mod.INTENT_READY, NOW.isoformat()),
                )

        statements: list[str] = []
        original_connect = store._connect

        def _tracing_connect():
            connection = original_connect()
            connection.set_trace_callback(statements.append)
            return connection

        store._connect = _tracing_connect
        advanced = store.record_premise_revalidations(
            {f"intent-{index}": NOW + timedelta(seconds=10) for index in range(5)}
        )
        store._connect = original_connect

        assert advanced == 5
        begins = [item for item in statements if item.strip().upper().startswith("BEGIN IMMEDIATE")]
        assert len(begins) == 1, f"one tick must take one write lock: {begins}"
        for index in range(5):
            assert store.read_premise_revalidation(f"intent-{index}") == (
                NOW + timedelta(seconds=10)
            )
        # 전진하지 못하는 배치는 잠금을 아예 잡지 않는다.
        statements.clear()
        store._connect = _tracing_connect
        assert store.record_premise_revalidations(
            {f"intent-{index}": NOW for index in range(5)}
        ) == 0
        store._connect = original_connect
        assert store.record_premise_revalidations({}) == 0
    finally:
        store.close()
