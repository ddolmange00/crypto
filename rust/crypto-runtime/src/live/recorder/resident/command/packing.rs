//! Offline, copy-only checkpoint compaction. Holds the original writer lease without changing
//! its metadata, reads verified ledger pointers, and applies the existing physical storage gate.
use super::{ResidentConfig, checkpoint_limits, fail};
use crate::live::error::LiveError;
use crypto_store::checkpoint::{
    PackedCheckpoint, PackedCheckpointReceipt, pack_checkpoint,
    record_packed_checkpoint_verification,
};
use crypto_store::ledger::{CheckpointFile, LedgerPolicy, LedgerReader, lock_path_of};
use crypto_store::retention::{FreeSpaceProbe, load_storage_policy};
use std::fs::File;
use std::path::PathBuf;

// # unverified initial metadata ceiling; this bounds one catalog, not trading history.
pub(super) const MAX_CATALOG_BYTES: usize = 1 << 20;

#[derive(Debug, serde::Serialize)]
pub struct PackedCheckpointPublication {
    #[serde(flatten)]
    pub packed: PackedCheckpoint,
    pub receipt: PackedCheckpointReceipt,
    pub grace_until_ms: i64,
}

pub struct CheckpointPackCommand {
    pub config_path: PathBuf,
    pub repo_root: PathBuf,
    pub source_seq: u64,
    pub basis_seq: u64,
    pub max_packed_bytes: u64,
    pub max_index_bytes: usize,
}

pub fn publish_checkpoint_packed_copy(
    command: &CheckpointPackCommand,
    probe: &dyn FreeSpaceProbe,
) -> Result<PackedCheckpointPublication, LiveError> {
    let root = command.repo_root.canonicalize().map_err(fail)?;
    let config = ResidentConfig::read(&command.config_path, &root).map_err(fail)?;
    let lease = File::open(lock_path_of(&config.ledger_path)).map_err(fail)?;
    lease
        .try_lock()
        .map_err(|error| fail(format!("checkpoint pack requires stopped writer: {error}")))?;
    let ledger = LedgerReader::open(&config.ledger_path, &LedgerPolicy::default()).map_err(fail)?;
    let tail = ledger.verify().map_err(fail)?;
    let source = read_pointer(&ledger, command.source_seq)?;
    let basis = read_pointer(&ledger, command.basis_seq)?;
    let limits = checkpoint_limits(&config).artifact;
    if command.max_packed_bytes == 0
        || command.max_packed_bytes > limits.max_file_bytes
        || command.max_index_bytes == 0
    {
        return Err(fail("checkpoint pack publication/index ceiling invalid"));
    }
    let storage = load_storage_policy(&config.storage_policy).map_err(fail)?;
    let owner = crate::archive::find_policy_store(&storage, "b").map_err(fail)?;
    crate::archive::validate_source_locations(
        owner,
        &[
            config.checkpoint_root.join(&source.path),
            config.checkpoint_root.join(&basis.path),
        ],
        &root,
    )
    .map_err(fail)?;
    // Budget staging plus final name conservatively. No prospective removal is credited.
    let planned = command
        .max_packed_bytes
        .checked_mul(2)
        .and_then(|bytes| bytes.checked_add(2 * MAX_CATALOG_BYTES as u64))
        .ok_or_else(|| fail("checkpoint pack peak overflow"))?;
    super::super::checkpoint_budget::validate_publication(
        &storage,
        &config.architecture,
        &root,
        planned,
        probe,
    )?;
    let packed = pack_checkpoint(
        &config.checkpoint_root,
        &source,
        &basis,
        limits,
        command.max_packed_bytes,
        command.max_index_bytes,
    )
    .map_err(fail)?;
    let now_ms = i64::try_from(
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_err(fail)?
            .as_millis(),
    )
    .map_err(fail)?;
    let receipt = record_packed_checkpoint_verification(
        &config.checkpoint_root,
        &config.checkpoint_directory,
        &packed,
        limits,
        MAX_CATALOG_BYTES,
        now_ms,
    )
    .map_err(fail)?;
    if ledger.verify().map_err(fail)? != tail {
        return Err(fail("checkpoint pack original ledger changed"));
    }
    let grace_until_ms = receipt
        .verified_at_ms
        .checked_add(crypto_store::retention::DEFAULT_SOURCE_REMOVAL_GRACE_MS)
        .ok_or_else(|| fail("checkpoint pack reader grace time overflow"))?;
    Ok(PackedCheckpointPublication {
        packed,
        receipt,
        grace_until_ms,
    })
}

fn read_pointer(ledger: &LedgerReader, seq: u64) -> Result<CheckpointFile, LiveError> {
    ledger
        .read_row(seq)
        .map_err(fail)?
        .and_then(|row| row.checkpoint())
        .and_then(|row| row.state)
        .ok_or_else(|| fail("checkpoint pack requires an existing full ledger pointer"))
}
