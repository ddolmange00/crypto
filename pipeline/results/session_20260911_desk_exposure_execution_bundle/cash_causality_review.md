# DX cash / visibility causality review — 2026-09-11

**Startup/cost-fixture follow-up — 2026-09-12:** `test_observation_snapshots.py:511` / `:513` now requires no clock sample for an empty startup and exactly two locked samples for the subsequent source write/nonempty seal; historical-visibility assertions remain. The existing C1/C2 fixture supplies the newly required cost rates and unpaid book cost to `prepare` (`test_causal_clock_regression.py:197`); no effect source changes. All five original observation/scenario/causality suites now pass: **309 passed in 26.21s**. [Final receipt](cash_causality_evidence/observation_scenario_c1_fix/cost-contract-final.txt). The earlier **302 pass / 1 fail / 6 errors** receipt is retained: those seven effect cases stopped at the newly wired `campaign_cost_unavailable` fixture precondition ([original](cash_causality_evidence/observation_scenario_c1_fix/startup-contract-final.txt)). Authored code remains self-tested, not independently self-cleared. The lead owns review/integration.

**Previous status — 2026-09-12 00:04 KST (superseded by startup follow-up above):** the lead's effect C1/C2 changes pass this auditor's bounded read-only re-review. By subsequent explicit delegation, this auditor implemented C1 in observation/scenario stores and added permanent regressions. Those authored changes are **self-tested, not independently self-cleared; lead review is pending**. Corrected original counterexamples: **15 passed**. Existing effect/campaign/funding/account/cash suites: **162 passed**. Observation/scenario/entry-evidence suites: **301 passed, 1 old startup-call-count assertion failed**; see the implementation addendum below. Original failing evidence remains preserved.

**Initial-snapshot verdict: two accepted defects: C1 S0 (physical-clock regression admits causally later data), C2 S1 (funding reversals omitted from campaign cash).** Five failing adversarial cases demonstrated those two causes; ten adversarial controls and eight selected existing regressions passed. The following initial review is retained as historical evidence and is superseded by the addendum's verification status.

Read-only safety auditor and adversarial cash/causal lens, context-independent **same model**, not model-independent. No subagents, runtime, replay, network, Ollama, credentials, source edits, permanent-test edits, or PHASE edits. All probes used isolated SQLite databases below `.tmp/dx-cash-audit`; publication is confined to this requested evidence directory.

**Scope and source identity.** Reviewed full `visibility_clock.py` and the campaign schema, seal, binding, cash, funding, fill-attribution and projection functions; inspected the existing effect transaction, full-close accounting, all three funding producers, observation/hypothesis writers and readers. Compared effect-store changes against the supplied `baseline_source.zip`, not against Git HEAD's enormous dirty delta. The pre-existing account funding reversal is context for the new campaign omission, not a request to refactor that baseline. The lead's budget-transaction integration is outside this review.

The source snapshot is [reviewed_source.zip](cash_causality_evidence/reviewed_source.zip), captured **2026-09-11 14:48:52 UTC**. [manifest.json](cash_causality_evidence/manifest.json) records SHA-256, actual function line numbers and function hashes. During review the lead added `campaign_identity` and replaced its equivalent inline expression, moving campaign-ledger lines by seven. The five named cash/seal/projection function bodies remained identical ([comparison](cash_causality_evidence/cash_seam_hashes.json)); the other four scoped source files remained byte-identical. Line references below use this final snapshot, with `infra/...` relative to `00_auto_trade/src/auto_trade/`.

**Delivery-time concurrent addition:** after this snapshot the lead added budget/cost helpers and `campaign_order_costs_v1` to the campaign seal's table list. [delivery_check.json](cash_causality_evidence/delivery_check.json) confirms the reviewed clock/effect/observation/hypothesis functions and the four cash/funding/fill/projection bodies are otherwise unchanged. Current campaign function starts moved from `79/137/262/360` to `211/269/394/492` (cash/funding/fill/projection); cash-body references below therefore map to current lines **+132**, and the seal update moves from `:75` to `:86`. This does not reclassify either accepted cause. The preserved test results apply to the captured implementation, not a sign-off on the concurrently added budget integration.

