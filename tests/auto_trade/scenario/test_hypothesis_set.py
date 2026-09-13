"""Concurrent interpretations, original TTL, group dedup and durable recovery."""
import sqlite3
from dataclasses import replace
from datetime import timedelta

import pytest

from auto_trade.infra.scenario_store import SqliteScenarioStore
from auto_trade.observe.market_view import build_market_evidence_state
from auto_trade.scenario.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.scenario.materializer import build_hypothesis_set, materialize_scenario
from auto_trade.strategy.models import Side
from tests.auto_trade.observe.test_market_evidence import snapshot, NOW
from tests.auto_trade.scenario.test_materializer import _opinion, _snapshot, _book, _registry, NOW as OLD_NOW


def opinions():
    result = []
    for side in (Side.LONG, Side.SHORT):
        opinion = _opinion(side=side)
        detection = replace(opinion.detections[0], observed_at=NOW, expires_at=NOW+timedelta(minutes=5))
        result.append(replace(opinion, opinion_id="opinion-"+side.value, detections=(detection,)))
    return tuple(result)


def market():
    state = build_market_evidence_state(snapshot(), None, decision_at=NOW)
    # H1 opposite STRUCTURE, not just an upward lower-timeframe slope.
    items = tuple(replace(item, strength=.2, structural_direction="up")
                  if item.role == "context" else item for item in state.items)
    return replace(state, items=items)


def test_continuation_countertrend_and_reversal_coexist_without_majority_vote():
    values = build_hypothesis_set(market(), opinions(), previous=(), decision_at=NOW)
    assert {(item.kind, item.side) for item in values} == {
        ("continuation", Side.SHORT), ("countertrend", Side.LONG), ("reversal", Side.LONG),
    }
    assert sum(item.weight for item in values) == pytest.approx(1)
    assert all(item.source_state_digest == market().digest for item in values)


def test_opposite_slope_alone_does_not_confirm_structural_reversal():
    state = build_market_evidence_state(snapshot(), None, decision_at=NOW)
    values = build_hypothesis_set(state, opinions(), previous=(), decision_at=NOW)
    assert "reversal" not in {item.kind for item in values}


def test_same_evidence_group_repetition_does_not_change_weights():
    a = build_hypothesis_set(market(), opinions(), previous=(), decision_at=NOW)
    long = opinions()[0]
    duplicate = replace(long, detections=long.detections*3)
    b = build_hypothesis_set(market(), (duplicate, opinions()[1], duplicate), previous=(), decision_at=NOW)
    assert [(item.hypothesis_id, item.weight) for item in a] == [(item.hypothesis_id, item.weight) for item in b]


def test_ttl_is_fixed_on_refresh_and_terminal_episode_never_revives():
    first = build_hypothesis_set(market(), opinions(), previous=(), decision_at=NOW)
    later = tuple(replace(item, detections=tuple(replace(d, observed_at=NOW+timedelta(seconds=1),
                   expires_at=NOW+timedelta(hours=1)) for d in item.detections)) for item in opinions())
    refreshed = build_hypothesis_set(market(), later, previous=first, decision_at=NOW+timedelta(seconds=1))
    assert [(item.hypothesis_id,item.created_at,item.expires_at) for item in first] == [
        (item.hypothesis_id,item.created_at,item.expires_at) for item in refreshed]
    expired = build_hypothesis_set(market(), later, previous=refreshed, decision_at=NOW+timedelta(minutes=5))
    assert all(item.state == "expired" and item.transition_reason == "scenario_expired" for item in expired)
    again = build_hypothesis_set(market(), later, previous=expired, decision_at=NOW+timedelta(minutes=6))
    assert again == expired


def test_unknown_strength_never_fabricates_uniform_probabilities():
    state = replace(market(), trend_strength=None, evidence_refs=(), counter_evidence_refs=())
    values = build_hypothesis_set(state, opinions(), previous=(), decision_at=NOW)
    assert values and all(item.weight is None and item.state == "watching" for item in values)


def test_terminal_episode_needs_new_closed_setup_source_not_receipt_or_opinion_id():
    first = build_hypothesis_set(market(), opinions(), previous=(), decision_at=NOW)
    decision = NOW + timedelta(minutes=10)
    fresh_opinions = tuple(replace(op, opinion_id=op.opinion_id + "-delivery", detections=tuple(
        replace(d, observed_at=decision, expires_at=decision+timedelta(minutes=5))
        for d in op.detections)) for op in opinions())
    # Merely changing the receipt/detection timestamps cannot revive an episode. U6: the receipt
    # clock is ``available_at``; ``expires_at`` is ``last_close + one bar``, i.e. the window's
    # TERMINAL BAR, so re-delivery moves the former and leaves the latter alone.
    repeated_state = replace(market(), as_of=decision, items=tuple(replace(item,
        available_at=decision) for item in market().items))
    repeated = build_hypothesis_set(repeated_state, fresh_opinions, previous=first, decision_at=decision)
    assert {item.hypothesis_id for item in repeated} == {item.hypothesis_id for item in first}
    assert all(item.state == "expired" for item in repeated)
    # Actual next closed setup bar is a new independent source event — its window boundary advances
    # by exactly one bar, which is what a new closed bar means (a changed content hash alone is not:
    # see test_widening_the_fetched_window_is_not_a_new_source_event in test_hypothesis_weights).
    next_state = replace(repeated_state, items=tuple(replace(item,
        raw_digest="next-closed-setup", ref_id="trend:15m:next-closed-setup",
        expires_at=item.expires_at+timedelta(minutes=15))
        if item.role == "setup" and item.group == "price_structure" else item for item in repeated_state.items))
    next_set = build_hypothesis_set(next_state, fresh_opinions, previous=repeated, decision_at=decision)
    assert len(next_set) == 3
    assert all(item.state == "active" and item.created_at == decision for item in next_set)
    assert not ({item.hypothesis_id for item in next_set} & {item.hypothesis_id for item in first})
    assert {item.declaration_key for item in next_set} == {item.declaration_key for item in first}


