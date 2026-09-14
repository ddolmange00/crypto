"""MTF roles, causal expiry and durable market-state transitions."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from auto_trade.storage.observation_snapshots import SqliteObservationSnapshotStore, market_evidence_history
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.market_view import build_market_evidence_state
from auto_trade.market_data.models import (
    BarFlowFacts, CandleBar, MarketConditionSet, MarketEvidenceState, MarketOverlay,
    MarketRegime, SymbolSnapshot, Timeframe, TrendFacts, timeframe_seconds,
)

NOW = datetime(2026, 9, 11, 12, tzinfo=timezone.utc)


def snapshot():
    bars, trends = {}, {}
    for tf, slope in ((Timeframe.H4, -.5), (Timeframe.H1, -.2), (Timeframe.M15, .8), (Timeframe.M5, .9)):
        step = timedelta(seconds=timeframe_seconds(tf))
        bars[tf] = (CandleBar(NOW-step, NOW, 100, 102, 99, 101, 10),)
        trends[tf] = TrendFacts((20, 50), (99, 101), 20, slope)
    return SymbolSnapshot(
        "frame-1", "BTCUSDT", NOW, NOW, {}, bars, DataHealth(DataHealthState.PARTIAL),
        MarketConditionSet(MarketRegime.TREND, frozenset(), (), NOW, 1),
        trend_facts=trends, bar_flow_facts={Timeframe.M15: BarFlowFacts(20, .7, None, 0, .4, .2)},
        klines_received_times={tf: NOW for tf in bars},
    )


def test_four_hour_decline_and_fifteen_minute_rally_remain_two_axes():
    state = build_market_evidence_state(snapshot(), None, decision_at=NOW)
    assert state.trend_strength < 0 < state.reversal_pressure
    assert state.counter_evidence_refs
    assert {item.role for item in state.items} == {"structure", "context", "setup", "trigger"}
    assert len([item for item in state.items if item.group == "perp_taker_flow"]) == 1
    assert MarketEvidenceState.from_payload(state.payload()) == state


def test_event_overlay_preserves_structural_direction():
    snap = snapshot()
    event = replace(snap, market_conditions=replace(snap.market_conditions,
                    overlays=frozenset({MarketOverlay.EVENT_WINDOW})))
    plain = build_market_evidence_state(snap, None, decision_at=NOW)
    state = build_market_evidence_state(event, None, decision_at=NOW)
    assert state.trend_strength == plain.trend_strength
    assert state.regime == plain.regime
    assert state.overlays == ("event_window",)


def test_polling_and_frame_identity_do_not_invent_new_evidence():
    a = build_market_evidence_state(snapshot(), None, decision_at=NOW)
    b = build_market_evidence_state(replace(snapshot(), frame_id="poll-again"), a,
                                    decision_at=NOW+timedelta(seconds=1))
    assert b.digest == a.digest
    assert b.evidence_refs == a.evidence_refs
    assert b.previous_state_digest == a.previous_state_digest


def test_silent_source_expires_at_boundary_and_only_transitions_once(tmp_path):
    clock = [NOW]
    path = tmp_path / "observations.sqlite3"
    store = SqliteObservationSnapshotStore(path, knowledge_clock=lambda: clock[0])
    first = build_market_evidence_state(snapshot(), None, decision_at=NOW)
    assert store.record_market_evidence(first)
    boundary = NOW+timedelta(minutes=5)
    before = build_market_evidence_state(snapshot(), first, decision_at=boundary-timedelta(microseconds=1))
    assert before.digest == first.digest
    expired = build_market_evidence_state(snapshot(), first, decision_at=boundary)
    assert expired.digest != first.digest
    assert expired.transition_reason == "freshness_expired"
    assert "trend:5m:stale" in expired.unavailable_refs
    clock[0] = boundary
    assert store.record_market_evidence(expired)
    store.close()
    store = SqliteObservationSnapshotStore(path, knowledge_clock=lambda: clock[0])
    prior = store.latest_market_evidence("BTCUSDT", as_of=boundary)
    repeated = build_market_evidence_state(snapshot(), prior, decision_at=boundary+timedelta(seconds=1))
    assert not store.record_market_evidence(repeated)
    with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as db:
        assert len(market_evidence_history(db, symbol="BTCUSDT", as_of=boundary)) == 2
        assert len(market_evidence_history(db, symbol="BTCUSDT", as_of=NOW)) == 1
    store.close()


def test_durable_availability_cannot_be_backdated_and_conflicting_history_is_rejected(tmp_path):
    store = SqliteObservationSnapshotStore(tmp_path / "obs.db", knowledge_clock=lambda: NOW+timedelta(seconds=2))
    first = build_market_evidence_state(snapshot(), None, decision_at=NOW)
    store.record_market_evidence(first)
    assert store.latest_market_evidence("BTCUSDT", as_of=NOW) is None
    assert store.latest_market_evidence("BTCUSDT", as_of=NOW+timedelta(seconds=2)) == first
    wrong = replace(first, previous_state_digest="wrong", regime="range")
    with pytest.raises(ValueError, match="ancestry"):
        store.record_market_evidence(wrong)
    store.close()


def test_future_snapshot_is_not_usable_and_missing_is_not_zero():
    with pytest.raises(ValueError, match="capture"):
        build_market_evidence_state(snapshot(), None, decision_at=NOW-timedelta(microseconds=1))
    state = build_market_evidence_state(replace(snapshot(), trend_facts={}, bar_flow_facts={}), None,
                                        decision_at=NOW)
    assert state.trend_strength is None and state.reversal_pressure is None
    assert not state.evidence_refs and state.unavailable_refs


def test_unsealed_transition_is_invisible_then_recovers_without_duplicate(tmp_path, monkeypatch):
    path = tmp_path / "obs.db"
    store = SqliteObservationSnapshotStore(path, knowledge_clock=lambda: NOW)
    monkeypatch.setattr(store, "_seal_after_commit", lambda connection: None)
    state = build_market_evidence_state(snapshot(), None, decision_at=NOW)
    assert store.record_market_evidence(state)
    assert store.latest_market_evidence("BTCUSDT", as_of=NOW) is None
    store.close()
    recovered = SqliteObservationSnapshotStore(path, knowledge_clock=lambda: NOW+timedelta(seconds=2))
    assert recovered.latest_market_evidence("BTCUSDT", as_of=NOW) is None
    assert recovered.latest_market_evidence("BTCUSDT", as_of=NOW+timedelta(seconds=2)) == state
    assert not recovered.record_market_evidence(state)
    recovered.close()