**C1 — accepted / S0: the fence remembers seal observations but forgets later physical source-write observations.**

Actual locations:

- `infra/visibility_clock.py:23` compares only the previously attested observation; `:25` persists it. Callers currently attest the seal clock only.
- `infra/observation_snapshots.py:522` records the physical source-write clock without advancing that fence. `:472` attests the later seal attempt; `:480` permits a seal in the future via `MAX(seal, written_at, as_of)`. `:505` / `:514` accept ancestry from the newest committed row, including a row invisible at the new cutoff. The reader at `:269` filters individual rows, not ancestry.
- `infra/scenario_store.py:1344` records source time; `:1309` attests only seal time; `:1311` takes `MAX`; `:1332` / `:1338` CAS against the committed predecessor. The reader at `:1110` likewise filters individual rows.
- `infra/effect_store.py:10303` records the campaign fill's physical write clock. `:6130` / `:6220` attest only the subsequent seal clock. `infra/trade_campaign_ledger.py:75` permits future seals; `:294` derives close allocation from all committed parent fills, while `:383` / `:400` project independently eligible attributions.

**Reproduction:** start with a valid earlier fence. Have the source transaction observe `T+20s`, then the post-COMMIT seal observe `T`. The seal succeeds and stores `visible_at=T+20s`, but the durable fence remains `T`. A successor written/sealed at `T+5s` is accepted. A read at `T+5s` now reveals that successor while excluding its predecessor. For market/hypothesis cases the probe supplies the retained predecessor through the public writer's normal CAS contract. For effects it uses the real `prepare → claim → entry fill → protective preparation → close fill → read_trade_campaigns` store path; only injected clock readings change. No fabricated attribution rows are inserted in these cases.

```text
SOURCE_CLOCK_REGRESSION market
  predecessor: as_of=T, written_at=T+20, visible_at=T+20
  successor:   as_of=T, written_at=T+5,  visible_at=T+5
  descendant_visible=True
SOURCE_CLOCK_REGRESSION hypothesis: same ordering in microseconds; descendant_visible=True
EFFECT_DESCENDANT fill_ids=['audit-close'] open_qty=-15.0
  fee_cash=0.7575000000000001 cumulative_net_cash=None
```

The campaign cash cumulative floor itself holds, but the layer projection has already exposed the future entry's dependent close. Returning a null cumulative cash field does not repair negative historical inventory or prematurely visible close economics. This is a causal/PIT defect, not just rejection of malformed source event dates: the regressing value is the actual injected physical clock.

**Suggested minimum fix:** durably record/check actual source-write clock observations under the source write transaction as well as the seal transaction, using the same scope. Do not substitute source-event/availability floors for actual physical observations. A seal below a committed physical observation must leave rows unsealed, and a later regressed source write must not publish a descendant. Preserve this monotonic observation across reopen and retention; do not fix the symptom by clamping negative quantities or rewriting old seals. Existing `scenario_store.py:1851` and `:2221` already reject a seal preceding its own recorded time; the new common integrations need equivalent causal protection across the whole committed sequence. Re-run the two market/hypothesis cases and the effect descendant case, including a reopen between the source and successor, after the fix.

**C2 — accepted / S1: a backdated full close reverses physical funding but leaves the campaign charged/credited.**

Actual locations:

- New funding hook: `infra/effect_store.py:7320` → `infra/trade_campaign_ledger.py:149`, which books the original physical funding once.
- Existing physical correction: `infra/effect_store.py:10105` partitions funding after the close's event time; `:10162` subtracts it from `shadow_account_state.funding_pnl` on a full close.
- New fill hook: `infra/effect_store.py:10300` → `infra/trade_campaign_ledger.py:320`; `:322` always passes `signed_funding_cash=0.0`. It records realized P&L and the actual fill fee but not the physical correction above.
- `infra/trade_campaign_ledger.py:121` persists that incomplete cumulative sum; `:450` exposes it. This violates `01_flow_V3/06_risk/plan.md:274`'s identity with physical realized P&L minus fees plus signed funding.

