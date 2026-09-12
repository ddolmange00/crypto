# DX06 ledger handoff — physical FLAT, desired source, ordinary cancellation

Date: 2026-09-13 KST. Status: implemented and verified; ledger/test write ownership returned to lead.

Final verification: **99 passed in 60.45s**, comprising the existing journal 53 cases and ledger 46 cases (36 new + 10 preserved). Exact output: [verification/campaign_terminal_final.txt](verification/campaign_terminal_final.txt:1). No source edits occurred after this run. Both changed Python files also passed AST parsing and real imports/signature inspection (`a3afba`).

## Write set and boundary

- `00_auto_trade/src/auto_trade/infra/trade_campaign_ledger.py`: lifecycle observation schema/API, desired-source capture/decode, backward-compatible journal recovery, ordinary reduction cancellation provenance.
- `tests/auto_trade/infra/test_trade_campaign_ledger.py`: all new permanent cases, including reused actual SQLite/order/fill fixtures. Existing tests preserved.
- This report and `verification/campaign_terminal_final.txt`.
- Previously delivered original REFUTE: [manage_campaign_refute.md](manage_campaign_refute.md:1), all accepted/rejected/uncertain findings, owners and original probes retained.

No app/bootstrap/manage/risk/effect/targets/scenario source or shared plan edits. No runtime/S12 DB access, process control, collector/replay/LLM launch, credentials or network calls. Only small sequential test processes with temporary fixture databases. Imported app fixtures use synthetic public transport; their exchangeInfo fallback warning is fixture evidence, not an external GET.

## Exact FLAT API

Defined in the existing ledger, no risk/manage model extension needed:

```python
CampaignManagementJournal(path, *, clock)

flat_candidates(self, *, as_of: datetime,
                after_campaign_id: str | None = None,
                limit: int = 64) -> CampaignFlatCandidatePage

capture_flat(self, trade_campaign_id: str, *,
             as_of: datetime) -> CampaignFlatObservation | None

commit_flat(self, observation: CampaignFlatObservation) -> CampaignLifecycleReceipt

recover_flat(self, trade_campaign_id: str) -> CampaignLifecycleReceipt | None

latest_flat(self, trade_campaign_id: str, *, as_of: datetime,
            require_current: bool = False) -> CampaignLifecycleReceipt | None
```

Frozen, keyword-only types:

```python
CampaignFlatCandidatePage(
    trade_campaign_ids: tuple[str, ...], next_after: str | None)

CampaignFlatObservation(
    trade_campaign_id: str, thesis_root_id: str, symbol: str,
    source_cutoff: datetime, physical_closed_at: datetime,
    physical_digest: str, source_json: str,
    previous_revision: int, previous_decision_revision: int | None,
    initial_risk_budget_cash: float, loss_high_water_cash: float | None,
    cumulative_net_cash: float | None,
    last_evidence_digest: str | None, last_target_digest: str | None)
# observation.target is None; observation.state_after is TradeCampaignState.FLAT.

CampaignLifecycleReceipt(
    observation: CampaignFlatObservation, revision: int,
    written_at: datetime, visible_at: datetime | None)
# receipt.state_after delegates to observation.state_after.
```

Source: ledger `:1123` types, `:1606` candidate page, `:1633` capture, `:1659` commit, `:1718` recovery, `:1729` history/current query. Exact signatures were inspected from the imported current module.

### Consumer and recovery semantics

