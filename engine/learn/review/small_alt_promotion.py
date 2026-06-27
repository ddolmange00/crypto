"""Phase 2-E small-alt promotion workflow.

This module is ledger-only. It connects shadow winners to offline backtest
queue items, records reviewed candidates, and records manual approval without
editing env vars, runtime policy, broker state, or execution settings.
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Mapping, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D-2)
from engine.time_utils import iso_now_kst

logger = logging.getLogger("crypto.engine.learn.review.small_alt_promotion")

_PROMOTION_PATH = Settings.small_alt_promotions_path  # 경로 SSOT (DATA_LAYER §5-D-2)
_WORKFLOW = "small_alt_promotion_v1"
_AUTHORITY = "review_only_no_execution_or_policy_change"


def _now_iso() -> str:
    return iso_now_kst()


def _read_all() -> list[dict[str, Any]]:
    if not _PROMOTION_PATH.exists():
        return []
    out: list[dict[str, Any]] = []
    try:
        with _PROMOTION_PATH.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError as exc:
        logger.warning("[small_alt_promotion] read fail: %s", exc)
    return out


def _write_all(items: list[Mapping[str, Any]]) -> bool:
    try:
        _PROMOTION_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _PROMOTION_PATH.open("w", encoding="utf-8") as fh:
            for item in items:
                fh.write(json.dumps(dict(item), ensure_ascii=False, default=str) + "\n")
        return True
    except OSError as exc:
        logger.warning("[small_alt_promotion] write fail: %s", exc)
        return False


def _stable_id(*parts: Any) -> str:
    raw = "|".join(str(p or "") for p in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _promotion_key(item: Mapping[str, Any]) -> str:
    return "|".join(
        str(item.get(k) or "")
        for k in (
            "policy_lab_key",
            "experiment_type",
            "gate_name",
            "env_var",
            "suggested_value",
        )
    )


def _base_record(stage: str, source: Mapping[str, Any]) -> dict[str, Any]:
    key = _promotion_key(source)
    return {
        "id": _stable_id(_WORKFLOW, stage, key),
        "ts": _now_iso(),
        "workflow": _WORKFLOW,
        "stage": stage,
        "promotion_key": key,
        "authority": _AUTHORITY,
        "symbol": source.get("symbol"),
        "source": source.get("source"),
        "tier": source.get("tier"),
        "policy_lab_key": source.get("policy_lab_key"),
        "experiment_type": source.get("experiment_type"),
        "gate_name": source.get("gate_name"),
        "env_var": source.get("env_var"),
        "current_value": source.get("current_value"),
        "suggested_value": source.get("suggested_value"),
        "confidence": source.get("confidence"),
        "live_policy_change": False,
        "policy_relaxation_applied": False,
        "execution_boundary": "offline_review_only",
    }


def _append_unique(record: Mapping[str, Any]) -> tuple[str, bool]:
    items = _read_all()
    record_id = str(record.get("id") or "")
    if not record_id:
        return "", False
    for item in items:
        if item.get("id") == record_id:
            return record_id, False
    items.append(dict(record))
    if not _write_all(items):
        return "", False
    return record_id, True


def _matching_queue_item(suggestion: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    from engine.learn.review import backtest_queue

    wanted_env = suggestion.get("env_var")
    wanted_value = str(suggestion.get("suggested_value"))
    wanted_key = str(suggestion.get("policy_lab_key") or "")
    wanted_type = str(suggestion.get("experiment_type") or "")
    for item in reversed(backtest_queue.list_all(limit=10000)):
        if item.get("env_var") != wanted_env:
            continue
        if str(item.get("suggested_value")) != wanted_value:
            continue
        if wanted_key and str(item.get("policy_lab_key") or "") != wanted_key:
            continue
        if wanted_type and str(item.get("experiment_type") or "") != wanted_type:
            continue
        return item
    return None


def _small_alt_queueable(report: Mapping[str, Any], *, min_confidence: float = 0.0) -> list[dict[str, Any]]:
    from engine.learn.review.policy_experiment_queue import queueable_suggestions

    out: list[dict[str, Any]] = []
    for suggestion in queueable_suggestions(report, min_confidence=min_confidence):
        if str(suggestion.get("tier") or "") != "small_alt":
            continue
        if suggestion.get("live_policy_change") is not False:
            continue
        out.append(dict(suggestion))
    return out


def queue_shadow_winner_experiments(
    report: Optional[Mapping[str, Any]] = None,
    *,
    min_confidence: float = 0.0,
    source: str = "policy_lab",
    limit: int = 5000,
    shadow_path: Optional[Any] = None,
) -> dict[str, Any]:
    """Record shadow winners and enqueue their backtest-only experiments.

    No live/testnet execution policy is changed. The output is intended for
    review surfaces such as Telegram commands and session reports.
    """
    if report is None:
        from engine.infra.policy.shadow_policy_lab import load_policy_lab

        report = load_policy_lab(shadow_path, limit=limit)

    suggestions = _small_alt_queueable(report, min_confidence=min_confidence)
    shadow_winner_ids: list[str] = []
    queued_ids: list[str] = []
    existing_queue_ids: list[str] = []
    promotion_record_ids: list[str] = []
    skipped: list[dict[str, Any]] = []

    from engine.learn.review import backtest_queue

    for suggestion in suggestions:
        winner = _base_record("shadow_winner", suggestion)
        winner.update({
            "status": "shadow_winner",
            "shadow_evidence": {
                "closed": suggestion.get("closed"),
                "win_rate": suggestion.get("win_rate"),
                "avg_pnl_pct": suggestion.get("avg_pnl_pct"),
                "opportunity_score": suggestion.get("opportunity_score"),
                "evidence": suggestion.get("evidence"),
                "reasoning": suggestion.get("reasoning"),
            },
            "approval_required": True,
            "next_required_stage": "backtest_queue",
        })
        winner_id, _created = _append_unique(winner)
        if winner_id:
            shadow_winner_ids.append(winner_id)
            promotion_record_ids.append(winner_id)

        queue_id = backtest_queue.enqueue(suggestion, source=source)
        existing = None if queue_id else _matching_queue_item(suggestion)
        if queue_id:
            queued_ids.append(queue_id)
        elif existing:
            queue_id = str(existing.get("id") or "")
            if queue_id:
                existing_queue_ids.append(queue_id)
        else:
            skipped.append({
                "promotion_key": _promotion_key(suggestion),
                "reason": "backtest_queue_write_or_validation_failed",
            })
            continue

        queued = _base_record("backtest_queued", suggestion)
        queued.update({
            "status": "backtest_queued",
            "backtest_queue_id": queue_id,
            "backtest_queue_status": "pending" if queue_id in queued_ids else existing.get("status"),
            "approval_required": True,
            "next_required_stage": "reviewed_candidate",
        })
        queued_id, _created = _append_unique(queued)
        if queued_id:
            promotion_record_ids.append(queued_id)

    return {
        "ok": True,
        "authority": _AUTHORITY,
        "queue_ready_count": len(suggestions),
        "shadow_winner_ids": shadow_winner_ids,
        "queued_ids": queued_ids,
        "existing_queue_ids": existing_queue_ids,
        "promotion_record_ids": promotion_record_ids,
        "skipped": skipped,
        "policy_lab": report,
    }


def create_reviewed_candidate_from_backtest(
    queue_item: Mapping[str, Any],
    *,
    reviewer: str,
    decision: str,
    notes: str = "",
) -> Optional[str]:
    """Record a human-reviewed promotion candidate from a completed backtest."""
    decision_v = str(decision or "").strip().lower()
    if decision_v not in {"candidate", "reject"}:
        return None
    if not reviewer:
        return None
    if not isinstance(queue_item, Mapping):
        return None
    if queue_item.get("status") != "done":
        return None
    result = queue_item.get("result")
    if not isinstance(result, Mapping):
        return None
    if str(queue_item.get("tier") or "") != "small_alt":
        return None
    if queue_item.get("live_policy_change") is not False:
        return None

    record = _base_record("reviewed_candidate", queue_item)
    awaiting_approval = decision_v == "candidate"
    record.update({
        "id": _stable_id(_WORKFLOW, "reviewed_candidate", _promotion_key(queue_item), decision_v),
        "status": "awaiting_manual_approval" if awaiting_approval else "rejected",
        "backtest_queue_id": queue_item.get("id"),
        "backtest_result": dict(result),
        "review_decision": decision_v,
        "reviewer": str(reviewer),
        "review_notes": str(notes or ""),
        "approval_required": awaiting_approval,
        "manual_approval_status": "required" if awaiting_approval else "not_applicable",
        "policy_relaxation_allowed": False,
        "next_required_stage": "manual_approval" if awaiting_approval else "none",
    })
    record_id, _created = _append_unique(record)
    return record_id or None


def record_manual_approval(
    reviewed_candidate_id: str,
    *,
    approver: str,
    approval_note: str,
) -> Optional[str]:
    """Record manual approval without applying any policy change."""
    if not reviewed_candidate_id or not approver or not approval_note:
        return None
    records = _read_all()
    candidate = next(
        (
            item for item in records
            if item.get("id") == reviewed_candidate_id
            and item.get("stage") == "reviewed_candidate"
            and item.get("status") == "awaiting_manual_approval"
        ),
        None,
    )
    if candidate is None:
        return None

    record = _base_record("manual_approval", candidate)
    record.update({
        "id": _stable_id(_WORKFLOW, "manual_approval", reviewed_candidate_id),
        "status": "manual_approved_no_policy_change",
        "reviewed_candidate_id": reviewed_candidate_id,
        "approved_by": str(approver),
        "approval_note": str(approval_note),
        "approval_scope": "separate_manual_policy_change_review_only",
        "approval_required": False,
        "manual_approval_status": "recorded",
        "policy_relaxation_allowed": False,
        "policy_relaxation_applied": False,
        "next_required_stage": "separate_verified_policy_change",
    })
    record_id, _created = _append_unique(record)
    return record_id or None


def list_promotion_records(limit: int = 100, *, stage: Optional[str] = None) -> list[dict[str, Any]]:
    records = _read_all()
    if stage:
        records = [item for item in records if item.get("stage") == stage]
    return records[-max(1, int(limit)):]


__all__ = [
    "create_reviewed_candidate_from_backtest",
    "list_promotion_records",
    "queue_shadow_winner_experiments",
    "record_manual_approval",
]
