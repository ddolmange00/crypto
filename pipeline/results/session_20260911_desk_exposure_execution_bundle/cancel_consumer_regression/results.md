# Cancel consumer fixture regression handoff — 2026-09-13 KST

Completed test-only repair: **209 distinct cases pass across the three owned files** (entry 113 + passive consumers 96, sequential separate invocations). This is bounded regression evidence, not a production correctness or independent review clearance.

## Ownership and preserved evidence

Only these test files were edited:

- `tests/auto_trade/app/test_entry_execution.py`
- `tests/auto_trade/app/test_passive_entry_lifecycle.py`
- `tests/auto_trade/app/test_passive_conflict_resolution.py`

No production source, scripts, PHASE/CHECKLIST/central plan changes by this role. No additional replay, runtime, public GET, scheduled job, LLM, browser, dependency, or subagent was started. Pytest used one process at a time; databases stayed in `.tmp/dx-cash-audit/cancel-*` fixtures.

`before.zip`/`before.json` preserve the tests **after the lead's original `_build` clock fix and before this role's edits**. `passive-first.txt` and `entry-first.txt` preserve the original failures encountered here. The lead's separate `../verification/cancel_consumer_clock_probe.txt`, including its post-evidence cleanup exception, remains unchanged. `changes.patch`, `after.zip`, and `after.json` identify the exact owned changes and final hashes; the patch is relative to this role's snapshot, not the repository's large dirty baseline.

## Accepted fixture defects and exact repairs

| Classification | Actual file:line after repair | Evidence and correction |
|---|---|---|
| Accepted: hardcoded full/remaining quantity | `tests/auto_trade/app/test_passive_entry_lifecycle.py:575`, `:645`, `:817`, `:899` | First residual assertion got 84.96 vs old 85.0304; full tape injected 15 above approved 14.56. Capture public `read_projection(...).requested_quantity` immediately after acceptance. Retain the 0.4-unit partial; use `1 - 0.4 / approved_quantity`, full quantity, taker residual `approved_quantity - maker_qty`, and weighted average denominator `approved_quantity`. Full protection test additionally checks cumulative and protected quantity against that original approval. |
| Accepted: recovery proofs assumed 15 | `tests/auto_trade/app/test_passive_conflict_resolution.py:575`, `:639`, `:692`, `:753`, `:820`, `:886`, `:989` | Full-recovery proofs now use the original approved quantity, including crash/retry and reservation expiry paths. The existing-partial recovery supplies exactly `approved_quantity - 0.4` additional tape volume. Original full-fill, protection, reservation consumption, conflict, kill, supersession and retry assertions remain. |
| Accepted: store test doubles dropped clock options | `tests/auto_trade/app/test_entry_execution.py:175`, `:189`, `:203`, `:217`, `:245`; `tests/auto_trade/app/test_passive_entry_lifecycle.py:645`, `:1203`, `:1231`, `:1259`, `:1360` | Five subclasses in each file rejected the lead's injected `knowledge_clock` before reaching the intended fault. Constructors now forward `**kwargs` to the real store; the kill-race `clear_after_trip` option and fault injection bodies remain. Race-local scenario writers receive the intentional virtual receipt time of their fixture mutation. |
| Accepted: separate source producer retained wall clock | `tests/auto_trade/app/test_entry_execution.py:1362` | The duplicate-symbol fixture produced two risk denials instead of one fill and one duplicate-position denial. Its effect/scenario stores and pipeline now use NOW. The exact `symbol_position_exists` telemetry assertion remains and passes. |
| Accepted: chronological fixture used fixed NOW for later writes | `tests/auto_trade/app/test_entry_execution.py:510`, `:3832` | Original exception: `entry evidence recorded clock precedes source leg event`. `_build` accepts an optional virtual `knowledge_clock`, shared by scenario, effect and pipeline; explicit effect-store clock overrides retain precedence. The chronological test passes its existing moving clock instead of changing only the pipeline after construction. All 77 assertions, including old-cutoff rejection, reopen parity, observer economic immutability, partial/full fee/protection and retry equality, remain. |

The default clock correction itself was lead-authored before this role's baseline. This role added forwarding, the moving-clock option and the separate producer corrections.

## Rejected alternatives / preserved intent

- Rejected forcing every passive approval back to 15 or replacing 15 with a new 14.56 constant. These lifecycle tests do not own risk sizing; their oracle is conservation against the original public approved quantity.
- Rejected changing risk/cost production policy, tolerances, skip/xfail markers, or accepting earlier incidental risk denials as successful cancel/race tests.
- Entry price-book geometry and the fixed drift expectations in `test_entry_execution.py:862`, `:889`, `:941` are unchanged and pass. Time/price literals such as 15 seconds and 99.15 are untouched.
- AST comparison confirms unchanged test-function names and no decreased assertion count in any edited test. The full-protection case gains two assertions. Counts are supplementary evidence; the fixture/data-flow changes were also read directly.

## Executed verification

Common command prefix: `python -m pytest -o addopts='' -q --tb=short -p no:cacheprovider`; environment `PYTHONDONTWRITEBYTECODE=1`. No pytest worker pool or extra background run.

| Receipt | Files / basetemp suffix | Actual output |
|---|---|---|
| `passive-first.txt` | lifecycle + conflict; `cancel-consumers-first` | **13 failed, 83 passed in 33.17s** |
| `passive-after.txt` | lifecycle + conflict; `cancel-consumers-after` | **96 passed in 16.05s** |
| `entry-first.txt` | entry; `cancel-entry-first` | **15 failed, 98 passed in 34.57s** |
| `entry-after.txt` | entry; `cancel-entry-after` | **113 passed in 30.76s** |
| `passive-final.txt` | lifecycle + conflict after shared fixture edit; `cancel-consumers-final` | **96 passed in 16.21s** |

Paths for the two passive commands are `tests/auto_trade/app/test_passive_entry_lifecycle.py tests/auto_trade/app/test_passive_conflict_resolution.py`; entry path is `tests/auto_trade/app/test_entry_execution.py`. Every `--basetemp` is under `.tmp/dx-cash-audit/`. Successful pytest exit codes were 0; failing first receipts reported 1. `git diff --check -- <three owned test paths>` passed, with only pre-existing/mixed-line-ending conversion notices. Final files match `after.zip` and `after.json`.

## Source findings and limits

No new production defect was established by these failures. The physical receipt checks correctly exposed invalid historical fixtures; the corrected tests reached their intended fault/cancel/protection paths.

The start/end manifest confirms unchanged app entry, effect store, scenario store and risk engine hashes. `trade_campaign_ledger.py` changed externally during this role's overall interval (last write 2026-09-12 15:23:56 UTC, before the repaired entry and final passive receipts). This role did not edit it. Therefore the original failures and final passes are not claimed to be one frozen production-source experiment. Final captured hashes remained stable at handoff; no whole-repository clearance is implied. Author verification is context-local, not model-independent review.

S12/S16 read-only handoff remains in `../s12/results.md` and `../s16_control/results.md`; this repair did not restart or inspect the original replay database. Lead's subsequent OI window repair (16 closed-price buckets, exact source alignment/uniqueness/continuity, delayed-release and missing-middle probes, reported 53 + 3 passes) is lead-provided evidence here, not rerun by this role. The exact cause of the original runtime ValueError remains **unconfirmed**, and no public GET/ops restart was performed.
