# Entry System Facade Plan

## Goal

Build the repo-native entry facade that absorbs the requested final shape:

`MarketContext -> signal_functions -> ScenarioGenerator -> EntryEngine -> EntryPlan`

without creating a parallel order path, without broker/risk imports in the new
facade, and without adding env toggles as the architecture.

## Current Evidence

- Existing REST scan still evaluates candidates directly in `bot.py`.
- Existing order path remains `Executor.execute_signal(...)`.
- Existing pre-order gate runner lives in `engine/execute/execution/entry_pipeline.py`.
- Existing signal engines already share the structural contract
  `evaluate(snapshot) -> Optional[TradeSignal]`.

## Tasks

1. [done] Add RED tests for the entry facade contract.
2. [done] Add `engine/execute/entry` pure modules:
   - `types.py`
   - `context.py`
   - `adapters.py`
   - `signal_registry.py`
   - `scenario_generator.py`
   - `entry_engine.py`
   - `entry_plan.py`
3. [done] Wire REST scan candidate evaluation through the facade while preserving
   existing `TradeSignal` candidates for downstream gates.
4. [done] Verify targeted tests, compile, diff cleanliness, and safety invariant check.

## Follow-Up

Full `tests/` is still red because multiple legacy tests assert default-OFF
behavior after the default-system absorption sweep. The next cleanup slice should
update those tests to assert default-system ON behavior and use explicit
`CRYPTO_...=0` only for rollback/diagnostic paths.

## Non-Goals

- No broker/risk/order submit changes.
- No mainnet/live execution changes.
- No `.env` file value edits in this slice.
- No new feature toggle for the entry facade.

## Rollback

Revert the `engine/execute/entry` package, the new tests, and the single `bot.py`
candidate-evaluation helper wiring.
