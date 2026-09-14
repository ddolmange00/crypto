"""Temp SQL fixtures copied from the producer schema; no runtime/store startup."""
from __future__ import annotations

import ast
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dashboard import rejected_journal as projection

BASE = datetime(2026, 8, 9, 1, tzinfo=timezone.utc)
PRODUCERS = Path(__file__).resolve().parents[1] / "00_auto_trade/src/auto_trade/research/learn"


def _time(seconds=0):
    return BASE + timedelta(seconds=seconds)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _sql(path, sql, values=()):
    with sqlite3.connect(path) as db:
        return db.execute(sql, values).fetchall()


def _schema(path, filename, table):
    # Read the actual producer's SQL literal. Only its CREATE TABLE is executed,
    # exclusively against tmp_path; never import an engine or call a constructor.
    tree = ast.parse((PRODUCERS / filename).read_text(encoding="utf-8"))
    marker = "CREATE TABLE IF NOT EXISTS " + table + " ("
    literal = next(node.value for node in ast.walk(tree)
                   if isinstance(node, ast.Constant) and isinstance(node.value, str) and marker in node.value)
    start = literal.index(marker)
    table_sql = literal[start:].split(";", 1)[0]
    _sql(path, table_sql)


@pytest.fixture
def source(tmp_path):
    risk, learning = tmp_path / "risk #한.sqlite3", tmp_path / "learning #한.sqlite3"
    _schema(risk, "risk_decisions.py", "risk_decisions")
    _schema(learning, "counterfactual.py", "counterfactual_outcomes_v1")
    return dict(risk=risk, learning=learning)


def _root(source, seconds=0, **changes):
    payload = dict(lane="entry", verdict="deny", symbol="BTCUSDT", side="long", strategy_id="A1",
                   regime="range", style="swing", intent_id=f"intent:{seconds}", decision_id=f"decision:{seconds}",
                   scenario_id="scenario:with:colons", evaluated_at=_time(seconds).timestamp(),
                   available_at=_time(seconds + 1).timestamp(), reasons=["risk_capacity_exhausted"],
                   intent_payload_digest="intent-digest", position_id=None, leg_id="leg1", planned_add_leg_id=None,
                   approval_id=None, reservation_id=None, arming_state="armed", policy_version="risk-v3",
                   sizing_outcome="risk_capacity_exhausted", sizing_candidates={"heat": 0.0}, bindings=["heat"],
                   quantity=None, notional=None, risk_cash=None, leverage=None, initial_margin=None)
    payload.update(changes)
    digest = _digest(payload)
    row = dict(payload)
    for name in ("reasons", "sizing_candidates", "bindings"):
        row[name + "_json"] = _json(row.pop(name))
    row["row_digest"] = digest
    _sql(source["risk"], f"INSERT INTO risk_decisions ({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
         tuple(row.values()))
    return {**payload, "row_digest": digest}


def _outcome(source, root, **changes):
    payload = dict(root_kind="risk", root_id=root["row_digest"], root_digest=root["row_digest"],
                   candidate_id="rejected-entry", policy_version="counterfactual-policy-v1", horizon_seconds=60,
                   model_version="counterfactual-v1", config_digest="c" * 64, status="evaluable", reason="horizon_complete",
                   actual_fill_event_ids=[], actual_fill_digest=_digest([]), market_source_ids=["mark:root", "mark:horizon"],
                   market_source_digest=_digest(sorted(["mark:root", "mark:horizon"])),
                   evaluated_at=_time(60).isoformat(), available_at=_time(61).isoformat(), written_at=_time(62).isoformat(),
                   horizon_kind="fixed_seconds", economics_basis="full_trade", code_digest="e" * 64,
                   gross_pnl_quote=12.0, fee_quote=1.0, funding_quote=-0.5, slippage_quote=0.25,
                   net_pnl_quote=10.25, net_r=0.1025, supersedes_id=None, schema_version=1)
    payload.update(changes)
    payload["actual_fill_event_ids"].sort()
    payload["market_source_ids"].sort()
    # Identity keys taken from CounterfactualOutcomeV1.counterfactual_id.
    identity_keys = ("schema_version", "root_kind", "root_id", "root_digest", "candidate_id", "policy_version",
                     "horizon_seconds", "horizon_kind", "economics_basis", "model_version", "config_digest",
                     "actual_fill_digest", "market_source_digest")
    identity = _digest({key: payload[key] for key in identity_keys})
    semantic = _digest({key: value for key, value in payload.items() if key not in ("evaluated_at", "available_at", "written_at")})
    _sql(source["learning"], "INSERT INTO counterfactual_outcomes_v1 VALUES (?,?,?,?,?,?)",
         (identity, payload["root_id"], payload["available_at"], payload["written_at"], _json(payload), semantic))
    return identity, payload


