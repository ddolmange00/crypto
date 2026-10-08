//! Explicit approved maintenance; no runtime start, authority change, or direct ledger append.
use super::checkpoint_retention::build_checkpoint_maintenance_plan_locked;
use super::{ResidentConfig, checkpoint_limits, fail};
use crate::live::error::LiveError;
use crypto_domain::ids::Digest32;
use crypto_store::checkpoint::{
    CheckpointError, CheckpointRetirementBinding, CheckpointRetirementOutcome,
    CheckpointRetirementRequest, execute_checkpoint_retirement,
};
use crypto_store::ledger::{LedgerPolicy, LedgerReader, lock_path_of};
use crypto_store::retention::{
    FreeSpaceProbe, RetentionClass, SourceRole, StoragePolicy, compute_required_free_bytes,
    load_storage_policy,
};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::File;
use std::path::{Path, PathBuf};

// # unverified initial resource ceiling for the existing audit source, never a truncation rule.
pub(super) const MAX_RETIREMENT_JOURNAL_BYTES: usize = 16 << 20;

pub struct CheckpointRetireCommand {
    pub config_path: PathBuf,
    pub repo_root: PathBuf,
    /// Exact read-only plan reviewed and authorized by the operator; no implicit default.
    pub approved_plan: Digest32,
}

pub fn execute_approved_checkpoint_retirement(
    command: &CheckpointRetireCommand,
    now_ms: i64,
    probe: &dyn FreeSpaceProbe,
) -> Result<CheckpointRetirementOutcome, LiveError> {
    let root = command.repo_root.canonicalize().map_err(fail)?;
    let config = ResidentConfig::read(&command.config_path, &root).map_err(fail)?;
    let lease = File::open(lock_path_of(&config.ledger_path)).map_err(fail)?;
    lease.try_lock().map_err(|error| {
        fail(format!(
            "checkpoint retirement requires stopped writer: {error}"
        ))
    })?;
    let ledger = LedgerReader::open(&config.ledger_path, &LedgerPolicy::default()).map_err(fail)?;
    let before = ledger.verify().map_err(fail)?;
    let plan = build_checkpoint_maintenance_plan_locked(&config, &ledger, &root, now_ms)?;
    let storage = load_storage_policy(&config.storage_policy).map_err(fail)?;
    let owner = crate::archive::find_policy_store(&storage, "b").map_err(fail)?;
    // Policy row b uses SOR_PERMANENT for its monthly archive target (arch_override). This
    // separate replacement path selects only nonmonthly DERIVED sources and preserves bases.
    if owner.class != RetentionClass::SorPermanent || owner.source_role != SourceRole::Original {
        return Err(fail(
            "checkpoint retirement requires the original checkpoint owner b",
        ));
    }
    let mut protected: BTreeSet<_> = plan
        .immutable_inputs
        .iter()
        .map(|p| p.path.clone())
        .collect();
    let mut eligible = BTreeMap::new();
    for item in &plan.items {
        if item.protected_basis || item.current || item.retained.monthly_sor {
            protected.insert(item.retained.checkpoint.file.path.clone());
        } else if let Some(receipt) = &item.packed_receipt {
            eligible.insert(receipt.original.path.clone(), receipt.clone());
        }
    }
    let eligible: Vec<_> = eligible.into_values().collect();
    let paths: Vec<_> = eligible
        .iter()
        .map(|r| config.checkpoint_root.join(&r.original.path))
        .collect();
    crate::archive::validate_source_locations(owner, &paths, &root).map_err(fail)?;
    let archive_root =
        crate::maintain::disk_usage::read_archive_root(&storage.stores, &root).map_err(fail)?;
    let request = CheckpointRetirementRequest {
        checkpoint_root: config.checkpoint_root.clone(),
        checkpoint_directory: config.checkpoint_directory.clone(),
        archive_root: archive_root.clone(),
        approved_plan: command.approved_plan,
        current_plan: Digest32::from_hex(&plan.plan_digest).map_err(fail)?,
        binding: CheckpointRetirementBinding {
            run_key: ledger.meta().genesis.0,
            ledger_seq: before.last_seq,
            decision_hash: before.chain.head,
        },
        eligible,
        protected,
        checkpoint_limits: checkpoint_limits(&config).artifact,
        max_catalog_bytes: super::packing::MAX_CATALOG_BYTES,
        max_journal_bytes: MAX_RETIREMENT_JOURNAL_BYTES,
        now_ms,
    };
    let outcome = execute_checkpoint_retirement(&request, |planned, approval| {
        let row = ledger
            .read_row(approval.ledger_seq)
            .map_err(|error| CheckpointError::Format(error.to_string()))?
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
        .map_err(|error| CheckpointError::Format(error.to_string()))
    })
    .map_err(fail)?;
    if ledger.verify().map_err(fail)? != before {
        return Err(fail("checkpoint retirement original ledger changed"));
    }
    Ok(outcome)
}

/// Store calls this while both native and archive writer leases are held. Count only real
/// planned log bytes; original removal grants no advance credit to any storage zone.
pub(super) fn validate_journal_admission(
    storage: &StoragePolicy,
    architecture: &Path,
    root: &Path,
    archive: &Path,
    planned: u64,
    probe: &dyn FreeSpaceProbe,
) -> Result<(), LiveError> {
    if planned == 0 {
        return Ok(());
    }
    let plan = crate::maintain::build_policy_plan(storage, architecture, root).map_err(fail)?;
    if !plan.is_clean() {
        return Err(fail("retirement storage policy/architecture is not clean"));
    }
    let row = plan
        .rows
        .iter()
        .find(|row| row.id == "s")
        .ok_or_else(|| fail("archive owner missing"))?;
    let cap = row
        .cap
        .bytes
        .ok_or_else(|| fail("archive owner has no physical byte ceiling"))?
        .0;
    if !row.usage.unmeasured.is_empty()
        || row
            .usage
            .bytes
            .checked_add(planned)
            .is_none_or(|bytes| bytes > cap)
    {
        return Err(fail(
            "retirement archive physical peak or complete census refused",
        ));
    }
    if let Some(zone) = &row.zone {
        let zone = plan
            .zones
            .iter()
            .find(|row| &row.id == zone)
            .ok_or_else(|| fail("archive zone missing"))?;
        if zone.partial
            || zone
                .used
                .checked_add(planned)
                .is_none_or(|bytes| bytes > zone.cap)
        {
            return Err(fail("retirement archive zone physical peak refused"));
        }
    }
    let required = compute_required_free_bytes(&storage.preflight, planned).map_err(fail)?;
    if probe.read_available_bytes(archive).map_err(fail)? < required {
        return Err(fail("retirement log free-space preflight refused"));
    }
    Ok(())
}
