# Session Result - Phase 4 Enriched OI/LSR/Funding Validation

1. Work goal:
Finish the remaining Phase 4 enriched historical validation path for `CrowdedSqueeze` candidates so candle-only zero-trade runs no longer mask whether OI/LSR/funding context was actually available.

2. Files inspected:
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/improvements/ALGORITHM_CANDIDATES.md`
- `engine/infra/backtest/data_loader.py`
- `engine/infra/backtest/simulator.py`
- `engine/observe/scanner/binance_live_client.py`
- `engine/decide/signal/crowded_squeeze_signal.py`
- `scripts/algorithm_candidate_lab.py`
- `scripts/nightly_backtest.py`
- `backtest.py`
- `tests/test_crowded_squeeze_signal.py`
- `tests/test_algorithm_candidate_lab.py`
- `tests/test_nightly_backtest.py`
- `tests/test_backtest_alt_gate_integration.py`
- Official Binance USD-M docs for `openInterestHist`, `globalLongShortAccountRatio`, and `fundingRate`.

3. Files changed:
- `engine/infra/backtest/enriched_data_loader.py`
- `engine/infra/backtest/simulator.py`
- `backtest.py`
- `scripts/collect_enriched_history.py`
- `scripts/nightly_backtest.py`
- `scripts/algorithm_candidate_lab.py`
- `tests/test_backtest_enriched_data_loader.py`
- `tests/test_backtest_enriched_snapshot.py`
- `tests/test_algorithm_candidate_lab.py`
- `tests/test_nightly_backtest.py`
- `tests/test_crowded_squeeze_signal.py`
- `pipeline/improvements/ALGORITHM_CANDIDATES.md`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260525_2251_phase4_enriched_validation.md`
- `data/backtest_enriched/BTCUSDT_15m.jsonl`
- `data/backtest_enriched/ETHUSDT_15m.jsonl`
- `reports/candidate_lab/20260525_134826_crowded_squeeze_BTCUSDT.json`
- `reports/candidate_lab/20260525_134951_crowded_squeeze_ETHUSDT.json`

4. Summary of implementation:
- Added a separate enriched historical cache under `data/backtest_enriched/` for funding rate, open-interest change, and global long/short ratio.
- Added `scripts/collect_enriched_history.py` to collect public Binance market-data history without touching `.env`, credentials, broker state, or order endpoints.
- The collector uses 29 safe days because the OI/LSR endpoints reject a 30-day boundary request in the current environment.
- The collector paginates OI/LSR backward from the latest endpoint window so it does not stop at the newest 500 rows.
- The backtest simulator now loads cached enriched data only if present, never fetches it during normal backtests, and injects only the latest point at or before the current candle timestamp with a max-age guard.
- `backtest.py` JSON reports now include row-level `enriched_validation` coverage summaries.
- `scripts/nightly_backtest.py` preserves and aggregates `enriched_validation`.
- `scripts/algorithm_candidate_lab.py` now blocks `requires_enriched_data` candidates only when `enriched_validation.usable` is false, instead of assuming every zero-trade run means missing data.
- `CrowdedSqueeze` remains default-off and is not promoted.

5. Tests run:
- `python3 -m py_compile engine/infra/backtest/enriched_data_loader.py engine/infra/backtest/simulator.py backtest.py scripts/nightly_backtest.py scripts/algorithm_candidate_lab.py scripts/collect_enriched_history.py tests/test_backtest_enriched_data_loader.py tests/test_backtest_enriched_snapshot.py tests/test_algorithm_candidate_lab.py tests/test_nightly_backtest.py tests/test_crowded_squeeze_signal.py`
- `python3 -m pytest tests/test_backtest_enriched_data_loader.py tests/test_backtest_enriched_snapshot.py tests/test_algorithm_candidate_lab.py tests/test_nightly_backtest.py tests/test_crowded_squeeze_signal.py -q`
- `python3 scripts/collect_enriched_history.py --symbol BTCUSDT --period 15m --days 29 --json`
- `python3 scripts/collect_enriched_history.py --symbol ETHUSDT --period 15m --days 29 --json`
- `python3 scripts/algorithm_candidate_lab.py --candidate crowded_squeeze --symbols BTCUSDT --timeframes 15m --years 1 --json`
- `python3 scripts/algorithm_candidate_lab.py --candidate crowded_squeeze --symbols ETHUSDT --timeframes 15m --years 1 --json`
- `python3 -m pytest tests/test_backtest_enriched_data_loader.py tests/test_backtest_enriched_snapshot.py tests/test_algorithm_candidate_lab.py tests/test_nightly_backtest.py tests/test_crowded_squeeze_signal.py tests/test_backtest_alt_gate_integration.py -q`
- `python3 scripts/safety_invariant_check.py --paths engine/infra/backtest/enriched_data_loader.py engine/infra/backtest/simulator.py backtest.py scripts/nightly_backtest.py scripts/algorithm_candidate_lab.py scripts/collect_enriched_history.py tests/test_backtest_enriched_data_loader.py tests/test_backtest_enriched_snapshot.py tests/test_algorithm_candidate_lab.py tests/test_nightly_backtest.py tests/test_crowded_squeeze_signal.py`

