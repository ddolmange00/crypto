# Phase 3 Action Evidence Mode Fix

1. Work goal:
Correct the confusing Phase 3 readiness logic that treated
`CRYPTO_AINC_DRY_RUN=0` as a generic blocker even though the project runtime
baseline is `binance_virtual`.

2. Files inspected:
- `scripts/ai_native_shadow_readiness.py`
- `scripts/llm_action_ledger.py`
- `tests/test_ai_native_shadow_readiness.py`
- `pipeline/improvements/PHASE_STATUS.md`

3. Files changed:
- `scripts/ai_native_shadow_readiness.py`
- `tests/test_ai_native_shadow_readiness.py`
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/results/session_20260525_1653_action_evidence_mode_fix.md`

4. Summary of implementation:
Split Phase 3 evidence reporting into two explicit modes:

- `paper_shadow`: `CRYPTO_AINC_DRY_RUN=1`, no broker/position mutation, counts
  `dry_run=true` records.
- `binance_virtual_applied`: `CRYPTO_AINC_DRY_RUN=0`, AI Native actions may be
  applied to the testnet/virtual position after deterministic gates, counts
  executed non-dry-run management actions.

`ai_native_shadow_readiness.py` now reports `active_mode`,
`controls_ready`, `runtime_prerequisites_met`, dry-run counts, and
testnet-applied management-action counts separately. Disabled dry-run is no
longer an issue in default readiness mode; it is only an issue when
`--require-paper-shadow` is explicitly requested.

5. Tests run:
- `python3 -m py_compile scripts/ai_native_shadow_readiness.py tests/test_ai_native_shadow_readiness.py`
- `python3 -m pytest tests/test_ai_native_shadow_readiness.py tests/test_llm_action_ledger.py tests/test_llm_tp_sl_outcome_analytics.py -q`
- `python3 scripts/safety_invariant_check.py --paths scripts/ai_native_shadow_readiness.py tests/test_ai_native_shadow_readiness.py pipeline/improvements/PHASE_STATUS.md`
- `python3 scripts/prompt_drift_audit.py`
- `python3 scripts/ai_native_shadow_readiness.py --json`
- `python3 scripts/ai_native_shadow_readiness.py --json --require-paper-shadow`

6. Exact test results:
- `py_compile`: passed
- `pytest`: `17 passed`
- `safety_invariant_check`: `PASS`
- `prompt_drift_audit`: `PASS`
- Default readiness now reports `active_mode=binance_virtual_applied`,
  `controls_ready=true`, `runtime_prerequisites_met=true`, `issues=[]`,
  `testnet_applied_management_records=13`, `evidence_floor_met=false`, and
  `next_action=continue_monitored_binance_virtual_applied_collection`.
- `--require-paper-shadow` still reports `ainc_dry_run_disabled` and
  `paper_shadow_min_records_not_met`, as intended for explicit no-execution
  shadow collection.

7. Risk/safety checks:
- No `.env`, credential, endpoint, broker, risk gate, or execution path changed.
- No mainnet/live path added.
- The change is reporting/readiness logic only.

8. Checks before next task:
- Use `python3 scripts/ai_native_shadow_readiness.py --json` for normal Phase 3
  action-evidence status.
- Use `--require-paper-shadow` only when the task specifically asks for
  no-execution paper-shadow evidence.
- Use `python3 scripts/llm_tp_sl_outcome_analytics.py --json` to inspect matched
  outcomes once more management-action records accumulate.

9. Phase impact:
Phase 3 remains ACTIVE/PARTIAL. The blocker is no longer stated as
`CRYPTO_AINC_DRY_RUN=0`; the correct current status is
`binance_virtual_applied` mode with 13/30 applied management-action records.

10. Ideas found:
None.

11. Applied now:
- Fixed readiness evidence-mode semantics.
- Added tests for default testnet-applied mode, explicit paper-shadow mode, and
  applied-management evidence floor.
- Updated Phase wording to avoid forcing dry-run wording onto `binance_virtual`
  applied evidence.

12. Deferred items and target Phase:
- Phase 3: collect at least 30 applied management-action records in
  `binance_virtual_applied` mode or explicitly switch to paper-shadow collection
  if 대표님 wants no-execution evidence.
- Phase 3: standardize regime-change metadata.

13. Blocked items requiring 대표님 decision:
- None for this fix.
