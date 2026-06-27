"""Read-only policy feedback from blocked-opportunity shadow outcomes.

Phase 1 goal:
- keep tier policy conservative
- detect blocked signals that would have worked
- surface promotion candidates for human review and later backtests

This module never mutates execution policy and never submits orders.
"""
from __future__ import annotations

import json
import math
import os
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

# #18: tier 분류 SSOT 위임 — 구 로컬 _BTC/_MAJOR/_symbol_tier 중복 제거(이중구현, alt_gate IMP-055 선례).
# label-preserving 검증됨(classify_symbol_tier ≡ 구 _symbol_tier, 상수값 동일 btc/major_alt/small_alt).
from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)
from engine.observe.market_context.tier import (
    classify_symbol_tier,
    TIER_BTC,
    TIER_MAJOR_ALT,
    TIER_SMALL_ALT,
)

KST = timezone(timedelta(hours=9))
DEFAULT_SHADOW_PATH = Settings.shadow_trades_path  # byte-id

_TIER_SUFFIX = {
    TIER_BTC: "BTC",
    TIER_MAJOR_ALT: "MAJOR",
    TIER_SMALL_ALT: "SMALL",
}
_ENTRY_DEFAULT = {
    TIER_BTC: 55,
    TIER_MAJOR_ALT: 58,
    TIER_SMALL_ALT: 65,
}
_ENTRY_FLOOR = {
    TIER_BTC: 45,
    TIER_MAJOR_ALT: 50,
    TIER_SMALL_ALT: 60,
}
_RVOL_RE = re.compile(r"rvol=([0-9]+(?:\.[0-9]+)?)x", re.IGNORECASE)


def _now_iso() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    return _safe_int(os.getenv(name), default)


def _env_float(name: str, default: float) -> float:
    return _safe_float(os.getenv(name), default)


def _is_blocked_opportunity(row: Mapping[str, Any]) -> bool:
    return (
        row.get("shadow_kind") == "blocked_opportunity"
        or str(row.get("preset_name", "")).startswith("blocked_")
    )


def read_shadow_records(path: Optional[Path] = None, *, limit: int = 5000) -> list[dict[str, Any]]:
    target = path or DEFAULT_SHADOW_PATH
    if not target.exists():
        return []
    rows: list[dict[str, Any]] = []
    with target.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows[-max(1, int(limit)):]


def _closed_pnl_pct(row: Mapping[str, Any]) -> Optional[float]:
    if row.get("status") != "closed":
        return None
    if row.get("would_pnl_pct") is None:
        return None
    return _safe_float(row.get("would_pnl_pct"), 0.0)


def _row_tier(row: Mapping[str, Any]) -> str:
    return str(row.get("tier") or classify_symbol_tier(str(row.get("symbol") or "")))


