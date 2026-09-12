# ScenarioStore execution declaration withdrawal — worker handoff

Status: implemented and self-verified; the two owned files are frozen for lead integration / independent review. This is a store-only result, not a whole-engine or economic-effect claim.

## Exact shared API

```python
entry_declaration_denial(
    connection: sqlite3.Connection, scenario_id: str, *, decision_as_of: datetime,
) -> str | None

SqliteScenarioStore.read_entry_declaration_denial(
    self, scenario_id: str, *, decision_as_of: datetime,
) -> str | None
```

The module helper uses the caller's connection/transaction without commit, rollback, migration, legacy backfill, or row-factory mutation. The caller owns the execution write fence. Missing table/row returns `None`. An existing record is validated before any result: original/proposed raw JSON hashes, original/proposed semantic and v4 geometry hashes, identities/owner, schema, source ordering and physical clocks. Corruption raises `ValueError`; database lock/I/O errors propagate. Unsealed returns `entry_declaration_unsealed`; decision before either recorded or visible returns `entry_declaration_clock_stale`; otherwise `intent_semantic_stale`. This is a **current execution guard**, not a historical query that filters away future withdrawals.

## Implementation / integration contract

- `entry_declaration_withdrawals` is additive in the existing SQLite DB: one permanent row per original scenario ID; no foreign key to reapable sources. Separate exact original/proposed JSON and SHA256, both semantic/geometric digests, `recorded_at_us`, nullable `visible_at_us`, schema version 1 / geometry version 4. No intent/approval codec, counter, new permission token, or legacy original rewrite.
- `write_candidate` produces withdrawals only from its real READY/progress protection branches, after validating the preserved candidate. Same owner/side/geometry and different semantics are required. Older proposals / lower versions of the same blueprint do not create withdrawals. Observation/prose/label order or duplicate changes and different geometry do not withdraw. Multiple protected roots are covered individually in the same source transaction.
- First withdrawal wins under `BEGIN IMMEDIATE`. SQL triggers reject replacement/deletion/updates except the first visibility seal. Repeated original A, repeated B, or A→B→A do not restore authority. Reaping retains the record. Same-ID semantic collisions still fail without any mutation, including after the source episode has been reaped; a genuinely new episode ID is unaffected.
- Source COMMIT precedes a separately fenced seal and its knowledge-clock sample. Seal update/commit failures log without misreporting the durable write; an already-landed seal stays landed even when acknowledgement fails. Initialization recovers only pending seals at the current clock, never at the old source time. Corrupt originals remain protected without fabricating withdrawal proof.
- D5 coordinated with lead: `apply_leg_event` calls the common guard **before leg/cursor/outbox/evidence updates** when emitting a non-ADD intent. Any denial cleanly commits the read-only transaction and returns `False`; next watch evaluation may terminalize/defer under lead's existing orchestration. Intent-less terminal/protection updates and ADD intents are unaffected. No effect-store or app/watch source was edited by this worker.

## Actual verification

Final command (full command, TEMP path and interpreter also preserved in JSON):

```powershell
.\.venv\Scripts\python.exe -B pipeline/results/session_20260911_algorithm_continuation_bundle/semantic_execution/store_core/verify_store.py green02
```

This runs `tests/auto_trade/infra/test_scenario_store.py` and `tests/auto_trade/infra/test_entry_evidence.py`, with `-B -o addopts= -q --tb=short -p no:cacheprovider`, OS TEMP basetemp, actual log and JUnit XML.

- **240 passed, 0 failures/errors/skips**, 20.30s pytest / 21.23s wrapper. [Final verification](green02/verification.json), [log](green02/pytest.log), [XML](green02/junit.xml).
- **Both owned files unchanged during the final run**. Initial green01 was 233 passed and is preserved as superseded, overlapping evidence; counts are not added.
- Actual pre-implementation module replay with current adverse tests: **2 assertion failures**, APPROACHING and ARMED both returned `True` and published stale intent instead of `False`. This loaded the saved original module directly without reverting the shared workspace. [Baseline evidence](red01/verification.json), [red log](red01/pytest.log), [red XML](red01/junit.xml).
- Tested READY with pristine legs and partial fills; exact raw source/evidence/outbox preservation; semantic vectors; no-false-withdrawal boundaries; ABA/restart/reaping/new-episode isolation; same-ID collision rollback; original corruption; SQL immutability; invalid row hashes/schema/clocks; source insert/COMMIT/clock rollback; source and seal physical lock samples; before/after seal COMMIT errors; competing owners and multiple protected roots; missing legacy tables; no transaction/row-factory mutation; stale watch emission with unchanged cursor and no outbox/evidence; intent-less protection and ADD exclusion.
- `git diff --check` scoped to both files: exit 0 (Git's LF→CRLF warning is preserved). [Output](diff_check.log). AST parse and definition comparison confirmed only existing `_initialize`, `write_candidate`, `apply_leg_event` were modified, no old function removed and no old test body modified. [AST impact](function_impact.json).

## Exact source and delta

Only these source/test files were edited; other edits are artifacts under this `semantic_execution/store_core/` folder:

| File | Final SHA256 |
| --- | --- |
| `00_auto_trade/src/auto_trade/infra/scenario_store.py` | `a4b4945dab4371ed67b8172a7467634add4c700ac38bd0f4a3dc618b896377a0` |
| `tests/auto_trade/infra/test_scenario_store.py` | `67d7bac6dc08bcb49e2f251cb4a4c7d585106bb058f7850ff010db57848d7a42` |

[Full normalized code delta](scenario_store.py.delta.patch) and [test delta](test_scenario_store.py.delta.patch) compare with exact saved `.before` bytes, retaining all prior dirty work. [Verified two-file source ZIP](verified_source.zip), SHA256 `d50d0539eb9652093a0b6d85b14277f87cfc3230343ed20b27608b1c2e482477`, was reopened and every member matched the final validation hashes.

Skill: `safe-probe`; all constructed stores use test TEMP paths. No live DB/runtime/collector/bot operation, installation, env edit, network call, commit/staging, S11/S12 folder edit, or further agent writer was performed. Independent cross-model review and lead whole-path integration are not claimed by this store self-verification.
