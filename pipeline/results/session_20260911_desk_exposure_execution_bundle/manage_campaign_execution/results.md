# Campaign execution QA handoff — 2026-09-13

Implemented only `tests/auto_trade/app/test_manage_campaign_execution.py`. No production, other tests, scripts, PHASE or planning files were edited by this role. One process at a time; temporary SQLite fixtures only. No replay, background runtime, network, browser, model service or delegated agents. These tests were written and verified by this QA role; they are **not independently self-cleared or model-independent review**. Lead owns final review/integration.

## Executed verification

```powershell
python -m pytest tests/auto_trade/app/test_manage_campaign_execution.py -o addopts= -q --tb=short --basetemp=.tmp/dx-cash-audit/manage-campaign-final-v3
```

**21 passed in 38.20s**, exact output: [final-third.txt](final-third.txt). The before/after stream hashes are [final-third-source-before.json](final-third-source-before.json) and [final-third-source-after.json](final-third-source-after.json). `infra/exposure_targets.py` changed during this run; the other seven tracked files did not. This is not a frozen-source run or validation of later K/lead edits.

After that run, the urgent-cancellation fixture was corrected from `KILL_EXIT_REQUIRED` (actually P1) to `LIQUIDATION_IMMINENT` (actually P0). Only that selected case required rechecking: `-k 'campaign_cancel and p0'`, **1 passed, 20 deselected in 2.77s**, [p0-actual.txt](p0-actual.txt). The final file therefore has a full 21-case receipt plus the one changed case's receipt, not a claim that the unchanged full-run test hash is the final file. Final hashes: [handoff-source.json](handoff-source.json).

Earlier verification, including every failed attempt, remains in this directory. In particular [final-first.txt](final-first.txt) is 19 passed/1 failed; [final-second.txt](final-second.txt) is 19 passed/2 failed. Those are test-contract/fixture mistakes described below, not silently replaced green receipts.

## Actual test boundaries

All locations below are repository-relative; line numbers identify the inspected final test/source.

| Contract | Permanent test evidence |
| --- | --- |
| Real plural allocator, journal, 06 approval and effect ADD; exact allocation/distribution/parent/intent/quantity binding, full residual protection | `tests/auto_trade/app/test_manage_campaign_execution.py:177` |
| Filled ADD duplicate and reconstructed dispatcher/journal cannot repeat cash or fill | Same file `:224` |
| Unfilled committed ADD: new receipt/frame with identical market content cannot renew ADD; changed actual mark content is a positive control that fills | Same file `:238` |
| Missing, zero or foreign allocation binding cannot fall back to an individual solve | Same file `:272` |
| Actual ADD fill creates protection debt; real protection repair precedes allocation; evidence failure retains successful protection; advancing physical clock produces later portfolio/source/write/seal timestamps | Same file `:330` |
| Absolute reduce, repeated same Q target, later smaller target; exact economic invariance on repeat; residual stop armed before superseding old protection | Same file `:384` |
| Actual competing fill races capture or commit; source CAS / current version prevents stale ADD | Same file `:422` |
| Journal source commit followed by seal failure cannot dispatch; reopening/recovery preserves original written_at and never creates old-cutoff visibility | Same file `:449` |
| Actual claimed/prepared ordinary campaign REDUCE is cancelled by the exact newer target; restart cannot refill or re-cancel a denied exit | Same file `:508` |
| Cancellation uses actual indexed identity/physical owner; whole-history trace read is made a failing sentinel during the successful cancel | Same file `:508`; source `app/manage_execution.py:1777`, `infra/effect_store.py:11145` |
| Normal noncampaign exit, actual P0 exit and target drift are refused; already settled market partial is absent from executable pending; actual fill after journal commit causes parent-change refusal | Same file `:542` |
| Actual passive ENTRY accept -> partial fill -> interim stop; campaign cancellation latches request while tape coverage is behind; restart keeps executable residual, reservation risk and economic rows | Same file `:599`, `:646` |
| Actual TIGHTEN changes the stop but not physical quantity/version; retaining that directive cannot suppress a later campaign P1 FULL_EXIT; actual final fill closes the whole parent | Same file `:683` |

The economic oracle (`:137`) compares all rows in shadow positions/fills, campaign cash events and risk reservations, plus actual cash/fee/funding totals. It excludes only the portfolio reducer's valuation metadata (`last_equity`, `last_reduced_at`), whose benign changes were isolated in [account-oracle-diff.txt](account-oracle-diff.txt). Same-target assertions were not weakened to tolerate tiny fills or cash events.

## Findings classification

