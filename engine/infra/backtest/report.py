"""Backtest result reporter — prints a human-readable summary to stdout."""

from __future__ import annotations

from typing import Dict, List, Optional

from engine.infra.backtest.metrics import BacktestMetrics
from engine.infra.backtest.simulator import BacktestConfig, ClosedTrade


def print_report(
    metrics: BacktestMetrics,
    config: BacktestConfig,
    trades: List[ClosedTrade],
    gate_rejections: Optional[Dict[str, int]] = None,
    spine_gate_stats: Optional[dict] = None,
) -> None:
    """Print a formatted backtest report to stdout."""
    sep = "=" * 64
    thin = "-" * 64

    print()
    print(sep)
    print(" BACKTEST REPORT")
    print(sep)

    # ---- Configuration summary ----
    print(f"  Symbol        : {config.symbol}")
    print(f"  Timeframe     : {config.primary_tf}")
    print(f"  Period        : {config.years} year(s)")
    print(f"  Initial bal   : ${config.initial_balance:,.2f}")
    print(f"  Risk/trade    : {config.max_risk_per_trade_pct * 100:.2f}%")
    print(f"  Max leverage  : {config.max_leverage}x")
    print(f"  Fee rate      : {config.fee_rate * 100:.3f}%/side")
    print(f"  Alt-gate      : {'on' if config.apply_alt_gate else 'off'}")
    # P4 Slice-3a: fill 모델(진입 next-open / TP penetration) 표기 — 낙관 편향 축소 적용 여부 가시화.
    fill_model = (spine_gate_stats or {}).get("fill_model") or {}
    if fill_model:
        print(f"  Fill model    : entry={fill_model.get('entry', '?')}  "
              f"tp={fill_model.get('tp_fill', '?')}")
    print(thin)

    if gate_rejections:
        total_gate_rejections = sum(gate_rejections.values())
        print(f"  Alt-gate skips: {total_gate_rejections}")
        sorted_reasons = sorted(
            gate_rejections.items(),
            key=lambda item: (-item[1], item[0]),
        )
        for reason, count in sorted_reasons[:10]:
            print(f"    {count:>5}  {reason}")
        print(thin)

    # P4 Slice-1 C4: 라이브 spine 게이트(EV+risk) 스킵 집계 — silent 제외 금지 원칙(진입을 줄인
    # 게이트는 얼마나/왜 줄였는지 표기). BacktestSimulator.get_last_spine_gate_stats() 산출.
    if spine_gate_stats:
        ev_blocked = int(spine_gate_stats.get("ev_blocked", 0) or 0)
        risk_blocked = int(spine_gate_stats.get("risk_blocked", 0) or 0)
        if ev_blocked or risk_blocked:
            print(f"  EV-gate skips : {ev_blocked}")
            print(f"  Risk skips    : {risk_blocked}")
            risk_reasons = spine_gate_stats.get("risk_block_reasons") or {}
            sorted_risk = sorted(risk_reasons.items(), key=lambda item: (-item[1], item[0]))
            for reason, count in sorted_risk[:10]:
                print(f"    {count:>5}  {reason}")
            print(thin)

    if metrics.total_trades == 0:
        print("  No trades generated.")
        print(sep)
        return

    # ---- Core metrics ----
    final_balance = config.initial_balance + metrics.total_pnl_usdt
    pnl_sign = "+" if metrics.total_pnl_usdt >= 0 else ""

    print(f"  Total trades  : {metrics.total_trades}")
    print(f"  Wins          : {metrics.win_trades}  "
          f"Losses: {metrics.loss_trades}  "
          f"Win rate: {metrics.win_rate * 100:.1f}%")
    print(f"  Total P&L     : {pnl_sign}${metrics.total_pnl_usdt:,.2f} "
          f"({pnl_sign}{metrics.total_pnl_pct:.2f}%)")
    print(f"  Final balance : ${final_balance:,.2f}")
    print(thin)

    # ---- Performance metrics ----
    pf_str = f"{metrics.profit_factor:.2f}" if metrics.profit_factor != float("inf") else "inf"
    print(f"  Profit factor : {pf_str}")
    print(f"  Expectancy R  : {metrics.expectancy_r:+.3f}R")
    print(f"  Avg win       : {metrics.avg_win_r:+.3f}R")
    print(f"  Avg loss      : {metrics.avg_loss_r:+.3f}R")
    print(f"  Max drawdown  : {metrics.max_drawdown_pct:.2f}%")
    print(f"  Sharpe ratio  : {metrics.sharpe_ratio:.3f}")
    print(thin)

    # ---- Exit breakdown ----
    print("  Exit breakdown:")
    for reason, count in sorted(metrics.trades_by_exit.items()):
        pct = count / metrics.total_trades * 100
        print(f"    {reason:<14}: {count:>5}  ({pct:.1f}%)")
    print(thin)

    # ---- Engine breakdown ----
    print("  Engine breakdown:")
    for eid, stats in sorted(metrics.trades_by_engine.items()):
        total_e = int(stats["win"] + stats["loss"])
        wr = stats["win"] / total_e * 100 if total_e > 0 else 0.0
        pnl_s = f"{stats['pnl']:+.2f}"
        print(f"    {eid:<40}: {total_e:>4} trades  WR={wr:.0f}%  P&L=${pnl_s}")
    print(thin)

    # ---- Regime × side breakdown (regime별 long/short edge — IMP-091 데이터게이트) ----
    # 각 (regime, side) 코호트별 PF/WR/meanR/P&L. dynamic_regime ON 시 per-bar regime(up/down trend·
    # chop), OFF 시 'neutral' 1버킷. "숏이 down regime 에서 edge(PF>1) 있나"를 오프라인 측정.
    from collections import defaultdict
    rs: Dict[tuple, Dict[str, float]] = defaultdict(
        lambda: {"n": 0, "win": 0, "pnl": 0.0, "gwin": 0.0, "gloss": 0.0, "sumr": 0.0}
    )
    for t in trades:
        g = rs[(getattr(t, "regime", "neutral") or "neutral", t.side)]
        g["n"] += 1
        g["pnl"] += t.pnl_usdt
        g["sumr"] += t.pnl_r
        if t.pnl_usdt > 0:
            g["win"] += 1
            g["gwin"] += t.pnl_usdt
        else:
            g["gloss"] += abs(t.pnl_usdt)
    print("  Regime × side breakdown (regime별 long/short edge):")
    print(f"    {'regime':<12} {'side':<5} {'n':>4} {'WR%':>5} {'PF':>6} {'meanR':>8} {'P&L':>11}")
    for key in sorted(rs.keys()):
        g = rs[key]
        n = int(g["n"])
        wr = g["win"] / n * 100 if n else 0.0
        pf = (g["gwin"] / g["gloss"]) if g["gloss"] > 0 else float("inf")
        pf_s = f"{pf:.2f}" if pf != float("inf") else "inf"
        mean_r = g["sumr"] / n if n else 0.0
        print(f"    {key[0]:<12} {key[1]:<5} {n:>4} {wr:>5.0f} {pf_s:>6} "
              f"{mean_r:>+8.3f} {g['pnl']:>+11.2f}")
    print(thin)

    # ---- Recent trades ----
    recent = trades[-10:]
    print(f"  Recent {len(recent)} trades:")
    header = f"  {'Entry':>19}  {'Exit':>19}  {'Side':<5}  {'Entry':>10}  {'Exit':>10}  {'PnL':>9}  {'R':>7}  {'Reason'}"
    print(header)
    print("  " + "-" * 100)
    for t in recent:
        pnl_str = f"{t.pnl_usdt:+.2f}"
        r_str   = f"{t.pnl_r:+.3f}R"
        entry_ts = t.entry_time.strftime("%Y-%m-%d %H:%M")
        exit_ts  = t.exit_time.strftime("%Y-%m-%d %H:%M")
        print(f"  {entry_ts:>19}  {exit_ts:>19}  {t.side:<5}  "
              f"{t.entry_price:>10.4f}  {t.exit_price:>10.4f}  "
              f"{pnl_str:>9}  {r_str:>7}  {t.exit_reason}")

    print(sep)
    print()