**Reproduction:** open an attributed position, accrue exact funding at `T+8h`, then receive a full protective close whose event time is one second before that settlement. This is an existing supported delayed-fill path. Probe both a funding debit and credit. The real account reverses each correctly and historical campaign reads before the correction remain unchanged, but the new campaign total stays wrong.

| Original funding | Physical funding after close | Physical net cash | Campaign net cash | Error |
|---|---:|---:|---:|---:|
| -3 USDT debit | 0 | -1.515 | -4.515 | -3 |
| +3 USDT credit | 0 | -1.515 | +1.485 | +3 |

The credit case overstates campaign capital and can understate the loss high-water input used by the planned budget consumer. No assertion about the lead's new budget transaction is made here.

**Suggested minimum fix:** in the same physical full-close transaction, fold `-future_funding_after_close` into the campaign cash event stream exactly once. Bind the correction identity to the close and reversed settlement identities. Either make it an explicit correction event through `record_campaign_cash_event`, or include the correction in the existing close cash event with a content-bound digest. Keep correction availability/write/seal at actual receipt/commit time, preserve prior cash events and prior high-water observations, and never re-charge `allocated_funding_quote`. Re-run both signs, duplicate close delivery, a post-source seal failure, reopen, and before/after correction cutoffs.

**Rejected hypotheses, bounded by the actual probes.**

| Candidate | Disposition / result | Actual code evidence |
|---|---|---|
| Ordinary late funding appears at settlement time before receipt | S0 rejected. A +8h settlement received at +10h leaves the +8h cutoff unchanged; early call returns 0, receipt books -3, retry returns 0. | `effect_store.py:7209`, `:7268`, `:7348`; `trade_campaign_ledger.py:132`, `:450` |
| Funding received after an already recorded close is double-counted through the economics revision | S1 rejected. Reconciliation returns 1 then 0; historical close projection unchanged; campaign net -4.515 equals account net and allocated funding is -3. | `effect_store.py:10734`, `:10775`, `:10911`; `trade_campaign_ledger.py:149`, `:405` |
| A later cumulative cash row exposes an earlier component with future availability | S0 rejected for cash totals. A -7 event with availability T+20 followed by a backdated +2 event at T+5 does not change the T+5 cash projection. | `trade_campaign_ledger.py:117`, `:132` carry the previous written floor; `:450` enforces it. This control does not refute C1's layer projection. |
| Exact fill retry or funding retry charges fees/funding twice | S1 rejected on exercised real store paths. Entry retry leaves the projection unchanged; one entry plus one unique funding row yields exactly two cash events. | `effect_store.py:6372`, `:6398`, `:7286`; `trade_campaign_ledger.py:110`, `:268` |
| Profit resets the loss high-water | S1 rejected. Cash events -3, +5, -1 retain high-water 3.7575 with final net +0.2425. | `trade_campaign_ledger.py:121`, `:123`; policy at `01_flow_V3/06_risk/plan.md:276` |
| Same campaign/root can be renamed to obtain a new first budget | S1 rejected for explicit same-episode alias. A new campaign name against the existing root/scenario raises `ApprovalConflict`; only one campaign remains. | `trade_campaign_ledger.py:201`, `:216`, `:222` |
| One physical parent can silently credit two campaign owners | S1 rejected. Temporary dual-owner fixture raises `ApprovalConflict`; the surrounding transaction rolls back an already staged physical-account update too. | `trade_campaign_ledger.py:99`, `:105` |
| Read-only GET seals/migrates pending cash or evidence | S0 rejected. `read_only=True, initialize=False` campaign/fill/trace reads preserve an exact logical SQLite dump. Market/hypothesis history functions work over `mode=ro` with `total_changes=0`. | `effect_store.py:958`, `:979`, `:6122`, `:8723`; `observation_snapshots.py:266`; `scenario_store.py:1105` |
| Post-COMMIT seal failure loses source cash or partially seals a batch | S1 rejected for injected clock and SQL-write failures. The physical -3 persists, cash/raw funding seals stay NULL, fence is not advanced, and recovery seals only at the later recovery instant. | `effect_store.py:6082`, `:6128`, `:6222`; `trade_campaign_ledger.py:72` |
| A successful durable seal observation is forgotten on reopen | S0 rejected. Both persisted market/hypothesis scopes reject an earlier observation using a fresh connection, while mode=ro history remains unchanged. | `visibility_clock.py:19`, `:23`; `observation_snapshots.py:472`; `scenario_store.py:1309` |

