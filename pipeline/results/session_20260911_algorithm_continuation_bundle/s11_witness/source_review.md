# S11 source-time REFUTE review — 2026-09-11

Status: scoped source review complete; two executable contract counterexamples reproduced (S1 boundary gap / S2 codec integrity). **R1 remained reproducible on the final probe; R2 was fixed concurrently by lead and independently rechecked below.** No source fixes made by this reviewer. Read-only reviewer, inherited Astra model family (context-independent, **not model-independent**). No Sol/Terra invocation. Skills reused: safe-probe and root-cause-trace.

Scope: lead-owned `observe/models.py`, `observe/sources/binance_ws.py`, `observe/cascade.py`, `observe/conditions.py`, `observe/builder.py`, `app/scan.py`, `app/bootstrap.py`; before-images in `lead_before/`. Necessary capture/geometry consumer reads only. Store implementation audit is delegated elsewhere; only the `latest(..., as_of=...)`, `knowledge_clock`, `condition_witnesses_json` API shape was checked here. No source/test edits, live DB, sockets, collector start, runtime assembly, or installation.

## Accepted hypotheses

### R1 — S1 boundary gap: raw-less typed fact can carry future coverage/receipt and activate the current frame

- `observe/models.py:298-311` checks awareness but not coverage ordering or future receipt of `LiquidationCascadeFact` when `observation=None`.
- `observe/conditions.py:735-739` checks only `available_at` and raw `observation.as_of`; `observe/models.py:1188-1196` repeats those same two checks at `SymbolSnapshot`.
- Executable counterexample: `source_review_probe.py`, result `rawless_future_metadata`: capture `12:05:30Z`, fact availability `12:05:30Z`, last receipt `12:05:31Z`, coverage end `12:06:30Z`, no raw observation. `classify_market_conditions` and `build_symbol_snapshot` both accept it, activate `LIQUIDATION_CASCADE`, and expose the future times in serializable witness JSON.
- Root: the new temporal guard covers the new nested raw model, but the backwards-compatible standalone fact path remains outside it. Recommended: bound **all** fact evidence times against capture independently of raw-observation presence; validate fact coverage ordering; preserve ordinary unwired/absent metadata.
- Operational limit: current live `capture.py:447-506` obtains facts from `classify_liquidation_cascade`; non-empty producer metadata travels with a validated raw observation. No currently wired production future-data leak was demonstrated. The old classifier already allowed standalone synthetic facts; the new persisted typed contract should not claim complete source-time enforcement until this boundary is closed. This is not an accepted production S0.

### R2 — accepted S2 codec integrity; subsequently resolved on lead's new revision

- `observe/models.py:193-244` does not require a boolean `connected`; `models.py:289-319` does not require boolean `usable`/`active`; `models.py:345-351` accepts `version=True` because `True == 1`.
- Executable counterexample `malformed_boolean_codec`: start from a valid `NO_EVENT` witness, mutate JSON to `version=true`, `active="false"`, `usable="false"`, `observation.connected="false"`, and a valid cascade side. Decoder accepts all; subsequently `classify_market_conditions` activates the cascade because a nonempty string is truthy.
- Root: dataclass annotations are not runtime validation, and truthiness/equality checks do not enforce the wire schema. Recommended: exact boolean checks and exact integer schema-version check, while retaining legacy constructor defaults; malformed persistence should reach bootstrap's logged cold-start path.
- Operational limit: `app/bootstrap.py:1239-1247` currently consumes only the decoded raw observation's symbol/as-of, and the collector restores **cutoffs only**, not its connected flag or old judgement. Thus malformed active strings are not shown to reactivate a live trading overlay during boot. The demonstrated defect is corruption acceptance by the public codec and its valid downstream condition API, not proven live-state restoration.
- Recheck after lead's concurrent model edit: `source_review_codec_recheck.json` mutates **version, active, usable, connected separately**; all four are rejected with the expected schema/boolean error. `source_review_probe_post_codec.json` retains valid roundtrip/recovery checks and shows R1 still accepted. Model hash after this codec correction: `02d1c57d8ba82998574b39b759db28187d3f133f70ebaf5b28e23d4451f8047b`. This closes the demonstrated R2, not a blanket proof against every possible malformed payload.

## Rejected hypotheses / bounded evidence

- Prior persisted `connected=True` revives coverage/volume: rejected by executable recovery probe and `binance_ws.py` constructor. Only prior as-of/evidence digest/discard cutoff are restored. No thread is started.
- Future current connection epoch leaks into older read: rejected by probe; old read is MISSING with no epoch/recovery metadata. New epoch becomes NO_EVENT only after a completely covered minute.
- Future raw read is copied into an older classified fact: rejected by probe and `cascade.py` early `read.as_of > captured_at` abstain; raw observation is absent from that output.
- Full connection coverage asserts exhaustive liquidation-event collection: rejected at the new typed raw boundary; `exhaustive=True` raises and source kind/notional semantics are pinned. The initial `cascade.py:103` partial-sum comment still said lower-bound; lead subsequently corrected it to representative-sum wording. No arithmetic change was observed in that correction.
- Same capture/watermark cannot distinguish changed external witness: rejected at builder boundary; changed witness yields a distinct frame digest while conditions' semantic revision is unchanged. No arithmetic or geometry coefficients changed in the reviewed patch. Downstream candidate identifiers already include frame identity; a full pending-window/geometry lifecycle invariant was not executed in this reviewer scope and is not certified here.
- Valid typed JSON roundtrip corrupts the raw evidence identity: rejected by executable roundtrip equality and digest equality.

