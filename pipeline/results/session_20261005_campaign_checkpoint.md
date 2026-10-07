# I44 — lossless campaign and management checkpoint owners

Status: this owner-composition slice is verified; I44 and the original resident trading/desk objective remain in progress. Current production recovery still verifies the existing summary checkpoint and replays Tape from genesis.

## Purpose and changes

Campaign restart must preserve one-use actions and the exact original observations: rounding pinned ATR, forgetting a used checkpoint reduction or losing a consumed continuation can change the next decision. This slice supplies an owned campaign representation and checks it through the common kernel.

- `crypto-domain/src/snapshot.rs` and `snapshot/card.rs`: exact EpisodeGeom and ScenarioCard snapshots. Float bit patterns use fixed-width hex; existing stat-e8 normal serialization is unchanged. Native constructors validate restored contracts; card entry/text bounds cover nested recipes/package pins. Nonfinite statistics, malformed identities/bits, unknown fields and inconsistent card/geometry inputs are refused.
- `crypto-map/src/lsm/snapshot.rs`: LevelTrack/LsmState/LsmProgress restoration retains phase, episode/touch/break identity, role history, finalized/intrabar/gap cursors, separation and departure runs. Pinned geometry is lossless. A reported gap may be newer than the last applied finalized bar; continuity may retain a track ID across view changes. Neither is rewritten during restore.
- `crypto-runtime/src/kernel/state/snapshot.rs` plus `snapshot/{management,thesis,validate}.rs`: CampaignState composition preserves original card/package/recipe pins, management revision, financial owners, exact geometry, targets/runner fractions, open/closed state, protection book, pending stop, pinned thesis, filled stages/reservation cursor, per-step facts/claims and all ManagementMemory fields. Existing native owners perform their own arithmetic/protection validation. Cross-owner checks reject mismatched IDs/pins/geometry, reservation cursor reuse, future inventory/cohort/proof state and missing protection. The existing protection-only orphan cursor and deferred stop semantics remain explicit.
- `crypto-runtime/src/kernel/funding/history/snapshot.rs`: retained first selections, provenance and floor/through coverage. Restore validates the RunKey, source constructors/digests, strict ordering, knowledge time and total source count. A fully compacted empty suffix remains restorable and can accept the next settlement. This representation carries no VerifiedFundingInterval release authority.
- Public module/reexport wiring: domain `lib.rs`, map `lsm/mod.rs`, runtime `kernel/{mod,state,funding}.rs` and `funding/history.rs`.
- Tests: new domain `state_snapshots`, map `lsm_snapshot`, runtime `campaign_snapshot` and `funding_history_snapshot`; expanded runtime `native_owner_snapshot` and `kernel_pyramid`. The existing synthetic pyramid owner's already-touched LSM fixture now includes its matching finalized/intrabar cursor and emitted flag; production rules and expected pyramid behavior are unchanged.

All quantities, cash and original funding values retain their integer representations. Snapshot restoration is not proof that a structurally valid pin, permission or historical cursor is authentic. The enclosing full checkpoint must bind immutable bytes, RunKey, config/artifacts, original ledger and the exact cut before applying the complete state. Caller allocation limits are distinct from disk-retention caps; the eventual codec must bound input bytes before decoding.

## Executed validation

Cargo commands used `--manifest-path rust/Cargo.toml --locked --offline -j 1`, the existing `rust/target`, and task scratch for test temporary storage. Tests containing multiple kernels ran with `--test-threads=1`.

| Check | Result |
|---|---|
| Domain `--test state_snapshots` | 6 passed: exact float bits, nested pins/evidence, unchanged existing wire, malformed/constructor/PIT/budget refusal |
| Map `--test lsm_snapshot` | 4 passed: actual HELD separation→retouch, pinned departure→BREAK_FAIL continuation, unapplied gap and accepted role/identity history |
| Runtime `--test campaign_snapshot` | 2 passed: exact float/nondefault management/pending-stop roundtrip and mixed-owner/cursor/future/protection refusal; final run includes entry geometry mismatch rejection |
| Runtime `--test funding_history_snapshot` | 3 passed: original provenance, source/run/symbol/coverage corruption refusal and global source budget |
| Runtime `--lib compacted_original_sources_continue_and_read_identically` | 1 passed: compacted retained/fully empty history followed by native record/read parity |
| Final runtime `--test native_owner_snapshot` | 3 passed: actual stop fill/fees/closed totals; checkpoint REDUCE remains consumed then EXIT; pinned thesis pair fire and mandatory R5 exit all match after JSON owner restoration |
| Final runtime `--test kernel_pyramid` | 3 passed: original positive pyramid and kill controls; campaign JSON roundtrip after every cut preserves the exact transition chain, real PYRAMID order/fill, one consumed add and tightened protection |
| Runtime `--test arch_deps --test arch_kernel_purity` | 18 / 15 passed |
| Runtime clippy `--features live --lib --test campaign_snapshot --test native_owner_snapshot --test funding_history_snapshot --test kernel_pyramid -- -D warnings` | exit 0 |
| Domain/map snapshot test targets under clippy `-D warnings` | exit 0 |
| Manual safety invariant check over 14 touched production paths | PASS |
| rustfmt on 21 owned Rust paths and scoped `git diff --check` | exit 0 |

Initial compile found that StopLineAt has no serde implementation; composition was corrected to use the existing StopLineAtSnapshot. A test literal triggered clippy excessive-precision and was replaced by its exact representable spelling. A proposed map-test JSON check required an unavailable direct serde_json dependency; it was removed without changing dependencies. JSON coverage lives in the runtime campaign/thesis integration, which has the existing dependency. These failures preceded the successful final checks above.

The core tests compare the actual emitted transition rows/hash chain and subsequent economic/protection behavior. Other decision and lane owners remain resident in these tests, so this is not a full cold boot or full-state-plus-suffix acceptance, nor profitability evidence.

## Remaining work and resources

Remaining: registry and trusted artifact rebinding, complete map/scenario and other decision/input owners, immutable HOT seed/Tape references, Arrow IPC/zstd full-state artifact composition, verified artifact/ledger matching and suffix recovery; then resident CLI/supervisor/context/authority and real desk integration. No runtime, collector or live-store replay was started; no activation, secret, dependency, frozen package or ledger history was changed. Existing engine v47 semantics are unchanged.

Bounded domain/map/funding subtasks were assigned to the existing agents. The map and funding agents hit their usage limits; root inspected the resulting files, completed the integrations and ran the recorded checks. They were not retried or replaced by a paid-model escalation.

At 2026-10-05 20:22:58 KST, C: free space was 269,605,421,056 bytes and free physical memory was 2,833,200 KiB. These are host observations, not resident-kernel measurements. The shared build cache and the 50,384-byte package baseline needed by ongoing work were retained. No duplicate build target was created. The one known compiler diagnostic from this slice was removed with an exact, workspace-checked path (863 bytes reclaimed). Task scratch contains only the retained baseline; automatic temporary-store reclamation was not byte-instrumented. Unrelated existing files and worktree changes were preserved.
