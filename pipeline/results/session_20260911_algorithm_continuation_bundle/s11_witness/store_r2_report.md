# S11 store follow-up — pinned read snapshot and streaming recovery history

Scoped implementation complete; lead owns bootstrap recovery and consumer integration.
Changed only observation_snapshots.py and its owned test_observation_snapshots.py, plus store evidence.
No external calls, operating DB, runtime assembly/start, installs, .env, commit or publication.

## Concrete APIs

```python
from contextlib import closing
from auto_trade.infra.observation_snapshots import observation_read_snapshot

with observation_read_snapshot(read_only_connection) as cursor:
    # cursor.row_factory is sqlite3.Row; connection.row_factory is untouched.
    columns = cursor.execute("PRAGMA table_info(observation_snapshots)").fetchall()
    rows = cursor.execute("SELECT * FROM observation_snapshots").fetchall()

with closing(store.iter_recent(symbol, as_of=recovery_cutoff, since=retention_floor)) as rows:
    for row in rows:  # ObservationSnapshotRow, clocks are datetime | None
        # Caller skips rawless/malformed condition JSON and breaks on its first valid raw read.
        ...
```

`observation_read_snapshot(connection)` is exported. It opens a uniquely named SAVEPOINT and reads
sqlite_master BEFORE yield, pinning the schema/data snapshot. Normal exit releases only that savepoint;
exception/GeneratorExit rolls back to and releases that savepoint, then closes its cursor. Existing
caller transactions and their uncommitted work survive. The caller retains connection ownership and
must not close the yielded cursor. mode=ro works; there are no writes or connection-setting changes.
`latest_observation_rows` now uses this context for both PRAGMA and SELECT.

`iter_recent(self, symbol: str, *, as_of: datetime, since: datetime)` returns a closeable generator of
ObservationSnapshotRow. Captured-at lower bound is inclusive; observed/captured/written/visible upper
bounds all use as_of. All eligible revisions are returned, ordered captured_at DESC then seq DESC.
Legacy NULL physical clocks retain their existing captured-at fallback; new unsealed rows are excluded.
One pinned read snapshot spans the whole iteration. `fetchmany(128)` bounds Python batch memory;
there is NO total row LIMIT and no OFFSET pagination. Exhaustion, mapping error or explicit close
releases cursor/savepoint/pooled handle. An early break requires caller `closing()` as shown above.
No past connection epoch or bucket is reconstructed by this generic iterator.

## Reproduced defect and verification

Independent report source_review_store.md and source_store_race_probe.py/json were read before changes.
The same actual cross-connection interleave was added as a regression, with the TEMP legacy fixture
already in WAL mode so the writer can finish migration while the reader's snapshot remains open.
Both schema PRAGMA and row SELECT execute real SQLite SQL; the proxy only schedules the other writer.

Before implementation:
`python -m pytest tests/auto_trade/infra/test_observation_snapshots.py::test_latest_helper_schema_migration_interleave_cannot_leak_future_clocks -ra --junitxml=pipeline/results/session_20260911_algorithm_continuation_bundle/s11_witness/store_r2_race_red.xml`
**1 failed in 0.63s**, exit 1: expected legacy, received future-physical-write. Cutoff +5s, source clocks +20s.

After implementation:
`python -m pytest tests/auto_trade/infra/test_observation_snapshots.py tests/auto_trade/infra/test_sqlite_conn.py -ra --junitxml=pipeline/results/session_20260911_algorithm_continuation_bundle/s11_witness/store_r2_tests.xml`
**52 passed in 1.86s**, exit 0. Existing 45 plus 7 new cases (including the caller-transaction parameter pair).

New assertions verify:
- Real WAL migration finishes between helper schema and row SQL without admitting its future-physical
  row; a fresh later-cut read can see that row. Helper leaves the RO connection outside a transaction.
- Nested read savepoints preserve outer uncommitted work on success and exception; another connection
  cannot see that work. Failed read SQL releases the context-owned cursor/savepoint.
- Iterator walks past 300 rawless recent rows to old-valid, with batches 128/128/45/0, no silent cap.
  Concurrent insertion between batches is absent from that iteration and visible in the next one.
- Early close and mapping failure release pooled handles (no nested-checkout leak), close the cursor
  and leave no transaction. Empty, naive-clock and absent-symbol paths are checked.
- Inclusive captured-at retention floor, each PIT clock, unsealed exclusion, legacy unknown clocks,
  same-capture sequence ordering, and payload fidelity are tested independently.

Baseline source/test: store_r2_before_*.py and store_r2_before.json.
Corrected source/test: store_r2_after_*.py and store_r2_verification.json.
Earlier report/source snapshots remain historical. No full regression or consumer remediation is
claimed here; lead/history worker can now import the common context and bootstrap iterator.
