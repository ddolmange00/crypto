//! Explicit read-only assembly from a checked replica; no writer, fresh load or IO loop.
use std::path::{Path, PathBuf};
use std::sync::Arc;

use crypto_store::control_inbox::InboxReadLimits;
use crypto_store::holdout::HoldoutLedger;
use crypto_store::ledger::{LedgerPolicy, LedgerReader};
use crypto_store::retention::CheckedColdReplica;
use crypto_store::tape::TapeReader;
use crypto_store::tape::sealed::{SealedTapeLimits, TapeArchiveOwner};

use super::config::ResidentConfig;
use super::{PreparedResident, ResidentGenesis, refuse};
use crate::live::error::LiveError;
use crate::live::recorder::checkpoint::RecorderCheckpointLimits;
use crate::live::recorder::checkpoint::recovery::{
    RecorderRecovery, recover_recorder_from_checkpoint_guarded_observed_with_cold_replica,
};
use crate::recovery::full_state::CheckpointRecovery;
use crate::replay::ReplayError;

/// Original namespace and caller-pinned physical bounds. None makes no exact Tape-range claim.
pub struct ColdResidentReadRequest<'a> {
    pub config_origin: &'a Path,
    pub repository_origin: &'a Path,
    pub active_tape_origin: &'a Path,
    pub sealed_tape_origin: &'a Path,
    pub archive_owner: &'a TapeArchiveOwner,
    pub tape_limits: &'a SealedTapeLimits,
    pub tape_range: Option<(u64, u64)>,
    pub checkpoint_seq: u64,
    pub ledger_policy: &'a LedgerPolicy,
    pub inbox_limits: InboxReadLimits,
}

/// The existing native input owners are held once. Recovery borrows them and remains sinkless.
/// This is neither publication reconciliation nor a runnable resident session.
pub struct PreparedColdResident {
    config: ResidentConfig,
    prepared: PreparedResident,
    ledger: LedgerReader,
    tape: TapeReader,
    replica: Arc<CheckedColdReplica>,
    checkpoint_root: PathBuf,
    checkpoint_seq: u64,
    tape_range: Option<(u64, u64)>,
    limits: RecorderCheckpointLimits,
    guard: HoldoutLedger,
    inbox_limits: InboxReadLimits,
}

impl PreparedColdResident {
    pub fn read(
        request: &ColdResidentReadRequest<'_>,
        replica: Arc<CheckedColdReplica>,
    ) -> Result<Self, LiveError> {
        let fail = |error: &dyn std::fmt::Display| {
            LiveError::frame(format!("cold resident assembly: {error}"))
        };
        if request.checkpoint_seq == 0
            || request
                .tape_range
                .is_some_and(|(first, last)| first != 1 || last < first)
        {
            return Err(fail(&"original checkpoint/Tape range is invalid"));
        }
        // The native Tape composition rechecks the exact replica inventory before any owner
        // is returned. It retains original catalog/manifest/certificate identities.
        let tape = TapeReader::open_with_cold_replica(
            request.active_tape_origin,
            request.sealed_tape_origin,
            request.tape_limits,
            request.archive_owner,
            &replica,
        )
        .map_err(|error| fail(&error))?;
        let config = ResidentConfig::read_with_cold_replica(
            request.config_origin,
            request.repository_origin,
            &replica,
        )
        .map_err(|error| fail(&error))?;
        let limits = config.checkpoint_limits();
        let guard = HoldoutLedger::load(
            &replica
                .read_file(&config.holdout_ledger)
                .map_err(|error| fail(&error))?,
        )
        .map_err(|error| fail(&error))?;
        let prepared = PreparedResident::prepare_with_cold_replica(&config, &replica)?;
        let ledger = LedgerReader::open_with_cold_replica(
            &config.ledger_path,
            request.ledger_policy,
            Arc::clone(&replica),
        )
        .map_err(|error| fail(&error))?;
        prepared
            .genesis()
            .validate_ledger(&ledger)
            .map_err(|error| fail(&error))?;
        let checkpoint_root = replica
            .read_root(&config.checkpoint_root)
            .map_err(|error| fail(&error))?;
        let owner = Self {
            config,
            prepared,
            ledger,
            tape,
            replica,
            checkpoint_root,
            checkpoint_seq: request.checkpoint_seq,
            tape_range: request.tape_range,
            limits,
            guard,
            inbox_limits: request.inbox_limits,
        };
        owner
            .validate_checkpoint_file()
            .map_err(|error| fail(&error))?;
        Ok(owner)
    }

    /// Original config paths and immutable genesis; there is no mutable Kernel/writer getter.
    pub fn config(&self) -> &ResidentConfig {
        &self.config
    }
    pub fn genesis(&self) -> &ResidentGenesis {
        self.prepared.genesis()
    }

    /// Taking original books is one-shot, as in PreparedResident. Only successful native EOF
    /// recovery returns an owner; unapplied WAL and pending market evidence stay quarantined.
    pub fn recover(&mut self) -> Result<RecorderRecovery<'_>, ReplayError> {
        self.validate_checkpoint_file()?;
        let input = CheckpointRecovery {
            read_control: Default::default(),
            ledger: &self.ledger,
            checkpoint_root: &self.checkpoint_root,
            checkpoint_seq: self.checkpoint_seq,
            tape: &self.tape,
            tape_range: self.tape_range,
            artifact_limits: self.limits.artifact,
            kernel_limits: self.limits.kernel,
        };
        self.prepared
            .recover_recorder_guarded_observed_with_cold_replica(
                &input,
                self.limits.live,
                &self.guard,
                self.inbox_limits,
                &self.replica,
            )
    }

    fn validate_checkpoint_file(&self) -> Result<(), ReplayError> {
        let file = self
            .ledger
            .read_row(self.checkpoint_seq)
            .map_err(refuse)?
            .and_then(|row| row.checkpoint())
            .and_then(|record| record.state)
            .ok_or_else(|| refuse("cold original full checkpoint pointer is missing"))?;
        if file.path.is_empty()
            || file.path.starts_with('/')
            || file.path.contains(['\\', ':'])
            || file
                .path
                .split('/')
                .any(|part| part.is_empty() || part == "." || part == "..")
        {
            return Err(refuse("cold original checkpoint path is not confined"));
        }
        // This is membership preflight only. The existing native reader independently verifies
        // the physical ledger anchor, digest-path bytes, file codec and restored owner binding.
        for physical in crypto_store::checkpoint::checkpoint_physical_files(
            &self.checkpoint_root,
            &file,
            self.limits.artifact,
        )
        .map_err(refuse)?
        {
            self.replica
                .read_file(&self.config.checkpoint_root.join(&physical.path))
                .map_err(refuse)?;
        }
        Ok(())
    }
}

impl PreparedResident {
    pub fn recover_recorder_guarded_observed_with_cold_replica(
        &mut self,
        input: &CheckpointRecovery<'_>,
        live_limits: crypto_domain::snapshot::SnapshotLimits,
        guard: &HoldoutLedger,
        inbox_limits: InboxReadLimits,
        replica: &CheckedColdReplica,
    ) -> Result<RecorderRecovery<'_>, ReplayError> {
        self.genesis.validate_ledger(input.ledger)?;
        let seed_at = self.genesis.seed_at();
        let policy = self.policy.clone();
        let (config, sources) = self.take_sources()?;
        recover_recorder_from_checkpoint_guarded_observed_with_cold_replica(
            config,
            sources,
            input,
            seed_at,
            &policy,
            live_limits,
            guard,
            inbox_limits,
            replica,
        )
        .map_err(refuse)
    }
}
