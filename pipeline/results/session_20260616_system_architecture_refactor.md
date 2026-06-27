# 2026-06-16 — System Architecture Refactor Pass

## Scope

- Target: 전체 알고리즘 연결도를 계층별로 파악하고, 기능 추가식 IMP/env 토글 확장을 멈추는 방향의 구조 정리.
- Safety boundary: no broker/risk/order-route behavior change, no mainnet/live order path, no `.env` change, no runtime process change.
- Active architecture target: `Observe -> Scenario -> Thesis -> Risk -> Execution -> Manage -> Learning -> UI/Ops`.

## Current Connection Map

- Observe: `engine/observe/scanner`, `engine/infra/ws`, Binance market clients, `MarketSnapshot`, BTC/multi-TF/regime observation helpers.
- Scenario: `engine/observe/analysis/zone_scenario.py`, `engine/execute/execution/scenario_queue.py`, `engine/execute/execution/pullback_queue.py`, scenario transition journals.
- Thesis: `engine/decide/signal/engine_profile.py`, `engine/decide/signal/thesis_builder.py`, `engine/observe/analysis/position_thesis.py`, signal engine profiles and carry metadata.
- Risk: `engine/risk/risk/risk_engine.py`, entry gates in `engine/execute/execution/*gate.py`, kill switch, duplicate guard, stale/news/entry-quality filters.
- Execution: `engine/execute/execution/executor.py`, `engine/execute/execution/base.py`, `engine/execute/execution/scenario_fire.py`, broker adapters including `binance_virtual`.
- Manage: `engine/execute/execution/position_monitor.py`, trailing/partial/reverse/pyramid/pre-TP modules.
- Learning: `engine/learn/review`, `engine/learn/ai_native`, trade logger, MFE path observer, attribution/cohort/engine-health scripts.
- UI/Ops: `engine/infra/ops`, dashboard state/export helpers, env governance, session/aibrain scripts.

## Applied Now

1. Scenario data contract split.
   - Added `engine/decide/scenario/types.py`.
   - Added `engine/decide/scenario/__init__.py`.
   - Moved `ZoneScenario`, queue state labels, abort reasons, and named scenario type labels out of `engine/execute/execution/scenario_queue.py`.
   - `scenario_queue` now imports and re-exports the shared contract for backward compatibility.

2. Planner no longer depends on execution queue for scenario types.
   - `engine/observe/analysis/zone_scenario.py` now imports `ZoneScenario` and scenario type constants from `engine.decide.scenario.types`.
   - This removes one analysis -> execution type dependency without changing enqueue/fire behavior.

3. Boundary regression test added.
   - `tests/test_scenario_contract_boundary.py` verifies planner contract imports and `scenario_queue` compatibility re-export.

4. Shared scenario policy threshold split.
   - Added `engine/decide/scenario/policy.py`.
   - Moved `CRYPTO_STOP_FLOOR_PCT` scenario minimum-SL parsing to `scenario_min_sl_pct()`.
   - `engine/observe/analysis/zone_scenario.py` keeps `_min_sl_pct()` as a compatibility wrapper.
   - `engine/execute/execution/scenario_fire.py` now imports the neutral policy module instead of analysis internals.

5. Scenario enqueue orchestration owner split.
   - Added `engine/decide/scenario/pipeline.py`.
   - `engine/decide/signal/engine_profile.py` now calls `engine.decide.scenario.pipeline.maybe_enqueue_scenario()`.
   - `engine/observe/analysis/zone_scenario.py` keeps `maybe_enqueue_scenario()` only as a compatibility wrapper.
   - `tests/test_engine_profile.py` now patches the scenario pipeline owner.

6. Scenario pre-entry gate callback owner split.
   - Added `engine.decide.scenario.pipeline.build_news_entry_gate()`.
   - `bot._maybe_scenario_pass()` now asks the scenario pipeline to build the news/sentiment pre-ENTER hold callback.
   - Behavior preserved: block reason returns as-is, allow returns `None`, evaluator errors fail closed as `"news_gate_error"`.
   - Added `tests/test_scenario_pipeline.py` and updated `tests/test_bot_scenario_pass.py`.

