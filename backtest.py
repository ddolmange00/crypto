#!/usr/bin/env python3
"""Backtest CLI entry point.

Usage examples:
    python3 backtest.py --symbol BTCUSDT --timeframes 15m,1h,4h --years 5
    python3 backtest.py --symbol BTCUSDT --timeframes all --years 3
    python3 backtest.py --list-cache
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List

from engine.infra.backtest.data_loader import _CACHE_DIR
from engine.infra.backtest.engine_presets import PRESETS, list_presets, resolve_preset
from engine.infra.backtest.metrics import BacktestMetrics, compute_metrics
from engine.infra.backtest.report import print_report
from engine.infra.backtest.simulator import BacktestConfig, BacktestSimulator, ClosedTrade

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

_ALL_TIMEFRAMES = ["1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w"]
_REPORTS_DIR = Path(__file__).resolve().parent / "reports"


def _list_cache() -> None:
    cache_dir = _CACHE_DIR
    if not cache_dir.exists():
        print(f"Cache directory not found: {cache_dir}")
        return

    files = sorted(cache_dir.glob("*.jsonl"))
    if not files:
        print("No cached data files found.")
        return

    print(f"\nCached files in {cache_dir}:\n")
    print(f"  {'File':<40}  {'Size':>10}  {'Lines':>10}")
    print("  " + "-" * 65)
    for f in files:
        size_kb = f.stat().st_size / 1024
        with open(f, "r") as fh:
            line_count = sum(1 for _ in fh)
        print(f"  {f.name:<40}  {size_kb:>9.1f}K  {line_count:>10,}")
    print()


def _metrics_to_dict(m: BacktestMetrics) -> dict:
    return {
        "total_trades":    m.total_trades,
        "win_trades":      m.win_trades,
        "loss_trades":     m.loss_trades,
        "win_rate":        round(m.win_rate, 4),
        "profit_factor":   m.profit_factor if m.profit_factor != float("inf") else None,
        "expectancy_r":    round(m.expectancy_r, 4),
        "avg_win_r":       round(m.avg_win_r, 4),
        "avg_loss_r":      round(m.avg_loss_r, 4),
        "max_drawdown_pct": round(m.max_drawdown_pct, 4),
        "total_pnl_usdt":  round(m.total_pnl_usdt, 4),
        "total_pnl_pct":   round(m.total_pnl_pct, 4),
        "sharpe_ratio":    round(m.sharpe_ratio, 4),
        "trades_by_exit":  m.trades_by_exit,
        "trades_by_engine": m.trades_by_engine,
    }


def _save_report(symbol: str, results: List[dict], report_out: Path | None = None) -> Path:
    if report_out is None:
        _REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
        path = _REPORTS_DIR / f"backtest_{symbol}_{date_str}.json"
    else:
        path = report_out if report_out.is_absolute() else Path.cwd() / report_out
        path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    return path


def _print_summary_table(results: List[dict]) -> None:
    """Print a comparison table for multiple timeframes."""
    if len(results) <= 1:
        return

    sep = "=" * 100
    print()
    print(sep)
    print(" MULTI-TIMEFRAME SUMMARY")
    print(sep)
    print(f"  {'TF':<6}  {'Trades':>7}  {'WinRate':>8}  {'PF':>7}  "
          f"{'ExpR':>7}  {'MDD%':>7}  {'PnL%':>8}  {'Sharpe':>7}")
    print("  " + "-" * 90)

    for r in results:
        tf     = r["timeframe"]
        m      = r["metrics"]
        pf_str = f"{m['profit_factor']:.2f}" if m["profit_factor"] is not None else "inf"
        print(
            f"  {tf:<6}  {m['total_trades']:>7}  "
            f"{m['win_rate']*100:>7.1f}%  "
            f"{pf_str:>7}  "
            f"{m['expectancy_r']:>+7.3f}R  "
            f"{m['max_drawdown_pct']:>6.2f}%  "
            f"{m['total_pnl_pct']:>+7.2f}%  "
            f"{m['sharpe_ratio']:>7.3f}"
        )

    print(sep)
    print()


def _run_one_backtest(config):
    """Worker function for multiprocessing.Pool (IMP-037).

    Top-level so it's picklable. Per-process simulator instance avoids
    cross-process shared state.
    """
    try:
        sim = BacktestSimulator()
        trades = sim.run(config)
        return (
            config,
            trades,
            sim.get_last_gate_rejections(),
            sim.get_last_enriched_validation(),
            sim.get_last_spine_gate_stats(),
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Backtest worker failed for %s/%s: %s",
                     config.symbol, config.primary_tf, exc, exc_info=True)
        return (config, None, {}, {}, {})


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CRYPTO_PROJECT backtest runner",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--symbol", default="BTCUSDT", help="Futures symbol (default: BTCUSDT)")
    parser.add_argument(
        "--timeframes",
        default="15m",
        help="Comma-separated list of TFs, or 'all' (default: 15m)",
    )
    parser.add_argument("--years", type=int, default=5, help="Years of history (default: 5)")
    parser.add_argument(
        "--initial-balance", type=float, default=10_000.0,
        help="Starting equity in USDT (default: 10000)",
    )
    parser.add_argument(
        "--risk-pct", type=float, default=0.015,
        help="Max risk per trade as fraction of balance (default: 0.015 = 1.5%%, high-return mode)",
    )
    parser.add_argument(
        "--leverage", type=int, default=3,
        help="Max leverage (default: 3x, high-return mode)",
    )
    parser.add_argument(
        "--fee-rate", type=float, default=0.0004,
        help="Taker fee per side (default: 0.0004 = 0.04%%)",
    )
    parser.add_argument(
        "--min-score", type=int, default=0,
        help="Minimum analysis_score to enter a trade (default: 0 = no filter)",
    )
    parser.add_argument(
        "--no-alt-gate",
        action="store_true",
        help="Disable simulator alt_gate filtering for raw-engine research only",
    )
    parser.add_argument(
        "--dynamic-regime",
        action="store_true",
        help="per-bar regime 을 daily_bias verdict 에서 동적 산출(live SSOT) + 리포트에 "
             "per-regime×side 성과 분해(regime별 숏 edge 측정용; IMP-091 데이터게이트). "
             "default OFF=정적 config.regime(기존 동작).",
    )
    parser.add_argument(
        "--preset", type=str, default="ALL",
        help=f"무기 세트 — 활성화할 시그널 엔진 조합. 옵션: {', '.join(list_presets())}",
    )
    parser.add_argument("--list-presets", action="store_true", help="사용 가능한 세트 목록 출력 후 종료")
    parser.add_argument("--list-cache", action="store_true", help="List cached data files and exit")
    # IMP-037 (2026-05-23): timeframe-level parallelism via multiprocessing.
    parser.add_argument(
        "--parallel", action="store_true",
        help="여러 timeframe 을 multiprocessing.Pool 로 병렬 실행 (IMP-037)",
    )
    parser.add_argument(
        "--workers", type=int, default=0,
        help="--parallel 워커 수. 0=cpu_count() (default 0)",
    )
    parser.add_argument(
        "--report-out",
        type=Path,
        help="Write JSON report to an explicit path. Used by nightly backtest jobs to avoid same-day overwrite.",
    )
    args = parser.parse_args()

    if args.list_cache:
        _list_cache()
        return

    if args.list_presets:
        print("\n=== 시그널 무기 세트 ===")
        for name in list_presets():
            engines = PRESETS[name]
            if engines is None:
                print(f"  {name:<18}  (전체 엔진)")
            else:
                print(f"  {name:<18}  {len(engines)}개: {sorted(engines)}")
        print()
        return

    enabled = resolve_preset(args.preset)
    preset_label = args.preset.upper()

    symbol = args.symbol.upper()

    if args.timeframes.strip().lower() == "all":
        timeframes = _ALL_TIMEFRAMES
    else:
        timeframes = [tf.strip() for tf in args.timeframes.split(",") if tf.strip()]

    if not timeframes:
        print("ERROR: No timeframes specified.", file=sys.stderr)
        sys.exit(1)

    simulator = BacktestSimulator()
    all_results: List[dict] = []

    configs = [
        BacktestConfig(
            symbol=symbol, primary_tf=tf, years=args.years,
            initial_balance=args.initial_balance,
            max_risk_per_trade_pct=args.risk_pct,
            max_leverage=args.leverage, fee_rate=args.fee_rate,
            min_score=args.min_score, enabled_engines=enabled,
            apply_alt_gate=not args.no_alt_gate,
            dynamic_regime=args.dynamic_regime,
        )
        for tf in timeframes
    ]

    if args.parallel and len(configs) > 1:
        # IMP-037 — multiprocessing.Pool 병렬 실행.
        from multiprocessing import Pool, cpu_count
        workers = args.workers if args.workers > 0 else cpu_count()
        workers = min(workers, len(configs))
        logger.info("Parallel backtest: %d workers × %d timeframes", workers, len(configs))
        with Pool(workers) as pool:
            outputs = pool.map(_run_one_backtest, configs)
        for config, trades, gate_rejections, enriched_validation, spine_gate_stats in outputs:
            if trades is None:
                continue
            metrics = compute_metrics(trades, config.initial_balance)
            print_report(metrics, config, trades, gate_rejections, spine_gate_stats)
            all_results.append({
                "symbol": symbol,
                "timeframe": config.primary_tf,
                "years": args.years,
                "metrics": _metrics_to_dict(metrics),
                "gate_rejections": gate_rejections,
                "enriched_validation": enriched_validation,
                "spine_gate_stats": spine_gate_stats,
            })
    else:
        for config in configs:
            logger.info("--- Running backtest: %s / %s ---", symbol, config.primary_tf)
            try:
                trades: List[ClosedTrade] = simulator.run(config)
                gate_rejections = simulator.get_last_gate_rejections()
                enriched_validation = simulator.get_last_enriched_validation()
                spine_gate_stats = simulator.get_last_spine_gate_stats()
            except Exception as exc:
                logger.error("Backtest failed for %s/%s: %s",
                             symbol, config.primary_tf, exc, exc_info=True)
                continue

            metrics = compute_metrics(trades, config.initial_balance)
            print_report(metrics, config, trades, gate_rejections, spine_gate_stats)
            all_results.append({
                "symbol": symbol,
                "timeframe": config.primary_tf,
                "years": args.years,
                "metrics": _metrics_to_dict(metrics),
                "gate_rejections": gate_rejections,
                "enriched_validation": enriched_validation,
                "spine_gate_stats": spine_gate_stats,
            })

    if not all_results:
        logger.error("No results to save.")
        sys.exit(1)

    _print_summary_table(all_results)

    report_path = _save_report(symbol, all_results, args.report_out)
    logger.info("Report saved to: %s", report_path)


if __name__ == "__main__":
    main()
