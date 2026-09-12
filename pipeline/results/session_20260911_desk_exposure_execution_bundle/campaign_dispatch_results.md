# Campaign dispatch R2 / U1 handoff evidence

Status: R2/U1 source and DX08 public read seam are ready for handoff (2026-09-13): related source regression 254 passed, subsequent final U1/read/rung checks 27 passed. Latest sections below supersede earlier progress notes. Ledger/effect ownership remains B's at lead's request while K prepares the conditional source-release contract. The scenario writer's attested historical rung-retirement receipt remains a documented external dependency; current incompatible rung states deny resume. No model-independent signoff is claimed.

Writer B owns infra/trade_campaign_ledger.py, infra/effect_store.py, execute/models.py (new reference type only), and tests/auto_trade/infra/test_trade_campaign_ledger.py. Lead owns app integration; Learn, shared plans and runtime remain untouched. Tests use temporary fixture databases, sequential execution; no runtime DB, replay, local LLM, credentials or external calls.

## Current callable API

- execute.models.CampaignDispatchRef(campaign_id, campaign_revision, decision_id, origin_revision=None, origin_decision_id=None): frozen dataclass, positive exact integer revisions, paired optional origin identity.
- SqliteEffectStore.prepare(..., campaign_dispatch_ref: CampaignDispatchRef | None = None)
- SqliteEffectStore.prepare_management(order, *, selected_layer_id=None, campaign_dispatch_ref: CampaignDispatchRef | None = None)
- ExecutionTraceV1.campaign_dispatch_ref: Optional[CampaignDispatchRef] = None; read_execution_traces preserves existing cutoff semantics and normal source identifiers. Ref is unavailable until the source transition evidence is visible. Immutable metadata lives in execution_order_facts.campaign_dispatch_ref_json; old NULL rows are not backfilled.
- CampaignManagementJournal.records(*, as_of: datetime) -> tuple[CampaignManagementReceipt, ...]: read-only historical action receipts ordered root/revision, filtered on source cutoff/write/seal clocks, verified against the original encoded snapshot hash. Physical FLAT receipts remain separate. Its verified traversal is now shared with records_with_inputs.

## R2 permanent test coverage and execution so far

Owned test file: tests/auto_trade/infra/test_trade_campaign_ledger.py. Real assembled fixture captures elected/approved orders at the existing prepare boundary, then exercises actual SQLite transaction writers.

- 12 ordinary races: prepare/claim/first taker fill crossed with expiry, successor source, unknown demand and target revision drift. Assert no position/fill/campaign cash/layer attribution change. Fill test supplies old event time to ensure current authority cannot be revived by backdating.
- Durable P0 and P1 controls retain actual full close after an ordinary target revision.
- Original order/normal lineage and optional ref survive trace reading and read-only reopen.
- New identifiable campaign order cannot omit ref; existing immutable ref cannot be replaced on replay.
- Malformed/unpaired/future reference identity rejected.

Command: `.venv/Scripts/python.exe -B -m pytest tests/auto_trade/infra/test_trade_campaign_ledger.py -k dispatch -q -o addopts='' --tb=short -p no:cacheprovider`.
Initial execution: 19 passed, 1 failed, 46 deselected in 36.51s. Sole failure was the test's read-only SqliteEffectStore constructor omitting initialize=False, not a validator failure. Corrected fixture then passed focused rerun (1 passed, 65 deselected in 4.66s). Final combined rerun pending subsequent history/seal tests.

Lead app evidence: verification/campaign_dispatch_app_first.txt = 47 passed, 1 failed in 101.01s. The old filled_after_commit fixture expected parent-changed after an injected new taker fill; the new validator denies that unexecuted fill first with campaign_dispatch_decision_superseded. Lead owns updating that oracle to assert denial/no economics, preserving the guard. Other cancel/ADD/normal/A5/R1 paths passed in that run.

## Boundaries and remaining work