**Accepted S1 — numerical dust became a real economic effect; current bounded regression passes after lead fix.** Original Q `0.078`, first target Q `0.0468`; first actual reduce left `0.04680000000000001`. Repeating the same target created and filled `7.105427357601002e-18` quantity. Original fill row records realized PnL `-5.968630034657656e-17`, allocated entry fee `2.2739996587972655e-16`, net PnL `-2.870862662263031e-16`. Exact qualification: this fixture's new exit `fee_quote` was zero; the nonzero fee field was allocation of the existing entry fee. Evidence: [dust-reduce-first.json](dust-reduce-first.json), [protection-first.txt](protection-first.txt), streamed original DB/test/source archive [dust-reduce-original.zip](dust-reduce-original.zip). Lead's minimal source fix is in `00_auto_trade/src/auto_trade/risk/joint_allocation.py:2034`, ULP tolerance `:2074`. The unchanged no-economic-change oracle now passes, and the subsequent materially smaller target still executes.

**Accepted S1 — cancelled REDUCE was retained as pending and a reconstructed dispatcher tried cancelling it again; current regression passes.** The initial successful cancel left outbox DENIED. The subsequent actual journal nevertheless captured the same order as pending REDUCE and emitted another cancellation, ending in `ApprovalConflict: campaign reduce cancellation requires reconciliation`. Original evidence is preserved in [cancel-reduce-first.txt](cancel-reduce-first.txt), [cancel-restart-original.json](cancel-restart-original.json), and [cancel-restart-original.zip](cancel-restart-original.zip). The current source excludes DENIED/TERMINAL outbox rows at `00_auto_trade/src/auto_trade/infra/exposure_targets.py:210`. Its `:222` also follows the existing synchronous-partial state contract instead of counting settled taker residual as executable R. Current actual cancel/restart and settled-partial regressions pass. Final disposition remains lead-owned; no production fix was made here.

**Accepted lead/B S1 — a normal protection directive must not suppress a campaign hard exit; positive actual consumer oracle passes.** Lead supplied the original finding; this role does not claim a separate pre-fix reproduction. Current `00_auto_trade/src/auto_trade/app/manage_execution.py:1808` no longer treats any normal directive as evidence of an executed exit. Test `:683` actually tightens 62000 -> 63000, asserts unchanged quantity/version and retained directive, then commits/dispatched P1 FULL_EXIT and verifies the final physical fill. The minimal source correction is already present; preserve the current-version/closed-parent check.

**Rejected as production findings — corrected fixture/oracle errors.** (1) Comparing portfolio read metadata to cash invariance; (2) expecting a frame-only registry replacement at the same watermark; (3) delivering a static old book receipt on a later positive-control ADD; (4) seal-recovery assertions accidentally appended to another test, causing NameError; (5) an unsupported passive ADD fixture, explicitly rejected by `execute/models.py:445`, replaced by real passive ENTRY; (6) reading a nonexistent `ExecutionTraceV1.projection` instead of the real projection reader; (7) describing a settled market partial as outbox TERMINAL: actual state is CLAIMED + PARTIALLY_FILLED and executable classification belongs to `_PENDING_EXIT_SCHEMA`; (8) acquiring a second lease inside the fill race, which masked parent validation with a stale-fencing error. Corrected race uses one valid lease and reaches `ApprovalConflict: campaign cancellation parent changed` ([fill-cancel-fixed.txt](fill-cancel-fixed.txt)). None was addressed by changing production or allowing economic drift.

## Limits and handoff

- Each nonempty joint run here uses one actual campaign/root. The all-root commit barrier and cross-root ADD-last order are source-inspected at `app/manage_execution.py:1756`, but multi-root execution is not independently demonstrated by this file.
- `_declared_target_allocator` (`test_manage_campaign_execution.py:297`) calls the actual gate and captures/publishes actual typed targets, then explicitly supplies desired lower/retained quantity. No physical quantity is inserted by SQL. This tests reduction/cancellation consumers; it does not prove that the original gate autonomously chooses those targets, or clear K's evolving desired-target producer contract.
- Market plans/calibration and passive route-cost statistics are explicit synthetic inputs. SQLite journals, actual gate/06, source clocks/seals, ownership, public effect mutations, fills, tape reconciliation and protection are real. Restart means reconstructed Python pipeline/journal/store handles over durable SQLite, not a new OS process.
- No performance, historical replay speedup, live economics, full-universe risk, or model-independence claim. No broad suite was run.
- Lead should review the final test file and rerun this bounded module after the current app/risk/store/gate merge. Source hashes intentionally expose the in-flight change rather than present this receipt as final-source certification.
