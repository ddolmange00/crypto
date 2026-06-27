"""R8 — ElliottWave 기반 3-엔진 조합 탐색 스크립트.

R7에서 ElliottWave가 핵심 엔진임이 확인됨.
- 5yr 신 챔피언: Elliott + Breakdown (PF=1.58, MDD=2.8%, Sharpe=2.868)
- 3yr 최강: Elliott + Momentum (PF=1.84)

이 스크립트는 두 핵심 페어에 제3 엔진을 추가했을 때의 효과를 탐색한다.
- Base A: {ElliottWave, Breakdown} + 제3 엔진 14가지
- Base B: {ElliottWave, MomentumBurst} + 제3 엔진 14가지
총 28개 3-엔진 조합.

AlBrooks(ALWAYS_ON_META)는 항상 활성 → 제외.
"""
import sys
import json
import argparse
import logging
import os
from pathlib import Path
from datetime import datetime, timezone

logging.disable(logging.CRITICAL)
os.chdir(str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.infra.backtest.simulator import BacktestSimulator, BacktestConfig
from engine.infra.backtest.metrics import compute_metrics
from engine.infra.backtest.engine_presets import (
    ENGINE_TREND_PULLBACK,
    ENGINE_BREAKDOWN,
    ENGINE_VOLATILITY,
    ENGINE_LIQUIDATION,
    ENGINE_FUNDING,
    ENGINE_FIBONACCI,
    ENGINE_MOMENTUM,
    ENGINE_ELLIOTT,
    ENGINE_VWAP,
    ENGINE_CVD,
    ENGINE_FUNDING_CONTRA,
    ENGINE_WYCKOFF_SPRING,
    ENGINE_WYCKOFF_UTAD,
    ENGINE_HTF_SWING_FAILURE,
    ENGINE_LONG_SHORT_EXTREME,
    ENGINE_FEAR_GREED,
    ENGINE_AL_BROOKS_2E,
)

# ── 기반 페어 (R7 신 챔피언 & 준챔피언)
BASE_A = (ENGINE_ELLIOTT, ENGINE_BREAKDOWN)      # 5yr 챔피언
BASE_B = (ENGINE_ELLIOTT, ENGINE_MOMENTUM)       # 3yr 챔피언

# ── 제3 엔진 후보 (AlBrooks·Elliott·Breakdown·Momentum 제외)
THIRD_ENGINES = [
    ENGINE_TREND_PULLBACK,
    ENGINE_VOLATILITY,
    ENGINE_LIQUIDATION,
    ENGINE_FUNDING,
    ENGINE_FIBONACCI,
    ENGINE_VWAP,
    ENGINE_CVD,
    ENGINE_FUNDING_CONTRA,
    ENGINE_WYCKOFF_SPRING,
    ENGINE_WYCKOFF_UTAD,
    ENGINE_HTF_SWING_FAILURE,
    ENGINE_LONG_SHORT_EXTREME,
    ENGINE_FEAR_GREED,
]

# BASE_B용 — Breakdown은 후보에 포함
THIRD_ENGINES_B = THIRD_ENGINES + [ENGINE_BREAKDOWN]


def short_name(engine_id: str) -> str:
    return engine_id.replace("SignalEngine", "").replace("Engine", "")


def run_combo(sim: BacktestSimulator, engines: set, symbol: str, tf: str, years: int, balance: float):
    config = BacktestConfig(
        symbol=symbol,
        primary_tf=tf,
        years=years,
        initial_balance=balance,
        enabled_engines=engines,
    )
    trades = sim.run(config)
    metrics = compute_metrics(trades, balance)
    return trades, metrics


def main():
    parser = argparse.ArgumentParser(description="R8 — 3-엔진 Elliott 확장 탐색")
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--years", type=int, default=5)
    parser.add_argument("--tf", default="1h")
    parser.add_argument("--min-trades", type=int, default=30)
    parser.add_argument("--max-mdd", type=float, default=25.0)
    parser.add_argument("--top-n", type=int, default=20)
    args = parser.parse_args()

    sim = BacktestSimulator()
    results = []

    # ── 기준선: 2-엔진 챔피언 먼저 재확인
    print(f"\n{'='*80}")
    print(f" R8 3-엔진 탐색 — {args.symbol} {args.tf} {args.years}yr")
    print(f" 기반: Elliott+Breakdown (5yr챔피언) / Elliott+Momentum (3yr챔피언)")
    print(f"{'='*80}\n")

    print("[기준선 재확인]")
    for label, engines_tuple in [("Elliott+Breakdown (BASE_A)", BASE_A), ("Elliott+Momentum (BASE_B)", BASE_B)]:
        _, m = run_combo(sim, set(engines_tuple), args.symbol, args.tf, args.years, 10_000.0)
        print(f"  {label:<35}: 거래={m.total_trades:>4}  WR={m.win_rate*100:>5.1f}%  PF={m.profit_factor:>5.2f}  MDD={m.max_drawdown_pct:>5.1f}%  Sharpe={m.sharpe_ratio:>7.3f}")
    print()

    # ── Base A 확장 탐색 (Elliott + Breakdown + X)
    print("[Base A 탐색: Elliott + Breakdown + X]")
    combos_a = [(BASE_A[0], BASE_A[1], x) for x in THIRD_ENGINES]
    for i, (e1, e2, e3) in enumerate(combos_a, 1):
        engines = {e1, e2, e3}
        combo_str = f"{short_name(e1)} + {short_name(e2)} + {short_name(e3)}"
        try:
            _, m = run_combo(sim, engines, args.symbol, args.tf, args.years, 10_000.0)
        except Exception as exc:
            print(f"  [{i}/{len(combos_a)}] SKIP {combo_str}: {exc}")
            continue
        results.append({
            "base": "A",
            "combo": [e1, e2, e3],
            "combo_str": combo_str,
            "trades": m.total_trades,
            "win_rate": m.win_rate,
            "pf": m.profit_factor,
            "mdd": m.max_drawdown_pct,
            "sharpe": m.sharpe_ratio,
        })
        if i % 5 == 0:
            print(f"  [{i}/{len(combos_a)}] 완료...")

    # ── Base B 확장 탐색 (Elliott + Momentum + X)
    print(f"\n[Base B 탐색: Elliott + Momentum + X]")
    combos_b = [(BASE_B[0], BASE_B[1], x) for x in THIRD_ENGINES_B]
    for i, (e1, e2, e3) in enumerate(combos_b, 1):
        engines = {e1, e2, e3}
        combo_str = f"{short_name(e1)} + {short_name(e2)} + {short_name(e3)}"
        try:
            _, m = run_combo(sim, engines, args.symbol, args.tf, args.years, 10_000.0)
        except Exception as exc:
            print(f"  [{i}/{len(combos_b)}] SKIP {combo_str}: {exc}")
            continue
        results.append({
            "base": "B",
            "combo": [e1, e2, e3],
            "combo_str": combo_str,
            "trades": m.total_trades,
            "win_rate": m.win_rate,
            "pf": m.profit_factor,
            "mdd": m.max_drawdown_pct,
            "sharpe": m.sharpe_ratio,
        })
        if i % 5 == 0:
            print(f"  [{i}/{len(combos_b)}] 완료...")

    # ── 결과 필터 & 정렬
    filtered = [r for r in results if r["trades"] >= args.min_trades and r["mdd"] <= args.max_mdd]
    ranked = sorted(filtered, key=lambda x: x["pf"], reverse=True)

    print(f"\n{'='*90}")
    print(f" 3-엔진 탐색 결과 — {args.symbol} {args.tf} {args.years}yr  ({len(filtered)}/{len(results)} 통과)")
    print(f"{'='*90}")
    print(f"{'순위':>4}  {'조합':55s}  {'거래':>5}  {'WR':>6}  {'PF':>5}  {'MDD':>7}  {'Sharpe':>7}")
    print("-"*90)
    for rank, r in enumerate(ranked[:args.top_n], 1):
        print(
            f"{rank:>4}  {r['combo_str']:55s}  {r['trades']:>5}  "
            f"{r['win_rate']*100:>5.1f}%  {r['pf']:>5.2f}  {r['mdd']:>6.1f}%  {r['sharpe']:>7.3f}"
        )

    # ── 기준선 비교
    print(f"\n[기준선] Elliott+Breakdown (2-엔진, {args.years}yr): 위 '기준선 재확인' 참조")
    print(f"[목표]   PF > 1.58 (5yr 챔피언 초과) + MDD ≤ 3.5% + Sharpe ≥ 2.5\n")

    # ── JSON 저장
    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "symbol": args.symbol,
        "primary_tf": args.tf,
        "years": args.years,
        "base_a": list(BASE_A),
        "base_b": list(BASE_B),
        "total_combos": len(results),
        "passed_filter": len(filtered),
        "top_n": ranked[:args.top_n],
    }
    out_path = Path(__file__).resolve().parents[2] / "reports" / f"combo_3engine_{datetime.now().strftime('%Y%m%d')}.json"
    out_path.parent.mkdir(exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2, default=str)
    print(f"결과 저장: {out_path}")


if __name__ == "__main__":
    main()
