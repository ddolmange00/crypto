#!/usr/bin/env python3
"""Summarize bounded LLM entry-parameter decisions.

This is a read-only Phase 3 analysis tool. It never calls a broker, never
changes runtime state, and does not treat observations as promotion evidence by
itself.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENTRY_JOURNAL = ROOT / "data" / "ai_native_entry_params.jsonl"
DEFAULT_TRADE_LOG = ROOT / "data" / "trade_log.json"
DEFAULT_LINKS_JOURNAL = ROOT / "data" / "ai_native_entry_params_links.jsonl"  # IMP-122-B

REQUIRED_FIELDS = {"ts", "symbol", "mode", "applied", "reason"}
APPLIED_REQUIRED_FIELDS = {
    "confidence",
    "raw_params",
    "clamped_params",
    "old_levels",
    "new_levels",
}


@dataclass(frozen=True)
class LoadedRecords:
    records: List[Dict[str, Any]]
    issues: List[Dict[str, Any]]


@dataclass(frozen=True)
class TradeWindow:
    symbol: str
    opener: Mapping[str, Any]
    open_ts: datetime
    closer: Optional[Mapping[str, Any]]
    close_ts: Optional[datetime]


def _parse_ts(value: object) -> Optional[datetime]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _safe_float(value: object) -> Optional[float]:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(out) or math.isinf(out):
        return None
    return out


def _round_optional(value: Optional[float], digits: int = 4) -> Optional[float]:
    if value is None:
        return None
    return round(value, digits)


def _mean(values: Iterable[Optional[float]]) -> Optional[float]:
    cleaned = [value for value in values if value is not None]
    if not cleaned:
        return None
    return sum(cleaned) / len(cleaned)


def _percentile(values: Iterable[Optional[float]], pct: float) -> Optional[float]:
    cleaned = sorted(value for value in values if value is not None)
    if not cleaned:
        return None
    if len(cleaned) == 1:
        return cleaned[0]
    rank = (len(cleaned) - 1) * pct
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return cleaned[lo]
    weight = rank - lo
    return cleaned[lo] * (1.0 - weight) + cleaned[hi] * weight


def load_jsonl(path: Path) -> LoadedRecords:
    records: List[Dict[str, Any]] = []
    issues: List[Dict[str, Any]] = []
    if not path.exists():
        return LoadedRecords(records, [{
            "path": str(path),
            "line": 0,
            "issue": "missing_file",
        }])
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return LoadedRecords(records, [{
            "path": str(path),
            "line": 0,
            "issue": "read_error",
            "detail": str(exc),
        }])
    for line_no, raw in enumerate(lines, start=1):
        if not raw.strip():
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            issues.append({
                "path": str(path),
                "line": line_no,
                "issue": "malformed_json",
                "detail": str(exc),
            })
            continue
        if not isinstance(payload, dict):
            issues.append({
                "path": str(path),
                "line": line_no,
                "issue": "non_object_record",
            })
            continue
        records.append(payload)
    return LoadedRecords(records, issues)


def load_json_list(path: Path) -> LoadedRecords:
    if not path.exists():
        return LoadedRecords([], [{
            "path": str(path),
            "line": 0,
            "issue": "missing_file",
        }])
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return LoadedRecords([], [{
            "path": str(path),
            "line": 0,
            "issue": "read_or_parse_error",
            "detail": str(exc),
        }])
    if not isinstance(payload, list):
        return LoadedRecords([], [{
            "path": str(path),
            "line": 0,
            "issue": "top_level_not_list",
        }])
    records: List[Dict[str, Any]] = []
    issues: List[Dict[str, Any]] = []
    for idx, item in enumerate(payload, start=1):
        if isinstance(item, dict):
            records.append(item)
        else:
            issues.append({
                "path": str(path),
                "line": idx,
                "issue": "non_object_record",
            })
    return LoadedRecords(records, issues)


def validate_records(records: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    for idx, record in enumerate(records, start=1):
        missing = sorted(REQUIRED_FIELDS - set(record))
        if missing:
            issues.append({"line": idx, "issue": "missing_fields", "fields": missing})
        if _parse_ts(record.get("ts")) is None:
            issues.append({"line": idx, "issue": "invalid_ts", "value": record.get("ts")})
        if bool(record.get("applied")):
            applied_missing = sorted(APPLIED_REQUIRED_FIELDS - set(record))
            if applied_missing:
                issues.append({
                    "line": idx,
                    "issue": "applied_missing_fields",
                    "fields": applied_missing,
                })
        confidence = record.get("confidence")
        if confidence is not None:
            value = _safe_float(confidence)
            if value is None:
                issues.append({
                    "line": idx,
                    "issue": "invalid_confidence",
                    "value": confidence,
                })
            elif value < 0.0 or value > 1.0:
                issues.append({
                    "line": idx,
                    "issue": "confidence_out_of_range",
                    "value": value,
                })
    return issues


def _is_opener(trade: Mapping[str, Any]) -> bool:
    side = str(trade.get("side") or "").upper()
    direction = str(trade.get("direction") or "").upper()
    return (direction == "LONG" and side == "BUY") or (
        direction == "SHORT" and side == "SELL"
    )


def _is_closer(trade: Mapping[str, Any]) -> bool:
    side = str(trade.get("side") or "").upper()
    direction = str(trade.get("direction") or "").upper()
    return (direction == "LONG" and side == "SELL") or (
        direction == "SHORT" and side == "BUY"
    )


def build_trade_windows(
    trades: Iterable[Mapping[str, Any]],
) -> Tuple[List[TradeWindow], List[Dict[str, Any]]]:
    issues: List[Dict[str, Any]] = []
    openers: Dict[str, Mapping[str, Any]] = {}
    closers_by_pair: Dict[str, List[Mapping[str, Any]]] = defaultdict(list)

    for trade in trades:
        trade_id = str(trade.get("id") or "")
        if _is_opener(trade) and trade_id:
            openers[trade_id] = trade
        if _is_closer(trade) and trade.get("pair_id"):
            closers_by_pair[str(trade.get("pair_id"))].append(trade)

    windows: List[TradeWindow] = []
    for trade_id, opener in openers.items():
        open_ts = _parse_ts(opener.get("ts"))
        if open_ts is None:
            issues.append({"trade_id": trade_id, "issue": "opener_ts_invalid"})
            continue
        symbol = str(opener.get("symbol") or "").upper()
        closers = sorted(
            closers_by_pair.get(trade_id, []),
            key=lambda row: _parse_ts(row.get("ts"))
            or datetime.max.replace(tzinfo=timezone.utc),
        )
        if closers:
            for closer in closers:
                close_ts = _parse_ts(closer.get("ts"))
                if close_ts is None:
                    issues.append({
                        "trade_id": trade_id,
                        "close_id": closer.get("id"),
                        "issue": "closer_ts_invalid",
                    })
                    continue
                windows.append(TradeWindow(symbol, opener, open_ts, closer, close_ts))
        else:
            windows.append(TradeWindow(symbol, opener, open_ts, None, None))
    windows.sort(key=lambda item: item.open_ts)
    return windows, issues


def _compute_pnl_pct(opener: Mapping[str, Any], closer: Mapping[str, Any]) -> Optional[float]:
    existing = _safe_float(closer.get("pnl_pct"))
    if existing is not None:
        return existing
    entry = _safe_float(opener.get("price"))
    exit_price = _safe_float(closer.get("price"))
    qty = _safe_float(opener.get("qty")) or 0.0
    if entry is None or exit_price is None or entry <= 0:
        return None
    if str(opener.get("direction") or "").upper() == "LONG":
        gross = (exit_price - entry) * qty
    else:
        gross = (entry - exit_price) * qty
    fee = (_safe_float(opener.get("fee")) or 0.0) + (_safe_float(closer.get("fee")) or 0.0)
    notional = entry * qty if qty > 0 else entry
    if notional <= 0:
        return None
    return (gross - fee) / notional * 100.0


def _compute_r_multiple(opener: Mapping[str, Any], closer: Mapping[str, Any]) -> Optional[float]:
    existing = _safe_float(closer.get("r_multiple"))
    if existing is not None:
        return existing
    # IMP-297: strategy_r basis — 초기 진입가·초기 SL 우선(불변), 없으면 구레코드 fallback.
    entry = _safe_float(opener.get("initial_entry_price")) or _safe_float(opener.get("price"))
    exit_price = _safe_float(closer.get("price"))
    stop_loss = _safe_float(opener.get("initial_stop_loss")) or _safe_float(opener.get("stop_loss"))
    if entry is None or exit_price is None or stop_loss is None:
        return None
    risk = abs(entry - stop_loss)
    if risk <= 0:
        return None
    if str(opener.get("direction") or "").upper() == "LONG":
        return (exit_price - entry) / risk
    if str(opener.get("direction") or "").upper() == "SHORT":
        return (entry - exit_price) / risk
    return None


def _outcome_label(pnl_pct: Optional[float]) -> str:
    if pnl_pct is None:
        return "unknown"
    if pnl_pct > 0:
        return "win"
    if pnl_pct < 0:
        return "loss"
    return "breakeven"


def load_links_index(path: Path) -> Dict[Tuple[str, str], str]:
    """IMP-122-B: load decision↔trade_id links journal into {(decision_ts, symbol): trade_id}.

    Returns an empty dict when the file is missing or unreadable so callers
    transparently fall back to time-window matching (legacy behaviour).
    """
    index: Dict[Tuple[str, str], str] = {}
    if not path.exists():
        return index
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                ts = str(row.get("decision_ts") or "")
                sym = str(row.get("symbol") or "").upper()
                tid = str(row.get("trade_id") or "")
                if ts and sym and tid:
                    index[(ts, sym)] = tid
    except Exception:  # noqa: BLE001
        return {}
    return index


def match_applied_entry(
    decision: Mapping[str, Any],
    windows: Sequence[TradeWindow],
    *,
    max_entry_lag_sec: int,
    links_index: Optional[Mapping[Tuple[str, str], str]] = None,
) -> Tuple[Optional[TradeWindow], str]:
    symbol = str(decision.get("symbol") or "").upper()
    decision_ts = _parse_ts(decision.get("ts"))
    if decision_ts is None:
        return None, "decision_ts_invalid"

    # IMP-122-B: try explicit link first (LLM decision ↔ trade-log entry ID).
    # Falls back to time-window matching when no link is recorded or when a
    # stale runtime wrote a broker/order ID that is not present in trade_log.
    linked_trade_id_missing = False
    if links_index:
        linked_trade_id = links_index.get((str(decision.get("ts") or ""), symbol))
        if linked_trade_id:
            for window in windows:
                if (window.symbol == symbol
                        and str(window.opener.get("id") or "") == linked_trade_id):
                    if window.closer is None:
                        return window, "linked_open_position"
                    return window, "linked_closed_position"
            # Link recorded but trade row not visible. Older runtimes can write
            # broker order IDs here, so keep the fact visible but still recover
            # attribution through the bounded time window below.
            linked_trade_id_missing = True

    deadline = decision_ts + timedelta(seconds=max(0, int(max_entry_lag_sec)))
    candidates = [
        window for window in windows
        if window.symbol == symbol
        and decision_ts <= window.open_ts <= deadline
    ]
    if not candidates:
        if linked_trade_id_missing:
            return None, "linked_trade_id_not_found"
        return None, "no_entry_after_decision"
    candidates.sort(key=lambda window: window.open_ts)
    window = candidates[0]
    if window.closer is None:
        if linked_trade_id_missing:
            return window, "linked_trade_id_not_found_time_window_open"
        return window, "open_position"
    if linked_trade_id_missing:
        return window, "linked_trade_id_not_found_time_window_closed"
    return window, "closed_position"


def _build_outcome(window: TradeWindow) -> Dict[str, Any]:
    opener = window.opener
    closer = window.closer
    outcome: Dict[str, Any] = {
        "entry_id": opener.get("id"),
        "entry_ts": opener.get("ts"),
        "entry_price": opener.get("price"),
        "direction": opener.get("direction"),
        "signal": opener.get("signal"),
        "mode": opener.get("mode"),
        "initial_stop_loss": opener.get("stop_loss"),
        "initial_tp1": opener.get("tp1"),
        "initial_tp2": opener.get("tp2"),
    }
    if closer is None:
        outcome["status"] = "open"
        return outcome

    pnl_pct = _compute_pnl_pct(opener, closer)
    r_multiple = _compute_r_multiple(opener, closer)
    outcome.update({
        "status": "closed",
        "close_id": closer.get("id"),
        "close_ts": closer.get("ts"),
        "close_price": closer.get("price"),
        "close_note": closer.get("note"),
        "exit_reason": closer.get("exit_reason"),
        "pnl_pct": _round_optional(pnl_pct),
        "r_multiple": _round_optional(r_multiple),
        "mfe_pct": _round_optional(_safe_float(closer.get("mfe_pct"))),
        "mae_pct": _round_optional(_safe_float(closer.get("mae_pct"))),
        "outcome": _outcome_label(pnl_pct),
    })
    return outcome


def _latency(record: Mapping[str, Any]) -> Optional[float]:
    meta = record.get("llm_meta")
    if not isinstance(meta, Mapping):
        return None
    return _safe_float(meta.get("latency_ms"))


def _fallback_reason(record: Mapping[str, Any]) -> Optional[str]:
    meta = record.get("llm_meta")
    if not isinstance(meta, Mapping):
        return None
    value = meta.get("fallback_reason")
    if value is None:
        return None
    return str(value)


def _status_hint(report: Mapping[str, Any]) -> str:
    if report.get("applied_true", 0):
        return "applied_records_ready_for_outcome_review"
    parsed = report.get("llm_parsed", 0)
    total = report.get("total_decisions", 0)
    if total and parsed:
        return "llm_path_alive_but_no_applied_adjustment"
    if total:
        return "llm_unavailable_only"
    return "no_decisions"


def analyze_entry_params(
    decisions: Sequence[Mapping[str, Any]],
    trades: Sequence[Mapping[str, Any]],
    *,
    max_rows: int = 100,
    max_entry_lag_sec: int = 300,
    links_index: Optional[Mapping[Tuple[str, str], str]] = None,
) -> Dict[str, Any]:
    windows, trade_issues = build_trade_windows(trades)
    reasons = Counter(str(record.get("reason") or "") for record in decisions)
    symbols = Counter(str(record.get("symbol") or "").upper() for record in decisions)
    modes = Counter(str(record.get("mode") or "") for record in decisions)
    fallback_reasons = Counter(
        reason for reason in (_fallback_reason(record) for record in decisions)
        if reason
    )
    parsed_records = [
        record for record in decisions
        if isinstance(record.get("parsed"), Mapping)
        or (isinstance(record.get("llm_meta"), Mapping)
            and record["llm_meta"].get("fallback_reason") is None)
    ]
    applied_records = [record for record in decisions if bool(record.get("applied"))]
    confidence_values = [_safe_float(record.get("confidence")) for record in decisions]
    latency_values = [_latency(record) for record in decisions]

    reason_latency: Dict[str, List[Optional[float]]] = defaultdict(list)
    for record in decisions:
        reason_latency[str(record.get("reason") or "")].append(_latency(record))

    applied_rows: List[Dict[str, Any]] = []
    unmatched_applied: List[Dict[str, Any]] = []
    outcome_counts = Counter()
    outcome_numeric: Dict[str, List[Optional[float]]] = defaultdict(list)
    for idx, decision in enumerate(decisions, start=1):
        if not bool(decision.get("applied")):
            continue
        match, match_reason = match_applied_entry(
            decision,
            windows,
            max_entry_lag_sec=max_entry_lag_sec,
            links_index=links_index,
        )
        row: Dict[str, Any] = {
            "decision_index": idx,
            "ts": decision.get("ts"),
            "symbol": decision.get("symbol"),
            "confidence": _round_optional(_safe_float(decision.get("confidence"))),
            "reason": decision.get("reason"),
            "clamped_params": decision.get("clamped_params")
            if isinstance(decision.get("clamped_params"), Mapping)
            else {},
            "old_levels": decision.get("old_levels")
            if isinstance(decision.get("old_levels"), Mapping)
            else {},
            "new_levels": decision.get("new_levels")
            if isinstance(decision.get("new_levels"), Mapping)
            else {},
            "match_reason": match_reason,
        }
        if match is None:
            unmatched_applied.append({
                "decision_index": idx,
                "ts": decision.get("ts"),
                "symbol": decision.get("symbol"),
                "reason": match_reason,
            })
        else:
            outcome = _build_outcome(match)
            row["outcome"] = outcome
            outcome_counts[str(outcome.get("status") or "unknown")] += 1
            if outcome.get("status") == "closed":
                label = str(outcome.get("outcome") or "unknown")
                outcome_counts[label] += 1
                for key in ("pnl_pct", "r_multiple", "mfe_pct", "mae_pct"):
                    outcome_numeric[key].append(_safe_float(outcome.get(key)))
        if len(applied_rows) < max_rows:
            applied_rows.append(row)

    reason_summary = {
        reason: {
            "count": count,
            "avg_latency_ms": _round_optional(_mean(reason_latency[reason]), 1),
            "p95_latency_ms": _round_optional(_percentile(reason_latency[reason], 0.95), 1),
        }
        for reason, count in sorted(reasons.items())
    }
    latest_ts_values = [_parse_ts(record.get("ts")) for record in decisions]
    latest_ts_values = [dt for dt in latest_ts_values if dt is not None]
    report: Dict[str, Any] = {
        "total_decisions": len(decisions),
        "applied_true": len(applied_records),
        "applied_false": len(decisions) - len(applied_records),
        "llm_parsed": len(parsed_records),
        "llm_unavailable": reasons.get("llm_unavailable", 0),
        "latest_ts": max(latest_ts_values).isoformat() if latest_ts_values else None,
        "symbols": dict(sorted(symbols.items())),
        "modes": dict(sorted(modes.items())),
        "reasons": dict(sorted(reasons.items())),
        "fallback_reasons": dict(sorted(fallback_reasons.items())),
        "reason_summary": reason_summary,
        "confidence": {
            "avg": _round_optional(_mean(confidence_values)),
            "p50": _round_optional(_percentile(confidence_values, 0.50)),
            "p95": _round_optional(_percentile(confidence_values, 0.95)),
        },
        "latency_ms": {
            "avg": _round_optional(_mean(latency_values), 1),
            "p50": _round_optional(_percentile(latency_values, 0.50), 1),
            "p95": _round_optional(_percentile(latency_values, 0.95), 1),
        },
        "applied_outcomes": {
            "matched_closed": outcome_counts.get("closed", 0),
            "matched_open": outcome_counts.get("open", 0),
            "unmatched": len(unmatched_applied),
            "win": outcome_counts.get("win", 0),
            "loss": outcome_counts.get("loss", 0),
            "avg_pnl_pct": _round_optional(_mean(outcome_numeric["pnl_pct"])),
            "avg_r_multiple": _round_optional(_mean(outcome_numeric["r_multiple"])),
            "avg_mfe_pct": _round_optional(_mean(outcome_numeric["mfe_pct"])),
            "avg_mae_pct": _round_optional(_mean(outcome_numeric["mae_pct"])),
        },
        "applied_rows_returned": len(applied_rows),
        "applied_rows": applied_rows,
        "unmatched_applied": unmatched_applied[:max_rows],
        "issues": validate_records(decisions) + trade_issues,
    }
    report["status_hint"] = _status_hint(report)
    return report


def build_report(
    *,
    entry_journal: Path = DEFAULT_ENTRY_JOURNAL,
    trade_log: Path = DEFAULT_TRADE_LOG,
    links_journal: Path = DEFAULT_LINKS_JOURNAL,
    max_rows: int = 100,
    max_entry_lag_sec: int = 300,
) -> Dict[str, Any]:
    loaded_decisions = load_jsonl(entry_journal)
    loaded_trades = load_json_list(trade_log)
    links_index = load_links_index(links_journal)  # IMP-122-B
    report = analyze_entry_params(
        loaded_decisions.records,
        loaded_trades.records,
        max_rows=max_rows,
        max_entry_lag_sec=max_entry_lag_sec,
        links_index=links_index,
    )
    report["entry_journal"] = str(entry_journal)
    report["trade_log"] = str(trade_log)
    report["links_journal"] = str(links_journal)
    report["links_loaded"] = len(links_index)
    report["max_entry_lag_sec"] = int(max_entry_lag_sec)
    report["issues"] = loaded_decisions.issues + loaded_trades.issues + report["issues"]
    return report


def format_markdown(report: Mapping[str, Any]) -> str:
    lines = [
        "# LLM Entry Parameter Analytics",
        "",
        f"- Entry journal: `{report['entry_journal']}`",
        f"- Trade log: `{report['trade_log']}`",
        f"- Total decisions: `{report['total_decisions']}`",
        f"- Applied true: `{report['applied_true']}`",
        f"- Applied false: `{report['applied_false']}`",
        f"- LLM parsed/available: `{report['llm_parsed']}`",
        f"- LLM unavailable: `{report['llm_unavailable']}`",
        f"- Latest record: `{report['latest_ts']}`",
        f"- Status: `{report['status_hint']}`",
        "",
        "## Reasons",
        "",
    ]
    reason_summary = report.get("reason_summary") or {}
    if reason_summary:
        for reason, item in reason_summary.items():
            lines.append(
                "- `{}`: count={}, avg_latency_ms={}, p95_latency_ms={}".format(
                    reason,
                    item.get("count", 0),
                    item.get("avg_latency_ms"),
                    item.get("p95_latency_ms"),
                )
            )
    else:
        lines.append("- none")

    lines.extend(["", "## Symbols", ""])
    symbols = report.get("symbols") or {}
    if symbols:
        for symbol, count in symbols.items():
            lines.append(f"- `{symbol}`: {count}")
    else:
        lines.append("- none")

    latency = report.get("latency_ms") or {}
    confidence = report.get("confidence") or {}
    lines.extend([
        "",
        "## Latency / Confidence",
        "",
        f"- Latency avg/p50/p95 ms: `{latency.get('avg')}` / `{latency.get('p50')}` / `{latency.get('p95')}`",
        f"- Confidence avg/p50/p95: `{confidence.get('avg')}` / `{confidence.get('p50')}` / `{confidence.get('p95')}`",
        "",
        "## Applied Outcome Summary",
        "",
    ])
    outcomes = report.get("applied_outcomes") or {}
    lines.append(
        "- closed={}, open={}, unmatched={}, win={}, loss={}, avg_pnl_pct={}, avg_r_multiple={}".format(
            outcomes.get("matched_closed", 0),
            outcomes.get("matched_open", 0),
            outcomes.get("unmatched", 0),
            outcomes.get("win", 0),
            outcomes.get("loss", 0),
            outcomes.get("avg_pnl_pct"),
            outcomes.get("avg_r_multiple"),
        )
    )

    rows = report.get("applied_rows") or []
    lines.extend(["", "## Applied Rows", ""])
    if rows:
        for row in rows:
            lines.append(
                "- `{}` `{}` confidence={} match={}".format(
                    row.get("ts"),
                    row.get("symbol"),
                    row.get("confidence"),
                    row.get("match_reason"),
                )
            )
    else:
        lines.append("- none")

    lines.extend(["", "## Issues", ""])
    issues = report.get("issues") or []
    if issues:
        for issue in issues:
            lines.append(f"- `{issue.get('issue')}` {issue}")
    else:
        lines.append("- none")
    return "\n".join(lines) + "\n"


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read-only analytics for bounded LLM entry-parameter decisions."
    )
    parser.add_argument("--entry-journal", default=str(DEFAULT_ENTRY_JOURNAL))
    parser.add_argument("--trade-log", default=str(DEFAULT_TRADE_LOG))
    parser.add_argument("--links-journal", default=str(DEFAULT_LINKS_JOURNAL),
                        help="IMP-122-B: append-only decision↔trade_id links")
    parser.add_argument("--max-rows", type=int, default=100)
    parser.add_argument("--max-entry-lag-sec", type=int, default=300)
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    parser.add_argument("--strict", action="store_true", help="Exit nonzero when parse or schema issues exist")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    report = build_report(
        entry_journal=Path(args.entry_journal),
        trade_log=Path(args.trade_log),
        links_journal=Path(args.links_journal),
        max_rows=max(0, int(args.max_rows)),
        max_entry_lag_sec=max(0, int(args.max_entry_lag_sec)),
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_markdown(report), end="")
    return 1 if args.strict and report["issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