7. Scenario fire runtime context seam.
   - Added `engine.decide.scenario.pipeline.ScenarioFireContext`.
   - `bot._maybe_scenario_pass()` constructs the context once and `_fire_fn` uses it for snapshots, BTC snapshot,
     runtime components, risk context, Kelly history, position-state upsert, and entry alert.
   - The actual `executor.execute_signal(...)` call and fill bookkeeping order remain in `bot.py`.
   - This is the seam needed before moving the larger fire function body out of `bot.py`.

8. Scenario fire precheck extraction.
   - Added `ScenarioFirePrecheckResult`.
   - Added `engine.decide.scenario.pipeline.evaluate_scenario_fire_prechecks()`.
   - Moved missing-snapshot skip, `refresh_fire_coords()` skip, thesis veto, missing-thesis skip,
     zone-aux observe journaling, and zone-aux blocking out of `bot._maybe_scenario_pass()`.
   - `bot._maybe_scenario_pass()` now calls the helper after `build_scenario_signal()` and before
     `executor.execute_signal(...)`.
   - Risk context, executor submission, Kelly history, fill bookkeeping, position state upsert,
     and entry alert remain in `bot.py`.

9. Scenario fire order submission extraction.
   - Added `ScenarioFireOrderResult`.
   - Added `engine.decide.scenario.pipeline.execute_scenario_fire_order()`.
   - Moved risk-context construction, Kelly R-history fetch, and `executor.execute_signal(...)` submission out of
     `bot._maybe_scenario_pass()`.
   - `bot.py` still owns filled-status bookkeeping: frequency kill, execution count, position-state upsert, and entry alert.

10. Scenario fire post-fill extraction.
   - Added `ScenarioFireContext.execution_count_increment`.
   - Added `ScenarioFireContext.increment_execution_count()`.
   - Added `engine.decide.scenario.pipeline.handle_scenario_fire_post_fill()`.
   - Moved filled/partially-filled bookkeeping out of `bot._maybe_scenario_pass()`.
   - The injected execution-count callback keeps `_state.execution_count += 1` under `_state_lock`.
   - Post-fill order remains `check_freq_kill -> execution_count++ -> position_state upsert -> entry alert`.

11. Scenario fire callback factory.
   - Added `engine.decide.scenario.pipeline.build_scenario_fire_callback()`.
   - `bot._maybe_scenario_pass()` no longer defines `def _fire_fn`; it prepares `ScenarioFireContext` and asks the
     pipeline for the callback.
   - The factory composes signal building, prechecks, order submission, and post-fill handling in the same order.
   - Existing `fire_fn(rec, leg, mark) -> status` contract for `scenario_queue.evaluate_scenario_pass()` is preserved.

12. Scenario watcher-runner extraction.
   - Added `engine.decide.scenario.pipeline.build_scenario_watcher_maps()`.
   - Added `engine.decide.scenario.pipeline.run_scenario_watcher_pass()`.
   - Moved `evaluate_scenario_pass(...)` wiring, mark/snapshot lookup callbacks, and transition summary logging out of
     `bot._maybe_scenario_pass()`.
   - `bot._maybe_scenario_pass()` now prepares runtime context and delegates the watcher pass to the scenario pipeline.

13. Scenario execute-enable callback boundary.
   - Added `engine.decide.scenario.pipeline.build_scenario_fire_callback_if_enabled()`.
   - Removed direct `is_scenario_entry_enabled` / `is_scenario_execute_enabled` policy imports from `bot._maybe_scenario_pass()`.
   - Scenario queue entry-enable behavior remains owned by `evaluate_scenario_pass(...)`; execute-enable behavior is checked
     by the scenario pipeline helper before building a fire callback.