R2 validates sealed exact journal identity, selected cap/action/parent, current ordinary target/source/parent-local Q/I/R at prepare, claim, entry resume and first unexecuted paper fill. Durable P0/P1 exceptions are decided from the stored decision; accepted maker facts are not censored by ordinary expiry. Existing order payload/digest and normal ADD source_decision_id are unchanged.

At the first R2 handoff, U1 was still pending. The U1 implementation and verification below supersede that initial status; no history scan or fabricated refreshed intent was introduced.

Review boundary: writer self-verification plus existing same-model/context-independent Fermat and Copernicus read-only seam reviews; not model-independent validation. K's independent REFUTE is subsequent lead-owned work.

## R2 verified handoff

Final related source command (sequential temporary SQLite fixtures):

`.venv/Scripts/python.exe -B -m pytest tests/auto_trade/infra/test_trade_campaign_ledger.py tests/auto_trade/infra/test_campaign_management_journal.py tests/auto_trade/infra/test_effect_store.py tests/auto_trade/execute/test_models_approval.py -q -o addopts='' --tb=short -p no:cacheprovider`

Result: **232 passed in 81.81s**, verification/campaign_dispatch_source_second.txt. Includes 30 new dispatch/history tests and preserved journal/effect/order contracts. Earlier related run verification/campaign_dispatch_source_final.txt was 231 passed/1 failed: the pre-A5 desired-source fixture lacked the now-required ordinary rebalance bracket. Added an explicit valid fixture bracket; no production floor was relaxed. Additional initial fault-fixture run was 27 passed/3 failed due replacing ApprovedOrder fields without rebuilding its digest; fixed by the existing ManagementApproval/build_reduce_order path. Original outputs remain in verification/campaign_dispatch_ledger_first.txt and campaign_dispatch_ledger_second.txt (latter: 30 passed/46 deselected in 50.21s).

Read lead app final output: **54 passed in 119.32s**, verification/campaign_dispatch_app_after.txt. This is lead-executed app evidence, separate from B's source command. Current reducer emits cancellation or reduction per parent via if/elif, so the original-pending equality did not block same-batch cancel paths in this run. Cross-parent changes are excluded from the ref's parent-local pending comparison. Partial/full consumption is also matched to the exact physical parent and rung, not just a root-wide rung name.

Additional exact API: `CampaignManagementJournal(path, *, clock, read_only: bool = False)`. `read_only=True` skips schema initialization and rejects mutation methods before opening a writable connection. `records(*, as_of)` is read-only, returns all actually sealed historical action receipts in root/revision order, and rejects original snapshot hash/coordinate corruption. It preserves old optional-field encodings and supplies typed defaults without rewriting history. Old databases lacking the execution metadata column read as ref=None without migration. Recovery at a later seal time does not expose the ref at an earlier cutoff. Existing effect trace current/PIT distinctions are unchanged.

Source locations at R2 handoff: execute/models.py:41 (type), infra/effect_store.py:758 (trace field), :4412 (first-write/replay metadata guard), :4450 (prepare), :4833 (prepare_management), :5065 (claim), :5362 (resume), :6525 (first paper fill), :11441 (trace visibility); infra/trade_campaign_ledger.py:1247 (verified original codec), :1615 (journal/read-only constructor), :2058 (records), :2126 (transaction validator). Root-relative source prefix is 00_auto_trade/src/auto_trade; tests/auto_trade/infra/test_trade_campaign_ledger.py:31 onward contains the permanent dispatch oracles. Later U1 edits may shift these lines; callable names remain the lookup seam.

## Accepted U1 continuation contract (not yet implemented here)

Lead owns pure `manage.models.CampaignAddOriginRef(campaign_id, revision, decision_id, quantity_cap, expires_at)`, `TradeCampaignParent.add_origin`, `CampaignActionPlan.add_origin`, controller and app integration. B consumes that exact type in frozen `PendingCampaignAddOrigin(ref, intent)` and implements `pending_add_origins(trade_campaign_id, *, as_of)` from the latest row's carried refs plus only fresh ADD decisions. Exact PK reads recover original full intent/cap/TTL; resume decisions do not create new origins. Unknown pauses, actual positive fill/expiry/physical owner-version change/hard terminal decision retires. Same-E resume requires this original reference; it never refreshes TTL or B/L.

