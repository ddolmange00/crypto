from datetime import timedelta
import hashlib
import json
from dataclasses import replace

from scripts.ops import desk_data
from auto_trade.storage.observation_snapshots import SqliteObservationSnapshotStore
from auto_trade.storage.scenario_store import SqliteScenarioStore
from auto_trade.setup.materializer import build_hypothesis_set
from tests.auto_trade.setup.test_hypothesis_set import market, opinions, NOW


def test_read_model_shares_saved_state_and_hypotheses_cutoff_without_mutation(tmp_path, monkeypatch):
    observation_path = tmp_path / "obs.db"
    scenario_path = tmp_path / "runtime.db"
    monkeypatch.setattr(desk_data, "_SNAPSHOT_DB", observation_path)
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", scenario_path)
    def forbidden(*args, **kwargs):
        raise AssertionError("a decision journal read must not fetch market data")
    monkeypatch.setattr(desk_data, "_get_json", forbidden)
    obs = SqliteObservationSnapshotStore(observation_path, knowledge_clock=lambda: NOW+timedelta(seconds=2))
    scenarios = SqliteScenarioStore(scenario_path, knowledge_clock=lambda: NOW+timedelta(seconds=2))
    state = market()
    hypotheses = build_hypothesis_set(state, opinions(), previous=(), decision_at=NOW)
    obs.record_market_evidence(state)
    scenarios.record_hypotheses("BTCUSDT", hypotheses, as_of=NOW)
    obs.close()
    scenarios.close()
    before = [hashlib.sha256(path.read_bytes()).hexdigest() for path in (observation_path,scenario_path)]
    hidden = desk_data.market_decision_read_model("BTCUSDT", as_of=NOW)
    assert hidden["market_state"] is None and not hidden["hypotheses"]
    shown = desk_data.market_decision_read_model("BTCUSDT", as_of=NOW+timedelta(seconds=2))
    assert shown["state_digest"] == state.digest
    assert all(item["context_matches_current"] for item in shown["hypotheses"])
    assert shown["probability"] is None
    assert shown["status"] == "current"
    assert len(shown["timeline"]) == 1+len(hypotheses)
    expired = desk_data.market_decision_read_model("BTCUSDT", as_of=NOW+timedelta(minutes=6))
    assert expired["status"] == "stale"
    assert all(item["expired_at_query"] for item in expired["hypotheses"])
    assert not any(item["reason"] == "scenario_expired" for item in expired["timeline"])
    assert before == [hashlib.sha256(path.read_bytes()).hexdigest() for path in (observation_path,scenario_path)]


def test_missing_journals_are_not_created_by_read(tmp_path, monkeypatch):
    monkeypatch.setattr(desk_data, "_SNAPSHOT_DB", tmp_path/"missing_obs.db")
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", tmp_path/"missing_runtime.db")
    result = desk_data.market_decision_read_model("BTCUSDT", as_of=NOW)
    assert result["status"] == "missing" and result["market_state"] is None
    assert len(result["failures"]) == 2
    assert not list(tmp_path.iterdir())


