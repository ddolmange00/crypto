"""Phase 2 policy-lab experiment queue tests."""
from __future__ import annotations

import pytest

from engine.learn.review import backtest_queue as bq
from engine.learn.review.policy_experiment_queue import (
    enqueue_policy_lab_experiments,
    queueable_suggestions,
)


@pytest.fixture(autouse=True)
def isolated_queue(tmp_path, monkeypatch):
    monkeypatch.setattr(bq, "_QUEUE_PATH", tmp_path / "queue.jsonl")


def test_queueable_suggestions_filters_manual_or_live_items():
    report = {
        "experiment_suggestions": [
            {
                "queue_ready": True,
                "live_policy_change": False,
                "env_var": "CRYPTO_X",
                "suggested_value": "1.0",
                "confidence": 0.7,
            },
            {
                "queue_ready": False,
                "live_policy_change": False,
                "env_var": "CRYPTO_Y",
                "suggested_value": "2.0",
                "confidence": 0.9,
            },
            {
                "queue_ready": True,
                "live_policy_change": True,
                "env_var": "CRYPTO_Z",
                "suggested_value": "3.0",
                "confidence": 0.9,
            },
        ]
    }

    out = queueable_suggestions(report, min_confidence=0.6)

    assert len(out) == 1
    assert out[0]["env_var"] == "CRYPTO_X"


def test_enqueue_policy_lab_experiments_writes_backtest_queue():
    report = {
        "experiment_suggestions": [
            {
                "queue_ready": True,
                "live_policy_change": False,
                "env_var": "CRYPTO_SMALL_ALT_VOL_MIN_RVOL",
                "current_value": 1.5,
                "suggested_value": 1.2,
                "confidence": 0.72,
                "experiment_type": "shadow_relaxed_small_alt_rvol",
                "gate_name": "small_alt_vol_gate",
                "tier": "small_alt",
                "symbol": "DOGEUSDT",
            }
        ]
    }

    added = enqueue_policy_lab_experiments(report, min_confidence=0.6)

    assert len(added) == 1
    item = bq.list_pending()[0]
    assert item["source"] == "policy_lab"
    assert item["env_var"] == "CRYPTO_SMALL_ALT_VOL_MIN_RVOL"
    assert item["tier"] == "small_alt"
