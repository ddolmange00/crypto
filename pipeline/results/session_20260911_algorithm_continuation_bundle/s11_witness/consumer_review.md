# S11 consumer READ-ONLY REFUTE review

Result: **2 confirmed S2 findings, 0 confirmed S0/S1 in the inspected consumer scope**.
Reviewer authored the observation store and therefore did NOT review its implementation. The store's
published read helper was used as a black-box dependency in a TEMP consumer counterexample only.
No source files changed; no full regression, runtime assembly/start, collector, network, publishing,
operating DB or credential operations. Probe sources and raw JSON are retained alongside this report.

## Confirmed findings

### C1 — S2: a latest rawless witness erases restart recovery of the last persisted read

Disposition: **accepted by this reviewer; lead remediation pending**.
`00_auto_trade/src/auto_trade/app/bootstrap.py:1242` fetches exactly the latest sealed observation.
At :1245 it copies a recovery record only if that newest fact has `observation is not None`.
It does not search earlier sealed witnesses when the latest row has no raw read (or malformed evidence).
This is reachable without corrupted data: `observe/capture.py:452` catches a reader exception and sets
its input to None; `observe/cascade.py:86` returns a rawless abstain; `app/scan.py:1907` persists that
truthful rawless witness as the next observation frame.

Counterexample executed the unchanged AST statements at bootstrap lines 1238–1250 against a TEMP
read-only row provider: an old sealed valid witness restores BTCUSDT correctly; appending a sealed
rawless reader-failure fact yields `prior_liquidation_reads == {}` despite the valid old witness still
being present. Rawless reason was `no_feed(collector_unwired)`. The default cold start remains
conservative: this is lost cutoff/evidence continuity, not restoration of an old live connection or
proved trading lookahead.

Required correction: recovery should select the newest eligible **persisted raw read** within its
knowledge cutoff, keeping the newest rawless failure visible in the observation journal. Do not treat
old recovered coverage or buckets as a live connection. Bound the historical recovery search and
retain decode/source/as-of checks. Add valid-read → reader-error/rawless frame → restart evidence test.

### C2 — S2: Telegram freshness contradicts the sealed market/mark selection

Disposition: **accepted by this reviewer; lead remediation pending**.
`infra/telegram_desk.py:617` and :891 now use the shared latest helper, which excludes unsealed rows.
However `_freshness_line` at :862 still runs `SELECT MAX(observed_at)` over every source row; `status`
uses that output at :356. Thus a source commit whose seal failed can advertise freshness while the
actual market/price display necessarily falls back to an older sealed observation.

TEMP counterexample: sealed mark 100 one hour ago, unsealed mark 999 at now, and a later-inserted older
history row. `market`, `_latest_marks`, dashboard, desk snapshot, and market_view correctly chose the
old sealed observation; `_freshness_line` said **“✅ 신선 · 0초 전”**. The source DB hash stayed identical.

Required correction: derive the freshness timestamp from the same sealed latest rows (legacy support
unchanged), or explicitly label raw source-commit freshness separately. This is display inconsistency,
not a trade decision path. No message was sent; the formatter was called locally against TEMP paths.

## Rejected suspicions / verified wiring

- **Covariance cache stale after same-coordinate mark revision: rejected.** The cache binds `tuple(rows)`
  plus stress membership count (`app/bootstrap.py:697`). Changing a historical or latest price invalidates
  it. Eleven pure calls compared cached output against a new instance of the actual estimator, including
  duplicate calls, stress aging, backward/forward cuts, same-count revisions, all-expired windows,
  return to an older cut and incomplete cross-symbol panel. All matched exactly; raw normal covariance
  changed after the price revision. No runtime/store construction was required for this probe.
- **Stress length alone insufficient: rejected under the actual key.** The whole row tuple is also in
  the key. For a fixed row tuple, `row[0] > now - STRESS_WINDOW` is a monotone threshold: equal selected
  cardinality means the same membership. Any changed price/coordinate/panel changes the tuple. Cached
  window endpoints remain actual sample coordinates rather than being re-stamped to now.
- **Typed witness not wired to scan: rejected.** `_judge_frame` calls `_record_observation_snapshot` in
  both normal and level-build-error branches (:1256, :1265); :1907 passes `conditions.witnesses_json()`
  together with the same frame_id, watermark and captured_at. The storage failure remains logged/fail-soft.
  The rawless-future issue reported earlier is guarded by `LiquidationCascadeFact.validate_as_of` and
  snapshot validation; this review did not re-run the lead's broad observe/app tests.
