"""Bounded, read-only projections of a paper position's decision evidence.

No store is constructed with write defaults. Current position/protection rows are
explicitly a present snapshot; historical cuts use only immutable, visible fills.
Missing evidence is never reconstructed from current market/position geometry.
"""
from __future__ import annotations

import json
import math
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

MAX_POSITIONS = 100
MAX_FILLS = 2000
MAX_DECISIONS = 200
MAX_CONTEXTS = 20
_TIMEOUT = 0.5
_QUERY_SECONDS = 2.0
_PAGE_BATCH_SIZE = 64
_PAGE_SQL_STEPS = 5_000_000
# Only an honestly future receipt is invisible. Keep every malformed clock for
# validation, even when one of its timestamps is beyond the requested cut.
_PAGE_FILL_PREDICATE = (
    "NOT COALESCE(journal_clock_us(observed_at)<=journal_clock_us(available_at) "
    "AND journal_clock_us(available_at)<=journal_clock_us(visible_at) "
    "AND journal_clock_us(visible_at)>?, 0)"
)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class _PageIncomplete(Exception):
    pass


class _PageBudget:
    """One wall/SQLite VM budget shared by every connection in a page read."""

    def __init__(self):
        self.deadline = time.monotonic() + _QUERY_SECONDS
        self.steps = _PAGE_SQL_STEPS

    def check(self):
        if self.steps <= 0 or time.monotonic() >= self.deadline:
            raise _PageIncomplete("journal_scan_budget_exceeded")

    def progress(self):
        self.steps -= 10000
        return int(self.steps <= 0 or time.monotonic() >= self.deadline)


def _cut(value: datetime | None) -> datetime:
    result = datetime.now(timezone.utc) if value is None else value
    if not isinstance(result, datetime) or result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("as_of must be a timezone-aware datetime")
    return result.astimezone(timezone.utc)


