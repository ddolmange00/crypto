"""tests/test_param_optimizer.py — Loop B 파라미터 옵티마이저 (R10-3).

walk-forward holdout 게이트(과적합 채택 차단) + env 원복 검증.
실 backtest(네트워크) 없이 injectable backtest_fn 으로 격리.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta

import pytest

from engine.infra.backtest.simulator import ClosedTrade
from engine.infra.backtest.param_optimizer import (
    make_backtest_fn,
    optimize_param,
    optimize_params,
    _combos,
    _split_by_time,
)

_BASE = datetime(2026, 1, 1)


def _trade(i: int, pnl_r: float) -> ClosedTrade:
    return ClosedTrade(
        entry_time=_BASE + timedelta(hours=i),
        exit_time=_BASE + timedelta(hours=i, minutes=30),
        side="long", entry_price=100.0, exit_price=101.0, quantity=1.0,
        pnl_usdt=pnl_r * 10.0, pnl_r=pnl_r,
        exit_reason="tp1" if pnl_r > 0 else "sl", engine_id="TrendPullback",
        analysis_score=70,
    )


def _seq(pnls: list) -> list:
    """pnl_r 시퀀스(시간순) → ClosedTrade list (entry_time 인덱스 증가)."""
    return [_trade(i, p) for i, p in enumerate(pnls)]


# ─────────────────────────────────────────────────────────────────────────────
# walk-forward 분할
# ─────────────────────────────────────────────────────────────────────────────
def test_split_by_time_70_30():
    train, holdout = _split_by_time(_seq([1.0] * 10), 0.7)
    assert len(train) == 7 and len(holdout) == 3
    assert train[0].entry_time < holdout[0].entry_time  # 시간순 분할


def test_split_empty():
    assert _split_by_time([], 0.7) == ([], [])


# ─────────────────────────────────────────────────────────────────────────────
# accept / reject
# ─────────────────────────────────────────────────────────────────────────────
def test_accept_when_train_best_and_holdout_passes():
    grid = [0.8, 1.5]

    def bt(v):
        return _seq([1.0] * 10) if v == 1.5 else _seq([-1.0] * 10)

    res = optimize_param("atr_sl_mult", grid, bt,
                         min_holdout_trades=3, min_holdout_pf=1.2, baseline_value=1.3)
    assert res.best_value == 1.5      # train expectancy 최고 + holdout 통과
    assert res.accepted is True
    assert res.baseline_value == 1.3


def test_reject_when_holdout_fails():
    """train 은 좋은데 holdout 에서 무너지면 채택 안 함 (과적합 차단)."""
    grid = [1.5]

    def bt(v):
        return _seq([1.0] * 7 + [-2.0] * 3)  # train 7승 → holdout 3패

    res = optimize_param("atr_sl_mult", grid, bt,
                         min_holdout_trades=3, min_holdout_pf=1.2)
    assert res.accepted is False
    assert res.best_value is None       # 미채택 → 변경 안 함
    assert "REJECT" in res.reason


def test_reject_when_too_few_holdout_trades():
    grid = [1.5]

    def bt(v):
        return _seq([1.0] * 4)  # split 0.7 → train 2 / holdout 2 < 3

    res = optimize_param("atr_sl_mult", grid, bt, min_holdout_trades=3, min_holdout_pf=1.2)
    assert res.accepted is False
    assert res.best_value is None


def test_empty_grid():
    res = optimize_param("atr_sl_mult", [], lambda v: [])
    assert res.accepted is False
    assert res.reason == "empty_grid"


def test_per_value_recorded():
    grid = [0.8, 1.5]

    def bt(v):
        return _seq([1.0] * 10) if v == 1.5 else _seq([-1.0] * 10)

    res = optimize_param("atr_sl_mult", grid, bt, min_holdout_trades=3)
    assert len(res.per_value) == 2
    assert {v.value for v in res.per_value} == {0.8, 1.5}


# ─────────────────────────────────────────────────────────────────────────────
# production backtest_fn — env set/restore + weapon_weight parity ON
# ─────────────────────────────────────────────────────────────────────────────
def test_make_backtest_fn_sets_and_restores_env(monkeypatch):
    monkeypatch.delenv("CRYPTO_TH__ATR_SL_MULT", raising=False)
    seen = {}
    import engine.infra.backtest.simulator as sim

    def fake_run(self, config):
        seen["env"] = os.environ.get("CRYPTO_TH__ATR_SL_MULT")
        seen["apply_ww"] = config.apply_weapon_weights
        seen["years"] = config.years
        return []

    monkeypatch.setattr(sim.BacktestSimulator, "run", fake_run)
    fn = make_backtest_fn("atr_sl_mult", symbol="BTCUSDT", primary_tf="15m", years=1)
    fn(1.5)
    assert seen["env"] == "1.5"          # 실행 중 CRYPTO_TH__ 설정
    assert seen["apply_ww"] is True      # weapon_weight parity ON (R10-1)
    assert seen["years"] == 1
    assert os.environ.get("CRYPTO_TH__ATR_SL_MULT") is None  # 실행 후 원복(누수 0)


def test_make_backtest_fn_restores_prior_env(monkeypatch):
    monkeypatch.setenv("CRYPTO_TH__ATR_SL_MULT", "0.9")
    import engine.infra.backtest.simulator as sim
    monkeypatch.setattr(sim.BacktestSimulator, "run", lambda self, config: [])
    fn = make_backtest_fn("atr_sl_mult", symbol="BTCUSDT", primary_tf="15m")
    fn(1.5)
    assert os.environ.get("CRYPTO_TH__ATR_SL_MULT") == "0.9"  # 기존값 원복


# ─────────────────────────────────────────────────────────────────────────────
# 멀티파라미터 (optimize_params)
# ─────────────────────────────────────────────────────────────────────────────
def test_combos_cartesian():
    cs = _combos({"a": [1, 2], "b": [10, 20]})
    assert len(cs) == 4
    assert {"a": 1, "b": 10} in cs and {"a": 2, "b": 20} in cs


def test_multi_accept_best_combo():
    grids = {"atr_sl_mult": [0.8, 1.5], "grade_min": [55, 65]}

    def bt(combo):
        # 오직 (1.5, 65) 조합만 흑자(train+holdout) — 나머지는 적자
        if combo == {"atr_sl_mult": 1.5, "grade_min": 65}:
            return _seq([1.0] * 10)
        return _seq([-1.0] * 10)

    res = optimize_params(grids, bt, min_holdout_trades=3, min_holdout_pf=1.2)
    assert res.accepted is True
    assert res.best_combo == {"atr_sl_mult": 1.5, "grade_min": 65}


def test_multi_reject_when_no_combo_holds_out():
    grids = {"atr_sl_mult": [0.8, 1.5]}

    def bt(combo):
        return _seq([1.0] * 7 + [-2.0] * 3)  # train 좋고 holdout 무너짐

    res = optimize_params(grids, bt, min_holdout_trades=3, min_holdout_pf=1.2)
    assert res.accepted is False
    assert res.best_combo is None


def test_multi_explosion_guard_raises():
    grids = {"a": list(range(10)), "b": list(range(10))}  # 100 combos
    with pytest.raises(ValueError):
        optimize_params(grids, lambda c: [], max_combos=64)


def test_multi_persist_accepted_combo(tmp_path):
    from engine.decide.signal.engine_params_store import persist_accepted_combo, load_engine_params
    grids = {"atr_sl_mult": [1.5], "grade_min": [65]}

    def bt(combo):
        return _seq([1.0] * 10)

    res = optimize_params(grids, bt, min_holdout_trades=3, min_holdout_pf=1.2)
    p = tmp_path / "ep.json"
    assert persist_accepted_combo(res, path=p) is True
    assert load_engine_params(path=p) == {"atr_sl_mult": 1.5, "grade_min": 65}
