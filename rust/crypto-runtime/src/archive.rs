//! `crypto-runtime archive seal|verify` (ARCHITECTURE.md §3-2 rows s·x·y · §3-6). The archive
//! steps themselves are `crypto_store::retention`; this module only turns a storage-policy row
//! into an archive request, checks that the row agrees with ARCHITECTURE.md §3-2 (the
//! `maintain --plan` comparison) and that the sources belong to it, and reads a job back from its
//! manifest.
use std::path::{Component, Path, PathBuf};

use crypto_store::retention::{
    ArchiveRequest, CopyExpectation, DEFAULT_SOURCE_REMOVAL_GRACE_MS, FreeSpaceProbe, JobState,
    RetentionAction, RetentionError, SourceDisposition, StoragePolicy, StoreSpec, VerifyReport,
    execute_archive_job, load_manifest, load_storage_policy, manifest_path, resolve_archive_path,
    validate_archive_copy, validate_archive_request, validate_storage_policy,
};

use crate::error::StorageCommandError;
use crate::maintain::arch_table::{ArchMismatch, evaluate_arch_mismatches, load_arch_store_rows};
use crate::maintain::disk_usage::{
    LOCATION_SEPARATOR, LocationPrefix, build_prefix_path, compute_location_prefix,
};

/// Inputs of `archive seal`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SealCommand {
    pub policy_path: PathBuf,
    /// ARCHITECTURE.md, whose §3-2 row must agree with the policy row (the `maintain --plan`
    /// comparison).
    pub arch_path: PathBuf,
    pub archive_root: PathBuf,
    /// Repository root the policy row locations are relative to.
    pub repo_root: PathBuf,
    /// Storage policy row id (ARCHITECTURE.md §3-2 `#`); also the archive store name.
    pub store_id: String,
    pub partition: String,
    /// Data schema version written to the manifest and the Parquet metadata.
    pub schema_version: String,
    /// Arrow IPC stream files in sort-key order; the order is kept (it is part of the logical
    /// hash), a path listed twice is refused.
    pub sources: Vec<PathBuf>,
}

/// What `archive seal` reports.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SealResult {
    pub job_id: String,
    pub row_count: i64,
    pub logical_hash: String,
    pub dst_path: PathBuf,
    pub state: JobState,
    pub source_disposition: SourceDisposition,
    pub recorded: Vec<RetentionAction>,
    /// Torn `retention_log.jsonl` tail bytes the job removed before verifying the log (0 = none).
    pub removed_log_tail_bytes: u64,
}

/// Policy row `store_id`.
pub fn find_policy_store<'a>(
    policy: &'a StoragePolicy,
    store_id: &str,
) -> Result<&'a StoreSpec, StorageCommandError> {
    policy
        .stores
        .iter()
        .find(|store| store.id == store_id)
        .ok_or_else(|| StorageCommandError::UnknownStore(store_id.to_string()))
}

/// Archive request for policy row `store`: class and source role from the row (rows x·y =
/// staging exports, unlinked after the 3-way match and the grace; the copy keeps the class),
/// `policy_id` = `<policy_id>/<row id>`, sources made absolute in the caller's order (the
/// partition content is their concatenation in that order), default reader grace, StorageBudget
/// preflight values of the policy `[preflight]`.
pub fn build_archive_request(
    policy: &StoragePolicy,
    store: &StoreSpec,
    command: &SealCommand,
) -> Result<ArchiveRequest, StorageCommandError> {
    let sources = command
        .sources
        .iter()
        .map(|source| build_absolute_path(source))
        .collect::<Result<Vec<_>, _>>()?;
    Ok(ArchiveRequest {
        archive_root: build_absolute_path(&command.archive_root)?,
        store: store.id.clone(),
        partition: command.partition.clone(),
        class: store.class,
        source_role: store.source_role,
        policy_id: format!("{}/{}", policy.policy_id, store.id),
        schema_version: command.schema_version.clone(),
        sources,
        source_removal_grace_ms: DEFAULT_SOURCE_REMOVAL_GRACE_MS,
        preflight: policy.preflight.clone(),
    })
}

