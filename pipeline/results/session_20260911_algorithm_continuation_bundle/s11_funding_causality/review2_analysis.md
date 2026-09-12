# S11 independent QA continuation — baseline analysis

Status: **WAITING_FOR_LEAD_FINAL_FIX_PIN**. No final green probe has run. Source/tests and owner PHASE/PLAN are read-only in this QA lane. Only `s11_funding_causality/review2_*` evidence is owned here; TEMP SQLite is the sole authorized database.

## Accepted finding and bounded impact

**S0 / accepted / reproduced on the prior baseline:** future funding source time can replace a causal representative in its 8h grid, affect the default 20-sample funding percentile, and fire the pure `funding_crowding` factor prematurely.

Baseline source pin: `qa_pin.json` → `s11_snapshot_semantics/author_green_canonical_final/source.zip`, SHA256 `535f2a44958eee29064221d7fe7c70e2a73ddafa6929bcc9d2e8e9ea563185c9`. The references below describe that baseline and the production source read during continuation, before a final fix pin; they are not claims about a later revision.

- Capture deliberately accepts source time through `available_at + 1s`: `00_auto_trade/src/auto_trade/infra/flow_observations.py:197`–203. Capture tolerance alone is not decision permission.
- Atomic funding query selects `MAX(observed_at)` within each grid before returning a grid timestamp: `infra/flow_observations.py:319`–343, 359–376. The source upper bound was `as_of + tolerance` at line 343; the grid timestamp hides that future lead.
- Legacy `funding_settlements` repeats this source ceiling at `infra/flow_observations.py:442`–481, specifically line 477.
- Reader consumes the grouped series at `app/flow_reader.py:454`–463; `_event_epoch_is_fresh` accepted negative age at line 373. Unlike raw OI/taker source timestamps, filtering a funding **grid** after grouping cannot recover the displaced causal prior.
- Rank reaches the real pure factor at `manage/flow_facts.py:378`–394 and its measured/unevaluable state at 471–500. No order, manage tick, settlement cash path, bot or collector was executed by these probes. Live incidents, realized loss, S12 input reachability and economic effect are outside the proven impact.

## Existing evidence read (compact, no hash dump)

`initial_probe.py/json`: actual TEMP store → default reader → pure factor; source lead +0.5s; control rank 0.05 / not_fired, premature rank 1.0 / fired, rank 1.0 / fired becomes legitimate at source equality. Five source hashes unchanged.

`qa_probe.py`, `qa_raw.json`, `qa_pin.json`: five scenario groups completed, 19 TEMP databases, 329 frozen Python files unchanged, 15 prior artifacts sealed, zero forbidden attempts, thread set unchanged. **Completion means successful counterexample reproduction, not green implementation.** An independent calendar-grid/raw-row oracle was compared with real reader/factor output.

| Existing QA axis | Actual baseline result | Disposition |
|---|---|---|
| Same current grid, negative or zero prior, future +0.375s | Expected 0.05/not_fired; actual 1/fired; equality becomes valid | Accepted S0 variants |
| 00/08/16 UTC, immediately before boundary | Future next-grid sample enters before its source | Same S0 |
| 00/08/16 UTC, equality vs +1 microsecond | Equality valid; future can manufacture a 20th sample from 19 causal grids | Same S0; min-n is not causal protection |
| Capture skew 0, 1 microsecond, 1s, >1s | Zero valid; positive admitted skew leaks; beyond capture ceiling rejected | Same S0; retain capture contract |
| Availability after as_of | Excluded until availability; source still future at availability then leaks | Independent ceilings required |
| Whole-store OI/taker/mark comparison | OI/taker future rows reach store response, but reader metrics/counts/digests remain unchanged; funding changes | No proven same downstream leak for inspected OI/taker reader route |
| Forged windows | Future current metadata accepted; impossible future-grid/causal-metadata fixture can also rank | Future-current reader defense justified; inconsistent forged metadata alone is not a proven production route |

`author_temp_red_validated`: pytest 13 tests, 7 failures, 0 errors/skips, exit 1; 663 main source/test hashes unchanged; TEMP source drift 0; 12 TEMP SQLite paths, write/SQLite and network/process/thread guards active. Failures reach both source-cutoff prior/no-prior scenarios, default reader/factor after reopen, future-only evidence contribution, and reader future-current metadata. This is red evidence only.

## Independent final oracle contract

Filter raw rows by **observation <= as_of AND availability <= as_of AND actual funding source <= as_of**, retaining configured window lower bounds; only then choose the latest observation per calendar 8h grid. Compare both store APIs and current source/availability metadata against that oracle. At default min-n20, rank/factor and funding evidence count/raw/center/scale/digest must derive from the same selected rows. Source equality is inclusive. A future-only dataset yields no sample/digest contribution; stale causal prior remains stale despite a future fresh candidate; once both source and availability arrive, the retained candidate becomes visible without recollection.

Final TEMP scenarios must cover current bucket replacement, stale prior plus future, no causal prior, 8h rollover, availability-late ordering, reopen, and forged future-current metadata. Do not run against mutable main or infer green from source appearance. Wait for lead-designated final immutable fix pin, verify archive hash and imported paths, run the oracle, then bind the report to that pin. S11 family completion and overall suite green remain lead-owned.