def _instant(value: Any) -> datetime | None:
    try:
        if isinstance(value, str):
            result = datetime.fromisoformat(value)
            return _cut(result)
        if type(value) in (int, float) and math.isfinite(value):
            return datetime.fromtimestamp(value, timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return None


def _us(value: datetime) -> int:
    delta = value - _EPOCH
    return (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds


def _clock(value: Any) -> int | None:
    parsed = _instant(value)
    return None if parsed is None else _us(parsed)


def _number(value: Any) -> float | None:
    return float(value) if type(value) in (float, int) and math.isfinite(value) else None


def _object(value: Any) -> dict:
    def bad_constant(token: str) -> None:
        raise ValueError(f"nonfinite JSON: {token}")
    result = json.loads(value, parse_constant=bad_constant)
    if not isinstance(result, dict):
        raise ValueError("expected JSON object")
    return result


@contextmanager
def _connect(path: Path, *, budget: _PageBudget | None = None):
    # Missing files cannot be created. No PRAGMA that changes persistent state.
    if budget is not None:
        budget.check()
    connection = sqlite3.connect(
        f"{Path(path).resolve().as_uri()}?mode=ro", uri=True,
        timeout=min(_TIMEOUT, max(0, budget.deadline - time.monotonic())) if budget else _TIMEOUT,
        isolation_level=None,
    )
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        connection.create_function("journal_clock_us", 1, _clock, deterministic=True)
        deadline = time.monotonic() + _QUERY_SECONDS
        connection.set_progress_handler(
            budget.progress if budget else lambda: int(time.monotonic() > deadline), 10000)
        connection.execute("BEGIN")
        yield connection
    finally:
        connection.close()


def _has(connection, table: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,),
    ).fetchone() is not None


def _problem(out: dict, area: str, reason: str, *, error: bool = False) -> None:
    key = "errors" if error else "missing"
    item = {"source": area, "reason": reason}
    if item not in out[key]:
        out[key].append(item)


def _base(cut: datetime) -> dict:
    return {"schema_version": 1, "available": False, "reason": None, "as_of": cut.isoformat(),
            "missing": [], "errors": [], "truncated": False}


def _visible_fill(row: dict, cut: datetime) -> bool:
    observed, available, visible = (_instant(row.get(k)) for k in (
        "observed_at", "available_at", "visible_at"))
    return bool(observed is not None and available is not None and visible is not None
                and observed <= available <= visible <= cut)


def _facts(connection, row: dict, cut: datetime, out: dict) -> dict:
    fact = connection.execute(
        "SELECT * FROM execution_order_facts WHERE client_order_id=?",
        (row["client_order_id"],),
    ).fetchone()
    if fact is None:
        _problem(out, "execution_order_facts", "order_identity_missing")
        return {}
    fact = dict(fact)
    # ADDs can carry another leg; exact position identity must come from the fill.
    # The entry leg binds birth identity; never split a colon-containing scenario ID.
    if row["action"] == "entry":
        expected = ":".join(str(fact.get(k)) for k in (
            "scenario_id", "leg_id", "symbol", "position_side"))
        if expected != row["position_id"] or fact.get("position_side") != row.get("side"):
            _problem(out, "execution_order_facts", "entry_position_identity_mismatch", error=True)
            return {}
    for name in ("prepared_at", "approved_at"):
        if fact.get(name) is not None:
            stamp = _instant(fact[name])
            if stamp is None or stamp > cut or stamp > _instant(row["available_at"]):
                _problem(out, "execution_order_facts", f"{name}_invalid_or_late", error=True)
                return {}
    return fact


def _fills(connection, position_id: str, cut: datetime, out: dict) -> list[dict]:
    rows = connection.execute(
        "SELECT * FROM shadow_account_fills WHERE position_id=? "
        "ORDER BY rowid LIMIT ?",
        (position_id, MAX_FILLS + 1),
    ).fetchall()
    return _decode_fills(connection, rows, cut, out)


def _decode_fills(connection, rows, cut: datetime, out: dict,
                  *, budget: _PageBudget | None = None) -> list[dict]:
    """Shared identity/PIT/economics validation for single and batched reads."""
    if len(rows) > MAX_FILLS:
        out["truncated"] = True
        _problem(out, "shadow_account_fills", "fill_limit_exceeded")
    result = []
    for raw in rows[:MAX_FILLS]:
        if budget is not None:
            budget.check()
        row = dict(raw)
        if not _visible_fill(row, cut):
            clocks = [_instant(row.get(k)) for k in ("observed_at", "available_at", "visible_at")]
            # An honestly future receipt is simply absent at this cut. Do not
            # disclose its existence or make an earlier valid balance unknown.
            if all(t is not None for t in clocks) and clocks[0] <= clocks[1] <= clocks[2]:
                continue
            _problem(out, "shadow_account_fills", "fill_unsealed_or_invalid_clock")
            continue
        if row["action"] not in ("entry", "add", "reduce", "protect") or any(
            _number(row.get(k)) is None or row[k] <= 0 for k in ("quantity", "price")
        ):
            _problem(out, "shadow_account_fills", "invalid_fill", error=True)
            continue
        row["facts"] = _facts(connection, row, cut, out)
        if budget is not None:
            budget.check()
        # The head economics can include future funding corrections. Use base or
        # the latest revision visible at this cut, exactly as effect_store does.
        row["net_r"] = row.get("base_net_r")
        row["net_pnl"] = row.get("base_net_pnl")
        if _has(connection, "shadow_fill_economics_revisions_v1"):
            revisions = connection.execute(
                "SELECT * FROM shadow_fill_economics_revisions_v1 WHERE event_id=? "
                "AND journal_clock_us(available_at)<=? AND journal_clock_us(written_at)<=? "
                "AND journal_clock_us(visible_at)<=? "
                "ORDER BY journal_clock_us(available_at) DESC, journal_clock_us(written_at) DESC, "
                "revision_id DESC LIMIT 1", (row["event_id"], *([_us(cut)] * 3)),
            ).fetchone()
            if revisions is not None:
                row["net_r"], row["net_pnl"] = revisions["net_r"], revisions["net_pnl"]
        result.append(row)
    birth = next((r["facts"] for r in result if r["action"] == "entry" and r["facts"]), None)
    for row in result:
        if budget is not None:
            budget.check()
        if row["action"] == "entry":
            continue
        if birth is None or any(row["facts"].get(k) != birth.get(k)
                                for k in ("scenario_id", "symbol", "position_side")):
            row["facts"] = {}
            _problem(out, "execution_order_facts", "fill_position_identity_unverified", error=True)
    return result


def _quantity_after(balance: float, row: dict) -> tuple[float, bool]:
    # Mirror effect_store._record_shadow_fill: its durable position uses float
    # addition/subtraction, rejects oversell above 1e-12, and retires residuals
    # <=1e-12 ONLY on reduction. Decimal re-summing resurrects closed dust.
    quantity = float(row["quantity"])
    if row["action"] in ("entry", "add"):
        return balance + quantity, True
    remaining = balance - quantity
    if row["action"] == "protect" and not math.isclose(quantity, balance, rel_tol=1e-12, abs_tol=1e-12):
        return remaining, False
    if balance <= 0 or quantity > balance + 1e-12:
        return remaining, False
    return (0.0 if remaining <= 1e-12 else remaining), True


def _identity(position_id: str, fills: list[dict], out: dict) -> dict:
    entries = [r for r in fills if r["action"] == "entry"]
    exits = [r for r in fills if r["action"] in ("reduce", "protect")]
    first = entries[0] if entries else None
    facts = first["facts"] if first else {}
    balance = 0.0
    valid = bool(first and first["facts"]) and not out["truncated"] and not any(
        p["source"] in ("shadow_account_fills", "execution_order_facts")
        for p in out["errors"] + out["missing"])
    for row in fills:
        balance, coherent = _quantity_after(balance, row)
        valid &= coherent
        if not coherent:
            _problem(out, "shadow_account_fills", "fill_quantity_history_inconsistent", error=True)
    # No entry witness => a visible exit alone does not prove a full closure.
    status = ("closed" if balance == 0 else "open") if valid else "unknown"
    last = exits[-1] if status == "closed" and exits else None
    def vwap(rows):
        if not rows:
            return None
        quantity = sum(Decimal(str(r["quantity"])) for r in rows)
        return float(sum(Decimal(str(r["quantity"])) * Decimal(str(r["price"])) for r in rows) / quantity)
    return {
        "position_id": position_id, "symbol": facts.get("symbol"),
        "side": facts.get("position_side"), "direction": facts.get("position_side"),
        "strategy_id": facts.get("strategy_id"), "scenario_id": facts.get("scenario_id"), "style": facts.get("style"),
        "status": status, "opened_at": first.get("observed_at") if first else None,
        "closed_at": last.get("observed_at") if last else None,
        "entry_price": vwap(entries), "entry_price_basis": "entry_fills_quantity_vwap",
        "exit_price": last["price"] if last else None,
        "exit_price_basis": "final_exit_fill",
        "quantity": first.get("quantity") if first else None,
        "remaining_quantity": float(balance) if valid else None,
        "last_event_at": fills[-1]["observed_at"] if fills else None,
        "close_reason": last.get("close_reason") if last else None,
        "net_pnl": (sum(r["net_pnl"] for r in exits)
                    if exits and all(_number(r["net_pnl"]) is not None for r in exits) else None),
        "clock_quality": "pit_complete" if valid else "incomplete",
    }


_MISSING_TEXT = {
    "original_entry_missing": "최초 진입을 연결할 원본 기록이 없습니다.",
    "historical_scenario_or_intent_missing": "과거 시나리오 또는 진입 원본을 찾지 못했습니다. 당시 근거를 확인할 수 없습니다.",
    "entry_evidence_recorded_after_entry_receipt": "이 원본은 선택한 거래의 진입 체결 이후에 포착됐으므로 최초 진입 근거로 인정할 수 없습니다.",
    "entry_evidence_sealed_after_entry_receipt": "진입 전에 포착한 원본이며 저장 확정은 체결 이후에 이루어졌습니다.",
    "legacy_birth_visibility_unverified": "기존 원본을 조회했으나 당시 저장 시각은 검증되지 않았습니다.",
    "risk_execution_identity_missing": "최초 승인과 체결을 연결할 식별자가 기록되지 않았습니다.",
    "risk_evidence_missing_or_ambiguous": "동일한 진입에 대응하는 승인 근거를 확정할 수 없습니다.",
    "historical_current_geometry_unavailable": "과거 시점에는 현재 스톱·목표를 대입하지 않습니다.",
    "position_not_open": "현재 보유 중인 포지션이 아닙니다.",
    "position_unavailable": "거래 기록을 확인하지 못했습니다.",
    "position_missing_or_no_visible_fills": "조회 시점에 확인 가능한 체결 기록이 없습니다.",
    "invalid_position_id": "거래 식별자가 올바르지 않습니다.",
    "trade_journal_read_failed": "거래 원장을 읽지 못했습니다. 상세 오류를 확인하십시오.",
    "no_visible_trades": "조회 시점에 확인 가능한 거래가 없습니다.",
    "no_closed_trades_on_page": "이 페이지에 확인 가능한 청산 거래가 없습니다.",
    "journal_scan_incomplete": "청산 이력 조회를 끝내지 못했습니다. 마지막 페이지 여부는 미확인입니다.",
    "journal_scan_budget_exceeded": "조회 시간 또는 작업량 상한에 도달했습니다. 다시 조회하십시오.",
    "closed_history_unverified": "체결 이력을 검증하지 못해 청산 거래의 페이지 경계를 확정할 수 없습니다.",
    "fill_unsealed_or_invalid_clock": "체결 기록의 저장 시각을 검증할 수 없습니다.",
    "fill_limit_exceeded": "체결 조회 상한에 도달해 전체 잔여 수량을 확정할 수 없습니다.",
    "fill_quantity_history_inconsistent": "체결 수량 이력이 원장의 부분·전량 청산 규칙과 일치하지 않습니다.",
    "decision_limit_exceeded": "관리 판단 조회 상한에 도달해 최근 기록만 표시합니다.",
    "context_missing_or_not_yet_available": "당시 상세 입력이 없거나 조회 시점에 아직 수신되지 않았습니다.",
    "decision_clock_missing_or_invalid": "관리 판단의 가용 시각이 없거나 손상됐습니다.",
    "review_missing_or_not_yet_available": "사후 평가가 없거나 조회 시점에 아직 확정되지 않았습니다.",
    "active_stop_unavailable": "현재 활성 스톱 가격을 확인하지 못했습니다.",
    "multiple_active_protection_prices": "활성 보호주문에 서로 다른 가격이 있어 단일 가격으로 표시할 수 없습니다.",
}


def _explain(code: str | None) -> str | None:
    if code is None:
        return None
    if code in _MISSING_TEXT:
        return _MISSING_TEXT[code]
    if "not yet visible" in code or "unsealed" in code:
        return "원본 보존 기록의 저장 확정 시각을 아직 검증할 수 없습니다."
    if "no such table" in code or "unable to open" in code:
        return "해당 원장 파일 또는 기록 테이블을 읽을 수 없습니다."
    return "기록의 식별자·내용 또는 시각 검증에 실패했습니다. 상세 코드를 확인하십시오."


def _public_entry(entry: dict) -> dict:
    source = entry.get("source")
    old_status = entry.get("status")
    entry["source"] = "legacy_live" if source == "scenarios+intents" else source
    entry["clock_quality"] = {"pit_complete": "sealed", "legacy_unverified": "legacy_unverified"}.get(
        entry.get("clock_quality"), "unverified")
    entry["status"] = ("complete" if source == "entry_evidence" else "partial") if old_status == "available" else (
        "error" if old_status == "invalid" else "missing")
    entry["code"] = entry.get("reason")
    entry["reason"] = _explain(entry.get("reason"))
    return entry


def _public_position(identity: dict, entry: dict, events: list[dict], *, event_count: int | None = None) -> dict:
    manages = [e for e in events if e.get("kind") == "manage"]
    latest = max(manages, key=lambda e: (_clock(e["at"]), e["event_id"])) if manages else None
    return {**identity, "state": identity.get("status", "unknown"),
            "open_quantity": identity.get("remaining_quantity"), "realized_net_pnl": identity.get("net_pnl"),
            "entry_reason": (entry.get("thesis") or {}).get("claim"),
            "latest_manage_reason": latest.get("reason") if latest else None,
            "exit_reason": identity.get("close_reason"),
            "original_entry_status": entry.get("status"), "original_entry_source": entry.get("source"),
            "original_entry_clock_quality": entry.get("clock_quality"),
            "event_count": len(events) if event_count is None else event_count}


def _public(out: dict) -> dict:
    out["code"], out["reason"] = out.get("reason"), _explain(out.get("reason"))
    for key in ("missing", "errors"):
        for item in out[key]:
            item["code"], item["reason"] = item["reason"], _explain(item["reason"])
    for trade in out.get("trades", []):
        for key in ("missing", "errors"):
            for item in trade.get(key, []):
                item["code"], item["reason"] = item["reason"], _explain(item["reason"])
    out["sources"] = []
    if "original_entry" in out:
        entry = _public_entry(out["original_entry"])
        out["position"] = _public_position(out["identity"], entry, out["events"])
        if entry.get("source"):
            out["sources"].append({"source": entry["source"], "intent_id": entry.get("intent_id"),
                "clock_quality": entry["clock_quality"], "recorded_at_us": entry.get("recorded_at_us"),
                "visible_at_us": entry.get("visible_at_us")})
        out["sources"].extend({"source_ref": e["source_ref"], "at": e["at"],
                               "available_at": e["available_at"], "clock_quality": e["clock_quality"]}
                              for e in out["events"])
        for key in ("current_geometry", "retrospective"):
            if key == "current_geometry" or not out[key].get("available"):
                out[key]["code"] = out[key].get("reason")
                out[key]["reason"] = _explain(out[key].get("reason"))
    return out


def _list_manage(path: Path | None, position_id: str, cut: datetime, out: dict,
                 *, budget: _PageBudget | None = None) -> tuple[list[dict], int | None]:
    """One decoded latest reason plus bounded SQL count; no context/candle reads."""
    if path is None:
        return [], None
    try:
        from auto_trade.storage.decision_journal import SqliteDecisionJournal, DecisionJournalCorruption
        with _connect(path, budget=budget) as connection:
            rows = connection.execute(
                "SELECT * FROM manage_decisions WHERE position_id=? AND journal_clock_us(observed_at)<=? "
                "AND journal_clock_us(available_at)<=? ORDER BY journal_clock_us(observed_at) DESC,seq DESC LIMIT ?",
                (position_id, _us(cut), _us(cut), MAX_DECISIONS + 1),
            ).fetchall()
            if not rows:
                return [], 0
            if len(rows) > MAX_DECISIONS:
                out["truncated"] = True
            row = rows[0]
            record = SqliteDecisionJournal._row_to_record(row)
            if record.position_id != position_id or record.decision_id != row["decision_id"] or not (
                record.observed_at <= record.available_at <= cut
            ):
                raise ValueError("decision_identity_or_clock_mismatch")
            return [{"kind": "manage", "event_id": record.decision_id,
                     "at": record.observed_at.isoformat(), "reason": record.reason}], (
                len(rows) if len(rows) <= MAX_DECISIONS else None)
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, DecisionJournalCorruption) as exc:
        _problem(out, "manage_decisions", str(exc), error=True)
        return [], None