**Uncertain / limits.**

- **S1 uncertain — recovery liveness for a campaign-only reader.** Reopening `SqliteEffectStore` after a seal failure, followed only by `read_trade_campaigns`, retains the last sealed total (-0.7575 instead of the newly committed -3.7575). Calling the existing writable `read_shadow_fills` then seals and returns the correct value while preserving past cuts. This matches the current crash-recovery comment at `effect_store.py:6118`, and `read_trade_campaigns:8724` explicitly forbids sealing on GET. No cash loss or read-only mutation is alleged. Whether boot/recovery guarantees that writable recovery before every campaign-budget use is outside the named completed cash seams and needs the lead's integration check. If needed, add explicit writer-owned recovery at boot, not mutation to a read-only GET.
- **S0 uncertain — operational reach beyond the demonstrated store/PIT contract.** No runtime or learning run was performed. Market/hypothesis probes pass a retained predecessor to the writer; the current scan normally obtains predecessors through PIT reads (`app/scan.py:1242`, `:1435`) and may instead reject stale ancestry. The independent effect-store reproduction requires no caller-supplied ancestry and proves C1 on the real physical parent/fill path. These observations do not claim a real order, budget decision, or trained model was already contaminated.
- The user-reported cash46 / broader533 results were context, not executed or relabeled as this auditor's proof. Role guidance used: `pipeline/prompts/execution_safety_auditor.md` and `.claude/rules/review_stack.md`; no external skill/runtime workflow was invoked.

**Reproducible evidence.**

[Probe source](cash_causality_evidence/test_cash_review.py) · [final probe output](cash_causality_evidence/probes-final.txt) · [selected existing regressions](cash_causality_evidence/existing-regressions.txt).

Executed from repository root:

```powershell
.venv/Scripts/python.exe -B -m pytest -o addopts= -q -s -p no:cacheprovider .tmp/dx-cash-audit/test_cash_review.py --basetemp .tmp/dx-cash-audit/pytest-final --tb=short
# 5 failed, 10 passed in 2.22s; exit 1. Five expected-contract failures, two distinct causes.

.venv/Scripts/python.exe -B -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/infra/test_trade_campaign_ledger.py::test_prepare_rollback_retry_and_root_budget_are_atomic tests/auto_trade/infra/test_trade_campaign_ledger.py::test_real_partial_fill_retry_moves_quantity_once_and_seals_after_commit tests/auto_trade/infra/test_trade_campaign_ledger.py::test_legacy_order_is_not_relabelled_by_retry tests/auto_trade/infra/test_decision_causality.py::test_market_store_clock_regression_does_not_rewrite_past tests/auto_trade/infra/test_decision_causality.py::test_hypothesis_store_clock_regression_does_not_rewrite_past tests/auto_trade/infra/test_decision_causality.py::test_hypothesis_seal_failure_remains_invisible_then_reopens tests/auto_trade/infra/test_decision_causality.py::test_real_clock_exception_after_commit_is_invisible_and_recovers --basetemp .tmp/dx-cash-audit/pytest-existing --tb=short
# 8 passed in 2.53s; exit 0.
```

To reproduce from the preserved copy, substitute `pipeline/results/session_20260911_desk_exposure_execution_bundle/cash_causality_evidence/test_cash_review.py` for the temporary probe path and use a fresh basetemp under `.tmp/dx-cash-audit`. Socket connection attempts are forbidden by the probe's autouse fixture. The intermediate second run had one additional audit-fixture `TypeError` for an unsupported `FundingScheduleFact.coverage_start` keyword; the probe was corrected to the actual `historical_settlements` contract, and that case passes in the final output. It is not a product finding.

