"""Permanent regressions from independent DX01–03 causal review."""
from dataclasses import replace
from datetime import timedelta
import json
import sqlite3
import pytest
from auto_trade.market_data.market_view import build_market_evidence_state
from auto_trade.market_data.models import Timeframe, MarketEvidenceState
from auto_trade.setup.materializer import build_hypothesis_set
from auto_trade.storage.observation_snapshots import SqliteObservationSnapshotStore
from auto_trade.storage.scenario_store import SqliteScenarioStore
from tests.auto_trade.market_data.test_market_evidence import snapshot, NOW
from tests.auto_trade.setup.test_hypothesis_set import market, opinions
from tests.auto_trade.market_data.test_source_availability_models import source, identity


def test_same_closed_source_repoll_does_not_add_a_market_revision(tmp_path):
    first = build_market_evidence_state(snapshot(), None, decision_at=NOW)
    later = NOW + timedelta(seconds=1)
    snap = replace(snapshot(), captured_at=later,
                   klines_received_times={tf:later for tf in snapshot().candles})
    repeated = build_market_evidence_state(snap, first, decision_at=later)
    assert first.evidence_refs == repeated.evidence_refs
    assert [i.raw_digest for i in first.items] == [i.raw_digest for i in repeated.items]
    assert repeated.digest == first.digest, 'same source content became a revision just through receipt time'


def test_market_store_clock_regression_does_not_rewrite_past(tmp_path):
    clock = [NOW+timedelta(seconds=10)]
    store = SqliteObservationSnapshotStore(tmp_path/'obs.db', knowledge_clock=lambda:clock[0])
    try:
        first = build_market_evidence_state(snapshot(), None, decision_at=NOW)
        store.record_market_evidence(first)
        cutoff=NOW+timedelta(seconds=6)
        assert store.latest_market_evidence('BTCUSDT',as_of=cutoff) is None
        clock[0]=NOW+timedelta(seconds=5)
        revision=replace(first,regime='range',previous_state_digest=first.digest,transition_reason='source_revised')
        try:
            store.record_market_evidence(revision)
        except (ValueError,RuntimeError):
            pass
        assert store.latest_market_evidence('BTCUSDT',as_of=cutoff) is None, 'new data appeared in already-unavailable past cutoff'
    finally:
        store.close()


def test_hypothesis_store_clock_regression_does_not_rewrite_past(tmp_path):
    clock=[NOW+timedelta(seconds=10)]
    store=SqliteScenarioStore(tmp_path/'scenario.db',knowledge_clock=lambda:clock[0])
    try:
        first=build_hypothesis_set(market(),opinions(),previous=(),decision_at=NOW)
        store.record_hypotheses('BTCUSDT',first,as_of=NOW)
        cutoff=NOW+timedelta(seconds=6)
        assert store.read_hypotheses('BTCUSDT',as_of=cutoff)==()
        clock[0]=NOW+timedelta(seconds=5)
        revised=tuple(replace(item,state='watching',weight=None) for item in first)
        try:
            store.record_hypotheses('BTCUSDT',revised,as_of=NOW,previous=first)
        except (ValueError,RuntimeError):
            pass
        assert store.read_hypotheses('BTCUSDT',as_of=cutoff)==(), 'hypothesis revision backdated into previous cutoff'
    finally:
        store.close()


def test_expired_evidence_does_not_activate_new_hypotheses():
    old=market()
    decision=NOW+timedelta(hours=5)
    fresh=tuple(replace(op, detections=tuple(replace(d, observed_at=decision, expires_at=decision+timedelta(minutes=5)) for d in op.detections)) for op in opinions())
    rows=build_hypothesis_set(old,fresh,previous=(),decision_at=decision)
    assert rows
    assert all(item.expires_at<decision for item in old.items)
    assert all(item.weight is None and item.state=='watching' for item in rows), 'expired H4/H1/setup evidence remains active'


def test_conflicting_h4_ema_and_slope_is_not_confirmed_structure():
    snap=snapshot()
    trends=dict(snap.trend_facts)
    trends[Timeframe.H4]=replace(trends[Timeframe.H4],slope_atr_per_bar=.3)
    state=build_market_evidence_state(replace(snap,trend_facts=trends),None,decision_at=NOW)
    h4=next(item for item in state.items if item.role=='structure')
    assert h4.structural_direction is None
    rows=build_hypothesis_set(state,opinions(),previous=(),decision_at=NOW)
    assert all(item.state=='watching' and item.weight is None for item in rows), 'H4 ambiguous structure classified from display slope'


