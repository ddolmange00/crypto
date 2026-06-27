import json
from pathlib import Path

from scripts.llm.llm_tp_sl_outcome_analytics import (
    analyze_actions,
    build_report,
    load_jsonl,
)


def _action(ts: str, action: str = "TIGHTEN_SL") -> dict:
    return {
        "ts": ts,
        "symbol": "BTCUSDT",
        "action": action,
        "executed": True,
        "dry_run": False,
        "success": True,
        "confidence": 0.8,
        "params": {"new_sl": 101.0},
        "broker_meta": {"old_sl": 99.0, "new_sl": 101.0},
        "context_meta": {
            "regime_metadata": {
                "current": "trend_up",
                "changed": True,
                "change_type": "range_to_trend",
            },
        },
    }


def _opener() -> dict:
    return {
        "id": "open1",
        "ts": "2026-05-25T00:00:00+00:00",
        "symbol": "BTCUSDT",
        "side": "BUY",
        "direction": "LONG",
        "qty": 1.0,
        "price": 100.0,
        "stop_loss": 95.0,
        "tp1": 106.0,
        "tp2": 110.0,
        "signal": "Scalp3m",
        "mode": "binance_virtual",
        "pair_id": "close1",
    }


def _closer() -> dict:
    return {
        "id": "close1",
        "ts": "2026-05-25T00:10:00+00:00",
        "symbol": "BTCUSDT",
        "side": "SELL",
        "direction": "LONG",
        "qty": 1.0,
        "price": 106.0,
        "signal": "Scalp3m",
        "mode": "binance_virtual",
        "note": "full_close",
        "pair_id": "open1",
        "mfe_pct": 7.0,
        "mae_pct": -1.0,
    }


def test_analyze_actions_matches_tp_sl_action_to_later_close():
    report = analyze_actions(
        [_action("2026-05-25T00:05:00+00:00")],
        [_opener(), _closer()],
    )

    assert report["management_actions_analyzed"] == 1
    assert report["tp_sl_actions_analyzed"] == 1
    assert report["closed_matches"] == 1
    assert report["unmatched_actions"] == 0
    summary = report["action_summary"]["TIGHTEN_SL"]
    assert summary["win"] == 1
    assert summary["avg_pnl_pct"] == 6.0
    assert summary["avg_r_multiple"] == 1.2
    assert summary["avg_mfe_pct"] == 7.0
    assert summary["avg_mae_pct"] == -1.0
    regime = report["regime_summary"]["TIGHTEN_SL|trend_up"]
    assert regime["closed"] == 1
    assert regime["avg_pnl_pct"] == 6.0
    assert report["rows"][0]["outcome"]["entry_id"] == "open1"
    assert report["rows"][0]["outcome"]["close_id"] == "close1"
    assert report["rows"][0]["regime_current"] == "trend_up"


def test_analyze_actions_marks_open_position_without_synthetic_outcome():
    opener = _opener()
    opener["pair_id"] = None

    report = analyze_actions(
        [_action("2026-05-25T00:05:00+00:00", "TRAIL_LOOSE")],
        [opener],
    )

    assert report["open_matches"] == 1
    assert report["closed_matches"] == 0
    row = report["rows"][0]
    assert row["match_reason"] == "open_position"
    assert row["outcome"]["status"] == "open"
    assert "pnl_pct" not in row["outcome"]


def test_analyze_actions_unmatched_when_action_is_outside_trade_window():
    report = analyze_actions(
        [_action("2026-05-25T00:11:00+00:00")],
        [_opener(), _closer()],
    )

    assert report["unmatched_actions"] == 1
    assert report["unmatched"][0]["reason"] == "no_trade_window"
    assert report["action_summary"]["TIGHTEN_SL"]["unmatched"] == 1


def test_load_jsonl_records_malformed_line_without_crashing(tmp_path: Path):
    path = tmp_path / "actions.jsonl"
    path.write_text(
        json.dumps(_action("2026-05-25T00:05:00+00:00")) + "\n"
        "{not-json}\n",
        encoding="utf-8",
    )

    loaded = load_jsonl(path)

    assert len(loaded.records) == 1
    assert loaded.issues[0]["issue"] == "malformed_json"


def test_build_report_uses_paths_and_counts_issues(tmp_path: Path):
    action_path = tmp_path / "actions.jsonl"
    trade_path = tmp_path / "trade_log.json"
    action_path.write_text(
        json.dumps(_action("2026-05-25T00:05:00+00:00", "DOWNGRADE_HORIZON")) + "\n",
        encoding="utf-8",
    )
    trade_path.write_text(
        json.dumps([_opener(), _closer()]),
        encoding="utf-8",
    )

    report = build_report(action_journal=action_path, trade_log=trade_path)

    assert report["action_journal"] == str(action_path)
    assert report["trade_log"] == str(trade_path)
    assert report["tp_sl_actions_analyzed"] == 1
    assert report["issues"] == []
