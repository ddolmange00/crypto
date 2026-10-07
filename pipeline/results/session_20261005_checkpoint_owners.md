# I44 — native owner snapshots and confirmed ledger restoration

Status: owner slice verified; I44 remains in progress. This slice establishes checked owner state for restart; it does not complete full-state checkpoint-plus-suffix recovery or start a resident process.

## Purpose and implementation

- `crypto-campaign`: exact owned snapshots for campaign ledger/layers, economic inventory and surviving cohorts, original reservations/releases/settlement cursors, continuation receipts, spent intents and protection debt. Import reconstructs a fresh owner after ordered-key, arithmetic and producer-contract checks. Snapshot imports do not mint approval certificates.
- `crypto-shadow`: exact protection backlog/provisional decisions, unavailable alerts, judged/registration cursors, filled stop versions, stop-line history and source hysteresis. A state whose new stop becomes effective next minute retains the older unmerged book and separately validates reported lines; restoration neither advances the book nor creates a fill.
- `crypto-data`: retained `BarAggregator` reconstruction snapshot preserves native revisions, gaps, open higher timeframes, materialized records and sealed ranges. It captures only the existing working set. This is not a decision to put all HOT market history into every durable checkpoint; ARCH §3 still assigns rebuildable bars to sealed lake/Tape references.
- `crypto-runtime`: `LedgerTaskSnapshot` captures only an empty, healthy ledger queue. `VerifiedLedgerCheckpoint` verifies the original ledger, exact physical checkpoint row, chain ordinal/head and latest accounting boundary at that prefix. Checked restoration returns a sinkless ledger owner. A later committed crash prefix stays outside that anchor.
- Newly written existing summary checkpoints include the ledger owner section and compare it after genesis replay. Historical v1 checkpoints without that optional section remain readable. The file remains the existing JSON summary format; full Arrow IPC/zstd owner composition is still pending.
- Fixed an existing recovery omission: an empty or truncated Tape must actually reach the checkpoint cut even when the ledger has zero chained rows. Capture requires the last completed kernel cut and the same RunKey; recovery also compares the checkpoint chain head.

## Concrete verification concerns

The review found and addressed the normal deferred-rearm state: `rearm_historical_residual` changes the reported stop after protection evaluation, while the protection book still owns the previous version. Requiring the two latest versions to be identical would reject a valid checkpoint.

Campaign cross-owner checks reject two malformed states: surviving inventory moved before its economic entry, and removal of an already consumed PYRAMID continuation. A linear merge checks surviving quantities against economic holdings at every retained breakpoint, including a compacted floor. Normal PYRAMID grant count must equal consumed continuation count; the original closed, zero-BUILD, protective-only orphan grant remains restorable. The existing owner has no per-grant continuation identity mapping, so identity replacement additionally requires the outer immutable checkpoint/ledger binding; count conservation alone is not that proof.

## Executed checks

All cargo commands use `--manifest-path rust/Cargo.toml --locked --offline -j 1`, the existing `rust/target`, and task-owned test temporary storage. No runtime/collector or external market connection was started.

