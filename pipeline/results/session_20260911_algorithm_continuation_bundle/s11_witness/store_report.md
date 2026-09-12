# S11 storage worker result

Owned changes only: `00_auto_trade/src/auto_trade/infra/observation_snapshots.py` and
`tests/auto_trade/infra/test_observation_snapshots.py`. All fixture databases were under pytest TEMP.
No operating DB, network, collector, dependency, .env, commit, or other source files were touched.

## API delivered

- `SqliteObservationSnapshotStore(path, *, connect_timeout=1.0, knowledge_clock=None)`; default aware UTC now.
- `record(..., condition_witnesses_json: str | None = None) -> bool`.
- `ObservationSnapshotRow.condition_witnesses_json`, `written_at`, `visible_at`; clocks are `datetime | None`.
- `latest(symbol, *, as_of=None)`, `latest_all(*, as_of=None)`.
- Exported `latest_observation_rows(connection, *, symbol=None, as_of=None) -> list[sqlite3.Row]`.
  This helper only performs PRAGMA table_info and SELECT through the supplied connection. No constructor,
  migration, BEGIN, write or connection row_factory change; its own cursor returns original table columns.
  Both store latest methods use this helper. Legacy schema without clocks uses captured-at fallback.
  A partial clock schema (only one of written_at/visible_at) explicitly raises sqlite3.DatabaseError.

## Semantics and preserved evidence

A single BEGIN IMMEDIATE transaction expands the original UNIQUE(symbol, observed_at) to
UNIQUE(symbol, observed_at, frame_id), preserving all legacy column values, seq and deleted-row
AUTOINCREMENT high-water, future literal defaults/check constraints, indexes and triggers. New nullable
columns leave legacy clocks unknown. Original SQL constraint matching masks literals and comments to
avoid rewriting future defaults. Generated columns, foreign-key dependencies, referenced views and
unsupported identity/CREATE syntax fail explicitly; tested rollback preserves original schema/data.
A partial unsealed-row index avoids scanning sealed retained history on every seal.

Record takes a write fence before written_at, COMMITs source, then obtains another BEGIN IMMEDIATE
before reading the visibility clock. visible_at is at least written_at/captured_at/observed_at. Failed
postcommit sealing is logged and does not report loss of the durable source row. Restart seals only
new written/unsealed rows at its own current clock; legacy NULL clocks remain NULL. New unsealed rows
are excluded from all store reads, including no-cut latest. Exact identity repeats return False.

Latest ordering is observed DESC, captured DESC, seq DESC. PIT predicates precede revision ranking.
marks_after returns at most one mark per watermark; marks_by_tick at most one per symbol/tick.
A latest visible NULL mark suppresses an older mark; NULL filtering occurs after ranking.

## Actual verification

Final current shared-helper source:
`python -m pytest tests/auto_trade/infra/test_observation_snapshots.py tests/auto_trade/infra/test_sqlite_conn.py -ra --junitxml=pipeline/results/session_20260911_algorithm_continuation_bundle/s11_witness/store_shared_helper.xml`
**45 passed in 1.71s**, exit 0 (29 owned store tests + 16 connection tests).
`store_shared_verification.json` and `store_shared_source_*.py` identify this final version.
Earlier 11/21/24/25/41 results and source snapshots remain historical, not extra independent checks.

Tests cover exact/revised identity and concurrent duplicate writes, concurrent legacy constructors,
legacy row-content hash/all columns and blob preservation, indexes/triggers/defaults/sequence,
mid-migration rollback, unsupported-schema no alteration, source clock rollback, actual cross-connection
source COMMIT before seal, writer-fence-before-clock, unsealed hiding/restart cutoff, clock rollback
non-backdating, PIT old revision visibility, NULL supersession, per-tick uniqueness and read-only helper
DB hash/connection settings unchanged. They do not claim real feed performance or live migration.

## Integration handoff

A diagnostic consumer run (earlier storage version before the pure-helper refactor):
`python -m pytest tests/auto_trade/infra/test_sqlite_conn.py tests/auto_trade/learn/test_exit_review.py -ra --junitxml=.../store_consumers.xml`
**31 passed, 19 failed in 4.67s**, exit 1; full output in store_consumers.log.
The historical `_mark_store` fixture at tests/auto_trade/learn/test_exit_review.py:135 supplied no
knowledge_clock, so present-day write/seal times were correctly excluded by July replay cutoffs.
`python pipeline/results/session_20260911_algorithm_continuation_bundle/s11_witness/store_consumer_clock_probe.py`
changed only that fixture IN MEMORY to inject module.NOW, using TEMP databases: **34 passed in 3.62s**,
exit 0. This is causal diagnostic evidence, NOT an unmodified consumer regression pass. Lead was alerted
to add an explicit virtual clock in the consumer fixture; that file is outside worker ownership.

Lead separately owns typed witness propagation, bootstrap exchange clock/recovery and direct SQL consumer
conversion to the shared helper. This worker makes no claim that those broader S11 tasks are complete.
