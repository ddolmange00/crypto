"""IMP-205 SelfEvolutionLoop 단위테스트."""
from __future__ import annotations

import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from engine.learn.ai_native.self_evolution import (
    ActionStats,
    _cap_delta,
    _ema,
    _within_window,
    aggregate_action_stats,
    derive_persona_deltas,
    derive_trigger_deltas,
    derive_weapon_deltas,
    ema_alpha,
    evolve_dry_run,
    load_recent_actions,
    max_delta_rate,
    min_samples_per_action,
    run_evolution,
)


# ── env ──────────────────────────────────────────────────────────────────


def test_defaults(monkeypatch):
    monkeypatch.delenv("CRYPTO_AINC_EVOLVE_DRY_RUN", raising=False)
    monkeypatch.delenv("CRYPTO_AINC_EVOLVE_MAX_DELTA", raising=False)
    monkeypatch.delenv("CRYPTO_AINC_EVOLVE_EMA_ALPHA", raising=False)
    monkeypatch.delenv("CRYPTO_AINC_EVOLVE_MIN_SAMPLES", raising=False)
    # default 안전: dry_run=True
    assert evolve_dry_run() is True
    assert max_delta_rate() == 0.20
    assert ema_alpha() == 0.20
    assert min_samples_per_action() == 5