def test_source_projection_preserves_explicit_zero_unknown_revision_and_readonly_cutoff(tmp_path, monkeypatch):
    from auto_trade.storage.source_availability import SourceAvailabilityStore
    from tests.auto_trade.storage.test_source_availability import fact, append, NOW as SOURCE_NOW
    path = tmp_path / "source.db"
    monkeypatch.setattr(desk_data, "_SOURCE_AVAILABILITY_DB", path)
    missing = desk_data.source_evidence_read_model("BTCUSDT", as_of=SOURCE_NOW)
    assert missing["available"] is False and not path.exists()
    store = SourceAvailabilityStore(path, clock=lambda: SOURCE_NOW+timedelta(seconds=2))
    append(store, value=0)
    store.close()
    before = path.read_bytes()
    assert desk_data.source_evidence_read_model("BTCUSDT", as_of=SOURCE_NOW)["series"] == []
    shown = desk_data.source_evidence_read_model("BTCUSDT", as_of=SOURCE_NOW+timedelta(seconds=2))
    row, = shown["series"]
    assert row["recorded_value"] == row["decision_value"] == row["history"][0]["actual"] == 0
    assert row["identity"]["unit"] == "BTC"
    stale = desk_data.source_evidence_read_model("BTCUSDT", as_of=SOURCE_NOW+timedelta(hours=2))["series"][0]
    assert stale["recorded_value"] == 0 and stale["decision_value"] is None and stale["status"] == "stale"
    json.dumps(shown, allow_nan=False)
    assert before == path.read_bytes()
    store = SourceAvailabilityStore(path, clock=lambda: SOURCE_NOW+timedelta(seconds=3))
    append(store, replace(fact(), revision_id="ambiguous", receipt_id="ambiguous"), value=1)
    store.close()
    unknown = desk_data.source_evidence_read_model("BTCUSDT", as_of=SOURCE_NOW+timedelta(seconds=3))["series"][0]
    assert unknown["status"] == "unknown" and unknown["decision_value"] is None
    assert unknown["metadata"] is None and unknown["history"][0]["actual"] is None


def test_campaign_read_model_uses_physical_cutoff_and_never_initializes_missing_db(tmp_path, monkeypatch):
    from auto_trade.storage.effect_store import SqliteEffectStore
    from tests.auto_trade.storage.test_trade_campaign_ledger import _spec, _ACCOUNTING_COST
    from tests.auto_trade.execution.test_models_approval import _order, NOW as ORDER_NOW
    path = tmp_path / "runtime.db"
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", path)
    assert not desk_data.trade_campaign_read_model(as_of=ORDER_NOW)["available"]
    assert not path.exists()
    store = SqliteEffectStore(path, knowledge_clock=lambda: ORDER_NOW+timedelta(seconds=2))
    order, decision = _order()
    store.prepare(order, decision.reservation, campaign_spec=_spec(order, decision.reservation), **_ACCOUNTING_COST)
    store.close()
    before = path.read_bytes()
    assert desk_data.trade_campaign_read_model(as_of=ORDER_NOW)["campaigns"] == []
    shown = desk_data.trade_campaign_read_model(as_of=ORDER_NOW+timedelta(seconds=2))
    assert shown["available"] and len(shown["campaigns"]) == 1
    assert shown["campaigns"][0]["layers"][0]["open_qty"] == 0
    assert before == path.read_bytes()


def test_campaign_and_exposure_ladder_share_readonly_snapshot(tmp_path, monkeypatch):
    import sqlite3
    from tests.auto_trade.storage.test_exposure_targets import runtime, publish
    from tests.auto_trade.execution.test_models_approval import NOW as ORDER_NOW

    path, effect, portfolio, targets_store = runtime(tmp_path)
    targets, _ = publish(targets_store, portfolio)
    monkeypatch.setattr(desk_data, "_RUNTIME_DB", path)
    with sqlite3.connect(path) as connection:
        before = tuple(connection.iterdump())
    result = desk_data.trade_campaign_read_model(as_of=ORDER_NOW)
    assert result["available"] and len(result["campaigns"]) == 2
    exposure = result["exposure_targets"]
    symbol, = exposure["symbols"]
    assert symbol["gross_notional_usdt"] == symbol["net_notional_usdt"] == 100.0
    assert symbol["target_short_notional_usdt"] == 0.0
    assert sum(t["target_notional_usdt"] for t in exposure["parents"]) == 100.0
    assert {t["parent_position_id"] for t in exposure["parents"]} == {"parent-a", "parent-b"}
    assert {t["binding_digest"] for t in exposure["parents"]} == {targets.symbols[0].binding_digest}
    assert len(result["exposure_basis"]["positions"]) == 2
    assert desk_data.trade_campaign_read_model(as_of=ORDER_NOW-timedelta(microseconds=1))["exposure_targets"] is None
    json.dumps(result, allow_nan=False)
    with sqlite3.connect(path) as connection:
        assert tuple(connection.iterdump()) == before
    effect.close()