def _read(source, **kwargs):
    return projection.rejected_journal(learning_path=source["learning"], risk_path=source["risk"],
                                       **{"as_of": _time(120), **kwargs})


def test_full_contract_quotes_costs_provenance_and_no_birth_inference(source):
    root = _root(source)
    identity, payload = _outcome(source, root)
    result = _read(source)
    assert result["available"] and result["count"] == 1 and result["errors"] == []
    row = result["rows"][0]
    assert row["status"] == "evaluable" and row["root_id"] == root["row_digest"]
    assert row["reasons"] == ["risk_capacity_exhausted"] and row["scenario_id"] == "scenario:with:colons"
    assert row["position_id"] is None and "entry_price" not in row
    outcome = row["outcomes"][0]
    assert all(outcome[key] == value for key, value in payload.items())
    assert outcome["counterfactual_id"] == identity
    assert outcome["measurement_kind"] == "counterfactual_model"
    assert outcome["source_observations_revalidated"] is False
    assert outcome["net_r"] == 0.1025 and outcome["funding_quote"] == -0.5


def test_latest_roots_include_no_outcome_and_no_inputs_exclude_allowed(source):
    _root(source, 0)
    _root(source, 2, verdict="no_inputs", reasons=["book_missing"], sizing_candidates={}, bindings=[])
    _root(source, 4, verdict="allowed", reasons=[], approval_id="approval", quantity=1.0)
    result = _read(source, limit=1)
    assert result["count"] == 1 and result["truncated"]
    row = result["rows"][0]
    assert row["intent_id"] == "intent:2" and row["verdict"] == "no_inputs"
    assert row["status"] == "unmeasured" and row["outcomes"] == []


def test_economics_bases_and_immediate_cost_horizon_are_not_combined(source):
    root = _root(source, lane="add", position_id="already-existing-position")
    _outcome(source, root)
    _outcome(source, root, candidate_id="incremental", economics_basis="post_root_incremental",
             horizon_kind="immediate_root_book", horizon_seconds=0,
             reason="exact_public_book_immediate_execution_cost")
    row = _read(source)["rows"][0]
    assert {x["economics_basis"] for x in row["outcomes"]} == {"full_trade", "post_root_incremental"}
    assert {x["horizon_seconds"] for x in row["outcomes"]} == {0, 60}
    assert "net_r" not in row


def test_unmeasured_economics_are_null_not_zero(source):
    root = _root(source)
    _, payload = _outcome(source, root, status="unevaluable", reason="market_gap",
                         **dict.fromkeys(projection._ECONOMICS))
    row = _read(source)["rows"][0]
    assert row["status"] == "unevaluable" and row["reason"] == "market_gap"
    assert all(row["outcomes"][0][name] is None for name in projection._ECONOMICS)


def test_both_durable_clocks_and_timezone_offsets_are_respected(source):
    root = _root(source)
    kst = timezone(timedelta(hours=9))
    _outcome(source, root, evaluated_at=_time(60).astimezone(kst).isoformat(),
             available_at=_time(61).astimezone(kst).isoformat(), written_at=_time(62).astimezone(kst).isoformat())
    assert _read(source, as_of=_time(61))["rows"][0]["outcomes"] == []
    result = _read(source, as_of=_time(62))
    assert result["rows"][0]["outcomes"][0]["written_at"] == _time(62).isoformat()
    assert _read(source, as_of=_time(0))["rows"] == []


