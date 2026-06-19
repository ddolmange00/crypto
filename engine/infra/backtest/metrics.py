"""Backtest performance metrics computation.

Public API: compute_metrics(trades, initial_balance) -> BacktestMetrics
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List

from engine.infra.backtest.simulator import ClosedTrade


@dataclass
class BacktestMetrics:
    total_trades: int
    win_trades: int
    loss_trades: int
    win_rate: float
    profit_factor: float      # gross_win / gross_loss  (inf if no losses)
    expectancy_r: float       # mean pnl_r across all trades
    avg_win_r: float          # mean pnl_r of winning trades
    avg_loss_r: float         # mean pnl_r of losing trades (negative value)
    max_drawdown_pct: float   # peak-to-trough drawdown on equity curve (%)
    total_pnl_usdt: float
    total_pnl_pct: float      # relative to initial_balance
    sharpe_ratio: float       # annualised, rf=0, based on per-trade pnl_r
    trades_by_exit: Dict[str, int]                    # {"sl": n, "tp1": n, ...}
    trades_by_engine: Dict[str, Dict[str, float]]     # {engine_id: {win, loss, pnl}}


def compute_metrics(trades: List[ClosedTrade], initial_balance: float) -> BacktestMetrics:
    """Compute full performance metrics from a list of closed trades."""
    total = len(trades)

    if total == 0:
        return BacktestMetrics(
            total_trades=0,
            win_trades=0,
            loss_trades=0,
            win_rate=0.0,
            profit_factor=0.0,
            expectancy_r=0.0,
            avg_win_r=0.0,
            avg_loss_r=0.0,
            max_drawdown_pct=0.0,
            total_pnl_usdt=0.0,
            total_pnl_pct=0.0,
            sharpe_ratio=0.0,
            trades_by_exit={},
            trades_by_engine={},
        )

    wins    = [t for t in trades if t.pnl_usdt > 0]
    losses  = [t for t in trades if t.pnl_usdt <= 0]

    win_trades  = len(wins)
    loss_trades = len(losses)
    win_rate    = win_trades / total if total > 0 else 0.0

    gross_win  = sum(t.pnl_usdt for t in wins)
    gross_loss = abs(sum(t.pnl_usdt for t in losses))
    profit_factor = (gross_win / gross_loss) if gross_loss > 0 else float("inf")

    pnl_r_list  = [t.pnl_r for t in trades]
    expectancy_r = sum(pnl_r_list) / total

    avg_win_r  = sum(t.pnl_r for t in wins) / win_trades if win_trades else 0.0
    avg_loss_r = sum(t.pnl_r for t in losses) / loss_trades if loss_trades else 0.0

    total_pnl_usdt = sum(t.pnl_usdt for t in trades)
    total_pnl_pct  = (total_pnl_usdt / initial_balance) * 100.0 if initial_balance > 0 else 0.0

    # Max drawdown on cumulative equity curve
    max_drawdown_pct = _compute_max_drawdown(trades, initial_balance)

    # Sharpe ratio (annualised, rf=0)
    # We treat each trade as one period. For annualisation we assume ~252 trading
    # "periods" per year; with intraday trades the per-trade approach is an
    # approximation — good enough for relative comparison between TFs.
    sharpe_ratio = _compute_sharpe(pnl_r_list)

    # Breakdown by exit reason
    trades_by_exit: Dict[str, int] = {}
    for t in trades:
        trades_by_exit[t.exit_reason] = trades_by_exit.get(t.exit_reason, 0) + 1

    # Breakdown by engine
    trades_by_engine: Dict[str, Dict[str, float]] = {}
    for t in trades:
        eid = t.engine_id
        if eid not in trades_by_engine:
            trades_by_engine[eid] = {"win": 0.0, "loss": 0.0, "pnl": 0.0}
        if t.pnl_usdt > 0:
            trades_by_engine[eid]["win"] += 1
        else:
            trades_by_engine[eid]["loss"] += 1
        trades_by_engine[eid]["pnl"] += t.pnl_usdt

    return BacktestMetrics(
        total_trades=total,
        win_trades=win_trades,
        loss_trades=loss_trades,
        win_rate=win_rate,
        profit_factor=profit_factor,
        expectancy_r=expectancy_r,
        avg_win_r=avg_win_r,
        avg_loss_r=avg_loss_r,
        max_drawdown_pct=max_drawdown_pct,
        total_pnl_usdt=total_pnl_usdt,
        total_pnl_pct=total_pnl_pct,
        sharpe_ratio=sharpe_ratio,
        trades_by_exit=trades_by_exit,
        trades_by_engine=trades_by_engine,
    )


def _compute_max_drawdown(trades: List[ClosedTrade], initial_balance: float) -> float:
    """Compute max peak-to-trough drawdown percentage on equity curve."""
    equity = initial_balance
    peak   = initial_balance
    max_dd = 0.0

    for t in trades:
        equity += t.pnl_usdt
        if equity > peak:
            peak = equity
        if peak > 0:
            dd = (peak - equity) / peak * 100.0
            if dd > max_dd:
                max_dd = dd

    return max_dd


def _compute_sharpe(pnl_r_list: List[float]) -> float:
    """Annualised Sharpe ratio from per-trade R multiples (rf=0)."""
    n = len(pnl_r_list)
    if n < 2:
        return 0.0

    mean_r = sum(pnl_r_list) / n
    variance = sum((r - mean_r) ** 2 for r in pnl_r_list) / (n - 1)
    if variance <= 0:
        return 0.0

    std_r = math.sqrt(variance)
    # Annualise assuming 252 trades per year (reasonable for intraday)
    annualisation = math.sqrt(252)
    return (mean_r / std_r) * annualisation