14. aibrain backlog validator reconciliation.
   - Normalized existing backlog metadata for `AB-0006`, `AB-0025`, `AB-0032`, and `AB-0033`.
   - Regenerated the generated backlog table in `project_brain/state/STATUS.md`.
   - Added `project_brain/state/JOURNAL/2026-06-16_backlog_validator_reconcile.md`.
   - No trading runtime, `.env`, broker, risk, order, or data state changed.

15. Scenario runtime-pass builder extraction.
   - Added `engine.decide.scenario.pipeline.run_scenario_runtime_pass()`.
   - Moved mark/snapshot map construction, `ScenarioFireContext` construction, execute-enabled fire callback creation,
     news entry-gate creation, and watcher-runner call composition out of `bot._maybe_scenario_pass()`.
   - `bot._maybe_scenario_pass()` now snapshots runtime dependencies under `_state_lock`, injects project callbacks, and
     delegates the scenario pass to `run_scenario_runtime_pass()`.
   - No trading runtime, `.env`, broker, risk, order route, or mainnet policy changed.

16. Removed analysis-layer scenario enqueue compatibility wrapper.
   - Removed `engine.observe.analysis.zone_scenario.maybe_enqueue_scenario()`.
   - `zone_scenario.__all__` now exports only planner/fire-coordinate helpers: `build_zone_scenario` and
     `refresh_fire_coords`.
   - The only production enqueue owner remains `engine.decide.scenario.pipeline.maybe_enqueue_scenario()`, called by
     `engine.decide.signal.engine_profile`.
   - This closes the analysis -> scenario enqueue compatibility surface without changing queue/fire behavior.

17. Entry gate pipeline facade contract.
   - Added `engine/execute/execution/entry_pipeline.py`.
   - Added `run_entry_gate_stages(context, *, stages=...)` as a pure ordered short-circuit runner.
   - Added `tests/test_entry_pipeline_facade.py` to pin ordered stage execution and allow-through behavior.
   - Accepted sub-agent S3 clarity finding and renamed the test away from claiming real executor gate order before
     executor wiring exists.
   - No executor wiring, broker route, risk rule, order route, `.env`, mainnet policy, or runtime process changed.
   - This creates the next safe extraction seam before moving existing executor gate blocks behind a facade.

18. Scenario fire precheck runner wiring.
   - `build_scenario_fire_callback(...)` now accepts an `entry_stage_runner` dependency defaulting to
     `run_entry_gate_stages`.
   - The scenario fire precheck block/allow decision is routed through the pure entry runner.
   - The ready precheck result still supplies the existing snapshot to `execute_scenario_fire_order(...)`.
   - Added a ready-path test to prove the precheck snapshot is preserved through the runner boundary.
   - `execute_scenario_fire_order(...)`, `executor.execute_signal(...)`, risk evaluation, broker submission, and
     post-fill bookkeeping order were not moved.

19. Executor early gate runner wiring.
   - `engine/execute/execution/executor.py` now imports `run_entry_gate_stages`.
   - `_execute_signal_locked()` routes only the existing early extracted gates through the runner:
     `regime_engine -> regime_side -> reversal -> support_resistance -> setup_quality`.
   - `_gate_score` and `_q_cutoff` are preserved through a local state dict before grade classification.
   - Added `tests/test_executor_entry_pipeline.py` to verify runner usage, gate order, `_gate_score` propagation,
     `_q_cutoff` effect on grade cutoff, and no broker position side effect on blocked paths.
   - Grade, duplicate/maker guard, entry reprice, SEQ, structural stop, stop floor, low-vol, over-extension,
     fee-edge, sizing, final risk gate, and broker submit were not moved into the runner.

20. Executor initial gate helper boundary.
   - Added `_InitialEntryGateResult`.
   - Added `Executor._run_initial_entry_gates(...)`.
   - `_execute_signal_locked()` now delegates the early gate runner group to this helper before grade.
   - Updated source-level pins for regime-side and setup-quality wiring so they check the new helper boundary plus
     downstream grade usage.
   - Strengthened q-cutoff/no-submit test by capturing `classify_grade(..., entry_score_min=40)` and making
     `broker.submit_order` fail if called on the blocked path.