@pytest.mark.parametrize("changes,reason", [
    ({"root_digest": "other-root"}, "outcome_root_identity_mismatch"),
    ({"root_kind": "manage"}, "outcome_root_identity_mismatch"),
    ({"actual_fill_digest": "bad"}, "outcome_source_digest_mismatch"),
    ({"market_source_digest": "bad"}, "outcome_source_digest_mismatch"),
    ({"fee_quote": None}, "incomplete_outcome_economics_or_market_sources"),
    ({"market_source_ids": [], "market_source_digest": _digest([])}, "incomplete_outcome_economics_or_market_sources"),
    ({"status": "unevaluable", "reason": "missing"}, "unevaluable_with_economics"),
    ({"evaluated_at": _time(0).isoformat()}, "invalid_outcome_clocks"),
    ({"evaluated_at": _time(59).isoformat()}, "outcome_before_horizon"),
    ({"evaluated_at": "2026-08-09T01:01:00"}, "invalid_or_naive_clock"),
    ({"economics_basis": "invented"}, "unsupported_economics_basis"),
])
def test_corrupt_outcome_never_becomes_economics(source, changes, reason):
    root = _root(source)
    _outcome(source, root, **changes)
    result = _read(source)
    assert result["rows"][0]["outcomes"] == []
    assert result["rows"][0]["status"] == "invalid"
    assert result["errors"][0]["reason"] == reason


@pytest.mark.parametrize("column,value,reason", [
    ("semantic_digest", "tampered", "outcome_semantic_digest_mismatch"),
    ("counterfactual_id", "tampered", "counterfactual_id_mismatch"),
    ("available_at", _time(60).isoformat(), "outcome_index_clock_mismatch"),
    ("payload_json", "{", "Expecting property name"),
])
def test_storage_indexes_digest_and_json_are_verified(source, column, value, reason):
    root = _root(source)
    _outcome(source, root)
    _sql(source["learning"], f"UPDATE counterfactual_outcomes_v1 SET {column}=?", (value,))
    result = _read(source)
    assert result["rows"][0]["outcomes"] == []
    assert reason in result["errors"][0]["reason"]


@pytest.mark.parametrize("changes", [{"reasons": []}, {"quantity": 1.0}, {"approval_id": "bad"},
                                      {"available_at": _time(-1).timestamp()}])
def test_root_denied_semantics_are_validated_even_with_matching_digest(source, changes):
    root = _root(source, **changes)
    _outcome(source, root)
    result = _read(source)
    assert result["rows"] == [] and result["errors"]


def test_tampered_root_and_orphan_outcomes_cannot_supply_birth(source):
    root = _root(source)
    _outcome(source, root)
    _sql(source["risk"], "UPDATE risk_decisions SET symbol='ETHUSDT'")
    result = _read(source)
    assert result["rows"] == [] and result["errors"][0]["reason"] == "risk_digest_mismatch"
    _sql(source["risk"], "DELETE FROM risk_decisions")
    assert _read(source)["rows"] == []


def test_geometry_is_in_digest_only_when_present(source):
    _root(source)
    _root(source, 2, geometry_json='{"entry_price":100,"stop_price":95}')
    result = _read(source)
    assert result["count"] == 2 and not result["errors"]
    _sql(source["risk"], "UPDATE risk_decisions SET geometry_json='{}' WHERE geometry_json IS NOT NULL")
    assert _read(source)["count"] == 1


def test_absence_bad_database_schema_and_zero_fallback(source, tmp_path):
    absent = tmp_path / "missing.sqlite3"
    result = projection.rejected_journal(learning_path=absent, risk_path=absent, as_of=_time())
    assert result["available"] is False and result["rows"] == [] and not absent.exists()
    _root(source)
    _sql(source["learning"], "DROP TABLE counterfactual_outcomes_v1")
    result = _read(source)
    assert result["rows"][0]["reason"] == "counterfactual_source_unavailable"
    assert result["sources"]["counterfactual_outcomes_v1"]["reason"] == "table_missing"
    source["learning"].write_bytes(b"not a sqlite file")
    result = _read(source)
    assert result["rows"][0]["status"] == "unmeasured" and result["errors"]
    assert "net_r" not in result["rows"][0]


def test_outcome_and_root_scan_are_bounded(source, monkeypatch):
    root = _root(source)
    for i in range(4):
        _outcome(source, root, candidate_id=f"alternative-{i}")
    monkeypatch.setattr(projection, "MAX_OUTCOMES", 2)
    result = _read(source)
    assert result["truncated"] and len(result["rows"][0]["outcomes"]) == 2
    assert result["sources"]["counterfactual_outcomes_v1"]["scanned"] == 2