| Check | Result |
|---|---|
| `cargo test -p crypto-data --test bars_snapshot` | 5 passed: JSON exact integers, dirty revision/GAP/partial month continuation, retained cross-week/sealed state, malformed refusal |
| `cargo test -p crypto-runtime --test ledger_snapshot --test kernel_single_ledger --test kernel_funding_source` | 3 / 2 / 7 passed: physical/chain identity, sinkless suffix chaining, missing checkpoint cut, historical decoding, lag and interrupted P1 recovery |
| `cargo test -p crypto-runtime --test native_owner_snapshot` | Initial financial-owner JSON roundtrip passed through actual stop fill, fees and closed accounting. Final protection-inclusive check follows below |
| `cargo test -p crypto-campaign --test state_snapshots --test accounting_inventory --test accounting_identity --test reservation --test approval` | Initial 9 / 8 / 10 / 11 / 13 passed; two subsequently identified malformed-state checks are pending final validation |
| `cargo test -p crypto-shadow --test protection_snapshot --test protection` | 10 / 10 passed: official late recheck, stop idempotency, unavailable backlog, deferred rearm, line timing and source hysteresis |
| Final `cargo test -p crypto-campaign --test state_snapshots --test reservation --test accounting_inventory` | 11 / 11 / 8 passed after both review corrections; valid compaction and protective orphan late-settlement behavior preserved |
| Final `cargo test -p crypto-runtime --test native_owner_snapshot --test ledger_snapshot --test strategy_registry --test arch_deps --test arch_kernel_purity` | 1 / 3 / 6 / 18 / 15 passed, including protection-inclusive JSON owner restoration through the real common kernel and actual SQLite registry checkpoint/recovery |
| `cargo clippy -p crypto-data -p crypto-campaign -p crypto-shadow --lib -- -D warnings` | exit 0 |
| `cargo clippy -p crypto-runtime --features live --lib --test ledger_snapshot --test native_owner_snapshot --test kernel_single_ledger --test kernel_funding_source --test strategy_registry -- -D warnings` | exit 0 |
| Each lower crate's new snapshot test target under clippy `-D warnings` | exit 0 for data/campaign/shadow |
| `safety_invariant_check.py --paths <28 changed production paths>` | PASS |
| Final focused safety check of inventory/reservation snapshot corrections | PASS |
| Corrected `cargo test -p crypto-runtime --test kernel_order -- --test-threads=1` | 10 passed, including real normal-order positive control, original checkpoint/ledger replay, wrong lineage/corrupted file refusal and late no-retro input |
| `cargo clippy -p crypto-runtime --features live --test kernel_order -- -D warnings` | exit 0 |
| `rustfmt --edition 2024 --config skip_children=true --check <36 Rust paths>` and scoped `git diff --check` | exit 0 |

An initial runtime test compile used `DurableTransition::new`, which does not exist. It was corrected to the existing `build` constructor before the passing run above; no production failure was hidden.

The existing `kernel_order` target initially had 8 passes and 2 failures. Both failed before recovery: its lake fixture uses the operational registry with `active = []`, while the old tests expect a normal order after KillClear. `t93_t27` stopped at `the window posts an order`; `t127` failed its positive-order control. The fixture now reuses the explicitly active, normal-producer `first_trade_fixture`: unchanged 1,120-day warmup and 6,200-minute suffix, shared immutable books, two-symbol late envelopes and actual missed capability receipts. It does not rely on stale Missing capability to suppress orders after restart. The operational registry and the kill/lineage/corruption/no-retro assertions remain unchanged. All 10 corrected tests passed; the reference kernel releases its lanes before the ledger run, and the heavier tests ran one at a time.

## Remaining work and resource boundary

I44 still needs the complete runtime decision/campaign-management/registry/market-map/scenario/retained-input composition, immutable identity and seed references, checked full-state import and exact Tape suffix matching. Current recovery still replays from genesis. Resident CLI/ctl assembly, supervisor/protection continuity, context/authority and desk integration remain open in the existing plan. These tests establish restoration behavior, not economic performance or running trading.

No dependency, frozen strategy package, operational activation/authority, ledger history or other project's files/processes were changed. Engine v47 remains the current decision semantics. The immediately reused build cache is retained as requested; no duplicate build target was created. At 2026-10-05 19:33:20 KST, C: free space was 269,774,282,752 bytes and free physical memory was 4,464,396 KiB. These are host observations, not measured resident-kernel budgets. Test TempDirs were automatically removed; the task scratch directory contained only the previous 50,384-byte package hash baseline. Explicit deletion/reclaimed space: 0 bytes. Automatic temporary-store reclamation was not instrumented. No current test store or worker scratch remains.
