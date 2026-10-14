# Backtest performance diagnostic

Same-input LAB C-E1 benchmark, not an A5 production-runtime equivalence claim.
BTCUSDT 4h, 2021-08-01 through 2026-07-30; 10950 real bars, 1825 archive checksums verified.
Reference compute: 14.4107714999991 seconds.
Optimized compute: 0.648891500022728 seconds.
Identical signal digest and all 8 complete result digests: True.
Initial archive read: 15.293727400014177 seconds; cache read plus SHA256: 0.007349400024395436 seconds.
Cache uses exactly the same timestamps and OHLCV, 525792 bytes.
Optimization: bounded history slices; causal confirmed-pivot summaries; no parameter/cost/fill/management rule changes.
Layer ID counter was reset in each isolated benchmark run to its fresh-process initial state. The first harness mismatch was IDs, preserved in JSON.
A5 full runtime was profiled for 8 ticks only: 2364 file opens, 2086 CSV parses, 642 sqlite connects; source untouched.
Runtime profiling includes instrumentation overhead; cumulative timings overlap and must not be summed.
All figures are performance/compatibility diagnostics, not OOS approval, strategy profitability, or production parity.
Detailed records: C:\Users\ddolm\orca\crypto\pipeline\results\session_20260916_backtest_performance
