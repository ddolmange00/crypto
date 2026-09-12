# S11 funding causality — independent QA final handoff

**PASS on the lead-designated frozen candidate. Ready for lead handoff; no additional accepted finding and no further implementation requested by this QA lane.** This report supersedes the waiting status in `review2_analysis.md`, which remains as pre-fix analysis evidence.

Verified at `2026-09-11T06:58:46Z` using Python 3.12 (`C:/Users/ddolm/AppData/Local/Programs/Python/Python312/python.exe`). No dependencies were installed.

## Candidate and evidence binding

- Candidate: `lead_green/source.zip`; SHA256 `774012366cd25ac74d5cc856e30ca8f6dfcb8f53bf0b35ccd88c9bae1efdbc68`, independently verified before extraction.
- Designation: `review2_pin.json`. Imports of store, reader and factor were asserted under the isolated extracted TEMP source root.
- Probe: `review2_probe.py`; output: `review2_green.json`; output SHA256 `8bf677ee40fe1ed92b6c47401b2e1c93d2accc2413fe21d549d08034c4df415e`. Output also records the exact probe/pin hashes, cases, comparisons, TEMP database paths and audit result.
- Independently executed: **21 actual TEMP SQLite databases, 121 as-of observations, 1,641 oracle comparisons/isolation checks, 0 failures, exit 0**. These are check counts, not a claim of 1,641 pytest tests.
- All **663 archived files** unchanged after execution; **25 prior evidence artifacts** unchanged; zero prohibited network/process/thread attempts; thread set unchanged. Mutable lead logs were not treated as immutable old evidence.

Command executed from the repository root:

```powershell
python -B pipeline/results/session_20260911_algorithm_continuation_bundle/s11_funding_causality/review2_probe.py --pin pipeline/results/session_20260911_algorithm_continuation_bundle/s11_funding_causality/review2_pin.json
```

The output is exclusive-create to preserve old artifacts. This recorded command has already run; do not rerun it over the existing output.

## Verified implementation and oracle

All source references in this section refer to files **inside the pinned ZIP**, under `00_auto_trade/src/auto_trade/`.

1. `infra/flow_observations.py:335`–346: atomic funding query strictly bounds actual source time by `as_of` before `GROUP BY grid` and `MAX(observed_at)` choose the representative. A future candidate therefore cannot discard a valid prior in the same grid.
2. `infra/flow_observations.py:472`–483: the legacy funding API applies the same strict source cutoff before grouping.
3. `app/flow_reader.py:365`–371: freshness requires nonnegative source age. `app/flow_reader.py:453`–472 additionally removes a future current representative whose grid looks old, filters future grid entries, and leaves the factor unevaluable rather than inventing the predecessor's actual source clock.
4. `manage/flow_facts.py:378`–394 and 471–500: the actual default percentile reaches the pure `funding_crowding` predicate/state. This consumer was exercised without executing a manage tick or any order path.

The oracle operates on declared raw inserted rows, independently applies observation/availability/source cutoffs, groups by UTC calendar 8h boundaries, selects latest observation per grid, and calculates percentile by decimal comparisons and an exact rational count. It compares both store API series, selected current source, availability, default min-n20 rank, real factor state, evidence counts/raw/center/scale/digest. SQLite row counts also match the submitted datasets.

| Verified boundary | Result on fixed candidate |
|---|---|
| Current grid; negative and zero causal prior | Rank remains 0.05/not_fired before future source; rank becomes 1/fired at source equality. Whole reader output at the original as-of stays identical after inserting the future candidate. |
| Stale prior plus future fresh candidate | Remains unevaluable/stale_current with 20 causal samples until the actual new source arrives. |
| No causal prior; empty or 19-sample history | Future row adds no sample, raw value or digest contribution; empty case remains missing_current. Later visibility obeys min-n. |
| UTC 00/08/16 rollover, before/equal/after by 1 microsecond | No premature next-grid sample or manufactured 20th sample; equality is inclusive. |
| Source offset 0, 1 microsecond, 0.5s and 1s | Capture still admits tolerated skew; decision statistics do not consume a positive source lead. |
| Availability later than source, earlier than source, or source already causal | Inclusion waits for both independent ceilings; no rewrite/recollection needed. |
| SQLite close/reopen at original and later as-of | Same oracle-conforming series, rank, metadata and factor state. |
| Injected old grid with future current metadata | Rank remains unavailable; future representative excluded from count/raw/digest, with no invented prior current timestamp. |
| Injected inconsistent future grid with causal metadata | Future grid excluded; 19 remaining samples cannot satisfy min-n20. This is a defensive fixture, not an asserted reachable production defect. |

## Baseline contrast and handoff boundary

Accepted S0 is resolved **within this pinned, bounded funding store → reader → pure factor path**. Original `initial_probe.json` and `qa_raw.json` remain preserved: they showed rank 0.05 → 1 and premature factor fire from a future source in an old-looking 8h grid. No claim is made that those baseline artifacts were green.

Separately inspected lead JUnit evidence: `lead_expanded_red/junit.xml` records **50 tests: 14 failed, 36 passed, 0 errors/skips**; `lead_green/junit.xml` records **97 tests passed, 0 failures/errors/skips**. These are lead-run tests, not additional tests executed by this QA agent.

This lane wrote only `review2_*` evidence and isolated TEMP artifacts. Production source/tests, PHASE/PLAN, prior QA/author evidence, operating databases, bot/collector, environment and credentials were not modified by this lane. Operating DBs were not opened or queried; SQLite access was audited to the task TEMP root. No operational DB mtime claim is made because operating-state inspection was outside authorization.

The session can stop after lead's current funding-fix closure and handoff. Full-suite/integration release decisions, mutable-main binding, S12 historical reachability/economics, funding settlement cash semantics and remaining S11 family work remain lead-owned; this report does not expand or complete those tasks.
