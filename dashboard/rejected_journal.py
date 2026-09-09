"""Bounded RO projection of refused risk roots and stored counterfactual outcomes.

Wire contract: ``rows`` contains latest verified deny/no_inputs risk evaluations,
including roots without outcomes. Each row has ``status``, ``reason``, and all
visible ``outcomes`` in the bounded read. Economics are producer quotes, never
recalculated, aggregated across bases, or inferred from current runtime state.
Pass crypto_reader._v3_learning_db_path() and _v3_risk_decisions_db_path()
explicitly. runtime_path is an optional sibling-path anchor and is never opened.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

MAX_ROOTS = 100
MAX_ROOT_SCAN = 1000
MAX_OUTCOMES = 2000
MAX_PAYLOAD_BYTES = 262144
_QUERY_SECONDS = 2.0
_ECONOMICS = ("gross_pnl_quote", "fee_quote", "funding_quote", "slippage_quote",
              "net_pnl_quote", "net_r")
_CLOCKS = ("evaluated_at", "available_at", "written_at")
_IDENTITY = ("schema_version", "root_kind", "root_id", "root_digest", "candidate_id",
             "policy_version", "horizon_seconds", "horizon_kind", "economics_basis",
             "model_version", "config_digest", "actual_fill_digest", "market_source_digest")
_RISK_TEXT = ("symbol", "strategy_id", "regime", "style", "intent_id", "decision_id", "scenario_id")
_RISK_OPTIONAL = ("intent_payload_digest", "position_id", "leg_id", "planned_add_leg_id",
                  "approval_id", "reservation_id", "arming_state", "policy_version", "sizing_outcome")
_RISK_NUMBERS = ("quantity", "notional", "risk_cash", "leverage", "initial_margin")


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def _json(value):
    if not isinstance(value, str) or len(value.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise ValueError("invalid_or_oversized_payload")
    def pairs(items):
        result = {}
        for key, item in items:
            if key in result:
                raise ValueError("duplicate_json_key")
            result[key] = item
        return result
    def bad_constant(_):
        raise ValueError("nonfinite_json")
    return json.loads(value, object_pairs_hook=pairs, parse_constant=bad_constant)


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("invalid_text")
    return value.strip()


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("invalid_number")
    return float(value)


def _instant(value):
    try:
        if type(value) in (int, float):
            return datetime.fromtimestamp(_number(value), timezone.utc)
        result = datetime.fromisoformat(value)
        if result.tzinfo is not None and result.utcoffset() is not None:
            return result.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    raise ValueError("invalid_or_naive_clock")


def _clock(value):
    try:
        return _instant(value).timestamp()
    except ValueError:
        return None


@contextmanager
def _connect(path, deadline):
    connection = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True,
                                 timeout=0.2, isolation_level=None)
    try:
        connection.row_factory = sqlite3.Row
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2 * MAX_PAYLOAD_BYTES)
        connection.execute("PRAGMA query_only=ON")
        connection.create_function("rejected_clock", 1, _clock, deterministic=True)
        connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        connection.execute("BEGIN")
        yield connection
    finally:
        connection.close()


def _risk(row, cut):
    """Mirror RiskDecisionRecord.row_digest, including pre-geometry compatibility."""
    payload = {name: _text(row[name]) for name in _RISK_TEXT}
    payload["symbol"] = payload["symbol"].upper()
    # RiskDecisionRecord's CellKey normalizes these namespaces before hashing.
    payload["regime"] = payload["regime"].lower()
    payload["style"] = payload["style"].lower()
    payload.update({name: None if row[name] is None else _text(row[name]) for name in _RISK_OPTIONAL})
    payload.update({name: None if row[name] is None else _number(row[name]) for name in _RISK_NUMBERS})
    payload.update({name: row[name] for name in ("lane", "verdict", "side")})
    if (payload["lane"] not in ("entry", "add") or payload["verdict"] not in ("deny", "no_inputs")
            or payload["side"] not in ("long", "short")):
        raise ValueError("not_a_refused_risk_root")
    clocks = [_instant(_number(row[name])) for name in ("evaluated_at", "available_at")]
    if not clocks[0] <= clocks[1] <= cut:
        raise ValueError("invalid_risk_clocks")
    payload.update({name: stamp.timestamp() for name, stamp in zip(("evaluated_at", "available_at"), clocks)})
    reasons = _json(row["reasons_json"])
    bindings = [] if row["bindings_json"] is None else _json(row["bindings_json"])
    candidates = {} if row["sizing_candidates_json"] is None else _json(row["sizing_candidates_json"])
    if not isinstance(reasons, list) or not reasons or not isinstance(bindings, list) or not isinstance(candidates, dict):
        raise ValueError("invalid_risk_reasons_or_sizing")
    payload["reasons"] = [_text(value) for value in reasons]
    payload["bindings"] = [_text(value) for value in bindings]
    payload["sizing_candidates"] = {_text(key): _number(value) for key, value in candidates.items()}
    if (payload["approval_id"] is not None or payload["quantity"] is not None
            or any(name not in payload["sizing_candidates"] for name in payload["bindings"])
            or (payload["verdict"] == "no_inputs" and candidates)):
        raise ValueError("invalid_refused_risk_semantics")
    if row.get("geometry_json") is not None:
        payload["geometry_json"] = _text(row["geometry_json"])
    if _digest(payload) != row["row_digest"]:
        raise ValueError("risk_digest_mismatch")
    return {**payload, "root_kind": "risk", "root_id": row["row_digest"], "root_digest": row["row_digest"],
            "evaluated_at": clocks[0].isoformat(), "available_at": clocks[1].isoformat(),
            "source_table": "risk_decisions", "status": "unmeasured",
            "reason": "no_visible_counterfactual_outcome", "outcomes": [], "errors": []}


def _outcome(row, root, cut):
    """Validate the persisted CounterfactualOutcomeV1 contract without engine imports."""
    payload = _json(row["payload_json"])
    if not isinstance(payload, dict):
        raise ValueError("invalid_outcome_payload")
    defaults = {"horizon_kind": "fixed_seconds", "economics_basis": "full_trade", "code_digest": None,
                "supersedes_id": None, "schema_version": 1, **dict.fromkeys(_ECONOMICS)}
    payload = {**defaults, **payload}
    expected = set(_IDENTITY) | set(_CLOCKS) | set(defaults) | {
        "status", "reason", "actual_fill_event_ids", "market_source_ids"}
    if set(payload) != expected:
        raise ValueError("unsupported_outcome_fields")
    for name in ("root_kind", "root_id", "root_digest", "candidate_id", "policy_version", "model_version",
                 "config_digest", "actual_fill_digest", "market_source_digest", "horizon_kind", "economics_basis"):
        payload[name] = _text(payload[name])
    if (payload["schema_version"] != 1 or type(payload["schema_version"]) is not int
            or payload["root_kind"] != "risk" or payload["root_id"] != row["root_id"]
            or payload["root_id"] != root["root_id"] or payload["root_digest"] != root["root_digest"]):
        raise ValueError("outcome_root_identity_mismatch")
    if payload["economics_basis"] not in ("full_trade", "post_root_incremental"):
        raise ValueError("unsupported_economics_basis")
    horizon = payload["horizon_seconds"]
    if type(horizon) is not int or horizon < 0 or (horizon == 0) != (payload["horizon_kind"] == "immediate_root_book"):
        raise ValueError("invalid_outcome_horizon")
    if any(not isinstance(payload[name], str) for name in _CLOCKS):
        raise ValueError("invalid_outcome_clock_encoding")
    clocks = [_instant(payload[name]) for name in _CLOCKS]
    if not _instant(root["available_at"]) <= clocks[0] <= clocks[1] <= clocks[2] <= cut:
        raise ValueError("invalid_outcome_clocks")
    if clocks[1:] != [_instant(row[name]) for name in ("available_at", "written_at")]:
        raise ValueError("outcome_index_clock_mismatch")
    for name, digest_name in (("actual_fill_event_ids", "actual_fill_digest"), ("market_source_ids", "market_source_digest")):
        values = payload[name]
        if not isinstance(values, list):
            raise ValueError("invalid_source_ids")
        values = sorted(_text(value) for value in values)
        if len(values) != len(set(values)) or _digest(values) != payload[digest_name]:
            raise ValueError("outcome_source_digest_mismatch")
        payload[name] = values
    for name in _ECONOMICS:
        if payload[name] is not None:
            payload[name] = _number(payload[name])
    if payload["status"] == "evaluable":
        if any(payload[name] is None for name in _ECONOMICS) or not payload["market_source_ids"]:
            raise ValueError("incomplete_outcome_economics_or_market_sources")
        if (clocks[0] - _instant(root["evaluated_at"])).total_seconds() < horizon:
            raise ValueError("outcome_before_horizon")
        if payload["reason"] == "exact_public_book_immediate_execution_cost":
            _text(payload["code_digest"])
    elif payload["status"] == "unevaluable":
        _text(payload["reason"])
        if any(payload[name] is not None for name in _ECONOMICS):
            raise ValueError("unevaluable_with_economics")
    else:
        raise ValueError("invalid_outcome_status")
    if not isinstance(payload["reason"], str):
        raise ValueError("invalid_outcome_reason")
    if _digest({name: value for name, value in payload.items() if name not in _CLOCKS}) != row["semantic_digest"]:
        raise ValueError("outcome_semantic_digest_mismatch")
    if _digest({name: payload[name] for name in _IDENTITY}) != row["counterfactual_id"]:
        raise ValueError("counterfactual_id_mismatch")
    return {**payload, **{name: stamp.isoformat() for name, stamp in zip(_CLOCKS, clocks)},
            "counterfactual_id": row["counterfactual_id"], "semantic_digest": row["semantic_digest"],
            "source_table": "counterfactual_outcomes_v1", "measurement_kind": "counterfactual_model",
            "binding_status": "root_and_source_id_digests_verified",
            "source_observations_revalidated": False}


def rejected_journal(runtime_path=None, learning_path=None, risk_path=None, *, as_of=None, limit=50) -> dict:
    """Read at most 100 latest roots; each DB gets a bounded RO SQL snapshot.

    Missing paths are reported, never resolved to live defaults. If runtime_path
    is provided, omitted paths use its parent; runtime itself is not read. Across
    separate WAL files there is no atomic shared snapshot: unavailable joins stay
    unmeasured. ``count`` is returned roots, never an all-history denominator.
    """
    cut = datetime.now(timezone.utc) if as_of is None else as_of
    if not isinstance(cut, datetime) or cut.tzinfo is None or cut.utcoffset() is None:
        raise ValueError("as_of must be a timezone-aware datetime")
    cut = cut.astimezone(timezone.utc)
    if type(limit) is not int or limit <= 0:
        raise ValueError("limit must be a positive integer")
    limit = min(limit, MAX_ROOTS)
    if runtime_path is not None:
        parent = Path(runtime_path).parent
        learning_path = learning_path if learning_path is not None else parent / "learning.sqlite3"
        risk_path = risk_path if risk_path is not None else parent / "risk_decisions.sqlite3"
    out = {"schema_version": 1, "available": False, "reason": None, "as_of": cut.isoformat(),
           "rows": [], "count": 0, "limit": limit, "truncated": False, "errors": [], "missing": [],
           "sources": {}, "scope": "latest_refused_risk_roots", "snapshot": "per_database_read_transaction",
           "root_scan_limit": MAX_ROOT_SCAN, "outcome_limit": MAX_OUTCOMES}
    deadline = time.monotonic() + _QUERY_SECONDS
    roots = {}
    for source, path in (("risk_decisions", risk_path), ("counterfactual_outcomes_v1", learning_path)):
        state = {"available": False, "reason": None, "scanned": 0, "truncated": False}
        out["sources"][source] = state
        if path is None or not Path(path).is_file():
            state["reason"] = "source_path_missing" if path is None else "database_missing"
            out["missing"].append({"source": source, "reason": state["reason"]})
            continue
        try:
            with _connect(path, deadline) as connection:
                if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (source,)).fetchone() is None:
                    state["reason"] = "table_missing"
                    out["missing"].append({"source": source, "reason": state["reason"]})
                    continue
                required = (set(_RISK_TEXT) | set(_RISK_OPTIONAL) | set(_RISK_NUMBERS) | {
                    "lane", "verdict", "side", "evaluated_at", "available_at", "reasons_json",
                    "bindings_json", "sizing_candidates_json", "row_digest"}) if source == "risk_decisions" else {
                        "counterfactual_id", "root_id", "available_at", "written_at", "payload_json", "semantic_digest"}
                columns = {column["name"] for column in connection.execute(f"PRAGMA table_info({source})")}
                if not required <= columns:
                    raise ValueError("required_source_columns_missing")
                if source == "risk_decisions":
                    rows = connection.execute(
                        "SELECT * FROM risk_decisions WHERE verdict IN ('deny','no_inputs') "
                        "AND (rejected_clock(available_at)<=? OR rejected_clock(available_at) IS NULL) "
                        "ORDER BY rejected_clock(available_at) DESC, rejected_clock(evaluated_at) DESC, row_digest DESC LIMIT ?",
                        (cut.timestamp(), MAX_ROOT_SCAN + 1)).fetchall()
                elif roots:
                    placeholders = ",".join("?" for _ in roots)
                    # Normalize offsets before SQL ordering/filtering. Both SQL and
                    # payload clocks must be visible; SQL columns alone are not proof.
                    rows = connection.execute(
                        f"SELECT * FROM counterfactual_outcomes_v1 WHERE root_id IN ({placeholders}) "
                        "AND (rejected_clock(available_at)<=? OR rejected_clock(available_at) IS NULL) "
                        "AND (rejected_clock(written_at)<=? OR rejected_clock(written_at) IS NULL) "
                        "ORDER BY rejected_clock(available_at) DESC, rejected_clock(written_at) DESC, counterfactual_id DESC LIMIT ?",
                        (*roots, cut.timestamp(), cut.timestamp(), MAX_OUTCOMES + 1)).fetchall()
                else:
                    rows = []
                state["available"] = True
                bound = MAX_ROOT_SCAN if source == "risk_decisions" else MAX_OUTCOMES
                if len(rows) > bound:
                    out["truncated"] = True
                    state["truncated"] = True
                    out["missing"].append({"source": source, "reason": "scan_limit_exceeded"})
                for raw in rows[:bound]:
                    if time.monotonic() >= deadline:
                        raise sqlite3.OperationalError("interrupted")
                    state["scanned"] += 1
                    row = dict(raw)
                    try:
                        if source == "risk_decisions":
                            root = _risk(row, cut)
                            if len(roots) >= limit:
                                out["truncated"] = True
                                state["truncated"] = True
                                break
                            roots[root["root_id"]] = root
                        else:
                            root = roots[row["root_id"]]
                            root["outcomes"].append(_outcome(row, root, cut))
                    except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as exc:
                        issue = {"source": source, "reason": str(exc),
                                 "id": row.get("counterfactual_id", row.get("row_digest"))}
                        out["errors"].append(issue)
                        if source != "risk_decisions":
                            roots[row["root_id"]]["errors"].append(issue)
        except (sqlite3.Error, OSError, ValueError) as exc:
            state["available"] = False
            state["truncated"] = True
            state["reason"] = "query_budget_exceeded" if "interrupted" in str(exc) else "database_unreadable_or_schema_invalid"
            out["errors"].append({"source": source, "reason": state["reason"]})
            out["truncated"] = True
    for root in roots.values():
        outcome_source = out["sources"]["counterfactual_outcomes_v1"]
        root["outcomes_complete"] = bool(outcome_source["available"] and not outcome_source["truncated"] and not root["errors"])
        if root["outcomes"]:
            root["status"] = root["outcomes"][0]["status"]
            root["reason"] = root["outcomes"][0]["reason"]
        elif root["errors"]:
            root["status"], root["reason"] = "invalid", "counterfactual_evidence_invalid"
        elif not outcome_source["available"]:
            root["reason"] = "counterfactual_source_unavailable"
        elif outcome_source["truncated"]:
            root["reason"] = "counterfactual_scan_incomplete"
    out["rows"] = list(roots.values())
    out["count"] = len(roots)
    out["available"] = out["sources"]["risk_decisions"]["available"]
    out["reason"] = ("partial_evidence" if out["errors"] or out["missing"] else None) if roots else (
        "no_visible_rejected_roots" if out["available"] else "risk_source_unavailable")
    return out
