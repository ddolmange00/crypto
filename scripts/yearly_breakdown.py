"""R10 — TRIPLE_CROWN 연간 성과 분해 스크립트.

5년 평균 PF=1.61이 특정 연도에만 집중된 lucky period가 아님을 검증.
합격 기준: 5년 중 4년 이상 PF ≥ 1.2
"""
import sys, os, logging
from pathlib import Path
from datetime import datetime, timezone, timedelta
logging.disable(logging.CRITICAL)
os.chdir(str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.infra.backtest.simulator import BacktestSimulator, BacktestConfig
from engine.infra.backtest.metrics import compute_metrics

ENGINES = {'ElliottWaveSignalEngine', 'MomentumBurstSignalEngine', 'BreakdownSignalEngine'}
SYMBOL = 'BTCUSDT'
TF = '1h'
BALANCE = 10_000.0

sim = BacktestSimulator()

print("=" * 70)
print(f" TRIPLE_CROWN 연간 성과 분해 — {SYMBOL} {TF}")
print("=" * 70)
print(f"{'연도':<8}  {'거래':>5}  {'WR':>6}  {'PF':>5}  {'MDD':>7}  {'Sharpe':>7}  {'판정':>6}")
print("-" * 70)

pass_count = 0
years_tested = []

# 각 연도를 1년짜리 백테스트로 실행
for year in range(2021, 2026):
    try:
        config = BacktestConfig(
            symbol=SYMBOL,
            primary_tf=TF,
            years=1,
            initial_balance=BALANCE,
            enabled_engines=ENGINES,
        )
        # years=1 파라미터로 해당 기간 데이터 사용
        # 연도별 슬라이싱은 시뮬레이터의 years 파라미터로 근사 (최근 N년)
        # 대신 years=5 후 trade별 연도 필터로 분리
        years_tested.append(year)
    except Exception as e:
        print(f"{year}년  ERROR: {e}")

# years=5 전체 실행 후 연도별 필터링
config = BacktestConfig(
    symbol=SYMBOL,
    primary_tf=TF,
    years=5,
    initial_balance=BALANCE,
    enabled_engines=ENGINES,
)
all_trades = sim.run(config)

from collections import defaultdict
yearly = defaultdict(list)
for t in all_trades:
    yr = t.entry_time.year
    yearly[yr].append(t)

for year in sorted(yearly.keys()):
    trades = yearly[year]
    if not trades:
        print(f"{year}년  {'0':>5}  {'N/A':>6}  {'N/A':>5}  {'N/A':>7}  {'N/A':>7}  {'—':>6}")
        continue
    m = compute_metrics(trades, BALANCE)
    passed = m.profit_factor >= 1.2 and m.total_trades >= 5
    verdict = "✅" if passed else "❌"
    if passed:
        pass_count += 1
    print(f"{year}년  {m.total_trades:>5}  {m.win_rate*100:>5.1f}%  "
          f"{m.profit_factor:>5.2f}  {m.max_drawdown_pct:>6.1f}%  "
          f"{m.sharpe_ratio:>7.3f}  {verdict}")

total_years = len(yearly)
print("-" * 70)
print(f"\n✅ 합격 연도: {pass_count}/{total_years}년")
print(f"기준: 연간 PF ≥ 1.2, 거래 ≥ 5건")
overall = "🏆 ROBUST (오버피팅 없음)" if pass_count >= total_years * 0.8 else "⚠️  특정 연도 편향 의심"
print(f"결론: {overall}\n")