6. Exact test results:
- `py_compile`: PASS
- Initial targeted enriched/candidate tests: `29 passed`
- Extended Phase 4 regression tests: `34 passed`
- `safety_invariant_check`: PASS
- BTCUSDT 15m enriched collection: `oi_rows=2784`, `lsr_rows=2784`, `funding_rows=87`, `points=2784`
- ETHUSDT 15m enriched collection: `oi_rows=2784`, `lsr_rows=2784`, `funding_rows=87`, `points=2784`
- BTCUSDT `CrowdedSqueeze` candidate verdict: `insufficient_data`, `total_trades=0`, `enriched_validation.usable=true`, `promotion_allowed=false`
- ETHUSDT `CrowdedSqueeze` candidate verdict: `insufficient_data`, `total_trades=1`, `CrowdedSqueezeSignalEngine` core trades `0`, `enriched_validation.usable=true`, `promotion_allowed=false`

7. Risk/safety checks:
- No `.env`, secret, credential, API-key, broker, risk, execution, or order-path file was changed.
- Collection uses unauthenticated public market-data endpoints only.
- Simulator reads local enriched cache only; no hidden network calls were added to normal backtests.
- Enriched lookup uses at-or-before timestamps and a max-age guard to avoid lookahead and stale carry-forward.
- Missing OI/LSR/funding values remain `None`; they are not converted to neutral zeros.
- Candidate verdicts remain review-only and never change runtime policy.

8. Checks before next task:
- For additional symbols, first ensure candle caches exist for the requested timeframe, then run `scripts/collect_enriched_history.py` for the same symbol/period.
- Treat `CrowdedSqueeze` as not promotable until enough `CrowdedSqueezeSignalEngine` core trades or A/B shadow rows exist.
- If a future candidate uses enriched history, inspect `enriched_validation.complete_bars`, `missing_fields`, and `core_engine_trades`, not only aggregate PF.

9. Phase impact:
- Phase 4 remains `PARTIAL` because candidate promotion evidence is still insufficient, but the specific enriched-data missing blocker for `CrowdedSqueeze` validation is resolved.
- Phase 3 remains unchanged.
- Phase 5/6 remain unchanged.

10. Net-new unresolved ideas found:
- None. The next useful work is existing Phase 4 evidence collection, not a new idea.

11. Applied now:
- Enriched data cache/collector.
- Simulator no-lookahead enriched injection.
- Backtest report and nightly parser enriched validation summary.
- Candidate lab enriched usability gate.
- BTC/ETH 15m enriched collection and actual `CrowdedSqueeze` validation runs.
- Tests for loader, no-lookahead simulator injection, candidate verdicts, nightly parser, and missing context safety.

12. Deferred items and target Phase:
- Phase 4: collect more multi-symbol/timeframe enriched checks or A/B shadow rows if 대표님 wants candidate promotion review.
- Phase 4: `IMP-090-B SHORT_CHAMPION validation` remains conditional on PF threshold evidence.

13. Blocked items requiring 대표님 decision:
- None.

14. Roles/agents used:
- Researcher: inspected Phase board, candidate lab, simulator, report parser, current cache shape, and official Binance public market-data docs.
- Explorer agent `019e5f5e-32ed-7cc3-802d-f2dcae107a38`: recommended row-level optional `enriched_validation` report shape and confirmed no execution/order path involvement.
- Explorer agent `019e5f5e-5392-73e2-9b65-6c88fc8d3c91`: identified safest tests for enriched loader and simulator no-lookahead injection.
- Coder: implemented loader, collector, simulator injection, report parser, candidate lab gate, and tests.
- QA: ran compile, unit/regression tests, actual public-data collection, actual candidate lab runs, and safety invariant checks.
- Documentation Curator: updated Phase board, candidate tracker, and this session result.