Accepted outcome seam: `record_add_disposition(dispatch_ref, *, reason)` records DEFERRED for that exact current/origin selection, in the same journal DB with actual write/postcommit seal. Pre-effect final risk denial retains the origin until expiry. Stale outcomes cannot cancel later selections. This is not an exposure release flag: K/lead's conditional source release will consume exact binding/outcome/physical fill evidence later.

## U1 implementation / verification in progress

Callable methods now present on CampaignManagementJournal:

```python
pending_add_origins(trade_campaign_id: str, *, as_of: datetime) -> tuple[PendingCampaignAddOrigin, ...]
record_add_disposition(dispatch_ref: CampaignDispatchRef, *, reason: str) -> CampaignAddDisposition
recover_add_disposition(dispatch_ref: CampaignDispatchRef) -> CampaignAddDisposition | None
add_disposition(dispatch_ref: CampaignDispatchRef, *, as_of: datetime) -> CampaignAddDisposition | None
```

Same-transaction read seam for the later exposure release consumer:
`read_add_disposition(connection, dispatch_ref: CampaignDispatchRef, *, as_of: datetime) -> CampaignAddDisposition | None`.
No record means no recorded deferral; an existing unsealed/future record raises ApprovalConflict, never false absence. Lookup is exact current selection, never a last-outcome fallback from another revision.

Frozen kw-only ledger types: `PendingCampaignAddOrigin(ref: manage.models.CampaignAddOriginRef, intent: ManageIntent)` and `CampaignAddDisposition(dispatch_ref, origin_ref, reason, target_revision, binding_digest, source_cutoff, written_at, visible_at)`, with read-only property `disposition == 'deferred'`. The latter does not retire the origin or confer a source release. Full intent/TTL and original cap come from the selected original PK. Both parent and plan add_origin are decoded into the lead's typed reference, including aware expiry.

Focused tests: verification/campaign_add_origin_first.txt **10 passed/76 deselected, 14.47s**. Expanded verification/campaign_add_origin_second.txt **16 passed/76 deselected, 33.76s**. Includes actual original→resume ref→06/prepare/claim→positive partial/full fill and protection, no top-up on repeat, zero-fill atomic denial retaining the original, exact selected pre-effect refusal blocking prepare, HOLD carry, TTL equality, same-ID TTL renewal rejection, original seal/hash checks, later-selected outcome independence, recovery actual clocks/no-op/clock regression. No app source edits by B.

A source-edit intermediate defect reused the pending-origin variable for physical scenario sqlite3.Row values. Lead supplied exact non-ADD app failure; renamed the physical query to source_scenarios. Design/cap/floor unchanged. Specified permanent app oracle `test_absolute_positive_target_retains_small_legal_residual_and_protection`: **1 passed, 4.58s**, verification/campaign_origin_capture_scope_fixed.txt. Lead owns further F4 controller/builder changes.

## Additional R2 reviewer findings and disposition

- Accepted: selected decisions/state were not included in the input/view hash. New journal writes now persist nullable-migration `selection_digest` over original input_digest + exact decisions_json + state_after. Old rows remain NULL; no retrospective digest creation. New common dispatch authority refuses legacy-unverified selections. Historical receipts expose optional selection_digest so Learn can retain the distinction.
- Accepted: recovery had weaker validation than records. `_seal_row` now calls the same original codec/hash/selection validator before sampling the seal clock, including recovery. Permanent corruption oracle changes selected parent version after source commit and asserts no seal/no clock.
- Rejected: original prepare/claim/first-taker-fill R2 bypass remains; actual transaction tests and lead app races prove current denial. Durable P0/P1 exceptions retain the stored priority/situation/route contract.
- Rejected: another parent's pending or this order's own pending is double-counted; both sides of comparison are exact parent-local and exclude this coid.
- Uncertain scope: raw writer allows later economic deltas after a positive partial; first-unexecuted guard is intentionally before[filled]==0. Current inspected app `_market_reduce` calls `_fill_reduce` only for PREPARED projections, so no production path for a newly simulated second taker delta was established. Existing accepted/known economic facts were not censored. No confirmed accepted production S0/S1 from this observation.
- Lead accepted K's urgent Q-vs-Q−R mismatch separately: hard controller now owns actual full Q semantics. B did not weaken the common quantity cap or edit pure code.

