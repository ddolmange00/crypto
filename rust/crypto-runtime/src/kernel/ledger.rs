//! Step ⑪: the ledger task and the DecisionHash chain (ARCHITECTURE §5-7 · §6-2 · §4-2; STRATEGY
//! T117; PLAN I32 C80-05 · C80-06).
//!
//! Queue order: a step's transitions are appended to the queue, and the queue is kept in lane
//! order P0 → P3 (`crypto_store::ledger::lane_of`), stable within a lane — "P0는 대기열 맨 앞". A
//! flush commits the P0 rows first as their own batch (P0 synchronous), then each other lane in
//! batches of at most `max_rows_per_commit`. P2 shedding cannot strand a P1 accounting fence.
//! The chain is prepared before append and installed only as rows commit, so the chain
//! order is the ledger order (§5-7 "입력 = … 원장 순서"). Without a sink (a replay that keeps the
//! chain only) every row commits at once.
//!
//! Lag (T117): a sink that cannot take a batch now answers [`LedgerSinkError::Lagging`]; the rows
//! stay queued and the next step flushes them after its own P0 rows. While a P0 row is queued the
//! task reports `protection_degraded` (§6-2 "write-ahead 지연 시 ProtectionState=degraded 표시":
//! a read-model flag — the existing stop keeps protecting; the flag is not a decision input, so a
//! lagging disk never changes a decision). A failed sink stops the run (`KernelError::Ledger`).
//!
//! Decision (canon: the chain input is the ledger order, §5-7; "P0는 대기열 맨 앞", §6-2): a lag
//! reorders lanes across steps (a later P0 row commits before an earlier P2 row), so the chain of
//! a lagged live run is its ledger's order, not the unlagged tape replay's. Recovery therefore
//! reproduces the ledger's committed order (`crate::recovery`: the re-executed steps commit
//! through a sink that takes a batch only when it is the ledger's next rows), and the rows the
//! ledger never received stay queued in the recovered kernel.
//!
//! Queue bound (S2): the queue holds at most [`LedgerQueuePolicy::max_queued_rows`]. From
//! `warn_permille` of it the report flags `queue_degraded` (a read-model alert, like
//! `protection_degraded`); at the bound the kernel refuses the next step before any work
//! (`KernelError::Ledger`), so the run stops at a consistent step instead of growing without limit
//! (the supervisor's protection-only boot takes over, ARCHITECTURE §7).
use std::collections::VecDeque;

use crypto_store::ledger::{
    LedgerError, LedgerHealth, LedgerLane, LedgerPolicy, LedgerWriter, TransitionRecord,
    WalCheckpoint, Watermark, lane_of,
};

use super::boundary::{self, AccountingBoundary, ConfirmedAccountingBoundary, LedgerConfirmation};
use super::{KernelError, StepWork};
use crate::chain::{DurableTransition, HashChain};
use crypto_domain::ids::Digest32;

pub mod snapshot;

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum LedgerSinkError {
    /// The sink cannot take the batch now (bounded commit in progress, W4 shedding, busy).
    #[error("ledger lagging: {0}")]
    Lagging(String),
    #[error("ledger failed: {0}")]
    Failed(String),
}

/// Physical WAL work does not consume a cut or mutate the decision queue/chain.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LedgerWalAttempt {
    Unsupported,
    DeferredQueued {
        queued_rows: usize,
        queued_p0: usize,
    },
    /// `busy` is an actual unsuccessful checkpoint attempt, not an append failure.
    Attempted(WalCheckpoint),
    /// Actual checkpoint SQL failure with the original writer policy restored and a known
    /// transient SQLite cause. This is maintenance debt, never permission to ignore an append.
    CheckpointFailed(String),
}

/// Where the ledger task commits (the ledger writer, or a test double).
pub trait LedgerSink {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError>;

    /// Materialized positions use the same writer and accounting transaction.
    fn persists_positions(&self) -> bool {
        false
    }
    fn stage_position_resume(
        &mut self,
        _at: crypto_domain::num::Ts,
        _bytes: Vec<u8>,
    ) -> Result<(), LedgerSinkError> {
        Ok(())
    }

