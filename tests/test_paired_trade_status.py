"""IMP-299: P8 학습 준비도 리포트 (read-only) 검증.

paired count + 활성화 임계(20/30/50) + self_evolution per-engine 적격(min_cell_samples).
reconstruct_positions 재사용 = 학습기와 동일 paired 정의(단일 출처).
"""
from __future__ import annotations

import json

import pytest

from scripts.analysis.paired_trade_status import run


def _pair(idx, engine, entry=100.0, exit_px=105.0, isl=95.0):
    oid, cid = f"o{idx}", f"c{idx}"
    opener = {"id": oid, "symbol": "BTCUSDT", "direction": "LONG", "side": "BUY",
              "pair_id": cid, "price": entry, "qty": 1.0, "signal": engine,
              "initial_entry_price": entry, "initial_stop_loss": isl,
              "note": "", "ts": f"2026-06-01T00:{idx % 60:02d}:00+09:00"}
    closer = {"id": cid, "symbol": "BTCUSDT", "direction": "LONG", "side": "SELL",
              "pair_id": oid, "price": exit_px, "qty": 1.0, "note": "full_close",
              "ts": f"2026-06-01T01:{idx % 60:02d}:00+09:00"}
    return [opener, closer]


def _write(tmp_path, trades):
    p = tmp_path / "trade_log.json"
    p.write_text(json.dumps(trades), encoding="utf-8")
    return p


def test_empty_trade_log(tmp_path):
    p = _write(tmp_path, [])
    r = run(p)
    assert r["n_paired"] == 0
    assert r["activation_readiness"]["kelly_shadow_n>=20"] is False
    assert r["activation_readiness"]["next_threshold"] == "kelly@20"


def test_activation_thresholds(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "30")
    trades = []
    for i in range(25):  # 25 paired → kelly(20) yes, bayesian(30) no
        trades += _pair(i, "EngineA")
    r = run(_write(tmp_path, trades))
    assert r["n_paired"] == 25
    a = r["activation_readiness"]
    assert a["kelly_shadow_n>=20"] is True
    assert a["bayesian_shadow_n>=30"] is False
    assert a["bandit_shadow_n>=50"] is False
    assert a["next_threshold"] == "bayesian@30"
    assert a["remaining_to_next"] == 5


def test_self_evolution_eligibility(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_AINC_EVOLVE_MIN_CELL_SAMPLES", "5")
    trades = []
    for i in range(6):       # EngineA: 6 ≥ 5 → eligible
        trades += _pair(i, "EngineA")
    for i in range(100, 103):  # EngineB: 3 < 5 → not eligible
        trades += _pair(i, "EngineB")
    r = run(_write(tmp_path, trades))
    assert r["n_paired"] == 9
    assert r["self_evolution"]["n_eligible_engine_cells"] == 1
    assert r["by_engine"]["EngineA"]["self_evolution_eligible"] is True
    assert r["by_engine"]["EngineB"]["self_evolution_eligible"] is False
    assert r["by_engine"]["EngineB"]["remaining_to_min"] == 2


def test_read_only_flag_and_no_policy(tmp_path):
    r = run(_write(tmp_path, _pair(1, "EngineA")))
    assert r["read_only"] is True
    assert "weapon" not in json.dumps(r).lower() or "무변경" in r["note"]
    assert r["n_net_r_ready"] >= 0


def _pair_styled(idx, engine, trade_style=None, entry=100.0, exit_px=105.0, isl=95.0):
    """trade_style 부여 가능한 pair (IMP-347 3뷰 검증용)."""
    legs = _pair(idx, engine, entry=entry, exit_px=exit_px, isl=isl)
    if trade_style is not None:
        legs[0]["trade_style"] = trade_style
    return legs


def test_imp347_three_view_split(tmp_path):
    """IMP-347: all_time_raw=전체, post_instrumentation=trade_style 부여만(레거시 제외)."""
    trades = []
    for i in range(5):                      # 레거시(trade_style 없음) 5
        trades += _pair_styled(i, "EngineA", trade_style=None)
    for i in range(10, 17):                 # 계측(scalp) 7
        trades += _pair_styled(i, "EngineA", trade_style="scalp")
    r = run(_write(tmp_path, trades))
    v = r["views"]
    assert set(v) == {"all_time_raw", "guarded_windowed", "post_instrumentation"}
    assert v["all_time_raw"]["n"] == 12          # 전체
    assert v["post_instrumentation"]["n"] == 7   # trade_style 부여만
    assert "views_note" in r
