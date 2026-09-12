# Root causality review — bounded final handoff

The lead accepted **R1 S0, R2 S1 and R3 S1**. All three preserved counterexamples now pass against the corrected source. This reviewer promoted 11 regression cases into `tests/auto_trade/infra/test_campaign_root_lifecycle.py`; its 18 cases plus the 10 preserved audit cases passed together: **28 passed in 6.44s**. [Executed output](root_causality_review/permanent-first.txt).

Final handoff recheck: the promoted file, both audit probes, and all ten inspected production files still match `root_causality_review/final_manifest.json`. The lead's separate root/app integration receipt records **249 passed in 196.44s** across the lead-reported eight suites. [Receipt](verification/root_app_final_integration.txt). That receipt was read, not rerun by this reviewer; its 249 cases are not added to the 28-case count as independent coverage. Initial failure outputs and source ZIPs remain intact.

This is a same-model, separate-context review using two lenses: causal receipt/seal/recovery and economic root ownership/succession/no reset. It is not model-independent review or whole-system clearance. The newly authored permanent tests have not been independently reviewed by their author. The reported 554-pass run predates these findings and is not final evidence.

Scope: `infra/trade_campaign_ledger.py` root resolve/bind/capacity/succession; `infra/scenario_store.py` candidate receipts, episode archive/sealer and prune integration; `scenario/materializer.py` / `scenario/models.py` closed setup source; `risk/engine.py` source alias checks. Supporting effect producers and target visibility guards were read. No production source, PHASE, runtime, frozen S12 process/folder, or target owner files were changed during this review. Temporary databases stayed under `.tmp/dx-cash-audit`; no network, Ollama, extra agents or broad suite was run.

## Accepted findings and actual code opposition

### R1 — S0 — accepted, counterexample remediated

**Fault:** raw `ScenarioCandidate.created_at` was treated as enough evidence for a new root. A candidate with event time T, physically written at T+20, obtained `availability="new"` at T+5. The configured physical clock was sampled zero times. This used public scenario/effect store APIs, not fabricated SQLite source rows. [Original two failures](root_causality_review/probe-first.txt), case `test_backdated_candidate_receipt_is_not_past_new_root`.

**Actual original code:** `00_auto_trade/src/auto_trade/infra/trade_campaign_ledger.py:247` checked only candidate event time; `:261` allowed a new root when no owner alias existed. These line numbers refer to [review_start.zip](root_causality_review/review_start.zip), ledger SHA256 `d14c81c48751f51e5bd5d403f2c42867a9b18ff4311830e2e9433c0088b654fc`. Opposing code did check effect visibility and candidate event time; neither established the candidate's physical receipt.

**Minimal fix now present:** `infra/scenario_store.py:1776` samples the actual source clock, `:1778` attests `scenario_candidates` inside the original INSERT transaction, and `:1784` stores the immutable receipt. The receipt's eligibility floor may include candidate event time; the durable physical fence attests only the actual clock sample. `:1147` seals pending receipts at recovery time. `infra/trade_campaign_ledger.py:142` checks exact sealed receipt/legacy proof; `:302` rejects an unavailable candidate. GET does not invent a receipt.

**After:** physical clock samples changed 0→2 and the T+5 public capacity changed `new`→`unavailable`. A later reopen still leaves that old cutoff unavailable. Permanent case: `tests/auto_trade/infra/test_campaign_root_lifecycle.py:199`; additional source/failure cases at `:289`, `:311`, `:327`, `:345`.

### R2 — S1 — accepted, counterexample remediated

**Fault:** absence of `campaign_scenario_aliases_v1` metadata was interpreted as a brand-new owner/root. A same-source geometry refresh returned `new`, B=NULL and zero used amounts while the original B=10 root remained in the database. Original resolver fixture deliberately seeded the legacy root/alias boundary; it is not claimed as a full execution lifecycle. [Original output](root_causality_review/probe-first.txt), case `test_absent_legacy_alias_does_not_prove_new_budget`.

