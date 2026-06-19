# Session Result - IMP-114 Duplicate Race Guard

1. Work goal:
   Implement the recommended Phase 4 starting point: duplicate-guard race tests for concurrent same-symbol entries, and fix any concrete safety/ledger issue discovered during verification.

2. Files inspected:
   - `pipeline/improvements/PHASE_STATUS.md`
   - `engine/execute/execution/executor.py`
   - `engine/risk/risk/duplicate_position_guard.py`
   - `engine/execute/execution/risk_submit.py`
   - `engine/execute/execution/base.py`
   - `engine/execute/execution/paper_broker.py`
   - `engine/execute/execution/binance_virtual.py`
   - `engine/risk/risk/risk_engine.py`
   - `engine/learn/review/trade_logger.py`
   - `engine/infra/state/position_state.py`
   - `bot.py`
   - `scripts/crypto_ledger_audit.py`
   - `tests/test_executor.py`
   - `tests/test_duplicate_position_guard.py`
   - `tests/test_trade_logger.py`
   - `tests/test_imp088_pyramiding.py`
   - `reports/binance_virtual_orders.jsonl`
   - `data/trade_log.json`
   - `data/positions_binance_virtual.json`
   - `data/state/position_state.json`
   - `/tmp/cryptobot.log`

3. Files changed:
   - `engine/execute/execution/executor.py`
   - `engine/learn/review/trade_logger.py`
   - `bot.py`
   - `tests/test_executor.py`
   - `tests/test_trade_logger.py`
   - `data/trade_log.json`
   - `pipeline/improvements/PHASE_STATUS.md`
   - `pipeline/results/session_20260525_2018_imp114_duplicate_race_guard.md`

4. Summary of implementation:
   - Added a module-level symbol `RLock` in `Executor` so concurrent same-symbol `execute_signal()` calls are serialized across executor instances sharing a broker.
   - Added a race regression test that delays the first broker submit and starts a second same-symbol entry; the expected outcome is one fill, one duplicate block, one broker order, and one final position quantity.
   - During runtime verification, boot audit found BTCUSDT `size_mismatch`: broker/state quantity `0.114` vs trade opener quantity `0.076`.
   - Root cause: IMP-088 add-on order filled `0.038` BTCUSDT SHORT at `2026-05-25T20:02:34+09:00`, but add-on fills were not merged into the active `trade_log` opener or immediately synced to `PositionStateStore`.
   - Added `TradeLogger.merge_addon_entry()` to merge add-on fills into the existing active opener using weighted average price, avoiding false duplicate opener rows.
   - Wired IMP-088 add-on success path in `bot.py` to merge add-on fills into `trade_log` and upsert `PositionStateStore` from broker position state.
   - Backfilled the verified BTCUSDT add-on into `data/trade_log.json`; opener `3a1e588f` now has `qty=0.114`, `price=77450.2333`, `addon_qty=0.038`, `addon_count=1`.
   - Restarted `binance_virtual` runtime so patched code is loaded; current PID is `4243`.

5. Tests run:
   - `python3 -m py_compile bot.py engine/execute/execution/executor.py engine/learn/review/trade_logger.py tests/test_executor.py tests/test_trade_logger.py tests/test_duplicate_position_guard.py engine/risk/risk/duplicate_position_guard.py engine/execute/execution/risk_submit.py scripts/crypto_ledger_audit.py`
   - `python3 -m pytest tests/test_executor.py tests/test_duplicate_position_guard.py -q`
   - `python3 -m pytest tests/test_executor.py tests/test_duplicate_position_guard.py tests/test_trade_logger.py tests/test_imp088_pyramiding.py -q`
   - `python3 -m pytest tests/test_executor.py tests/test_duplicate_position_guard.py tests/test_trade_logger.py tests/test_imp088_pyramiding.py tests/test_paper_broker.py tests/test_binance_virtual_broker.py tests/test_risk_engine.py tests/test_llm_executor_integration.py tests/test_crypto_ledger_audit.py -q`
   - `python3 scripts/safety_invariant_check.py --paths bot.py engine/execute/execution/executor.py engine/learn/review/trade_logger.py tests/test_executor.py tests/test_trade_logger.py tests/test_duplicate_position_guard.py engine/risk/risk/duplicate_position_guard.py engine/execute/execution/risk_submit.py scripts/crypto_ledger_audit.py`
   - `python3 -m json.tool data/trade_log.json`
   - `python3 scripts/crypto_ledger_audit.py --json`
   - `python3 scripts/ai_native_shadow_readiness.py --json`
   - `python3 scripts/prompt_drift_audit.py`
   - `bash scripts/restart_bot.sh --stop`
   - `bash scripts/restart_bot.sh`
   - `bash scripts/restart_bot.sh --status`