    /// The resident census reaches the single existing writer before its next append.
    fn set_watermark(&mut self, _watermark: Watermark) {}

    /// Probe the original writer only; a replay/test sink has no physical health by default.
    fn read_ledger_health(&self) -> Result<Option<LedgerHealth>, LedgerSinkError> {
        Ok(None)
    }

    /// One original-connection busy_timeout=0 attempt. Unsupported is never a success.
    /// In this hook only, `Lagging` means an actual checkpoint SQL failure whose original
    /// timeout was restored and whose typed SQLite cause is transient. `Failed` is terminal.
    /// Append's existing lag/queue semantics are unchanged.
    fn try_truncate_wal(&mut self) -> Result<Option<WalCheckpoint>, LedgerSinkError> {
        Ok(None)
    }

    /// The pointer row of a checkpoint written and fsynced outside the ledger (§4-2); a sink
    /// without checkpoints refuses.
    fn append_checkpoint(
        &mut self,
        _file: crypto_store::ledger::CheckpointFile,
        _at: crypto_domain::num::Ts,
    ) -> Result<(), LedgerSinkError> {
        Err(LedgerSinkError::Failed(
            "this sink records no checkpoint".to_string(),
        ))
    }
}

/// The production sink: `LedgerWriter::append` at the census watermark. A busy database and a
/// shed lane are lag; every other error fails the run.
pub struct WriterSink {
    pub writer: LedgerWriter,
    pub watermark: Watermark,
}

impl LedgerSink for WriterSink {
    fn persists_positions(&self) -> bool {
        true
    }
    fn stage_position_resume(
        &mut self,
        at: crypto_domain::num::Ts,
        bytes: Vec<u8>,
    ) -> Result<(), LedgerSinkError> {
        self.writer
            .stage_position_resume(at, bytes)
            .map_err(|error| LedgerSinkError::Failed(error.to_string()))
    }
    fn set_watermark(&mut self, watermark: Watermark) {
        self.watermark = watermark;
    }
    fn read_ledger_health(&self) -> Result<Option<LedgerHealth>, LedgerSinkError> {
        self.writer
            .read_health()
            .map(Some)
            .map_err(|error| LedgerSinkError::Failed(error.to_string()))
    }

    fn try_truncate_wal(&mut self) -> Result<Option<WalCheckpoint>, LedgerSinkError> {
        self.writer
            .try_truncate_wal_checked()
            .map(Some)
            .map_err(|error| {
                if error.is_checkpoint_debt() {
                    LedgerSinkError::Lagging(error.to_string())
                } else {
                    LedgerSinkError::Failed(error.to_string())
                }
            })
    }
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        let mut stored = Vec::with_capacity(batch.len());
        for record in batch {
            let wire = record
                .storage_record()
                .map_err(|error| LedgerSinkError::Failed(error.to_string()))?;
            let prepared = if wire.payload != record.payload {
                self.writer.externalize(record, self.watermark)
            } else {
                Ok(wire)
            };
            match prepared {
                Ok(record) => stored.push(record),
                Err(error @ LedgerError::LaneShed { .. }) => {
                    return Err(LedgerSinkError::Lagging(error.to_string()));
                }
                Err(error) => return Err(LedgerSinkError::Failed(error.to_string())),
            }
        }
        match self.writer.append(&stored, self.watermark) {
            Ok(_) => Ok(()),
            Err(error @ LedgerError::LaneShed { .. }) => {
                Err(LedgerSinkError::Lagging(error.to_string()))
            }
            Err(error) => Err(LedgerSinkError::Failed(error.to_string())),
        }
    }

    fn append_checkpoint(
        &mut self,
        file: crypto_store::ledger::CheckpointFile,
        at: crypto_domain::num::Ts,
    ) -> Result<(), LedgerSinkError> {
        self.writer
            .append_checkpoint(file, at, self.watermark)
            .map(|_| ())
            .map_err(|error| LedgerSinkError::Failed(error.to_string()))
    }
}