def _empty_entry(reason: str = "original_entry_missing") -> dict:
    return {"status": "missing", "source": None, "clock_quality": "unavailable", "reason": reason,
            "thesis": None, "trigger": None, "entry_band": None, "invalidation": None,
            "targets": [], "risk": None, "created_at": None, "intent_id": None,
            "decision_id": None, "scenario_id": None}


def _original(connection, entry: dict | None, cut: datetime, out: dict) -> dict:
    result = _empty_entry()
    if entry is None or not entry["facts"].get("source_intent_id"):
        _problem(out, "original_entry", result["reason"])
        return result
    facts = entry["facts"]
    iid = facts["source_intent_id"]
    result.update(intent_id=iid, decision_id=facts.get("source_decision_id"),
                  scenario_id=facts.get("scenario_id"))
    archive = None
    if _has(connection, "entry_evidence"):
        archive = connection.execute("SELECT * FROM entry_evidence WHERE intent_id=?", (iid,)).fetchone()
    try:
        from auto_trade.storage.scenario_store import (
            deserialize_candidate, deserialize_intent, serialize_intent,
        )
        from auto_trade.entry.idempotency import build_entry_intent, expected_entry_intent_payload_digest
        if archive is not None:
            # Deliberately do not use the None-returning helper: an invalid existing
            # archive must not unlock a fallback to prunable current rows.
            from auto_trade.storage.scenario_store import validate_entry_evidence
            payload = validate_entry_evidence(dict(archive), as_of=cut)
            if payload["recorded_at_us"] > _us(_instant(entry["available_at"])):
                raise ValueError("entry_evidence_recorded_after_entry_receipt")
            ctext, itext = payload["candidate_json"], payload["intent_json"]
            quality, source = "pit_complete", "entry_evidence"
        else:
            legacy = (connection.execute("SELECT * FROM intents WHERE intent_id=?", (iid,)).fetchone()
                      if _has(connection, "intents") else None)
            candidate = (connection.execute("SELECT * FROM scenarios WHERE scenario_id=?",
                                           (facts.get("scenario_id"),)).fetchone()
                         if _has(connection, "scenarios") else None)
            if legacy is None or candidate is None:
                raise LookupError("historical_scenario_or_intent_missing")
            ctext, itext = candidate["candidate_json"], legacy["intent_json"]
            quality, source = "legacy_unverified", "scenarios+intents"
        candidate = deserialize_candidate(ctext)
        intent = deserialize_intent(itext)
        if (intent.intent_id != iid or intent.decision_id != facts.get("source_decision_id")
                or intent.payload_digest != facts.get("source_intent_digest")
                or intent.scenario_id != facts.get("scenario_id")
                or intent.leg_id != facts.get("leg_id") or intent.symbol != facts.get("symbol")
                or intent.side.value != facts.get("position_side")
                or expected_entry_intent_payload_digest(intent) != intent.payload_digest):
            raise ValueError("entry_execution_identity_or_digest_mismatch")
        leg = next((leg for leg in candidate.legs if leg.leg_id == intent.leg_id), None)
        if leg is None or serialize_intent(build_entry_intent(
            candidate, leg, intent.trigger_evidence, decision_id=intent.decision_id,
            cell_key=intent.cell_key,
        )) != serialize_intent(intent):
            raise ValueError("candidate_intent_pair_mismatch")
        if any(t > cut or t > _instant(entry["available_at"]) for t in (
            candidate.created_at, intent.created_at, intent.trigger_evidence.observed_at,
        )):
            raise ValueError("entry_evidence_time_after_fill_or_cutoff")
        cp, ip = _object(ctext), _object(itext)
        result.update(status="available", source=source, clock_quality=quality,
                      reason=None if archive is not None else "legacy_birth_visibility_unverified",
                      thesis=cp.get("thesis_plan"), trigger=ip.get("trigger_evidence"),
                      entry_band=ip.get("entry_band"), invalidation=ip.get("invalidation"),
                      targets=(ip.get("payoff") or {}).get("targets", []),
                      created_at=cp.get("created_at"))
        if archive is not None:
            result["recorded_at_us"] = archive["recorded_at_us"]
            result["visible_at_us"] = archive["visible_at_us"]
            if archive["visible_at_us"] > _us(_instant(entry["available_at"])):
                result["reason"] = "entry_evidence_sealed_after_entry_receipt"
        else:
            _problem(out, "original_entry", "legacy_birth_visibility_unverified")
    except LookupError as exc:
        result["reason"] = str(exc)
        _problem(out, "original_entry", str(exc))
    except (ValueError, TypeError, KeyError, AttributeError, ImportError) as exc:
        result.update(status="invalid", source="entry_evidence" if archive is not None else "scenarios+intents",
                      reason=str(exc))
        _problem(out, "original_entry", str(exc), error=True)
    return result


