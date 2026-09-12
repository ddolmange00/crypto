# Passive integration — in-flight finding

**Superseded 2026-09-11T03:07:29Z:** lead corrected the transaction decision clock to `event.available_at if event.available_at is not None else event.observed_at`. `passive_full03` now passes all 60 tests, including both V6 cases. All 653 engine/test files are identical before/after that run. No unresolved finding remains from these tests. Original reproduction below is retained.

2026-09-11T03:04:35Z: `passive_integration02/verification.json` records 10 passed / 2 failed, 653 source/test files unchanged during run. This is source under parallel development, not the previously sealed 7740 engine baseline.

Accepted reproduced V6: `test_declaration_write_after_fallback_precheck_blocks_same_client_taker_fill[new|partial]` invokes actual `write_candidate` after the fallback precheck, inside the `record_execution` override immediately before `super()`. Same passive client ID; changed blueprint version; original candidate/intent bytes unchanged. Both cases return `report.filled == 1` instead of refusing new exposure.

Source evidence: `infra/effect_store.py::_assert_entry_setup_not_terminal` passes `decision_as_of=event.available_at` (around line9381). `_entry_setup_terminal_reason` invokes the new declaration helper only when `decision_as_of is not None`. The fallback event can have `available_at=None`, so this guard becomes absent. Inspect actual event time and use the genuine available/economic clock fallback as appropriate; do not exempt taker events merely because passive acceptance exists.

The test worker owns tests only and has not changed source. This finding needs the lead source correction, then the same V6 tests rerun.

Earlier `passive_first` captured actual missing consumer behavior before lead wiring: eight missing cancel cutoffs, two incorrect acceptance successes, one wrong taker fill; the twelfth failure was a stale test book timestamp, corrected to the existing 3-book helper contract. `passive_corrected_baseline` is misleadingly named: wiring landed between runs; two accept cases passed, eight failures were the test's wrong action-column location (fixed to JOIN effect_outbox), two V6 cases filled. Do not count SQL/fixture failures as product bugs. All artifacts retain original outputs.
