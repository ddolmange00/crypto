# Session Result - Algorithm Candidate Lab Hardening

1. Work goal:
   Harden Phase 4 Algorithm candidate lab so default-off candidate algorithms can be evaluated offline with consistent review-only verdicts, candidate-engine contribution checks, and enriched-data gap handling.

2. Files inspected:
   - `pipeline/improvements/PHASE_STATUS.md`
   - `pipeline/improvements/PHASE_FILE_INDEX.md`
   - `pipeline/improvements/ALGORITHM_CANDIDATES.md`
   - `pipeline/results/session_20260525_1739_crowded_squeeze_candidate.md`
   - `pipeline/results/session_20260525_1755_scalping_research_candidates.md`
   - `pipeline/results/session_20260525_1831_session_range_breakout_candidate.md`
   - `pipeline/results/session_20260525_2040_nightly_backtest_runner.md`
   - `engine/infra/backtest/simulator.py`
   - `engine/infra/backtest/engine_presets.py`
   - `engine/decide/signal/crowded_squeeze_signal.py`
   - `engine/decide/signal/donchian_volume_breakout_signal.py`
   - `engine/decide/signal/session_range_breakout_signal.py`
   - `scripts/nightly_backtest.py`
   - `tests/test_engine_presets.py`
   - `tests/test_crowded_squeeze_signal.py`
   - `tests/test_donchian_volume_breakout_signal.py`
   - `tests/test_session_range_breakout_signal.py`

3. Files changed:
   - `scripts/algorithm_candidate_lab.py`
   - `scripts/nightly_backtest.py`
   - `tests/test_algorithm_candidate_lab.py`
   - `tests/test_nightly_backtest.py`
   - `pipeline/improvements/ALGORITHM_CANDIDATES.md`
   - `pipeline/improvements/PHASE_STATUS.md`
   - `pipeline/results/session_20260525_2110_algorithm_candidate_lab.md`

4. Summary of implementation:
   - Added `scripts/algorithm_candidate_lab.py`, an offline review-only runner for candidate presets.
   - Candidate specs now define preset, child-process-only env toggles, evidence route, thresholds, core candidate engine IDs, and whether enriched OI/LSR/funding data is required.
   - Current lab candidates:
     - `crowded_squeeze` -> `SQUEEZE_LAB`, `CRYPTO_CROWDED_SQUEEZE_ENABLED=1`.
     - `breakout_lab` -> `BREAKOUT_LAB`, `CRYPTO_DONCHIAN_VOLUME_ENABLED=1`, `CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED=1`.
     - `session_range_lab` -> `SESSION_RANGE_LAB`, `CRYPTO_DONCHIAN_VOLUME_ENABLED=1`, `CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED=1`.
   - The runner never changes `.env`; candidate env flags are applied only to the `backtest.py` child process.
   - Added verdicts: `dry_run`, `blocked_enriched_data_missing`, `insufficient_data`, `reject_or_rework`, `review_candidate`, and `raw_research_only`.
   - `promotion_allowed` is always false; passing backtest thresholds only creates a manual-review candidate.
   - Strengthened `scripts/nightly_backtest.py::parse_report()` so it preserves and aggregates `trades_by_engine`, `pnl_by_engine`, and `trades_by_exit`.
   - Candidate verdicts now reject aggregate preset wins when the candidate's core engine did not contribute enough trades.
   - `CrowdedSqueeze` zero-trade candle-only output is classified as `blocked_enriched_data_missing`, not strategy failure.
   - Added lab documentation and command examples to `ALGORITHM_CANDIDATES.md`.
   - Cleaned up one synthetic test artifact under `reports/candidate_lab/` and changed tests to write synthetic reports only under `tmp_path`.

5. Tests run:
   - `python3 scripts/task_packet.py --goal "Phase 4 Algorithm candidate lab offline verdict runner" --paths scripts/algorithm_candidate_lab.py scripts/nightly_backtest.py tests/test_algorithm_candidate_lab.py tests/test_nightly_backtest.py pipeline/improvements/ALGORITHM_CANDIDATES.md pipeline/improvements/PHASE_STATUS.md`
   - `python3 -m py_compile scripts/algorithm_candidate_lab.py tests/test_algorithm_candidate_lab.py scripts/nightly_backtest.py tests/test_nightly_backtest.py`
   - `python3 -m pytest tests/test_algorithm_candidate_lab.py tests/test_nightly_backtest.py tests/test_engine_presets.py tests/test_crowded_squeeze_signal.py tests/test_donchian_volume_breakout_signal.py tests/test_session_range_breakout_signal.py -q`
   - `python3 scripts/algorithm_candidate_lab.py --list --json`
   - `python3 scripts/algorithm_candidate_lab.py --candidate all --symbols BTCUSDT --timeframes 15m --years 1 --dry-run --json`
   - `python3 scripts/safety_invariant_check.py --paths scripts/algorithm_candidate_lab.py scripts/nightly_backtest.py tests/test_algorithm_candidate_lab.py tests/test_nightly_backtest.py pipeline/improvements/ALGORITHM_CANDIDATES.md pipeline/improvements/PHASE_STATUS.md`
   - `python3 scripts/crypto_ledger_audit.py --json`
   - `python3 scripts/prompt_drift_audit.py`
   - `bash scripts/restart_bot.sh --status`
   - `pgrep -fl "algorithm_candidate_lab.py|backtest.py"`