- **Bootstrap unbounded latest at restart: rejected for eligible latest rows.** :1031 injects
  `exchange_clock.now`; :1239 reads one recovery cutoff; :1242 passes it as `as_of`; :1246 rejects symbol
  mismatch and raw reads after that cutoff. ForceOrderCollector restores evidence/discard boundary only,
  not buckets or connection. The narrower missing fallback is C1 above.
- **Latest UI prefers late inserted older watermark or unsealed row: rejected.** Actual dashboard,
  desk, Telegram market/latestmarks functions ran against the same TEMP rows and agreed on mark 100.
  `_latest_snapshot` retained raw witness/clock columns through dict(row). Dashboard and Telegram keep
  their prior view schemas (they need not display raw technical metadata to preserve the observation).
- **market_view picks an unsealed latest row: rejected in the current full-clock schema.** Its query
  bounds visibility and orders by shared tick, capture, sequence rather than per-symbol observed_at.
  TEMP newest-unsealed/latest-sealed case returned the sealed view. `now` is an age display parameter,
  not a historical PIT API, so absence of an `as_of=now` query was not misclassified as trading lookahead.

## User changes / version boundary

AST comparison against `verified_source_snapshot.zip` found no removed functions in the four archived
consumer files. Changes were restricted to the intended functions: scan persistence; bootstrap build and
covariance call; dashboard observation read; Telegram market/latestmarks. That supports no unrelated
function loss in those files, but is not a byte-level audit of every user edit. `scripts/ops/desk_data.py`
is absent from that pre-S11 archive: its earlier dirty changes cannot be fully certified by this reviewer.
`consumer_baseline_comparison.json` records the exact comparison. All five reviewed files had identical
before/after SHA-256 during the actual consumer counterprobe (`consumer_review_probe.json`).

## Actual commands and limits

1. `python pipeline/results/session_20260911_algorithm_continuation_bundle/s11_witness/consumer_review_probe.py`
   Final run exit **0**: two findings confirmed, consumer selection checks passed, TEMP DB hash unchanged,
   all five source hashes unchanged. Raw output: `consumer_review_probe.json`.
   First probe attempt reached cleanup then exited 1 because Python sqlite connection contexts do not
   close connections on Windows. The probe alone was corrected to explicitly close TEMP connections;
   `consumer_review_probe_initial.py` retains that attempt. This was not a product defect or runtime change.
2. `python pipeline/results/session_20260911_algorithm_continuation_bundle/s11_witness/consumer_covariance_probe.py`
   Exit **0**: **11 cache/fresh-instance comparisons matched**, bootstrap source hash unchanged.
   Raw output: `consumer_covariance_probe.json`.
3. AST comparison script read only source files and the earlier source ZIP; results recorded separately.

The bootstrap counterprobe executes only its original recovery statement block with a read-only TEMP
provider. It does not stand in for full scan→store→runtime-rebuild tests. Lead owns those integration
checks, full regression and final remediation. Findings are tied to the source hashes in the raw JSON;
later lead edits require targeted re-check before these findings can be marked resolved.


Probe cleanup limitation: automatic approval review rejected removal of the initial failed probe's
TEMP folder with only “blocked by policy”, without a specific rationale. It was not retried through
another tool. `C:/Users/ddolm/AppData/Local/Temp/s11_consumer_refute_fz0i86if` remains; it contains only
this review's synthetic observation SQLite fixture. The successful second probe explicitly closed its
connections and cleaned up normally.


## Superseding C1/C2 recheck — 2026-09-11T02:34:45.762533+00:00

**C1 and C2 are resolved on the frozen source hashes below.** This section supersedes the earlier
“lead remediation pending” disposition for those two findings only. Reviewer changed no source/test
files and did not rerun or interfere with the lead's ongoing full-engine regression. No newly accepted
S0/S1 was found in this recheck. The independent store implementation review is outside this role.

### C1 resolution verified