These are context-independent, same-model reviewers Fermat/Copernicus; not a model-independent signoff. Their static findings were reconciled to source and permanent fixture assertions as described. Final combined R2+U1 regression and source handoff remain pending.

## U1 source and DX08 read seam: current handoff (2026-09-13)

This section supersedes the earlier pending implementation notes. R2/U1 callable contracts are implemented. Lead's latest instruction retains B's ledger/effect ownership until K hands off the conditional source-release contract; no exposure guard or app changes were made for that upcoming task. No new models or order engine are needed by the present handoff.

Source root for the following references is `00_auto_trade/src/auto_trade/`.

| Public API | Exact source |
| --- | --- |
| Frozen `CampaignDispatchRef(campaign_id, campaign_revision, decision_id, origin_revision=None, origin_decision_id=None)` | `execute/models.py:41` |
| Frozen keyword-only `PendingCampaignAddOrigin(ref: CampaignAddOriginRef, intent: ManageIntent)` | `infra/trade_campaign_ledger.py:1179` |
| Frozen keyword-only `CampaignAddDisposition(dispatch_ref, origin_ref, reason, target_revision, binding_digest, source_cutoff, written_at, visible_at)`; `disposition == 'deferred'` | `infra/trade_campaign_ledger.py:1193` |
| `journal.pending_add_origins(trade_campaign_id: str, *, as_of: datetime) -> tuple[PendingCampaignAddOrigin, ...]` | `infra/trade_campaign_ledger.py:2369` |
| `journal.record_add_disposition(dispatch_ref: CampaignDispatchRef, *, reason: str) -> CampaignAddDisposition` | `infra/trade_campaign_ledger.py:2383` |
| `journal.recover_add_disposition(dispatch_ref: CampaignDispatchRef) -> CampaignAddDisposition \| None` | `infra/trade_campaign_ledger.py:2442` |
| `journal.add_disposition(dispatch_ref: CampaignDispatchRef, *, as_of: datetime) -> CampaignAddDisposition \| None` | `infra/trade_campaign_ledger.py:2378` |
| `read_add_disposition(connection, dispatch_ref: CampaignDispatchRef, *, as_of: datetime) -> CampaignAddDisposition \| None` (caller transaction required) | `infra/trade_campaign_ledger.py:1857` |
| **`journal.records_with_inputs(*, as_of: datetime) -> tuple[tuple[CampaignManagementSnapshot, CampaignManagementReceipt], ...]`** | **`infra/trade_campaign_ledger.py:2355`** |
| Unchanged `journal.records(*, as_of: datetime) -> tuple[CampaignManagementReceipt, ...]`, delegates to the same verified traversal | `infra/trade_campaign_ledger.py:2347` |
| `ExecutionTraceV1.campaign_dispatch_ref: Optional[CampaignDispatchRef] = None` | `infra/effect_store.py:758`, actual trace decode `:11441` |

`records_with_inputs` is an offline enumeration, not a per-tick current-state reader. Both record APIs issue the same historical query with source_cutoff/written_at/visible_at <= as_of, ordered campaign/revision, and run `_verified_management_record` (`:1319`). They return original stored input_json/source_json and typed original view/decisions, without current capture, new source visibility, legacy rewrite or synthesized normal records. Original desired_demand/desired_decision are in snapshot.view.parents; full normal ADD intent is in the original snapshot.input_json plans; carried exact origin PKs are in pending_add_origin_refs. `receipt.selection_digest` is optional for authentic older rows. Selection digest NULL stays unverified; it cannot authorize new common dispatch. Normal ADD source_decision_id is unchanged and campaign lineage remains a separate relation. Physical FLAT observations remain separate.