1. After protective/urgent/effect work, call `flat_candidates` at actual knowledge time. Limit is an integer 1..256, default 64. Advance `next_after`; a nonempty continuation is explicit, not silent truncation. Recycle the cursor after the last page.
2. The page is a candidate list, not FLAT authority. It includes roots with actual close attribution and no positive physical parent **or with an unsealed lifecycle receipt even if Q has reopened**. The latter permits runtime recovery after source COMMIT → failed seal → late fill.
3. For each candidate, `recover_flat(root)` seals original committed history using the actual recovery clock. Then acquire a fresh actual cutoff and call `capture_flat`. Do not reuse the earlier cutoff after recovery. Known nonflat returns `None`; missing/unsealed/future/unknown evidence raises `ApprovalConflict`.
4. `commit_flat` re-reads the captured source under `BEGIN IMMEDIATE`, compares source JSON and previous lifecycle revision, writes an immutable observation, COMMITs, then seals in a separate transaction using the actual injected clock. It shares the existing `campaign_management` clock HWM. Backdating/regression rolls back the affected write/seal transaction.
5. A failed seal leaves the original row unavailable. Recovery seals that exact historical observation without recapturing or revising its source, even if inventory has changed. Already sealed commit/recovery and repeated identical capture preserve original revision/expiry-equivalent timing/context with no writes and no clock sampling.
6. `latest_flat(..., require_current=False)` is PIT historical evidence, not a present-state claim. Use `require_current=True` for current display: it re-proves the same physical closure and returns `None` after a new open fill. A later reclose has a new physical digest and appends exactly one lifecycle revision.

There is one new table, `campaign_lifecycle_observations_v1` (ledger `:109`). It is separate from action decisions within the same journal/database. It creates **no target, optimizer result, binding, allocation, approval, cancellation or outbox action**. Existing `latest/recover/capture/commit` decision APIs retain their roles. It does not rewrite the last decision state or target binding into a fabricated zero target.

Physical proof (`_flat_source`, ledger `:1401`) uses exact root/layer/parent ownership, actual positive entry/add and negative reduce/protect fill conservation, received/source-transition/postcommit seals, and current executable I/R disposition. Current order evidence must witness both effect and projection state; a historical CLAIMED receipt cannot attest a forged FILLED projection. Bound orders cannot disappear through missing facts/outbox/projection joins. `close_position` can legitimately fill more than its original requested amount; the proof uses actual conserved fills. Maker residuals, including cancellation requested but not settled, remain pending. Unknown reconciliation is not zero.

Funding completion is independent: Q=0 and no executable I/R can produce physical FLAT while funding is pending. Original B/L/net cash and last consumed evidence/target digest are retained in the observation. Funding-only economics changes do not renew the physical digest or permit budget reset. Existing root succession proof remains the separate authority.

## Desired source binding and old snapshots

Ledger `:1242` `_management_source` reads the exact latest published target and calls `read_exposure_demand_sources` on the **same SQLite connection/transaction**, at capture cutoff. Publication may be later than target.as_of; neither source/event time nor target coordinates are rewritten. Typed desired sources for captured parents enter source JSON/CAS and `TradeCampaignParent.desired_demand/desired_decision` at `:1818`.

The app does not provide new trusted source plan arguments. Existing facts, original decision situation/priority/policy/evidence and stop geometry remain intact. Expiry/unknown handling and target consistency remain owned by the existing controller/target producer.

`_management_snapshot` (`:1193`) uses the publisher's `_decode_demand_source` so enum/time/decision digest decoding is shared. Missing fields in old rows default to None. Recovery validates the **original encoded view digest** (`:1994`) rather than inventing today's optional fields inside historical digest input. Sealed retry compares typed snapshot equivalence without rewriting the original stored JSON. Permanent test `test_old_journal_snapshot_missing_desired_fields_recovers_without_digest_rewrite` proves source-COMMIT/seal-failure/reopen recovery and exact old payload preservation.

## Ordinary pending reduction cancellation

Exact unchanged API (ledger `:2015`):

```python
validate_campaign_reduce_cancellation(
    connection, *, client_order_id: str, decision_id: str,
    request_id: str, now: datetime) -> None
```

The lead-owned effect method still calls this inside its existing `BEGIN IMMEDIATE` and retains READY/CLAIMED + PREPARED + zero-fill + non-close-position fencing. No new execution route.