**Next action for the lead:** repair C1 at the physical clock/visibility boundary and C2 at the physical cash correction transaction, then rerun the preserved counterexamples and the related permanent suites. This review is an input to integration, not model-independent sign-off.

## Implementation and effect re-review addendum — 2026-09-12 00:04 KST

The subsequent user instruction changed this auditor's role to implement **only** `observation_snapshots.py`, `scenario_store.py`, and `tests/auto_trade/infra/test_causal_clock_regression.py`, then read-only re-review the lead's effect corrections. No effect source or `source_availability.py` was edited. The lead's capacity reader/integration and legacy `_conflict_written_at` family remain outside this verification.

**Exact authored changes** (relative source paths still under `00_auto_trade/src/auto_trade/`):

| Physical-clock writer family | Source transaction checkpoint | Seal / retry behavior |
|---|---|---|
| Observation summaries | `infra/observation_snapshots.py:598` samples the actual clock; `:601` attests scope `observation_snapshots` before INSERT. | `:591` checks the original identity before INSERT, preventing `sqlite_sequence` increments on exact duplicates. `:471` skips an empty seal without sampling/updating the clock. |
| Market evidence | `infra/observation_snapshots.py:524` / `:525` sample and attest the same `observation_snapshots` scope, after ancestry/dedup checks. | Existing post-COMMIT seal observes that same durable fence; regression leaves the source committed but invisible. |
| Hypothesis sets | `infra/scenario_store.py:1340` / `:1341` sample and attest `hypothesis_sets` inside the original set-CAS transaction. | Existing `:1309` seal uses the same scope. Exact sealed retry samples no new clock. |
| Entry-declaration withdrawals | `infra/scenario_store.py:1812` samples; `:1814` attests `entry_declaration_withdrawals` before the original INSERT. | `:1856` attests the actual seal clock in the same scope, preserving the existing per-row source-time check. |
| Entry evidence / intent CAS | `infra/scenario_store.py:2157` samples; `:2160` attests `entry_evidence` before the original archive INSERT within the leg/outbox transaction. | `:2228` attests the actual seal clock in the same scope. Existing archive retries/CAS losses do not acquire new source timestamps. |

No checkpoint attests a source-event time, availability time, or `max(...)` floor. A later seal failure preserves the **committed source observation**, while a source-transaction failure rolls that observation back with all source changes. No-op tests compare complete logical SQLite dumps, including sequences and clock tables.

Evidence: [scoped source delta](cash_causality_evidence/observation_scenario_c1_fix/source.delta.patch), [pre-edit two-source snapshot](cash_causality_evidence/observation_scenario_c1_fix/before.zip), [post-edit source/test snapshot](cash_causality_evidence/observation_scenario_c1_fix/after.zip), [hashes and function lines](cash_causality_evidence/observation_scenario_c1_fix/manifest.json). Post-edit snapshot: **2026-09-11 15:04:32 UTC**.

**Permanent cases** are in `tests/auto_trade/infra/test_causal_clock_regression.py`: public source→regressed seal→descendant→reopen for summary/market/hypothesis (`:57`), zero-clock exact retries (`:95`), source INSERT rollback (`:106`), event-floor separation (`:123`), entry evidence and withdrawal source/seal/reopen (`:138`, `:162`), and the effect cases below. Eighteen cases passed together; the subsequently added correction replay clock-call case (`:362`) passed separately. No performance, live execution or model independence claim is attached to these tests.

**Effect read-only re-review.** `infra/effect_store.py:6118` now records an actual physical observation with the source transaction. New transitions attest the sampled physical value at `:5956`, exact funding at `:7332`, order facts at `:11433`, and the existing fill path at `:10339`. The original effect C1 counterexample now raises `ValueError("...regressed...")` during `_active_stop` preparation, before a descendant can be written. The corrected permanent case at `test_causal_clock_regression.py:223` verifies complete rollback, NULL fill visibility, zero historical campaign inventory, and the same empty historical cutoff after reopening and recovering at +25s.

