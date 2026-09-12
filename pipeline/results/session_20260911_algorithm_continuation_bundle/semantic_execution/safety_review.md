# Execution / safety REFUTE — semantic ENTRY withdrawal

2026-09-11. Read-only implementation review against the sealed S11 source ZIP
`../s11_witness/full_engine/source.zip` (SHA256
`1a7d05e47132fdf76ccacc2c59b0a859e51fb317fe15696fec520f8d02195687`).
Same Astra family, context-independent review; not model-independent. Bounded review
completed against the pre-fix frozen implementation. **Two accepted S1 findings;
no observed S0. Neither finding is fixed or closed by this report.** Lead accepted
both findings and stopped the wider regression before implementation correction.

## Immediate accepted finding S1-1

**A crash after durable passive acceptance but before the NEW lifecycle event allows
declaration withdrawal to release the reservation and consume the intent before
reconciling accepted maker tape.**

Actual TEMP-DB counterexample, executed with current production stores and pipeline:

1. A real maker route reaches `accept_passive_order` and commits its working row.
2. An injected process-failure exception prevents only the subsequent NEW event.
   Projection remains PREPARED, effect CLAIMED, passive acceptance exists.
3. Same-geometry blueprint version change at `NOW+12s` creates a genuine withdrawal.
4. Collector boundary `advance_passive_order` records cumulative maker fill 0.3 at
   `NOW+18s`, coverage `NOW+19s`; no cancel has been requested.
5. Close stores and rebuild at `NOW+20s`, without reseeding intent.
6. `_process_intent` (`app/entry_execution.py:778–807`) handles declaration refusal
   before its LIMIT recovery dispatch (`:846–856`). Its PREPARED/zero-projection test
   does not distinguish a durable accepted passive order from an unaccepted taker.
   `resume_entry_or_abandon` (`infra/effect_store.py:4944`, relevant query/check
   `:4998–5060`) sees only projection/outbox/reservation and releases the reservation.

Observed result: **DENIED effect; RELEASED reservation; READY intent count 0;
recorded fill/protection/fees all 0; passive working true; raw tape fill 0.3;
cancel_requested_at NULL.** No exception is reported by the resumed tick. An otherwise
identical negative control without withdrawal records/protects 0.3 and charges
maker fee 0.005994, retaining a partially-consumed reservation.

Evidence: [executable probe](safety_review_probe.py),
[exact output](safety_review_probe.json). Current source/test 653 files unchanged
over execution. Every instantiated store path is under the recorded OS TEMP root;
no operational DB was opened by the probe. Operational metadata was sampled only:
11 artifacts changed while pre-existing runtime processes continued, so operational
mtime invariance is **not claimed**. No runtime was started/stopped or restored.

Classification: **accepted, S1** — actual paper maker accounting/protection and
reservation lifecycle violation. Not an observed live-order leak or S0. The generic
PREPARED abandonment ordering predates this delta, but the newly added declaration
refusal makes an ordinary rescan trigger this violation of the adopted contract.

Required correction: distinguish already accepted passive obligations before the
generic zero-exposure abandon path. Recover their deterministic NEW event, reconcile
tape, protect any fill, and request cancellation at current knowledge time before
settlement. Keep pre-accept/taker withdrawal refusal intact. Add a restart test at this
exact accept→NEW seam; the existing claim-before-accept and NEW/PARTIAL restart tests
do not exercise it.

## Accepted finding S1-2 — malformed withdrawal blocks accepted maker facts

Lead supplied this hypothesis; the reviewer independently reproduced its implementation
behavior with actual stores, without changing production source or tests.

`_process_intent` unconditionally calls `_intent_refusal` at
`app/entry_execution.py:778`. The newly added declaration read at `:2315` reaches
`entry_declaration_denial` → `_entry_declaration_record`
(`infra/scenario_store.py:1014`, `:1044`). A malformed persisted record raises before
`_drive_passive_entry` can reconcile tape (`app/entry_execution.py:2080`) or arm
partial protection (`:2100`). Per-intent error isolation then skips the entire intent.

The only corruption used was changing `original_candidate_sha256` to 64 zeroes in a
TEMP database after dropping that TEMP table's immutability triggers. This models
persisted corruption; it does **not** establish that ordinary API writes can create
the malformed row. No live DB, source or test was modified.

| Actual TEMP case | Tape cumulative fill | Recorded / protected after tick | Cancel request |
| --- | ---: | ---: | --- |
| Valid withdrawal, previous partial 0.4 | 0.7 | 0.7 / 0.7 | NOW+20s |
| Corrupt withdrawal, accepted NEW | 0.3 | 0 / 0 | None |
| Corrupt withdrawal, previous partial 0.4 | 0.7 | 0.4 / 0.4 | None |

