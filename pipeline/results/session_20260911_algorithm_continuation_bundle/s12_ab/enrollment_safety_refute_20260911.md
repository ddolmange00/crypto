# S12 enrollment — bounded execution/safety REFUTE

2026-09-11. **Adopt the final enrollment change within this execution/safety scope.
No new accepted S0/S1 product finding was demonstrated.** This is a context-independent
Astra review, not model-independent validation. Cohort mathematics/PIT membership is
Euclid's scope; report/experiment round-trip changes are excluded. Wider regression
and integration disposition remain lead-owned.

The baseline path was verified to exist before comparison:
`../semantic_execution/full_engine_r2/source.zip`, SHA256
`28fa42129b2cedab1f00f3f376f6a66279ab6bbcff720d8006a1a006f4bdf77f`.
The review covers the five requested source files and their existing execution callers.

## Actual final validation

**Four TEMP integration scenarios pass**, followed by **82 selected pytest cases
passed, zero failures/errors/skips**. The final regression ran from a byte-frozen TEMP
copy of663 source/test/consumer files plus pyproject.toml: **664 copied files unchanged
during execution, working checkout drift0**. XML19.534s / wrapper20.984s. This is a
bounded selection, not a full-engine result; its counts overlap other agents' runs.

| Probe / suspected regression | Actual evidence | Disposition |
| --- | --- | --- |
| Separate measurement DB open failure interrupts approved maker or its STOP | A real maker route prepares/enrolls/claims/accepts while MODEL `open` raises OSError. Tape0.4 is credited and protected; restart does not retry birth or duplicate enrollment. | **reject** |
| Failed auxiliary birth makes kill discard accepted tape or release reserved capacity early | After partial0.4 and restart, kill requests cancel at+12s. Reservation stays partially consumed pending coverage. Delivered pre-cancel tape advances0.4→0.7; coverage+13 allows settlement at+14. Exactly two maker fees total0.013986, protection0.7, no taker fill. | **reject** |
| Expired partial cannot settle because its MODEL root never opened | An expired tape advances cumulative0.7 with coverage+125; +130 execution retains maker quantity/fees/protection, consumes residual reservation and intent, and creates no taker fallback. Repeat changes no economics. | **reject** |
| Enrollment post-COMMIT seal failure falsely fails approval or strands protection | Injected OSError only after enrollment exists, in the real visibility-seal method. Approval remains committed; delivery sees its enrollment with visible_at NULL. Claim and later existing seal recover; maker/partial/restart/expired settlement remain correct. | **reject** |
| Enrollment write failure commits half an approval | An actual override calls the real enrollment INSERT then raises OSError before approval transaction commit. Enrollment, reservation, approval, outbox, projection and economic fill counts are all0. READY intent remains; a valid retry creates exactly one enrollment and maker acceptance. | **reject** |
| Final cost-context guard publishes mismatched evidence or rejects a valid binding | Wrong context token and duplicate token each raise ApprovalConflict with all approval/enrollment counts0. A matching context prepares exactly once. | **reject** |

The three obligation scenarios retain exactly one original enrollment/spec through
restart and only one failed delivery attempt. Final TEMP SQL inspection independently
finds one active `stop_market` row per scenario, status NEW, price95, quantity0.7;
the economic ledger also records cumulative0.7 and total maker fee0.013986. The tests
use real effect/scenario/ownership/measurement stores and the actual application
pipeline; only market input fixtures and specifically documented faults are synthetic.
Seven fixed, completed MODEL fixtures select the maker branch. This is not historical
performance evidence, a denominator-mathematics assessment, or a collector deployment.

Final evidence (all written under the authorized filename prefix):

- [Four-scenario driver](enrollment_safety_refute_20260911_probe_final.py), [results](enrollment_safety_refute_20260911_final_probe.json), [log](enrollment_safety_refute_20260911_final_probe.log).
- [Cost-context and real STOP check](enrollment_safety_refute_20260911_context_stop_check.py), [results](enrollment_safety_refute_20260911_context_stop_check.json).
- [Regression driver](enrollment_safety_refute_20260911_regression_final.py), [exact command](enrollment_safety_refute_20260911_regression_final_started.json), [verification](enrollment_safety_refute_20260911_regression_final_verification.json), [JUnit](enrollment_safety_refute_20260911_regression_final_junit.xml), [log](enrollment_safety_refute_20260911_regression_final.log).

The82-case selection includes the complete passive lifecycle test file and focused
tests for auxiliary birth failure, real cost-resolver integration, declaration fences,
prepare transaction rollback, concurrent group/shared-cap admission, ownership fences,
prepare→claim kill, denial/release atomicity, expired orphan reaping and context.now
authority. Existing R2 accepted-maker/crash/corruption protections remain exercised.

