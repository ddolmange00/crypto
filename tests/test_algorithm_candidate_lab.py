"""Tests for the offline algorithm candidate lab runner."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from scripts.research import algorithm_candidate_lab as lab


def _report_row(**metric_overrides):
    metrics = {
        "total_trades": 40,
        "win_rate": 0.575,
        "profit_factor": 1.35,
        "expectancy_r": 0.16,
        "max_drawdown_pct": 4.2,
        "total_pnl_usdt": 240.0,
        "total_pnl_pct": 2.4,
        "sharpe_ratio": 1.1,
        "trades_by_exit": {"tp1": 24, "sl": 16},
        "trades_by_engine": {
            "DonchianVolumeBreakoutSignalEngine": {"win": 15.0, "loss": 10.0, "pnl": 160.0},
            "SessionRangeBreakoutSignalEngine": {"win": 8.0, "loss": 7.0, "pnl": 80.0},
        },
    }
    metrics.update(metric_overrides)
    return {
        "symbol": "BTCUSDT",
        "timeframe": "15m",
        "years": 1,
        "metrics": metrics,
        "gate_rejections": {"test_gate": 2},
    }


def test_candidate_specs_include_default_off_env_flags():
    by_name = lab.candidate_map()

    assert by_name["crowded_squeeze"].preset == "SQUEEZE_LAB"
    assert by_name["crowded_squeeze"].env_overrides == {"CRYPTO_CROWDED_SQUEEZE_ENABLED": "1"}
    assert by_name["crowded_squeeze"].requires_enriched_data is True
    assert by_name["breakout_lab"].env_overrides["CRYPTO_DONCHIAN_VOLUME_ENABLED"] == "1"
    assert by_name["session_range_lab"].env_overrides["CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED"] == "1"


def test_build_backtest_command_uses_candidate_preset_and_report_out(tmp_path):
    spec = lab.candidate_map()["breakout_lab"]
    report_out = tmp_path / "report.json"

    cmd = lab.build_backtest_command(
        spec,
        symbol="ethusdt",
        timeframes="5m,15m",
        years=2,
        report_out=report_out,
        min_score=55,
        no_alt_gate=True,
    )

    assert cmd[cmd.index("--symbol") + 1] == "ETHUSDT"
    assert cmd[cmd.index("--timeframes") + 1] == "5m,15m"
    assert cmd[cmd.index("--years") + 1] == "2"
    assert cmd[cmd.index("--preset") + 1] == "BREAKOUT_LAB"
    assert cmd[cmd.index("--report-out") + 1] == str(report_out)
    assert cmd[cmd.index("--min-score") + 1] == "55"
    assert "--no-alt-gate" in cmd


def test_report_path_includes_symbol_timeframes_and_years():
    spec = lab.candidate_map()["session_range_lab"]

    path = lab.report_path_for(
        spec,
        "ethusdt",
        timeframes="5m,15m",
        years=2,
        stamp="20260525_000000",
    )

    assert path.name == "20260525_000000_session_range_lab_ETHUSDT_5m_15m_2y.json"


def test_report_path_includes_parameter_variant_when_provided():
    spec = lab.candidate_map()["breakout_lab"]

    path_a = lab.report_path_for(
        spec,
        "ethusdt",
        timeframes="15m,4h,1d",
        years=1,
        variant="lookback-30_vol-1.8",
        stamp="20260525_000000",
    )
    path_b = lab.report_path_for(
        spec,
        "ethusdt",
        timeframes="15m,4h,1d",
        years=1,
        variant="lookback-14_vol-1.6",
        stamp="20260525_000000",
    )

    assert path_a.name != path_b.name
    assert "lookback-30_vol-1.8" in path_a.name
    assert "lookback-14_vol-1.6" in path_b.name


def test_parse_env_overrides_accepts_candidate_parameter_keys():
    overrides = lab.parse_env_overrides([
        "CRYPTO_DONCHIAN_VOLUME_LOOKBACK=30",
        "CRYPTO_SESSION_RANGE_BREAKOUT_VOL_MULT=1.6",
    ])

    assert overrides == {
        "CRYPTO_DONCHIAN_VOLUME_LOOKBACK": "30",
        "CRYPTO_SESSION_RANGE_BREAKOUT_VOL_MULT": "1.6",
    }


def test_parse_env_overrides_rejects_runtime_toggles_and_secret_like_keys():
    try:
        lab.parse_env_overrides(["CRYPTO_AB_SHADOW_ENABLED=1"])
    except ValueError as exc:
        assert "unsupported" in str(exc)
    else:
        raise AssertionError("unsupported runtime override must be rejected")

    try:
        lab.parse_env_overrides(["CRYPTO_DONCHIAN_VOLUME_ENABLED=0"])
    except ValueError as exc:
        assert "must not toggle" in str(exc)
    else:
        raise AssertionError("candidate enable override must be rejected")

    try:
        lab.parse_env_overrides(["CRYPTO_CROWDED_SQUEEZE_API_KEY=test"])
    except ValueError as exc:
        assert "secret-like" in str(exc)
    else:
        raise AssertionError("secret-like override must be rejected")


def test_env_override_variant_is_stable_and_distinguishes_parameters():
    variant_a = lab._env_override_variant({
        "CRYPTO_DONCHIAN_VOLUME_LOOKBACK": "30",
        "CRYPTO_DONCHIAN_VOLUME_VOL_MULT": "1.8",
    })
    variant_b = lab._env_override_variant({
        "CRYPTO_DONCHIAN_VOLUME_LOOKBACK": "14",
        "CRYPTO_DONCHIAN_VOLUME_VOL_MULT": "1.6",
    })
    variant_a_reordered = lab._env_override_variant({
        "CRYPTO_DONCHIAN_VOLUME_VOL_MULT": "1.8",
        "CRYPTO_DONCHIAN_VOLUME_LOOKBACK": "30",
    })

    assert variant_a == variant_a_reordered
    assert variant_a != variant_b
    assert "lookback-30" in variant_a
    assert "vol_mult-1.8" in variant_a


def test_verdict_for_insufficient_data_review_candidate_and_reject():
    spec = lab.candidate_map()["breakout_lab"]

    insufficient = lab.verdict_for({
        "total_trades": 3,
        "pf": 2.0,
        "mdd": 1.0,
        "sharpe": 2.0,
        "trades_by_engine": {"DonchianVolumeBreakoutSignalEngine": 3},
    }, spec)
    assert insufficient["verdict"] == "insufficient_data"
    assert insufficient["promotion_allowed"] is False

    review = lab.verdict_for({
        "total_trades": 40,
        "pf": 1.35,
        "mdd": 4.0,
        "sharpe": 1.0,
        "trades_by_engine": {"DonchianVolumeBreakoutSignalEngine": 18},
    }, spec)
    assert review["verdict"] == "review_candidate"
    assert review["promotion_allowed"] is False
    assert review["core_engine_trades"] == 18

    reject = lab.verdict_for({
        "total_trades": 40,
        "pf": 0.9,
        "mdd": 4.0,
        "sharpe": 1.0,
        "trades_by_engine": {"DonchianVolumeBreakoutSignalEngine": 18},
    }, spec)
    assert reject["verdict"] == "reject_or_rework"
    assert reject["promotion_allowed"] is False


def test_verdict_rejects_when_core_engine_did_not_contribute():
    spec = lab.candidate_map()["session_range_lab"]

    result = lab.verdict_for({
        "total_trades": 40,
        "pf": 1.7,
        "mdd": 2.0,
        "sharpe": 2.1,
        "trades_by_engine": {"DonchianVolumeBreakoutSignalEngine": 40},
    }, spec)

    assert result["verdict"] == "reject_or_rework"
    assert result["core_engine_trades"] == 0
    assert "core_engine_trades" in result["reason"]


def test_verdict_uses_best_timeframe_trades_and_core_for_multi_timeframe():
    spec = lab.candidate_map()["breakout_lab"]

    result = lab.verdict_for({
        "total_trades": 243,
        "best_timeframe": "4h",
        "pf": 1.62,
        "mdd": 4.5,
        "sharpe": 2.5,
        "trades_by_engine": {
            "DonchianVolumeBreakoutSignalEngine": 135,
            "SessionRangeBreakoutSignalEngine": 19,
        },
        "results": [
            {
                "timeframe": "15m",
                "trades": 228,
                "pf": 0.99,
                "mdd": 8.19,
                "sharpe": -0.82,
                "trades_by_engine": {
                    "DonchianVolumeBreakoutSignalEngine": {"win": 70, "loss": 59},
                    "SessionRangeBreakoutSignalEngine": {"win": 10, "loss": 9},
                },
            },
            {
                "timeframe": "4h",
                "trades": 15,
                "pf": 1.62,
                "mdd": 4.5,
                "sharpe": 2.5,
                "trades_by_engine": {
                    "DonchianVolumeBreakoutSignalEngine": {"win": 4, "loss": 2},
                },
            },
        ],
    }, spec)

    assert result["verdict"] == "insufficient_data"
    assert result["threshold_scope"] == "best_timeframe"
    assert result["verdict_trades"] == 15
    assert result["verdict_core_engine_trades"] == 6
    assert result["core_engine_trades"] == 154
    assert "best_timeframe_trades" in result["reason"]


def test_crowded_squeeze_zero_trade_blocks_as_enriched_data_missing():
    spec = lab.candidate_map()["crowded_squeeze"]

    result = lab.verdict_for({
        "total_trades": 0,
        "pf": 0.0,
        "mdd": 0.0,
        "sharpe": 0.0,
        "trades_by_engine": {},
    }, spec)

    assert result["verdict"] == "blocked_enriched_data_missing"
    assert result["promotion_allowed"] is False


def test_crowded_squeeze_blocks_when_enriched_validation_unusable_even_with_trades():
    spec = lab.candidate_map()["crowded_squeeze"]

    result = lab.verdict_for({
        "total_trades": 22,
        "pf": 2.0,
        "mdd": 2.0,
        "sharpe": 1.0,
        "trades_by_engine": {"CrowdedSqueezeSignalEngine": 10},
        "enriched_validation": {"usable": False, "missing_fields": ["long_short_ratio"]},
    }, spec)

    assert result["verdict"] == "blocked_enriched_data_missing"
    assert result["promotion_allowed"] is False


def test_crowded_squeeze_uses_normal_thresholds_when_enriched_validation_usable():
    spec = lab.candidate_map()["crowded_squeeze"]

    result = lab.verdict_for({
        "total_trades": 22,
        "pf": 1.35,
        "mdd": 3.0,
        "sharpe": 1.0,
        "trades_by_engine": {"CrowdedSqueezeSignalEngine": 7},
        "enriched_validation": {"usable": True, "complete_bars": 500},
    }, spec)

    assert result["verdict"] == "review_candidate"
    assert result["core_engine_trades"] == 7
    assert result["promotion_allowed"] is False


def test_run_candidate_dry_run_does_not_call_subprocess(monkeypatch):
    def _fail(*_args, **_kwargs):
        raise AssertionError("subprocess must not run in dry-run")

    monkeypatch.setattr(lab.subprocess, "run", _fail)
    result = lab.run_candidate(
        lab.candidate_map()["session_range_lab"],
        symbol="BTCUSDT",
        timeframes="15m",
        years=1,
        dry_run=True,
        timeout_sec=10,
    )

    assert result["ok"] is True
    assert result["verdict"] == "dry_run"
    assert result["promotion_allowed"] is False
    assert result["env_overrides"]["CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED"] == "1"


def test_run_candidate_success_parses_report_and_applies_env(monkeypatch, tmp_path):
    spec = lab.candidate_map()["breakout_lab"]
    monkeypatch.setattr(
        lab,
        "report_path_for",
        lambda candidate, symbol, **_kwargs: tmp_path / f"{candidate.name}_{symbol}.json",
    )

    def fake_run(cmd, *, cwd, env, capture_output, text, timeout, check):
        assert cwd == str(lab.ROOT)
        assert capture_output is True
        assert text is True
        assert timeout == 123
        assert check is False
        assert env["CRYPTO_DONCHIAN_VOLUME_ENABLED"] == "1"
        assert env["CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED"] == "1"
        report_out = Path(cmd[cmd.index("--report-out") + 1])
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps([_report_row()]), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(lab.subprocess, "run", fake_run)

    result = lab.run_candidate(
        spec,
        symbol="BTCUSDT",
        timeframes="15m",
        years=1,
        dry_run=False,
        timeout_sec=123,
    )

    assert result["ok"] is True
    assert result["verdict"] == "review_candidate"
    assert result["parsed"]["pf"] == 1.35
    assert result["parsed"]["total_trades"] == 40
    assert result["core_engine_trades"] == 40
    assert result["promotion_allowed"] is False


def test_run_candidate_applies_and_records_extra_parameter_env(monkeypatch, tmp_path):
    spec = lab.candidate_map()["breakout_lab"]
    monkeypatch.setattr(
        lab,
        "report_path_for",
        lambda candidate, symbol, **_kwargs: tmp_path / f"{candidate.name}_{symbol}.json",
    )

    def fake_run(cmd, *, cwd, env, capture_output, text, timeout, check):
        assert env["CRYPTO_DONCHIAN_VOLUME_ENABLED"] == "1"
        assert env["CRYPTO_DONCHIAN_VOLUME_LOOKBACK"] == "30"
        assert env["CRYPTO_DONCHIAN_VOLUME_VOL_MULT"] == "1.8"
        report_out = Path(cmd[cmd.index("--report-out") + 1])
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps([_report_row()]), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(lab.subprocess, "run", fake_run)

    result = lab.run_candidate(
        spec,
        symbol="BTCUSDT",
        timeframes="15m",
        years=1,
        dry_run=False,
        timeout_sec=10,
        extra_env_overrides={
            "CRYPTO_DONCHIAN_VOLUME_LOOKBACK": "30",
            "CRYPTO_DONCHIAN_VOLUME_VOL_MULT": "1.8",
        },
    )

    assert result["ok"] is True
    assert result["parameter_env_overrides"] == {
        "CRYPTO_DONCHIAN_VOLUME_LOOKBACK": "30",
        "CRYPTO_DONCHIAN_VOLUME_VOL_MULT": "1.8",
    }
    assert result["env_overrides"]["CRYPTO_DONCHIAN_VOLUME_ENABLED"] == "1"
    assert result["env_overrides"]["CRYPTO_DONCHIAN_VOLUME_LOOKBACK"] == "30"


def test_run_candidate_local_cache_only_blocks_before_subprocess(monkeypatch, tmp_path):
    spec = lab.candidate_map()["breakout_lab"]
    monkeypatch.setattr(
        lab,
        "report_path_for",
        lambda candidate, symbol, **_kwargs: tmp_path / f"{candidate.name}_{symbol}.json",
    )
    monkeypatch.setattr(
        lab,
        "_required_ohlcv_caches",
        lambda **_kwargs: {
            "ok": False,
            "missing": [{"symbol": "SOLUSDT", "timeframe": "15m"}],
            "required": [],
            "invalid_timeframes": [],
        },
    )

    def _fail(*_args, **_kwargs):
        raise AssertionError("subprocess must not run when local cache preflight fails")

    monkeypatch.setattr(lab.subprocess, "run", _fail)

    result = lab.run_candidate(
        spec,
        symbol="SOLUSDT",
        timeframes="15m",
        years=1,
        dry_run=False,
        timeout_sec=10,
        local_cache_only=True,
    )

    assert result["ok"] is False
    assert result["reason"] == "local_cache_unavailable"
    assert result["promotion_allowed"] is False


def test_run_candidate_local_cache_only_sets_child_guard(monkeypatch, tmp_path):
    spec = lab.candidate_map()["breakout_lab"]
    monkeypatch.setattr(
        lab,
        "report_path_for",
        lambda candidate, symbol, **_kwargs: tmp_path / f"{candidate.name}_{symbol}.json",
    )
    monkeypatch.setattr(
        lab,
        "_required_ohlcv_caches",
        lambda **_kwargs: {"ok": True, "missing": [], "required": [], "invalid_timeframes": []},
    )

    def fake_run(cmd, *, cwd, env, capture_output, text, timeout, check):
        assert env["CRYPTO_BACKTEST_LOCAL_CACHE_ONLY"] == "1"
        report_out = Path(cmd[cmd.index("--report-out") + 1])
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps([_report_row()]), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(lab.subprocess, "run", fake_run)

    result = lab.run_candidate(
        spec,
        symbol="BTCUSDT",
        timeframes="1h",
        years=1,
        dry_run=False,
        timeout_sec=10,
        local_cache_only=True,
    )

    assert result["ok"] is True
    assert result["cache_check"]["ok"] is True


def test_run_matrix_summarizes_verdicts(monkeypatch):
    specs = [lab.candidate_map()["breakout_lab"], lab.candidate_map()["session_range_lab"]]

    def fake_run_candidate(candidate, **kwargs):
        return {
            "candidate": candidate.name,
            "ok": True,
            "verdict": "dry_run",
            "promotion_allowed": False,
        }

    monkeypatch.setattr(lab, "run_candidate", fake_run_candidate)

    payload = lab.run_matrix(
        specs,
        symbols=["BTCUSDT", "ETHUSDT"],
        timeframes="15m",
        years=1,
        dry_run=True,
        timeout_sec=10,
    )

    assert payload["authority"] == "offline_backtest_review_only_no_policy_change"
    assert payload["summary"] == {"dry_run": 4}
    assert len(payload["results"]) == 4