def test_available_source_revision_changes_market_provenance():
    src=source(received_at=NOW,available_at=NOW,expires_at=NOW+timedelta(hours=1),measurement_end=NOW)
    snap=replace(snapshot(),source_availability=(src,))
    first=build_market_evidence_state(snap,None,decision_at=NOW)
    newer=replace(src,revision_id='r2',raw_digest='new-source',receipt_id='r2',supersedes_revision_id=src.revision_id)
    revised=build_market_evidence_state(replace(snap,source_availability=(newer,)),first,decision_at=NOW)
    assert revised.digest!=first.digest, 'usable source identity/revision/raw digest was discarded'


def test_source_population_revision_changes_market_provenance():
    src=source(received_at=NOW,available_at=NOW,expires_at=NOW+timedelta(hours=1),measurement_end=NOW)
    one=build_market_evidence_state(replace(snapshot(),source_availability=(src,)),None,decision_at=NOW)
    other=replace(src,identity=replace(src.identity,population_version='labels-2'))
    two=build_market_evidence_state(replace(snapshot(),source_availability=(other,)),one,decision_at=NOW)
    assert one.digest!=two.digest, 'population definition change did not reach evidence identity'


def test_payload_roundtrip_and_same_decision_are_identical():
    state=build_market_evidence_state(snapshot(),None,decision_at=NOW)
    copy=MarketEvidenceState.from_payload(json.loads(json.dumps(state.payload())))
    assert state==copy and state.digest==copy.digest
    a=build_hypothesis_set(state,opinions(),previous=(),decision_at=NOW)
    b=build_hypothesis_set(copy,tuple(reversed(opinions())),previous=(),decision_at=NOW)
    assert a==b




def test_future_receipt_and_snapshot_are_rejected():
    future=NOW+timedelta(seconds=1)
    with pytest.raises(ValueError):
        build_market_evidence_state(replace(snapshot(),captured_at=future),None,decision_at=NOW)
    src=source(received_at=future,available_at=future,expires_at=future+timedelta(hours=1))
    with pytest.raises(ValueError):
        replace(snapshot(),source_availability=(src,))


def test_hypothesis_seal_failure_remains_invisible_then_reopens(tmp_path,monkeypatch):
    path=tmp_path/'scenario.db'
    store=SqliteScenarioStore(path,knowledge_clock=lambda:NOW)
    first=build_hypothesis_set(market(),opinions(),previous=(),decision_at=NOW)
    monkeypatch.setattr(store,'_seal_hypotheses',lambda:None)
    assert store.record_hypotheses('BTCUSDT',first,as_of=NOW)
    assert store.read_hypotheses('BTCUSDT',as_of=NOW+timedelta(days=1))==()
    store.close()
    reopened=SqliteScenarioStore(path,knowledge_clock=lambda:NOW+timedelta(seconds=2))
    try:
        assert reopened.read_hypotheses('BTCUSDT',as_of=NOW)==()
        assert reopened.read_hypotheses('BTCUSDT',as_of=NOW+timedelta(seconds=2))==first
    finally:
        reopened.close()

@pytest.mark.parametrize('kind', ['market','hypothesis'])
def test_real_clock_exception_after_commit_is_invisible_and_recovers(tmp_path, monkeypatch, kind):
    path=tmp_path/(kind+'.db')
    if kind=='market':
        store=SqliteObservationSnapshotStore(path,knowledge_clock=lambda:NOW)
        state=build_market_evidence_state(snapshot(),None,decision_at=NOW)
    else:
        store=SqliteScenarioStore(path,knowledge_clock=lambda:NOW)
        state=build_hypothesis_set(market(),opinions(),previous=(),decision_at=NOW)
    calls=[0]
    def crash_clock():
        calls[0]+=1
        if calls[0]==1:
            return NOW
        raise RuntimeError('post-commit knowledge clock failure')
    monkeypatch.setattr(store,'_knowledge_clock',crash_clock)
    if kind=='market':
        assert store.record_market_evidence(state)
        assert store.latest_market_evidence('BTCUSDT',as_of=NOW+timedelta(days=1)) is None
    else:
        with pytest.raises(RuntimeError,match='post-commit'):
            store.record_hypotheses('BTCUSDT',state,as_of=NOW)
        assert store.read_hypotheses('BTCUSDT',as_of=NOW+timedelta(days=1))==()
    store.close()
    if kind=='market':
        recovered=SqliteObservationSnapshotStore(path,knowledge_clock=lambda:NOW+timedelta(seconds=2))
        assert recovered.latest_market_evidence('BTCUSDT',as_of=NOW) is None
        assert recovered.latest_market_evidence('BTCUSDT',as_of=NOW+timedelta(seconds=2))==state
    else:
        recovered=SqliteScenarioStore(path,knowledge_clock=lambda:NOW+timedelta(seconds=2))
        assert recovered.read_hypotheses('BTCUSDT',as_of=NOW)==()
        assert recovered.read_hypotheses('BTCUSDT',as_of=NOW+timedelta(seconds=2))==state
    recovered.close()