The lead's C2 correction at `effect_store.py:10195` appends `funding-close-correction:<event_id>` inside the account-close transaction. Its digest includes the exact reversed `(settlement_grid, source_digest, amount)` list (`:10199`), and availability/physical-write clocks come from the correction receipt, not the older settlement. Both ±3 cases now yield account and campaign cash **-1.515**, within floating-point precision. Permanent cases verify one correction after duplicate delivery and reopening (`:277`), correction INSERT failure rolling back account position/cash/fence (`:334`), and exact duplicate correction using only the pre-existing seal clock call with no new source attestation or DB change (`:362`). These bounded C1-effect/C2 candidates are **accepted-remediated in this read-only re-review**.

The original SQL-seal-failure probe's `last_observed < at` expectation was obsolete after C1: a committed physical source observation must persist as **`last_observed == at`**, even when the later seal fails. The corrected permanent assertion at `test_causal_clock_regression.py:312` requires that equality **and** NULL raw/cash seals, old historical totals, and visibility only at the subsequent recovery instant. The original failing receipt/probe were not edited; [corrected copy](cash_causality_evidence/test_cash_review_corrected.py) changes only that expectation and delegates the early-rejection case to the permanent PIT oracle.

**Executed validation:**

| Command scope (all `python -B -m pytest -o addopts= -q -p no:cacheprovider`, isolated basetemp) | Result | Evidence |
|---|---|---|
| Original probe `-k source_clock_forward_then_regresses_inside_seal` | 2 passed, 13 deselected | [output](cash_causality_evidence/observation_scenario_c1_fix/market-hyp-fixed.txt) |
| New regression file + `test_decision_causality.py`, `test_observation_snapshots.py`, `test_scenario_store.py`, `test_entry_evidence.py` | 301 passed, 1 failed, 12.93s | [output](cash_causality_evidence/observation_scenario_c1_fix/observation-scenario-fix.txt) |
| New regression file, after adding effect correction/recovery cases | 18 passed, 2.14s | [output](cash_causality_evidence/observation_scenario_c1_fix/causal-permanent.txt) |
| Later `::test_effect_correction_replay_calls_only_existing_seal_clock` | 1 passed, 1.18s | [output](cash_causality_evidence/observation_scenario_c1_fix/clockcalls.txt) |
| Preserved corrected 15-case probe | 15 passed, 1.95s | [output](cash_causality_evidence/observation_scenario_c1_fix/corrected15.txt) |
| Full `test_effect_store.py`, `test_trade_campaign_ledger.py`, `test_funding_accrual.py`, `test_shadow_account_ledger.py`, `test_cash_path_store.py` | 162 passed, 18.18s | [output](cash_causality_evidence/observation_scenario_c1_fix/effect-full.txt) |

**Remaining test adjustment for the lead:** `tests/auto_trade/infra/test_observation_snapshots.py:512` expects three clock calls, including an empty startup seal. New behavior deliberately produces two calls (source write and nonempty post-COMMIT seal), both still under the write fence. The assertion fails `2 == 3`; the desired adjustment is `assert len(checks) == 2` with the comment changed accordingly, retaining all lock and PIT assertions. That file was outside this auditor's explicit allowed edit list and was not modified. All other 301 assertions/cases in that run passed; the whole suite is not reported green.

**Handoff:** authored observation/scenario C1 code is ready for the lead's independent-context review and rerun, not independently self-cleared. The original C1/C2 failures and every subsequent receipt are retained. No Phase status or lead-owned implementation was changed by this auditor.

### 2026-09-12 root review and permanent regression handoff

The subsequent root review accepted and reproduced **R1 S0 candidate physical receipt, R2 S1 legacy alias absence/newness, and R3 S1 actual order/reservation completion time**. The lead's three corrections now pass the preserved counterexamples. Eleven cases were promoted into `tests/auto_trade/infra/test_campaign_root_lifecycle.py` without production edits or bundle-ZIP dependencies; the original root cases plus promoted cases and both retained probe files produced **28 passed in 6.44s**. Exact source lines, opposing guards, original failures, corrections, test ownership and remaining uncertainties are in [root_causality_review.md](root_causality_review.md). The earlier 554-pass run predates these findings. Same model / separate context; no model-independence or whole-system clearance is claimed.
