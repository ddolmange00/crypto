# S11 history consumer migration-race correction — second freeze

This supersedes the first history_report.md source status only. The first freeze ZIP, 131-test evidence,
baseline source, initial delta and artifact index remain unchanged historical records.

## Accepted finding and fix

S1 accepted: PRAGMA without a pinned read snapshot could observe legacy columns, then SELECT the migrated
schema's newly committed future-clock rows while still using captured-only fallback. Real TEMP SQLite
interleaving reproduced replay returning mark 900 instead of 123.5, and daily returning legacy + future-clock
instead of only legacy. The daily caller-transaction variant was already protected.

Both adaptive readers now use the landed common observation_read_snapshot(connection) context, performing
PRAGMA and SELECT on its same sqlite3.Row cursor. The store's context pins the SQLite snapshot before schema
inspection and preserves any outer transaction. Worker did not edit the store. Replay closes its owned
connection after the context; daily keeps the caller connection/transaction unchanged.

The existing PIT revision ordering, max knowledge clocks, tombstones, legacy fallback, strict daily < end
versus replay <= cutoff, and row-count/unique-coordinate/extra-revision units remain unchanged.

## Real verification

Red before reader correction: 2 failed, 1 passed, 131 deselected in 1.03s. history_race_red.log/XML and
history_race_red_verification.json retain the actual failures, command and source hashes.

Final: **134 passed in 11.37s**, exit 0, covering all previous 131 plus 3 new race cases. Command:

```text
C:\Users\ddolm\AppData\Local\Programs\Python\Python312\python.exe -m pytest tests/auto_trade/replay/test_report.py tests/test_daily_self_review.py -ra -p no:cacheprovider --basetemp=C:\Users\ddolm\AppData\Local\Temp\crypto-s11-history-ncfoh56y\pytest --junitxml=C:\Users\ddolm\orca\crypto\pipeline\results\session_20260911_algorithm_continuation_bundle\s11_witness\history_race_final_tests.xml
```

history_race_final_tests.log/XML and history_race_final_verification.json contain results, TEMP root and
before/after source hashes. Four owned files AND common store dependency were unchanged during verification.
The test seam is an actual readonly sqlite connection/cursor subclass that invokes a second real store's
migration + committed future-clock row insertion after PRAGMA and before the history SELECT. No copied
row responses or mocked SQL results. Tests verify the insert really happened, old snapshot alone is read,
report read transaction is released and connection closed, caller daily outer transaction persists and is
usable, and after caller rollback a fresh snapshot sees both physical rows while PIT still excludes the future row.

No network, operating DB, collector, bot or replay run. All databases were TEMP fixtures. No performance,
promotion, independent-review completion or full-engine regression claim. Unresolved owned findings: none found.
Source frozen for lead integration; exact second delta is history_race_delta.patch and owned source archive
is history_race_final_source.zip.

## Frozen SHA-256

- `00_auto_trade/src/auto_trade/replay/report.py`: `d36f15ac87f549d78ee01972d04d23cec2c88db1667bca5fcfe0ea25479d5152`
- `tests/auto_trade/replay/test_report.py`: `660b5f50934ce859095243e3763fe12b1f847a54bf50c2ee0da3927135609c5d`
- `scripts/analysis/daily_self_review.py`: `fb84b927324df3e7ea67677ea7b22522c8a04fa750d9be910aba21b868f38e0c`
- `tests/test_daily_self_review.py`: `a5fe08c3e51ebdf844da8ede51eb05fdea187de8e7507a4333fab50eac5b11f7`

Common store dependency during this verification: `2576fbebeedced6c9d722b1bddc8f74a9dc7f6cbbba8197896b5cc82a2ff84c3`.

## Reviewable diff and function boundary addendum

Both sides of history_race_delta.patch are normalized to LF for review. history_delta_normalized.patch provides the same treatment for the initial change without replacing the first raw diff. history_race_function_impact.md/JSON maps actual changed top-level functions and imports. For the race fix, production function changes are exactly report._read_observations and daily_self_review._observation_history_window, plus their shared-context imports. Source bytes and all raw ZIPs remain unchanged.
