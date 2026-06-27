from __future__ import annotations

import gzip
import json

from scripts.llm import llm_entry_param_analytics as analytics


def test_entry_param_summary_counts_and_status():
    decisions = [
        {
            "ts": "2026-05-26T03:00:00+09:00",
            "symbol": "BTCUSDT",
            "mode": "binance_virtual",
            "applied": False,
            "reason": "llm_unavailable",
            "llm_meta": {"latency_ms": 3000.0, "fallback_reason": "ollama_call_fail"},
        },
        {
            "ts": "2026-05-26T03:01:00+09:00",
            "symbol": "ETHUSDT",
            "mode": "binance_virtual",
            "applied": False,
            "reason": "llm_apply_false",
            "confidence": 0.72,
            "llm_meta": {"latency_ms": 15000.0, "fallback_reason": None},
            "parsed": {
                "apply": False,
                "confidence": 0.72,
                "sl_atr_mult": 1.2,
                "tp1_r": 1.0,
                "tp2_r": 2.0,
                "horizon_min": 60,
            },
        },
    ]

    report = analytics.analyze_entry_params(decisions, [], max_rows=10)

    assert report["total_decisions"] == 2
    assert report["applied_true"] == 0
    assert report["llm_parsed"] == 1
    assert report["llm_unavailable"] == 1
    assert report["status_hint"] == "llm_path_alive_but_no_applied_adjustment"
    assert report["symbols"] == {"BTCUSDT": 1, "ETHUSDT": 1}
    assert report["reason_summary"]["llm_apply_false"]["avg_latency_ms"] == 15000.0


def test_applied_decision_matches_later_closed_trade():
    decisions = [
        {
            "ts": "2026-05-26T03:00:00+09:00",
            "symbol": "SOLUSDT",
            "mode": "binance_virtual",
            "applied": True,
            "reason": "ok",
            "confidence": 0.88,
            "raw_params": {"sl_atr_mult": 1.1, "tp1_r": 1.4, "tp2_r": 2.5},
            "clamped_params": {"sl_atr_mult": 1.1, "tp1_r": 1.4, "tp2_r": 2.5},
            "old_levels": {"entry": 100.0, "stop_loss": 99.0},
            "new_levels": {"entry": 100.0, "stop_loss": 98.9},
            "llm_meta": {"latency_ms": 1200.0, "fallback_reason": None},
        }
    ]
    trades = [
        {
            "id": "entry1",
            "ts": "2026-05-26T03:00:20+09:00",
            "symbol": "SOLUSDT",
            "side": "BUY",
            "direction": "LONG",
            "qty": 1.0,
            "price": 100.0,
            "stop_loss": 98.9,
            "tp1": 101.54,
            "tp2": 102.75,
            "mode": "binance_virtual",
            "signal": "TrendPullback",
        },
        {
            "id": "close1",
            "ts": "2026-05-26T03:30:00+09:00",
            "symbol": "SOLUSDT",
            "side": "SELL",
            "direction": "LONG",
            "qty": 1.0,
            "price": 101.0,
            "mode": "binance_virtual",
            "pair_id": "entry1",
            "pnl_pct": 1.0,
            "r_multiple": 0.909,
            "mfe_pct": 1.2,
            "mae_pct": -0.1,
            "exit_reason": "TP1_HIT",
        },
    ]

    report = analytics.analyze_entry_params(decisions, trades, max_entry_lag_sec=60)

    assert report["status_hint"] == "applied_records_ready_for_outcome_review"
    assert report["applied_true"] == 1
    assert report["applied_outcomes"]["matched_closed"] == 1
    assert report["applied_outcomes"]["win"] == 1
    assert report["applied_outcomes"]["avg_pnl_pct"] == 1.0
    assert report["applied_rows"][0]["match_reason"] == "closed_position"


def test_build_report_collects_parse_issues(tmp_path):
    journal = tmp_path / "entry.jsonl"
    trade_log = tmp_path / "trade.json"
    journal.write_text(
        "\n".join([
            json.dumps({
                "ts": "2026-05-26T03:00:00+09:00",
                "symbol": "BTCUSDT",
                "mode": "binance_virtual",
                "applied": False,
                "reason": "llm_apply_false",
            }),
            "{bad json",
        ]),
        encoding="utf-8",
    )
    trade_log.write_text("[]", encoding="utf-8")

    report = analytics.build_report(entry_journal=journal, trade_log=trade_log)

    assert report["total_decisions"] == 1
    assert any(issue["issue"] == "malformed_json" for issue in report["issues"])


def test_build_report_reads_pruned_entry_param_archive(tmp_path):
    """AB-0017 prerequisite: pruned entry-param archives remain visible to analytics."""
    journal = tmp_path / "data" / "ai_native_entry_params.jsonl"
    archive_dir = tmp_path / "data" / "archive"
    trade_log = tmp_path / "trade.json"
    journal.parent.mkdir()
    archive_dir.mkdir()
    journal.write_text("", encoding="utf-8")
    archived = {
        "ts": "2026-05-26T03:00:00+09:00",
        "symbol": "BTCUSDT",
        "mode": "paper",
        "applied": False,
        "reason": "llm_unavailable",
        "llm_meta": {"latency_ms": 111.0, "fallback_reason": "offline"},
    }
    with gzip.open(archive_dir / "ai_native_entry_params.pruned_20260617.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.write(json.dumps(archived) + "\n")
    trade_log.write_text("[]", encoding="utf-8")

    report = analytics.build_report(entry_journal=journal, trade_log=trade_log)

    assert report["total_decisions"] == 1
    assert report["llm_unavailable"] == 1
    assert report["latest_ts"] == "2026-05-25T18:00:00+00:00"
