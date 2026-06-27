"""IMP-031 — Walk-Forward Out-of-Sample validator.

Runs one backtest over ``--years`` history, then splits the closed
trades chronologically: first ``(1 - oos_ratio)`` portion = In-Sample
(IS), final ``oos_ratio`` portion = Out-of-Sample (OOS). Computes
metrics on each split and applies acceptance criteria from
``~/aibrain/library/domains/crypto/ideas/IMP-031_walk_forward.md``:

    OOS PF  ≥ IS PF  × 0.7      (성능 유지율 70%)
    OOS WR  ≥ IS WR  − 5%p      (승률 하락 5%p 이내)
    OOS MDD ≤ IS MDD × 1.3      (드로다운 30% 이상 증가 X)

Why split-after-the-fact instead of true expanding-window?
    Our system has no per-period parameter optimisation — preset
    engines are fixed. The validation question is therefore
    "does the *fixed* strategy keep its edge on data it never
    indirectly informed (recent unseen period)?". A chronological
    split gives that signal without re-running the simulator.

Usage::

    python3 scripts/walk_forward.py --symbol BTCUSDT --tf 1h \\
        --preset CORE --years 4 --oos-ratio 0.25
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import List, Tuple

# allow `python3 scripts/walk_forward.py` from project root
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.infra.backtest.engine_presets import list_presets, resolve_preset
from engine.infra.backtest.metrics import BacktestMetrics, compute_metrics
from engine.infra.backtest.simulator import (
    BacktestConfig,
    BacktestSimulator,
    ClosedTrade,
)


# Acceptance bands (per IMP-031 spec).
PF_RETENTION_MIN = 0.70   # OOS_PF ≥ IS_PF × 0.70
WR_DROP_MAX_PCT = 5.0     # OOS_WR ≥ IS_WR − 5pp
MDD_INFLATION_MAX = 1.30  # OOS_MDD ≤ IS_MDD × 1.30


def _split_trades(
    trades: List[ClosedTrade], oos_ratio: float
) -> Tuple[List[ClosedTrade], List[ClosedTrade], datetime]:
    """Sort by exit_time, return (IS, OOS, split_timestamp)."""
    if not trades:
        return [], [], datetime.fromtimestamp(0)
    sorted_t = sorted(trades, key=lambda t: t.exit_time)
    cutoff = int(len(sorted_t) * (1.0 - oos_ratio))
    cutoff = max(1, min(cutoff, len(sorted_t) - 1))  # both buckets non-empty
    return sorted_t[:cutoff], sorted_t[cutoff:], sorted_t[cutoff].exit_time


def _verdict(is_m: BacktestMetrics, oos_m: BacktestMetrics) -> Tuple[bool, List[str]]:
    """Apply acceptance criteria. Returns (passed, reasons)."""
    reasons: List[str] = []
    passed = True

    # Profit Factor retention
    if is_m.profit_factor is None or is_m.profit_factor <= 0:
        reasons.append("IS PF undefined or ≤0 — cannot validate")
        return False, reasons
    if oos_m.profit_factor is None:
        reasons.append("OOS PF undefined (no losers) — treat as pass for PF")
    else:
        pf_threshold = is_m.profit_factor * PF_RETENTION_MIN
        ok = oos_m.profit_factor >= pf_threshold
        reasons.append(
            f"PF retention: OOS {oos_m.profit_factor:.2f} "
            f"{'≥' if ok else '<'} {pf_threshold:.2f} (= IS {is_m.profit_factor:.2f} × 0.70)"
        )
        passed &= ok

    # Win-rate drop
    wr_threshold = is_m.win_rate - WR_DROP_MAX_PCT
    ok = oos_m.win_rate >= wr_threshold
    reasons.append(
        f"WR drop:      OOS {oos_m.win_rate:.1f}% "
        f"{'≥' if ok else '<'} {wr_threshold:.1f}% (= IS {is_m.win_rate:.1f}% − 5pp)"
    )
    passed &= ok

    # MDD inflation
    if is_m.max_drawdown_pct <= 0:
        reasons.append("IS MDD ≤ 0 — skip MDD check")
    else:
        mdd_threshold = is_m.max_drawdown_pct * MDD_INFLATION_MAX
        ok = oos_m.max_drawdown_pct <= mdd_threshold
        reasons.append(
            f"MDD inflation: OOS {oos_m.max_drawdown_pct:.2f}% "
            f"{'≤' if ok else '>'} {mdd_threshold:.2f}% (= IS {is_m.max_drawdown_pct:.2f}% × 1.30)"
        )
        passed &= ok

    return passed, reasons


def _print_report(
    symbol: str, tf: str, preset: str, years: int, oos_ratio: float,
    split_ts: datetime,
    is_trades, oos_trades,
    is_m, oos_m,
    passed: bool, reasons: List[str],
) -> dict:
    print()
    print("=" * 80)
    print(f"  WALK-FORWARD VALIDATION — {symbol} / {tf} / {preset} / {years}y")
    print("=" * 80)
    print(f"  Split timestamp (OOS start): {split_ts.isoformat()}")
    print(f"  OOS ratio:                   {oos_ratio:.0%}")
    print("-" * 80)
    print(f"  {'Metric':<22} {'IS':>14} {'OOS':>14}  {'Δ':>14}")
    print(f"  {'-'*22} {'-'*14} {'-'*14}  {'-'*14}")
    rows = [
        ("trades", len(is_trades), len(oos_trades)),
        ("win_rate %", f"{is_m.win_rate:.1f}", f"{oos_m.win_rate:.1f}"),
        ("profit_factor",
         f"{is_m.profit_factor:.2f}" if is_m.profit_factor else "—",
         f"{oos_m.profit_factor:.2f}" if oos_m.profit_factor else "—"),
        ("total_pnl_usdt", f"{is_m.total_pnl_usdt:.2f}", f"{oos_m.total_pnl_usdt:.2f}"),
        ("expectancy_R", f"{is_m.expectancy_r:.3f}", f"{oos_m.expectancy_r:.3f}"),
        ("max_drawdown %", f"{is_m.max_drawdown_pct:.2f}", f"{oos_m.max_drawdown_pct:.2f}"),
        ("sharpe", f"{is_m.sharpe_ratio:.3f}", f"{oos_m.sharpe_ratio:.3f}"),
    ]
    for label, a, b in rows:
        print(f"  {label:<22} {str(a):>14} {str(b):>14}")
    print("-" * 80)
    print("  Acceptance criteria:")
    for r in reasons:
        print(f"    • {r}")
    print("-" * 80)
    verdict_str = "✅ PASS" if passed else "❌ FAIL — risk of overfitting"
    print(f"  Verdict: {verdict_str}")
    print("=" * 80)

    return {
        "symbol": symbol, "tf": tf, "preset": preset, "years": years,
        "oos_ratio": oos_ratio,
        "split_timestamp": split_ts.isoformat(),
        "is": {
            "trades": len(is_trades), "win_rate": is_m.win_rate,
            "profit_factor": is_m.profit_factor, "total_pnl": is_m.total_pnl_usdt,
            "expectancy_r": is_m.expectancy_r,
            "max_drawdown_pct": is_m.max_drawdown_pct,
            "sharpe_ratio": is_m.sharpe_ratio,
        },
        "oos": {
            "trades": len(oos_trades), "win_rate": oos_m.win_rate,
            "profit_factor": oos_m.profit_factor, "total_pnl": oos_m.total_pnl_usdt,
            "expectancy_r": oos_m.expectancy_r,
            "max_drawdown_pct": oos_m.max_drawdown_pct,
            "sharpe_ratio": oos_m.sharpe_ratio,
        },
        "passed": passed,
        "reasons": reasons,
    }


def run(
    symbol: str, tf: str, preset: str, years: int,
    oos_ratio: float, report_path: str = None,
    regime: str = "neutral",
) -> dict:
    config = BacktestConfig(
        symbol=symbol, primary_tf=tf, years=years,
        enabled_engines=resolve_preset(preset),
        regime=regime,
    )
    sim = BacktestSimulator()
    trades = sim.run(config)
    if not trades:
        print(f"❌ No trades produced for {symbol}/{tf}/{preset} — cannot validate.")
        return {"error": "no_trades", "symbol": symbol, "preset": preset}

    is_trades, oos_trades, split_ts = _split_trades(trades, oos_ratio)
    if not is_trades or not oos_trades:
        print(f"❌ Split produced empty bucket (IS={len(is_trades)}, OOS={len(oos_trades)}).")
        return {"error": "empty_split", "is": len(is_trades), "oos": len(oos_trades)}

    is_m = compute_metrics(is_trades, config.initial_balance)
    oos_m = compute_metrics(oos_trades, config.initial_balance)
    passed, reasons = _verdict(is_m, oos_m)
    report = _print_report(symbol, tf, preset, years, oos_ratio, split_ts,
                           is_trades, oos_trades, is_m, oos_m, passed, reasons)

    if report_path:
        Path(report_path).write_text(json.dumps(report, indent=2, default=str))
        print(f"\n📄 Report saved: {report_path}")
    return report


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="IMP-031 Walk-Forward OOS validator")
    p.add_argument("--symbol", default="BTCUSDT")
    p.add_argument("--tf", default="1h", help="Primary timeframe")
    p.add_argument("--preset", default="CORE",
                   help=f"Engine preset. Options: {', '.join(list_presets())}")
    p.add_argument("--years", type=int, default=4,
                   help="Total history. Last 25%% goes to OOS by default")
    p.add_argument("--oos-ratio", type=float, default=0.25,
                   help="Trailing fraction of trades used as OOS (default 0.25)")
    p.add_argument("--report", default=None,
                   help="Write JSON report to this path")
    p.add_argument("--regime", default="neutral",
                   choices=["on", "neutral", "off"],
                   help="Backtest regime — selects YAML cell (default neutral)")
    return p


def main() -> None:
    args = _build_parser().parse_args()
    if not (0.05 <= args.oos_ratio <= 0.5):
        print("--oos-ratio must be in [0.05, 0.5]", file=sys.stderr)
        sys.exit(2)
    result = run(args.symbol, args.tf, args.preset, args.years,
                 args.oos_ratio, args.report, args.regime)
    sys.exit(0 if result.get("passed") else 1)


if __name__ == "__main__":
    main()
