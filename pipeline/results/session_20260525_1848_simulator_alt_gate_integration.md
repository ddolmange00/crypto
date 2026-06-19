# Session Result - Phase 4-A Simulator Alt-Gate Integration

1. Work goal:
Implement Phase 4-A so backtest threshold results apply the same `alt_gate` entry filter used by the runtime loop, instead of overestimating alt opportunities.

2. Files inspected:
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/improvements/REGISTRY.md`
- `engine/decide/signal/alt_gate.py`
- `bot.py`
- `engine/infra/backtest/simulator.py`
- `engine/infra/backtest/report.py`
- `backtest.py`
- `engine/observe/scanner/market_data.py`
- `engine/infra/backtest/data_loader.py`
- `tests/test_alt_gate.py`
- `tests/test_phase_2d_small_alt_hard_gate.py`
- `tests/test_auxiliary_booster.py`
- `tests/test_engine_presets.py`

3. Files changed:
- `engine/infra/backtest/simulator.py`
- `engine/infra/backtest/report.py`
- `backtest.py`
- `bot.py`
- `tests/test_backtest_alt_gate_integration.py`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/improvements/REGISTRY.md`
- `pipeline/results/session_20260525_1848_simulator_alt_gate_integration.md`

4. Summary of implementation:
- Added `BacktestConfig.apply_alt_gate=True` with `alt_gate_reference_symbol="BTCUSDT"`.
- Backtester now applies `evaluate_alt_gate(best_signal, snapshot, btc_snapshot)` after candidate selection/min-score and before grade/leverage/sizing.
- Non-BTC backtests load a BTC reference series and build a time-aligned BTC snapshot using only candles at or before the current symbol bar.
- Added a raw research opt-out with `apply_alt_gate=False`.
- Synchronized auxiliary booster score changes back into the selected `TradeSignal` so the gate sees the effective score.
- Backtest output now records `gate_rejections` counts in saved JSON and prints alt-gate skip reasons in the report.
- Added `--no-alt-gate` CLI opt-out for raw-engine research only.
- Changed runtime `bot.py` alt-gate exception handling from fail-open to fail-closed entry skip, with blocked-opportunity logging.
- Added integration tests for gate block, explicit opt-out, time-aligned BTC reference, gate exception skip, and report output.
- Cleared stale `IMP-115` prerequisite wording from Phase 6 backlog entries after implementation evidence existed.

5. Tests run:
- `python3 -m py_compile engine/infra/backtest/simulator.py engine/infra/backtest/report.py backtest.py bot.py tests/test_backtest_alt_gate_integration.py`
- `python3 -m pytest tests/test_backtest_alt_gate_integration.py -q`
- `python3 -m pytest tests/test_alt_gate.py tests/test_phase_2d_small_alt_hard_gate.py tests/test_engine_presets.py tests/test_auxiliary_booster.py tests/test_backtest_alt_gate_integration.py -q`
- `python3 -m pytest tests/test_alt_gate.py tests/test_phase_2d_small_alt_hard_gate.py tests/test_engine_presets.py tests/test_auxiliary_booster.py tests/test_backtest_alt_gate_integration.py --collect-only -q`
- `python3 scripts/safety_invariant_check.py --paths engine/infra/backtest/simulator.py engine/infra/backtest/report.py backtest.py bot.py tests/test_backtest_alt_gate_integration.py`
- `python3 scripts/prompt_drift_audit.py`
- `python3 backtest.py --help`

6. Exact test results:
- `py_compile`: PASS
- `tests/test_backtest_alt_gate_integration.py`: 5 passed
- Targeted regression suite: exit 0, all selected tests passed
- Collection counts for targeted regression suite: `test_alt_gate.py` 28, `test_phase_2d_small_alt_hard_gate.py` 24, `test_engine_presets.py` 11, `test_auxiliary_booster.py` 11, `test_backtest_alt_gate_integration.py` 5; total 79
- `safety_invariant_check`: PASS
- `prompt_drift_audit`: PASS
- `backtest.py --help`: PASS, `--no-alt-gate` is exposed

7. Risk/safety checks:
- No live/mainnet execution path was added.
- No `.env`, secrets, API keys, credentials, or machine-specific secret values were changed.
- Backtest alt-gate exceptions now skip the candidate rather than allowing an unfiltered entry.
- Backtest reports and JSON outputs preserve gate rejection reason counts for auditability.
- Runtime alt-gate exceptions now skip the entry and log the blocked opportunity.
- BTC reference snapshot alignment uses `timestamp <= current symbol timestamp`, preserving zero-lookahead behavior.

8. Checks before next task:
- If continuing Phase 4, inspect `scripts/nightly_backtest.py`, `engine/infra/backtest/backtest_queue.py`, `engine/infra/policy/shadow_runner.py`, duplicate-order guard tests, and any historical OI/LSR loader before implementation.
- If returning to the active Phase 3 evidence task, run `python3 scripts/ai_native_shadow_readiness.py --json` and inspect `data/ai_native_actions.jsonl` plus `data/trade_log.json`.

9. Phase impact:
- Phase 4 remains `PARTIAL`.
- Phase 4-A is now `DONE`.
- `IMP-115 simulator alt_gate integration` is now `DONE`.
- Phase gate checklist items were checked against implementation evidence: live-equivalent gate logic, rejection-reason output, reproducible opt-out path, and gated-opportunity regression tests now exist.
- Phase 6 threshold/self-evolution work still remains blocked until enough paired trade evidence and remaining Phase 4/5 validation exist.

10. Ideas found:
- None. No net-new unresolved idea was left from this task.

11. Applied now:
- Simulator default-on `alt_gate` parity.
- Time-aligned BTC reference snapshot for non-BTC backtests.
- Raw-engine opt-out for research-only simulator runs.
- Gate rejection reason output in report/JSON.
- Auxiliary booster score synchronization before gate evaluation.
- Runtime `alt_gate` fail-closed exception behavior.
- Phase backlog wording cleanup for `IMP-115` as a completed prerequisite.

12. Deferred items and target Phase:
- Phase 4: real nightly subprocess/result parser.
- Phase 4: A/B shadow preset runtime hook.
- Phase 4: enriched OI/LSR historical validation for squeeze candidates.
- Phase 4: duplicate-guard race tests.
- Phase 5: native STOP/TP sync and disconnect/partial-fill recovery evidence.

13. Blocked items requiring 대표님 decision:
- None.

14. Roles/passes used:
- Researcher pass: inspected Phase board, `alt_gate`, simulator, runtime gate location, and relevant tests.
- Coder pass: implemented simulator gate integration and runtime fail-closed correction.
- QA pass: added and ran targeted integration/regression tests.
- Execution/Safety reviewer pass: verified fail-closed behavior and ran `safety_invariant_check`.
- Documentation Curator pass: updated Phase board and REGISTRY from implementation evidence.
