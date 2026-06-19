"""Queue policy-lab experiments for offline validation.

Phase 2 purpose:
- convert profitable blocked-opportunity shadow findings into backtest queue items
- keep execution policy unchanged until a backtest/manual review approves it
"""
from __future__ import annotations

from typing import Any, Mapping, Optional


def queueable_suggestions(report: Mapping[str, Any], *, min_confidence: float = 0.0) -> list[dict[str, Any]]:
    """Return policy-lab suggestions that are safe to enqueue for backtesting."""
    out: list[dict[str, Any]] = []
    for raw in report.get("experiment_suggestions") or []:
        if not isinstance(raw, Mapping):
            continue
        if not raw.get("queue_ready"):
            continue
        if raw.get("live_policy_change") is not False:
            continue
        if not raw.get("env_var") or raw.get("suggested_value") in (None, ""):
            continue
        try:
            confidence = float(raw.get("confidence", 0.0) or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < min_confidence:
            continue
        out.append(dict(raw))
    return out


def enqueue_policy_lab_experiments(
    report: Mapping[str, Any],
    *,
    min_confidence: float = 0.0,
    source: str = "policy_lab",
) -> list[str]:
    """Push queue-ready policy-lab suggestions into backtest_queue.jsonl.

    This only writes offline experiment queue items. It does not alter env vars,
    risk settings, broker state, or live/testnet execution.
    """
    suggestions = queueable_suggestions(report, min_confidence=min_confidence)
    if not suggestions:
        return []
    from engine.learn.review.backtest_queue import enqueue_batch

    return enqueue_batch(suggestions, source=source)


def load_and_enqueue_policy_lab_experiments(
    *,
    min_confidence: float = 0.0,
    source: str = "policy_lab",
    limit: int = 5000,
    shadow_path: Optional[Any] = None,
) -> dict[str, Any]:
    """Load current policy lab report and enqueue ready suggestions."""
    from engine.infra.policy.shadow_policy_lab import load_policy_lab

    report = load_policy_lab(shadow_path, limit=limit)
    added_ids = enqueue_policy_lab_experiments(
        report,
        min_confidence=min_confidence,
        source=source,
    )
    return {
        "ok": True,
        "added_ids": added_ids,
        "added_count": len(added_ids),
        "queue_ready_count": len(queueable_suggestions(report, min_confidence=min_confidence)),
        "policy_lab": report,
    }


__all__ = [
    "enqueue_policy_lab_experiments",
    "load_and_enqueue_policy_lab_experiments",
    "queueable_suggestions",
]
