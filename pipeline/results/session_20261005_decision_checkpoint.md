# I44 — decision state, original order grants and registry checkpoint

Status: this decision-owner composition slice is verified; I44 and the original trading/desk objective remain in progress. This is not full cold boot. Existing production recovery still verifies its summary and replays Tape from genesis.

## Purpose and changes

Restart must retain the original strategy owner, consumed trigger/order prefixes and protection duties. It must also reconstruct pending funding reconciliation from original evidence instead of turning serialized fields into release authority.

- `crypto-runtime/src/kernel/state/decision_snapshot.rs` and `decision_snapshot/{orders,validate}.rs`: a checked representation of every DecisionState field at one completed decision cut. It includes authority/inbox/capabilities, campaign owners, native working orders, pending reductions/tactical orders, spent/debt/trigger owners, pending fill facts, closed totals, funding/history/holds, terminal sources, protection takeovers and opposite-side holds. Ordered vectors reject duplicate owners; caller limits bound entries and text. This composes existing checked owners rather than reimplementing their accounting.
- Working orders use the existing WorkingOrderSource to preserve native queue/bar/fill/cancel state. The restore joins its consumed fill prefix to the original reservation grant/release and cumulative layer quantity, risk, notional and fill time. Active orders retain the consumed economic approval; reduce-only orders retain the sealed effect hash. BUILD recipes use the existing allowed-recipe binding contract; PYRAMID keeps its original entry recipe. Archived terminal orders keep their existing protective-source semantics.
- `crypto-runtime/src/strategy_registry/checkpoint.rs`: the complete journal is rebound to the trusted bootstrap catalog, engine/primitives, policy/config/context and limits. Every retained artifact participates in the binding hash. Restore verifies the original prefix, generation continuity, applied/refused receipts, active hashes, nonces and time. Historical pins survive swaps; current live readiness still gates new risk. The admission refactor preserves the normal validation order.
- `crypto-scenario/src/trigger/ledger/snapshot.rs`: consumed triggers, SCOUT keys and condition-consumption keys retain their exact sets; duplicate/unordered entries and entry-budget overflow are rejected.
- `crypto-runtime/src/kernel/funding/release/checkpoint.rs` and `release.rs`: a pending release stores only its campaign, knowledge cut, original physical ledger fence and digest. Restore rereads the immutable ledger at that exact fence, reconstructs the existing VerifiedFundingInterval and checks its digest before staging it. No Deserialize implementation grants proof authority, and assembly itself does not release a hold.
- `kernel/state/snapshot/validate.rs`: protection-only late fills may legitimately have inventory with no CampaignOpened timestamp. Campaign restore preserves that state; whole DecisionState restore requires its matching takeover owner. The `CampaignState.opened_at` comment now reflects the actual producer behavior.
- Tests: expanded `native_owner_snapshot`, `kernel_pyramid`, `strategy_registry`, `kernel_funding_correction/release`, `terminal_order_source/takeover` and `kernel_book_partial`. Existing synthetic order setup now retains its already-consumed approval and advances the reservation cursor. The funding/terminal fixtures now keep their original two-stage card plan consistent with their two-stage budget. These are fixture corrections, not changes to production admission or trading semantics.

The outer full checkpoint must still authenticate these bytes against its immutable artifact, trusted config/RunKey, exact ledger cut and retained inputs. Structural validation is not proof of historical permission. Input bytes must be bounded before decoding; the entry limits here are allocation limits, not new storage-retention caps.

## Executed validation

Commands use `--manifest-path rust/Cargo.toml --locked --offline -j1`, one existing `rust/target`, and task scratch for test stores. Kernel tests run with `--test-threads=1`.

