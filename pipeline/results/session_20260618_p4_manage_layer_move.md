# Session Result — 2026-06-18 — P4 Manage Layer Ownership Move

## Scope

- Source authority: `docs/architecture/ARCHITECTURE_MAP_2026-06-17.md` P4.
- Goal: create `engine/manage/manage/` and move the Manage-owned bundle out of `engine/execute/execution/` while preserving legacy imports and runtime behavior.
- Safety boundary: no `.env` changes, no broker route changes, no Binance mainnet enablement, no kill-switch/risk-gate bypass.

## Applied

- Added `engine/manage/manage/` as the owner package for:
  - `position_monitor`
  - `style_manager`
  - `persona_classifier`
  - `pyramiding_engine`
  - `position_adopter`
  - `triple_barrier`
  - `chandelier_stop`
  - `breakeven_r`
  - `dynamic_tp_reanchor`
  - `pre_tp_giveback`
  - `pre_tp_profit_trail`
  - `pre_tp_trail_defer`
  - `partial_exit`
  - `tp_downward`
  - `adaptive_time_stop`
  - `stop_tighten_guard`
  - `reverse_exit`
- Replaced the corresponding `engine/execute/execution/*` modules with legacy import wrappers that alias to `engine.manage.manage.*` in `sys.modules`.
- Moved production imports for the P4 targets to `engine.manage.manage.*` in `bot.py`, `main.py`, `engine/learn/ai_native/*`, `engine/infra/backtest/simulator.py`, `engine/infra/notify/telegram.py`, and `scripts/trail_defer_backtest.py`.
- Updated internal Manage peer imports so `engine/manage/manage/*` does not depend on legacy `engine.execute.execution.<P4 target>` wrappers.
- Added `tests/test_p4_manage_contract.py` to pin:
  - legacy execution import identity
  - representative export parity
  - production caller import direction
  - Manage package not importing legacy wrappers
- Updated `tests/test_exit_reason_taxonomy_pin.py` so the exit-reason source pin follows the new owner path: `engine/manage/manage/position_monitor.py`.
- Updated `docs/architecture/ARCHITECTURE_MAP_2026-06-17.md` to mark P4 complete and set P5 as next.

## Evidence

- RED first:
  - `python3 -m pytest tests/test_p4_manage_contract.py -q` failed before `engine/manage/manage` existed.
  - After adding `reverse_exit` to the P4 target list, the P4 contract failed until `engine/manage/manage/reverse_exit.py`, the wrapper, and production import were aligned.
- Targeted GREEN:
  - `python3 -m pytest tests/test_p4_manage_contract.py tests/test_imp069_reverse_exit.py -q` passed.
  - Full related Manage/exit suite passed:
    `python3 -m pytest tests/test_p4_manage_contract.py tests/test_position_monitor.py tests/test_executor_exit_integration.py tests/test_llm_exit_sanity_integration.py tests/test_exit_attribution.py tests/test_response_log.py tests/test_imp290_fill_grace.py tests/test_f3_all_block_protective_sl.py tests/test_imp064a_signal_attribution.py tests/test_hybrid_divergence_monitor.py tests/test_telegram_notifier.py tests/test_runtime_reconcile_orphan_adopt.py tests/test_imp101_position_adoption.py tests/test_style_manager.py tests/test_promotion_trend_gate.py tests/test_sl_mutation_lock.py tests/test_chandelier_stop.py tests/test_exit_vol_chandelier.py tests/test_triple_barrier.py tests/test_exit_vol_maxhold.py tests/test_imp061_breakeven_r.py tests/test_dynamic_tp_reanchor.py tests/test_pre_tp_profit_trail.py tests/test_pre_tp_trail_defer.py tests/test_partial_exit.py tests/test_exit_vol_partial.py tests/test_tp_downward.py tests/test_adaptive_time_stop.py tests/test_stop_tighten_guard.py tests/test_imp088_pyramiding.py tests/test_imp087_persona_router.py tests/test_imp119_to_123_p0_patch.py tests/test_imp069_reverse_exit.py tests/test_exit_reason_taxonomy_pin.py -q`
- Full regression:
  - `python3 -m pytest tests/ -q` exit code 0 after the `reverse_exit` inclusion.
  - Only observed warning: `urllib3` `NotOpenSSLWarning` from the local Python SSL build.
- Static/import checks:
  - `python3 -m py_compile ...` passed for all P4 Manage modules, legacy wrappers, and changed tests.
  - `python3 scripts/safety_invariant_check.py --paths ...` passed with `safety invariant check: PASS`.
  - `rg` found no production imports of the moved P4 modules through `engine.execute.execution.<target>` outside legacy wrappers/tests.

## Codex Review

- Main P4 review:
  - S0 count: 0
  - S1 count: 0
  - Accepted findings: none
  - Applied follow-up from review: strengthened the P4 contract and fixed remaining internal Manage imports that still referenced legacy execution wrappers.
- Reverse-exit follow-up review:
  - S0 count: 0
  - S1 count: 0
  - Accepted findings: none
  - Rejected concerns after real-code inspection: import alias break, risk/order bypass, kill-switch/mainnet leak, import cycle, behavior regression from default ON.
- Codex sandbox note: Codex could not run pytest/py_compile in its read-only sandbox because usable temp/cache creation failed. Local verification above was run in this session and passed.

## Safety Notes

- Reverse-exit remains advisory; `bot.py` submits its close through `submit_order_with_risk_gate` with `reduce_only=True`.
- `engine/manage/manage/position_monitor.py` still uses `submit_order_with_risk_gate` and `should_block_exit`; the move did not create a direct broker submission path.
- `engine/manage/manage/*` may still import execution infrastructure such as `base`, `risk_submit`, `r_multiples`, `exit_profile`, maker lifecycle, and price metrics. Those are not P4 legacy wrappers and remain the current execution/runtime boundary.
- The worktree was already dirty before P4. This session did not revert unrelated files.

## Rollback

- Revert the P4 diff: remove `engine/manage/manage/`, restore the moved `engine/execute/execution/*` module bodies, and restore production imports to `engine.execute.execution.*`.
- No `.env` rollback is required because P4 did not change runtime configuration.

## Next

- P5: move `scenario_queue.py` and `scenario_fire.py` into `engine/decide/scenario/` with RED parity tests, legacy wrappers, full regression, safety invariant check, and Codex/deep-review because the path is execution-adjacent.
