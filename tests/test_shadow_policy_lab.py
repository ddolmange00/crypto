"""Tests for blocked-opportunity policy feedback."""
from __future__ import annotations

from engine.infra.policy.shadow_policy_lab import analyze_blocked_opportunities


def _row(symbol="DOGEUSDT", source="alt_gate", pnl=0.3, status="closed"):
    return {
        "shadow_kind": "blocked_opportunity",
        "symbol": symbol,
        "source": source,
        "tier": "small_alt",
        "status": status,
        "would_pnl_pct": pnl,
        "close_reason": None if status == "open" else ("would_tp1" if (pnl or 0) > 0 else "would_sl"),
    }


def test_no_records_returns_collect_action():
    out = analyze_blocked_opportunities([], min_closed=3)

    assert out["total"] == 0
    assert out["authority"] == "read_only_no_execution_change"
    assert "collect blocked small-alt shadow data" in out["next_actions"]


def test_profitable_blocked_group_becomes_review_candidate():
    rows = [_row(pnl=0.4), _row(pnl=0.2), _row(pnl=-0.1), _row(pnl=0.3)]

    out = analyze_blocked_opportunities(
        rows,
        min_closed=4,
        min_win_rate=60.0,
        min_avg_pnl_pct=0.1,
    )

    assert out["candidates"]
    cand = out["candidates"][0]
    assert cand["symbol"] == "DOGEUSDT"
    assert cand["source"] == "alt_gate"
    assert cand["action"] == "review_candidate"
    assert cand["suggested_experiment"] == "keep live block; run shadow-relaxed small-alt watchlist/backtest"


def test_weak_blocked_group_keeps_block():
    rows = [_row(pnl=-0.2), _row(pnl=-0.1), _row(pnl=0.1), _row(pnl=-0.3)]

    out = analyze_blocked_opportunities(rows, min_closed=4)

    assert out["keep_blocks"]
    assert out["keep_blocks"][0]["action"] == "keep_block"


def test_open_records_do_not_count_as_closed():
    rows = [_row(pnl=0.4), _row(status="open", pnl=None)]

    out = analyze_blocked_opportunities(rows, min_closed=2)

    assert out["open"] == 1
    assert out["closed"] == 1
    assert out["observe"][0]["action"] == "collect_more"


def test_profitable_small_alt_vol_block_generates_backtest_experiment(monkeypatch):
    monkeypatch.setenv("CRYPTO_SMALL_ALT_VOL_MIN_RVOL", "1.5")
    rows = [
        {
            **_row(symbol="AVAXUSDT", source="alt_gate", pnl=pnl),
            "score": score,
            "block_reason": f"small_alt_vol_gate: rvol={rvol:.2f}x < 1.5x",
        }
        for pnl, score, rvol in [
            (0.4, 68, 1.10),
            (0.2, 66, 1.20),
            (-0.1, 64, 0.90),
            (0.3, 70, 1.30),
        ]
    ]

    out = analyze_blocked_opportunities(
        rows,
        min_closed=4,
        min_win_rate=60.0,
        min_avg_pnl_pct=0.1,
    )

    exp = out["experiment_suggestions"][0]
    assert exp["queue_ready"] is True
    assert exp["live_policy_change"] is False
    assert exp["env_var"] == "CRYPTO_SMALL_ALT_VOL_MIN_RVOL"
    assert exp["suggested_value"] < exp["current_value"]
    assert exp["gate_name"] == "small_alt_vol_gate"


def test_profitable_grade_policy_block_generates_entry_floor_experiment(monkeypatch):
    monkeypatch.setenv("CRYPTO_POLICY_ENTRY_MIN_SMALL", "65")
    rows = [
        {
            **_row(symbol="DOGEUSDT", source="grade_policy", pnl=pnl),
            "score": score,
            "block_reason": "score 63 < policy_entry_score_min 65",
        }
        for pnl, score in [(0.3, 63), (0.2, 62), (-0.1, 61), (0.4, 64)]
    ]

    out = analyze_blocked_opportunities(
        rows,
        min_closed=4,
        min_win_rate=60.0,
        min_avg_pnl_pct=0.1,
    )

    exp = out["experiment_suggestions"][0]
    assert exp["queue_ready"] is True
    assert exp["env_var"] == "CRYPTO_POLICY_ENTRY_MIN_SMALL"
    assert exp["suggested_value"] == 61