6. Exact test results:
   - `py_compile`: PASS.
   - Duplicate guard focused tests: PASS, 20 tests.
   - Executor/duplicate/trade_logger/pyramiding tests: PASS, 55 tests.
   - Final execution/risk regression suite: PASS, 106 tests.
   - `safety_invariant_check`: PASS.
   - `json.tool data/trade_log.json`: PASS.
   - `crypto_ledger_audit.py --json`: PASS, all issue counts 0.
   - Runtime restart: PASS, one bot process running, PID `4243`.
   - Boot audit after restart: PASS, all issue counts 0.
   - `ai_native_shadow_readiness.py --json` at `2026-05-25 20:21 KST`: active mode `binance_virtual_applied`; `testnet_applied_records=46`; `testnet_applied_management_records=15`; `testnet_applied_management_with_regime_metadata=2`; `evidence_floor_met=false`.
   - `prompt_drift_audit.py`: PASS (`prompt drift audit: PASS`).

7. Risk/safety checks:
   - No `.env`, secret, credential, API key, live/mainnet flag, or mainnet endpoint was changed.
   - Runtime remains `binance_virtual`.
   - Duplicate-entry lock serializes entry execution only; it does not bypass risk gate, kill switch, or broker preflight checks.
   - Add-on merge does not create a new order path; it only records a verified filled add-on into the existing active opener and syncs local state.
   - Existing ADD_PARTIAL/add-on behavior remains allowed by policy; the duplicate-entry lock does not convert approved add-ons into duplicate-entry blocks.

8. Checks before next task:
   - Before interpreting Phase 3 evidence, run `python3 scripts/crypto_ledger_audit.py --json`; evidence should not be reviewed when duplicate or size mismatch exists.
   - For further duplicate/idempotency work, inspect `engine/execute/execution/risk_submit.py`, `engine/execute/execution/binance_virtual.py`, and broker intent metadata before adding a broader reservation layer.
   - Do not add broker-level same-side blocking unless entry/add-on/exit intent is explicit, or approved add-ons can be broken.

9. Phase impact:
   - Phase 4 IMP-114 duplicate guard race tests are DONE for the main `Executor.execute_signal()` entry path.
   - Phase 4 remains PARTIAL because nightly real runner, A/B shadow hook, and enriched OI/LSR validation remain.
   - Phase 3 remains ACTIVE/PARTIAL; evidence floor is still unmet.
   - Phase 5 gained a new follow-up: execution-wide symbol-intent reservation beyond `Executor`.

10. Net-new unresolved ideas found:
   - None beyond the Phase 5 follow-up recorded below.

11. Applied now:
   - Symbol-level `Executor` entry lock.
   - Concurrent duplicate-entry regression test.
   - Add-on trade-log merge helper and regression test.
   - IMP-088 add-on ledger/state sync.
   - Verified BTCUSDT add-on backfill.
   - Runtime restart and boot-audit verification.
   - Phase board update.

12. Deferred items and target Phase:
   - Phase 5: design execution-wide symbol-intent reservation for broker/risk-submit boundaries so non-Executor paths can be guarded without blocking approved add-ons, reduce-only exits, or LLM-managed actions.

13. Blocked items requiring 대표님 decision:
   - None.

14. Roles used:
   - Researcher: inspected Phase board, duplicate guard code, execution paths, broker behavior, and current ledger state.
   - Execution/Safety Reviewer: spawned read-only explorer `019e5ed3-59b0-7aa2-b0be-ea2dce038811`; it confirmed the TOCTOU race and recommended code fix plus broader Phase 5 reservation follow-up.
   - Coder: implemented entry locking, race test, add-on merge helper, bot add-on ledger sync, and verified data backfill.
   - QA: ran compile, targeted pytest suites, final 106-test execution/risk regression suite, safety invariant, JSON, audit, readiness, and prompt drift checks.
   - Documentation Curator: updated `PHASE_STATUS.md` and saved this session result.
