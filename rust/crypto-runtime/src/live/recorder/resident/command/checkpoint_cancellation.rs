//! Revoke a prepared native maintenance plan under both existing original writer leases.
use super::checkpoint_retirement::{MAX_RETIREMENT_JOURNAL_BYTES, validate_journal_admission};
use super::{ResidentConfig, checkpoint_limits, fail, read_pinned};
use crate::live::error::LiveError;
use crypto_domain::ids::Digest32;
use crypto_store::{
    checkpoint::{
        CheckpointError, CheckpointRetirementBinding, CheckpointRetirementCancellationOutcome,
        CheckpointRetirementCancellationRequest, cancel_checkpoint_retirement,
    },
    ledger::{LedgerPolicy, LedgerReader, lock_path_of},
    retention::{FreeSpaceProbe, RetentionClass, SourceRole, load_storage_policy},
};
use std::{fs::File, path::PathBuf};

pub struct CheckpointCancelCommand {
    pub config_path: PathBuf,
    pub repo_root: PathBuf,
    pub approved_plan: Digest32,
    pub reason: String,
}

pub fn execute_checkpoint_retirement_cancellation(
    command: &CheckpointCancelCommand,
    now_ms: i64,
    probe: &dyn FreeSpaceProbe,
) -> Result<CheckpointRetirementCancellationOutcome, LiveError> {
    let root = command.repo_root.canonicalize().map_err(fail)?;
    let config = ResidentConfig::read(&command.config_path, &root).map_err(fail)?;
    let lease = File::open(lock_path_of(&config.ledger_path)).map_err(fail)?;
    lease.try_lock().map_err(|e| {
        fail(format!(
            "checkpoint cancellation requires stopped writer: {e}"
        ))
    })?;
    let ledger = LedgerReader::open(&config.ledger_path, &LedgerPolicy::default()).map_err(fail)?;
    let before = ledger.verify().map_err(fail)?;
    read_pinned(&config)?
        .ok_or_else(|| fail("cancellation requires original inputs"))?
        .genesis()
        .validate_ledger(&ledger)
        .map_err(fail)?;
    let storage = load_storage_policy(&config.storage_policy).map_err(fail)?;
    let owner = crate::archive::find_policy_store(&storage, "b").map_err(fail)?;
    if owner.class != RetentionClass::SorPermanent || owner.source_role != SourceRole::Original {
        return Err(fail("cancellation requires original checkpoint owner b"));
    }
    let archive_root =
        crate::maintain::disk_usage::read_archive_root(&storage.stores, &root).map_err(fail)?;
    let request = CheckpointRetirementCancellationRequest {
        checkpoint_root: config.checkpoint_root.clone(),
        checkpoint_directory: config.checkpoint_directory.clone(),
        archive_root: archive_root.clone(),
        approved_plan: command.approved_plan,
        binding: CheckpointRetirementBinding {
            run_key: ledger.meta().genesis.0,
            ledger_seq: before.last_seq,
            decision_hash: before.chain.head,
        },
        checkpoint_limits: checkpoint_limits(&config).artifact,
        max_catalog_bytes: super::packing::MAX_CATALOG_BYTES,
        max_journal_bytes: MAX_RETIREMENT_JOURNAL_BYTES,
        now_ms,
        reason: command.reason.clone(),
    };
    let result = cancel_checkpoint_retirement(&request, |planned, approval| {
        let row = ledger
            .read_row(approval.ledger_seq)
            .map_err(|e| CheckpointError::Format(e.to_string()))?
            .ok_or_else(|| CheckpointError::Format("approved ledger prefix disappeared".into()))?;
        if row.chain_head != approval.decision_hash {
            return Err(CheckpointError::Format(
                "approved original ledger prefix differs".into(),
            ));
        }
        validate_journal_admission(
            &storage,
            &config.architecture,
            &root,
            &archive_root,
            planned,
            probe,
        )
        .map_err(|e| CheckpointError::Format(e.to_string()))
    })
    .map_err(fail)?;
    if ledger.verify().map_err(fail)? != before {
        return Err(fail("checkpoint cancellation original ledger changed"));
    }
    Ok(result)
}
