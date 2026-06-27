"""ElliottWave 조합 5년 검증 스크립트."""
import sys, logging, os
logging.disable(logging.CRITICAL)
os.chdir('/Users/ljm/CRYPTO_PROJECT')
sys.path.insert(0, '/Users/ljm/CRYPTO_PROJECT')

from engine.infra.backtest.simulator import BacktestSimulator, BacktestConfig
from engine.infra.backtest.metrics import compute_metrics
from collections import defaultdict

sim = BacktestSimulator()

rows = [
    ('Elliott alone',         {'ElliottWaveSignalEngine'}),
    ('Momentum+Elliott',      {'MomentumBurstSignalEngine','ElliottWaveSignalEngine'}),
    ('Elliott+CVD',           {'ElliottWaveSignalEngine','CVDDivergenceSignalEngine'}),
    ('Elliott+Breakdown',     {'ElliottWaveSignalEngine','BreakdownSignalEngine'}),
    ('SWING_LORD',            {'TrendPullbackSignalEngine','ElliottWaveSignalEngine','FibonacciPullbackSignalEngine'}),
]

print("=== 5년 검증 (BTCUSDT 1h 5yr) ===")
print("{:<35}  {:>4}  {:>6}  {:>5}  {:>7}  {:>7}".format("조합","거래","WR","PF","MDD%","Sharpe"))
print("-"*75)
for label, engines in rows:
    c = BacktestConfig(symbol='BTCUSDT', primary_tf='1h', years=5, enabled_engines=engines)
    trades = sim.run(c)
    m = compute_metrics(trades, 10000)

    # 엔진별 분해
    stats = defaultdict(lambda: {'w':0,'n':0,'pnl':0.0})
    for t in trades:
        e = t.engine_id
        stats[e]['n'] += 1
        stats[e]['pnl'] += t.pnl_usdt
        if t.pnl_usdt > 0: stats[e]['w'] += 1

    print("{:<35}  {:>4}  {:>5.1f}%  {:>5.2f}  {:>6.1f}%  {:>7.3f}".format(
        label, m.total_trades, m.win_rate*100,
        m.profit_factor, m.max_drawdown_pct, m.sharpe_ratio))
    for e, s in sorted(stats.items()):
        wr = s['w']/s['n']*100 if s['n'] else 0
        short_e = e.replace('SignalEngine','').replace('Engine','')
        print("  {:33s}: {:>3}건  WR={:.0f}%  PnL=${:+,.0f}".format(short_e, s['n'], wr, s['pnl']))
    print()