Both corrupt cases report exactly `ValueError: entry declaration
original_candidate_sha256 mismatch`; working orders and READY intents remain.
The new 0.3 maker delta, its fee and corresponding protection never reach the
economic store. Existing partial protection remains intact but undercovers the new
accepted tape quantity. This is an accepted **S1 fault-handling regression**, not an
unconditional vulnerability reachable through normal immutable writes.

Evidence: [corruption probe](safety_review_corrupt_probe.py),
[counterexamples and control](safety_review_corrupt_probe.json),
[executed source archive](safety_review_corrupt_source.zip), and its
`safety_review_corrupt_source_before.json` / `..._after.json`: **653 files identical**.

## Minimal correction recommendation

The lead's proposed correction is appropriate, with these bounded details:

1. Dispatch a durable **accepted passive obligation** before the generic new-entry
   `_intent_refusal` / PREPARED abandon branch. PREPARED+accepted row must use the
   existing `_resume_passive_claim` to restore deterministic NEW; NEW/PARTIAL and
   terminal passive rows use the existing drive/settlement path. The acceptance row,
   not LIMIT preference or projection fill=0 alone, proves the obligation. Preserve
   existing outbox/fence/projection integrity checks and pre-accept/taker denial.
2. Reconcile accepted tape and establish required protection before evaluating
   whether unfilled exposure remains permitted. Existing maker-only exception in
   `record_execution_batch` stays narrow; taker fallback under the same client ID
   remains new exposure and must pass the strict declaration guard.
3. A dedicated `EntryDeclarationInvalid(ValueError)` is preferable to catching broad
   `ValueError` or `Exception`. Wrap known declaration record/schema validation
   failures at the declaration parser boundary. Do not convert database I/O, lock,
   ownership, unrelated lifecycle errors, or arbitrary programming errors into
   permission. The helper stays strict for prepare/claim/accept/fill and pure reads.
4. Only the accepted-obligation application path converts that typed failure into an
   explicit refusal/cancellation reason, with a retained diagnostic. Add this reason
   to the current-knowledge-clock cancel path; keep the first cutoff immutable and
   retain reservations until the existing tape coverage/CAS settlement permits release.
   Preserve the corrupt evidence rather than rewriting it or silently allowing entry.
5. Include terminal/expired passive settlement: malformed declaration must deny the
   same-client taker fallback while still allowing protection and residual settlement.
   Catching only `row.working` would leave an expired partial stuck on every fallback
   attempt. This is the same permission-versus-existing-obligation boundary, not a new
   order path. ADD, management policies, risk caps, kill/authority guards are unchanged.

Required regressions for the test owner, using the exact probe seams:

- **Accept→NEW crash + declaration withdrawal + restart:** make actual passive accept
  durable, fail only NEW recording, create a valid rescan withdrawal, commit pre-cancel
  maker tape 0.3, close/rebuild without reseeding, then execute. Assert deterministic NEW
  recovery, 0.3 fill/protection and maker fee, current cancel latch, live reservation
  until coverage reaches cutoff, then residual settlement and idempotent restart.
  Test no-tape first as well if parameterization is inexpensive; an accepted unfilled
  order still needs a real cancel request before reservation release.
- **Accepted NEW/PARTIAL + malformed withdrawal + fresh tape:** valid real withdrawal,
  then TEMP-only corruption of its original payload hash; NEW tape 0.3 and PARTIAL
  0.4→0.7. Assert newly accepted quantity/fee/protection are processed before explicit
  invalid-declaration cancellation, no taker fill, unchanged original candidate/intent,
  reservation retained until coverage, and no silent success or erased corruption.
  Retain the valid-record control. A terminal/expired case should verify fallback
  denial does not prevent settlement of the already protected position.

## Other refutations and boundaries

