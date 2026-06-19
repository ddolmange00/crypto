# Session 2026-05-26 01:20 KST - Entry TP/SL Distance Diagnosis

1. Work goal:
Check 대표님's observation that current entry TP/SL distances are too short, identify the verified root cause, and apply a narrow testnet-safe fix without changing `.env`, credentials, risk gates, or Binance endpoint policy.

2. Files inspected:
- `AGENTS.md`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/improvements/PROJECT_FILE_INDEX.md`
- `pipeline/results/session_20260526_0015_phase4_candidate_evidence.md`
- `pipeline/results/session_20260525_2209_phase3_data_check.md`
- `.env` variable names and non-secret policy values only
- `/tmp/cryptobot.out`
- `data/trade_log.json`
- `data/positions_binance_virtual.json`
- `data/state/position_state.json`
- `bot.py`
- `config/settings.py`
- `config/trading_modes.py`
- `config/profiles/tier_thresholds.yaml`
- `engine/execute/execution/executor.py`
- `engine/execute/execution/persona_classifier.py`
- `engine/decide/signal/trend_pullback.py`
- `engine/decide/signal/multi_tf/scalp_1m_signal.py`
- `engine/decide/signal/multi_tf/scalp_3m_signal.py`
- `engine/observe/analysis/volatility.py`
- `tests/test_imp087_persona_router.py`
- `tests/test_b1_b2_b3_runtime_registration.py`
- `tests/test_imp101_position_adoption.py`
- `tests/test_imp088_pyramiding.py`
- `tests/test_executor.py`

3. Files changed:
- `bot.py`
- `engine/execute/execution/persona_classifier.py`
- `tests/test_imp087_persona_router.py`
- `tests/test_b1_b2_b3_runtime_registration.py`
- `pipeline/results/session_20260526_0120_entry_tp_sl_diagnosis.md`

4. Implementation summary:
- Verified current runtime policy: `.env` has `CRYPTO_TRADING_MODE=aggressive`, `CRYPTO_WS_SCALP_ENABLED=1`, and mode injection sets `CRYPTO_PERSONA_ROUTER_ENABLED=1`.
- Verified recent actual entry distances from `data/trade_log.json`: `Scalp1m` entries had SL as low as `0.0121%`, median `0.0393%`; `Scalp3m` median SL was `0.1975%`; `TrendPullback` median SL was `0.4575%`.
- Root cause 1: `bot._ws_kline_consumer()` used the WS 1m/3m signal path and called `executor.execute_signal(signal, ctx)` without applying the same IMP-087 persona TP/SL router used by the normal scan path. This let raw 1m ATR levels become live `binance_virtual` entries.
- Root cause 2: persona-routed new-entry TP1 could be inside 1R because persona TP1 ATR multiples were sometimes smaller than the derived initial risk distance. Recent `TrendPullback` and `Scalp3m` entries showed RR below 1.0.
- Added `_apply_persona_router_to_signal()` helper in `bot.py` and routed both normal scan entries and WS scalp entries through it.
- Added `min_tp1_r` support to `derive_levels()` and applied `CRYPTO_PERSONA_MIN_TP1_R` with default `1.0` only from `apply_persona_to_signal()`, so new-entry persona routing cannot set TP1 inside 1R.
- Kept `position_adopter` behavior unchanged by leaving bare `derive_levels()` default behavior as before unless `min_tp1_r` is explicitly passed.

5. Tests run and exact results:
- `python3 -m py_compile bot.py engine/execute/execution/persona_classifier.py tests/test_imp087_persona_router.py tests/test_b1_b2_b3_runtime_registration.py` - PASS.
- `python3 -m pytest tests/test_imp087_persona_router.py tests/test_b1_b2_b3_runtime_registration.py -q` - PASS, 20 tests passed.
- Initial broader run `python3 -m pytest tests/test_imp101_position_adoption.py tests/test_imp088_pyramiding.py tests/test_executor.py -q` - FAIL, 1 failure because the first implementation also changed adoption TP1 behavior.
- After scoping the min-TP1-R guard to `apply_persona_to_signal()`: `python3 -m pytest tests/test_imp087_persona_router.py tests/test_b1_b2_b3_runtime_registration.py tests/test_imp101_position_adoption.py tests/test_imp088_pyramiding.py tests/test_executor.py -q` - PASS, 61 tests passed.
- `python3 scripts/safety_invariant_check.py --paths bot.py engine/execute/execution/persona_classifier.py tests/test_imp087_persona_router.py tests/test_b1_b2_b3_runtime_registration.py` - PASS.
- `python3 scripts/crypto_ledger_audit.py --json` - PASS, `open_positions=0`, `position_state_records=0`, `broker_position_records=0`, and zero orphan/stale/duplicate/mode/size issues.
- `python3 scripts/ai_native_shadow_readiness.py --json` - PASS as read-only diagnostic; readiness remains false because there is no open position and evidence floors are not met.
- `python3 scripts/llm_tp_sl_outcome_analytics.py --json` - PASS as read-only diagnostic; `management_actions_analyzed=23`, `closed_matches=20`, `unmatched_actions=3`, no issues.
- `bash scripts/restart_bot.sh --status` - PASS, one running bot PID `72840`.

6. Risk/safety checks:
- No `.env` values, credentials, API keys, endpoint URLs, broker adapters, live/mainnet flags, risk-gate bypasses, kill-switch behavior, or order endpoint policy were changed.
- Binance mainnet remains blocked and was not touched.
- The fix changes future entry TP/SL construction only after the runtime is restarted or reloaded. The currently running PID `72840` was not restarted in this session.
- The first attempted fix revealed an adoption-path regression through tests; it was corrected before completion.

7. Checks before next task:
- If 대표님 wants the fix active in the running bot, restart or reload the current bot process intentionally, then confirm `/tmp/cryptobot.out` contains `[WS-SCALP][IMP-087] persona applied` before the next WS scalp fill.
- After the next testnet entry, recompute entry SL/TP percentages from `data/trade_log.json` and confirm WS entries no longer use raw ultra-tight 1m ATR levels.
- Continue to keep Phase 3 evidence modes separate; current readiness remains blocked by no open position and unmet evidence floors.

8. Phase impact:
- Phase 3 remains ACTIVE/PARTIAL.
- This is a Phase 3 runtime-entry consistency fix that supports safer action evidence collection, but it does not promote Phase 3.
- Phase 5 ledger state is currently clean in the read-only audit.

9. Ideas found:
- None net-new unresolved. The relevant improvement was applied now.

10. Applied now:
- Unified normal scan and WS scalp entry paths through the same persona TP/SL router.
- Added a new-entry TP1 minimum 1R guard for persona-routed signals.
- Added regression tests for WS persona routing and persona TP1 minimum-R behavior.

11. Deferred to phase:
- Phase 3: after runtime restart and next entry, collect post-fix evidence that `trade_log` entry distances are no longer raw 1m-ATR tight.
- Phase 6: only after enough paired trade data exists, tune `CRYPTO_PERSONA_MIN_TP1_R` or persona multipliers from evidence instead of intuition.

12. Blocked items requiring 대표님 decision:
- Whether to restart the currently running bot PID `72840` so the code fix takes effect in the active `binance_virtual` runtime.

13. Roles/agents used:
- Lead/Researcher: inspected Phase board, runtime logs, recent trade logs, env policy values, TP/SL producer and consumer paths.
- Lead/Execution-Safety Reviewer: checked risk/execution boundaries, safety invariant scan, ledger audit, and no mainnet/order-endpoint changes.
- Lead/Coder: applied the narrow code fix and tests.
- Lead/QA: ran targeted and broader regression tests, caught and corrected the adoption-path regression.
