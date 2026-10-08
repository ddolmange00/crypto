//! Retention: storage policy contract and the automatic compression archive
//! (ARCHITECTURE.md §3-2 · §3-5 · §3-6 · §3-7, PLAN I20-b C10-05 · I20-f C10-17 · C10-18).
//!
//! File layout under `archive_root` (production `data/archive/`, ARCHITECTURE.md §3-2 row s):
//! - `<CLASS>/<store>/<partition>/part-<gen>.parquet` — archive copies (WARM tier): verified, or
//!   the kept copy of a `failed` job (unpublished, see `job::record_failed_copy`);
//! - `_manifest/<store>.json` — per-store job manifest, the source of truth;
//! - `_staging/<job_id>/` — this writer's in-flight copy (marker `.archive_job.json`), removed 24h
//!   after the marker's time once abandoned; a directory there without the marker is removed after
//!   3 quiet days ([`find_orphan_staging`]); plain files there are never touched;
//! - staging exports elsewhere inside the root (rows x·y `_legacy_staging/…`, written by Python) —
//!   sources of [`SourceRole::StagingExport`] jobs, unlinked after the 3-way match and the grace;
//! - `retention_log.jsonl` — append-only `RetentionApplied` chain;
//! - `.writer.lock` — single-writer lock (DP-1), held for a whole write run.
//!
//! [`execute_archive_job`] and [`execute_archive_maintenance`] are the only public entry points
//! that may remove originals. `publish_verified_copy` writes only its bounded copy/manifest
//! using the same primitives; it performs no original removal or generic GC.
pub mod archive;
pub mod audit;
pub mod checkpoint_audit;
pub mod budget;
pub mod cold_replica;
pub(crate) mod durable;
pub mod error;
pub mod job;
pub mod log;
pub mod maintenance;
pub mod manifest;
pub mod policy;
pub mod removal;
pub(crate) mod rows;
pub mod units;
pub mod writer_lock;

pub use archive::{
    ARCHIVE_ZSTD_LEVEL, ArchiveBounds, ArchiveRequest, CopyExpectation, INPUT_GEN_TAG, JOB_ID_TAG,
    STAGING_DIR, SealRecord, StagedCopy, VerifyReport, build_job_entry, compute_job_id,
    compute_seal, compute_seal_bounded, is_same_partition, is_staging_export_path,
    resolve_archive_path, staging_dir, validate_archive_copy, validate_archive_copy_bounded,
    validate_archive_request,
};
pub use budget::{FreeSpaceProbe, SystemFreeSpaceProbe, compute_required_free_bytes};
pub use audit::{RetentionAuditCursor, RetentionAuditFact, read_retention_audit_batch};
pub use checkpoint_audit::{
    CHECKPOINT_REPLACEMENT_POLICY, CheckpointRetirementApproval, CheckpointRetirementProof,
    MAX_CHECKPOINT_RETIREMENT_SOURCES, checkpoint_retirement_source_digest,
};
pub use cold_replica::{
    COLD_REPLICA_FILE, COLD_REPLICA_FORMAT, CheckedColdReplica, ColdReplicaBudget, ColdReplicaFile,
    ColdReplicaReceipt, ColdReplicaRoot,
};
pub use durable::{HashingReader, compute_file_sha256};
pub use error::RetentionError;
pub use job::{ArchiveOutcome, PublishedArchiveCopy, execute_archive_job, publish_verified_copy};
pub use log::{
    ARCHIVE_TIER_WARM, RETENTION_LOG_FILE, RetentionAction, RetentionAppliedRecord,
    RetentionLogSummary, retention_log_path, validate_retention_log,
};
pub use maintenance::{
    AppliedJob, MaintenanceOutcome, MaintenancePlan, PendingJob, PendingWork, RefusedJob,
    execute_archive_maintenance, plan_archive_maintenance,
};
pub use manifest::{
    ArchiveJobEntry, ArchiveManifest, JobState, MANIFEST_DIR, MANIFEST_FORMAT, SourceRecord,
    load_manifest, load_manifest_bounded, manifest_path,
};
pub use policy::{
    ActiveTtl, CapSpec, CensusSpec, DefectKind, PolicyDefect, Preflight, RetentionClass,
    STORAGE_POLICY_SCHEMA, SourceRemovalRule, SourceRole, StartGate, StoragePolicy, StoreSpec,
    WatermarkSpec, ZoneSpec, is_empty_value, load_storage_policy, parse_storage_policy,
    validate_storage_policy,
};
pub use removal::{
    DEFAULT_SOURCE_REMOVAL_GRACE_MS, ORPHAN_STAGING_TTL_MS, SourceDisposition,
    UNMARKED_STAGING_TTL_MS, evaluate_source_disposition, find_orphan_staging,
};
pub use rows::LOGICAL_ROWS_HASH_TAG;
pub use units::{ByteSize, DecimalMilli, DurationMs};
pub use writer_lock::WRITER_LOCK_FILE;
