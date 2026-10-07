//! Active Tape: the write-ahead record of every input the kernel consumes, in consumption order
//! (ARCHITECTURE.md §1-1 row 8 · §3-2 row h · §5-5 "라이브 소비 기록" · §5-6; storage policy row h:
//! RAW_ROLLING, "해당 시간", zone Z2, write failure = `CapabilityDegraded(TAPE)` → 신규 위험 0).
//!
//! Layout: `<root>/<yyyymmdd>/<HH>-<seg:04>.arrows` Arrow IPC stream segments ([`segment`]) and
//! `<root>/.writer.lock` (single writer, pid·boot_id). Row layout and canonical record encoding:
//! [`record`]. Writer: [`TapeWriter`] (durable per append, bounded segments, zone cap at segment
//! open, never stopped by W4). Reader for replay and the seal job: [`TapeReader`] (records in
//! `tape_seq` order, continuity checked, torn tails recognised).
//!
//! **API for the runtime**: `TapeWriter::open(root, TapeOptions{owner, policy, zone,
//! sealed_through})` →
//! `append(&[TapeRecord{key: TapeOrderKey, envelope: EventEnvelope, payload}])` before applying
//! the inputs → on error record `CapabilityDegraded(TAPE)` and take no new risk; `close()` on a
//! normal stop. Replay: `TapeReader::open(root)?.records()`.
//!
//! Decisions (canon silent or deviating):
//! 1. Segment names `<HH>-<seg>.arrows` instead of `<HH>.arrows` ([`segment`] module docs).
//! 2. Order = write order (`tape_seq`), not a re-sort by the §5-5 key: the key is recorded per
//!    record, but live dequeue order is what the kernel consumed, so replay must feed that order.
//! 3. The hour of a segment follows the newest `available_at` of an append and never goes back.
//! 4. Explicit hourly seal/composition APIs use certified `date=…/hour=….parquet` copies
//!    ([`sealed`]). Runtime scheduling and source removal remain the runtime owner's work.
pub mod error;
pub mod ingest_lease;
pub mod policy;
pub mod prefix;
pub mod reader;
pub mod record;
pub mod sealed;
pub mod segment;
pub mod writer;

pub use error::TapeError;
pub use ingest_lease::{
    INGEST_LEASE_VERSION, IngestLease, build_ingest_lease, decode_ingest_lease,
};
pub use policy::TapePolicy;
pub use prefix::{TapePrefix, physical_row_bytes};
pub use reader::{SegmentEnd, SegmentSummary, TapeReader, TapeRecords};
pub use record::{StoredTapeRecord, TAPE_SCHEMA, TapeRecord};
pub use sealed::{
    HourSeal, SealedTapeLimits, SealedTapeSource, TAPE_CATALOG_FILE, TAPE_SEAL_GRACE,
    TAPE_ZSTD_LEVEL, TapeSealBudget, TapeSealCompletion, TapeSealControl, TapeSealJob,
    TapeSealPhase, TapeSealStage, TapeSealStatus, UninterruptedTapeSeal,
};
pub use segment::{MAX_SEGMENT_INDEX, SEGMENT_SUFFIX, SegmentId, TAPE_WRITER_LOCK, list_segments};
pub use writer::{TapeOptions, TapeReceipt, TapeWriter};