def test_hypothesis_set_reopens_at_physical_cutoff_without_extra_confirmation(tmp_path):
    path = tmp_path / "scenario.db"
    clock = [NOW+timedelta(seconds=1)]
    store = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    first = build_hypothesis_set(market(), opinions(), previous=(), decision_at=NOW)
    assert store.record_hypotheses("BTCUSDT", first, as_of=NOW)
    assert not store.read_hypotheses("BTCUSDT", as_of=NOW)
    store.close()
    store = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    prior = store.read_hypotheses("BTCUSDT", as_of=clock[0])
    assert prior == first
    assert not store.record_hypotheses("BTCUSDT", prior, as_of=clock[0], previous=prior)
    expired = build_hypothesis_set(market(), (), previous=prior, decision_at=NOW+timedelta(minutes=5))
    with pytest.raises(ValueError, match="revision conflict"):
        store.record_hypotheses("BTCUSDT", expired, as_of=NOW+timedelta(minutes=5))
    clock[0] = NOW+timedelta(minutes=5)
    assert store.record_hypotheses("BTCUSDT", expired, as_of=clock[0], previous=prior)
    assert store.read_hypotheses("BTCUSDT", as_of=clock[0]) == expired
    store.close()


def test_schema_drift_in_stored_digest_does_not_freeze_the_symbol(tmp_path):
    """실사고 2026-09-13 10:45~: rows written before U6 carried digests computed without the U6
    fields; the CAS compared that stale string against a re-digest of the SAME set and refused
    every later write for BNBUSDT (30 conflicts per boot). The CAS must ask "did the writer read
    the latest row" — a stale stored string is not a stale writer."""
    path = tmp_path / "scenario.db"
    clock = [NOW + timedelta(seconds=1)]
    store = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    first = build_hypothesis_set(market(), opinions(), previous=(), decision_at=NOW)
    assert store.record_hypotheses("BTCUSDT", first, as_of=NOW)
    # The older writer: same payload, ``set_digest`` computed under the previous schema.
    with sqlite3.connect(path) as raw:
        raw.execute("UPDATE hypothesis_sets SET set_digest=? WHERE symbol='BTCUSDT'",
                    ("digest-under-the-previous-schema",))
    clock[0] = NOW + timedelta(minutes=5)
    prior = store.read_hypotheses("BTCUSDT", as_of=clock[0])
    assert prior == first
    expired = build_hypothesis_set(market(), (), previous=prior, decision_at=clock[0])
    assert store.record_hypotheses("BTCUSDT", expired, as_of=clock[0], previous=prior)
    assert store.read_hypotheses("BTCUSDT", as_of=clock[0]) == expired
    # A writer that did NOT read the latest row still conflicts — stale string or not.
    clock[0] = NOW + timedelta(minutes=6)
    with pytest.raises(ValueError, match="revision conflict"):
        store.record_hypotheses("BTCUSDT", first, as_of=clock[0], previous=())
    store.close()


def test_a_row_from_a_newer_schema_fails_loudly_instead_of_a_bare_type_error(tmp_path):
    """astra A3 (2026-09-13): unknown payload keys (a schema downgrade) must not surface as TypeError."""
    import json
    path = tmp_path / "scenario.db"
    clock = [NOW + timedelta(seconds=1)]
    store = SqliteScenarioStore(path, knowledge_clock=lambda: clock[0])
    first = build_hypothesis_set(market(), opinions(), previous=(), decision_at=NOW)
    assert store.record_hypotheses("BTCUSDT", first, as_of=NOW)
    with sqlite3.connect(path) as raw:
        row = raw.execute("SELECT payload_json FROM hypothesis_sets WHERE symbol='BTCUSDT'").fetchone()
        payload = json.loads(row[0])
        payload[0]["field_from_a_future_schema"] = 1
        raw.execute("UPDATE hypothesis_sets SET set_digest='digest-under-a-newer-schema', payload_json=? "
                    "WHERE symbol='BTCUSDT'", (json.dumps(payload),))
    clock[0] = NOW + timedelta(minutes=5)
    expired = build_hypothesis_set(market(), (), previous=first, decision_at=clock[0])
    with pytest.raises(ValueError, match="newer schema"):
        store.record_hypotheses("BTCUSDT", expired, as_of=clock[0], previous=first)
    store.close()


def test_materialized_thesis_carries_exact_evidence_digest_and_counter_refs():
    snap = _snapshot()
    evidence = build_market_evidence_state(snap, None, decision_at=OLD_NOW)
    # 픽스처 스냅샷에 캔들이 없어 U13 구조-스탑 관문은 자(ATR)를 못 구한다 — 이 테스트가
    # 보는 것은 증거 digest 배선이므로 그 관문을 명시적으로 끈다(관문 계약 =
    # ``tests/auto_trade/scenario/test_structural_stop_gate.py``).
    no_stop_gate = StructuralStopPolicy(enforced=False)
    original = materialize_scenario(_opinion(), _book(), snap, _registry(), stop_policy=no_stop_gate).candidate
    wired = materialize_scenario(_opinion(), _book(), replace(snap, market_evidence=evidence),
                                 _registry(), stop_policy=no_stop_gate).candidate
    assert "market_state:"+evidence.digest in wired.thesis_plan.evidence_refs
    assert wired.scenario_id == original.scenario_id
    assert wired.input_digest == original.input_digest
    assert wired.expires_at == original.expires_at