## Verification

`python -B pipeline/results/session_20260911_algorithm_continuation_bundle/s11_witness/source_review_probe.py`

Initial execution exit 0; both accepted counterexamples reproduced, seven expected-safe checks true. SHA-256 of all seven scoped source files was unchanged during the probe and at the **immediate post-pytest check**. A later verification-file write detected lead's concurrent `models.py` edit; therefore the retained verification JSON reports a different later source revision. Initial pytest results do not certify that later revision. Probe uses pure constructors/classifiers/builder and an unstarted, in-memory `ForceOrderCollector`; it opens no database and has no persistence path. The initial console probe was repeated once to retain exact JSON output in `source_review_probe.json`; those initial source hashes stayed identical. A separate post-codec probe and four separate corruption mutations then verified the new revision without overwriting the original counterexamples.

Targeted actual-loop and source-time tests: **17 passed, 0 failed/error/skipped**, JUnit duration **0.658 s**. Used a fresh GUID-named directory under the OS TEMP directory, disabled pytest cache/bytecode, and selected tests that never start a thread or a real socket. `test_collector_restarts_after_stop`, which starts a fake-loop thread, was deliberately not selected.

```powershell
$reviewTemp = Join-Path ([System.IO.Path]::GetTempPath()) ('crypto-s11-review-' + [guid]::NewGuid().ToString('N'))
python -B -m pytest -q -p no:cacheprovider --basetemp $reviewTemp tests/auto_trade/observe/test_cascade.py -k 'actual_loop_closes_coverage or future_receipt or cold_start or coverage_intersection or open_minute_receipt or unretained_force_order or partial_dominance or cascade_rejects_future_read or read_rejects_metadata_after_cutoff' --junitxml pipeline/results/session_20260911_algorithm_continuation_bundle/s11_witness/source_review_cascade.xml
```

Evidence: `source_review_probe.py/json`, `source_review_cascade.log/xml`, `source_review_verification.json` (source hashes, raw check results, JUnit counts, artifact SHA-256). This is a narrowly selected regression suite, not full-engine validation. No test file was edited by this reviewer.

## Uncertain / outside this review

- Observation-store migration, physical COMMIT/seal PIT, concurrent same-watermark inserts and consumer SQL: worker/reviewer-owned, deliberately not audited here.
- Actual restart from a persisted SQLite row and bounded bootstrap integration: not executed; only the inspected bootstrap API and isolated decoded model→collector boundary were checked.
- Full source+test tree is concurrently being edited by lead/worker. Evidence applies to the per-run source hashes, not subsequent revisions or an all-engine completion claim.

## Follow-up — R1 resolved, covariance consumer reviewed, store scope expanded

Lead added `LiquidationCascadeFact.validate_as_of(captured_at)` and calls it in both conditions and Snapshot; coverage reversal is rejected by the model constructor. `source_review_probe_post_R1.json` reproduces the original R1 input and now rejects it, while all seven valid/recovery checks remain true. `source_store_validation.py/json` additionally rejects each of four future fact timestamps **separately through both entry points** (8 checks), reversed coverage (1), root and nested duplicate keys (2), and NaN constant (1). These **12 independent boundary checks** close the demonstrated R1 and strengthen the R2 evidence; original failing evidence was retained untouched.

Covariance cache (`app/bootstrap.py:685-747`) review accepted the exact-panel + stress-count key. For an unchanged price panel, stress membership is a timestamp-threshold subset; as the threshold moves these subsets are nested, so equal count means equal membership. Any price/symbol/coordinate revision changes the exact panel itself. The estimator uses only those rows plus instance-fixed symbols/cadence, so neither a same-watermark price correction nor stress aging can remain hidden behind the old last-coordinate/count key.

Executed `source_covariance_review.py` against real TEMP SQLite and the existing `test_covariance_cache_observes_same_tick_revision_and_stress_expiry` function: current implementation passes; AST mutations held **only in memory** to the old key and a key omitting stress membership fail at `test_bootstrap_runtime.py:154` (changed normal matrix) and `:159` (stress sample count), respectively. Thus the new test reaches both failure mechanisms. Exact fresh-estimator equality and the pre-visibility historical cutoff assertions pass. Not a performance benchmark or a full runtime test. The subsequent pytest run also includes this test unmodified.