def _risk(path: Path, entry: dict | None, cut: datetime, out: dict) -> dict | None:
    facts = entry["facts"] if entry else {}
    if not all(facts.get(k) for k in ("source_intent_id", "source_decision_id", "source_intent_digest",
                                     "source_approval_id", "source_reservation_id")):
        _problem(out, "risk_decisions", "risk_execution_identity_missing")
        return None
    try:
        from auto_trade.research.learn.risk_decisions import _row_to_record
        with _connect(path) as connection:
            rows = connection.execute(
                "SELECT * FROM risk_decisions WHERE intent_id=? AND decision_id=? "
                "AND intent_payload_digest=? AND approval_id=? AND reservation_id=? "
                "AND verdict='allowed' LIMIT 3", tuple(facts[k] for k in (
                    "source_intent_id", "source_decision_id", "source_intent_digest",
                    "source_approval_id", "source_reservation_id")),
            ).fetchall()
        valid = []
        for row in rows:
            evaluated, available = _instant(row["evaluated_at"]), _instant(row["available_at"])
            if evaluated is None or available is None or not evaluated <= available <= cut:
                continue
            record = _row_to_record(row)
            if (record.row_digest != row["row_digest"] or record.scenario_id != facts.get("scenario_id")
                    or record.symbol != facts.get("symbol") or record.side.value != facts.get("position_side")):
                raise ValueError("risk_record_identity_or_digest_mismatch")
            geometry = _object(record.geometry_json) if record.geometry_json else {}
            valid.append({**geometry, "quantity": record.quantity, "risk_cash": record.risk_cash,
                          "leverage": record.leverage, "bindings": list(record.bindings),
                          "evaluated_at": evaluated.isoformat(), "available_at": available.isoformat(),
                          "row_digest": record.row_digest, "policy_version": record.policy_version,
                          "clock_quality": "source_available_at"})
        if len(valid) != 1:
            _problem(out, "risk_decisions", "risk_evidence_missing_or_ambiguous")
            return None
        return valid[0]
    except (sqlite3.Error, ValueError, TypeError, KeyError, OSError) as exc:
        _problem(out, "risk_decisions", str(exc), error=True)
        return None


