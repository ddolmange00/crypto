//! Ledger owner state at a completed cut. This is one checkpoint section, not a full
//! kernel snapshot. It restores no authority, orders or writer. The file containing it
//! must separately match the verified checkpoint pointer before a caller uses it.
use crypto_domain::fingerprint::RunKey;
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind;
use crypto_store::ledger::{CheckpointFile, LedgerReader};
use serde::{Deserialize, Serialize};

use super::{AccountingBoundary, ConfirmedAccountingBoundary, HashChain, KernelError};
use super::{LedgerQueuePolicy, LedgerTask};

const SCHEMA: &str = "crypto.v3.LedgerTaskSnapshot.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LedgerTaskSnapshot {
    pub schema: String,
    pub run_key: RunKey,
    pub captured_at: Ts,
    pub chain_seq: u64,
    pub chain_head: Digest32,
    pub confirmed_accounting: Option<ConfirmedAccountingBoundary>,
    pub pending_sources_digest: Option<Digest32>,
}

/// A checkpoint's exact physical row, verified independently of its file. Fields are
/// private so deserializing an alleged proof cannot manufacture ledger confirmation.
#[derive(Debug)]
pub struct VerifiedLedgerCheckpoint {
    run_key: RunKey,
    physical_seq: u64,
    at: Ts,
    chain: HashChain,
    file: CheckpointFile,
    accounting: Option<ConfirmedAccountingBoundary>,
}

fn refused(reason: impl ToString) -> KernelError {
    KernelError::Ledger(format!("ledger snapshot: {}", reason.to_string()))
}

impl VerifiedLedgerCheckpoint {
    /// Cold read only. Rows after this pointer may be a crash prefix and are deliberately
    /// excluded from the anchor; recovery must match them before attaching a writer.
    pub fn read(
        reader: &LedgerReader,
        physical_seq: u64,
        run_key: RunKey,
    ) -> Result<Self, KernelError> {
        let tail = reader.verify().map_err(refused)?;
        if reader.meta().genesis != run_key || physical_seq == 0 || physical_seq > tail.last_seq {
            return Err(refused("foreign run or uncommitted checkpoint row"));
        }
        let row = reader
            .read_row(physical_seq)
            .map_err(refused)?
            .ok_or_else(|| refused("checkpoint row missing"))?;
        let pointer = row
            .checkpoint()
            .ok_or_else(|| refused("row is not a checkpoint"))?;
        let file = pointer
            .state
            .ok_or_else(|| refused("chain marker has no state file"))?;
        let mut latest = None;
        for prior in reader.rows_after(0) {
            let prior = prior.map_err(refused)?;
            if prior.seq >= physical_seq {
                break;
            }
            if prior.available_at > row.available_at {
                return Err(refused("checkpoint precedes committed evidence"));
            }
            if prior.kind == DurableTransitionKind::AccountingBoundary {
                latest = Some(prior.seq);
            }
        }
        let accounting = latest
            .map(|seq| {
                AccountingBoundary::read_at(reader, seq, run_key).map(|(_, confirmed)| confirmed)
            })
            .transpose()?;
        Ok(Self {
            run_key,
            physical_seq,
            at: row.available_at,
            chain: HashChain::resume(pointer.chain.seq, pointer.chain.head),
            file,
            accounting,
        })
    }

    pub fn physical_seq(&self) -> u64 {
        self.physical_seq
    }
    pub fn file(&self) -> &CheckpointFile {
        &self.file
    }
    pub fn decision_at(&self) -> Ts {
        self.at
    }
    pub fn chain(&self) -> HashChain {
        self.chain
    }
    pub fn accounting(&self) -> Option<ConfirmedAccountingBoundary> { self.accounting }
}

impl LedgerTask<'_> {
    /// Queue/failure refusal is essential: a P1 accounting fence alone does not prove
    /// that later P2/P3 work has committed. The caller supplies the end-of-cut clock.
    pub fn capture_snapshot(
        &self,
        run_key: RunKey,
        at: Ts,
    ) -> Result<LedgerTaskSnapshot, KernelError> {
        self.validate_writer_health()?;
        if !self.queue.is_empty() {
            return Err(refused("unconfirmed rows cannot enter a checkpoint"));
        }
        if self
            .confirmed_accounting
            .is_some_and(|a| a.decision_at > at)
        {
            return Err(refused("capture precedes confirmed accounting"));
        }
        Ok(LedgerTaskSnapshot {
            schema: SCHEMA.into(),
            run_key,
            captured_at: at,
            chain_seq: self.chain.count(),
            chain_head: self.chain.head(),
            confirmed_accounting: self.confirmed_accounting,
            pending_sources_digest: self.pending_sources_digest,
        })
    }
}

impl<'a> LedgerTask<'a> {
    /// `pending_sources_digest` comes from the separately restored decision owner. File
    /// integrity/identity and all other owner sections are the full checkpoint caller's
    /// responsibility. Returning a sinkless task cannot publish new ledger effects.
    pub fn restore_snapshot_checked(
        snapshot: LedgerTaskSnapshot,
        anchor: &VerifiedLedgerCheckpoint,
        pending_sources_digest: Option<Digest32>,
        policy: LedgerQueuePolicy,
    ) -> Result<Self, KernelError> {
        if policy.max_queued_rows == 0 || policy.warn_permille == 0 || policy.warn_permille > 1000 {
            return Err(refused("invalid queue policy"));
        }
        if snapshot.schema != SCHEMA
            || snapshot.run_key != anchor.run_key
            || snapshot.captured_at != anchor.at
            || snapshot.chain_seq != anchor.chain.count()
            || snapshot.chain_head != anchor.chain.head()
            || snapshot.confirmed_accounting != anchor.accounting
            || snapshot.pending_sources_digest != pending_sources_digest
        {
            return Err(refused(
                "snapshot disagrees with verified checkpoint or decision owner",
            ));
        }
        let mut task = Self::new(anchor.chain, None, policy);
        task.confirmed_accounting = snapshot.confirmed_accounting;
        task.pending_sources_digest = snapshot.pending_sources_digest;
        Ok(task)
    }
}
