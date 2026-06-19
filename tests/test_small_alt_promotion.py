"""Phase 2-E small-alt promotion workflow tests."""
from __future__ import annotations

from engine.learn.review import backtest_queue as bq
from engine.learn.review import small_alt_promotion as promo


def _suggestion(**overrides):
    base = {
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
        "policy_lab_key": "DOGEUSDT|alt_gate",
        "closed": 8,
        "win_rate": 62.5,
        "avg_pnl_pct": 0.21,
        "opportunity_score": 0.37,
        "reasoning": "shadow winner",
        "evidence": "closed=8, win_rate=62.5%, avg_pnl=0.21%",
    }
    base.update(overrides)
    return base


def _report(*suggestions):
    return {
        "authority": "read_only_no_execution_change",
        "experiment_suggestions": list(suggestions),
    }


def test_queue_shadow_winner_creates_records_and_backtest_item(tmp_path, monkeypatch):
    monkeypatch.setattr(bq, "_QUEUE_PATH", tmp_path / "queue.jsonl")
    monkeypatch.setattr(promo, "_PROMOTION_PATH", tmp_path / "promotions.jsonl")

    result = promo.queue_shadow_winner_experiments(
        _report(_suggestion()),
        min_confidence=0.6,
    )

    assert result["authority"] == "review_only_no_execution_or_policy_change"
    assert len(result["shadow_winner_ids"]) == 1
    assert len(result["queued_ids"]) == 1
    item = bq.list_pending()[0]
    assert item["tier"] == "small_alt"
    assert item["live_policy_change"] is False

    stages = [record["stage"] for record in promo.list_promotion_records()]
    assert stages == ["shadow_winner", "backtest_queued"]
    assert all(record["live_policy_change"] is False for record in promo.list_promotion_records())
    assert all(record["policy_relaxation_applied"] is False for record in promo.list_promotion_records())


def test_queue_shadow_winner_filters_non_small_alt(tmp_path, monkeypatch):
    monkeypatch.setattr(bq, "_QUEUE_PATH", tmp_path / "queue.jsonl")
    monkeypatch.setattr(promo, "_PROMOTION_PATH", tmp_path / "promotions.jsonl")

    result = promo.queue_shadow_winner_experiments(
        _report(_suggestion(tier="major_alt", symbol="ETHUSDT")),
        min_confidence=0.6,
    )

    assert result["queue_ready_count"] == 0
    assert bq.list_pending() == []
    assert promo.list_promotion_records() == []


def test_create_reviewed_candidate_requires_completed_backtest(tmp_path, monkeypatch):
    monkeypatch.setattr(bq, "_QUEUE_PATH", tmp_path / "queue.jsonl")
    monkeypatch.setattr(promo, "_PROMOTION_PATH", tmp_path / "promotions.jsonl")

    item_id = bq.enqueue(_suggestion(), source="policy_lab")
    pending = bq.list_pending()[0]

    assert item_id is not None
    assert promo.create_reviewed_candidate_from_backtest(
        pending,
        reviewer="qa",
        decision="candidate",
        notes="result not done",
    ) is None


def test_reviewed_candidate_requires_manual_approval_before_policy_change(tmp_path, monkeypatch):
    monkeypatch.setattr(bq, "_QUEUE_PATH", tmp_path / "queue.jsonl")
    monkeypatch.setattr(promo, "_PROMOTION_PATH", tmp_path / "promotions.jsonl")

    item_id = bq.enqueue(_suggestion(), source="policy_lab")
    assert item_id is not None
    assert bq.mark_status(item_id, "done", result={"pf": 1.42, "wr": 61.0, "pnl": 3.2})
    done_item = bq.list_all(status="done")[0]

    candidate_id = promo.create_reviewed_candidate_from_backtest(
        done_item,
        reviewer="qa",
        decision="candidate",
        notes="Backtest result reviewed; manual approval still required.",
    )

    assert candidate_id is not None
    candidate = promo.list_promotion_records(stage="reviewed_candidate")[0]
    assert candidate["status"] == "awaiting_manual_approval"
    assert candidate["approval_required"] is True
    assert candidate["manual_approval_status"] == "required"
    assert candidate["policy_relaxation_allowed"] is False
    assert candidate["policy_relaxation_applied"] is False


def test_manual_approval_is_record_only_and_never_applies_policy(tmp_path, monkeypatch):
    monkeypatch.setattr(bq, "_QUEUE_PATH", tmp_path / "queue.jsonl")
    monkeypatch.setattr(promo, "_PROMOTION_PATH", tmp_path / "promotions.jsonl")

    item_id = bq.enqueue(_suggestion(), source="policy_lab")
    assert item_id is not None
    assert bq.mark_status(item_id, "done", result={"pf": 1.42, "wr": 61.0, "pnl": 3.2})
    candidate_id = promo.create_reviewed_candidate_from_backtest(
        bq.list_all(status="done")[0],
        reviewer="qa",
        decision="candidate",
        notes="reviewed",
    )
    assert candidate_id is not None

    assert promo.record_manual_approval(candidate_id, approver="", approval_note="approved") is None
    approval_id = promo.record_manual_approval(
        candidate_id,
        approver="대표님",
        approval_note="Approved for a separate audited policy-change task.",
    )

    assert approval_id is not None
    approval = promo.list_promotion_records(stage="manual_approval")[0]
    assert approval["status"] == "manual_approved_no_policy_change"
    assert approval["approval_scope"] == "separate_manual_policy_change_review_only"
    assert approval["live_policy_change"] is False
    assert approval["policy_relaxation_allowed"] is False
    assert approval["policy_relaxation_applied"] is False


def test_policy_enqueue_handler_uses_promotion_workflow(monkeypatch):
    import bot

    calls = {}

    def fake_queue(*, min_confidence):
        calls["min_confidence"] = min_confidence
        return {
            "queued_ids": ["queue123"],
            "queue_ready_count": 1,
            "shadow_winner_ids": ["winner123"],
            "existing_queue_ids": [],
        }

    monkeypatch.setattr(promo, "queue_shadow_winner_experiments", fake_queue)

    out = bot.handle_policy_enqueue({})

    assert calls["min_confidence"] == 0.55
    assert "등록 1건" in out
    assert "shadow-winner 기록 1건" in out
    assert "실행 정책은 변경되지 않았고" in out
