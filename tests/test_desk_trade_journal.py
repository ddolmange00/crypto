"""Temp-only joined journal: identity, temporal cuts, corruption and no writes."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import zlib
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from dashboard import trade_journal as projection
from dashboard.crypto_reader import CryptoReader
from auto_trade.entry.idempotency import build_entry_intent
from auto_trade.entry.models import TriggerEvidence
from auto_trade.storage.decision_journal import SqliteDecisionJournal
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.storage.scenario_store import SqliteScenarioStore, serialize_candidate, serialize_intent
from auto_trade.research.learn.risk_decisions import RiskDecisionRecord, RiskLane, RiskVerdict, SqliteRiskDecisionStore
from auto_trade.position.flow_facts import FlowReads, FlowFactorEvaluation, FactorEvaluationState, FLOW_FACTOR_IDS
from auto_trade.position.journal import (ManageDecisionRecord, DecisionContextSnapshotV1, DecisionFactSnapshot,
                                       serialize_decision_context)
from auto_trade.setup.edge import CellKey
from auto_trade.setup.models import (ScenarioCandidate, LegSpec, LegRole, PriceBand, TriggerSpec,
    InvalidationSpec, PayoffPlan, TargetSpec, AllocationPlan, ThesisPlan)
from auto_trade.strategies.models import Side

T0 = datetime(2026, 8, 1, 12, tzinfo=timezone.utc)


def _t(seconds=0):
    return T0 + timedelta(seconds=seconds)


def _insert(path, table, **values):
    with sqlite3.connect(path) as connection:
        connection.execute(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' for _ in values)})",
                           tuple(values.values()))


def _sql(path, query, args=()):
    with sqlite3.connect(path) as connection:
        return connection.execute(query, args).fetchall()


@pytest.fixture
def source(tmp_path, monkeypatch):
    runtime, learning, risk = (tmp_path / name for name in ("runtime.sqlite3", "learning.sqlite3", "risk.sqlite3"))
    store = SqliteEffectStore(runtime, knowledge_clock=lambda: _t(1))
    store.close()
    SqliteScenarioStore(runtime)
    SqliteDecisionJournal(learning)
    SqliteRiskDecisionStore(risk)
    _sql(learning, "CREATE TABLE exit_reviews(position_id TEXT PRIMARY KEY, symbol TEXT, closed_at TEXT, "
         "reviewed_at TEXT, verdict TEXT, regret_kind TEXT, payload_json TEXT, visible_at TEXT)")
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(runtime))
    monkeypatch.setenv("CRYPTO_V3_LEARNING_DB", str(learning))
    monkeypatch.setenv("CRYPTO_V3_RISK_DECISIONS_DB", str(risk))
    leg = LegSpec(leg_id="leg-1", role=LegRole.LEG1, anchor_id="low", band=PriceBand(99, 101, 100),
                  trigger=TriggerSpec(event="reclaim", confirmation="close", max_wait_seconds=60, timeframe="1h"),
                  allocation_frac=1.0, on_fail="abort")
    candidate = ScenarioCandidate(scenario_id="scn:with:colon", input_digest="upstream-input", strategy_id="A1",
        blueprint_id="bp", blueprint_version=1, opinion_id="op", frame_id="birth-frame", symbol="BTCUSDT",
        side=Side.LONG, style="swing", created_at=T0, expires_at=_t(3600), legs=(leg,),
        invalidation=InvalidationSpec("low", 95, "close_below", 1),
        payoff=PayoffPlan((TargetSpec("tp-1", "high", PriceBand(110, 112, 111), 1.0),), "trail_structure", 7200),
        allocation=AllocationPlan({LegRole.LEG1: 1.0}, 0, "single"),
        thesis_plan=ThesisPlan("thesis", "reclaim higher low", ("level:low",), ("break_low",),
                               ("trend",), ("low", "high"), "reclaim_and_run", "low"))
    cell = CellKey("A1", "RANGE", Side.LONG, "swing")
    intent = build_entry_intent(candidate, leg, TriggerEvidence("watch-frame", _t(1), ("close:1h",),
        {"trigger_timeframe": "1h", "trigger_event": "reclaim"}), decision_id="entry-decision", cell_key=cell)
    pid = f"{candidate.scenario_id}:{leg.leg_id}:BTCUSDT:long"
    reader = CryptoReader(tmp_path / "unused.json")
    return dict(runtime=runtime, learning=learning, risk=risk, candidate=candidate, intent=intent,
                pid=pid, reader=reader, cell=cell)


def _birth(s, *, archive=True, visible=2, digest=None, quantity=1):
    candidate, intent = s["candidate"], s["intent"]
    _insert(s["runtime"], "scenarios", scenario_id=candidate.scenario_id, candidate_json=serialize_candidate(candidate),
            created_at=T0.isoformat(), expires_at=_t(3600).isoformat(), status="active")
    _insert(s["runtime"], "intents", intent_id=intent.intent_id, intent_json=serialize_intent(intent), state="consumed",
            created_at=intent.created_at.isoformat())
    if archive:
        _insert(s["runtime"], "entry_evidence", intent_id=intent.intent_id, decision_id=intent.decision_id,
            scenario_id=candidate.scenario_id, scenario_digest=candidate.input_digest,
            intent_payload_digest=intent.payload_digest, candidate_json=serialize_candidate(candidate),
            intent_json=serialize_intent(intent), recorded_at_us=projection._us(_t(1)),
            visible_at_us=None if visible is None else projection._us(_t(visible)), schema_version=1)
    _fill(s, "entry-fill", "entry", quantity, 3, decision_id=intent.decision_id,
          intent_digest=intent.payload_digest if digest is None else digest)


def _fill(s, event_id, action, quantity, seconds, *, decision_id=None, intent_digest=None,
          available=None, visible=None, pid=None, price=100):
    position_id = pid or s["pid"]
    available = _t(seconds) if available is None else available
    visible = available.timestamp() if visible is None else visible
    facts = dict(client_order_id=event_id + "-order", scenario_id=s["candidate"].scenario_id, leg_id="leg-1",
        symbol="BTCUSDT", position_side="long", strategy_id="A1", regime="RANGE", style="swing", leverage=5,
        order_kind="market", stop_price=94, source_decision_id=decision_id,
        source_intent_id=s["intent"].intent_id if action == "entry" else None,
        source_intent_digest=intent_digest, source_approval_id="approval" if action == "entry" else None,
        source_reservation_id="reservation" if action == "entry" else None,
        approved_at=_t(2).isoformat(), prepared_at=_t(2).isoformat())
    _insert(s["runtime"], "execution_order_facts", **facts)
    _insert(s["runtime"], "shadow_account_fills", event_id=event_id, client_order_id=facts["client_order_id"],
        position_id=position_id, action=action, side="long" if action in ("entry", "add") else "short",
        quantity=quantity, price=price, realized_pnl=0, fee_quote=0.1, initial_risk_cash=5,
        allocated_entry_fee_quote=0, observed_at=_t(seconds).isoformat(), available_at=available.isoformat(),
        visible_at=visible, close_reason="protective_stop" if action == "protect" else "manage:thesis_changed",
        base_net_r=0.1 if action in ("reduce", "protect") else None,
        base_net_pnl=0.5 if action in ("reduce", "protect") else None)


def _manage(s, *, decision_id="manage-1", available=10, context_at=11):
    record = ManageDecisionRecord(decision_id=decision_id, position_id=s["pid"], frame_id="manage-frame",
        observed_at=_t(10), available_at=_t(available), position_version=1, situation="thesis_changed",
        action="partial_exit", route="risk_reduce", reason="structure_broke", suppressed_situations=(),
        favorable_r=0.2, max_favorable_r=0.5, directive_quantity=0.4, directive_stop_price=96,
        directive_full_close=False)
    context = DecisionContextSnapshotV1(decision_id=decision_id, evaluated_at=_t(10), available_at=_t(context_at),
        runtime_config_digest="config", policy_version="policy", elected_evidence_refs=("low:broken",),
        firing_facts=(DecisionFactSnapshot("thesis_changed", _t(10), ("low:broken",)),),
        flow_reads=FlowReads(source_status="unwired", source_reason="source_not_connected"), flow_factor_evaluations=tuple(
            FlowFactorEvaluation(k, FactorEvaluationState.UNEVALUABLE, (), "unwired", "a" * 64)
            for k in FLOW_FACTOR_IDS), group_evidence=())
    SqliteDecisionJournal(s["learning"]).record_bundle(record, context)
    return record, context


def _detail(s, seconds=100):
    return s["reader"].position_journal(s["pid"], as_of=_t(seconds))


def test_missing_database_does_not_create_files(tmp_path, monkeypatch):
    path = tmp_path / "not-created.sqlite3"
    monkeypatch.setenv("CRYPTO_V3_RUNTIME_DB", str(path))
    reader = CryptoReader(tmp_path / "unused")
    assert reader.trade_journal()["available"] is False
    assert reader.position_journal("unknown")["errors"]
    assert not path.exists()


def test_sealed_birth_survives_pruning_and_separates_original_current(source):
    _birth(source)
    _sql(source["runtime"], "DELETE FROM intents")
    _sql(source["runtime"], "DELETE FROM scenarios")
    result = _detail(source)
    assert result["available"]
    assert result["identity"]["symbol"] == "BTCUSDT"
    original = result["original_entry"]
    assert original["status"] == "complete"
    assert original["clock_quality"] == "sealed"
    assert original["thesis"]["claim"] == "reclaim higher low"
    assert original["trigger"]["facts"]["trigger_timeframe"] == "1h"
    assert original["invalidation"]["boundary"] == 95
    assert original["targets"][0]["band"]["low"] == 110
    assert result["current_geometry"]["stop_loss"] is None
    assert result["current_geometry"]["code"] == "historical_current_geometry_unavailable"


@pytest.mark.parametrize("visible", [None, 101])
def test_existing_unsealed_or_future_archive_never_unlocks_live_fallback(source, visible):
    _birth(source, visible=visible)
    result = _detail(source)
    assert result["original_entry"]["status"] == "error"
    assert result["original_entry"]["source"] == "entry_evidence"
    assert result["original_entry"]["thesis"] is None
    assert result["errors"]


def test_causal_source_digest_mismatch_cannot_quote_original(source):
    _birth(source, digest="wrong")
    result = _detail(source)
    assert result["original_entry"]["status"] == "error"
    assert "mismatch" in result["original_entry"]["code"]


def test_legacy_is_explicitly_unverified_and_pruned_is_missing(source):
    _birth(source, archive=False)
    assert _detail(source)["original_entry"]["clock_quality"] == "legacy_unverified"
    _sql(source["runtime"], "DELETE FROM intents")
    result = _detail(source)
    assert result["original_entry"]["status"] == "missing"
    assert result["original_entry"]["thesis"] is None


@pytest.mark.parametrize("quantity", [0.4, 0.99999999999])
def test_partial_exit_never_becomes_closed_even_for_tiny_residual(source, quantity):
    _birth(source)
    _fill(source, "reduce", "reduce", quantity, 20)
    result = source["reader"].trade_journal(as_of=_t(100))
    assert not result["recent_closed"]
    assert len(result["open_positions"]) == 1
    detail = _detail(source)
    assert detail["identity"]["remaining_quantity"] > 0
    assert [e for e in detail["events"] if e["kind"] == "exit"][0]["full_close"] is False


def test_add_partial_then_full_close_grouped_once(source):
    _birth(source)
    _fill(source, "add", "add", 0.2, 5)
    _fill(source, "partial", "reduce", 0.4, 20)
    _fill(source, "final", "protect", 0.8, 30, price=94)
    result = source["reader"].trade_journal(as_of=_t(100))
    assert len(result["trades"]) == len(result["recent_closed"]) == 1
    assert not result["open_positions"]
    assert result["recent_closed"][0]["closed_at"] == _t(30).isoformat()
    events = _detail(source)["events"]
    assert [e["kind"] for e in events] == ["entry", "add", "exit", "exit"]
    assert [e["full_close"] for e in events if e["kind"] == "exit"] == [False, True]


def test_future_receipt_and_microsecond_cut_do_not_close_earlier_position(source):
    _birth(source)
    late = _t(20) + timedelta(microseconds=1)
    _fill(source, "late", "reduce", 1, 10, available=late)
    prior = _detail(source, 20)
    assert prior["identity"]["status"] == "open"
    assert len(prior["events"]) == 1
    assert _detail(source, 21)["identity"]["status"] == "closed"


def test_causal_manage_join_and_protective_exit_do_not_use_nearest_decision(source):
    _birth(source)
    _manage(source)
    _fill(source, "partial", "reduce", 0.4, 20, decision_id="manage-1")
    _fill(source, "stop", "protect", 0.6, 21)
    result = _detail(source)
    events = {e["event_id"]: e for e in result["events"]}
    assert events["partial"]["situation"] == "thesis_changed"
    assert events["partial"]["context_status"] == "available"
    assert events["stop"]["reason"] == "protective_stop"
    assert events["stop"]["decision_id"] is None
    assert events["stop"]["context"] is None


def test_context_received_after_fill_is_not_its_contemporaneous_cause(source):
    _birth(source)
    _manage(source, context_at=30)
    _fill(source, "exit", "reduce", 1, 20, decision_id="manage-1")
    events = {e["event_id"]: e for e in _detail(source)["events"]}
    assert events["manage-1"]["context_status"] == "available"
    assert events["exit"]["context_status"] == "not_yet_available"
    assert events["exit"]["context"] is None


def test_context_corruption_is_not_reported_as_normal_empty(source):
    _birth(source)
    _manage(source)
    _sql(source["learning"], "UPDATE decision_contexts SET context_digest='bad'")
    result = _detail(source)
    event = next(e for e in result["events"] if e["kind"] == "manage")
    assert event["context_status"] == "error"
    assert event["context"] is None
    assert any("context" in e["code"] for e in result["errors"])


def test_decision_late_receipt_not_in_earlier_cut(source):
    _birth(source)
    _manage(source, available=30, context_at=31)
    assert not any(e["kind"] == "manage" for e in _detail(source, 20)["events"])


def test_retrospective_visible_only_after_seal_and_separate_from_events(source):
    _birth(source)
    _fill(source, "exit", "protect", 1, 20)
    payload = {"position_id": source["pid"], "verdict": "good_exit", "regret_kind": "none", "reason": "after_exit_path"}
    _insert(source["learning"], "exit_reviews", position_id=source["pid"], symbol="BTCUSDT",
        closed_at=_t(20).isoformat(), reviewed_at=_t(30).isoformat(), visible_at=_t(40).isoformat(),
        verdict="good_exit", regret_kind="none", payload_json=json.dumps(payload))
    assert not _detail(source, 35)["retrospective"]["available"]
    result = _detail(source)
    assert result["retrospective"]["verdict"] == "good_exit"
    assert all("after_exit_path" not in json.dumps(e) for e in result["events"])


def test_risk_exact_identity_digest_and_cutoff(source):
    _birth(source)
    record = RiskDecisionRecord(lane=RiskLane.ENTRY, verdict=RiskVerdict.ALLOWED, symbol="BTCUSDT", side=Side.LONG,
        cell_key=source["cell"], intent_id=source["intent"].intent_id, decision_id="entry-decision",
        scenario_id=source["candidate"].scenario_id, evaluated_at=_t(2), available_at=_t(2),
        intent_payload_digest=source["intent"].payload_digest, approval_id="approval", reservation_id="reservation",
        quantity=1, geometry_json=json.dumps({"armed_stop": 94, "target_near_edge": 110, "invalidation_price": 95}))
    SqliteRiskDecisionStore(source["risk"]).record(record)
    assert _detail(source)["original_entry"]["risk"]["armed_stop"] == 94
    _sql(source["risk"], "UPDATE risk_decisions SET geometry_json=?", (json.dumps({"armed_stop": 1}),))
    result = _detail(source)
    assert result["original_entry"]["risk"] is None
    assert any("digest_mismatch" in e["code"] for e in result["errors"])


def test_query_byte_unchanged_and_no_writable_store_constructor(source, monkeypatch):
    _birth(source)
    _manage(source)
    paths = [source[k] for k in ("runtime", "learning", "risk")]
    # The fixture's writers are WAL stores whose pooled handles close on garbage collection, and
    # the LAST handle to close checkpoints the WAL into the main file — which rewrote the bytes
    # hashed below at a GC-dependent instant (flaky 4/4 red under a loaded host, 2026-09-13).
    # Settle that before taking the baseline: collect the lingering pools, then checkpoint every
    # file so nothing is left for a later close to write. The reader under test then has to keep
    # the files byte-identical on its own merits.
    import gc
    gc.collect()
    for path in paths:
        with sqlite3.connect(path) as connection:
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before = {p: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest()) for p in paths}
    def no_write(*args, **kwargs):
        raise AssertionError("writable store instantiated")
    monkeypatch.setattr(SqliteEffectStore, "__init__", no_write)
    monkeypatch.setattr(SqliteScenarioStore, "__init__", no_write)
    monkeypatch.setattr(SqliteRiskDecisionStore, "__init__", no_write)
    assert _detail(source)["available"]
    assert source["reader"].trade_journal(as_of=_t(100))["available"]
    assert before == {p: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest()) for p in paths}


def test_bounded_fills_never_claim_complete_close(source, monkeypatch):
    _birth(source)
    _fill(source, "partial", "reduce", 0.4, 20)
    _fill(source, "final", "protect", 0.6, 21)
    monkeypatch.setattr(projection, "MAX_FILLS", 2)
    result = _detail(source)
    assert result["truncated"]
    assert result["identity"]["status"] == "unknown"
    assert all(e["full_close"] is None for e in result["events"] if e["kind"] == "exit")


def test_naive_cutoff_rejected(source):
    with pytest.raises(ValueError, match="timezone-aware"):
        source["reader"].trade_journal(as_of=datetime(2026, 8, 1))


def test_compressed_context_uses_existing_decoder_and_detects_broken_zlib(source):
    _birth(source)
    _, context = _manage(source)
    encoded = serialize_decision_context(context)
    _sql(source["learning"], "UPDATE decision_contexts SET context_json='',context_encoding='blob-zlib-v1',"
         "context_skeleton=?", (zlib.compress(encoded.encode()),))
    event = next(e for e in _detail(source)["events"] if e["kind"] == "manage")
    assert event["context_status"] == "available"
    assert event["context"]["elected_evidence_refs"] == ["low:broken"]
    _sql(source["learning"], "UPDATE decision_contexts SET context_skeleton=?", (b"corrupt",))
    event = next(e for e in _detail(source)["events"] if e["kind"] == "manage")
    assert event["context_status"] == "error"
    assert event["context"] is None


@pytest.mark.parametrize("column,value", [("available_at", None), ("observed_at", "not-a-clock"),
                                          ("visible_at", None)])
def test_unverifiable_fill_is_visible_as_missing_not_false_empty(source, column, value):
    _birth(source)
    _sql(source["runtime"], f"UPDATE shadow_account_fills SET {column}=?", (value,))
    result = source["reader"].trade_journal(as_of=_t(100))
    assert len(result["trades"]) == 1
    assert result["trades"][0]["status"] == "unknown"
    assert result["trades"][0]["missing"]
    assert not result["open_positions"] and not result["recent_closed"]


def test_unverifiable_manage_clock_is_reported(source):
    _birth(source)
    _manage(source)
    _sql(source["learning"], "UPDATE manage_decisions SET available_at=NULL")
    result = _detail(source)
    assert not any(e["kind"] == "manage" for e in result["events"])
    assert any(e["code"] == "decision_clock_missing_or_invalid" for e in result["errors"])


def test_current_stop_is_not_original_stop(source):
    _birth(source)
    _insert(source["runtime"], "shadow_account_positions", position_id=source["pid"], symbol="BTCUSDT",
            side="long", quantity=1, average_entry_price=100)
    _insert(source["runtime"], "execution_order_facts", client_order_id="protect-now", scenario_id=source["candidate"].scenario_id,
            leg_id="leg-1", symbol="BTCUSDT", position_side="long", leverage=5, order_kind="stop_market", stop_price=98)
    _insert(source["runtime"], "effect_outbox", effect_id="effect", approval_id="p-approval", client_order_id="protect-now",
            payload_digest="p-digest", state="done", action="protect", reason="tighten")
    _insert(source["runtime"], "execution_projections", client_order_id="protect-now", requested_quantity=1, status="new",
            cumulative_filled_quantity=0, protected_quantity=1, last_source_sequence=1, execution_event_digests="{}",
            protection_event_digests="{}", active_protection_quantities="{}", retired_protection_ids="[]", close_position=1)
    result = source["reader"].position_journal(source["pid"])
    assert result["current_geometry"]["stop_loss"] == 98
    assert result["original_entry"]["invalidation"]["boundary"] == 95
    assert result["original_entry"]["risk"] is None


def test_future_funding_correction_cannot_rewrite_old_exit_economics(source):
    _birth(source)
    _fill(source, "exit", "protect", 1, 20)
    _sql(source["runtime"], "UPDATE shadow_account_fills SET net_r=999,net_pnl=999 WHERE event_id='exit'")
    _insert(source["runtime"], "shadow_fill_economics_revisions_v1", revision_id="rev", event_id="exit", position_id=source["pid"],
            economics_digest="econ", allocated_funding_quote=1, net_pnl=5, net_r=1, funding_complete=1,
            source_settlement_digest="source", available_at=_t(30).isoformat(), written_at=_t(40).isoformat(),
            visible_at=_t(50).timestamp())
    assert _detail(source, 45)["identity"]["net_pnl"] == 0.5
    assert _detail(source, 55)["identity"]["net_pnl"] == 5


def test_context_limit_is_explicit_and_list_limit_is_bounded(source, monkeypatch):
    _birth(source)
    _manage(source)
    monkeypatch.setattr(projection, "MAX_CONTEXTS", 0)
    event = next(e for e in _detail(source)["events"] if e["kind"] == "manage")
    assert event["context_status"] == "not_loaded"
    assert event["context"] is None
    assert len(source["reader"].trade_journal(limit=1)["trades"]) == 1


@pytest.mark.parametrize("initial,partial,closed_quantity,state", [
    (1,0.7,0.29999999999999993,"closed"), (1,0.7,0.30000000000000004,"closed"),
    (1,0.7,0.299,"open"), (1,0.7,0.31,"unknown"),
    (87.94,44.5506480234959,43.389351976504095,"closed"),
])
def test_close_quantity_follows_effect_store_arithmetic(source, initial, partial, closed_quantity, state):
    _birth(source, quantity=initial)
    _fill(source, "partial", "reduce", partial, 10)
    _fill(source, "last", "reduce", closed_quantity, 20)
    result = _detail(source)
    assert result["position"]["state"] == state
    last = next(e for e in result["events"] if e["event_id"] == "last")
    assert last["full_close"] is (True if state == "closed" else False if state == "open" else None)
    if state == "closed":
        assert result["position"]["open_quantity"] == 0


def test_small_entry_is_open_until_a_reducing_fill(source):
    _birth(source, quantity=5e-13)
    assert _detail(source)["position"]["state"] == "open"


def test_equal_event_times_do_not_reorder_account_fill_application(source):
    _birth(source)
    _fill(source, "a-exit", "reduce", 1, 3)
    result = _detail(source)
    assert result["position"]["state"] == "closed"
    assert next(e for e in result["events"] if e["event_id"] == "a-exit")["full_close"] is True
    assert [e["event_id"] for e in result["events"]] == ["entry-fill", "a-exit"]


def test_partial_protect_quantity_cannot_claim_coherent_position(source):
    _birth(source)
    _fill(source, "partial-protect", "protect", 0.5, 10)
    result = _detail(source)
    assert result["position"]["state"] == "unknown"
    assert any(x["code"] == "fill_quantity_history_inconsistent" for x in result["errors"])


def test_public_frontend_contract_and_entry_vwap(source):
    _birth(source)
    _fill(source, "second-entry-fill", "entry", 3, 4, price=104,
          decision_id=source["intent"].decision_id, intent_digest=source["intent"].payload_digest)
    _manage(source)
    detail = _detail(source)
    expected = {"position_id", "symbol", "side", "state", "strategy_id", "scenario_id", "opened_at", "closed_at",
                "entry_price", "exit_price", "open_quantity", "realized_net_pnl", "entry_reason", "latest_manage_reason",
                "exit_reason", "original_entry_status", "original_entry_source", "original_entry_clock_quality", "event_count"}
    assert expected <= detail["position"].keys()
    assert detail["schema_version"] == 1
    assert detail["position"]["entry_price"] == 103
    assert detail["position"]["entry_reason"] == "reclaim higher low"
    assert detail["position"]["latest_manage_reason"] == "structure_broke"
    assert {"position", "sources", "original_entry", "events", "current_geometry", "retrospective"} <= detail.keys()
    listing = source["reader"].trade_journal(as_of=_t(100))
    assert listing["schema_version"] == 1
    assert {"closed_positions", "closed_limit", "closed_truncated"} <= listing.keys()
    assert expected <= listing["open_positions"][0].keys()
    assert listing["open_positions"][0]["entry_reason"] == "reclaim higher low"
    assert listing["open_positions"][0]["latest_manage_reason"] == "structure_broke"
    _fill(source, "partial-exit", "reduce", 1, 20, price=105)
    _fill(source, "final-exit", "protect", 3, 30, price=101)
    closed = _detail(source)["position"]
    assert closed["state"] == "closed"
    assert closed["exit_price"] == 101
    assert closed["exit_price_basis"] == "final_exit_fill"
    assert closed["realized_net_pnl"] == 1


def test_archive_recorded_after_entry_cannot_be_its_original_capture(source):
    _birth(source, archive=False)
    candidate, intent = source["candidate"], source["intent"]
    _insert(source["runtime"], "entry_evidence", intent_id=intent.intent_id, decision_id=intent.decision_id,
        scenario_id=candidate.scenario_id, scenario_digest=candidate.input_digest,
        intent_payload_digest=intent.payload_digest, candidate_json=serialize_candidate(candidate),
        intent_json=serialize_intent(intent), recorded_at_us=projection._us(_t(20)),
        visible_at_us=projection._us(_t(21)), schema_version=1)
    original = _detail(source)["original_entry"]
    assert original["status"] == "error"
    assert original["clock_quality"] == "unverified"
    assert original["thesis"] is None


@pytest.mark.parametrize("action", ["add", "reduce", "protect"])
def test_non_entry_foreign_order_facts_are_not_selected_position_evidence(source, action):
    _birth(source)
    _fill(source, "foreign", action, 0.5, 20, decision_id="foreign-decision")
    _sql(source["runtime"], "UPDATE execution_order_facts SET scenario_id='other-scenario',symbol='ETHUSDT' "
         "WHERE client_order_id='foreign-order'")
    result = _detail(source)
    event = next(e for e in result["events"] if e["event_id"] == "foreign")
    assert event["decision_id"] is None
    assert event["stop_price"] is None
    assert any("identity" in e["code"] for e in result["errors"])


def test_missing_original_does_not_claim_proven_deletion(source):
    _birth(source, archive=False)
    _sql(source["runtime"], "DELETE FROM intents")
    original = _detail(source)["original_entry"]
    assert original["code"] == "historical_scenario_or_intent_missing"
    assert "정리" not in original["reason"]


def test_delayed_seal_keeps_original_capture_and_discloses_late_visibility(source):
    _birth(source, visible=20)
    assert _detail(source, 10)["original_entry"]["status"] == "error"
    original = _detail(source)["original_entry"]
    assert original["status"] == "complete"
    assert original["clock_quality"] == "sealed"
    assert original["recorded_at_us"] <= projection._us(_t(3)) < original["visible_at_us"]
    assert original["code"] == "entry_evidence_sealed_after_entry_receipt"


def test_add_leg_may_differ_while_birth_identity_remains_bound(source):
    _birth(source)
    _fill(source, "add", "add", 0.2, 20)
    _sql(source["runtime"], "UPDATE execution_order_facts SET leg_id='planned-add-2' WHERE client_order_id='add-order'")
    result = _detail(source)
    assert result["position"]["state"] == "open"
    assert not any(e["code"] == "fill_position_identity_unverified" for e in result["errors"])


@pytest.fixture
def page_source(tmp_path, monkeypatch):
    """DDL-only fixtures: never bootstrap a runtime store or writable constructor."""
    runtime, learning = tmp_path / "page-runtime.sqlite3", tmp_path / "page-learning.sqlite3"
    with sqlite3.connect(runtime) as connection:
        connection.executescript("""
            CREATE TABLE execution_order_facts (
                client_order_id TEXT PRIMARY KEY, scenario_id TEXT, leg_id TEXT,
                symbol TEXT, position_side TEXT, strategy_id TEXT, style TEXT,
                prepared_at TEXT, approved_at TEXT, source_intent_id TEXT);
            CREATE TABLE shadow_account_fills (
                event_id TEXT PRIMARY KEY, client_order_id TEXT, position_id TEXT,
                action TEXT, side TEXT, quantity REAL, price REAL, observed_at TEXT,
                available_at TEXT, visible_at REAL, close_reason TEXT,
                base_net_pnl REAL, base_net_r REAL, net_pnl REAL, net_r REAL);
            CREATE TABLE shadow_fill_economics_revisions_v1 (
                revision_id TEXT PRIMARY KEY, event_id TEXT, available_at TEXT,
                written_at TEXT, visible_at REAL, net_pnl REAL, net_r REAL);
        """)
    with sqlite3.connect(learning) as connection:
        connection.execute("CREATE TABLE manage_decisions (position_id TEXT, observed_at TEXT, "
                           "available_at TEXT, seq INTEGER)")
    def forbidden(*args, **kwargs):
        raise AssertionError("runtime/writable store constructors are forbidden in page reads")
    for store in (SqliteEffectStore, SqliteScenarioStore, SqliteRiskDecisionStore, SqliteDecisionJournal):
        monkeypatch.setattr(store, "__init__", forbidden)
    from dashboard import crypto_reader
    monkeypatch.setattr(crypto_reader, "_v3_runtime_db_path", lambda: runtime)
    monkeypatch.setattr(crypto_reader, "_v3_learning_db_path", lambda: learning)
    return runtime, learning, CryptoReader(tmp_path / "unused.json")


def _page_fill(connection, number, event, action, quantity, at, *, available=None, visible=None):
    scenario = f"scenario:with:colon:{number:04}"
    pid = f"{scenario}:leg:BTCUSDT:long"
    order = f"{number}:{event}"
    available = at if available is None else available
    visible = available.timestamp() if visible is None else visible
    connection.execute("INSERT INTO execution_order_facts VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (order, scenario, "leg", "BTCUSDT", "long", "A1", "swing",
                        _t().isoformat(), _t().isoformat(), None))
    connection.execute("INSERT INTO shadow_account_fills VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (order, order, pid, action, "long" if action in ("entry", "add") else "short",
                        quantity, 100, at.isoformat(), available.isoformat(), visible,
                        "manage:thesis_changed", 0.5, 0.1, 999, 999))
    return pid


def _page_position(connection, number, close_at, *, closed=True):
    pid = _page_fill(connection, number, "birth", "entry", 1, close_at - timedelta(seconds=1))
    if closed:
        _page_fill(connection, number, "exit", "reduce", 1, close_at)
    return pid


def _page_ids(result):
    return [row["position_id"] for row in result["closed_positions"]]


def test_closed_pages_reach_all_history_with_interleaved_open_ties_and_previous(page_source):
    runtime, _, reader = page_source
    expected = []
    with sqlite3.connect(runtime) as connection:
        # More open AND closed positions than the old 100-position ceiling.
        # Reverse insertion deliberately disagrees with the equal-time ID order.
        for number in reversed(range(149)):
            at = _t(10 + number // 4)
            _page_position(connection, number + 1000, at, closed=False)
            if number < 137:
                expected.append((at, _page_position(connection, number, at)))
    expected = [pid for at, pid in sorted(expected, key=lambda r: (-projection._us(r[0]), r[1]))]
    pages, actual = [], []
    for page in range(14):
        result = reader.trade_journal_page(page=page, page_size=10, as_of=_t(1000))
        assert result["available"] and result["scan_complete"] and result["page_complete"]
        assert not result["open_positions"] and not result["errors"] and not result["truncated"]
        assert result["has_previous"] is (page > 0)
        assert result["has_next"] is (page < 13)
        assert result["total_closed"] == (137 if page == 13 else None)
        assert len(result["trades"]) == (7 if page == 13 else 10)
        assert all(row["state"] == "closed" for row in result["trades"])
        assert result["trades"] == result["closed_positions"] == result["recent_closed"]
        pages.append(_page_ids(result))
        actual.extend(_page_ids(result))
    assert actual == expected and len(set(actual)) == 137
    for page in reversed(range(14)):
        assert _page_ids(reader.trade_journal_page(page=page, as_of=_t(1000))) == pages[page]
    beyond = reader.trade_journal_page(page=14, as_of=_t(1000))
    assert _page_ids(beyond) == [] and beyond["has_next"] is False and beyond["total_closed"] == 137
    assert beyond["page_complete"] and beyond["has_previous"]
    assert len(reader.trade_journal(as_of=_t(1000))["trades"]) == 50


@pytest.mark.parametrize("count", [0, 1, 10, 11, 20, 21])
def test_closed_page_exact_borders_and_empty_history(page_source, count):
    runtime, _, reader = page_source
    with sqlite3.connect(runtime) as connection:
        for number in range(count):
            _page_position(connection, number, _t(10 + number))
    for page in range(4):
        result = reader.trade_journal_page(page=page, as_of=_t(100))
        assert len(result["trades"]) == min(10, max(0, count - 10 * page))
        assert result["has_next"] is (count > 10 * (page + 1))
        assert result["total_closed"] == (None if result["has_next"] else count)
        assert result["scan_complete"] and result["page_complete"]


def test_closed_page_snapshot_is_frozen_including_late_receipts_and_economics(page_source):
    runtime, _, reader = page_source
    with sqlite3.connect(runtime) as connection:
        for number in range(25):
            _page_position(connection, number, _t(10 + number))
        _page_position(connection, 99, _t(90), closed=False)
    first = reader.trade_journal_page(as_of=_t(100))
    cut = datetime.fromisoformat(first["as_of"])
    second = reader.trade_journal_page(page=1, as_of=cut)
    with sqlite3.connect(runtime) as connection:
        _page_position(connection, 100, _t(102))
        # Old observed event, but received and sealed one microsecond AFTER cut.
        _page_fill(connection, 99, "late-exit", "reduce", 1, _t(90),
                   available=cut + timedelta(microseconds=1))
        connection.execute("INSERT INTO shadow_fill_economics_revisions_v1 VALUES (?,?,?,?,?,?,?)",
                           ("late-revision", "24:exit", _t(90).isoformat(), cut.isoformat(),
                            (cut + timedelta(microseconds=1)).timestamp(), 77, 1))
    assert reader.trade_journal_page(as_of=cut) == first
    assert reader.trade_journal_page(page=1, as_of=cut.astimezone(timezone(timedelta(hours=9)))) == second
    fresh = reader.trade_journal_page(as_of=_t(103))
    assert _page_ids(fresh) != _page_ids(first)
    assert fresh["trades"][2]["realized_net_pnl"] == 77


def test_closed_page_future_fills_do_not_consume_historical_fill_bound(page_source, monkeypatch):
    runtime, _, reader = page_source
    with sqlite3.connect(runtime) as connection:
        _page_position(connection, 0, _t(10))
        for number in range(4):
            _page_fill(connection, 0, f"future-{number}", "add", 1, _t(101 + number))
    monkeypatch.setattr(projection, "MAX_FILLS", 2)
    result = reader.trade_journal_page(as_of=_t(100))
    assert result["scan_complete"] and result["total_closed"] == 1 and len(result["trades"]) == 1


def test_closed_page_future_observation_with_past_receipt_is_invalid_not_invisible(page_source):
    runtime, _, reader = page_source
    with sqlite3.connect(runtime) as connection:
        _page_fill(connection, 0, "birth", "entry", 1, _t(1))
        _page_fill(connection, 0, "broken-add", "add", 1, _t(100) + timedelta(microseconds=1),
                   available=_t(99))
        _page_fill(connection, 0, "exit", "reduce", 1, _t(3))
    result = reader.trade_journal_page(as_of=_t(100))
    assert result["trades"] == [] and not result["scan_complete"]
    assert result["has_next"] is None and result["total_closed"] is None
    assert any(e["code"] == "fill_unsealed_or_invalid_clock" for e in result["missing"])


def test_closed_page_budget_is_checked_inside_fill_decoding(page_source, monkeypatch):
    runtime, _, reader = page_source
    with sqlite3.connect(runtime) as connection:
        _page_fill(connection, 0, "birth", "entry", 1, _t(1))
        for number in range(38):
            _page_fill(connection, 0, f"add-{number}", "add", 1, _t(2 + number))
        _page_fill(connection, 0, "exit", "reduce", 39, _t(90))
    now, calls = [0.0], []
    monkeypatch.setattr(projection.time, "monotonic", lambda: now[0])
    facts = projection._facts
    def slow_facts(*args):
        calls.append(args[1]["event_id"])
        now[0] += 0.75
        return facts(*args)
    monkeypatch.setattr(projection, "_facts", slow_facts)
    result = reader.trade_journal_page(as_of=_t(100))
    assert len(calls) == 3
    assert result["code"] == "journal_scan_incomplete" and result["trades"] == []


@pytest.mark.parametrize("initial,partial,final,expected", [
    (1, 0.7, 0.29999999999999993, "closed"),
    (87.94, 44.5506480234959, 43.389351976504095, "closed"),
    (1, 0.7, 0.299, "open"), (1, 0.7, 0.31, "unknown"),
])
def test_closed_pages_reuse_terminal_float_arithmetic(page_source, initial, partial, final, expected):
    runtime, _, reader = page_source
    with sqlite3.connect(runtime) as connection:
        _page_fill(connection, 0, "birth", "entry", initial, _t(1))
        _page_fill(connection, 0, "partial", "reduce", partial, _t(2))
        _page_fill(connection, 0, "final", "reduce", final, _t(3))
    result = reader.trade_journal_page(as_of=_t(100))
    assert len(result["trades"]) == (1 if expected == "closed" else 0)
    assert result["scan_complete"] is (expected != "unknown")
    if expected == "unknown":
        assert result["has_next"] is None and result["total_closed"] is None
        assert any(e["code"] == "fill_quantity_history_inconsistent" for e in result["errors"])


@pytest.mark.parametrize("kwargs", [
    {"page": -1}, {"page": True}, {"page": 1.0}, {"page": "1"}, {"page": 2**63},
    {"page_size": 0}, {"page_size": -1}, {"page_size": 101}, {"page_size": True},
    {"page_size": "10"}, {"page_size": 1.5}, {"as_of": "invalid"},
    {"as_of": datetime(2026, 8, 1)}, {"as_of": datetime(9999, 1, 1, tzinfo=timezone.utc)},
])
def test_closed_page_invalid_bounds_and_snapshots_raise_before_connect(page_source, monkeypatch, kwargs):
    _, _, reader = page_source
    def no_connect(*args, **kw):
        raise AssertionError("invalid request reached SQLite")
    monkeypatch.setattr(sqlite3, "connect", no_connect)
    with pytest.raises(ValueError):
        reader.trade_journal_page(**{"as_of": _t(100), **kwargs})


def test_closed_page_requires_snapshot_after_first_and_returns_aware_first_snapshot(page_source):
    _, _, reader = page_source
    with pytest.raises(ValueError, match="as_of is required"):
        reader.trade_journal_page(page=1)
    cut = datetime.fromisoformat(reader.trade_journal_page()["as_of"])
    assert cut.tzinfo == timezone.utc


@pytest.mark.parametrize("fault", ["identity", "clock", "fills"])
def test_closed_page_unverified_history_is_explicit_not_fake_last_page(page_source, monkeypatch, fault):
    runtime, _, reader = page_source
    with sqlite3.connect(runtime) as connection:
        _page_position(connection, 0, _t(10))
        if fault == "identity":
            connection.execute("UPDATE execution_order_facts SET scenario_id='foreign' WHERE client_order_id='0:exit'")
        elif fault == "clock":
            connection.execute("UPDATE shadow_account_fills SET visible_at=NULL WHERE event_id='0:exit'")
        else:
            monkeypatch.setattr(projection, "MAX_FILLS", 1)
    result = reader.trade_journal_page(as_of=_t(100))
    assert result["code"] == "journal_scan_incomplete" and result["truncated"]
    assert result["has_next"] is None and result["total_closed"] is None
    assert not result["scan_complete"] and not result["page_complete"] and not result["trades"]
    assert result["missing"] or result["errors"]


def test_closed_page_sql_budget_interrupts_sort_without_claiming_empty(page_source, monkeypatch):
    runtime, _, reader = page_source
    with sqlite3.connect(runtime) as connection:
        for number in range(400):
            _page_position(connection, number, _t(10 + number))
    monkeypatch.setattr(projection, "_PAGE_SQL_STEPS", 10000)
    result = reader.trade_journal_page(as_of=_t(1000))
    assert result["code"] == "journal_scan_incomplete" and result["truncated"]
    assert not result["scan_complete"] and result["has_next"] is None and result["total_closed"] is None
    assert result["errors"] and result["trades"] == []


def test_closed_page_wall_budget_covers_python_and_returns_only_proven_prefix(page_source, monkeypatch):
    runtime, _, reader = page_source
    with sqlite3.connect(runtime) as connection:
        for number in range(5):
            _page_position(connection, number, _t(10 + number))
    now = [0.0]
    monkeypatch.setattr(projection.time, "monotonic", lambda: now[0])
    original = projection._identity
    def expire_after_second(*args):
        result = original(*args)
        if ":0003:" in result["position_id"]:
            now[0] = projection._QUERY_SECONDS + 1
        return result
    monkeypatch.setattr(projection, "_identity", expire_after_second)
    result = reader.trade_journal_page(as_of=_t(100))
    assert len(result["trades"]) == 1 and ":0004:" in result["trades"][0]["position_id"]
    assert not result["page_complete"] and not result["scan_complete"]
    assert result["has_next"] is None and result["total_closed"] is None
    assert result["code"] == "journal_scan_incomplete"


def test_closed_page_full_rows_do_not_prove_next_when_following_history_is_invalid(page_source):
    runtime, _, reader = page_source
    with sqlite3.connect(runtime) as connection:
        for number in range(11):
            _page_position(connection, number, _t(10 + number))
        connection.execute("UPDATE shadow_account_fills SET visible_at=NULL WHERE event_id='0:exit'")
    result = reader.trade_journal_page(as_of=_t(100))
    assert len(result["trades"]) == 10 and result["page_complete"]
    assert not result["scan_complete"] and result["has_next"] is None
    assert result["total_closed"] is None and result["code"] == "journal_scan_incomplete"


def test_closed_page_learning_read_shares_request_wall_budget(page_source, monkeypatch):
    runtime, _, reader = page_source
    with sqlite3.connect(runtime) as connection:
        _page_position(connection, 0, _t(10))
    now, seen = [0.0], []
    connect = sqlite3.connect
    monkeypatch.setattr(projection.time, "monotonic", lambda: now[0])
    def slow_learning_read(*args, **kwargs):
        connection = connect(*args, **kwargs)
        def tick(sql):
            if "FROM manage_decisions" in sql:
                seen.append(sql)
                now[0] = projection._QUERY_SECONDS + 1
        connection.set_trace_callback(tick)
        return connection
    monkeypatch.setattr(sqlite3, "connect", slow_learning_read)
    result = reader.trade_journal_page(as_of=_t(100))
    assert seen and not result["scan_complete"] and result["has_next"] is None
    assert result["code"] == "journal_scan_incomplete" and result["trades"] == []


def test_closed_page_is_read_only_and_missing_database_is_not_created(page_source, tmp_path, monkeypatch):
    runtime, learning, reader = page_source
    with sqlite3.connect(runtime) as connection:
        _page_position(connection, 0, _t(10))
    before = {p: (p.stat().st_mtime_ns, p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
              for p in (runtime, learning)}
    connect = sqlite3.connect
    reads = []
    def read_only(path, *args, **kwargs):
        assert kwargs.get("uri") and str(path).endswith("?mode=ro")
        reads.append(path)
        return connect(path, *args, **kwargs)
    monkeypatch.setattr(sqlite3, "connect", read_only)
    result = reader.trade_journal_page(as_of=_t(100))
    assert result["scan_complete"] and len(result["trades"]) == 1 and len(reads) == 2
    assert before == {p: (p.stat().st_mtime_ns, p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
                      for p in (runtime, learning)}
    absent = tmp_path / "must-not-be-created.sqlite3"
    result = projection.trade_journal_page(absent, as_of=_t(100))
    assert not result["available"] and not absent.exists() and result["errors"]
    assert result["has_next"] is None and result["total_closed"] is None
