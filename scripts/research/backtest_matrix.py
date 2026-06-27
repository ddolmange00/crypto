#!/usr/bin/env python3
"""무기 세트 × TF 매트릭스 자동 백테스트.

사용:
    python3 scripts/backtest_matrix.py
    python3 scripts/backtest_matrix.py --symbol BTCUSDT --years 5

결과:
- reports/matrix_<symbol>_<date>.json — 전체 결과
- 콘솔: TF별 챔피언 + 통합 비교 테이블

memory/feedback_perfection_standard.md 합격 기준:
- PF ≥ 1.2 + 거래수 ≥ 50 + 양수 P&L → ✅
- 그 외 → ❌

Refs: feedback_weapon_sets.md, feedback_perfection_standard.md
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

# 프로젝트 root를 path에 추가
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.infra.backtest.engine_presets import PRESETS, resolve_preset
from engine.infra.backtest.metrics import compute_metrics
from engine.infra.backtest.simulator import BacktestConfig, BacktestSimulator

logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


# TF 분류 — feedback_perfection_standard.md
SCALP_TFS = ["5m", "15m", "30m", "1h"]
SWING_TFS = ["4h", "1d", "1w"]
ALL_TFS = SCALP_TFS + SWING_TFS

# 테스트할 무기 세트 (8개 사전 정의 + ALL)
TEST_PRESETS = [
    "ALL", "CORE", "TREND_HUNTER", "DIVERGENCE_PACK",
    "SCALP_KING", "SWING_LORD", "EVENT_HUNTER", "MEAN_REVERT", "TOP5_1H",
]

# 합격 기준
MIN_PF = 1.2
MIN_TRADES = 50

REPORTS_DIR = Path(__file__).resolve().parents[2] / "reports"


def run_single(symbol: str, tf: str, preset: str, years: int,
               risk_pct: float, leverage: int, min_score: int) -> Dict[str, Any]:
    """단일 (tf, preset) 백테스트 → 결과 dict."""
    enabled = resolve_preset(preset)
    config = BacktestConfig(
        symbol=symbol,
        primary_tf=tf,
        years=years,
        max_risk_per_trade_pct=risk_pct,
        max_leverage=leverage,
        min_score=min_score,
        enabled_engines=enabled,
    )
    simulator = BacktestSimulator()
    try:
        trades = simulator.run(config)
    except Exception as exc:
        return {"tf": tf, "preset": preset, "error": str(exc)}

    if not trades:
        return {
            "tf": tf, "preset": preset,
            "trades": 0, "passed": False, "reason": "no trades",
        }

    m = compute_metrics(trades, initial_balance=10_000.0)
    pf_val = m.profit_factor if m.profit_factor != float("inf") else 999.0
    passed = (
        pf_val >= MIN_PF
        and m.total_trades >= MIN_TRADES
        and m.total_pnl_usdt > 0
    )
    return {
        "tf": tf, "preset": preset,
        "trades": m.total_trades,
        "win_rate": round(m.win_rate, 4),
        "pf": round(pf_val, 3),
        "expectancy_r": round(m.expectancy_r, 4),
        "pnl_pct": round(m.total_pnl_pct, 3),
        "mdd_pct": round(m.max_drawdown_pct, 3),
        "sharpe": round(m.sharpe_ratio, 3),
        "passed": bool(passed),
    }


def print_tf_table(results: List[dict], tf: str) -> None:
    """단일 TF의 모든 preset 결과 정렬 출력."""
    rows = [r for r in results if r["tf"] == tf and "error" not in r]
    if not rows:
        return
    rows.sort(key=lambda r: r.get("pnl_pct", -999), reverse=True)
    print(f"\n=== TF: {tf} ===")
    print(f"  {'Preset':<18} {'Trades':>7} {'WR':>6} {'PF':>6} {'PnL%':>9} {'MDD%':>7} {'Sharpe':>7} {'합격'}")
    print("  " + "-" * 78)
    for r in rows:
        flag = "✅" if r.get("passed") else "❌"
        if r.get("trades", 0) == 0:
            print(f"  {r['preset']:<18}  no trades  {flag}")
            continue
        print(
            f"  {r['preset']:<18} {r['trades']:>7} "
            f"{r['win_rate']*100:>5.1f}% {r['pf']:>6.2f} "
            f"{r['pnl_pct']:>+8.2f}% {r['mdd_pct']:>6.2f}% "
            f"{r['sharpe']:>+7.2f}  {flag}"
        )


def find_champion(results: List[dict], tf: str) -> Dict[str, Any]:
    """TF의 합격(✅) 중 P&L 1위 → 챔피언."""
    qualified = [r for r in results if r["tf"] == tf and r.get("passed")]
    if not qualified:
        return {"tf": tf, "champion": None}
    qualified.sort(key=lambda r: r["pnl_pct"], reverse=True)
    top = qualified[0]
    return {"tf": tf, "champion": top["preset"], "pnl_pct": top["pnl_pct"],
            "pf": top["pf"], "sharpe": top["sharpe"]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--years", type=int, default=5)
    parser.add_argument("--risk-pct", type=float, default=0.015)
    parser.add_argument("--leverage", type=int, default=3)
    parser.add_argument("--min-score", type=int, default=60)
    parser.add_argument("--tfs", default=",".join(ALL_TFS),
                        help=f"comma-separated. default: {','.join(ALL_TFS)}")
    parser.add_argument("--presets", default=",".join(TEST_PRESETS))
    args = parser.parse_args()

    tfs = [t.strip() for t in args.tfs.split(",") if t.strip()]
    presets = [p.strip() for p in args.presets.split(",") if p.strip()]
    total = len(tfs) * len(presets)
    print(f"\n매트릭스 시작: {args.symbol} / {args.years}년 / "
          f"risk {args.risk_pct*100:.1f}% / lev {args.leverage}x / "
          f"min_score {args.min_score}")
    print(f"  {len(tfs)} TF × {len(presets)} preset = {total} 백테스트\n")

    start = time.time()
    results: List[Dict[str, Any]] = []
    for tf in tfs:
        for i, preset in enumerate(presets):
            t0 = time.time()
            r = run_single(args.symbol, tf, preset, args.years,
                           args.risk_pct, args.leverage, args.min_score)
            elapsed = time.time() - t0
            done = len(results) + 1
            status = "✅" if r.get("passed") else "❌"
            pnl = r.get("pnl_pct")
            pnl_str = f"{pnl:+6.2f}%" if pnl is not None else "  N/A "
            print(f"  [{done:>3}/{total}] {tf:>4} / {preset:<18} {pnl_str} "
                  f"PF={r.get('pf', 0):.2f} {status} ({elapsed:.1f}s)")
            results.append(r)

    elapsed = time.time() - start
    print(f"\n매트릭스 완료: {elapsed:.1f}s")

    # TF별 상세 테이블
    for tf in tfs:
        print_tf_table(results, tf)

    # 챔피언 요약
    print("\n\n=========== TF별 챔피언 ===========")
    print("  단타 (5m~1h):")
    for tf in [t for t in tfs if t in SCALP_TFS]:
        c = find_champion(results, tf)
        if c["champion"]:
            print(f"    {tf:>4}: {c['champion']:<18} (P&L {c['pnl_pct']:+.2f}% / PF {c['pf']:.2f} / Sharpe {c['sharpe']:+.2f})")
        else:
            print(f"    {tf:>4}: ❌ 합격 세트 없음")

    print("  스윙 (4h~1w):")
    for tf in [t for t in tfs if t in SWING_TFS]:
        c = find_champion(results, tf)
        if c["champion"]:
            print(f"    {tf:>4}: {c['champion']:<18} (P&L {c['pnl_pct']:+.2f}% / PF {c['pf']:.2f} / Sharpe {c['sharpe']:+.2f})")
        else:
            print(f"    {tf:>4}: ❌ 합격 세트 없음")
    print()

    # JSON 저장
    REPORTS_DIR.mkdir(exist_ok=True)
    date_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_path = REPORTS_DIR / f"matrix_{args.symbol}_{date_str}.json"
    payload = {
        "symbol": args.symbol,
        "years": args.years,
        "risk_pct": args.risk_pct,
        "leverage": args.leverage,
        "min_score": args.min_score,
        "elapsed_seconds": elapsed,
        "results": results,
        "champions_scalp": [find_champion(results, t) for t in tfs if t in SCALP_TFS],
        "champions_swing": [find_champion(results, t) for t in tfs if t in SWING_TFS],
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    print(f"저장: {out_path.relative_to(Path.cwd())}")


if __name__ == "__main__":
    main()