6. Exact test results:
   - Task packet generated successfully.
   - `py_compile`: PASS.
   - Candidate/nightly/candidate-engine pytest suite: PASS, 48 tests.
   - `algorithm_candidate_lab.py --list --json`: PASS, listed 3 review-only candidates with thresholds and core engine IDs.
   - `algorithm_candidate_lab.py --candidate all ... --dry-run --json`: PASS, 3 dry-run matrix entries for BTCUSDT 15m 1y; no reports were written and no backtest was run.
   - `safety_invariant_check`: PASS.
   - `crypto_ledger_audit.py --json`: PASS, issue counts all 0.
   - `prompt_drift_audit.py`: PASS.
   - Runtime status: one bot process running, PID `4243`.
   - Process sanity: no remaining `algorithm_candidate_lab.py` or `backtest.py` process.

7. Risk/safety checks:
   - No `.env`, secret, credential, API key, broker, order, risk gate, live/mainnet flag, or endpoint code was changed.
   - Candidate engines remain default-off in runtime.
   - Candidate env toggles are child-process-only in offline backtest commands.
   - Candidate lab output is explicitly `offline_backtest_review_only_no_policy_change`.
   - `--no-alt-gate` results are classified as `raw_research_only` and cannot be promotion evidence.
   - A long-running actual 1y BTCUSDT 15m `session_range_lab` smoke exceeded practical verification time and was manually stopped; no report or queue item was left behind.

8. Checks before next task:
   - Use `python3 scripts/algorithm_candidate_lab.py --candidate all --symbols BTCUSDT,ETHUSDT --timeframes 15m --years 1 --dry-run --json` before running any real matrix.
   - For real matrices, prefer a narrow candidate/symbol/TF first and save `--out reports/candidate_lab/<name>.json`.
   - Treat `review_candidate` as manual-review-only, not policy approval.
   - Do not promote `CrowdedSqueeze` until enriched OI/LSR/funding history or shadow logs are available.

9. Phase impact:
   - Phase 4 Algorithm candidate lab is stronger but still PARTIAL.
   - Remaining Phase 4 gaps are A/B shadow preset runtime hook and enriched OI/LSR historical validation.
   - Phase 3 remains ACTIVE/PARTIAL; this work does not change live/testnet AI Native action evidence.

10. Net-new unresolved ideas found:
   - None. Stale-running/long matrix scheduling is already an ops hardening concern for Phase 4, not a new idea from this session.

11. Applied now:
   - Offline candidate lab runner.
   - Candidate specs with default-off child env toggles.
   - Core candidate-engine contribution gate.
   - `blocked_enriched_data_missing` verdict for CrowdedSqueeze candle-only gaps.
   - `raw_research_only` verdict for `--no-alt-gate`.
   - Report parser engine/exit breakdown preservation.
   - Candidate lab docs and Phase board update.
   - Synthetic report artifact cleanup.

12. Deferred items and target Phase:
   - Phase 4: A/B shadow preset runtime hook.
   - Phase 4: enriched OI/LSR/funding historical validation or shadow-log capture for `CrowdedSqueeze`.
   - Phase 4 ops: schedule long candidate matrices only after choosing symbol/TF/time budget.

13. Blocked items requiring 대표님 decision:
   - None.

14. Roles used:
   - Researcher: inspected Phase board, candidate docs, candidate engines, simulator, presets, and prior candidate sessions.
   - Explorer agent: read-only sub-agent `019e5efc-1f3b-7950-bd37-b9b0363f305f` identified missing core-engine contribution checks, enriched-data misclassification, and synthetic report artifact risk.
   - Coder: implemented the offline lab runner, parser preservation, verdict gates, and tests.
   - Backtester: attempted a real cached smoke, then stopped it after it exceeded practical verification time; dry-run matrix is the verified path for this session.
   - QA: ran compile, targeted tests, safety invariant, ledger audit, prompt drift audit, runtime status, and process sanity checks.
   - Documentation Curator: updated `ALGORITHM_CANDIDATES.md`, `PHASE_STATUS.md`, and this session result.