21. Initial gate state contract hardening.
   - Added `_InitialEntryGateState`.
   - `_run_initial_entry_gates(...)` now passes a typed state object into `run_entry_gate_stages(...)` instead of a
     dict.
   - Missing `gate_score` / `q_cutoff` are defaulted before returning `_InitialEntryGateResult`, keeping the
     non-Optional result contract true even on early-block paths.
   - If no early block exists but state-producing stages did not fill required values, the helper returns
     `initial_entry_gates_incomplete` before grade instead of allowing `round(None)`.
   - Added tests for typed state, incomplete-state fail-closed behavior, direct early-block short-circuit, and
     non-Optional defaults on early-block result.

22. Initial gate stage builder boundary.
   - Added `Executor._build_initial_entry_gate_stages(...)`.
   - `_run_initial_entry_gates(...)` now delegates stage tuple construction to the builder and keeps only state,
     runner execution, fail-closed incomplete-state handling, and result construction.
   - Added `test_executor_initial_gate_runner_uses_stage_builder`.
   - Updated source-level pins for regime-side/setup-quality wiring to inspect the builder boundary plus downstream
     grade usage.

23. Entry pipeline support type ownership.
   - Moved initial gate support contracts into `engine/execute/execution/entry_pipeline.py`:
     `InitialEntryGateState` and `InitialEntryGateResult`.
   - `executor.py` now imports those public contracts as private aliases for internal use.
   - Added `tests/test_entry_pipeline_facade.py::test_entry_pipeline_exports_initial_gate_state_contract`.
   - Updated executor focused tests to expect the public type name `InitialEntryGateState`.
   - Verified `entry_pipeline.py` remains stdlib-only and does not import `executor`, avoiding a circular import.

## Sub-Agent Review Usage

- Hooke / Architecture mapper: reviewed whether the new pure entry facade fits the architecture and recommended the next
  safe extraction boundary.
- Curie / Execution-Safety reviewer: reviewed broker/risk/order route risk and reported no S0/S1/S2 findings; one S3
  test-clarity finding was accepted and fixed; a later Task 19 review again reported no S0/S1/S2 findings.
- Pasteur / QA: independently verified the facade tests and recommended adding a stronger post-block non-evaluation
  test plus a ready-path snapshot preservation test; both tests were added.

## Findings / Next Refactor Candidates

- `bot.py` remains the main orchestration hub and directly coordinates Observe, Scenario, Thesis, Risk, Execution, Manage, Learning, and UI/Ops side effects.
- `zone_scenario.maybe_enqueue_scenario()` is now a compatibility wrapper. Once old imports disappear, it can be removed from the analysis planner public surface.
- Entry gates are scattered between `bot.py`, `executor.py`, `engine/execute/execution/*gate.py`, and scenario queue callbacks. A future `entry_pipeline` facade should only coordinate existing gates, not create a new trading method.
- The main scenario fire function body still lives inside `bot._maybe_scenario_pass()`. It should be moved only after a safer fire-context seam is defined, because it touches executor, risk context, broker state, Kelly history, kill-switch bookkeeping, position store, and notifications.
- A safer fire-context seam now exists. Next extraction should be limited to one sub-block at a time:
  first fire-coordinate/thesis/aux-gate prechecks, then risk-context/execute, then post-fill bookkeeping.
- Fire-coordinate/thesis/aux-gate prechecks are now extracted. Next extraction target is risk-context/executor
  submission only; post-fill bookkeeping should remain in `bot.py` until that smaller slice is verified.
- Risk-context/executor submission is now extracted. Next extraction target is post-fill bookkeeping only.
- Post-fill bookkeeping is now extracted. Next target can be a small `build_scenario_fire_callback(...)` factory so
  `bot._maybe_scenario_pass()` only prepares context, entry gate, and calls `evaluate_scenario_pass(...)`.