`app/bootstrap.py:1245` uses `with closing(store.iter_recent(...))` with the one recovery cutoff and
`since = cutoff - observation_snapshot_config.retention_window_sec`. The existing config is constructed
at :1034 and also passed to scan (:1325), keeping recovery and pruning on the existing three-day policy.
The loop skips NULL/rawless witnesses and malformed/unsupported JSON, checks each decoded fact against
its persisted **captured_at** (:1254), then verifies source symbol and restart cutoff (:1257). It selects
the first valid raw read and closes history on break. No total row cap is introduced in the consumer.

The unchanged recovery AST block (:1239–1265) was independently executed against an instrumented typed
history provider, without runtime assembly. Five cases passed:
- NULL column, broken JSON, rawless abstain, invalid schema, future-of-capture witness, and symbol
  mismatch all skip to the earlier valid read; iteration closes immediately and never consumes the
  next older read.
- 300 newer rawless frames do not prevent restoring valid frame 301.
- The exact three-day capture boundary is eligible; the iterator receives the precise lower/upper
  bounds. Future and expired rows are excluded by the test provider's declared iterator contract.
- Only expired/invalid history and empty history conservatively recover nothing and release iteration.
- The actual inert ForceOrderCollector constructed with the result retains the recovered evidence ID/
  cutoff but has no connected epoch, closed bucket or restored notional. No collector start was called.

This is a consumer contract probe, not a repeat audit of the store's SQLite PIT implementation. The
lead's actual scan→store→rebuild test supplies that integration evidence separately.

### C2 resolution verified

`infra/telegram_desk.py:863` now calls the same latest_observation_rows helper as market/latestmarks,
then takes the maximum observed_at from those selected sealed rows. The unfiltered MAX over all source
rows is gone. Four actual TEMP SQLite formatter cases passed, with each DB's SHA-256 unchanged:
- Sealed old + unsealed now: mark 100, **오래됨·3600초 전**, with no unsealed mark 999 in market output.
- Only unsealed rows: no marks and **데이터 없음**.
- A new sealed row: new mark 200 and **신선·0초 전**.
- Legacy schema without physical clock columns: old mark 100 and the corresponding 3600-second age.

No Telegram messages, network calls, live DB access or runtime operations were performed.

### Executed evidence and source freeze

Command: `python pipeline/results/session_20260911_algorithm_continuation_bundle/s11_witness/consumer_c1c2_recheck.py`
Result: **exit 0; 5 recovery cases + 4 formatter cases pass**. Raw results and before/after hashes are in
`consumer_c1c2_recheck.json`; all seven checked source/test hashes were identical. TEMP connections were
explicitly closed and the temporary directory cleaned up normally.

The lead's `c1c2_fixed.xml` was read and its three testcase assertions inspected in source: two actual
bootstrap scan/store/rebuild cases (reader failure absent/present, including newer malformed evidence)
and the Telegram unsealed-row freshness case. XML reports **3 passed, 0 failed/error/skipped** in
1.496s. This is reviewed lead evidence, not three additional tests independently rerun here.
XML SHA-256: `61ce064561458782dd7080f8b4ec915a06e07991269e59b1c3d6ce78f09e07ec`.

Frozen source hashes for this recheck:
- `00_auto_trade/src/auto_trade/app/bootstrap.py`: `468cde9a142d2c942c5e80b802bf3f52e79ff1474028a3b0207b3508ffe167b4`
- `00_auto_trade/src/auto_trade/infra/telegram_desk.py`: `30941d8faab765d6551435c5fc23faab42c0d34130ad61e7ff4d3c0747baac14`
- `00_auto_trade/src/auto_trade/infra/observation_snapshots.py`: `2576fbebeedced6c9d722b1bddc8f74a9dc7f6cbbba8197896b5cc82a2ff84c3`
- `00_auto_trade/src/auto_trade/observe/models.py`: `ed820ee7ed3ffba2771acc936b62e8debeaf2df7fa80989456271699424d08a3`
- `00_auto_trade/src/auto_trade/observe/sources/binance_ws.py`: `bd5b7b9e4bc2243231b2c69dd78285923c217f8faaea8a447feebfba87fd2b5c`
- `tests/auto_trade/app/test_bootstrap_runtime.py`: `0a81a7936c945eac382afb1d0be16589c1391e0be4b2fd32b8852b4f63fab4f5`
- `tests/auto_trade/infra/test_telegram_desk.py`: `259f62caf187c6ec90b871bfe47212ecb9e2bf7d5291cc7837ebe10a13d7c9e1`
