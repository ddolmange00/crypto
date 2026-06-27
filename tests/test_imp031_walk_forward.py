"""IMP-031: walk_forward split + verdict logic (no network)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List

import pytest

from engine.infra.backtest.metrics import BacktestMetrics
from scripts.research.walk_forward import _split_trades, _verdict


@dataclass
class _T:
    """Stand-in for ClosedTrade — only exit_time matters for split."""
    exit_time: datetime


def _trades(n: int) -> List[_T]:
    base = datetime(2024, 1, 1, tzinfo=timezone.utc)
    return [_T(exit_time=base + timedelta(hours=i)) for i in range(n)]


# ── _split_trades ────────────────────────────────────────────────────

def test_split_default_ratio_25pct():
    ts = _trades(100)
    is_, oos, split_at = _split_trades(ts, 0.25)
    assert len(is_) == 75
    assert len(oos) == 25
    assert split_at == ts[75].exit_time


def test_split_small_ratio_15pct():
    ts = _trades(40)
    is_, oos, _ = _split_trades(ts, 0.15)
    assert len(is_) + len(oos) == 40
    assert len(oos) == 6


def test_split_preserves_chronology():
    ts = _trades(20)
    is_, oos, _ = _split_trades(ts, 0.25)
    assert all(is_[i].exit_time < is_[i + 1].exit_time for i in range(len(is_) - 1))
    assert is_[-1].exit_time < oos[0].exit_time


def test_split_empty_input():
    is_, oos, _ = _split_trades([], 0.25)
    assert is_ == []
    assert oos == []


def test_split_clamps_to_non_empty_buckets():
    # 2 trades with 25% ratio → cutoff=0 would empty IS — must clamp.
    ts = _trades(2)
    is_, oos, _ = _split_trades(ts, 0.25)
    assert len(is_) >= 1 and len(oos) >= 1


# ── _verdict ─────────────────────────────────────────────────────────

def _metrics(pf=1.5, wr=55.0, mdd=10.0, sharpe=1.0, trades=50,
             pnl=500.0, exp_r=0.2):
    return BacktestMetrics(
        total_trades=trades, win_trades=int(trades * wr / 100),
        loss_trades=trades - int(trades * wr / 100),
        win_rate=wr, profit_factor=pf,
        expectancy_r=exp_r, avg_win_r=1.0, avg_loss_r=-1.0,
        max_drawdown_pct=mdd, total_pnl_usdt=pnl,
        total_pnl_pct=pnl / 10000 * 100, sharpe_ratio=sharpe,
        trades_by_exit={}, trades_by_engine={},
    )


def test_verdict_pass_when_oos_holds():
    is_ = _metrics(pf=2.0, wr=60.0, mdd=10.0)
    oos = _metrics(pf=1.6, wr=58.0, mdd=11.0)
    passed, reasons = _verdict(is_, oos)
    assert passed is True
    assert any("PF retention" in r for r in reasons)


def test_verdict_fail_pf_collapse():
    is_ = _metrics(pf=2.0, wr=60.0, mdd=10.0)
    oos = _metrics(pf=1.0, wr=58.0, mdd=11.0)  # PF=1.0 < 2.0×0.7=1.4
    passed, _ = _verdict(is_, oos)
    assert passed is False


def test_verdict_fail_wr_drop():
    is_ = _metrics(pf=2.0, wr=60.0, mdd=10.0)
    oos = _metrics(pf=1.6, wr=50.0, mdd=11.0)  # WR drop > 5pp
    passed, _ = _verdict(is_, oos)
    assert passed is False


def test_verdict_fail_mdd_inflation():
    is_ = _metrics(pf=2.0, wr=60.0, mdd=10.0)
    oos = _metrics(pf=1.6, wr=58.0, mdd=14.0)  # MDD > 10×1.3=13
    passed, _ = _verdict(is_, oos)
    assert passed is False


def test_verdict_is_pf_undefined_fails():
    is_ = _metrics(pf=None, wr=60.0, mdd=10.0)
    oos = _metrics(pf=1.6, wr=58.0, mdd=11.0)
    passed, reasons = _verdict(is_, oos)
    assert passed is False
    assert any("IS PF undefined" in r for r in reasons)


def test_verdict_oos_pf_undefined_treated_as_pass_for_pf():
    is_ = _metrics(pf=1.5, wr=60.0, mdd=10.0)
    oos = _metrics(pf=None, wr=58.0, mdd=11.0)
    passed, reasons = _verdict(is_, oos)
    # Other criteria still pass → overall pass.
    assert passed is True
    assert any("OOS PF undefined" in r for r in reasons)
