"""IMP-095 — backtest_queue 단위테스트."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.learn.review import backtest_queue as bq


@pytest.fixture(autouse=True)
def isolated_queue(tmp_path, monkeypatch):
    monkeypatch.setattr(bq, "_QUEUE_PATH", tmp_path / "queue.jsonl")


def test_enqueue_creates_pending_item():
    item_id = bq.enqueue({
        "env_var": "CRYPTO_X", "current_value": "1.0",
        "suggested_value": "2.0", "confidence": 0.8,
        "reasoning": "test", "evidence": "data",
    })
    assert item_id is not None
    pending = bq.list_pending()
    assert len(pending) == 1
    assert pending[0]["status"] == "pending"
    assert pending[0]["env_var"] == "CRYPTO_X"


def test_enqueue_preserves_policy_experiment_metadata():
    item_id = bq.enqueue({
        "env_var": "CRYPTO_SMALL_ALT_VOL_MIN_RVOL",
        "current_value": "1.5",
        "suggested_value": "1.2",
        "confidence": 0.72,
        "experiment_type": "shadow_relaxed_small_alt_rvol",
        "gate_name": "small_alt_vol_gate",
        "tier": "small_alt",
        "symbol": "AVAXUSDT",
        "policy_lab_key": "AVAXUSDT|alt_gate",
        "live_policy_change": False,
    })

    assert item_id is not None
    item = bq.list_pending()[0]
    assert item["experiment_type"] == "shadow_relaxed_small_alt_rvol"
    assert item["gate_name"] == "small_alt_vol_gate"
    assert item["tier"] == "small_alt"
    assert item["live_policy_change"] is False


def test_enqueue_dedup_same_env_value():
    bq.enqueue({"env_var": "CRYPTO_X", "suggested_value": "2.0", "confidence": 0.8})
    second = bq.enqueue({"env_var": "CRYPTO_X", "suggested_value": "2.0", "confidence": 0.9})
    assert second is None
    assert len(bq.list_pending()) == 1


def test_enqueue_different_value_allowed():
    bq.enqueue({"env_var": "CRYPTO_X", "suggested_value": "2.0", "confidence": 0.8})
    second = bq.enqueue({"env_var": "CRYPTO_X", "suggested_value": "3.0", "confidence": 0.8})
    assert second is not None
    assert len(bq.list_pending()) == 2


def test_enqueue_skip_invalid():
    assert bq.enqueue({}) is None
    assert bq.enqueue({"env_var": "X"}) is None  # missing suggested
    assert bq.enqueue({"suggested_value": "1"}) is None  # missing env_var


def test_enqueue_batch_returns_added_ids():
    suggestions = [
        {"env_var": "A", "suggested_value": "1", "confidence": 0.8},
        {"env_var": "B", "suggested_value": "2", "confidence": 0.7},
        {"env_var": "A", "suggested_value": "1", "confidence": 0.9},  # dedup
    ]
    added = bq.enqueue_batch(suggestions)
    assert len(added) == 2


def test_mark_status_updates_record():
    item_id = bq.enqueue({"env_var": "X", "suggested_value": "1", "confidence": 0.8})
    ok = bq.mark_status(item_id, "running")
    assert ok
    items = bq.list_all()
    assert items[0]["status"] == "running"

    bq.mark_status(item_id, "done", result={"pf": 1.5, "wr": 60})
    items = bq.list_all()
    assert items[0]["status"] == "done"
    assert items[0]["result"]["pf"] == 1.5
    assert items[0]["finished_at"] is not None


def test_mark_status_unknown_id_returns_false():
    assert bq.mark_status("nonexistent", "done") is False


def test_list_pending_excludes_completed():
    id1 = bq.enqueue({"env_var": "X", "suggested_value": "1", "confidence": 0.8})
    id2 = bq.enqueue({"env_var": "Y", "suggested_value": "2", "confidence": 0.8})
    bq.mark_status(id1, "done", result={"pf": 1.0})
    pending = bq.list_pending()
    assert len(pending) == 1
    assert pending[0]["env_var"] == "Y"


def test_format_telegram_empty():
    out = bq.format_queue_for_telegram([])
    assert "비어있음" in out


def test_format_telegram_with_items():
    items = [
        {"env_var": "CRYPTO_X", "current_value": "1", "suggested_value": "2",
         "confidence": 0.8, "source": "advisor", "status": "pending"},
        {"env_var": "CRYPTO_Y", "current_value": "5", "suggested_value": "10",
         "confidence": 0.7, "source": "advisor", "status": "done",
         "result": {"pf": 1.5, "wr": 60, "pnl": 100}},
    ]
    out = bq.format_queue_for_telegram(items)
    assert "CRYPTO_X" in out
    assert "CRYPTO_Y" in out
    assert "PF=1.5" in out