/// Every source lies under the fixed prefix of one of the row's locations (the `maintain --plan`
/// rule, [`compute_location_prefix`], joined to the absolute `repo_root`); a `..` component is
/// refused. A row without a location inside the repository (absolute or tool-defined path, such
/// as row w) accepts no source. Lexical check on absolute paths: links are not resolved.
pub fn validate_source_locations(
    store: &StoreSpec,
    sources: &[PathBuf],
    repo_root: &Path,
) -> Result<(), StorageCommandError> {
    let roots: Vec<PathBuf> = store
        .path
        .split(LOCATION_SEPARATOR)
        .filter_map(|location| match compute_location_prefix(location) {
            LocationPrefix::Relative(prefix) => Some(build_prefix_path(
                &build_plain_drive_path(repo_root),
                &prefix,
            )),
            LocationPrefix::Unmeasured(_) => None,
        })
        .collect();
    if roots.is_empty() {
        return Err(StorageCommandError::StoreOutsideRepository {
            store: store.id.clone(),
        });
    }
    for source in sources {
        let climbs = source
            .components()
            .any(|component| component == Component::ParentDir);
        let plain = build_plain_drive_path(source);
        if climbs || !roots.iter().any(|root| plain.starts_with(root)) {
            return Err(StorageCommandError::SourceOutsideStore {
                store: store.id.clone(),
                path: source.clone(),
                locations: store.path.clone(),
            });
        }
    }
    Ok(())
}

/// The same absolute path without a Windows verbatim prefix (`\\?\C:\x` → `C:\x`,
/// `\\?\UNC\s\x` → `\\s\x`), so the lexical location check compares one spelling. The resident
/// canonicalizes its repository root (verbatim) and records seal sources that way, while
/// `maintain --once` uses `std::path::absolute` (plain): `Path::starts_with` compares the prefix
/// component, so every Tape source removal was refused (2026-10-07~10 maintain log).
fn build_plain_drive_path(path: &Path) -> PathBuf {
    use std::path::Prefix;
    let mut components = path.components();
    let Some(Component::Prefix(prefix)) = components.next() else {
        return path.to_path_buf();
    };
    let head = match prefix.kind() {
        Prefix::VerbatimDisk(drive) => format!("{}:", char::from(drive)),
        Prefix::VerbatimUNC(server, share) => format!(
            r"\\{}\{}",
            server.to_string_lossy(),
            share.to_string_lossy()
        ),
        _ => return path.to_path_buf(),
    };
    let mut plain = PathBuf::from(head);
    plain.extend(components);
    plain
}

/// The row's ARCHITECTURE.md §3-2 comparison, exactly as `maintain --plan` reports it (id, name,
/// class, override that would loosen the source-removal rule): any ARCH mismatch of this row is
/// [`StorageCommandError::ArchMismatch`]. Mismatches of other rows do not concern this row.
pub fn validate_arch_row(
    policy: &StoragePolicy,
    store: &StoreSpec,
    arch_path: &Path,
) -> Result<(), StorageCommandError> {
    let arch_rows = load_arch_store_rows(arch_path)?;
    let mismatches: Vec<ArchMismatch> = evaluate_arch_mismatches(policy, &arch_rows)
        .mismatches
        .into_iter()
        .filter(|mismatch| mismatch.store_id() == store.id)
        .collect();
    if mismatches.is_empty() {
        Ok(())
    } else {
        Err(StorageCommandError::ArchMismatch {
            store: store.id.clone(),
            mismatches,
        })
    }
}

/// Runs one archive job (`crypto_store::retention::execute_archive_job`) at `now_ms`, with
/// `free_space` answering the StorageBudget preflight. Refused before the archive root is touched:
/// a policy with any defect, an unknown row, a row that disagrees with ARCHITECTURE.md §3-2
/// ([`validate_arch_row`]), an invalid request (non-archivable class such as BUILD_ARTIFACT,
/// duplicate source, staging export outside the archive root …), a source outside the row's
/// locations.
pub fn execute_archive_seal(
    command: &SealCommand,
    free_space: &dyn FreeSpaceProbe,
    now_ms: i64,
) -> Result<SealResult, StorageCommandError> {
    let policy = load_storage_policy(&command.policy_path)?;
    let defects = validate_storage_policy(&policy);
    if !defects.is_empty() {
        return Err(StorageCommandError::PolicyDefects(defects));
    }
    let store = find_policy_store(&policy, &command.store_id)?;
    validate_arch_row(&policy, store, &command.arch_path)?;
    let request = build_archive_request(&policy, store, command)?;
    validate_archive_request(&request)?;
    let repo_root = build_absolute_path(&command.repo_root)?;
    validate_source_locations(store, &request.sources, &repo_root)?;
    let outcome = execute_archive_job(&request, free_space, now_ms)?;
    let manifest = load_manifest(&request.archive_root, &request.store)?;
    let entry =
        manifest
            .find_job(&outcome.job_id)
            .ok_or_else(|| StorageCommandError::UnknownJob {
                store: request.store.clone(),
                job_id: outcome.job_id.clone(),
            })?;
    Ok(SealResult {
        job_id: outcome.job_id,
        row_count: entry.row_count,
        logical_hash: entry.logical_hash.clone(),
        dst_path: outcome.dst_path,
        state: outcome.state,
        source_disposition: outcome.source_disposition,
        recorded: outcome.recorded,
        removed_log_tail_bytes: outcome.removed_log_tail_bytes,
    })
}

