---
type: session_result
status: blocked
date: 2026-07-17
component: 03_strategy, 05_entry
historical_task_in_git: 2026-07-17_R1b2_dead_evaluators.md
tags: [flow_v3, stage2, slice8, R1b2, evaluators, 0-A]
---

# Stage 2 slice 8 — R1b-2 evaluator 0-A stop

## Result

- Preserved and continued from the existing uncommitted PARTIAL tree.
- Promoted 0/5 strategies. All five remain `DISABLED_MAINTENANCE` because their
  evaluator semantics cannot be represented under the brief's closed-bar,
  evaluator-only, and no-blueprint-change boundaries.
- Did not add guessed trigger or invalidation evaluators.
- Corrected the B/S disabled reasons after TDD showed that their exact anchor/edge
  is present; the actual blocker is the M15 source event versus H1 `TriggerSpec`
  conflict and the absence of a post-scenario event boundary.

## 0-A evidence

- Common: `entry/watcher.py:104-142` expires at the inclusive deadline before
  evaluator dispatch; `entry/trigger.py:32` gives trigger evaluators only
  `(LegSpec, Side, SymbolSnapshot)`.
- B/S: both source detectors and manifests require M15, while
  `scenario/geometry_primitives/single_leg.py:62-68` emits `900s`, `1h`, and no
  `not_before`.
- L1: `blueprint.py:143-148` intentionally requests a current-mark window, while
  the brief requires closed-bar confirmation.
- L3: `blueprint.py:60-64` projects the next index, but its emitted trigger at
  `:120-130` carries no source time or expected bar index.
- L2: the trigger is a current-mark window and the watcher has no `LevelBook` or
  canonical `NakedPocFact` state with which to revalidate the untouched lifecycle.

## TDD and review

- RED: updated B/S composition expectations failed with `assert False` against
  the old manifest reasons.
- GREEN: focused composition plus L1 blocker tests completed 9/9.
- Read-only roles: one primary-source strategy audit and one watcher/evaluator
  contract audit independently returned 0/5 promotable under the task boundary.

## Changed in this continuation

- `00_auto_trade/src/auto_trade/weapons/B_breakout_day/manifest.py`
- `00_auto_trade/src/auto_trade/weapons/S_sweep_reversal_swing/manifest.py`
- `tests/auto_trade/app/test_composition.py`
- This session result.

Other existing PARTIAL changes in the tree were preserved and not reverted.

## Verification

- `PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q` — EXIT 0;
  emitted the known urllib3 LibreSSL warning.
- `PYTHONPYCACHEPREFIX=/tmp/crypto-pycache python3 -m compileall -q 00_auto_trade/src/auto_trade`
  — EXIT 0, no output.
- `python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra`
  — EXIT 0, `safety invariant check: PASS`.
- `git diff --check -- 00_auto_trade tests/auto_trade` — EXIT 0.

## Phase impact and unblock contract

- `01_flow_V3/PLAN.md` R1 remains PARTIAL; no Phase completion update.
- B/S need an authoritative trigger timeframe plus a post-source `not_before`
  boundary; L3 needs an observable expected retest time/index and a deadline that
  permits that close; L1/L2 need an explicit product decision between a live-mark
  window and the brief's closed-bar-only rule; L2 additionally needs canonical
  NPOC lifecycle input at the watcher.
- These changes require widening the brief beyond evaluator-only work.

No git commit, runtime, collector, network, mainnet, env, risk, execute, or infra
change was made.