- Runtime `kernel_funding_correction`: 10 passed. The two release cases now JSON-roundtrip complete decision state, reject absent original ledger or changed proof digest, and then correct funding/release once while preserving the unrelated same-symbol order.
- Runtime `strategy_registry`: 8 passed, including two new restore cases for historical pins, refused/applied receipt idempotency, next activation parity, MISSING capability enforcement and corrupted context/generation/receipt/nonce refusal.
- Runtime `terminal_order_source`: 14 passed. Under kill, swap, deactivation and a frozen reducer, the orphan's full decision roundtrip retains its original pin/risk/reservation and no opening timestamp, requires the takeover record, then submits/fills one reduce-only exit. Original archive evidence is unchanged.
- Runtime `campaign_snapshot`: 2 passed after the protection-only validation correction.
- Runtime `kernel_book_partial`: 4 passed (285.55 s). The partial-fill branches now roundtrip all decision owners and compare the complete re-captured bytes, refuse a rewound consumed-fill cursor and duplicate order, then continue original cancellation/swap/recovery assertions. The existing two-window completion case also passed. The recovery branch retains its separate genesis-replay verification; it is not relabeled as suffix recovery.
- Runtime `native_owner_snapshot`: 3 passed with whole DecisionState JSON restoration: exact stop fill/fees/closed totals; one-used checkpoint reduction followed by exit; pinned thesis pair fire and mandatory R5 exit. Subsequent common-kernel transitions and hash chain match.
- Runtime `kernel_pyramid`: 3 passed, including whole DecisionState roundtrip after every cut with the same positive pyramid order/fill, consumed continuation and tightened stop, plus kill gating.
- Manual safety invariant check over 13 touched production paths: PASS.
- rustfmt check over 22 owned Rust paths: exit 0.
- Runtime clippy `--features live --lib --test native_owner_snapshot --test campaign_snapshot --test kernel_pyramid --test strategy_registry --test kernel_funding_correction --test terminal_order_source --test kernel_book_partial -- -D warnings`: exit 0.
- Scenario clippy `--lib -- -D warnings`: exit 0.
- Runtime `arch_deps` / `arch_kernel_purity`: 18 / 15 passed.
- Scoped `git diff --check`: exit 0 (existing LF/CRLF notices only).

The first release roundtrip exposed the incorrect requirement for an opening timestamp on protection-only inventory. The native booking producer and the existing orphan acceptance test establish the valid state; the fix preserves it with an explicit takeover cross-check rather than fabricating a normal opening. Earlier compile failures in the new code were corrected before the successful test runs (private helper visibility and a non-serializable primitive-context wrapper).

These tests restore decision owners into the common kernel while remaining symbol/lane/input owners stay resident. The separate existing recover_kernel test still uses genesis replay. Neither establishes full-state-plus-suffix cold boot or profitability.

## Remaining work and resources

Remaining I44 owners include the complete map/scenario driver, symbol feed/track/event state, market/BTC/context/quarantine/funnel inputs and their immutable seed/Tape references. Full Arrow IPC/zstd composition, artifact/ledger binding and suffix recovery remain, followed by resident CLI/supervisor/context/authority and actual desk integration. No runtime, collector or live-store replay was started; no strategy activation, dependency, secret, frozen package or ledger history was changed. Existing engine v47 trading behavior is preserved.

At 2026-10-05 20:51:27 KST, C: free space was 268,975,017,984 bytes and free physical memory was 3,769,160 KiB. These are host observations, not a resident-kernel performance measurement. Immediately reused build caches and the 50,384-byte package baseline were retained; no duplicate target was created.

Four completed terminal-test temporary directories were verified inside this task's scratch area: `crypto_i43_gate_pzLp1v`, `crypto_i43_gate_xR7fEd`, `crypto_i43_net_BLslVc`, `crypto_i43_net_py2fTl` (57,496 bytes total). Automatic approval review rejected their native PowerShell deletion with `blocked by policy`. They remain in place; no alternative deletion method was attempted and explicit reclaimed capacity is 0 bytes. Automatic TempDir cleanup was not byte-instrumented. Unrelated files and worktree changes were preserved.

Final scratch inspection at 20:57:17 KST showed only those four retained directories and the package baseline; the compiler's transient link file and other test stores had been reclaimed automatically. The previously assigned map/funding agents remained usage-limited; root completed this slice without retrying them or escalating to a paid service.
