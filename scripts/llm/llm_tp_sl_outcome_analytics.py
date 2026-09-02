#!/usr/bin/env python3
"""Attribute AI Native management actions to later trade outcomes.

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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts._console import configure_utf8_console
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
DEFAULT_ACTION_JOURNAL = Settings.ai_native_actions_path
DEFAULT_TRADE_LOG = Settings.trade_log_path

TP_SL_ACTIONS = {
    "TIGHTEN_SL",
    "TRAIL_LOOSE",
    "TRAIL_TIGHT",
    "EXTEND_HORIZON",
    "DOWNGRADE_HORIZON",
}
MANAGEMENT_ACTIONS = TP_SL_ACTIONS | {
    "PARTIAL_EXIT",
    "FULL_EXIT",
    "ADD_PARTIAL",
    "HEDGE_SMALL",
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
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _round_optional(value: Optional[float], digits: int = 4) -> Optional[float]:
    if value is None:
        return None
    return round(value, digits)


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


def build_trade_windows(trades: Iterable[Mapping[str, Any]]) -> Tuple[List[TradeWindow], List[Dict[str, Any]]]:
    issues: List[Dict[str, Any]] = []
    openers: Dict[str, Mapping[str, Any]] = {}
    closers_by_pair: Dict[str, List[Mapping[str, Any]]] = defaultdict(list)

    for idx, trade in enumerate(trades, start=1):
        trade_id = str(trade.get("id") or "")
        if _is_opener(trade) and trade_id:
            openers[trade_id] = trade
        if _is_closer(trade) and trade.get("pair_id"):
            closers_by_pair[str(trade.get("pair_id"))].append(trade)

    windows: List[TradeWindow] = []
    for trade_id, opener in openers.items():
        open_ts = _parse_ts(opener.get("ts"))
        if open_ts is None:
            issues.append({
                "trade_id": trade_id,
                "issue": "opener_ts_invalid",
            })
            continue
        symbol = str(opener.get("symbol") or "").upper()
        closers = sorted(
            closers_by_pair.get(trade_id, []),
            key=lambda row: _parse_ts(row.get("ts")) or datetime.max.replace(tzinfo=timezone.utc),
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


def _regime_current(action: Mapping[str, Any]) -> str:
    context_meta = action.get("context_meta")
    if not isinstance(context_meta, dict):
        return "unknown"
    regime_meta = context_meta.get("regime_metadata")
    if not isinstance(regime_meta, dict):
        return "unknown"
    current = str(regime_meta.get("current") or "").strip().lower()
    return current or "unknown"


def match_action(action: Mapping[str, Any], windows: Sequence[TradeWindow]) -> Tuple[Optional[TradeWindow], str]:
    symbol = str(action.get("symbol") or "").upper()
    action_ts = _parse_ts(action.get("ts"))
    if action_ts is None:
        return None, "action_ts_invalid"
    candidates = [
        window for window in windows
        if window.symbol == symbol
        and window.open_ts <= action_ts
        and (window.close_ts is None or action_ts <= window.close_ts)
    ]
    if not candidates:
        return None, "no_trade_window"
    candidates.sort(
        key=lambda window: (
            window.close_ts is None,
            window.close_ts or datetime.max.replace(tzinfo=timezone.utc),
            -window.open_ts.timestamp(),
        )
    )
    window = candidates[0]
    if window.closer is None:
        return window, "open_position"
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
        "pnl_pct": _round_optional(pnl_pct),
        "r_multiple": _round_optional(r_multiple),
        "mfe_pct": _round_optional(_safe_float(closer.get("mfe_pct"))),
        "mae_pct": _round_optional(_safe_float(closer.get("mae_pct"))),
        "outcome": _outcome_label(pnl_pct),
    })
    return outcome


def _mean(values: Iterable[Optional[float]]) -> Optional[float]:
    cleaned = [value for value in values if value is not None]
    if not cleaned:
        return None
    return sum(cleaned) / len(cleaned)


def analyze_actions(
    actions: Sequence[Mapping[str, Any]],
    trades: Sequence[Mapping[str, Any]],
    *,
    max_rows: int = 100,
) -> Dict[str, Any]:
    windows, trade_issues = build_trade_windows(trades)
    rows: List[Dict[str, Any]] = []
    unmatched: List[Dict[str, Any]] = []
    stats: Dict[str, Counter] = defaultdict(Counter)
    regime_stats: Dict[str, Counter] = defaultdict(Counter)
    numeric: Dict[str, Dict[str, List[Optional[float]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    regime_numeric: Dict[str, Dict[str, List[Optional[float]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    management_total = 0
    tp_sl_total = 0

    for idx, action in enumerate(actions, start=1):
        action_name = str(action.get("action") or "")
        if action_name not in MANAGEMENT_ACTIONS:
            continue
        regime = _regime_current(action)
        regime_key = f"{action_name}|{regime}"
        management_total += 1
        if action_name in TP_SL_ACTIONS:
            tp_sl_total += 1
        match, match_reason = match_action(action, windows)
        stats[action_name]["total"] += 1
        if bool(action.get("executed")):
            stats[action_name]["executed"] += 1
        if bool(action.get("dry_run")):
            stats[action_name]["dry_run"] += 1
        if bool(action.get("fallback")):
            stats[action_name]["fallback"] += 1
        regime_stats[regime_key]["total"] += 1

        row = {
            "action_index": idx,
            "ts": action.get("ts"),
            "symbol": action.get("symbol"),
            "action": action_name,
            "executed": bool(action.get("executed")),
            "dry_run": bool(action.get("dry_run")),
            "success": bool(action.get("success")),
            "confidence": _round_optional(_safe_float(action.get("confidence"))),
            "params": action.get("params") if isinstance(action.get("params"), dict) else {},
            "broker_meta": action.get("broker_meta")
            if isinstance(action.get("broker_meta"), dict)
            else {},
            "context_meta": action.get("context_meta")
            if isinstance(action.get("context_meta"), dict)
            else {},
            "regime_current": regime,
            "match_reason": match_reason,
        }
        if match is None:
            stats[action_name]["unmatched"] += 1
            regime_stats[regime_key]["unmatched"] += 1
            unmatched.append({
                "action_index": idx,
                "ts": action.get("ts"),
                "symbol": action.get("symbol"),
                "action": action_name,
                "reason": match_reason,
            })
        else:
            outcome = _build_outcome(match)
            row["outcome"] = outcome
            if outcome.get("status") == "open":
                stats[action_name]["open"] += 1
                regime_stats[regime_key]["open"] += 1
            else:
                stats[action_name]["closed"] += 1
                regime_stats[regime_key]["closed"] += 1
                label = str(outcome.get("outcome") or "unknown")
                stats[action_name][label] += 1
                regime_stats[regime_key][label] += 1
                for key in ("pnl_pct", "r_multiple", "mfe_pct", "mae_pct"):
                    numeric[action_name][key].append(_safe_float(outcome.get(key)))
                    regime_numeric[regime_key][key].append(_safe_float(outcome.get(key)))
        if len(rows) < max_rows:
            rows.append(row)

    action_summary: Dict[str, Dict[str, Any]] = {}
    for action_name in sorted(stats):
        item: Dict[str, Any] = dict(stats[action_name])
        for key in ("pnl_pct", "r_multiple", "mfe_pct", "mae_pct"):
            item[f"avg_{key}"] = _round_optional(_mean(numeric[action_name][key]))
        action_summary[action_name] = item

    regime_summary: Dict[str, Dict[str, Any]] = {}
    for regime_key in sorted(regime_stats):
        item = dict(regime_stats[regime_key])
        action_name, regime = regime_key.split("|", 1)
        item["action"] = action_name
        item["regime"] = regime
        for key in ("pnl_pct", "r_multiple", "mfe_pct", "mae_pct"):
            item[f"avg_{key}"] = _round_optional(_mean(regime_numeric[regime_key][key]))
        regime_summary[regime_key] = item

    closed_matches = sum(item.get("closed", 0) for item in stats.values())
    open_matches = sum(item.get("open", 0) for item in stats.values())
    unmatched_count = sum(item.get("unmatched", 0) for item in stats.values())
    return {
        "total_action_records": len(actions),
        "total_trade_records": len(trades),
        "management_actions_analyzed": management_total,
        "tp_sl_actions_analyzed": tp_sl_total,
        "closed_matches": closed_matches,
        "open_matches": open_matches,
        "unmatched_actions": unmatched_count,
        "action_summary": action_summary,
        "regime_summary": regime_summary,
        "rows_returned": len(rows),
        "rows": rows,
        "unmatched": unmatched[:max_rows],
        "issues": trade_issues,
    }


def build_report(
    *,
    action_journal: Path = DEFAULT_ACTION_JOURNAL,
    trade_log: Path = DEFAULT_TRADE_LOG,
    max_rows: int = 100,
) -> Dict[str, Any]:
    loaded_actions = load_jsonl(action_journal)
    loaded_trades = load_json_list(trade_log)
    report = analyze_actions(
        loaded_actions.records,
        loaded_trades.records,
        max_rows=max_rows,
    )
    report["action_journal"] = str(action_journal)
    report["trade_log"] = str(trade_log)
    report["issues"] = loaded_actions.issues + loaded_trades.issues + report["issues"]
    return report


def format_markdown(report: Mapping[str, Any]) -> str:
    lines = [
        "# LLM TP/SL Outcome Analytics",
        "",
        f"- Action journal: `{report['action_journal']}`",
        f"- Trade log: `{report['trade_log']}`",
        f"- Total action records: `{report['total_action_records']}`",
        f"- Management actions analyzed: `{report['management_actions_analyzed']}`",
        f"- TP/SL actions analyzed: `{report['tp_sl_actions_analyzed']}`",
        f"- Closed matches: `{report['closed_matches']}`",
        f"- Open matches: `{report['open_matches']}`",
        f"- Unmatched actions: `{report['unmatched_actions']}`",
        "",
        "## Action Summary",
        "",
    ]
    summary = report.get("action_summary") or {}
    if summary:
        for action, item in summary.items():
            lines.append(
                "- `{}`: total={}, closed={}, open={}, unmatched={}, "
                "win={}, loss={}, avg_pnl_pct={}, avg_r_multiple={}".format(
                    action,
                    item.get("total", 0),
                    item.get("closed", 0),
                    item.get("open", 0),
                    item.get("unmatched", 0),
                    item.get("win", 0),
                    item.get("loss", 0),
                    item.get("avg_pnl_pct"),
                    item.get("avg_r_multiple"),
                )
            )
    else:
        lines.append("- none")
    lines.extend(["", "## Regime Summary", ""])
    regime_summary = report.get("regime_summary") or {}
    if regime_summary:
        for key, item in regime_summary.items():
            lines.append(
                "- `{}`: total={}, closed={}, open={}, unmatched={}, "
                "win={}, loss={}, avg_pnl_pct={}, avg_r_multiple={}".format(
                    key,
                    item.get("total", 0),
                    item.get("closed", 0),
                    item.get("open", 0),
                    item.get("unmatched", 0),
                    item.get("win", 0),
                    item.get("loss", 0),
                    item.get("avg_pnl_pct"),
                    item.get("avg_r_multiple"),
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
        description="Read-only attribution of AI Native TP/SL actions to trade outcomes."
    )
    parser.add_argument("--action-journal", default=str(DEFAULT_ACTION_JOURNAL))
    parser.add_argument("--trade-log", default=str(DEFAULT_TRADE_LOG))
    parser.add_argument("--max-rows", type=int, default=100)
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    parser.add_argument("--strict", action="store_true", help="Exit nonzero when parse issues exist")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_utf8_console()
    args = parse_args(argv or sys.argv[1:])
    report = build_report(
        action_journal=Path(args.action_journal),
        trade_log=Path(args.trade_log),
        max_rows=max(0, int(args.max_rows)),
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_markdown(report), end="")
    return 1 if args.strict and report["issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