**Actual original code:** `infra/trade_campaign_ledger.py:261` in `review_start.zip` returned fresh when alias lookup found nothing. Opposing code correctly retained an aliased same-source root, but legacy rows had no alias to enter that branch. `risk/joint_allocation.py` chooses current policy budget for `new`, so the false classification can replenish an older capped budget.

**Stronger producer check:** the audit executed the actual preserved pre-alias `bind_campaign_order` function against temporary SQLite through public prepare. It produced an alias-free B=100 campaign without deleting/fabricating its root. After the correction, public capacity retains B=100 and remaining cash stays 100 even when current policy budget is 200. [Output](root_causality_review/probe-after-receipt.txt), `ACTUAL_PRIOR_PRODUCER`. The earlier [harness failure](root_causality_review/probe-prior-producer.txt) used an incorrect portfolio-version read; it is retained and is not counted as a product finding.

**Minimal fix now present:** `infra/trade_campaign_ledger.py:316` examines alias-free legacy campaigns, uses the exact origin scenario to retrieve owner evidence, and at `:324` / `:328` refuses unknown or ambiguous provenance. A matched root retains its original B. It does not mint an alias on read. Permanent migration fixtures preserve the actual prepared root/approval and remove only metadata absent from the old schema; they have no bundle-ZIP dependency. They test both retained origin evidence (known old B) and absent origin evidence (unavailable). Case: `tests/auto_trade/infra/test_campaign_root_lifecycle.py:220`.

### R3 — S1 — accepted, counterexample remediated

**Fault:** completion proof checked terminal order/reservation status but did not include their actual resolution timestamps in `closed_at`. Public operations produced leg invalidation T+2, new setup T+3, order denial/reservation release T+4, and query T+6. The result granted a successor with `closed_at=T+2` and `availability="new"`. The durable effect/approval/reservation transitions all had available/written/visible times T+4. [Original reproduction/output](root_causality_review/probe-order-completion.txt).

**Actual original code:** `infra/trade_campaign_ledger.py:227`–`:237` in [receipt_fix_review.zip](root_causality_review/receipt_fix_review.zip), SHA256 `5f5c5fe27d18f689bfc5d6d62f7108cc21c3fcfc584d0c1a8afd2f30077c9c9d`. Opposing guards established current terminal status, no unreleased reservation, and current visibility. They did not prove that setup occurred after the last resolution. The first [boundary run](root_causality_review/probe-boundaries-first.txt) stopped at the fixture's reservation-expiry reason before this oracle; the corrected in-TTL reproduction above is the actual finding.

**Minimal fix now present:** `infra/trade_campaign_ledger.py:197` rejects unavailable runtime state; `:242` reads durable terminal order/reservation facts using actual `available_at, transition_id` fields, `:249` requires seals/cutoff validity, and `:251` includes those times in `closed_at`. `:340` retains strict `closed_at < new_setup_at`. The archive receipt proves eligibility, not episode completion time.

**After:** permanent cases at `tests/auto_trade/infra/test_campaign_root_lifecycle.py:255` assert setup before or exactly at T+4 keeps the old root; setup T+5 obtains a successor, with `closed_at=T+4` even though archive publication occurs T+6. Both raw resolver and public capacity agree. The original R3 probe also passes unchanged. The lead's initial SQL-field typo failure remains in [root_terminal_time.txt](verification/root_terminal_time.txt); its corrected 17-case result is [root_terminal_time_after.txt](verification/root_terminal_time_after.txt).

## Rejected candidates / controls