/// Bound of the ledger queue (module docs).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LedgerQueuePolicy {
    pub max_queued_rows: usize,
    /// `queue_degraded` from this share of the bound, per mille.
    pub warn_permille: u32,
}

impl LedgerQueuePolicy {
    /// # unverified initial — 50,000 rows ≈ 16 weeks of rows of the five symbols at the measured
    /// 3,174 rows / week (c80_12 five-symbol week) and ≈ 50 MiB at ~1 KiB per queued row; warn at
    /// 80 %.
    pub const INITIAL: LedgerQueuePolicy = LedgerQueuePolicy {
        max_queued_rows: 50_000,
        warn_permille: 800,
    };
}

/// State of the queue after a step.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct LedgerStepReport {
    pub committed: usize,
    pub queued: usize,
    pub queued_p0: usize,
    pub protection_degraded: bool,
    /// The queue is at or above the warn share of its bound.
    pub queue_degraded: bool,
}

/// The ledger task (module docs).
pub struct LedgerTask<'a> {
    chain: HashChain,
    sink: Option<Box<dyn LedgerSink + 'a>>,
    queue: VecDeque<(LedgerLane, DurableTransition)>,
    max_rows: usize,
    bound: LedgerQueuePolicy,
    report: LedgerStepReport,
    /// Hard writer failure is terminal for this instance; replacing its sink cannot rebuild
    /// the scenario lane or an uncommitted campaign step. Recovery creates a fresh kernel.
    failed: Option<String>,
    confirmed_accounting: Option<ConfirmedAccountingBoundary>,
    pending_sources_digest: Option<Digest32>,
}

