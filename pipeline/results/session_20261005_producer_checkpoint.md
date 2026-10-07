# I44 — exact map producer and owned history checkpoint

Status: exact producer and healthy owned-history component composition is verified. Full cold boot, suffix recovery and the trading/desk goal remain open. Production recovery still replays from genesis.

## Implementation

- Wilder recurrence saves ordered seed and raw ATR as exact fixed-width bits, including raw zero and the retained value across a gap. Original formulas are unchanged.
- MapStream saves the original five indexed timeframe series, per-index ATR, recurrence, mutable zones/members/held/reaction cursors/touches, exact historical zone revisions, calendar retirement queue and naked-POC watches. Original insertion order and level identity survive; no bounded-tail reseed is substituted.
- Policy digest, caller resource policy, schema, symbol/tick and capture/producer cuts are checked. Bar identity/order/finality, every cached ATR and final recurrence are checked against native ATR calculation over the **complete original retained series at cold import only**. Capture does not replay the producer. Exact private float codecs leave normal LevelZone stat-e8 wire unchanged.
- Zone/revision/member mappings, PIT cuts and original pivot indices, held progress, pending-retirement member coverage, caller entry/text limits and native stream capacities are validated before a fresh producer becomes usable. Dissolved zones retain both their intermediate mutable geometry and the last published live geometry. A native projected band may cross zero after a positive-price collapse; validation preserves that signed geometry with checked midpoint arithmetic. A refused/released stream cannot be serialized as healthy; failed-history latches cannot be cleared by this component.
- Optional owned BarBook snapshots retain aggregation, original map bars and unread insertion order/reasons; close indices are derived from validated bars. This section copies the owned history only when requested, and is not a policy of copying immutable HOT inputs at every checkpoint.
- DriverHistory composes owned BarBook/MapStream/pending closes/seed/held-facts state against the existing trusted driver settings and seed. It compares every original producer-input bar with the BarBook prefix and requires every newer closed map bar to be present in pending, in strictly increasing order per TF. All retained bars participate: a week/month completed after a mid-period seed can open before the seed's retention origin. Prefix plus pending must fit the original per-TF capacity. Borrowed immutable replay binding remains separate.
- Kernel owned-history component uses the same healthy empty-ledger/completed-cut gate and prepares all symbols before any application. Other decision/books/input/driver/context owners remain separate sections.

## Verification

Cargo uses the existing rust/target, --locked --offline -j1, one build at a time and task scratch. Runtime tests use --test-threads=1.

- Runtime producer_stream_snapshot: 8 passed (0.06 s final run). JSON-restored stream matches uninterrupted and independent batch PIT facts through native pivot/reaction/held, missing H4, calendar expiry, naked-POC expiry, per-TF source and signed period projection cases. Immediate restored facts and recaptured JSON bytes match; malformed cuts/policy/ATR/uncommitted zone/missing retirement state are refused. Refused native stream cannot capture released state.
- Runtime wilder_snapshot: 3 passed, including seed order, zero ATR, gaps and subsequent positive recurrence plus malformed DTOs.
- Runtime bar_book_snapshot: 2 passed. Pending minutes, materialization, real gap, unread reset and continuation match; malformed identity/time/order/limits are refused.
- Initial live-feature library check passed for producer/BarBook owners. The later driver composition check found two too-narrow Rust method visibility declarations; these were corrected before the current native kernel test compiled.
- Native kernel_stream_history: 3 passed (41.03 s final run). A 371-day generated-bar seed followed by 32 hours of admitted minute bars exercises actual nonempty H1/H4 maps and LSM events, without injected map decisions. JSON owned-history import at +8 h 1 min preserves all subsequent native transitions, chain hash and final decision summary against the uninterrupted borrowed-history kernel. Future native minutes are rejected at seed construction, and importing an earlier component cannot clear an existing failed-history latch. This is deterministic contract evidence, not profit evidence or a process cold boot.
- Runtime owned_history_snapshot: 1 passed (0.11 s). A mid-H1 seed with H4-only decisions retains pending H1 bars whose opens precede history_start. JSON import preserves bytes and continuation through two H4 closes; reversing pending H1 order is refused with no mutation.
- crypto-map library: 7 passed, including both new indexed-series tests. Existing producers / producers_gaps / producers_levels / producers_replay / producers_stream: 4 / 4 / 4 / 5 / 8 passed. These original integration files are unchanged.
- Runtime arch_deps / arch_kernel_purity: 18 / 15 passed.
- Clippy with -D warnings passed for crypto-map library, and crypto-runtime live-feature library plus the five affected runtime test targets. An initial duplicate dead_code allowance in the new BarBook test was removed; the shared fixture already owns that allowance.
- Manual safety invariant check over 24 production paths: PASS with unrelated environment-key lint excluded. Scoped Rust formatting and whitespace checks passed; existing LF/CRLF notices remain.

