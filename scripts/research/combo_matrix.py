#!/usr/bin/env python3
"""2-엔진 조합 전수 백테스트 매트릭스.

17개 시그널 엔진 중 AlBrooks(ALWAYS_ON_META)를 제외한 16개에서
C(16,2) = 120가지 2-엔진 조합을 전수 탐색하여 최고 성과 조합 발굴.

사용:
    python3 scripts/combo_matrix.py
    python3 scripts/combo_matrix.py --years 3 --tf 1h
    python3 scripts/combo_matrix.py --symbol BTCUSDT --years 3 --tf 1h --min-trades 30 --max-mdd 25.0 --top-n 20

결과:
- reports/combo_matrix_<date>.json — 전체 결과
- 콘솔: 상위 20개 조합 테이블

Refs: R7_20260517_조합매트릭스.md, feedback_weapon_sets.md
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from typing import Any, Dict, List

# 프로젝트 root를 path에 추가
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.infra.backtest.engine_presets import (
    ENGINE_AL_BROOKS_2E,
    ENGINE_BREAKDOWN,
    ENGINE_CVD,
    ENGINE_ELLIOTT,
    ENGINE_FEAR_GREED,
    ENGINE_FIBONACCI,
    ENGINE_FUNDING,
    ENGINE_FUNDING_CONTRA,
    ENGINE_HTF_SWING_FAILURE,
    ENGINE_LIQUIDATION,
    ENGINE_LONG_SHORT_EXTREME,
    ENGINE_MOMENTUM,
    ENGINE_TREND_PULLBACK,
    ENGINE_VWAP,
    ENGINE_VOLATILITY,
    ENGINE_WYCKOFF_SPRING,
    ENGINE_WYCKOFF_UTAD,
)
from engine.infra.backtest.metrics import compute_metrics
from engine.infra.backtest.simulator import BacktestConfig, BacktestSimulator

# 로깅은 WARNING만 출력 (INFO 로그 줄이기)
logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

REPORTS_DIR = Path(__file__).resolve().parents[2] / "reports"

# AlBrooks는 ALWAYS_ON_META → 조합 목록에서 제외 (항상 활성)
# engine_presets.py 확인 완료: ENGINE_AL_BROOKS_2E = "AlBrooksSecondEntryEngine"
BASE_ENGINE_IDS: List[str] = [
    ENGINE_TREND_PULLBACK,    # "TrendPullbackSignalEngine"
    ENGINE_BREAKDOWN,         # "BreakdownSignalEngine"
    ENGINE_VOLATILITY,        # "VolatilityContractionSignalEngine"
    ENGINE_LIQUIDATION,       # "LiquidationRecoverSignalEngine"
    ENGINE_FUNDING,           # "FundingFlowSignalEngine"
    ENGINE_FIBONACCI,         # "FibonacciPullbackSignalEngine"
    ENGINE_MOMENTUM,          # "MomentumBurstSignalEngine"
    ENGINE_ELLIOTT,           # "ElliottWaveSignalEngine"
    ENGINE_VWAP,              # "VWAPReclaimSignalEngine"
    ENGINE_CVD,               # "CVDDivergenceSignalEngine"
    ENGINE_FUNDING_CONTRA,    # "FundingContrarianSignalEngine"
    ENGINE_WYCKOFF_SPRING,    # "WyckoffSpringEngine"
    ENGINE_WYCKOFF_UTAD,      # "WyckoffUTADEngine"
    ENGINE_HTF_SWING_FAILURE, # "HTFSwingFailureEngine"
    ENGINE_LONG_SHORT_EXTREME,# "LongShortRatioExtremeEngine"
    ENGINE_FEAR_GREED,        # "FearGreedExtremeEngine"
]  # 16개 (AlBrooks 제외)


def _short_name(engine_id: str) -> str:
    """엔진 ID에서 'SignalEngine', 'Engine' suffix 제거 → 가독성 향상."""
    name = engine_id
    for suffix in ("SignalEngine", "Engine"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name


def main() -> None:
    parser = argparse.ArgumentParser(description="2-엔진 조합 전수 백테스트 매트릭스")
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--years", type=int, default=3)
    parser.add_argument("--tf", default="1h", help="primary timeframe (e.g. 1h, 4h)")
    parser.add_argument("--min-trades", type=int, default=30, help="최소 거래 수 필터")
    parser.add_argument("--max-mdd", type=float, default=25.0, help="최대 MDD%% 필터")
    parser.add_argument("--top-n", type=int, default=20, help="상위 N개 출력")
    args = parser.parse_args()

    combos = list(combinations(BASE_ENGINE_IDS, 2))
    total = len(combos)  # C(16,2) = 120

    print(f"\n2-엔진 조합 매트릭스 시작")
    print(f"  심볼: {args.symbol} / TF: {args.tf} / {args.years}년")
    print(f"  BASE 엔진: {len(BASE_ENGINE_IDS)}개 / 조합 수: {total}개")
    print(f"  필터: trades ≥ {args.min_trades}, MDD ≤ {args.max_mdd}%")
    print(f"  AlBrooks(ALWAYS_ON_META)는 모든 조합에서 자동 활성\n")

    # BacktestSimulator 1개 인스턴스 (캔들 캐시 공유 → 속도 향상)
    simulator = BacktestSimulator()

    results: List[Dict[str, Any]] = []
    start_all = time.time()

    for i, combo in enumerate(combos, 1):
        engine1, engine2 = combo
        enabled = set(combo)

        config = BacktestConfig(
            symbol=args.symbol,
            primary_tf=args.tf,
            years=args.years,
            initial_balance=10_000.0,
            enabled_engines=enabled,
        )

        t0 = time.time()
        try:
            trades = simulator.run(config)
            metrics = compute_metrics(trades, config.initial_balance)
        except Exception as exc:
            print(f"  [{i:>3}/{total}] SKIP {_short_name(engine1)} + {_short_name(engine2)}: {exc}")
            continue
        elapsed = time.time() - t0

        # metrics.py 확인 완료된 실제 필드명 사용
        pf_val = metrics.profit_factor if metrics.profit_factor != float("inf") else 999.0
        combo_str = f"{_short_name(engine1)} + {_short_name(engine2)}"

        results.append({
            "combo": list(combo),
            "combo_str": combo_str,
            "trades": metrics.total_trades,
            "win_rate": round(metrics.win_rate, 4),
            "pf": round(pf_val, 3),
            "mdd": round(metrics.max_drawdown_pct, 3),
            "sharpe": round(metrics.sharpe_ratio, 3),
            "pnl_pct": round(metrics.total_pnl_pct, 3),
            "pnl_usdt": round(metrics.total_pnl_usdt, 2),
        })

        # 10개마다 진행 상황 출력
        if i % 10 == 0:
            elapsed_total = time.time() - start_all
            remaining_combos = total - i
            avg_sec = elapsed_total / i
            eta_sec = avg_sec * remaining_combos
            print(
                f"  [{i:>3}/{total}] 완료... (경과 {elapsed_total:.0f}s / 예상 남은 {eta_sec:.0f}s)"
            )

    elapsed_all = time.time() - start_all
    print(f"\n전수 탐색 완료: {elapsed_all:.1f}s ({len(results)}/{total} 성공)")

    # ── 필터 + 정렬 ──────────────────────────────────────────────────────────
    filtered = [
        r for r in results
        if r["trades"] >= args.min_trades and r["mdd"] <= args.max_mdd
    ]
    ranked = sorted(filtered, key=lambda x: x["pf"], reverse=True)

    # ── 결과 출력 ─────────────────────────────────────────────────────────────
    top_n = args.top_n
    print()
    print("=" * 95)
    print(
        f" 2-엔진 조합 매트릭스 결과 — {args.symbol} {args.tf} {args.years}yr"
        f"  ({len(filtered)}/{len(results)} 통과 / trades≥{args.min_trades} & MDD≤{args.max_mdd}%)"
    )
    print("=" * 95)
    print(
        f"{'순위':>4}  {'조합':52s}  {'거래':>5}  {'WR':>6}  {'PF':>5}"
        f"  {'MDD':>7}  {'Sharpe':>7}  {'PnL%':>8}"
    )
    print("-" * 95)
    for rank, r in enumerate(ranked[:top_n], 1):
        print(
            f"{rank:>4}  {r['combo_str']:52s}  {r['trades']:>5}"
            f"  {r['win_rate'] * 100:>5.1f}%  {r['pf']:>5.2f}"
            f"  {r['mdd']:>6.1f}%  {r['sharpe']:>+7.3f}  {r['pnl_pct']:>+7.2f}%"
        )

    # 기준선 비교
    print()
    print("[기준선] SWING_LORD (TrendPullback + Elliott + Fibonacci + AlBrooks) 3yr:")
    print("  PF=1.32 / WR=57.9% / MDD=10.05% / Sharpe=2.226 / 363 trades")

    # ── JSON 저장 ─────────────────────────────────────────────────────────────
    REPORTS_DIR.mkdir(exist_ok=True)
    date_str = datetime.now().strftime("%Y%m%d")
    output_path = REPORTS_DIR / f"combo_matrix_{date_str}.json"

    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "symbol": args.symbol,
        "primary_tf": args.tf,
        "years": args.years,
        "total_combos": total,
        "attempted": len(results),
        "passed_filter": len(filtered),
        "filter": {
            "min_trades": args.min_trades,
            "max_mdd": args.max_mdd,
        },
        "elapsed_seconds": round(elapsed_all, 1),
        "top20": ranked[:20],
        "all_results": results,
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2, default=str)

    print(f"\n결과 저장: {output_path}")
    print(f"상위 {min(top_n, len(ranked))}개 조합 / 전체 통과 {len(filtered)}개\n")


if __name__ == "__main__":
    main()