Existing native `NO_MATERIAL_CHANGE` / `manage:campaign:v1` partial path remains accepted when the old captured parent has no desired source. For ordinary source actions, the validator now proves:

- The exact older sealed journal action and physical order source_decision_id belong to this root/parent and precede the latest target revision.
- The older snapshot's typed desired pair equals its original published target payload. The origin must be an ordinary P2/P3 PARTIAL, with preserved situation, priority, policy, evidence and geometry (only the executed fraction may reflect Q-D).
- The latest sealed target retains that exact request/payload or explicitly lists the old request in `superseded_request_ids`, under the same campaign and thesis root.
- The current demand is active and its source is an ordinary PARTIAL. FULL/EXIT_ONLY origins, P0/P1, inactive/unknown, unrelated request/root and mutated geometry do not gain this cancellation permission. A terminal FULL source expressed operationally as a partial Q-R remains excluded.

Actual positive oracle uses ordinary source → interruption immediately before fill (CLAIMED/PREPARED) → competing actual fill → journal cancellation → existing effect denial. The cancellation adds no fill or cash and leaves the economic projection untouched. The lead subsequently owns smaller Q-D re-dispatch and stop repair integration.

## Verification and permanent oracles

Final command (cwd repository root):

```powershell
& .venv/Scripts/python.exe -B -m pytest tests/auto_trade/infra/test_trade_campaign_ledger.py tests/auto_trade/infra/test_campaign_management_journal.py -q -o addopts='' --tb=short -p no:cacheprovider 2>&1 | Tee-Object -FilePath pipeline/results/session_20260911_desk_exposure_execution_bundle/verification/campaign_terminal_final.txt
# 99 passed in 60.45s (0:01:00)
```

All new tests reside in `tests/auto_trade/infra/test_trade_campaign_ledger.py`:

| Contract | Permanent test anchor |
|---|---|
| Actual last parent close without target/action authority | `:47 test_flat_observation_actual_last_close_without_target_or_action_authority` |
| Funding pending physical zero, original root/B retained | `:70 test_flat_funding_pending_is_physical_zero_without_root_budget_reset` |
| Whole-database no-op + zero clock across reopen | `:84 test_flat_restart_duplicate_capture_commit_recovery_no_write_no_clock` |
| Source committed, seal failed, clock regression/recovery/no backdating | `:101 test_flat_source_commit_seal_failure_reopen_cannot_backdate` |
| Missing/unsealed/future fill or attribution evidence | `:124 test_flat_rejects_unknown_or_unsealed_close_evidence` (4 cases) |
| Source mutation / competing capture CAS | `:140 test_flat_source_and_revision_cas_reject_mutation_and_competing_capture` |
| Actual late fill and actual reclose ABA before commit | `:231 test_flat_late_fill_and_flat_again_aba_reject_original_source_cas` (2) |
| Failed-seal history stays a candidate after Q>0; recovery cannot fake current FLAT | `:251 test_flat_unsealed_history_is_recovery_candidate_after_actual_reopen` |
| Pending entry, maker, cancel-requested maker and unknown | `:272 test_flat_never_confuses_pending_maker_or_unknown_with_zero` (4) |
| Bound pending source disappearance / borrowed receipt | `:296 test_flat_bound_pending_order_cannot_disappear_or_borrow_another_receipt` (4) |
| Actual close_position fill exceeds original requested quantity | `:310 test_flat_close_position_uses_actual_fill_beyond_original_requested_quantity` |
| Two real roots, keyset continuation, no silent drop | `:320 test_flat_candidates_keyset_pages_do_not_silently_drop_closed_roots` |
| Sealed close → reopen → reclose revision + original PIT history | `:334 test_flat_sealed_close_reopen_reclose_appends_once_and_keeps_original_history` |
| Later target publication, typed source roundtrip and original election | `:352 test_desired_source_journal_capture_seal_decode_retains_original_election` |
| Old rows missing desired fields and unchanged historical digest | `:378 test_old_journal_snapshot_missing_desired_fields_recovers_without_digest_rewrite` |
| Ordinary pending cancel, real effect transaction, no added economics | `:438 test_original_partial_source_cancel_validates_same_transaction_and_seals_only_pending` |
| Actual prior journal evidence/target/B preserved in FLAT observation | `:457 test_flat_observation_preserves_actual_prior_campaign_evidence_and_budget` |
| Expired/unknown/root/request/FULL/geometry denial | `:490 test_original_partial_cancel_rejects_inactive_terminal_or_forged_source` (6) |