The runtime origin reader uses one latest head plus exact original PK reads (`:1751`), never whole history. It carries unresolved refs through HOLD, restores typed full intent, sorts exact PKs and selects the earliest own origin when a HOLD has no supplied intent (`:1817`). Positive actual partial/full fill consumes the rung for that physical parent; zero-fill denied attempts retain the original. Original expiry, actual parent/root/version change and sealed terminal campaign decisions retire it. Protection repair alone pauses it. Same-ID payload/TTL renewal is rejected. Resume plan, captured parent origin and source head must all agree; stripping the origin to reinterpret a capped resume as a fresh permission is rejected at commit and historical decoding.

Disposition writes represent the caller's actual pre-effect refusal for one exact current selection. They validate current root/parent version/Q, exact selected target revision/binding and intent owner, actual source clock and original origin. Source commit precedes a separate actual seal; recovery never backdates. Duplicate sealed record/recover operations make zero writes and sample no clock. Unsealed/future outcomes raise unavailable; None means no record for that exact selection. A later selection is not deferred by an older outcome. This receipt is **not** authority to release a source: K/lead must combine it with their exact selected-binding and physical zero/positive-fill proof.

### Executed source validation

Sequential, isolated temporary SQLite fixtures; no operational DB reads/writes or external APIs.

1. `verification/campaign_dispatch_origin_combined_first.txt`: **252 passed in 110.21s**. Related four-file regression before final origin/refute changes.
2. `verification/campaign_dispatch_origin_final_focus.txt`: **50 passed, 46 deselected in 92.85s**. Dispatch/origin-focused regression.
3. `verification/campaign_origin_refute_fresh_before.txt`: **2 failed, 96 deselected in 4.54s**. Real commit accepted origin-stripped fresh ADD with a larger cap, including parent stripping plus recomputed view digest. Permanent oracle: `tests/auto_trade/infra/test_trade_campaign_ledger.py:678`, `test_add_origin_cannot_be_reclassified_fresh_with_a_larger_cap` (two variants).
4. `verification/campaign_origin_refute_fresh_after.txt`: **22 passed, 76 deselected in 63.63s** after the exact source/parent/plan origin consistency fix.
5. `verification/campaign_dispatch_origin_handoff.txt`: **254 passed in 205.22s**, including the new records_with_inputs assertions. Command: `.venv/Scripts/python.exe -B -m pytest tests/auto_trade/infra/test_trade_campaign_ledger.py tests/auto_trade/infra/test_campaign_management_journal.py tests/auto_trade/infra/test_effect_store.py tests/auto_trade/execute/test_models_approval.py -q -o addopts='' --tb=short -p no:cacheprovider`.
6. Final subsequent rung veto plus origin/read API command: `.venv/Scripts/python.exe -B -m pytest tests/auto_trade/infra/test_trade_campaign_ledger.py -k 'add_origin or dispatch_records or desired_source_journal or old_journal_snapshot' -q -o addopts='' --tb=short -p no:cacheprovider`. Output: `verification/campaign_origin_read_api_final.txt`: **27 passed, 73 deselected in 54.66s**, exit 0. This includes both actual scenario CAS terminal-rung oracles. The 254-test result preceded this last rung veto; it is not relabeled as a 256-test run.

Permanent coverage: original intent/cap/TTL/reopen `test_add_origin_head_hold_resume_original_ttl_cap_and_readonly_reopen` (`:398`); exact disposition and later revision independence (`:466`); seal failure/restart/clock regression (`:493`); real partial/full effects and no top-up (`:538`); zero-fill permission retention (`:562`); final06 refusal blocking exact prepare (`:573`); parent-version CAS after competing real fill (`:611`); bounded journal query count (`:656`). Public read seam tests at `:289`, `:326`, `:1037`, `:1066` cover actual seal cutoff, original corruption, original normal reduction and legacy raw encoding preservation, with unchanged DB data_version/no clock sampling. Full ADD intent payload_digest is checked through the public pairs reader at `:398`.