def test_other_roots_outside_outcome_cap_are_incomplete_not_absent(source, monkeypatch):
    older, newer = _root(source, -2), _root(source, 0)
    _outcome(source, older)
    for candidate in ("one", "two"):
        _outcome(source, newer, candidate_id=candidate, evaluated_at=_time(70).isoformat(),
                 available_at=_time(71).isoformat(), written_at=_time(72).isoformat())
    monkeypatch.setattr(projection, "MAX_OUTCOMES", 2)
    result = _read(source)
    by_root = {row["root_id"]: row for row in result["rows"]}
    assert by_root[older["row_digest"]]["reason"] == "counterfactual_scan_incomplete"
    assert all(row["outcomes_complete"] is False for row in result["rows"])


def test_corrupt_newer_root_does_not_hide_valid_root_and_scan_cap_is_honest(source, monkeypatch):
    _root(source, 0)
    _root(source, 1)
    _root(source, 2, reasons=[])
    assert _read(source, limit=1)["rows"][0]["intent_id"] == "intent:1"
    monkeypatch.setattr(projection, "MAX_ROOT_SCAN", 1)
    result = _read(source)
    assert result["rows"] == [] and result["truncated"]
    assert {"source": "risk_decisions", "reason": "scan_limit_exceeded"} in result["missing"]


def test_budget_failure_is_explicit_and_schema_checked_without_roots(source, monkeypatch):
    _sql(source["learning"], "DROP TABLE counterfactual_outcomes_v1")
    _sql(source["learning"], "CREATE TABLE counterfactual_outcomes_v1 (root_id TEXT)")
    result = _read(source)
    assert result["sources"]["counterfactual_outcomes_v1"]["reason"] == "database_unreadable_or_schema_invalid"
    monkeypatch.setattr(projection, "_QUERY_SECONDS", -1)
    _root(source)
    result = _read(source)
    assert result["truncated"] and result["sources"]["risk_decisions"]["reason"] == "query_budget_exceeded"


def test_oversized_payload_is_not_exposed(source, monkeypatch):
    root = _root(source)
    _outcome(source, root, reason="x" * 10000)
    monkeypatch.setattr(projection, "MAX_PAYLOAD_BYTES", 5000)
    result = _read(source)
    assert result["rows"][0]["outcomes"] == []
    assert result["errors"]


def test_read_only_snapshot_and_optional_runtime_is_never_opened(source, monkeypatch, tmp_path):
    root = _root(source)
    _outcome(source, root)
    before = {key: (path.read_bytes(), path.stat().st_mtime_ns) for key, path in source.items()}
    real_connect = sqlite3.connect
    queries = []
    def connect(database, **kwargs):
        assert database.endswith("?mode=ro") and kwargs["uri"] is True
        connection = real_connect(database, **kwargs)
        connection.set_trace_callback(queries.append)
        return connection
    monkeypatch.setattr(projection.sqlite3, "connect", connect)
    runtime = tmp_path / "do-not-open.sqlite3"
    result = projection.rejected_journal(runtime, source["learning"], source["risk"], as_of=_time(120))
    assert result["count"] == 1 and not runtime.exists()
    assert sum(q == "BEGIN" for q in queries) == 2
    assert all(not any(word in q.upper() for word in ("CREATE ", "INSERT ", "UPDATE ", "DELETE ", "ALTER ")) for q in queries)
    assert before == {key: (path.read_bytes(), path.stat().st_mtime_ns) for key, path in source.items()}
    tree = ast.parse(Path(projection.__file__).read_text(encoding="utf-8"))
    assert not any(isinstance(node, ast.ImportFrom) and (node.module or "").startswith("auto_trade")
                   for node in ast.walk(tree))


@pytest.mark.parametrize("kwargs", [{"as_of": datetime(2026, 1, 1)}, {"limit": 0}, {"limit": True}, {"limit": "50"}])
def test_invalid_public_arguments_fail_before_opening(kwargs):
    with pytest.raises(ValueError):
        projection.rejected_journal(**kwargs)