- The runtime-pass builder is now extracted. `bot._maybe_scenario_pass()` no longer owns `ScenarioFireContext`
  construction, news-gate callback creation, queue evaluation, transition counts, or queue enable/execute policy imports.
- `bot._maybe_scenario_pass()` still owns project-specific runtime dependency capture under `_state_lock`, the execution
  count increment callback, and imports `RiskContext`.
- The stale `zone_scenario.maybe_enqueue_scenario()` compatibility wrapper is removed.
- A pure `entry_pipeline` facade contract now exists. Next target can be wiring one small existing executor gate group
  into this facade while preserving executor lock, risk chokepoint, and broker submission order.
- Scenario fire precheck block semantics now use the pure entry runner. Next executor-facing slice should still avoid
  broker submit and final `RiskEngine.evaluate_order()` reordering; start with a named stage builder or one early
  blocking group only.
- Executor early extracted gates now use the pure entry runner. Next slice should promote this inline stage group into
  a named helper or context object before adding more gates; do not move final risk or broker submit yet.
- The initial gate stage group is now behind a named helper. Next slice should not add more executor gates until this
  helper boundary has been reviewed in the broader regression set; a later step can introduce a typed context object if
  the mutable state dict starts carrying more fields.
- Initial gate state is now typed and fail-closed for incomplete internal wiring. Next slice can consider extracting a
  named stage tuple/builder, but should still avoid moving duplicate/reprice/SEQ/risk/broker paths.
- Initial gate stage construction is now a named builder. Next slice can consider moving the initial-gate support types
  into `engine.execute.execution.entry_pipeline` if that reduces executor coupling, but do not move additional gates yet.
- Initial gate support types now live in `engine.execute.execution.entry_pipeline`. Next slice can consider moving the
  incomplete-state finalization helper into `entry_pipeline`, but still do not move additional executor gates.
- Env cleanup should continue through `engine/infra/ops/crypto_env_governance.py`; no new strategy/method env toggles should be added.

## Verification