Lead-reported integration, separate from B execution: latest combined app66 + pure manage1988 + batch50 = **2104 passed in 250.60s**; lead reports all current U1/F3/F4 green. No performance/economic profitability claim follows from these fixture tests.

### Final reviewer classifications and remaining source boundary

- **Accepted and fixed:** fresh reclassification could drop the original cap. Exact permanent before/after outputs above; commit/decoder and `_origin_from_selection` now bind the original relation.
- **Accepted and fixed:** selected action/state lacked an immutable digest; new selection_digest and shared seal/history validation prevent silent selection replacement. Authentic legacy NULL remains explicit.
- **Accepted and fixed:** physical scenario rows shadowed pending origin wrappers during capture. Renamed source_scenarios; actual app small-residual oracle passed 1 test in 4.58s (`verification/campaign_origin_capture_scope_fixed.txt`).
- **Accepted, bounded correction:** several unresolved originals could make a no-intent HOLD ambiguous. Deterministic earliest PK selection now matches the public app selection; all refs remain carried. Multiple origins themselves are not blanket-classified as invalid, since distinct full normal permissions can coexist until physical consumption or expiry.
- **Accepted, resume veto implemented; historical retirement remains unavailable:** declared scenario rung INVALIDATED/EXPIRED was not consulted by the origin reader. `_assert_add_origin_rung_available` (`infra/trade_campaign_ledger.py:1728`) now rejects incompatible/future/corrupt runtime state before origin resume, preserving the original head instead of recording an invented retirement. `scenario_store.py:1187` has runtime/revision but no physical receipt columns; `apply_leg_event` at `:2076` commits a no-intent CAS without physical write/seal evidence (`:2230`; conditional intent-only seal at `:2243`). `last_occurred_at` is an event coordinate, not proof of receipt. Therefore the historical retirement receipt is still a lead-owned scenario writer dependency. Permanent actual scenario CAS oracle is `test_add_origin_rung_cas_veto_does_not_invent_historical_retirement` (`test_trade_campaign_ledger.py:626`), two terminal event variants, with before-event and later cuts both unavailable and zero read-side mutation. Existing derived pyramid/secondary intents without scenario-leg rows remain supported through verified original full intent.
- **Rejected as reproduced defect:** ordinary expiry/target races can still pass prepare/claim/first fill; the actual transaction negative controls and P0/P1 positive controls cover these boundaries. Other-parent pending is not included in parent-local ref equality.
- **Uncertain / no proven production new-action path:** later raw taker deltas after a positive partial bypass the first-unexecuted guard; inspected app only starts `_fill_reduce` from PREPARED. Existing accepted maker and known economic facts are intentionally preserved. No new loosening or fill censorship was made.
- **Explicit follow-up, not implemented here:** K conditional exposure source-release contract and DX08 Learn consumer integration. B has not guessed K's read_exposure_source_states shape or edited Learn/app.

Review remains writer self-verification plus same-model context-independent Fermat/Copernicus. Model-independent review was not run; no local LLM process was started. A bounded diagnostic confirmed the assembled test candidate contained only LEG1; its temporary-directory automatic cleanup returned Windows file-in-use for capture_completeness.sqlite3. This diagnostic was not counted as a passing test and no process was stopped.

Current source fingerprints before the final focused test (SHA256): ledger `2E835855BE406F621A721C52A1806F291A27279C7831A6559800BFF231ACAAEF`; effect store `18214AECD26CB18AA7D001AEEC616E42786005DA24CE2E0BB7E0FADBE8AB75B1`; execute models `CAB76B89EF7E5B726405561611EC852F5B85A23630FC1B9C8316462743D1DB62`; owned ledger tests `373D803EE5831210AF2132365E77C2A7515C008965762A5A5ADE00481070CD40`. Modified source/test paths are exactly those four; this report and verification outputs are within the execution bundle. Existing shared work is preserved; no commit, runtime mutation or source-ownership transfer is implied by this handoff.