| Suspected failure | Disposition and actual evidence |
| --- | --- |
| A past decision clock hides a committed withdrawal | **rejected in inspected execution boundaries**: guard reads existence before clock classification; prepare uses approved_at, claim uses context.now, accept uses accepted_at, fill uses available_at or observed_at. Fresh write fences serialize the checks with commits. The clock probe actually returns `entry_declaration_clock_stale` at NOW+10 for a withdrawal recorded at NOW+12. |
| Unsealed withdrawal permits entry or backdates cancellation | **rejected**: injected seal failure leaves source committed; existing accepted NEW requests cancellation at refreshed NOW+20 despite decision NOW+10. Reservation remains RESERVED. Later maker fill at NOW+18 is credited/protected; coverage through NOW+21 permits settlement at NOW+22. The same test passes for sealed future-clock denial. Both cases preserve first request time and maker fee 0.005994. |
| A maker acceptance exempts same-client taker fallback, or available_at=None skips the check | **rejected on current source**: maker bypass is explicitly `passive exists AND liquidity_role == maker`; None uses observed_at. Actual fallback race tests reached the fill transaction for both NEW and PARTIAL and recorded no taker fill. The worker's earlier V6 finding is already fixed in this reviewed source. |
| App precheck is the only protection against a concurrent rescan | **rejected in exercised paths**: selected tests inserted real rescan writes before prepare/claim/taker-fill and between claim/passive-accept; store checks execute inside BEGIN IMMEDIATE. Watch arbitration-time declaration change loses the intent CAS instead of publishing old permission. Bootstrap supplies the same main_db and exchange clock to both stores (`app/bootstrap.py:963`, `:974`). |
| Pre-intent APPROACHING/ARMED keeps emitting withdrawn intents forever | **rejected**: two parameterized watch tests retire the leg with RISK_DENIED, emit no intent, repeat with no new event, and permit a new episode. Arbitration-time race test also converges on next watch tick. WAITING transition is present in source; no separate WAITING regression is claimed. |
| Withdrawal removes protection / changes ADD or risk policy by design | **rejected as a delta claim**: guards check OrderAction.ENTRY, the watcher skips ADD before its new branch, and all 13 risk source files plus manage_execution.py, execute/models.py, entry/models.py and entry/idempotency.py are byte-identical to sealed S11. Accepted S1-1/S1-2 are ordering/error-path violations, not intentional protection-policy changes. |

Clock evidence: [executable probe](safety_review_clock_probe.py),
[two passing scenarios](safety_review_clock_probe.json), source653 unchanged. The
seal-error traceback is the deliberately injected failure, not a failed assertion.
Core ScenarioStore codec, temporal persistence, migration and original/proposed
declaration ordering remain the sibling quant reviewer's scope; this review did not
duplicate that audit or infer its conclusions.

## Executed validation and frozen identity

The bounded run executed eight selected test functions, **21 cases passed, 0 skipped,
0 failures/errors**, in 10.521s XML / 13s wrapper. Evidence:
[verification](safety_review_selected/verification.json),
[exact command and TEMP path](safety_review_selected/started.json),
[JUnit](safety_review_selected/junit.xml), [log](safety_review_selected/pytest.log).
**663 source/test/consumer files were identical before and after.** The selected
source ZIP SHA256 is
`f266d64d5a2586e8987c37cbefccdb751c39a8d34fb9d04dc29704787254a73b`.
Counts overlap the lead/worker suites and must not be added to them. Those green
cases do not cover the two new accepted counterexamples and are not approval of
the implementation or a replacement for the stopped full regression.

Relevant frozen implementation hashes:

- `app/entry_execution.py`: `e2bf9402e68a8b43a80234554eaf94fee6e8d9f1a38951ce9f48c0ea3db18986`
- `infra/effect_store.py`: `2025066b970a9a71d92423aaa6fc14870522655658f395fb3ca57d912d3c719c`
- `infra/scenario_store.py`: `a4b4945dab4371ed67b8172a7467634add4c700ac38bd0f4a3dc618b896377a0`

[Normalized exact delta](safety_review_delta_normalized.patch) and
[AST/function impact plus unchanged boundaries](safety_review_impact.json) preserve
comparison evidence. The original `safety_review_delta.patch` retains CRLF formatting;
use the normalized patch for review. Actual fixes require new hashes, rerunning the
two counterexamples as regressions, targeted boundary tests and lead-owned wider
integration verification. This reviewer made no production/test changes, started no
runtime/collector/network process, installed nothing, committed nothing and spawned
no agents. All written files are this `safety_review*` evidence family.

## R2 closure — 2026-09-11

**Both accepted S1 findings above are fixed and closed on the independently rechecked
R2 source.** The historical counterexamples remain valid for R1; this appendix
supersedes their open status only for the hashes in the
[R2 review report](safety_review_r2_report.md).

The original accept→NEW crash/withdrawal/restart and corrupt NEW/PARTIAL probes now
record and protect accepted maker quantity before explicit cancellation. Additional
normal/corrupt expired-partial probes settle maker0.7 with its fee and protection,
without taker fallback or stranded residual reservation. Four corrupt fresh-exposure
seams still reject, and the direct generic abandon call refuses accepted PREPARED
obligations. Fourteen distinct probe scenarios were verified; one review fixture's
incorrect absent-projection expectation was corrected in a separately preserved
single-case recheck. Production source/tests were not edited by this reviewer.

The independent kill/fencing/fresh-exposure selection passed23 cases, and all663
tracked files stayed identical through probe and test runs. No new accepted S0/S1 was
found in this bounded re-review. Lead owns the wider engine regression. Original
report bytes before this appendix are preserved in
[safety_review_r2_original_report.md](safety_review_r2_original_report.md).