- RED:
  - `python3 -m pytest tests/test_scenario_contract_boundary.py -q`
  - Result: failed before `engine.decide.scenario` existed.
  - `python3 -m pytest tests/test_scenario_contract_boundary.py -q`
  - Result: failed while `scenario_fire.py` imported analysis internals for `_min_sl_pct`.
  - `python3 -m pytest tests/test_scenario_contract_boundary.py tests/test_engine_profile.py::test_build_entry_decision_carries_decision_scalars -q`
  - Result: failed while analysis still imported execution queue behavior and before `engine.decide.scenario.pipeline` existed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_news_entry_gate_callback_owned_by_scenario_pipeline -q`
  - Result: failed before `build_news_entry_gate()` existed and while `_maybe_scenario_pass()` still defined `_news_entry_gate`.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q`
  - Result: failed before `ScenarioFireContext` existed and while `_maybe_scenario_pass()` still used direct snapshot lookup.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_fire_fn_thesis_veto_wired_before_execute tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q`
  - Result: failed before `evaluate_scenario_fire_prechecks()` existed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_execute_signal_submission_owned_by_scenario_pipeline -q`
  - Result: failed before `execute_scenario_fire_order()` existed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_post_fill_bookkeeping_owned_by_scenario_pipeline -q`
  - Result: failed before `handle_scenario_fire_post_fill()` existed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_fire_callback_owned_by_scenario_pipeline tests/test_bot_scenario_pass.py::test_fire_fn_thesis_veto_wired_before_execute tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q`
  - Result: failed before `build_scenario_fire_callback()` existed.
  - `python3 -m pytest tests/test_scenario_pipeline.py::test_build_scenario_watcher_maps_extracts_marks_and_snapshots tests/test_scenario_pipeline.py::test_run_scenario_watcher_pass_wires_eval_and_logs_summary tests/test_bot_scenario_pass.py::test_watcher_runner_owned_by_scenario_pipeline -q`
  - Result: failed before watcher map / runner helpers existed.
  - `python3 -m pytest tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_if_enabled_returns_none_when_execute_disabled tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_if_enabled_builds_when_execute_enabled tests/test_bot_scenario_pass.py::test_scenario_queue_enable_policy_owned_by_scenario_pipeline -q`
  - Result: failed before `build_scenario_fire_callback_if_enabled()` existed and while `bot._maybe_scenario_pass()` still directly imported scenario queue enable policy.
  - `python3 -m pytest tests/test_scenario_pipeline.py::test_run_scenario_runtime_pass_builds_context_hooks_and_runs_watcher tests/test_bot_scenario_pass.py::test_runtime_pass_builder_owned_by_scenario_pipeline -q`
  - Result: failed before `run_scenario_runtime_pass()` existed.
  - `python3 -m pytest tests/test_scenario_contract_boundary.py::test_zone_scenario_no_longer_exports_enqueue_wrapper -q`
  - Result: failed while `engine.observe.analysis.zone_scenario.maybe_enqueue_scenario()` still existed.
  - `python3 -m pytest tests/test_entry_pipeline_facade.py -q`
  - Result: failed before `engine.execute.execution.entry_pipeline` existed.
  - `python3 -m pytest tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_routes_precheck_block_through_entry_runner -q`
  - Result: failed before `build_scenario_fire_callback(...)` accepted `entry_stage_runner`.
  - `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_initial_entry_gates_run_through_entry_stage_runner -q`
  - Result: failed before executor early gates used `run_entry_gate_stages`.
  - `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_delegates_initial_gate_group_before_grade -q`
  - Result: failed before `_execute_signal_locked()` delegated the early gate group to `_run_initial_entry_gates(...)`.
  - `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_initial_entry_gates_use_typed_state_context -q`
  - Result: failed while the runner context was still a `dict`.
  - `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_blocks_when_initial_entry_gate_state_is_incomplete -q`
  - Result: failed with `round(None)` before incomplete initial gate state returned a blocked report.
  - `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_initial_gate_block_result_keeps_non_optional_defaults -q`
  - Result: failed while direct early-block results returned `gate_score=None` and `q_cutoff=None`.
  - `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_initial_gate_runner_uses_stage_builder -q`
  - Result: failed while `_run_initial_entry_gates(...)` still built the inline stage tuple directly.
  - `python3 -m pytest tests/test_entry_pipeline_facade.py::test_entry_pipeline_exports_initial_gate_state_contract -q`
  - Result: failed before `InitialEntryGateState` and `InitialEntryGateResult` were exported from `entry_pipeline.py`.