## Implementation basis and limits

`EntryPreparationService.prepare` now creates the frozen spec before the durable
prepare call and passes it through the result. Spec-factory failure precedes approval
commit; missing legacy trigger context returns explicit None/warning and does not
rewrite existing obligations. `SqliteEffectStore.prepare` validates ENTRY identity,
side/quantity/time and the applicable approved cost-context token before publication;
its enrollment INSERT shares the existing approval/reservation write transaction.
Replay compares the original canonical spec, and refuses to reconstruct a missing
enrollment with a later book. The side store receives that already-frozen spec only
after durable preparation; its exception remains logged and fail-soft.

The shared visibility sealer now seals enrollments too, so its effect on unrelated
committed execution paths was explicitly fault-injected above. The new expected-reader
and `sample_cohort(expectations=...)` join affect cost input selection, while the
existing risk, claim, fill and accepted-obligation machinery still owns economics.
Modern/legacy sample validity, unavailable-versus-future membership and estimator
coverage are deliberately not certified by this safety review.

AST comparison against semantic R2 confirms these safety functions are unchanged:
effect-store `claim`, `accept_passive_order`, `record_execution_batch`,
`resume_entry_or_abandon`, `prepare_management`; application `_process_intent`,
`_drive_passive_entry`, `_accept_passive_entry`, `_cancel_working_passive`,
`_resume_passive_claim`, `_settle_terminal_passive`. All13 risk source files and
manage_execution.py, kill.py and ownership.py are byte-identical. This evidence plus
executed regressions supports the bounded non-regression conclusion; it is not a
proof that every possible failure has been eliminated.

[Final baseline-to-current delta](enrollment_safety_refute_20260911_final_delta.patch)
and [function/guard impact](enrollment_safety_refute_20260911_final_impact.json) preserve
the inspected source contract. No source or test files were edited by this reviewer;
only new authorized evidence files and TEMP copies/DBs were written. No operating DB,
network, bot, collector, dependency, environment setting or commit was changed.

## Version/evidence boundaries

The implementation changed while this review was underway, and each state is retained:

1. Initial comparison (`..._source_before.json`, `..._delta.patch`) predates the shared
   strict canonical spec codec and expanded legacy identity checks. It is orientation
   evidence, not the final source certification.
2. The first probe had one passing rollback scenario and three failed test assertions:
   it compared stored JSON directly with `spec.to_dict()` after the implementation
   switched to its tagged canonical envelope. Actual approvals reached CLAIMED/NEW;
   this was a stale review assertion, not a product defect. Original script/output/log
   and its stable663-file snapshot are preserved. `probe2` uses the actual shared
   decoder and all four scenarios pass.
3. The first frozen regression passed82, execution-source drift0, while the working
   effect_store.py gained the final approved-cost-context validation. This difference
   is preserved in `..._late_delta.patch`; that earlier run is not presented as testing
   the added guard.
4. **Final** four scenarios and82 regressions include that guard. Final probe663 files,
   final regression664 files (adds pytest configuration), and context/STOP663 files
   remain unchanged. The direct context-conflict check separately reaches its denial
   assertion. No unresolved production failure remains from this review's runs.

Final source SHA256:

| File under `00_auto_trade/src/auto_trade/` | SHA256 |
| --- | --- |
| `execute/passive_measurement.py` | `686d535b31108a07a8572aa94f1d26fb1dcefcdf01c65e2172e35bbfc4a95967` |
| `infra/effect_store.py` | `068824347daf10c175aba15d299ebef3f02b50854a79a39d529e9235d6b40e9e` |
| `infra/passive_measurement_store.py` | `37b79a49db0d21295a9451ac5096abe90406f764349f42ae647f361f3f4624c4` |
| `app/entry_service.py` | `9735fea9bac26b300ae8ca39726d974d7eb119c8f2200223f856ce270064342c` |
| `app/entry_execution.py` | `1a7f648ba4e425dcd5b28351aadcb9c3d2921b9cdcbba0fe5ed6c777e77680e2` |

Final regression source ZIP SHA256:
`09c2ee91c6b04762210caac7270cc2c90a4f1023eb3df6a35c2b08c5f7fabfb2`.
Final artifact identities and source comparison are in
`enrollment_safety_refute_20260911_artifact_index.json`.

**Uncertain / out of scope:** mathematical or PIT correctness of the completed cohort,
experiment/report round-trip semantics, historical maker economic superiority and
the eventual full-engine result. Those are not inferred from these safety passes.