- **Archive receipt must be counted as economic closure time — rejected.** The retained archive counterexample and the permanent T+5 setup/T+6 archive case prove the distinction: publication gates eligibility, while actual lifecycle/cash/terminal facts determine completion. Folding the cleanup receipt into `closed_at` would reject a legitimate successor.
- **Exact candidate retries/reads mutate receipts or advance clocks — rejected in tested paths.** Complete logical SQLite dumps, including sequence and clock tables, remain identical; clock callbacks fail the test if invoked. A raw capacity read also succeeds with SQLite `query_only=ON`.
- **Source INSERT failure leaves an advanced clock or partial candidate — rejected in tested paths.** Faults at receipt INSERT and later leg INSERT both restore the complete prior dump. Seal UPDATE failure instead preserves committed source clock/row with NULL visibility; regressed recovery raises, and later reopen cannot make the earlier cutoff visible.
- **Funding NULL bypass in the current declared schema — rejected by source inspection.** `infra/effect_store.py:1328` declares `funding_complete INTEGER NOT NULL DEFAULT 0`; `:11039` changes the current projection to 1 after reconciliation. The root veto at `infra/trade_campaign_ledger.py:261` rejects non-1 closing fills. This is schema/producer opposition, not a separately executed funding completion lifecycle in this turn.
- **An explicit campaign spec can replace an actual candidate's canonical root — rejected in the inspected binding path.** The canonical resolver is rerun for a real candidate and conflicts reject; the existing permanent case at `test_campaign_root_lifecycle.py:175` passed. Source alias comparison at `risk/engine.py:375` requires the exact current intent scenario/thesis pair before using canonical root sizing.

## Uncertain / verification limits

- Exact legacy `entry_evidence` fallback and ambiguous multiple legacy roots were read but not independently fault-injected here. The promoted migration cases cover retained candidate receipt and absent origin evidence; the archived prior-producer probe adds the actual pre-alias binding path.
- Late funding **coverage/economics completion with no new campaign cash event** was not exercised as a root-freshness oracle. `_completed_root_proof` checks the current funding-complete projection but does not directly include economics-revision/coverage receipt times in `closed_at`. Runtime visibility rejects future/unsealed effect state, but whether that is sufficient for fresh setup ordering in this no-cash-delta case remains **uncertain**; do not treat the three finding closures as proof of this path.
- Partial fills, multi-parent/cancel races and the three cleanup entry points received source review, not an exhaustive new interleaving/fault matrix. Existing cash/physical-parent checks are not evidence of every race.
- `scenario/materializer.py:60` and `:577`, `scenario/models.py:572`, and the actual market-view source producer were traced. Cross-frame source mixing was not reproduced through the production snapshot assembly. Target-store/gate ownership remains with K; this review is not cross-boundary target approval clearance.
- S06 follow-up receipt now records **2 passed, 30 deselected in 141.32s** in an isolated frozen local snapshot: [output](s06_acceleration/oracle_20260911T161222Z/result.txt), [frozen manifest result](s06_acceleration/frozen_oracle_result.json). The bounded checks are native spawn fixture equality/errors and nonempty traded-run equality for the index change; the freeze driver records 695 unchanged files. This supersedes the earlier source-hash/run_id mismatch for those two checks only. It is not a historical-dataset or whole-replay acceleration measurement. No replay was started and no S06 layer/SSOT document was changed during this handoff.

## Execution and ownership evidence

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
python -m pytest -o addopts='' -q --tb=short -p no:cacheprovider tests/auto_trade/infra/test_campaign_root_lifecycle.py pipeline/results/session_20260911_desk_exposure_execution_bundle/root_causality_review/test_root_refute.py pipeline/results/session_20260911_desk_exposure_execution_bundle/root_causality_review/test_root_boundaries.py --basetemp=.tmp/dx-cash-audit/root-permanent-first
```

Result: **28 passed in 6.44s**. `git diff --check -- tests/auto_trade/infra/test_campaign_root_lifecycle.py` reported no errors. No broad tests were repeated.

Only production-scope change by this reviewer at the final promotion stage: **none**. Permanent test change: `tests/auto_trade/infra/test_campaign_root_lifecycle.py` imports, two shared read helpers, seven new test functions / eleven parametrized cases, reusing `prepared/query/refreshed`. Original probe outputs are retained. [Pre-promotion source/test snapshot](root_causality_review/terminal_fix_before_promotion.zip), [snapshot hashes](root_causality_review/terminal_fix_before_promotion.json), [final manifest](root_causality_review/final_manifest.json), [test delta](root_causality_review/permanent_tests.patch). Ten inspected production files had no hash changes during the promoted regression run.

This closes the assigned review/promotion work, with the uncertainty above explicitly retained for the lead. It does not clear the author's earlier C1 source implementation independently or certify the complete DX00–DX09 system.