def _manage(path: Path, position_id: str, cut: datetime, out: dict) -> list[dict]:
    events = []
    try:
        from auto_trade.storage.decision_journal import SqliteDecisionJournal, DecisionJournalCorruption
        from auto_trade.position.journal import serialize_decision_record, serialize_decision_context
        with _connect(path) as connection:
            rows = connection.execute(
                "SELECT decision_id,observed_at,available_at FROM manage_decisions WHERE position_id=? "
                "AND (journal_clock_us(observed_at)<=? OR journal_clock_us(observed_at) IS NULL) "
                "AND (journal_clock_us(available_at)<=? OR journal_clock_us(available_at) IS NULL) "
                "ORDER BY seq DESC, decision_id DESC LIMIT ?",
                (position_id, _us(cut), _us(cut), MAX_DECISIONS + 1),
            ).fetchall()
        if len(rows) > MAX_DECISIONS:
            out["truncated"] = True
            _problem(out, "manage_decisions", "decision_limit_exceeded")
        journal = SqliteDecisionJournal(path, read_only=True, connect_timeout=_TIMEOUT)
        for index, row in enumerate(rows[:MAX_DECISIONS]):
            try:
                if _instant(row["observed_at"]) is None or _instant(row["available_at"]) is None:
                    _problem(out, row["decision_id"], "decision_clock_missing_or_invalid", error=True)
                    continue
                record = journal.read(row["decision_id"])
                if (record is None or record.position_id != position_id or record.decision_id != row["decision_id"]
                        or record.observed_at != _instant(row["observed_at"])
                        or not record.observed_at <= record.available_at <= cut):
                    raise ValueError("decision_identity_or_clock_mismatch")
                doc = _object(serialize_decision_record(record))
                context = None
                context_status = "not_loaded" if index >= MAX_CONTEXTS else "missing"
                if index < MAX_CONTEXTS:
                    try:
                        decoded = journal.read_context(record.decision_id, as_of=cut)
                        if decoded is not None:
                            if (decoded.available_at > cut or decoded.evaluated_at > cut
                                    or decoded.decision_id != record.decision_id):
                                raise ValueError("context_outside_cutoff")
                            context = _object(serialize_decision_context(decoded))
                            # Full historical candles remain in the durable compressed
                            # journal; polling only sends the decision evidence projection.
                            for key in ("semantic_replay_input_json", "semantic_replay_overlay_input_json"):
                                if context.pop(key, None) is not None:
                                    context[f"{key}_omitted"] = True
                            context_status = "available"
                    except (DecisionJournalCorruption, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
                        context_status = "error"
                        _problem(out, record.decision_id, f"context: {exc}", error=True)
                if context_status == "missing":
                    _problem(out, record.decision_id, "context_missing_or_not_yet_available")
                events.append({"event_id": record.decision_id, "kind": "manage",
                    "at": record.observed_at.isoformat(), "available_at": record.available_at.isoformat(),
                    "action": record.action, "situation": record.situation, "reason": record.reason,
                    **({"abstain_reasons": list(record.abstain_reasons)} if record.abstain_reasons else {}),
                    "quantity": record.directive_quantity, "price": None,
                    "stop_price": record.directive_stop_price, "full_close": record.directive_full_close,
                    "decision_id": record.decision_id, "context_status": context_status, "context": context,
                    "source_ref": f"manage_decisions:{record.decision_id}", "record": doc,
                    "clock_quality": "source_available_at"})
            except (DecisionJournalCorruption, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
                _problem(out, row["decision_id"], str(exc), error=True)
    except (sqlite3.Error, OSError) as exc:
        _problem(out, "manage_decisions", str(exc), error=True)
    return events


def _fill_events(fills: list[dict], manage: list[dict], complete: bool) -> list[dict]:
    by_id = {r["decision_id"]: r for r in manage}
    balance = 0.0
    have_entry = False
    result = []
    for row in fills:
        action = row["action"]
        have_entry |= action == "entry"
        balance, _ = _quantity_after(balance, row)
        facts = row["facts"]
        decision_id = facts.get("source_decision_id")
        linked = by_id.get(decision_id)
        # A temporal neighbour is never the cause. Only an exact execution ID
        # can attach manage context, and it must already be known at fill receipt.
        if linked and _instant(linked["available_at"]) > _instant(row["available_at"]):
            linked = None
        context = linked["context"] if linked else None
        context_status = linked["context_status"] if linked else "not_linked"
        if context and _instant(context["available_at"]) > _instant(row["available_at"]):
            context, context_status = None, "not_yet_available"
        result.append({"event_id": row["event_id"],
            "kind": action if action in ("entry", "add") else "exit",
            "at": row["observed_at"], "available_at": row["available_at"], "action": action,
            "situation": linked["situation"] if linked else None,
            "reason": row.get("close_reason"), "quantity": row["quantity"], "price": row["price"],
            "stop_price": facts.get("stop_price"),
            "full_close": (balance == 0 if have_entry and complete else None)
                          if action in ("reduce", "protect") else None,
            "decision_id": decision_id,
            "context_status": context_status, "context": context,
            "source_ref": f"shadow_account_fills:{row['event_id']}",
            "client_order_id": row["client_order_id"], "net_r": row.get("net_r"),
            "net_pnl": row.get("net_pnl"), "source_frame_id": row.get("source_frame_id"),
            "book_observed_at": row.get("book_observed_at"), "book_available_at": row.get("book_available_at"),
            "book_digest": row.get("book_digest"), "clock_quality": "pit_complete"})
    return result


def _current(connection, position_id: str, entry: dict | None, historical: bool, out: dict) -> dict:
    result = {"available": False, "stop_loss": None, "take_profit_1": None,
              "reason": "historical_current_geometry_unavailable" if historical else "position_not_open",
              "clock_quality": "current_snapshot"}
    if historical:
        return result
    current = connection.execute("SELECT * FROM shadow_account_positions WHERE position_id=?",
                                 (position_id,)).fetchone()
    if current is None:
        return result
    result.update(available=True, reason=None, quantity=current["quantity"],
                  average_entry_price=current["average_entry_price"])
    facts = entry["facts"] if entry else {}
    if not facts:
        result["reason"] = "protective_identity_missing"
        return result
    rows = connection.execute(
        "SELECT f.order_kind,f.stop_price,f.take_profit_price FROM execution_order_facts f "
        "JOIN effect_outbox o ON o.client_order_id=f.client_order_id "
        "JOIN execution_projections p ON p.client_order_id=f.client_order_id "
        "WHERE f.scenario_id=? AND f.leg_id=? AND f.symbol=? AND f.position_side=? "
        "AND o.action='protect' AND f.working_type='CONTRACT_PRICE' "
        "AND p.status IN ('new','partially_filled') LIMIT 101",
        tuple(facts[k] for k in ("scenario_id", "leg_id", "symbol", "position_side")),
    ).fetchall()
    if len(rows) > 100:
        result.update(available=False, reason="protection_limit_exceeded")
        out["truncated"] = True
        return result
    for kind, key, column in (("stop_market", "stop_loss", "stop_price"),
                              ("take_profit_market", "take_profit_1", "take_profit_price")):
        prices = {_number(r[column]) for r in rows if r["order_kind"] == kind}
        prices.discard(None)
        if len(prices) == 1:
            result[key] = prices.pop()
        elif len(prices) > 1:
            result["reason"] = "multiple_active_protection_prices"
    if result["stop_loss"] is None:
        result["reason"] = result["reason"] or "active_stop_unavailable"
    return result


def _retrospective(path: Path, position_id: str, cut: datetime, out: dict) -> dict:
    result = {"available": False, "reason": "review_missing_or_not_yet_available", "reviewed_at": None,
              "verdict": None, "regret_kind": None}
    try:
        with _connect(path) as connection:
            row = connection.execute("SELECT * FROM exit_reviews WHERE position_id=?", (position_id,)).fetchone()
        row = dict(row) if row is not None else None
        if row is not None:
            closed, reviewed, visible = [_instant(row.get(k)) for k in ("closed_at", "reviewed_at", "visible_at")]
            if not all(t is not None for t in (closed, reviewed, visible)) or not closed <= reviewed <= visible <= cut:
                return result
            payload = _object(row["payload_json"])
            if payload.get("position_id") != position_id or any(
                payload.get(k) != row[k] for k in ("verdict", "regret_kind")
            ):
                raise ValueError("review_identity_mismatch")
            result.update(payload)
            result["reason"] = payload.get("reason")
            result.update(available=True, reviewed_at=row["reviewed_at"], verdict=row["verdict"],
                          regret_kind=row["regret_kind"], visible_at=row["visible_at"], clock_quality="pit_complete")
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        result["reason"] = str(exc)
        _problem(out, "exit_reviews", str(exc), error=True)
    return result


def position_journal(runtime_path: Path, learning_path: Path, risk_path: Path,
                     position_id: str, *, as_of: datetime | None = None) -> dict:
    cut = _cut(as_of)
    out = _base(cut)
    out.update(identity={"position_id": position_id}, original_entry=_empty_entry(), events=[],
               retrospective={"available": False, "reason": "position_unavailable"},
               current_geometry={"available": False, "stop_loss": None, "take_profit_1": None,
                                 "reason": "position_unavailable"})
    if not isinstance(position_id, str) or not position_id.strip() or len(position_id) > 512:
        out["reason"] = "invalid_position_id"
        return _public(out)
    try:
        with _connect(runtime_path) as connection:
            fills = _fills(connection, position_id, cut, out)
            out["identity"] = _identity(position_id, fills, out)
            entry = next((row for row in fills if row["action"] == "entry"), None)
            out["original_entry"] = _original(connection, entry, cut, out)
            try:
                out["current_geometry"] = _current(connection, position_id, entry, as_of is not None, out)
            except sqlite3.Error as exc:
                _problem(out, "current_geometry", str(exc), error=True)
        out["available"] = bool(fills)
        out["reason"] = None if fills else "position_missing_or_no_visible_fills"
        out["original_entry"]["risk"] = _risk(risk_path, entry, cut, out)
        manage = _manage(learning_path, position_id, cut, out)
        # Stable sort retains source fill insertion order at equal event times.
        # IDs are identities, not a causal sequence across the two journals.
        out["events"] = sorted(_fill_events(fills, manage, out["identity"]["status"] != "unknown") + manage,
                               key=lambda r: _clock(r["at"]))
        out["retrospective"] = _retrospective(learning_path, position_id, cut, out)
    except (sqlite3.Error, ValueError, TypeError, KeyError, OSError) as exc:
        out["reason"] = "trade_journal_read_failed"
        _problem(out, "runtime", str(exc), error=True)
    return _public(out)


def trade_journal(runtime_path: Path, *, learning_path: Path | None = None,
                  limit: int = 50, as_of: datetime | None = None) -> dict:
    cut = _cut(as_of)
    out = _base(cut)
    out.update(trades=[], open_positions=[], recent_closed=[])
    try:
        bound = max(1, min(MAX_POSITIONS, int(limit)))
    except (ValueError, TypeError, OverflowError):
        bound = 50
    try:
        with _connect(runtime_path) as connection:
            # Result count AND query wall time are bounded. The UDF compares exact
            # aware instants; lexical ISO and julianday lose offset/microsecond PIT.
            rows = connection.execute(
                "SELECT position_id, MAX(journal_clock_us(observed_at)) AS last_at "
                "FROM shadow_account_fills WHERE "
                "(journal_clock_us(observed_at)<=? OR journal_clock_us(observed_at) IS NULL) "
                "AND (journal_clock_us(available_at)<=? OR journal_clock_us(available_at) IS NULL) "
                "AND (journal_clock_us(visible_at)<=? OR journal_clock_us(visible_at) IS NULL) "
                "GROUP BY position_id ORDER BY last_at DESC, position_id LIMIT ?",
                (_us(cut), _us(cut), _us(cut), bound + 1),
            ).fetchall()
            out["truncated"] = len(rows) > bound
            for row in rows[:bound]:
                child = _base(cut)
                fills = _fills(connection, row["position_id"], cut, child)
                trade = _identity(row["position_id"], fills, child)
                first = next((r for r in fills if r["action"] == "entry"), None)
                original = _public_entry(_original(connection, first, cut, child))
                latest, count = _list_manage(learning_path, row["position_id"], cut, child)
                trade = _public_position(trade, original, latest, event_count=(
                    len(fills) + count if count is not None and not child["truncated"] else None))
                if count is None or child["truncated"]:
                    trade["event_count"] = None
                trade["missing"], trade["errors"] = child["missing"], child["errors"]
                out["trades"].append(trade)
                out["truncated"] |= child["truncated"]
        out["open_positions"] = [r for r in out["trades"] if r["status"] == "open"]
        out["recent_closed"] = [r for r in out["trades"] if r["status"] == "closed"]
        out.update(available=True, reason=None if out["trades"] else "no_visible_trades")
    except (sqlite3.Error, OSError) as exc:
        out["reason"] = "trade_journal_read_failed"
        _problem(out, "runtime", str(exc), error=True)
    out["closed_positions"] = out["recent_closed"]
    out["closed_limit"], out["closed_truncated"] = bound, out["truncated"]
    return _public(out)


def _page_fill_rows(connection, positions, cut: datetime, budget: _PageBudget) -> dict:
    """Batch scan: the archive has no position_id index; avoid one scan per ID.

    Future receipts must not consume the per-position fill bound at an old cut.
    Invalid/unsealed clocks remain candidates for the shared validator.
    """
    result = {row["position_id"]: [] for row in positions}
    marks = ",".join("?" for _ in result)
    rows = connection.execute(
        f"SELECT * FROM shadow_account_fills WHERE position_id IN ({marks}) "
        f"AND {_PAGE_FILL_PREDICATE} ORDER BY rowid", (*result, _us(cut)),
    )
    for row in rows:
        budget.check()
        group = result[row["position_id"]]
        if len(group) <= MAX_FILLS:
            group.append(row)
    return result


def trade_journal_page(runtime_path: Path, *, learning_path: Path | None = None,
                       page: int = 0, page_size: int = 10,
                       as_of: datetime | None = None) -> dict:
    """A replacement page of proven closed trades at a frozen aware UTC cut.

    Order matches trade_journal: latest visible observed_at descending, then
    position_id ascending (binary). Fill arithmetic retains insertion order.
    Reuse returned as_of for every page; page>0 requires it. Invalid inputs raise
    ValueError for the route's HTTP 400. No 100-position history window applies.

    scan_complete means the page AND its next-page witness were determined, not
    that all history was scanned. has_next=None means unknown, never last page.
    total_closed is only populated upon exhaustion of fully verified history.
    A partial page is the proven prefix; unverified positions stop pagination
    instead of silently moving the page borders. No persistent state is written.
    """
    if type(page) is not int or page < 0:
        raise ValueError("page must be a nonnegative integer")
    if type(page_size) is not int or not 1 <= page_size <= MAX_POSITIONS:
        raise ValueError(f"page_size must be an integer between 1 and {MAX_POSITIONS}")
    if page * page_size > 2**63 - 1:
        raise ValueError("page offset exceeds supported integer range")
    if page > 0 and as_of is None:
        raise ValueError("as_of is required for page > 0; reuse the first page snapshot")
    now = _cut(None)
    cut = now if as_of is None else _cut(as_of)
    if cut > now:
        raise ValueError("as_of must not be in the future")
    out = _base(cut)
    out.update(trades=[], open_positions=[], page=page, page_size=page_size,
               has_previous=page > 0, has_next=None, scan_complete=False,
               page_complete=False, total_closed=None, scanned_positions=0)
    budget = _PageBudget()
    offset, closed = page * page_size, 0
    try:
        with _connect(runtime_path, budget=budget) as connection:
            # Stream candidate IDs in one statement, without a history LIMIT or
            # repeated OFFSET sorts. SQLite sorting and all follow-up work share
            # the same deadline/VM bound. Only one bounded batch is held in Python.
            candidates = connection.execute(
                "SELECT position_id, MAX(journal_clock_us(observed_at)) AS last_at "
                f"FROM shadow_account_fills WHERE {_PAGE_FILL_PREDICATE} "
                "GROUP BY position_id ORDER BY last_at DESC, position_id COLLATE BINARY ASC",
                (_us(cut),),
            )
            out["available"] = True
            while not out["scan_complete"]:
                budget.check()
                positions = candidates.fetchmany(_PAGE_BATCH_SIZE)
                if not positions:
                    out.update(scan_complete=True, page_complete=True,
                               has_next=False, total_closed=closed)
                    break
                rows = _page_fill_rows(connection, positions, cut, budget)
                for candidate in positions:
                    budget.check()
                    pid = candidate["position_id"]
                    child = _base(cut)
                    fills = _decode_fills(connection, rows.pop(pid), cut, child, budget=budget)
                    trade = _identity(pid, fills, child)
                    out["scanned_positions"] += 1
                    budget.check()
                    if trade["status"] == "unknown":
                        for key in ("missing", "errors"):
                            out[key].extend({**item, "position_id": pid} for item in child[key])
                        raise _PageIncomplete("closed_history_unverified")
                    if trade["status"] != "closed":
                        continue
                    closed += 1
                    if closed <= offset:
                        continue
                    if closed > offset + page_size:
                        out.update(has_next=True, scan_complete=True, page_complete=True)
                        break
                    first = next((r for r in fills if r["action"] == "entry"), None)
                    original = _public_entry(_original(connection, first, cut, child))
                    budget.check()
                    latest, count = _list_manage(learning_path, pid, cut, child, budget=budget)
                    budget.check()
                    trade = _public_position(trade, original, latest, event_count=(
                        len(fills) + count if count is not None and not child["truncated"] else None))
                    if count is None or child["truncated"]:
                        trade["event_count"] = None
                    trade["missing"], trade["errors"] = child["missing"], child["errors"]
                    out["trades"].append(trade)
                    out["truncated"] |= child["truncated"]
                    out["page_complete"] = len(out["trades"]) == page_size
            out["reason"] = None if out["trades"] else "no_closed_trades_on_page"
    except _PageIncomplete as exc:
        out["reason"] = "journal_scan_incomplete"
        _problem(out, "pagination", str(exc))
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError) as exc:
        out["reason"] = "journal_scan_incomplete"
        _problem(out, "runtime", str(exc), error=True)
    out["truncated"] |= not out["scan_complete"]
    out["closed_positions"] = out["recent_closed"] = out["trades"]
    out["closed_limit"], out["closed_truncated"] = page_size, not out["scan_complete"]
    return _public(out)
