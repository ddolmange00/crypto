"""R9 — TRIPLE_CROWN 멀티심볼 검증 스크립트.

BTCUSDT에서 검증된 TRIPLE_CROWN (Elliott + Momentum + Breakdown)을
ETHUSDT, SOLUSDT, XRPUSDT에서도 동일하게 검증한다.

합격 기준:
- PF ≥ 1.3 (BTC 1.61 대비 완화 — 변동성·데이터 차이 감안)
- MDD ≤ 8%
- 거래 수 ≥ 20건
"""
import sys, os, logging
from pathlib import Path
logging.disable(logging.CRITICAL)
os.chdir(str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.infra.backtest.simulator import BacktestSimulator, BacktestConfig
from engine.infra.backtest.metrics import compute_metrics

ENGINES = {'ElliottWaveSignalEngine', 'MomentumBurstSignalEngine', 'BreakdownSignalEngine'}
SYMBOLS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT']
YEARS = 5
TF = '1h'
BALANCE = 10_000.0

sim = BacktestSimulator()

print("=" * 75)
print(f" TRIPLE_CROWN 멀티심볼 검증 — {TF} {YEARS}yr")
print(f" 구성: ElliottWave + MomentumBurst + Breakdown (+AlBrooks 자동)")
print("=" * 75)
print(f"{'심볼':<12}  {'거래':>5}  {'WR':>6}  {'PF':>5}  {'MDD':>7}  {'Sharpe':>7}  {'판정':>6}")
print("-" * 75)

results = []
for symbol in SYMBOLS:
    try:
        config = BacktestConfig(
            symbol=symbol,
            primary_tf=TF,
            years=YEARS,
            initial_balance=BALANCE,
            enabled_engines=ENGINES,
        )
        trades = sim.run(config)
        m = compute_metrics(trades, BALANCE)
        passed = m.total_trades >= 20 and m.profit_factor >= 1.3 and m.max_drawdown_pct <= 8.0
        verdict = "✅ PASS" if passed else "❌ FAIL"
        results.append({
            'symbol': symbol, 'trades': m.total_trades, 'wr': m.win_rate,
            'pf': m.profit_factor, 'mdd': m.max_drawdown_pct,
            'sharpe': m.sharpe_ratio, 'passed': passed,
        })
        print(f"{symbol:<12}  {m.total_trades:>5}  {m.win_rate*100:>5.1f}%  "
              f"{m.profit_factor:>5.2f}  {m.max_drawdown_pct:>6.1f}%  "
              f"{m.sharpe_ratio:>7.3f}  {verdict}")
    except Exception as e:
        print(f"{symbol:<12}  ERROR: {e}")

passed_count = sum(1 for r in results if r['passed'])
print("-" * 75)
print(f"\n합격: {passed_count}/{len(results)} 심볼")
print(f"기준: PF≥1.3, MDD≤8%, 거래≥20건\n")
