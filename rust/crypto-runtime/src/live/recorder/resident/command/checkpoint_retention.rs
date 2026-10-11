//! Read-only, stopped-writer checkpoint maintenance inventory. Never opens a ledger writer,
//! removes a file, or interprets a copy receipt as operator approval.
use super::{ResidentConfig, checkpoint_limits, fail, read_pinned};
use crate::live::error::LiveError;
use crypto_domain::canonical::{encode_canonical, tagged_hash};
use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind;
use crypto_store::checkpoint::{
    CheckpointRetentionPolicy, CheckpointRetentionSelection, DatedCheckpoint,
    PackedCheckpointReceipt, checkpoint_physical_files, read_packed_checkpoint_receipts,
    select_checkpoint_retention, verify_packed_checkpoint_receipt,
};
use crypto_store::ledger::{CheckpointFile, LedgerPolicy, LedgerReader, lock_path_of};
use serde::Serialize;
use std::collections::{BTreeMap, BTreeSet};
use std::fs::File;
use std::path::Path;

#[derive(Debug, Serialize)]
pub struct CheckpointMaintenanceItem {
    #[serde(flatten)]
    pub retained: CheckpointRetentionSelection,
    pub original_present: bool,
    pub physical_file_bytes: u64,
    pub physical_size_alert: bool,
    pub protected_basis: bool,
    pub current: bool,
    pub packed_receipt: Option<PackedCheckpointReceipt>,
    pub grace_until_ms: Option<i64>,
    /// This is eligibility after grace only. It does NOT authorize unlink or establish P3 audit.
    pub redundant_raw_after_grace: bool,
}

#[derive(Debug, Serialize)]
pub struct CheckpointMaintenancePlan {
    pub schema: &'static str,
    pub as_of_ms: i64,
    pub plan_digest: String,
    pub run_key: String,
    pub ledger_seq: u64,
    pub decision_hash: String,
    pub policy: CheckpointRetentionPolicy,
    pub items: Vec<CheckpointMaintenanceItem>,
    pub immutable_inputs: Vec<CheckpointFile>,
    pub raw_bytes_after_grace: u64,
    pub raw_bytes_grace_elapsed: u64,
    pub all_candidate_grace_until_ms: Option<i64>,
    pub removal_authorized: bool,
    /// A durable revocation changes later approval identity without editing the old plan/log.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub previous_cancellation: Option<crypto_store::retention::RetentionAuditCursor>,
    /// File-removal prerequisites only. This read-only plan never establishes a native P3 ACK.
    pub blockers: Vec<&'static str>,
}

/// Completes source/copy/dependency authentication under the original writer lease. No current
/// wall clock is trusted from a checkpoint or mtime. The CLI supplies its measured clock.
pub fn build_checkpoint_maintenance_plan(
    config_path: &Path,
    repo_root: &Path,
    now_ms: i64,
) -> Result<CheckpointMaintenancePlan, LiveError> {
    let root = repo_root.canonicalize().map_err(fail)?;
    let config = ResidentConfig::read(config_path, &root).map_err(fail)?;
    let lease = File::open(lock_path_of(&config.ledger_path)).map_err(fail)?;
    lease
        .try_lock()
        .map_err(|error| fail(format!("checkpoint plan requires stopped writer: {error}")))?;
    let ledger = LedgerReader::open(&config.ledger_path, &LedgerPolicy::default()).map_err(fail)?;
    build_checkpoint_maintenance_plan_locked(&config, &ledger, &root, now_ms)
}

