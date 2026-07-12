"""IMP-095 — LLM 제안 → 백테스트 큐 jsonl.

threshold_advisor (IMP-097) 또는 llm_trade_reviewer (IMP-093) 의 제안을 받아
백테스트 작업으로 큐에 push. IMP-096 nightly auto-backtest 가 consumer.

스키마 (jsonl):
    {id, ts, source, env_var, current_value, suggested_value, confidence,
     status: pending|running|done|failed, result?: {pf, mdd, sharpe, ...}, finished_at?}
"""
from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path
from typing import Any, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D-2)
from trade.infra.common.time_utils import iso_now_kst

logger = logging.getLogger("crypto.engine.learn.review.backtest_queue")

_QUEUE_PATH = Settings.backtest_queue_path  # 경로 SSOT (DATA_LAYER §5-D-2)


def _now_iso() -> str:
    return iso_now_kst()


def _read_all() -> list[dict]:
    if not _QUEUE_PATH.exists():
        return []
    out: list[dict] = []
    try:
        with _QUEUE_PATH.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError as exc:
        logger.warning("[backtest_queue] read fail: %s", exc)
    return out


def _write_all(items: list[dict]) -> bool:
    try:
        _QUEUE_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _QUEUE_PATH.open("w", encoding="utf-8") as fh:
            for it in items:
                fh.write(json.dumps(it, ensure_ascii=False, default=str) + "\n")
        return True
    except OSError as exc:
        logger.warning("[backtest_queue] write fail: %s", exc)
        return False


def enqueue(suggestion: dict, *, source: str = "threshold_advisor") -> Optional[str]:
    """LLM 제안 1건 → 큐 push. 같은 (env_var, suggested_value) 가 pending/running 이면 skip.

    Returns: item_id (str) or None (skip).
    """
    if not isinstance(suggestion, dict):
        return None
    env_var = suggestion.get("env_var")
    suggested = suggestion.get("suggested_value")
    if not env_var or suggested in (None, ""):
        return None

    existing = _read_all()
    for it in existing:
        if (
            it.get("env_var") == env_var
            and str(it.get("suggested_value")) == str(suggested)
            and it.get("status") in ("pending", "running")
        ):
            return None  # dedup

    item = {
        "id": uuid.uuid4().hex[:12],
        "ts": _now_iso(),
        "source": source,
        "env_var": env_var,
        "current_value": suggestion.get("current_value"),
        "suggested_value": suggested,
        "confidence": suggestion.get("confidence"),
        "reasoning": suggestion.get("reasoning", ""),
        "evidence": suggestion.get("evidence", ""),
        "status": "pending",
        "result": None,
        "finished_at": None,
    }
    for key in (
        "experiment_type",
        "gate_name",
        "tier",
        "symbol",
        "scope",
        "policy_lab_key",
        "opportunity_score",
        "win_rate",
        "avg_pnl_pct",
        "live_policy_change",
        "policy_authority",
        "phase",
    ):
        if key in suggestion:
            item[key] = suggestion.get(key)
    existing.append(item)
    if not _write_all(existing):
        return None
    return item["id"]


def enqueue_batch(suggestions: list[dict], *, source: str = "threshold_advisor") -> list[str]:
    """여러 제안 일괄 push. 반환: 새로 추가된 id list."""
    added: list[str] = []
    for s in suggestions or []:
        item_id = enqueue(s, source=source)
        if item_id:
            added.append(item_id)
    return added


def list_pending(limit: int = 50) -> list[dict]:
    return [it for it in _read_all() if it.get("status") == "pending"][:limit]


def list_all(limit: int = 50, *, status: Optional[str] = None) -> list[dict]:
    items = _read_all()
    if status:
        items = [it for it in items if it.get("status") == status]
    return items[-limit:]


def mark_status(item_id: str, status: str, *, result: Optional[dict] = None) -> bool:
    items = _read_all()
    found = False
    for it in items:
        if it.get("id") == item_id:
            it["status"] = status
            if result is not None:
                it["result"] = result
            if status == "running" and not it.get("started_at"):
                it["started_at"] = _now_iso()
            if status in ("done", "failed"):
                it["finished_at"] = _now_iso()
            found = True
            break
    if found:
        _write_all(items)
    return found


def format_queue_for_telegram(items: list[dict], *, max_show: int = 10) -> str:
    if not items:
        return "📭 backtest 큐 비어있음"
    by_status: dict[str, int] = {}
    for it in items:
        s = it.get("status", "?")
        by_status[s] = by_status.get(s, 0) + 1
    head = " · ".join(f"{k}={v}" for k, v in by_status.items())
    out = [f"🧪 <b>Backtest Queue</b> ({len(items)}건 — {head})\n"]
    for it in items[-max_show:]:
        st = it.get("status", "?")
        emoji = {"pending": "⏳", "running": "🏃", "done": "✅", "failed": "❌"}.get(st, "❓")
        out.append(
            f"{emoji} <code>{it.get('env_var')}</code> {it.get('current_value')} → "
            f"<b>{it.get('suggested_value')}</b>  (conf={it.get('confidence')}, src={it.get('source')})"
        )
        if st == "done" and it.get("result"):
            r = it["result"]
            out.append(
                f"   → PF={r.get('pf', '-')}, WR={r.get('wr', '-')}, P&L={r.get('pnl', '-')}"
            )
    return "\n".join(out)