/// Re-reads the published copy of `job_id` and compares rows, logical hash and file sha256 with
/// the manifest record. An unreadable copy is a mismatch (`read_error` set), never a pass.
pub fn validate_archive_job(
    archive_root: &Path,
    store: &str,
    job_id: &str,
) -> Result<VerifyReport, StorageCommandError> {
    let is_name = !store.is_empty()
        && store
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-');
    if !is_name {
        return Err(StorageCommandError::InvalidStoreName(store.to_string()));
    }
    let root = build_absolute_path(archive_root)?;
    let manifest = load_manifest(&root, store)?;
    let entry = manifest
        .find_job(job_id)
        .ok_or_else(|| StorageCommandError::UnknownJob {
            store: store.to_string(),
            job_id: job_id.to_string(),
        })?;
    let (true, Some(sha256)) = (entry.state.is_published(), entry.dst_sha256.clone()) else {
        return Err(StorageCommandError::JobNotPublished {
            job_id: job_id.to_string(),
            state: entry.state,
        });
    };
    let row_count =
        u64::try_from(entry.row_count).map_err(|_| RetentionError::ManifestInvalid {
            path: manifest_path(&root, store),
            reason: format!("job {job_id} has a negative row_count {}", entry.row_count),
        })?;
    let expected = CopyExpectation {
        row_count,
        logical_hash: entry.logical_hash.clone(),
        sha256,
    };
    Ok(validate_archive_copy(
        &resolve_archive_path(&root, &entry.dst_path),
        &expected,
    ))
}

/// `job_id=<id> rows=<n> logical_hash=<hex> dst=<path> state=<state> source=<disposition>
/// removed_log_tail_bytes=<n>` (> 0 = a torn retention-log tail from a crashed append was removed).
pub fn build_seal_line(result: &SealResult) -> String {
    let state = match result.state {
        JobState::Staged => "staged",
        JobState::Verified => "verified",
        JobState::SourceRemoved => "source_removed",
        JobState::Failed => "failed",
    };
    let source = match result.source_disposition {
        SourceDisposition::NotVerified => "not_verified".to_string(),
        SourceDisposition::GracePending { remaining_ms } => {
            format!("grace_pending_ms={remaining_ms}")
        }
        SourceDisposition::RemovalDue => "removal_due".to_string(),
        SourceDisposition::Removed => "removed".to_string(),
        SourceDisposition::ColdCopyRequired => "cold_copy_required".to_string(),
        SourceDisposition::RetainedUntilDemoted => "retained_until_demoted".to_string(),
        SourceDisposition::NotArchivable => "not_archivable".to_string(),
    };
    format!(
        "job_id={} rows={} logical_hash={} dst={} state={state} source={source} removed_log_tail_bytes={}",
        result.job_id,
        result.row_count,
        result.logical_hash,
        result.dst_path.display(),
        result.removed_log_tail_bytes
    )
}

/// `rows_equal=<bool> logical_hash_equal=<bool> sha256_equal=<bool>`.
pub fn build_verify_line(report: &VerifyReport) -> String {
    format!(
        "rows_equal={} logical_hash_equal={} sha256_equal={}",
        report.rows_equal, report.logical_hash_equal, report.sha256_equal
    )
}

fn build_absolute_path(path: &Path) -> Result<PathBuf, StorageCommandError> {
    std::path::absolute(path).map_err(StorageCommandError::io(path))
}