The initial test run caught a real new-query column error (`f.action` instead of existing `o.action`); fixed before final run. Other red iterations were fixture construction issues (table intentionally absent, different strategy's CellKey/edge identity, EPISODE with no expiry, reused management approval ID), corrected at their fixture producer. No production guard was relaxed to clear these failures. Intermediate runs: FLAT 19 passed; selected ledger/journal 78 passed; final 99 above supersedes them.

Lead-owned integration evidence independently read: [campaign_source_cancel_fixture_fixed.txt](verification/campaign_source_cancel_fixture_fixed.txt:2) = **1 passed, 26 deselected, 3.91s**. Lead reported desired-source 3 pass, actual empty-run FLAT 1 pass, manage pure 1948 pass; these are separate executions and not added to this 99 count. The original [campaign_desired_source_first.txt](verification/campaign_desired_source_first.txt:44) retains 2 failed/1 passed before ledger source wiring.

## Review disposition and limits

Two reused read-only roles: Fermat reviewed physical/funding/root proof and real-fixture design; Copernicus challenged missing source joins, borrowed current-state receipts, close_position quantity and read cost. This is **same-model-family context-separated review**, not model-independent review. No additional agents or local LLM processes launched.

- Accepted/fixed: unsealed history excluded after reopen; current-state receipt OR accepting the other axis's receipt; bound pending facts/outbox/projection silently missing; legitimate close_position over-request fill rejected; old optional-field decoding changing historical digest input. Permanent cases above cover each.
- Rejected interpretation: funding pending implies physical nonflat or a FLAT receipt resets root budget. Those are separate proofs, tested with actual zero-cash completion and earlier setup retaining original root.
- Rejected format-only findings: TYPE_CHECKING imports/future annotations are not runtime missing-import evidence. Current AST/import/signature checks passed; no refactor was done merely to clear that report's counters.
- Read-cost limitation: candidate IDs are keyset bounded, but strict capture/current validation remains O(this root's compact physical fill history), with per-fill receipt/attribution checks and quantity totals. It is not a constant-time projection or whole-DB/raw-value loader. No silent history cap or timestamp-only cache was introduced; such caches would miss same-clock revisions/ABA. Long-lived high-fill roots may justify a separately attested compact physical summary later. Lead owns any subsequent optimization.
- No production runtime/replay/economic performance or independent-model validation claim. Combined app integration and rollout remain lead-owned.

Previous late no-cash funding root audit remains preserved: [manage_campaign_results.md](manage_campaign_results.md:168) records the original 2 failed/1 passed → **32 passed in 9.49s** (Fermat, 14 receipt + 18 root). `_completed_root_proof` now dates completion using the sealed economics revision T+6, not physical close T+2; setups T+3/T+6 retain B/L, T+7 alone may succeed the root. This batch preserves that source and exercises the earlier-setup root oracle again in the new physical-FLAT test; it does not relabel the historical 32 count as a new run.

Final SHA256:

- ledger: `4792465F0CBCD0DC103E2AA098EB16249629738AD2EB1004210E206F36F93D4D`
- ledger tests: `79C226F3C8B7639ABE46DB7AC910CB679BF2A94A938C5F15ED464ACF8B86CA32`

Handoff: no pending source edits or child work. Ledger and its test file are unlocked for lead. No new source/model API is required for app wiring beyond the signatures above.
