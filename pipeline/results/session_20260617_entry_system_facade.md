# 2026-06-17 10:02 KST — Entry System Facade

## Goal

Build a repo-native entry facade for:

`MarketContext -> signal_functions -> ScenarioGenerator -> EntryEngine -> EntryPlan`

without adding a parallel order path, without touching broker/risk/order submit,
and without using env toggles as the architecture.

## Inspected

- `project_brain/CHARTER.md`
- `project_brain/MISSION.md`
- `project_brain/AUTHORITY.md`
- `project_brain/state/STATUS.md`
- `project_brain/engine/LOOP.md`
- `project_brain/engine/POLICY.md`
- `project_brain/engine/APPROVAL.md`
- `pipeline/SESSION_EXECUTION_FLOW.md`
- `pipeline/improvements/PHASE_STATUS.md`
- `engine/execute/execution/entry_pipeline.py`
- `engine/execute/execution/executor.py`
- `engine/decide/scenario/pipeline.py`
- `engine/decide/signal/base.py`
- `engine/decide/signal/trend_pullback.py`
- `engine/infra/ops/crypto_optional_engines.py`
- `engine/infra/ops/crypto_engine_taxonomy.py`
- `bot.py`

## Applied Now

- Added pure `engine/execute/entry` facade modules:
  - `types.py`
  - `context.py`
  - `adapters.py`
  - `signal_registry.py`
  - `scenario_generator.py`
  - `entry_engine.py`
  - `entry_plan.py`
- Added TDD coverage in `tests/test_entry_system_facade.py`.
- Added `bot._evaluate_entry_facade_candidates(...)` and routed REST scan candidate
  evaluation through `MarketContext -> signal_functions -> ScenarioGenerator`.
- Preserved downstream compatibility by returning the original `TradeSignal`
  objects to existing MTF, shadow, gate, scenario enqueue, and executor paths.
- Added execution plan note:
  `docs/superpowers/plans/2026-06-17-entry-system-facade.md`.

## Safety Boundary

- No broker adapter changes.
- No risk engine changes.
- No order submit changes.
- No `.env` edits.
- `engine/execute/entry` modules are data-only and do not import broker/risk submit.

## Verification

Passed:

- `python3 scripts/aibrain_validate_state.py`
- `python3 scripts/aibrain_manifest.py --verify`
- `python3 scripts/task_packet.py --goal "Build a repo-native entry facade that routes market context through signal functions, scenario generation, entry decision, and plan building without touching broker/risk/order submit" --paths bot.py engine/execute/entry engine/decide/signal/base.py engine/decide/signal/trend_pullback.py engine/execute/execution/entry_pipeline.py engine/infra/ops/crypto_optional_engines.py tests/test_entry_system_facade.py`
- RED reproduced:
  `python3 -m pytest tests/test_entry_system_facade.py -q`
  failed with `ModuleNotFoundError: No module named 'engine.execute.entry'`.
- GREEN:
  `python3 -m pytest tests/test_entry_system_facade.py -q`
  passed 9 tests.
- Related entry/executor regression:
  `python3 -m pytest tests/test_entry_system_facade.py tests/test_b1_b2_b3_runtime_registration.py tests/test_entry_pipeline_facade.py tests/test_executor_entry_pipeline.py -q`
  passed 35 tests.
- Scenario/path coverage:
  `python3 -m pytest tests/test_path_gate_coverage_pin.py tests/test_scenario_pipeline.py tests/test_scenario_contract_boundary.py tests/test_bot_scenario_pass.py tests/test_engine_profile.py -q`
  passed 88 tests.
- Compile:
  `python3 -m py_compile bot.py engine/execute/entry/__init__.py engine/execute/entry/types.py engine/execute/entry/context.py engine/execute/entry/adapters.py engine/execute/entry/signal_registry.py engine/execute/entry/scenario_generator.py engine/execute/entry/entry_engine.py engine/execute/entry/entry_plan.py tests/test_entry_system_facade.py`
- Safety:
  `python3 scripts/safety_invariant_check.py --paths bot.py engine/execute/entry tests/test_entry_system_facade.py`
  passed.
- Diff cleanliness:
  `git diff --check -- bot.py engine/execute/entry tests/test_entry_system_facade.py docs/superpowers/plans/2026-06-17-entry-system-facade.md`
  passed.
- Import:
  `python3 -c 'import bot; import engine.execute.entry; from engine.execute.entry.entry_engine import EntryEngine; print("import-ok")'`
  printed `import-ok`.

Full suite status:

- `python3 -m pytest tests/ -q` failed.
- Failure class: stale default-OFF/legacy expectation tests after the default-system
  absorption sweep. Failing files include default-mode assertions for breakdown
  orderly gate, confluence boost, exit-vol gates, dynamic slippage, drawdown
  damper, reverse exit, persona router, AI native, time-force-close, partial exit,
  session dynamic, style promotion, vol-of-vol, and vol-target sizing.
- No failure originated from `tests/test_entry_system_facade.py`.

## Deferred

- Update stale default-OFF tests so default-system behavior is asserted as ON,
  and rollback/diagnostic behavior is tested with explicit `CRYPTO_...=0`.
- Move more entry decision ownership out of `bot.py` into the facade:
  `ScenarioGenerator -> EntryEngine -> EntryPlanBuilder` should become the common
  path before scenario enqueue and later executor handoff.
- Rename or wrap `crypto_optional_engines` semantics so runtime engines are
  treated as registered entry plugins, not as an env-driven optional trading
  method.

## Rollback

Revert `engine/execute/entry`, `tests/test_entry_system_facade.py`, the
`bot._evaluate_entry_facade_candidates(...)` helper/call site, and the plan/result
docs. This restores direct `engine.evaluate(snapshot)` candidate evaluation.
