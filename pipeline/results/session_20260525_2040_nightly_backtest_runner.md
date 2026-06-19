# Session Result - Phase 4 Nightly Backtest Runner

1. Work goal:
   Implement Phase 4 `IMP-095-B / IMP-096-B nightly backtest runner` as a real subprocess-backed queue consumer with result parsing.

2. Files inspected:
   - `pipeline/improvements/PHASE_STATUS.md`
   - `pipeline/improvements/PHASE_FILE_INDEX.md`
   - `pipeline/improvements/REGISTRY.md`
   - `pipeline/results/session_20260525_2018_imp114_duplicate_race_guard.md`
   - `pipeline/results/session_20260525_1848_simulator_alt_gate_integration.md`
   - `scripts/nightly_backtest.py`
   - `engine/learn/review/backtest_queue.py`
   - `backtest.py`
   - `engine/infra/backtest/report.py`
   - `engine/infra/backtest/metrics.py`
   - `engine/infra/backtest/data_loader.py`
   - `engine/infra/backtest/engine_presets.py`
   - `tests/test_backtest_queue.py`
   - `tests/test_small_alt_promotion.py`
   - `tests/test_backtest_alt_gate_integration.py`

3. Files changed:
   - `scripts/nightly_backtest.py`
   - `backtest.py`
   - `engine/learn/review/backtest_queue.py`
   - `tests/test_nightly_backtest.py`
   - `pipeline/improvements/PHASE_STATUS.md`
   - `pipeline/improvements/REGISTRY.md`
   - `pipeline/results/session_20260525_2040_nightly_backtest_runner.md`

4. Summary of implementation:
   - Replaced the nightly stub with a real `backtest.py` subprocess runner.
   - Added safe backtest-only environment override handling: queue `suggested_value` is injected only into the child process env, not `.env`.
   - Restricted nightly env overrides to non-secret-looking `CRYPTO_*` names; `KEY`, `SECRET`, `TOKEN`, `PASSWORD`, `PASSPHRASE`, and `PRIVATE` names are rejected.
   - Added item-driven backtest command construction for `symbol`, `timeframes`/`tf`, `years`, `preset`, `risk_pct`, `leverage`, `min_score`, `parallel`, `workers`, and `alt_gate` options.
   - Added `backtest.py --report-out` so nightly jobs write unique JSON reports instead of overwriting `reports/backtest_{symbol}_{date}.json`.
   - Added JSON report parsing into queue-friendly result fields: `pf`, `wr`, `pnl`, `mdd`, `sharpe`, `expectancy_r`, `total_trades`, `best_timeframe`, `results`, and `report_path`.
   - Added queue status timestamps by setting `started_at` when `mark_status(..., "running")` is called.
   - Added tests for command construction, safe env overrides, secret-like env rejection, report parsing, subprocess success/failure handling, `done` status mutation, and dry-run no-mutation behavior.
   - Confirmed current operational queue has no pending backtest items, so no live queue item was consumed during this session.

5. Tests run:
   - `python3 -m py_compile backtest.py scripts/nightly_backtest.py engine/learn/review/backtest_queue.py tests/test_nightly_backtest.py tests/test_backtest_queue.py`
   - `python3 -m pytest tests/test_nightly_backtest.py tests/test_backtest_queue.py -q`
   - `python3 -m pytest tests/test_nightly_backtest.py tests/test_backtest_queue.py tests/test_small_alt_promotion.py tests/test_backtest_alt_gate_integration.py -q`
   - `python3 scripts/safety_invariant_check.py --paths backtest.py scripts/nightly_backtest.py engine/learn/review/backtest_queue.py tests/test_nightly_backtest.py tests/test_backtest_queue.py`
   - `python3 scripts/nightly_backtest.py --dry-run --limit 1`
   - `python3 backtest.py --symbol BTCUSDT --timeframes 15m --years 1 --preset SESSION_RANGE_LAB --report-out /tmp/crypto_nightly_backtest_smoke.json`
   - `python3 -c "from pathlib import Path; from scripts.nightly_backtest import parse_report; import json; print(json.dumps(parse_report(Path('/tmp/crypto_nightly_backtest_smoke.json')), ensure_ascii=False, sort_keys=True))"`
   - `python3 -m json.tool /tmp/crypto_nightly_backtest_smoke.json`
   - `python3 scripts/crypto_ledger_audit.py --json`
   - `python3 scripts/ai_native_shadow_readiness.py --json`
   - `python3 scripts/prompt_drift_audit.py`
   - `bash scripts/restart_bot.sh --status`
   - `pgrep -fl "backtest.py"`

