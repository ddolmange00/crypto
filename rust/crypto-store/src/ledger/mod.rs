//! Append-only decision ledger (ARCHITECTURE.md §3-2 row a · §6-1 · §6-2 · §6-4 · §5-7; PLAN I32
//! C80-05; STRATEGY.md T116 · T117).
//!
//! Production file `data/runtime_v3/ledger.sqlite3` (single file; replay runs use
//! `data/replay_v3/runs/<runkey16>/ledger.sqlite3`), next to it `<file>.lock` (single-writer
//! lockfile) and `<file>.blobs/<sha256>.json` (digest-path payloads). Checkpoint bodies live
//! outside the ledger (row b); the ledger holds their pointer row.
//!
//! **Table** `ledger(seq INTEGER PRIMARY KEY, kind, available_at_us, payload, chain_seq,
//! chain_head)`: `seq` 1, 2, … without gaps over all rows; `payload` = canonical JSON (§5-6)
//! ≤ 16 KiB, a larger payload is refused ([`LedgerError::PayloadTooLarge`]), never truncated;
//! `chain_head` = `h_n` of §5-7 (`h_0 = H("crypto.v3.chain.genesis" ‖ RunKey)`, `h_n =
//! H("crypto.v3.chain" ‖ h_{n-1} ‖ seq_n (u64 BE) ‖ H(canonical(transition_n)))`, computed with
//! `crypto_domain::fingerprint::DecisionChain`).
//!
//! **Chain ordinal** (§5-7 "Checkpoint는 체인에서 빼고 체인 값만 저장"; coordinator decision
//! 2026-09-26): `seq_n` in the chain is `chain_seq`, the ordinal of chained (non-`Checkpoint`)
//! rows 1, 2, 3, …, not the ledger `seq`. A `Checkpoint` row keeps its ledger seq, stores the
//! running `(chain_seq, h)` and never advances or shifts the chain, so live and replay chains
//! are equal wherever (non-deterministic) checkpoints fall. Partial-chain points `(seq, h)` and
//! `LedgerTail::chain.last_seq` use the ordinal.
//!
//! INSERT is the only row statement in this module; triggers abort row changes from anywhere.
//!
//! **API for the runtime** (ledger task, replay, recovery):
//! - [`LedgerWriter::open`]`(path, LedgerOptions{genesis, owner, policy, preflight, free_space})`
//!   → lockfile, create/verify, tail. [`LedgerWriter::tail`] gives `(last_seq, DecisionChain)`.
//! - [`LedgerWriter::append`]`(&[TransitionRecord], watermark)` → one step = one exclusive
//!   transaction, durable before return, [`AppendReceipt`]. `watermark` = the census step.
//! - [`LedgerWriter::externalize`] for a payload above 16 KiB, then `append` the returned record.
//! - [`LedgerWriter::append_checkpoint`]`(CheckpointFile, available_at, watermark)` after the
//!   checkpoint file is written and fsynced.
//! - [`LedgerWriter::try_truncate_wal`] / [`LedgerWriter::read_health`] for the §4-2 WAL task.
//! - [`LedgerReader::open`] (read-only) → [`LedgerReader::rows_after`] (seq order, paged),
//!   [`LedgerReader::verify`], [`LedgerReader::checkpoints`], [`LedgerReader::read_external_payload`].
//!
//! Decisions (canon silent or in conflict):
//! 1. **WAL mode** (§6-2 PRAGMA list): audit/replay readers never block the P0 commit and see
//!    every committed batch; `synchronous=FULL` keeps a commit through power loss (NORMAL can roll
//!    back in WAL). `BEGIN EXCLUSIVE` per batch behaves as a write lock that still admits readers.
//! 2. **Torn tail = recover by SQLite, refuse otherwise.** SQLite's WAL recovery ignores frames of
//!    a transaction whose commit frame is missing or torn, so the ledger reopens at the last
//!    complete batch; that batch was never acknowledged (append returns after commit). Any
//!    row-level violation found by the open-time verification (seq gap, chain mismatch,
//!    non-canonical payload, unknown kind, rotation rows) refuses the open
//!    ([`LedgerError::Corrupt`]); the ledger is never repaired or cut.
//! 3. **Chain input** = canonical `{"available_at","kind","payload"}` ([`record`] module docs).
//! 4. **Partial chain**: every `Checkpoint` row carries `(chain ordinal, h)`; in addition the writer adds a
//!    body-less `Checkpoint` row (`state: null`) at the end of the commit in which the chained
//!    transitions since the last `Checkpoint` row reach `partial_chain_interval` (a batch is never
//!    split, so a bracket can exceed the interval by one batch). The mark counts against the
//!    commit bound: when the commit is full it moves to the start of the next commit with room.
//!    Placement depends on the
//!    transition count and batch boundaries only (never on the watermark); the chain itself never
//!    depends on where any `Checkpoint` row falls (chain ordinal above).
//! 5. **Lanes** by kind ([`lane_of`]); W4/W5 shed P2/P3 rows, P0/P1 are never gated by free space
//!    (ENOSPC = [`LedgerError::DiskFull`], the W5 path). Canon conflict: §3-7 W4 writes "원장
//!    P0/P1만" but also requires `CapabilityDegraded/Recovered{STORAGE, W<n>}` (P3) to be recorded;
//!    those two kinds are admitted at W4/W5. The lead brief's "refuse on W4 like the lake writer"
//!    is applied to P2/P3 only, because §3-7 W4 explicitly keeps ledger P0/P1 writing.
//! 6. **P0 isolation (T117) inside the store**: rows keep kernel order within a batch; a commit is
//!    bounded (`max_rows_per_commit`, `max_bytes_per_commit`) so a P0 batch waits behind at most
//!    one bounded commit; checkpoint bodies and digest-path files are written outside the ledger
//!    transaction; the WAL truncate never waits (busy_timeout 0). The queue that puts P0 first
//!    and the `ProtectionState=degraded` display belong to the runtime ledger task.
//! 7. `SegmentOpened/Sealed` are refused until rotation exists (I34-b); a `Checkpoint` record
//!    cannot be appended generically (the writer fills its chain value).
//! 8. Genesis RunKey is stored once in `ledger_meta`; reopening with another RunKey is refused.
pub mod blob;
pub mod chain;
pub mod error;
pub mod lane;
pub mod lock;
pub mod policy;
pub mod reader;
pub mod record;
pub mod schema;
pub mod writer;

pub use blob::{blob_dir_of, blob_path};
pub use chain::LedgerTail;
pub use error::LedgerError;
pub use lane::{LedgerLane, Watermark, is_sheddable, lane_of};
pub use lock::{LockOwner, lock_path_of};
pub use policy::LedgerPolicy;
pub use reader::{LedgerReader, LedgerRows};
pub use record::{
    ChainMark, CheckpointFile, CheckpointRecord, EXTERNAL_PAYLOAD_KEY, ExternalPayloadRef,
    LedgerRow, TransitionRecord,
};
pub use schema::{LEDGER_FORMAT, LedgerMeta, ROW_PAYLOAD_LIMIT_BYTES};
pub use writer::{
    AppendReceipt, LedgerHealth, LedgerOptions, LedgerWriter, WalCheckpoint, WalCheckpointError,
    WalCheckpointStage,
};
