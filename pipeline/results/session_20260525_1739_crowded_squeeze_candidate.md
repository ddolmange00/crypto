# Crowded Squeeze Candidate Engine

1. Work goal:
While Phase 3 AI Native evidence accumulates, start building default-off entry
algorithm candidates that can be tested through Phase 4 backtest/shadow routes
without changing live/testnet execution policy.

2. Files inspected:
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/improvements/REGISTRY.md`
- `pipeline/IDEAS.md`
- `engine/decide/signal/funding_flow.py`
- `engine/decide/signal/funding_contrarian_signal.py`
- `engine/decide/signal/long_short_ratio_signal.py`
- `engine/decide/signal/keltner_rsi_signal.py`
- `engine/decide/signal/liquidity_gap_signal.py`
- `engine/observe/scanner/market_data.py`
- `engine/infra/backtest/simulator.py`
- `engine/infra/backtest/engine_presets.py`
- `bot.py`
- `tests/test_b1_b2_b3_runtime_registration.py`
- `tests/test_engine_presets.py`

3. Files changed:
- `engine/decide/signal/crowded_squeeze_signal.py`
- `bot.py`
- `engine/infra/backtest/simulator.py`
- `engine/infra/backtest/engine_presets.py`
- `tests/test_crowded_squeeze_signal.py`
- `tests/test_b1_b2_b3_runtime_registration.py`
- `tests/test_engine_presets.py`
- `pipeline/improvements/ALGORITHM_CANDIDATES.md`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260525_1739_crowded_squeeze_candidate.md`

4. Summary of implementation:
Added `CrowdedSqueezeSignalEngine`, a default-off candidate entry algorithm.
It only fires when funding, long/short ratio, open-interest expansion, volume,
and 15m price confirmation all align:

- Short-heavy crowding + negative funding + OI expansion + upside break can
  produce a long squeeze candidate.
- Long-heavy crowding + positive funding + OI expansion + downside break can
  produce a short squeeze candidate.

The engine respects confluence long/short blocks and emits only a normal
`TradeSignal`. It does not submit orders, alter risk gates, alter `.env`, or
change any execution path.

The engine is registered as an optional runtime candidate through
`CRYPTO_CROWDED_SQUEEZE_ENABLED=1`, included in the backtest simulator engine
list, and grouped into a `SQUEEZE_LAB` preset. Added
`ALGORITHM_CANDIDATES.md` to track default-off candidate algorithms and their
validation route.

5. Tests run:
- `python3 -m py_compile engine/decide/signal/crowded_squeeze_signal.py bot.py engine/infra/backtest/simulator.py engine/infra/backtest/engine_presets.py tests/test_crowded_squeeze_signal.py tests/test_b1_b2_b3_runtime_registration.py tests/test_engine_presets.py`
- `python3 -m pytest tests/test_crowded_squeeze_signal.py tests/test_b1_b2_b3_runtime_registration.py tests/test_engine_presets.py -q`
- `python3 -m pytest tests/test_crowded_squeeze_signal.py tests/test_b1_b2_b3_runtime_registration.py tests/test_engine_presets.py tests/test_preset_safety.py -q`
- `CRYPTO_CROWDED_SQUEEZE_ENABLED=1 python3 -c "from engine.infra.backtest.simulator import BacktestSimulator, BacktestConfig; from engine.infra.backtest.engine_presets import resolve_preset; trades=BacktestSimulator().run(BacktestConfig(symbol='BTCUSDT', primary_tf='15m', years=1, enabled_engines=resolve_preset('SQUEEZE_LAB'))); print({'trades': len(trades)})"`
- `python3 scripts/safety_invariant_check.py --paths engine/decide/signal/crowded_squeeze_signal.py bot.py engine/infra/backtest/simulator.py engine/infra/backtest/engine_presets.py tests/test_crowded_squeeze_signal.py tests/test_b1_b2_b3_runtime_registration.py tests/test_engine_presets.py pipeline/improvements/ALGORITHM_CANDIDATES.md`
- `python3 scripts/prompt_drift_audit.py`

6. Exact test results:
- `py_compile`: passed
- `pytest`: passed, 21 tests
- `pytest` with preset safety: passed, 28 tests
- `SQUEEZE_LAB` backtest smoke: passed, `{'trades': 0}`
- `safety_invariant_check`: `PASS`
- `prompt_drift_audit`: `PASS`

7. Risk/safety checks:
- No `.env`, credentials, Binance endpoint, broker submit logic, risk gate,
  duplicate guard, kill switch, or live/mainnet path changed.
- The new engine is default-off and produces only candidate `TradeSignal`
  objects.
- Runtime activation still requires explicit env opt-in and then still passes
  through existing preset, `alt_gate`, tier/risk/execution checks.

8. Checks before next task:
- Do not promote `CrowdedSqueezeSignalEngine` from candidate status until OI,
  long/short ratio, and funding context are validated in enriched historical
  data or shadow logs.
- Phase 3 evidence collection remains separate from candidate algorithm work.
- Phase 4 simulator `alt_gate` integration is still the main pending validation
  fidelity task.

9. Phase impact:
Phase 3 remains ACTIVE/PARTIAL. Phase 4 remains PARTIAL. This session adds a
Phase 4 candidate-lab item and the first new default-off candidate engine while
data accumulates.

10. Ideas found:
None as unresolved new items. Candidate-tracking and the crowded squeeze idea
were implemented now.

11. Applied now:
- Added `CrowdedSqueezeSignalEngine`.
- Added optional runtime registration behind
  `CRYPTO_CROWDED_SQUEEZE_ENABLED=1`.
- Added simulator/preset integration through `SQUEEZE_LAB`.
- Added unit and registration/preset tests.
- Added `ALGORITHM_CANDIDATES.md`.

12. Deferred items and target Phase:
- Phase 4: enrich historical/backtest snapshots with OI and long/short ratio
  data before judging crowded-squeeze alpha quality.
- Phase 4: continue building default-off candidates only through candidate
  tracker, tests, and backtest/shadow routes.

13. Blocked items requiring 대표님 decision:
- None for this implementation.

14. Roles used:
- Researcher: inspected Phase board, existing signal families, candidate docs,
  and backtest/preset structure.
- Coder: implemented the default-off candidate engine and integrations.
- Backtester: ran a `SQUEEZE_LAB` backtest smoke; it produced zero trades
  because the current candle-only historical simulator does not populate OI/LSR
  context.
- Execution/Safety Reviewer: verified the change does not alter broker,
  risk-gate, endpoint, or live/mainnet behavior.
- QA: ran targeted py_compile, pytest, safety invariant, and prompt drift
  checks.
- Documentation Curator: updated Phase board and candidate tracker.
