//! Retention: storage policy contract and the automatic compression archive
//! (ARCHITECTURE.md §3-2 · §3-5 · §3-6 · §3-7, PLAN I20-b C10-05 · I20-f C10-17).
//!
//! File layout under `archive_root` (production `data/archive/`, ARCHITECTURE.md §3-2 row s):
//! - `<CLASS>/<store>/<partition>/part-<gen>.parquet` — verified archive copies (WARM tier);
//! - `_manifest/<store>.json` — per-store job manifest, the source of truth;
//! - `_staging/<job_id>/` — this writer's in-flight copy (marker `.archive_job.json`); other
//!   directories under `_staging/` (Python staging inputs) are never touched;
//! - `retention_log.jsonl` — append-only `RetentionApplied` chain;
//! - `.writer.lock` — single-writer lock (DP-1), held for a whole [`execute_archive_job`] run.
//!
//! [`execute_archive_job`] is the only public entry point that writes, renames or deletes; the
//! remaining public functions only read.
pub mod archive;
pub mod budget;
mod durable;
pub mod error;
pub mod job;
pub mod log;
pub mod manifest;
pub mod policy;
pub mod removal;
mod rows;
pub mod units;
pub mod writer_lock;

pub use archive::{
    ARCHIVE_ZSTD_LEVEL, ArchiveRequest, CopyExpectation, INPUT_GEN_TAG, JOB_ID_TAG, STAGING_DIR,
    SealRecord, StagedCopy, VerifyReport, build_job_entry, compute_job_id, compute_seal,
    resolve_archive_path, staging_dir, validate_archive_copy, validate_archive_request,
};
pub use budget::{FreeSpaceProbe, SystemFreeSpaceProbe, compute_required_free_bytes};
pub use error::RetentionError;
pub use job::{ArchiveOutcome, execute_archive_job};
pub use log::{
    ARCHIVE_TIER_WARM, RETENTION_LOG_FILE, RetentionAction, RetentionAppliedRecord,
    RetentionLogSummary, retention_log_path, validate_retention_log,
};
pub use manifest::{
    ArchiveJobEntry, ArchiveManifest, JobState, MANIFEST_DIR, MANIFEST_FORMAT, SourceRecord,
    load_manifest, manifest_path,
};
pub use policy::{
    ActiveTtl, CapSpec, DefectKind, PolicyDefect, Preflight, RetentionClass, STORAGE_POLICY_SCHEMA,
    SourceRemovalRule, StartGate, StoragePolicy, StoreSpec, WatermarkSpec, ZoneSpec,
    load_storage_policy, parse_storage_policy, validate_storage_policy,
};
pub use removal::{
    DEFAULT_SOURCE_REMOVAL_GRACE_MS, ORPHAN_STAGING_TTL_MS, SourceDisposition,
    evaluate_source_disposition,
};
pub use rows::LOGICAL_ROWS_HASH_TAG;
pub use units::{ByteSize, DecimalMilli, DurationMs};
pub use writer_lock::WRITER_LOCK_FILE;