- GREEN:
  - `python3 -m pytest tests/test_scenario_contract_boundary.py -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_contract_boundary.py tests/test_scenario_queue.py tests/test_scenario_cohort.py tests/test_bot_scenario_pass.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_contract_boundary.py tests/test_scenario_fire.py tests/test_zone_scenario.py -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_contract_boundary.py tests/test_engine_profile.py::test_build_entry_decision_carries_decision_scalars -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_news_entry_gate_callback_owned_by_scenario_pipeline -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py::test_build_scenario_watcher_maps_extracts_marks_and_snapshots tests/test_scenario_pipeline.py::test_run_scenario_watcher_pass_wires_eval_and_logs_summary tests/test_bot_scenario_pass.py::test_watcher_runner_owned_by_scenario_pipeline -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_if_enabled_returns_none_when_execute_disabled tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_if_enabled_builds_when_execute_enabled tests/test_bot_scenario_pass.py::test_scenario_queue_enable_policy_owned_by_scenario_pipeline -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q`
  - Result: passed.
  - `python3 -m py_compile bot.py engine/decide/scenario/pipeline.py tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_contract_boundary.py::test_zone_scenario_no_longer_exports_enqueue_wrapper -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q`
  - Result: passed.
  - `python3 -m py_compile engine/observe/analysis/zone_scenario.py engine/decide/scenario/pipeline.py engine/decide/signal/engine_profile.py tests/test_scenario_contract_boundary.py`
  - Result: passed.
  - `rg -n "from engine\\.analysis\\.zone_scenario import .*maybe_enqueue_scenario|zone_scenario\\.maybe_enqueue_scenario|def maybe_enqueue_scenario|__all__ = .*maybe_enqueue_scenario" engine tests bot.py scripts -g '*.py'`
  - Result: only `engine/decide/scenario/pipeline.py:def maybe_enqueue_scenario` and the boundary test assertion remain.
  - `python3 scripts/aibrain_validate_state.py --fix-status`
  - Result: regenerated `STATUS.md` and passed.
  - `python3 scripts/aibrain_validate_state.py`
  - Result: passed with 32 items + meta + STATUS + derived-impact/evidence checks.
  - `python3 scripts/safety_invariant_check.py --json`
  - Result: `[]`.
  - `python3 scripts/prompt_drift_audit.py`
  - Result: `prompt drift audit: PASS`.
  - `python3 scripts/aibrain_manifest.py --verify`
  - Result: engine manifest OK.
  - `git diff --check -- bot.py engine/decide/scenario/pipeline.py tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py docs/superpowers/plans/2026-06-16-system-cleanup.md pipeline/results/session_20260616_system_architecture_refactor.md project_brain/state/STATUS.md project_brain/state/backlog/AB-0006.md project_brain/state/backlog/AB-0025.md project_brain/state/backlog/AB-0032.md project_brain/state/backlog/AB-0033.md project_brain/state/JOURNAL/2026-06-16_backlog_validator_reconcile.md`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py::test_run_scenario_runtime_pass_builds_context_hooks_and_runs_watcher tests/test_bot_scenario_pass.py::test_runtime_pass_builder_owned_by_scenario_pipeline -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q`
  - Result: passed.
  - `python3 -m py_compile bot.py engine/decide/scenario/pipeline.py tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_execute_signal_submission_owned_by_scenario_pipeline tests/test_bot_scenario_pass.py::test_fire_fn_thesis_veto_wired_before_execute tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_post_fill_bookkeeping_owned_by_scenario_pipeline -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_fire_callback_owned_by_scenario_pipeline tests/test_bot_scenario_pass.py::test_fire_fn_thesis_veto_wired_before_execute tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q`
  - Result: passed.
  - `python3 -m py_compile bot.py engine/decide/scenario/pipeline.py engine/decide/scenario/policy.py engine/decide/scenario/types.py engine/execute/execution/scenario_queue.py engine/execute/execution/scenario_fire.py engine/observe/analysis/zone_scenario.py engine/decide/signal/engine_profile.py tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_contract_boundary.py tests/test_engine_profile.py`
  - Result: passed.
  - `python3 scripts/safety_invariant_check.py --json`
  - Result: `[]`.
  - `python3 scripts/prompt_drift_audit.py`
  - Result: `PASS`.
  - `python3 scripts/aibrain_manifest.py --verify`
  - Result: engine manifest OK.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_fire_fn_thesis_veto_wired_before_execute tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q`
  - Result: passed.
  - `python3 -m pytest tests/test_entry_pipeline_facade.py -q`
  - Result: passed with 3 tests after accepted S3 test-clarity fix.
  - `python3 -m pytest tests/test_entry_pipeline_facade.py tests/test_executor.py tests/test_path_gate_coverage_pin.py -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_scenario_queue.py tests/test_bot_scenario_pass.py tests/test_fee_edge_gate.py tests/test_gate_policy.py tests/test_seq_quality.py tests/test_imp255_setup_quality_gate.py tests/test_imp357_low_vol_entry_gate.py tests/test_risk_engine.py tests/test_duplicate_position_guard.py tests/test_executor.py tests/test_path_gate_coverage_pin.py tests/test_entry_pipeline_facade.py -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_routes_precheck_block_through_entry_runner tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_runs_pipeline_in_order -q`
  - Result: passed.
  - `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py tests/test_entry_pipeline_facade.py -q`
  - Result: passed.
  - `python3 -m py_compile engine/decide/scenario/pipeline.py engine/execute/execution/entry_pipeline.py tests/test_scenario_pipeline.py tests/test_entry_pipeline_facade.py`
  - Result: passed.
  - `python3 -m pytest tests/test_executor_entry_pipeline.py -q`
  - Result: passed.
  - `python3 -m pytest tests/test_entry_pipeline_facade.py tests/test_executor_entry_pipeline.py tests/test_imp254_regime_side_gate.py::test_executor_wires_regime_side_before_grade tests/test_imp255_setup_quality_gate.py::test_executor_wires_setup_quality tests/test_path_gate_coverage_pin.py -q`
  - Result: passed.
  - `python3 -m pytest tests/test_executor.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_regime_engine_gate.py tests/test_reversal_entry_gate.py tests/test_support_resistance_gate.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py tests/test_path_gate_coverage_pin.py -q`
  - Result: passed.
  - `python3 -m py_compile engine/execute/execution/executor.py engine/execute/execution/entry_pipeline.py tests/test_executor_entry_pipeline.py`
  - Result: passed.
  - `python3 -m pytest tests/test_executor_entry_pipeline.py -q`
  - Result: passed after helper extraction and no-submit/q-cutoff test strengthening.
  - `python3 -m pytest tests/test_executor.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_regime_engine_gate.py tests/test_reversal_entry_gate.py tests/test_support_resistance_gate.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py tests/test_path_gate_coverage_pin.py -q`
  - Result: passed after updating source-level pins to the helper boundary.
  - `python3 -m pytest tests/test_executor_entry_pipeline.py -q`
  - Result: passed after typed-state and fail-closed hardening.
  - `python3 -m pytest tests/test_executor.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_regime_engine_gate.py tests/test_reversal_entry_gate.py tests/test_support_resistance_gate.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py tests/test_path_gate_coverage_pin.py -q`
  - Result: passed after typed-state hardening.
  - `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_initial_gate_runner_uses_stage_builder -q`
  - Result: passed.
  - `python3 -m pytest tests/test_executor_entry_pipeline.py -q`
  - Result: passed.
  - `python3 -m pytest tests/test_executor.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_regime_engine_gate.py tests/test_reversal_entry_gate.py tests/test_support_resistance_gate.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py tests/test_path_gate_coverage_pin.py -q`
  - Result: passed after updating source-level pins to the builder boundary.
  - `python3 -m pytest tests/test_entry_pipeline_facade.py::test_entry_pipeline_exports_initial_gate_state_contract -q`
  - Result: passed.
  - `python3 -m pytest tests/test_entry_pipeline_facade.py tests/test_executor_entry_pipeline.py -q`
  - Result: passed.
  - `python3 -m pytest tests/test_executor.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_regime_engine_gate.py tests/test_reversal_entry_gate.py tests/test_support_resistance_gate.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py tests/test_path_gate_coverage_pin.py -q`
  - Result: passed after support type ownership moved into `entry_pipeline.py`.

## Rollback

- Revert this session's changes to `engine/decide/scenario/`, `engine/execute/execution/scenario_queue.py`,
  `engine/execute/execution/scenario_fire.py`, `engine/observe/analysis/zone_scenario.py`,
  `engine/decide/signal/engine_profile.py`, `tests/test_engine_profile.py`,
  `tests/test_bot_scenario_pass.py`, `tests/test_scenario_pipeline.py`,
  `tests/test_scenario_contract_boundary.py`, `engine/execute/execution/entry_pipeline.py`,
  `tests/test_entry_pipeline_facade.py`, `engine/execute/execution/executor.py`,
  `tests/test_executor_entry_pipeline.py`, `tests/test_imp254_regime_side_gate.py`,
  `tests/test_imp255_setup_quality_gate.py`, and this result file.
- No `.env`, broker, risk, order, dashboard runtime, or live process rollback is needed because none was changed.
