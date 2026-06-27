"""Tests for the Phase 4 nightly backtest queue consumer."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.learn.review import backtest_queue as bq
from scripts.research import nightly_backtest as nb


@pytest.fixture(autouse=True)
def isolated_queue(tmp_path, monkeypatch):
    monkeypatch.setattr(bq, "_QUEUE_PATH", tmp_path / "queue.jsonl")


def _report_row(**metric_overrides):
    metrics = {
        "total_trades": 12,
        "win_rate": 0.5833,
        "profit_factor": 1.42,
        "expectancy_r": 0.18,
        "max_drawdown_pct": 2.4,
        "total_pnl_usdt": 143.2,
        "total_pnl_pct": 1.432,
        "sharpe_ratio": 1.91,
        "trades_by_exit": {"tp1": 7, "sl": 5},
        "trades_by_engine": {
            "DonchianVolumeBreakoutSignalEngine": {"win": 6.0, "loss": 4.0, "pnl": 111.0},
            "MomentumBurstSignalEngine": {"win": 1.0, "loss": 1.0, "pnl": 32.2},
        },
    }
    metrics.update(metric_overrides)
    return {
        "symbol": "BTCUSDT",
        "timeframe": "15m",
        "years": 1,
        "metrics": metrics,
        "gate_rejections": {"small_alt_rvol_low": 3},
        "enriched_validation": {
            "schema_version": 1,
            "usable": True,
            "points_loaded": 10,
            "bars_total": 20,
            "complete_bars": 8,
            "coverage": {
                "funding_rate": 8,
                "open_interest_change_pct": 8,
                "long_short_ratio": 8,
            },
            "missing_fields": [],
        },
    }


def test_build_command_uses_item_fields_and_unique_report_out(tmp_path):
    report_out = tmp_path / "nightly.json"
    cmd = nb.build_command(
        {
            "symbol": "ethusdt",
            "timeframes": "5m,15m",
            "years": 2,
            "preset": "BREAKOUT_LAB",
            "risk_pct": 0.01,
            "leverage": 2,
            "min_score": 55,
            "parallel": True,
            "workers": 2,
            "apply_alt_gate": False,
        },
        report_out=report_out,
    )

    assert cmd[:2][-1].endswith("backtest.py")
    assert cmd[cmd.index("--symbol") + 1] == "ETHUSDT"
    assert cmd[cmd.index("--timeframes") + 1] == "5m,15m"
    assert cmd[cmd.index("--years") + 1] == "2"
    assert cmd[cmd.index("--preset") + 1] == "BREAKOUT_LAB"
    assert cmd[cmd.index("--report-out") + 1] == str(report_out)
    assert "--parallel" in cmd
    assert "--no-alt-gate" in cmd


def test_env_override_is_backtest_only_and_rejects_secret_like_names():
    overrides = nb.build_env_overrides({
        "env_var": "CRYPTO_SMALL_ALT_VOL_MIN_RVOL",
        "suggested_value": 1.2,
        "env_overrides": {"CRYPTO_TEST_FLAG": "1"},
    })

    assert overrides == {
        "CRYPTO_SMALL_ALT_VOL_MIN_RVOL": "1.2",
        "CRYPTO_TEST_FLAG": "1",
    }
    with pytest.raises(ValueError):
        nb.build_env_overrides({"env_var": "BINANCE_API_KEY", "suggested_value": "x"})
    with pytest.raises(ValueError):
        nb.build_env_overrides({"env_var": "CRYPTO_NEWS_API_KEY", "suggested_value": "x"})


def test_parse_report_returns_queue_friendly_summary(tmp_path):
    report = tmp_path / "report.json"
    report.write_text(
        json.dumps([
            _report_row(profit_factor=1.1, total_pnl_pct=0.3),
            {**_report_row(profit_factor=1.8, total_pnl_pct=2.1), "timeframe": "1h"},
        ]),
        encoding="utf-8",
    )

    parsed = nb.parse_report(report)

    assert parsed["report_path"] == str(report)
    assert parsed["best_timeframe"] == "1h"
    assert parsed["pf"] == 1.8
    assert parsed["wr"] == 58.33
    assert parsed["pnl"] == 2.1
    assert parsed["total_trades"] == 24
    assert parsed["results"][0]["gate_rejections"] == {"small_alt_rvol_low": 3}
    assert parsed["results"][0]["enriched_validation"]["usable"] is True
    assert parsed["enriched_validation"]["usable"] is True
    assert parsed["enriched_validation"]["points_loaded"] == 20
    assert parsed["enriched_validation"]["complete_bars"] == 16
    assert parsed["results"][0]["trades_by_engine"]["DonchianVolumeBreakoutSignalEngine"]["win"] == 6.0
    assert parsed["trades_by_engine"]["DonchianVolumeBreakoutSignalEngine"] == 20
    assert parsed["pnl_by_engine"]["DonchianVolumeBreakoutSignalEngine"] == 222.0
    assert parsed["trades_by_exit"] == {"tp1": 14, "sl": 10}


def test_run_one_executes_subprocess_and_parses_report(monkeypatch):
    def fake_run(cmd, *, cwd, env, capture_output, text, timeout, check):
        assert cwd == str(nb._ROOT)
        assert capture_output is True
        assert text is True
        assert timeout == 123
        assert check is False
        assert env["CRYPTO_SMALL_ALT_VOL_MIN_RVOL"] == "1.2"
        report_path = Path(cmd[cmd.index("--report-out") + 1])
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps([_report_row()]), encoding="utf-8")
        return SimpleNamespace(
            returncode=0,
            stdout="",
            stderr=f"2026 INFO Report saved to: {report_path}\n",
        )

    monkeypatch.setattr(nb.subprocess, "run", fake_run)

    result = nb.run_one(
        {
            "id": "abc123",
            "symbol": "BTCUSDT",
            "env_var": "CRYPTO_SMALL_ALT_VOL_MIN_RVOL",
            "suggested_value": 1.2,
        },
        dry_run=False,
        timeout_sec=123,
    )

    assert result["ok"] is True
    assert result["dry_run"] is False
    assert result["pf"] == 1.42
    assert result["report_path"].endswith(".json")
    assert result["env_overrides"] == {"CRYPTO_SMALL_ALT_VOL_MIN_RVOL": "1.2"}


def test_run_one_reports_subprocess_failure(monkeypatch):
    def fake_run(cmd, **kwargs):
        return SimpleNamespace(returncode=2, stdout="out", stderr="boom")

    monkeypatch.setattr(nb.subprocess, "run", fake_run)

    result = nb.run_one(
        {"id": "bad", "env_var": "CRYPTO_X", "suggested_value": "1"},
        dry_run=False,
    )

    assert result["ok"] is False
    assert result["reason"] == "backtest_subprocess_failed"
    assert result["returncode"] == 2
    assert result["stderr_tail"] == "boom"


def test_main_marks_done_after_success(monkeypatch):
    item_id = bq.enqueue({"env_var": "CRYPTO_X", "suggested_value": "1", "confidence": 0.8})
    assert item_id is not None

    monkeypatch.setattr(
        nb,
        "run_one",
        lambda item, **kwargs: {"ok": True, "pf": 1.5, "wr": 60.0, "pnl": 2.0},
    )

    assert nb.main(["--limit", "1"]) == 0
    item = bq.list_all()[0]
    assert item["status"] == "done"
    assert item["started_at"]
    assert item["finished_at"]
    assert item["result"]["pf"] == 1.5


def test_main_dry_run_does_not_change_queue(monkeypatch):
    item_id = bq.enqueue({"env_var": "CRYPTO_X", "suggested_value": "1", "confidence": 0.8})
    assert item_id is not None
    calls = {"count": 0}

    def fake_run_one(item, **kwargs):
        calls["count"] += 1
        return {"ok": True, "dry_run": True}

    monkeypatch.setattr(nb, "run_one", fake_run_one)

    assert nb.main(["--dry-run", "--limit", "1"]) == 0
    assert calls["count"] == 1
    item = bq.list_all()[0]
    assert item["status"] == "pending"
    assert item["finished_at"] is None