The long native history test initially exposed an overstrict restore assertion: sequential retirements can change a dissolved zone's internal band before the final revision republishes its last live geometry. Diagnostic rerun localized this to dissolved geometry, and the import now preserves both original states. Read-only review also identified the mid-period origin, pending-order and combined-capacity cases above; each native path was checked before adopting the finding. No trading formula or risk gate was changed to pass these tests.

No dependency change was needed: serde_json roundtrip tests run in the existing crypto-runtime harness, while crypto-map retains its dependency boundary. No operational runtime, collector or replay against live stores was started.

## Remaining and resources

The immutable borrowed MapReplay/history binding, other driver cost/sweep/outcome/liquidation/provider state, immutable context/seed/artifact/ledger authentication, one full-state artifact, Arrow IPC/zstd sealing and suffix application remain. The checked component APIs do not yet constitute full cold boot. CLI/supervisor/authority and actual desk integration remain downstream.

Existing build cache and package baseline are retained for ongoing work. No second target or operational-data copy was created. The four previously policy-rejected scratch directories remain untouched; no deletion retry. Explicit reclaimed capacity is 0 bytes.

The generated 371-day fixture's JSON owner section was 391,371,245 bytes. In the final debug run, capture plus JSON serialization took 8,397 ms and JSON decode plus checked restore 9,192 ms. These are test-harness observations under shared-host load, not release-performance or resident-budget acceptance. The bytes were held in memory, not saved as a data file. Native state is exact; efficient columnar/compressed artifact encoding, immutable references and bounded checkpoint assembly are still required before operational adoption.

Final scratch inspection at 2026-10-05 22:29:45 KST found only the same four retained directories and 50,384-byte package baseline; no new test-store directory remained. C: free space was 265,594,077,184 bytes.

## Changed paths

- `rust/crypto-map/src/producers/mod.rs`
- `rust/crypto-map/src/producers/observation.rs`
- `rust/crypto-map/src/producers/swing.rs`
- `rust/crypto-map/src/producers/zone.rs`
- `rust/crypto-map/src/producers/cluster.rs`
- `rust/crypto-map/src/producers/stream.rs`
- `rust/crypto-map/src/producers/stream/timeline.rs`
- `rust/crypto-map/src/producers/snapshot.rs`
- `rust/crypto-map/src/producers/snapshot/lineage.rs`
- `rust/crypto-map/src/producers/cluster/snapshot.rs`
- `rust/crypto-map/src/producers/stream/snapshot.rs`
- `rust/crypto-map/src/producers/stream/timeline/snapshot.rs`
- `rust/crypto-map/src/atr.rs`
- `rust/crypto-map/src/atr/snapshot.rs`
- `rust/crypto-map/src/producers/stream/series.rs`
- `rust/crypto-map/src/producers/stream/series/snapshot.rs`
- `rust/crypto-runtime/src/dump/book.rs`
- `rust/crypto-runtime/src/dump/book/snapshot.rs`
- `rust/crypto-runtime/tests/bar_book_snapshot.rs`
- `rust/crypto-runtime/tests/wilder_snapshot.rs`
- `rust/crypto-runtime/tests/producer_stream_snapshot.rs`
- `rust/crypto-runtime/src/replay/driver.rs`
- `rust/crypto-runtime/src/replay/driver/history.rs`
- `rust/crypto-runtime/src/replay/driver/history/snapshot.rs`
- `rust/crypto-runtime/src/replay/driver/history_snapshot.rs`
- `rust/crypto-runtime/src/kernel/history_snapshot.rs`
- `rust/crypto-runtime/src/kernel/mod.rs`
- `rust/crypto-runtime/tests/kernel_stream_history.rs`
- `rust/crypto-runtime/tests/owned_history_snapshot.rs`

Progress paragraphs in `PLAN.md`, `ARCHITECTURE.md` and `plan/scenario_first_v3.md` were updated; this report and the append-only task ledger record the slice.