/// Caller holds the original ledger writer lease for this plan and any dependent maintenance.
pub(super) fn build_checkpoint_maintenance_plan_locked(
    config: &ResidentConfig,
    ledger: &LedgerReader,
    repo_root: &Path,
    now_ms: i64,
) -> Result<CheckpointMaintenancePlan, LiveError> {
    let tail = ledger.verify().map_err(fail)?;
    let original =
        read_pinned(config)?.ok_or_else(|| fail("checkpoint plan requires original inputs"))?;
    original.genesis().validate_ledger(ledger).map_err(fail)?;
    let limits = checkpoint_limits(config).artifact;
    let policy = CheckpointRetentionPolicy::INITIAL;
    let as_of = Ts(now_ms
        .checked_mul(1000)
        .ok_or_else(|| fail("checkpoint plan time overflow"))?);
    // Files the resident retired itself (journaled, superseded) are not plan inputs.
    let retired = crypto_store::checkpoint::read_retired_checkpoints(
        &config.checkpoint_root,
        &config.checkpoint_directory,
    )
    .map_err(fail)?;
    let mut selected =
        select_checkpoint_retention(read_pointers(ledger, policy.max_pointers)?, as_of, policy)
            .map_err(fail)?;
    selected.retain(|row| !retired.contains(&row.checkpoint.file.path));
    let latest = selected
        .last()
        .ok_or_else(|| fail("checkpoint plan has no full checkpoint"))?
        .checkpoint
        .seq;
    let receipts = read_packed_checkpoint_receipts(
        &config.checkpoint_root,
        &config.checkpoint_directory,
        limits,
        super::packing::MAX_CATALOG_BYTES,
    )
    .map_err(fail)?;
    let mut copies = BTreeMap::new();
    for receipt in receipts {
        if receipt.verified_at_ms > now_ms {
            return Err(fail("checkpoint receipt is in the future"));
        }
        verify_packed_checkpoint_receipt(
            &config.checkpoint_root,
            &config.checkpoint_directory,
            &receipt,
            limits,
        )
        .map_err(fail)?;
        copies.insert(receipt.original.path.clone(), receipt);
    }
    validate_registered_copies(config, &copies)?;
    let immutable_inputs = vec![original.seed().clone(), original.auxiliary().clone()];
    let mut protected = BTreeSet::new();
    for pointer in &immutable_inputs {
        for file in
            checkpoint_physical_files(&config.checkpoint_root, pointer, limits).map_err(fail)?
        {
            protected.insert(file.path);
        }
        protected.insert(pointer.path.clone());
    }
    for receipt in copies.values() {
        protected.insert(receipt.basis.path.clone());
    }
    let mut physical_sizes = BTreeMap::new();
    for row in &selected {
        let pointer = &row.checkpoint.file;
        let files =
            checkpoint_physical_files(&config.checkpoint_root, pointer, limits).map_err(fail)?;
        let present = config
            .checkpoint_root
            .join(&pointer.path)
            .try_exists()
            .map_err(fail)?;
        let size = if present {
            pointer.bytes
        } else {
            copies
                .get(&pointer.path)
                .ok_or_else(|| fail("missing original lacks verified copy receipt"))?
                .physical
                .bytes
        };
        physical_sizes.insert(row.checkpoint.seq, (present, size));
        for file in files.into_iter().filter(|file| file.path != pointer.path) {
            protected.insert(file.path);
        }
    }
    // A physical file may have several immutable ledger pointers. Protect every alias of a
    // monthly/current checkpoint, not only the row that happened to win the selection.
    for row in &selected {
        if row.monthly_sor || row.checkpoint.seq == latest {
            protected.insert(row.checkpoint.file.path.clone());
        }
    }
    let mut matched_copies = BTreeSet::new();
    let mut items = Vec::with_capacity(selected.len());
    for retained in selected {
        let file = &retained.checkpoint.file;
        let packed_receipt = copies.get(&file.path).cloned();
        if packed_receipt.is_some() {
            matched_copies.insert(file.path.clone());
        }
        if packed_receipt
            .as_ref()
            .is_some_and(|receipt| receipt.original != *file)
        {
            return Err(fail(
                "checkpoint receipt differs from original ledger identity",
            ));
        }
        let grace_until_ms = packed_receipt
            .as_ref()
            .map(|receipt| {
                receipt
                    .verified_at_ms
                    .checked_add(crypto_store::retention::DEFAULT_SOURCE_REMOVAL_GRACE_MS)
                    .ok_or_else(|| fail("checkpoint grace overflow"))
            })
            .transpose()?;
        let (original_present, physical_file_bytes) = physical_sizes[&retained.checkpoint.seq];
        let current = retained.checkpoint.seq == latest;
        let protected_basis = protected.contains(&file.path);
        let redundant_raw_after_grace = original_present
            && packed_receipt.is_some()
            && !retained.monthly_sor
            && !protected_basis
            && !current;
        items.push(CheckpointMaintenanceItem {
            original_present,
            physical_file_bytes,
            physical_size_alert: physical_file_bytes > policy.alert_bytes,
            current,
            protected_basis,
            packed_receipt,
            grace_until_ms,
            redundant_raw_after_grace,
            retained,
        });
    }
    if matched_copies.len() != copies.len() {
        return Err(fail(
            "checkpoint copy catalog has no matching original ledger pointer",
        ));
    }
    if ledger.verify().map_err(fail)? != tail {
        return Err(fail("checkpoint plan original ledger changed"));
    }
    let run_key = ledger.meta().genesis.0.to_hex();
    let decision_hash = tail.chain.head.to_hex();
    let storage =
        crypto_store::retention::load_storage_policy(&config.storage_policy).map_err(fail)?;
    let archive_root =
        crate::maintain::disk_usage::read_archive_root(&storage.stores, repo_root).map_err(fail)?;
    let previous_cancellation = crypto_store::checkpoint::read_checkpoint_retirement_cancellation(
        &archive_root,
        ledger.meta().genesis.0,
        as_of,
        super::checkpoint_retirement::MAX_RETIREMENT_JOURNAL_BYTES,
    )
    .map_err(fail)?;
    let mut digest_input = serde_json::json!({"run_key":run_key,"ledger_seq":tail.last_seq,
        "decision_hash":decision_hash,"policy":policy,"items":items,"immutable_inputs":immutable_inputs});
    if let Some(cursor) = previous_cancellation {
        digest_input["previous_cancellation"] = serde_json::to_value(cursor).map_err(fail)?;
    }
    let canonical = encode_canonical(&digest_input).map_err(fail)?;
    let plan_digest = crypto_domain::ids::Digest32(tagged_hash(
        "crypto.v3.CheckpointMaintenancePlan.v1",
        &canonical,
    ))
    .to_hex();
    let candidates: BTreeMap<_, _> = items
        .iter()
        .filter(|item| item.redundant_raw_after_grace)
        .map(|item| (&item.retained.checkpoint.file.path, item))
        .collect();
    let sum_bytes = |elapsed_only: bool| {
        candidates
            .values()
            .filter(|item| {
                !elapsed_only || item.grace_until_ms.is_some_and(|until| until <= now_ms)
            })
            .try_fold(0u64, |total, item| {
                total
                    .checked_add(item.retained.checkpoint.file.bytes)
                    .ok_or_else(|| fail("checkpoint plan byte total overflow"))
            })
    };
    let blockers = std::iter::once("EXPLICIT_ORIGINAL_REMOVAL_APPROVAL_REQUIRED")
        .chain(
            candidates
                .values()
                .any(|item| item.grace_until_ms.is_some_and(|until| until > now_ms))
                .then_some("CHECKPOINT_READER_GRACE_REQUIRED"),
        )
        .collect();
    Ok(CheckpointMaintenancePlan {
        schema: "crypto.v3.CheckpointMaintenancePlan.v1",
        as_of_ms: now_ms,
        plan_digest,
        run_key,
        ledger_seq: tail.last_seq,
        decision_hash,
        policy,
        raw_bytes_after_grace: sum_bytes(false)?,
        raw_bytes_grace_elapsed: sum_bytes(true)?,
        all_candidate_grace_until_ms: candidates
            .values()
            .filter_map(|item| item.grace_until_ms)
            .max(),
        items,
        immutable_inputs,
        removal_authorized: false,
        previous_cancellation,
        blockers,
    })
}