6. Exact test results:
   - `py_compile`: PASS.
   - Focused nightly/queue pytest: PASS, 18 tests.
   - Wider backtest queue/promotion/alt_gate pytest: PASS, 29 tests.
   - `safety_invariant_check`: PASS.
   - `nightly_backtest.py --dry-run --limit 1`: PASS, no pending items.
   - Real cached BTCUSDT 15m backtest smoke: PASS, report saved to `/tmp/crypto_nightly_backtest_smoke.json`, 0 trades generated under `SESSION_RANGE_LAB`.
   - `parse_report` smoke on the generated report: PASS, parsed `pf=0.0`, `wr=0.0`, `pnl=0.0`, `total_trades=0`, `best_timeframe=15m`.
   - `json.tool` on generated report: PASS.
   - `crypto_ledger_audit.py --json`: PASS, issue counts all 0.
   - `ai_native_shadow_readiness.py --json`: active mode `binance_virtual_applied`; applied management-action evidence remains 15/30 and regime-metadata-qualified evidence remains 2/30; `evidence_floor_met=false`.
   - `prompt_drift_audit.py`: PASS.
   - Runtime status: one bot process running, PID `4243`.
   - Accidental shell command substitution sanity check: a malformed `rg` pattern briefly started `backtest.py`; parent PID `12394` and child PID `12398` were terminated, and `pgrep -fl "backtest.py"` confirmed no remaining backtest process.

7. Risk/safety checks:
   - No `.env`, secret, credential, API key, private token, live/mainnet execution flag, broker, risk gate, or order endpoint was changed.
   - Nightly env overrides are child-process-only and cannot persist policy changes.
   - Secret-like env var names are rejected before subprocess execution.
   - `backtest.py --report-out` is output-path only and does not affect trading/runtime code.
   - Existing `backtest.py` can still use public candle cache/data paths; this work did not add any new network endpoint.
   - No accidental backtest queue item was consumed or marked during verification; operational queue remained empty.

8. Checks before next task:
   - For a real queued run, confirm `data/backtest_queue.jsonl` has intended pending items first.
   - Use `python3 scripts/nightly_backtest.py --dry-run --limit N` before non-dry nightly consumption.
   - Review `result.report_path`, `result.results`, and `result.gate_rejections` before promoting any policy candidate.
   - Do not treat a `done` backtest queue item as approval to change policy; small-alt promotion and policy relaxation still require manual review/approval workflow.

9. Phase impact:
   - Phase 4 `IMP-095-B / IMP-096-B nightly backtest runner` is DONE for subprocess execution, report parsing, and queue result mutation.
   - Phase 4 remains PARTIAL because A/B shadow preset runtime hook and enriched OI/LSR historical validation remain.
   - Phase 3 remains ACTIVE/PARTIAL; action evidence collection is unchanged by this offline backtest runner work.

10. Net-new unresolved ideas found:
   - None. Stale-running queue recovery and cron/launchd scheduling are already operational decisions/future hardening, not completed in this session.

11. Applied now:
   - Real nightly subprocess runner.
   - Safe child-process-only env override guard.
   - Unique nightly `--report-out` report path support.
   - JSON report parser and queue result summarizer.
   - Queue `running` timestamp recording.
   - Regression tests and actual cached report-out smoke.
   - Phase board and REGISTRY updates.

12. Deferred items and target Phase:
   - Phase 4: A/B shadow preset runtime hook.
   - Phase 4: enriched OI/LSR historical validation for `CrowdedSqueeze`.
   - Phase 4/ops: cron or launchd scheduling for nightly runner after 대표님 decides timing and queue policy.
   - Phase 4 hardening: stale `running` queue recovery if a runner dies mid-job.

13. Blocked items requiring 대표님 decision:
   - None.

14. Roles used:
   - Researcher: inspected Phase board, queue schema, nightly stub, backtest CLI/report shape, tests, and recent session evidence.
   - Explorer agent: spawned read-only explorer `019e5ee7-007b-7002-8537-32eda0a52c2d`; it identified the same-day report overwrite risk and recommended explicit report output.
   - Coder: implemented runner, report parser, queue timestamp, `--report-out`, and tests.
   - Backtester: ran cached BTCUSDT 15m report-out smoke.
   - QA: ran compile, targeted pytest, safety invariant, ledger audit, readiness check, prompt drift audit, and runtime status check.
   - Documentation Curator: updated `PHASE_STATUS.md`, `REGISTRY.md`, and this session result.