def test_dry_run_off(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_DRY_RUN", "0")
    assert evolve_dry_run() is False


def test_max_delta_clamped(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MAX_DELTA", "2.0")
    assert max_delta_rate() == 1.0
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MAX_DELTA", "-1.0")
    assert max_delta_rate() == 0.0


# ── _within_window ──────────────────────────────────────────────────────


def test_within_window_recent():
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    assert _within_window(rec, since) is True


def test_within_window_old():
    since = datetime.now(timezone.utc) - timedelta(hours=1)
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat(timespec="seconds")
    assert _within_window({"ts": old_ts}, since) is False


def test_within_window_no_ts():
    since = datetime.now(timezone.utc)
    assert _within_window({}, since) is False


# ── _cap_delta / _ema ────────────────────────────────────────────────────


def test_cap_delta_within_range():
    # current=1.0, target=1.15, max_rate=0.20 → 새 값 1.15 (cap 안)
    assert _cap_delta(1.15, 1.0, 0.20) == 1.15


def test_cap_delta_capped_upward():
    # current=1.0, target=1.5, max_rate=0.20 → cap 1.2
    assert _cap_delta(1.5, 1.0, 0.20) == 1.2


def test_cap_delta_capped_downward():
    # current=1.0, target=0.3, max_rate=0.20 → cap 0.8
    assert _cap_delta(0.3, 1.0, 0.20) == 0.8


def test_cap_delta_from_zero():
    # current=0 → 임의 작은 target × rate
    assert _cap_delta(1.5, 0, 0.20) == pytest.approx(0.30, abs=1e-9)


def test_ema_simple():
    # EMA(prev=1.0, new=2.0, alpha=0.2) = 1.0 * 0.8 + 2.0 * 0.2 = 1.2
    assert abs(_ema(1.0, 2.0, 0.2) - 1.2) < 1e-9


# ── aggregate_action_stats ──────────────────────────────────────────────


def test_aggregate_empty():
    assert aggregate_action_stats([]) == {}


def test_aggregate_basic():
    records = [
        {"action": "ADD_PARTIAL", "executed": True, "confidence": 0.8, "fallback": False},
        {"action": "ADD_PARTIAL", "executed": True, "confidence": 0.7, "fallback": False},
        {"action": "ADD_PARTIAL", "executed": False, "confidence": 0.6, "fallback": True},
        {"action": "HOLD", "executed": True, "confidence": 0.5, "fallback": False},
    ]
    out = aggregate_action_stats(records)
    add = out["ADD_PARTIAL"]
    assert add.samples == 3
    assert abs(add.avg_confidence - 0.7) < 1e-6
    assert abs(add.success_rate - 2/3) < 1e-3   # round(.,4) 적용
    assert abs(add.fallback_rate - 1/3) < 1e-3
    hold = out["HOLD"]
    assert hold.samples == 1


def test_aggregate_skips_no_action():
    out = aggregate_action_stats([{"executed": True, "confidence": 0.9}])
    assert out == {}


# ── derive_weapon_deltas ────────────────────────────────────────────────


def test_derive_weapon_insufficient_samples(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_SAMPLES", "10")
    stats = {
        "ADD_PARTIAL": ActionStats("ADD_PARTIAL", samples=3, avg_confidence=0.8,
                                    success_rate=1.0, fallback_rate=0.0, avg_reward=0.8),
    }
    out = derive_weapon_deltas(stats, {"TrendPullbackSignal": 1.0})
    assert out == {}   # 표본 부족 → 변경 X


def test_derive_weapon_positive_signal(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_SAMPLES", "3")
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MAX_DELTA", "0.20")
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_EMA_ALPHA", "0.20")
    stats = {
        "ADD_PARTIAL": ActionStats("ADD_PARTIAL", samples=10, avg_confidence=0.85,
                                    success_rate=0.9, fallback_rate=0.0, avg_reward=0.85),
    }
    out = derive_weapon_deltas(stats, {"TrendPullbackSignal": 1.0, "MomentumBurstSignal": 1.0})
    assert "TrendPullbackSignal" in out
    # 양의 reward → 양의 delta
    assert out["TrendPullbackSignal"] > 0


def test_derive_weapon_no_change_when_neutral(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_SAMPLES", "1")
    stats = {
        "ADD_PARTIAL": ActionStats("ADD_PARTIAL", samples=10, avg_confidence=0.5,
                                    success_rate=0.5, fallback_rate=0.0, avg_reward=0.5),
    }
    # reward = 0.5 (정확히 중립) → signal = 0 → delta 0
    out = derive_weapon_deltas(stats, {"TrendPullbackSignal": 1.0})
    assert out == {}


# ── derive_trigger_deltas ──────────────────────────────────────────────


def test_derive_trigger_positive(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_SAMPLES", "3")
    stats = {
        "ADD_PARTIAL": ActionStats("ADD_PARTIAL", samples=10, avg_confidence=0.85,
                                    success_rate=0.9, fallback_rate=0.0, avg_reward=0.8),
    }
    out = derive_trigger_deltas(stats, {"atr_spike": 1.0, "large_liquidation": 1.0})
    assert "atr_spike" in out or "large_liquidation" in out


# ── derive_persona_deltas ──────────────────────────────────────────────


def test_derive_persona_extend_horizon(monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_SAMPLES", "3")
    stats = {
        "EXTEND_HORIZON": ActionStats("EXTEND_HORIZON", samples=10, avg_confidence=0.8,
                                       success_rate=0.9, fallback_rate=0.0, avg_reward=0.7),
    }
    out = derive_persona_deltas(stats, {"SWING_TREND": 1.0})
    # success_rate 0.9 > 0.5 → SWING_TREND 가중 ↑
    assert out.get("SWING_TREND", 0) > 0


# ── load_recent_actions ────────────────────────────────────────────────


def test_load_recent_actions(monkeypatch, tmp_path):
    journal = tmp_path / "actions.jsonl"
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(journal))
    now = datetime.now(timezone.utc)
    recent_ts = now.isoformat(timespec="seconds")
    old_ts = (now - timedelta(days=2)).isoformat(timespec="seconds")
    journal.write_text(
        json.dumps({"ts": recent_ts, "action": "HOLD"}) + "\n"
        + json.dumps({"ts": old_ts, "action": "FULL_EXIT"}) + "\n"
    )
    out = load_recent_actions(window_hours=24)
    assert len(out) == 1
    assert out[0]["action"] == "HOLD"


def test_load_recent_handles_missing_file(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(tmp_path / "nonexistent.jsonl"))
    assert load_recent_actions() == []


def test_load_recent_skips_corrupt_lines(monkeypatch, tmp_path):
    journal = tmp_path / "actions.jsonl"
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(journal))
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    journal.write_text(
        json.dumps({"ts": ts, "action": "HOLD"}) + "\n"
        + "{not json}\n"
        + json.dumps({"ts": ts, "action": "TIGHTEN_SL"}) + "\n"
    )
    out = load_recent_actions(window_hours=24)
    assert len(out) == 2


# ── run_evolution (e2e mock) ───────────────────────────────────────────


def test_run_evolution_dry_run(monkeypatch, tmp_path):
    journal = tmp_path / "actions.jsonl"
    history = tmp_path / "evo_history.jsonl"
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(journal))
    monkeypatch.setenv("CRYPTO_AINC_EVOLUTION_HISTORY", str(history))
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_DRY_RUN", "1")
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_SAMPLES", "3")

    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines = []
    for i in range(10):
        lines.append(json.dumps({
            "ts": ts, "action": "ADD_PARTIAL", "executed": True,
            "confidence": 0.85, "fallback": False,
        }))
    journal.write_text("\n".join(lines) + "\n")

    update = run_evolution(
        current_weapon_weights={"TrendPullbackSignal": 1.0, "MomentumBurstSignal": 1.0},
        current_trigger_weights={"atr_spike": 1.0},
        current_persona_mults={},
    )
    assert update.dry_run is True
    assert update.applied is False
    assert update.n_records == 10
    # weapon delta 발생
    assert update.weapon_weight_deltas
    # history 기록 됨
    assert history.exists()
    entry = json.loads(history.read_text().strip().split("\n")[0])
    assert entry["n_records"] == 10
    assert entry["dry_run"] is True


def test_run_evolution_no_records(monkeypatch, tmp_path):
    journal = tmp_path / "actions.jsonl"
    history = tmp_path / "evo_history.jsonl"
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(journal))
    monkeypatch.setenv("CRYPTO_AINC_EVOLUTION_HISTORY", str(history))
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_DRY_RUN", "1")
    journal.write_text("")
    update = run_evolution()
    assert update.n_records == 0
    assert update.weapon_weight_deltas == {}
    assert update.trigger_weight_deltas == {}
    assert update.persona_mult_deltas == {}


def test_run_evolution_applied_flag(monkeypatch, tmp_path):
    journal = tmp_path / "actions.jsonl"
    history = tmp_path / "evo_history.jsonl"
    monkeypatch.setenv("CRYPTO_AINC_ACTION_JOURNAL", str(journal))
    monkeypatch.setenv("CRYPTO_AINC_EVOLUTION_HISTORY", str(history))
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_DRY_RUN", "0")
    journal.write_text("")
    update = run_evolution()
    assert update.dry_run is False
    assert update.applied is True