impl<'a> LedgerTask<'a> {
    pub fn new(
        chain: HashChain,
        sink: Option<Box<dyn LedgerSink + 'a>>,
        bound: LedgerQueuePolicy,
    ) -> LedgerTask<'a> {
        LedgerTask {
            chain,
            sink,
            queue: VecDeque::new(),
            max_rows: LedgerPolicy::default().max_rows_per_commit,
            bound,
            report: LedgerStepReport::default(),
            failed: None,
            confirmed_accounting: None,
            pending_sources_digest: None,
        }
    }

    /// Installs another sink; the queue is kept (recovery hands its unreceived rows on).
    pub fn replace_sink(&mut self, sink: Option<Box<dyn LedgerSink + 'a>>) {
        self.sink = sink;
    }

    pub(super) fn set_watermark(&mut self, watermark: Watermark) {
        if let Some(sink) = &mut self.sink {
            sink.set_watermark(watermark);
        }
    }

    pub(super) fn read_ledger_health(&self) -> Result<Option<LedgerHealth>, KernelError> {
        self.validate_writer_health()?;
        self.sink.as_ref().map_or(Ok(None), |sink| {
            sink.read_ledger_health()
                .map_err(|error| KernelError::Ledger(error.to_string()))
        })
    }

    /// P3 never flushes pending P0/P1 work, repairs a failure, or advances either chain.
    pub(super) fn try_ledger_wal_maintenance(&mut self) -> Result<LedgerWalAttempt, KernelError> {
        self.validate_writer_health()?;
        if !self.queue.is_empty() {
            return Ok(LedgerWalAttempt::DeferredQueued {
                queued_rows: self.queue.len(),
                queued_p0: self.report.queued_p0,
            });
        }
        let Some(sink) = self.sink.as_mut() else {
            return Ok(LedgerWalAttempt::Unsupported);
        };
        match sink.try_truncate_wal() {
            Ok(result) => {
                Ok(result.map_or(LedgerWalAttempt::Unsupported, LedgerWalAttempt::Attempted))
            }
            Err(LedgerSinkError::Lagging(detail)) => Ok(LedgerWalAttempt::CheckpointFailed(detail)),
            Err(LedgerSinkError::Failed(detail)) => {
                self.record_writer_failure(detail.clone());
                Err(KernelError::Ledger(detail))
            }
        }
    }

    /// One-way latch for the same detached/attached writer. Never changes rows or queued work.
    pub(super) fn record_writer_failure(&mut self, detail: String) {
        self.failed.get_or_insert(detail);
    }

    /// Refuses a new step while the queue is at its bound (module docs).
    pub fn validate_capacity(&self) -> Result<(), KernelError> {
        self.validate_writer_health()?;
        if self.queue.len() >= self.bound.max_queued_rows {
            return Err(KernelError::Ledger(format!(
                "ledger queue at its bound ({} rows)",
                self.queue.len()
            )));
        }
        Ok(())
    }

    pub(super) fn validate_writer_health(&self) -> Result<(), KernelError> {
        match &self.failed {
            Some(detail) => Err(KernelError::Ledger(format!(
                "ledger failed; verified recovery required: {detail}"
            ))),
            None => Ok(()),
        }
    }

    pub fn chain(&self) -> &HashChain {
        &self.chain
    }

    /// Appends a checkpoint pointer once the queue is empty (a checkpoint names the chain value
    /// of every committed row, §5-7).
    pub fn record_checkpoint(
        &mut self,
        file: crypto_store::ledger::CheckpointFile,
        at: crypto_domain::num::Ts,
    ) -> Result<(), KernelError> {
        self.validate_writer_health()?;
        if !self.queue.is_empty() {
            return Err(KernelError::Ledger(
                "checkpoint with rows still queued".to_string(),
            ));
        }
        let Some(sink) = self.sink.as_mut() else {
            return Err(KernelError::Ledger("no ledger sink".to_string()));
        };
        match sink.append_checkpoint(file, at) {
            Ok(()) => Ok(()),
            Err(LedgerSinkError::Failed(detail)) => {
                self.failed = Some(detail.clone());
                Err(KernelError::Ledger(detail))
            }
            Err(error) => Err(KernelError::Ledger(error.to_string())),
        }
    }

    /// A given chain head with an empty queue (`Kernel::restore_state`).
    pub fn restore_chain(&mut self, chain: HashChain) {
        if self.validate_writer_health().is_err() {
            return;
        }
        if self.chain != chain {
            self.confirmed_accounting = None;
            self.pending_sources_digest = None;
        }
        self.chain = chain;
        self.queue.clear();
        self.update_report(0);
    }

    pub(super) fn restore_position_chain(
        &mut self,
        chain: HashChain,
        confirmed: Option<ConfirmedAccountingBoundary>,
        pending: Digest32,
    ) {
        self.restore_chain(chain);
        self.confirmed_accounting = confirmed;
        self.pending_sources_digest = Some(pending);
    }

    pub fn report(&self) -> LedgerStepReport {
        self.report
    }

    pub fn confirmation(&self) -> LedgerConfirmation {
        LedgerConfirmation {
            chain_seq: self.chain.count(),
            chain_head: self.chain.head(),
            accounting: self.confirmed_accounting,
            queued_rows: self.queue.len(),
            pending_boundaries: self
                .queue
                .iter()
                .filter(|(_, row)| {
                    row.kind == crypto_domain::transition::DurableTransitionKind::AccountingBoundary
                })
                .count(),
            first_pending_at: self.queue.iter().map(|(_, r)| r.available_at).min(),
            last_pending_at: self.queue.iter().map(|(_, r)| r.available_at).max(),
            failed: self.failed.clone(),
        }
    }

    pub(super) fn bind_accounting(
        &mut self,
        state: &super::state::DecisionState,
        config: &super::KernelConfig,
        at: crypto_domain::num::Ts,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        let pending = boundary::pending_digest(state)?;
        let changed = self
            .pending_sources_digest
            .map_or(!state.terminal_pending.is_empty(), |previous| {
                previous != pending
            });
        if changed || work.force_accounting || boundary::needs_boundary(work) {
            let payload = boundary::build_boundary(state, config.run_key, at, pending, work)?;
            if let Some(sink) = self.sink.as_mut().filter(|sink| sink.persists_positions()) {
                let mut candidate = state.clone();
                candidate.last_decision_at = Some(at);
                let snapshot =
                    candidate.capture_snapshot(config, at, super::position_resume::limits())?;
                let bytes = serde_json::to_vec(&snapshot)
                    .map_err(|error| KernelError::Ledger(error.to_string()))?;
                sink.stage_position_resume(at, bytes)
                    .map_err(|error| KernelError::Ledger(error.to_string()))?;
            }
            work.push(
                crypto_domain::transition::DurableTransitionKind::AccountingBoundary,
                at,
                &payload,
            )?;
        }
        self.pending_sources_digest = Some(pending);
        Ok(())
    }

    /// Queues the step's transitions (lane order) and flushes (module docs); returns the rows
    /// committed and chained in this call, in ledger order.
    pub fn submit(
        &mut self,
        step: Vec<DurableTransition>,
    ) -> Result<Vec<DurableTransition>, KernelError> {
        self.validate_writer_health()?;
        let mut rows: Vec<(LedgerLane, DurableTransition)> = self.queue.drain(..).collect();
        rows.extend(step.into_iter().map(|t| (lane_of(t.kind), t)));
        rows.sort_by_key(|(lane, _)| *lane);
        self.queue = rows.into();
        let mut committed = Vec::new();
        while !self.queue.is_empty() {
            let lane = self.queue.front().map(|(lane, _)| *lane);
            let take = self
                .queue
                .iter()
                .take(self.max_rows)
                .take_while(|(candidate, _)| Some(*candidate) == lane)
                .count();
            let batch: Vec<DurableTransition> = self
                .queue
                .iter()
                .take(take)
                .map(|(_, t)| t.clone())
                .collect();
            // No fallible hash/decoding work after an acknowledged append: a partially
            // committed prefix must always have exactly the same in-memory chain.
            let (chain, confirmed) = self.prepare_batch(&batch)?;
            if let Some(sink) = self.sink.as_mut() {
                let records: Vec<TransitionRecord> =
                    batch.iter().map(DurableTransition::to_record).collect();
                match sink.append(&records) {
                    Ok(()) => {}
                    Err(LedgerSinkError::Lagging(_)) => break,
                    Err(LedgerSinkError::Failed(detail)) => {
                        self.failed = Some(detail.clone());
                        self.update_report(committed.len());
                        return Err(KernelError::Ledger(detail));
                    }
                }
            }
            self.chain = chain;
            self.confirmed_accounting = confirmed;
            self.queue.drain(..take);
            committed.extend(batch);
        }
        self.update_report(committed.len());
        Ok(committed)
    }

    fn prepare_batch(
        &self,
        batch: &[DurableTransition],
    ) -> Result<(HashChain, Option<ConfirmedAccountingBoundary>), KernelError> {
        let mut chain = self.chain;
        let mut confirmed = self.confirmed_accounting;
        for row in batch {
            chain.push(row)?;
            if row.kind == crypto_domain::transition::DurableTransitionKind::AccountingBoundary {
                let boundary = AccountingBoundary::decode(row)?;
                confirmed = Some(ConfirmedAccountingBoundary {
                    chain_seq: chain.count(),
                    chain_head: chain.head(),
                    boundary_id: boundary.digest()?,
                    decision_at: boundary.decision_at,
                    decision_digest: boundary.decision_digest,
                    registry_digest: boundary.registry_digest,
                });
            }
        }
        Ok((chain, confirmed))
    }

    fn update_report(&mut self, committed: usize) {
        let queued_p0 = self
            .queue
            .iter()
            .filter(|(lane, _)| *lane == LedgerLane::P0)
            .count();
        let warn = self.bound.max_queued_rows as u128 * u128::from(self.bound.warn_permille);
        self.report = LedgerStepReport {
            committed,
            queued: self.queue.len(),
            queued_p0,
            protection_degraded: queued_p0 > 0,
            queue_degraded: self.queue.len() as u128 * 1000 >= warn,
        };
    }
}
