"""R11 — 단타(Scalp) 레이어 조합 탐색.

스윙 레이어(TRIPLE_CROWN)와 별도로 운용할 고빈도 단타 조합을 탐색한다.
대상: trade_style='scalp' 엔진들 위주 (15m·1h 기반 단기 진입)

Scalp 엔진 목록 (Elliott 계열 제외):
  - MomentumBurst     : 단기 돌파 모멘텀
  - VolatilityContraction: BB 스퀴즈 후 확장
  - VWAPReclaim       : VWAP 회복 진입
  - LiquidationRecover: 청산 후 반등
  - Breakdown         : 1h 하락 이탈
  - TrendPullback     : EMA 눌림 진입
  - FundingFlow       : 펀딩 방향 추종
  - FundingContrarian : 펀딩 역행 반전

목표: 월 15건 이상, PF ≥ 1.3, MDD ≤ 10%
"""
import sys, os, logging, json
from itertools import combinations
from pathlib import Path
from datetime import datetime, timezone
logging.disable(logging.CRITICAL)
os.chdir(str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.infra.backtest.simulator import BacktestSimulator, BacktestConfig
from engine.infra.backtest.metrics import compute_metrics
from engine.infra.backtest.engine_presets import (
    ENGINE_MOMENTUM, ENGINE_VOLATILITY, ENGINE_VWAP,
    ENGINE_LIQUIDATION, ENGINE_BREAKDOWN, ENGINE_TREND_PULLBACK,
    ENGINE_FUNDING, ENGINE_FUNDING_CONTRA, ENGINE_CVD,
)

# 단타 엔진 후보 (Elliott·HTF·FearGreed·LongShort 제외 — 저빈도·스윙 성격)
SCALP_ENGINES = [
    ENGINE_MOMENTUM,
    ENGINE_VOLATILITY,
    ENGINE_VWAP,
    ENGINE_LIQUIDATION,
    ENGINE_BREAKDOWN,
    ENGINE_TREND_PULLBACK,
    ENGINE_FUNDING,
    ENGINE_FUNDING_CONTRA,
    ENGINE_CVD,
]

SYMBOL = 'BTCUSDT'
TF = '1h'
YEARS = 3       # 단타 탐색은 3년으로 속도 확보
BALANCE = 10_000.0
MIN_TRADES = 60  # 월 평균 최소 1.7건 이상 (3년 기준)
MAX_MDD = 15.0
MIN_PF = 1.25

sim = BacktestSimulator()
results = []

combos = list(combinations(SCALP_ENGINES, 2))
total = len(combos)  # C(9,2) = 36

print(f"{'='*80}")
print(f" R11 단타 레이어 탐색 — {SYMBOL} {TF} {YEARS}yr")
print(f" 대상: {len(SCALP_ENGINES)}개 Scalp 엔진, {total}개 2-엔진 조합")
print(f" 필터: 거래≥{MIN_TRADES}건, PF≥{MIN_PF}, MDD≤{MAX_MDD}%")
print(f"{'='*80}\n")

def short(e): return e.replace("SignalEngine","").replace("Engine","")

for i, combo in enumerate(combos, 1):
    enabled = set(combo)
    combo_str = f"{short(combo[0])} + {short(combo[1])}"
    try:
        config = BacktestConfig(
            symbol=SYMBOL, primary_tf=TF, years=YEARS,
            initial_balance=BALANCE, enabled_engines=enabled,
        )
        trades = sim.run(config)
        m = compute_metrics(trades, BALANCE)
    except Exception as exc:
        print(f"  [{i}/{total}] SKIP {combo_str}: {exc}")
        continue

    results.append({
        "combo": list(combo),
        "combo_str": combo_str,
        "trades": m.total_trades,
        "trades_per_month": m.total_trades / (YEARS * 12),
        "win_rate": m.win_rate,
        "pf": m.profit_factor,
        "mdd": m.max_drawdown_pct,
        "sharpe": m.sharpe_ratio,
    })
    if i % 9 == 0:
        print(f"  [{i}/{total}] 진행 중...")

# 필터 + 정렬
filtered = [r for r in results
            if r["trades"] >= MIN_TRADES and r["mdd"] <= MAX_MDD and r["pf"] >= MIN_PF]
ranked = sorted(filtered, key=lambda x: x["pf"], reverse=True)

print(f"\n{'='*85}")
print(f" 단타 레이어 결과 ({len(filtered)}/{len(results)} 통과) — PF 내림차순")
print(f"{'='*85}")
print(f"{'순위':>4}  {'조합':40s}  {'거래':>5}  {'月':>4}  {'WR':>6}  {'PF':>5}  {'MDD':>7}  {'Sharpe':>7}")
print("-"*85)
for rank, r in enumerate(ranked[:15], 1):
    print(
        f"{rank:>4}  {r['combo_str']:40s}  {r['trades']:>5}  "
        f"{r['trades_per_month']:>3.1f}건  "
        f"{r['win_rate']*100:>5.1f}%  {r['pf']:>5.2f}  "
        f"{r['mdd']:>6.1f}%  {r['sharpe']:>7.3f}"
    )

# 전체 조합 (필터 미통과 포함) 참고용 출력
print(f"\n[참고: 필터 미통과 전체 목록]")
all_ranked = sorted(results, key=lambda x: x["pf"], reverse=True)
for r in all_ranked:
    if r not in ranked[:15]:
        tag = "⚠️ 저빈도" if r["trades"] < MIN_TRADES else ("⚠️ 고MDD" if r["mdd"] > MAX_MDD else "⚠️ 저PF")
        print(f"  {r['combo_str']:40s}  거래={r['trades']:>4}  PF={r['pf']:>5.2f}  MDD={r['mdd']:>5.1f}%  {tag}")

# JSON 저장
out_path = Path(__file__).resolve().parents[1] / "reports" / f"scalp_matrix_{datetime.now().strftime('%Y%m%d')}.json"
out_path.parent.mkdir(exist_ok=True)
with open(out_path, "w", encoding="utf-8") as f:
    json.dump({
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "symbol": SYMBOL, "tf": TF, "years": YEARS,
        "total_combos": len(results),
        "passed": len(filtered),
        "top15": ranked[:15],
    }, f, ensure_ascii=False, indent=2, default=str)
print(f"\n결과 저장: {out_path}")