The extended store review is [source_review_store.md](source_review_store.md). Reviewer selected store+covariance pytest: **28 passed**, with 2 thread-based concurrency tests deliberately deselected under the no-thread constraint; this does not duplicate the worker's 45-test claim. All seven hashed source/test dependencies stayed unchanged during this run. `source_store_validation.py/json/log/xml` captures exact arguments, TEMP SQLite paths, source hashes and boundary results. Audit hook rejects non-TEMP DB paths, sockets and subprocesses; Thread.start is prohibited.

New independent finding: exported read helper's legacy schema/SELECT race bypasses written/visible cutoff if migration occurs between statements. See store report and `source_store_race_probe.py/json`; source was not edited by this reviewer. Initial source R1/R2 are now resolved on their rechecked hashes, while this separate store finding remains open pending a fix/recheck.

## Superseding expected-rejection proof (lead request)

Executed new **`source_review_probe_postfix.py`**, exit **0**, disposition **`PASS_EXPECTED_REJECTION`**; retained exact output in `source_review_probe_postfix.json/log`. The wrapper runs the original probe unchanged and explicitly asserts R1 rejection, R2 rejection, all seven valid/recovery checks, and unchanged source hashes. It verifies the original probe SHA-256 before/after. Original `source_review_probe.py/json` and prior report sections remain intact as pre-fix evidence; this section supersedes their open R1/R2 disposition rather than erasing it.

The separately executed `source_store_validation.py/json` already proves all four timestamps individually through both conditions and Snapshot, plus coverage reversal, duplicate JSON keys and nonfinite constants. Lead's newly reported builder regression count is not added to reviewer-run totals. Replay report/daily-self-review investigation is explicitly assigned to Descartes and outside this reviewer's store scope.

## Configured-symbol follow-up (superseding source coverage S2)

Reviewed `binance_ws.py:328-330`: after uppercase normalization, `read` rejects symbols outside the configured set before producing any coverage metadata. `source_symbol_review_bounded.py/json` independently verifies configured lowercase BTC still yields the expected covered NO_EVENT, unconfigured ETH raises ValueError, and an intentionally mismatched collector passed through the actual `build_symbol_frame` fake-transport call is logged and becomes an unusable/inactive fact without a raw observation. No runtime, live DB, real network or thread was started. This closes the demonstrated source-coverage S2; no order-symbol-limit bypass or production S0 is claimed.

The first broader reviewer invocation (`source_symbol_review.py/json/log/xml`) had three **review-harness failures**, because its global no-socket guard also blocked Windows asyncio's internal socketpair during event-loop creation. Those artifacts remain unchanged. The bounded successor excludes those three fake async-loop cases plus the existing thread-restart case while retaining the new membership case and all synchronous source/classifier cases. It uses the same strict isolation guard and proves the direct capture fallback separately. This is a smaller explicitly recorded suite, not a claim that the earlier three failures were production defects or passed here; their prior fake-loop verification remains separate.

The remaining accepted finding in this reviewer scope is the store helper schema/SELECT race documented in `source_review_store.md`. No further source finding remained after this membership follow-up.

Bounded successor result: **31 passed, 0 failed/error/skipped**, JUnit **0.201 s**, exit 0; all four hashed source/test files unchanged during execution. Raw XML/JSON contains the exact selected scope and hashes. At this follow-up's final source check the store still had the counterexample revision SHA-256 `5aa270ad58ab88a2fe48b1258f55eba3ca17a4275a7e4c6b545a030778025a37`, so the open store finding is not based on a superseded source.

## Final freeze follow-up — previous remaining store S1 resolved

The new [store verification](source_review_store.md) supersedes that earlier open status. `observation_read_snapshot` pins schema+data under an owned read savepoint; the unchanged migration interleave now returns legacy despite the other writer's successful future-row COMMIT. The postfix artifact validates the expected absence of leakage against store SHA `2576fbebeedced6c9d722b1bddc8f74a9dc7f6cbbba8197896b5cc82a2ff84c3`.

`source_final_frozen_review.py/json/log/xml` explicitly rechecks R1 and R2 expected rejection, all seven safe/recovery controls, and the configured-symbol regression on frozen source. It then executes the **actual bootstrap C1 test's two parameter cases** and **C2's sealed-observation freshness test**, not the old AST/latest-provider counterprobe. No production source/test was edited. Full package and relevant consumer/test hashes before/after are retained, along with every opened TEMP SQLite path and internal asyncio loopback connection. Race postfix source hash is asserted equal to this final store source.

Final reviewer disposition: **no unresolved S0/S1 found within assigned source/store/covariance/bootstrap/freshness scope**. R1/R2, source membership S2 and reproduced helper migration S1 are resolved on their recorded rechecks. Full-engine regression has not been run by this reviewer. Descartes retains replay report/daily-self-review scope; their frozen reports were read without claiming their 134 tests as this reviewer's execution.

Final actual consumer result: **3 passed, 0 failed/error/skipped**, JUnit **2.621 s**, exit 0. **337 source/test/consumer files unchanged** between final run's before/after SHA-256 audit; all seven dependencies of the prior 35-case store/covariance run still match this final freeze. Exact evidence: `source_final_frozen_review.json` and XML/log. Existing older reports/contracts are historical; this final follow-up is the current reviewer status.