fn read_pointers(ledger: &LedgerReader, maximum: usize) -> Result<Vec<DatedCheckpoint>, LiveError> {
    let mut pointers = Vec::new();
    for row in ledger.rows_after(0) {
        let row = row.map_err(fail)?;
        if row.kind != DurableTransitionKind::Checkpoint {
            continue;
        }
        let checkpoint = row
            .checkpoint()
            .ok_or_else(|| fail("invalid checkpoint ledger row"))?;
        if let Some(file) = checkpoint.state {
            if pointers.len() >= maximum {
                return Err(fail("checkpoint inventory resource ceiling"));
            }
            pointers.push(DatedCheckpoint {
                seq: row.seq,
                available_at: row.available_at,
                file,
            });
        }
    }
    Ok(pointers)
}

fn validate_registered_copies(
    config: &ResidentConfig,
    copies: &BTreeMap<String, PackedCheckpointReceipt>,
) -> Result<(), LiveError> {
    let known: BTreeSet<_> = copies
        .values()
        .map(|receipt| config.checkpoint_root.join(&receipt.physical.path))
        .collect();
    for entry in std::fs::read_dir(config.checkpoint_root.join(&config.checkpoint_directory))
        .map_err(fail)?
    {
        let entry = entry.map_err(fail)?;
        if entry
            .path()
            .extension()
            .is_some_and(|value| value == "packed")
            && !known.contains(&entry.path())
        {
            return Err(fail(
                "unregistered packed checkpoint dependency; plan refused",
            ));
        }
    }
    Ok(())
}