def _percentile(values: list[float], pct: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * max(0.0, min(100.0, pct)) / 100.0
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return ordered[lo]
    weight = rank - lo
    return ordered[lo] * (1.0 - weight) + ordered[hi] * weight


def _round_optional(value: Optional[float], digits: int = 3) -> Optional[float]:
    return round(float(value), digits) if value is not None else None


def _extract_rvol(row: Mapping[str, Any]) -> Optional[float]:
    reason = str(row.get("block_reason") or "")
    match = _RVOL_RE.search(reason)
    if not match:
        return None
    try:
        return float(match.group(1))
    except (TypeError, ValueError):
        return None


def _top_reason(rows: list[Mapping[str, Any]]) -> str:
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        reason = str(row.get("block_reason") or "")
        if reason:
            counts[reason.split(":", 1)[0]] += 1
    if not counts:
        return ""
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def _candidate_reason(
    *,
    action: str,
    closed: int,
    min_closed: int,
    win_rate: float,
    min_win_rate: float,
    avg_pnl_pct: float,
    min_avg_pnl_pct: float,
) -> str:
    if action == "collect_more":
        return f"needs {max(0, min_closed - closed)} more closed samples"
    if action == "review_candidate":
        return (
            f"closed={closed}, win_rate={win_rate:.1f}%>={min_win_rate:.1f}%, "
            f"avg_pnl={avg_pnl_pct:.3f}%>={min_avg_pnl_pct:.3f}%"
        )
    if action == "keep_block":
        return f"blocked signal still weak: win_rate={win_rate:.1f}%, avg_pnl={avg_pnl_pct:.3f}%"
    return f"observe: win_rate={win_rate:.1f}%, avg_pnl={avg_pnl_pct:.3f}%"


def _group_metrics(
    key: tuple[str, ...],
    rows: list[Mapping[str, Any]],
    *,
    scope: str,
    min_closed: int,
    min_win_rate: float,
    min_avg_pnl_pct: float,
) -> dict[str, Any]:
    closed_rows = [r for r in rows if r.get("status") == "closed"]
    pnls = [p for p in (_closed_pnl_pct(r) for r in rows) if p is not None]
    wins = sum(1 for p in pnls if p > 0)
    losses = sum(1 for p in pnls if p < 0)
    closed = len(closed_rows)
    open_count = sum(1 for r in rows if r.get("status") == "open")
    win_rate = (wins / closed * 100.0) if closed else 0.0
    avg_pnl_pct = (sum(pnls) / len(pnls)) if pnls else 0.0
    total_pnl_pct = sum(pnls)
    tier_counts: dict[str, int] = defaultdict(int)
    close_reasons: dict[str, int] = defaultdict(int)
    side_counts: dict[str, int] = defaultdict(int)
    for row in rows:
        tier_counts[_row_tier(row)] += 1
        side_counts[str(row.get("side") or "unknown").lower()] += 1
        if row.get("close_reason"):
            close_reasons[str(row.get("close_reason"))] += 1

    scores = [_safe_float(r.get("score"), 0.0) for r in rows if r.get("score") is not None]
    rvols = [v for v in (_extract_rvol(r) for r in rows) if v is not None]
    tier = sorted(tier_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if tier_counts else TIER_SMALL_ALT
    if closed < min_closed:
        action = "collect_more"
    elif win_rate >= min_win_rate and avg_pnl_pct >= min_avg_pnl_pct:
        action = "review_candidate"
    elif win_rate < 45.0 or avg_pnl_pct < 0.0:
        action = "keep_block"
    else:
        action = "observe"

    opportunity_score = avg_pnl_pct * math.sqrt(max(1, closed)) * max(0.1, win_rate / 100.0)
    payload = {
        "scope": scope,
        "key": "|".join(key),
        "symbol": key[0] if scope in {"symbol", "symbol_source"} else None,
        "source": key[1] if scope == "symbol_source" and len(key) > 1 else (key[0] if scope == "source" else None),
        "tier": tier,
        "total": len(rows),
        "open": open_count,
        "closed": closed,
        "wins": wins,
        "losses": losses,
        "win_rate": round(win_rate, 1),
        "avg_pnl_pct": round(avg_pnl_pct, 4),
        "total_pnl_pct": round(total_pnl_pct, 4),
        "opportunity_score": round(opportunity_score, 4),
        "tp1_hits": close_reasons.get("would_tp1", 0),
        "sl_hits": close_reasons.get("would_sl", 0),
        "horizon_closes": close_reasons.get("horizon", 0),
        "top_block_reason": _top_reason(rows),
        "side_mix": dict(sorted(side_counts.items())),
        "score_avg": round(sum(scores) / len(scores), 2) if scores else None,
        "score_p25": _round_optional(_percentile(scores, 25), 2),
        "score_p50": _round_optional(_percentile(scores, 50), 2),
        "rvol_min": _round_optional(min(rvols), 3) if rvols else None,
        "rvol_p50": _round_optional(_percentile(rvols, 50), 3),
        "rvol_p75": _round_optional(_percentile(rvols, 75), 3),
        "rvol_max": _round_optional(max(rvols), 3) if rvols else None,
        "action": action,
        "authority": "read_only_no_execution_change",
        "reason": _candidate_reason(
            action=action,
            closed=closed,
            min_closed=min_closed,
            win_rate=win_rate,
            min_win_rate=min_win_rate,
            avg_pnl_pct=avg_pnl_pct,
            min_avg_pnl_pct=min_avg_pnl_pct,
        ),
    }
    if action == "review_candidate" and tier == TIER_SMALL_ALT:
        payload["suggested_experiment"] = "keep live block; run shadow-relaxed small-alt watchlist/backtest"
    elif action == "review_candidate":
        payload["suggested_experiment"] = "review threshold/gate tuning after backtest"
    elif action == "keep_block":
        payload["suggested_experiment"] = "keep current block"
    else:
        payload["suggested_experiment"] = "collect more shadow outcomes"
    return payload


def _experiment_confidence(group: Mapping[str, Any]) -> float:
    closed = _safe_int(group.get("closed"), 0)
    win_rate = _safe_float(group.get("win_rate"), 0.0) / 100.0
    avg_pnl = max(0.0, _safe_float(group.get("avg_pnl_pct"), 0.0))
    sample_component = min(0.25, math.sqrt(max(1, closed)) / 40.0)
    pnl_component = min(0.15, avg_pnl / 2.0)
    return round(min(0.9, 0.35 + sample_component + (win_rate * 0.25) + pnl_component), 2)


def _base_experiment(group: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "policy_authority": "backtest_only_no_live_change",
        "live_policy_change": False,
        "phase": "Phase 2",
        "scope": group.get("scope"),
        "policy_lab_key": group.get("key"),
        "symbol": group.get("symbol"),
        "source": group.get("source"),
        "tier": group.get("tier"),
        "closed": group.get("closed"),
        "win_rate": group.get("win_rate"),
        "avg_pnl_pct": group.get("avg_pnl_pct"),
        "opportunity_score": group.get("opportunity_score"),
        "confidence": _experiment_confidence(group),
        "queue_ready": False,
    }


def _rvol_experiment(group: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    current = _env_float("CRYPTO_SMALL_ALT_VOL_MIN_RVOL", 3.0)
    rvol_p75 = group.get("rvol_p75")
    target = _safe_float(rvol_p75, current - 0.25) if rvol_p75 is not None else current - 0.25
    suggested = max(1.0, min(current - 0.25, target))
    suggested = round(suggested, 2)
    if suggested >= current or suggested <= 0:
        return None
    out = _base_experiment(group)
    out.update({
        "experiment_type": "shadow_relaxed_small_alt_rvol",
        "gate_name": "small_alt_vol_gate",
        "env_var": "CRYPTO_SMALL_ALT_VOL_MIN_RVOL",
        "current_value": current,
        "suggested_value": suggested,
        "queue_ready": True,
        "reasoning": (
            f"Blocked {group.get('symbol') or group.get('key')} {group.get('source')} "
            f"became profitable in shadow; test RVOL floor {current:.2f}->{suggested:.2f} before any live relaxation."
        ),
        "evidence": (
            f"closed={group.get('closed')}, win_rate={group.get('win_rate')}%, "
            f"avg_pnl={group.get('avg_pnl_pct')}%, rvol_p75={group.get('rvol_p75')}"
        ),
    })
    return out


def _entry_min_experiment(group: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    tier = str(group.get("tier") or TIER_SMALL_ALT)
    suffix = _TIER_SUFFIX.get(tier)
    if not suffix:
        return None
    env_var = f"CRYPTO_POLICY_ENTRY_MIN_{suffix}"
    current = _env_int(env_var, _ENTRY_DEFAULT.get(tier, 60))
    floor = _ENTRY_FLOOR.get(tier, 55)
    score_p25 = group.get("score_p25")
    target = int(math.floor(_safe_float(score_p25, current - 2))) if score_p25 is not None else current - 2
    suggested = max(floor, min(current - 2, target))
    if suggested >= current:
        return None
    out = _base_experiment(group)
    out.update({
        "experiment_type": "entry_score_floor_backtest",
        "gate_name": "grade_policy",
        "env_var": env_var,
        "current_value": current,
        "suggested_value": suggested,
        "queue_ready": True,
        "reasoning": (
            f"Grade-policy blocked {group.get('symbol') or group.get('key')} later worked in shadow; "
            f"test entry floor {current}->{suggested} offline only."
        ),
        "evidence": (
            f"closed={group.get('closed')}, win_rate={group.get('win_rate')}%, "
            f"avg_pnl={group.get('avg_pnl_pct')}%, score_p25={group.get('score_p25')}"
        ),
    })
    return out


def build_experiment_suggestions(groups: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Convert review candidates into backtest-only experiment suggestions.

    This function does not enqueue, mutate env vars, or change live policy.
    """
    suggestions: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for group in groups:
        if group.get("action") != "review_candidate":
            continue
        source = str(group.get("source") or "")
        top_reason = str(group.get("top_block_reason") or "")
        suggestion: Optional[dict[str, Any]] = None
        if source == "alt_gate" and top_reason == "small_alt_vol_gate":
            suggestion = _rvol_experiment(group)
        elif source == "grade_policy":
            suggestion = _entry_min_experiment(group)
        else:
            suggestion = _base_experiment(group)
            suggestion.update({
                "experiment_type": f"manual_review_{source or 'unknown'}",
                "gate_name": source or top_reason or "unknown",
                "reasoning": "Positive shadow outcome has no safe one-variable env mapping yet; keep manual review.",
                "evidence": (
                    f"closed={group.get('closed')}, win_rate={group.get('win_rate')}%, "
                    f"avg_pnl={group.get('avg_pnl_pct')}%"
                ),
            })

        if not suggestion:
            continue
        key = (
            str(suggestion.get("env_var") or suggestion.get("gate_name")),
            str(suggestion.get("suggested_value") or "manual"),
            str(suggestion.get("policy_lab_key") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        suggestions.append(suggestion)

    suggestions.sort(key=lambda x: (-_safe_float(x.get("opportunity_score"), 0.0), -_safe_float(x.get("confidence"), 0.0)))
    return suggestions


def _build_groups(rows: list[Mapping[str, Any]], fields: tuple[str, ...]) -> dict[tuple[str, ...], list[Mapping[str, Any]]]:
    groups: dict[tuple[str, ...], list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        key_values = []
        for field in fields:
            if field == "tier":
                key_values.append(_row_tier(row))
            else:
                key_values.append(str(row.get(field) or "unknown").upper() if field == "symbol" else str(row.get(field) or "unknown"))
        groups[tuple(key_values)].append(row)
    return groups


def analyze_blocked_opportunities(
    records: Iterable[Mapping[str, Any]],
    *,
    min_closed: Optional[int] = None,
    min_win_rate: Optional[float] = None,
    min_avg_pnl_pct: Optional[float] = None,
) -> dict[str, Any]:
    min_closed_v = max(1, int(min_closed if min_closed is not None else _env_int("CRYPTO_POLICY_LAB_MIN_CLOSED", 20)))
    min_win_rate_v = float(min_win_rate if min_win_rate is not None else _env_float("CRYPTO_POLICY_LAB_MIN_WIN_RATE", 55.0))
    min_avg_pnl_pct_v = float(
        min_avg_pnl_pct if min_avg_pnl_pct is not None else _env_float("CRYPTO_POLICY_LAB_MIN_AVG_PNL_PCT", 0.15)
    )

    rows = [dict(r) for r in records if _is_blocked_opportunity(r)]
    closed = sum(1 for r in rows if r.get("status") == "closed")
    open_count = sum(1 for r in rows if r.get("status") == "open")
    pnls = [p for p in (_closed_pnl_pct(r) for r in rows) if p is not None]
    wins = sum(1 for p in pnls if p > 0)

    symbol_source = [
        _group_metrics(
            key,
            group,
            scope="symbol_source",
            min_closed=min_closed_v,
            min_win_rate=min_win_rate_v,
            min_avg_pnl_pct=min_avg_pnl_pct_v,
        )
        for key, group in _build_groups(rows, ("symbol", "source")).items()
    ]
    symbol_source.sort(key=lambda x: (x["action"] != "review_candidate", -x["opportunity_score"], -x["closed"], x["key"]))

    by_symbol = [
        _group_metrics(
            key,
            group,
            scope="symbol",
            min_closed=min_closed_v,
            min_win_rate=min_win_rate_v,
            min_avg_pnl_pct=min_avg_pnl_pct_v,
        )
        for key, group in _build_groups(rows, ("symbol",)).items()
    ]
    by_symbol.sort(key=lambda x: (-x["opportunity_score"], -x["closed"], x["key"]))

    by_source = [
        _group_metrics(
            key,
            group,
            scope="source",
            min_closed=min_closed_v,
            min_win_rate=min_win_rate_v,
            min_avg_pnl_pct=min_avg_pnl_pct_v,
        )
        for key, group in _build_groups(rows, ("source",)).items()
    ]
    by_source.sort(key=lambda x: (-x["opportunity_score"], -x["closed"], x["key"]))

    candidates = [g for g in symbol_source if g["action"] == "review_candidate"]
    keep_blocks = [g for g in symbol_source if g["action"] == "keep_block"]
    observe = [g for g in symbol_source if g["action"] in {"observe", "collect_more"}]
    experiment_suggestions = build_experiment_suggestions(candidates)

    next_actions = []
    if not rows:
        next_actions.append("collect blocked small-alt shadow data")
    if candidates:
        next_actions.append("review top candidates and enqueue backtests before live policy changes")
    if open_count:
        next_actions.append("wait for open shadow opportunities to close")
    if not candidates and closed >= min_closed_v:
        next_actions.append("keep current blocks until stronger positive expectancy appears")

    avg_pnl_pct = (sum(pnls) / len(pnls)) if pnls else 0.0
    return {
        "updated_at": _now_iso(),
        "authority": "read_only_no_execution_change",
        "criteria": {
            "min_closed": min_closed_v,
            "min_win_rate": round(min_win_rate_v, 1),
            "min_avg_pnl_pct": round(min_avg_pnl_pct_v, 4),
        },
        "total": len(rows),
        "open": open_count,
        "closed": closed,
        "wins": wins,
        "win_rate": round(wins / closed * 100.0, 1) if closed else 0.0,
        "avg_pnl_pct": round(avg_pnl_pct, 4),
        "candidates": candidates[:12],
        "keep_blocks": sorted(keep_blocks, key=lambda x: (x["avg_pnl_pct"], x["win_rate"], -x["closed"]))[:12],
        "observe": observe[:12],
        "experiment_suggestions": experiment_suggestions[:12],
        "queue_ready_count": sum(1 for s in experiment_suggestions if s.get("queue_ready")),
        "by_symbol": by_symbol[:12],
        "by_source": by_source[:12],
        "next_actions": next_actions,
    }


def load_policy_lab(path: Optional[Path] = None, *, limit: int = 5000) -> dict[str, Any]:
    return analyze_blocked_opportunities(read_shadow_records(path, limit=limit))


__all__ = [
    "analyze_blocked_opportunities",
    "build_experiment_suggestions",
    "load_policy_lab",
    "read_shadow_records",
]
