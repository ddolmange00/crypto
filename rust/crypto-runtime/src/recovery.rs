//! Cold boot from checkpoint + ledger (ARCHITECTURE §6-4 · §5-9 · §6-2; STRATEGY §9 EXEC-05; PLAN
//! I32 C80-07; T27 T92 T93 T104 T130).
//!
//! Checkpoint (§4-2 체크포인트, §3-2 row b): a canonical JSON body outside the ledger — run key,
//! the chain value `(ordinal, head)`, the barrier and step count, and the decision-state summary
//! with its digest — written and fsynced first, then its pointer row appended
//! (`LedgerWriter::append_checkpoint`), content-addressed by the tagged SHA-256 of the file bytes
//! ([`CHECKPOINT_TAG`]).
//!
//! Recovery ([`recover_kernel`]):
//! 1. the ledger is opened read-only and verified end to end (seq, canonical payloads, chain) and
//!    its genesis RunKey must be the run's (T27 lineage: a ledger of another run, a renamed or
//!    altered checkpoint, is refused — never repaired, cut or deleted);
//! 2. the last checkpoint with a state is read and its file must hash to its pointer and carry the
//!    pointer's chain value;
//! 3. the kernel re-executes the Tape from genesis through a [`LedgerReplaySink`]: the ledger task
//!    offers its batches exactly as in the live run, and the sink takes a batch only when its rows
//!    chain to the ledger's next `chain_head`s, else answers lag. So the recovered chain is the
//!    ledger's committed order — also after a lagging live run whose P0 rows went ahead of earlier
//!    bulk rows (`crate::kernel::ledger` module docs) — and the rows the ledger never received (a
//!    crash with a queue) stay queued in the recovered kernel and commit with its next step. At the
//!    checkpoint's barrier the rebuilt decision state must equal the checkpoint's summary;
//! 4. re-execution stops once every ledger row is matched and the checkpoint barrier is passed; a
//!    ledger row still unmatched after the last barrier that could produce it (its
//!    `available_at`) is the divergence ordinal;
//! 5. the kernel is returned positioned after that barrier without a sink (the caller installs
//!    the ledger writer, `Kernel::replace_sink`); new risk follows the authority as recovered
//!    (§6-4 "정합 전 신규 위험 0": until this function returns, nothing runs).
//!
//! After a restart the Tape delivers the minutes of the downtime late (`Bar.late`), in the first
//! barrier after the restart (EXEC-05 "정지 중 마감 봉"): the kernel books no increase fill from a
//! late bar and evaluates no entry in a step with late bars (소급 진입 0, T93); protection and
//! exits still read them (소급 위험 축소 즉시, `_LATE`).
//!
//! This module preserves historical JSON summary checkpoints and genesis replay. The separate
//! [`full_state`] entrypoints authenticate typed compressed native-owner files, verify the
//! original physical Tape prefix, and reconcile only the committed suffix into a fresh kernel.
//! Both return without a writer. Resident CLI integration and archived-prefix source assembly
//! remain separate work; the legacy entrypoint does not become a full-state boot implicitly.
use std::cell::Cell;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::rc::Rc;

use crypto_domain::canonical::{encode_canonical, tagged_hash};
use crypto_domain::fingerprint::RunKey;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Ts;
use crypto_store::ledger::{
    CheckpointFile, CheckpointRecord, LedgerPolicy, LedgerReader, LedgerTail, TransitionRecord,
};
use serde::{Deserialize, Serialize};

use crate::chain::{DurableTransition, HashChain};
use crate::kernel::ledger::{LedgerSink, LedgerSinkError};
use crate::kernel::state::DecisionSummary;
use crate::kernel::{Kernel, KernelConfig, SymbolSource};
use crate::replay::kernel_run::Tape;

pub mod full_state;

pub const CHECKPOINT_SCHEMA: &str = "crypto.v3.kernel.checkpoint.v1";
/// Content-address tag of a checkpoint file: `CheckpointFile.sha256` = `SHA-256(tag ‖ 0x00 ‖
/// bytes)` (§5-6 form; the runtime has no plain SHA-256 dependency and adding one needs approval).
pub const CHECKPOINT_TAG: &str = "crypto.v3.KernelCheckpoint.v1";
/// Hash tag of the decision-state summary.
pub const DECISION_SUMMARY_TAG: &str = "crypto.v3.DecisionSummary.v1";

#[derive(Debug, thiserror::Error)]
pub enum RecoveryError {
    #[error("ledger: {0}")]
    Ledger(#[from] crypto_store::ledger::LedgerError),
    #[error("lineage (T27): {0}")]
    Lineage(String),
    #[error("checkpoint {path}: {reason}")]
    Checkpoint { path: String, reason: String },
    #[error("replay diverges from the ledger at chain ordinal {ordinal}")]
    Divergence { ordinal: u64 },
    #[error("kernel: {0}")]
    Kernel(#[from] crate::kernel::KernelError),
    #[error(transparent)]
    Contract(#[from] crypto_domain::error::ContractError),
    #[error("io at {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },
}

/// The checkpoint body (module docs).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CheckpointBody {
    pub schema: String,
    pub run_key: String,
    pub chain_seq: u64,
    pub chain_head: String,
    pub decision_at_us: i64,
    pub steps: u64,
    pub decision: DecisionSummary,
    pub decision_digest: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub accounting_boundary: Option<crate::kernel::boundary::ConfirmedAccountingBoundary>,
    /// Optional for historical summary checkpoints. Captured on new checkpoints and
    /// cross-checked after replay; other owner sections are still required for suffix boot.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ledger_task: Option<crate::kernel::ledger::snapshot::LedgerTaskSnapshot>,
}

fn io_error(path: &Path) -> impl FnOnce(std::io::Error) -> RecoveryError + '_ {
    move |source| RecoveryError::Io {
        path: path.to_path_buf(),
        source,
    }
}

/// The body of `kernel` after `steps` steps at barrier `at`.
pub fn build_checkpoint_body(
    kernel: &Kernel<'_>,
    run_key: RunKey,
    steps: u64,
    at: Ts,
) -> Result<CheckpointBody, RecoveryError> {
    let confirmation = kernel.confirmation();
    if confirmation.queued_rows != 0 || confirmation.failed.is_some() {
        return Err(RecoveryError::Checkpoint {
            path: String::new(),
            reason: "unconfirmed ledger work cannot become a checkpoint".into(),
        });
    }
    let ledger_task = kernel.capture_ledger_snapshot(at)?;
    if ledger_task.run_key != run_key {
        return Err(RecoveryError::Lineage(
            "checkpoint run differs from kernel".into(),
        ));
    }
    let decision = kernel.state().build_summary();
    let digest = canonical_digest(DECISION_SUMMARY_TAG, &decision)?;
    Ok(CheckpointBody {
        schema: CHECKPOINT_SCHEMA.to_string(),
        run_key: run_key.0.to_hex(),
        chain_seq: kernel.chain().count(),
        chain_head: kernel.chain().head().to_hex(),
        decision_at_us: at.0,
        steps,
        decision,
        decision_digest: digest.to_hex(),
        accounting_boundary: confirmation.accounting,
        ledger_task: Some(ledger_task),
    })
}

/// Writes `body` as `<root>/<relative_dir>/<sha256>.json` (canonical bytes, fsynced) and returns
/// the pointer for `LedgerWriter::append_checkpoint`.
pub fn write_checkpoint_file(
    root: &Path,
    relative_dir: &str,
    body: &CheckpointBody,
) -> Result<CheckpointFile, RecoveryError> {
    let value = serde_json::to_value(body).map_err(|e| RecoveryError::Checkpoint {
        path: relative_dir.to_string(),
        reason: e.to_string(),
    })?;
    let bytes = encode_canonical(&value).map_err(crypto_domain::error::ContractError::from)?;
    let digest = Digest32(tagged_hash(CHECKPOINT_TAG, &bytes));
    let relative = format!("{relative_dir}/{}.json", digest.to_hex());
    let path = root.join(&relative);
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(io_error(parent))?;
    }
    let mut file = std::fs::File::create(&path).map_err(io_error(&path))?;
    file.write_all(&bytes).map_err(io_error(&path))?;
    file.sync_all().map_err(io_error(&path))?;
    Ok(CheckpointFile {
        sha256: digest,
        path: relative,
        bytes: bytes.len() as u64,
    })
}

/// Reads and verifies the checkpoint `record` points to (module docs step 2).
pub fn read_checkpoint(
    root: &Path,
    record: &CheckpointRecord,
) -> Result<CheckpointBody, RecoveryError> {
    let file = record
        .state
        .as_ref()
        .ok_or_else(|| RecoveryError::Checkpoint {
            path: String::new(),
            reason: "pointer without a state".to_string(),
        })?;
    let fail = |reason: &str| RecoveryError::Checkpoint {
        path: file.path.clone(),
        reason: reason.to_string(),
    };
    let path = root.join(&file.path);
    let bytes = std::fs::read(&path).map_err(io_error(&path))?;
    if Digest32(tagged_hash(CHECKPOINT_TAG, &bytes)) != file.sha256
        || bytes.len() as u64 != file.bytes
    {
        return Err(fail(
            "file does not hash to its pointer (altered or renamed)",
        ));
    }
    let body: CheckpointBody = serde_json::from_slice(&bytes).map_err(|e| fail(&e.to_string()))?;
    if body.chain_seq != record.chain.seq || body.chain_head != record.chain.head.to_hex() {
        return Err(fail("body chain differs from its pointer row"));
    }
    if body.schema != CHECKPOINT_SCHEMA {
        return Err(fail("unknown checkpoint schema"));
    }
    Ok(body)
}

/// A kernel rebuilt from the ledger, positioned after tape step `next_step - 1`.
pub struct Recovered<'a> {
    pub kernel: Kernel<'a>,
    pub next_step: usize,
    pub verified: u64,
    pub checkpoint: Option<CheckpointBody>,
}

/// Chained rows `(ordinal, head, available_at)` of the ledger in order.
fn read_chained_rows(reader: &LedgerReader) -> Result<Vec<(u64, Digest32, Ts)>, RecoveryError> {
    let mut rows = Vec::new();
    for row in reader.rows_after(0) {
        let row = row?;
        if row.is_chained() {
            rows.push((row.chain_seq, row.chain_head, row.available_at));
        }
    }
    Ok(rows)
}

/// The recovery sink (module docs step 3): takes a batch only when it is the ledger's next rows.
pub struct LedgerReplaySink {
    heads: Vec<Digest32>,
    chain: HashChain,
    matched: Rc<Cell<usize>>,
}

impl LedgerReplaySink {
    /// A sink over the ledger's chained `heads` from the genesis of `run_key`; `matched` counts
    /// the rows taken.
    pub fn new(run_key: &RunKey, heads: Vec<Digest32>, matched: Rc<Cell<usize>>) -> Self {
        Self::resume(HashChain::genesis(run_key), heads, matched)
    }

    fn resume(chain: HashChain, heads: Vec<Digest32>, matched: Rc<Cell<usize>>) -> Self {
        LedgerReplaySink {
            heads,
            chain,
            matched,
        }
    }
}

impl LedgerSink for LedgerReplaySink {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        let start = self.matched.get();
        let mut chain = self.chain;
        for (offset, record) in batch.iter().enumerate() {
            let transition = DurableTransition {
                kind: record.kind,
                available_at: record.available_at,
                payload: record.payload.clone(),
            };
            let head = chain
                .push(&transition)
                .map_err(|error| LedgerSinkError::Failed(error.to_string()))?;
            if self.heads.get(start + offset) != Some(&head) {
                return Err(LedgerSinkError::Lagging(
                    "not the ledger's next rows".to_string(),
                ));
            }
        }
        self.chain = chain;
        self.matched.set(start + batch.len());
        Ok(())
    }
}

/// The verified ledger of a recovery: tail, chained rows and the last checkpoint with a state.
type VerifiedLedger = (LedgerTail, Vec<(u64, Digest32, Ts)>, Option<CheckpointBody>);

/// Steps 1–2 (module docs).
fn read_verified_ledger(
    config: &KernelConfig,
    ledger_path: &Path,
    checkpoint_root: &Path,
) -> Result<VerifiedLedger, RecoveryError> {
    let reader = LedgerReader::open(ledger_path, &LedgerPolicy::default())?;
    let tail = reader.verify()?;
    if reader.meta().genesis != config.run_key {
        return Err(RecoveryError::Lineage(format!(
            "ledger genesis {} is not this run's RunKey {}",
            reader.meta().genesis.0.to_hex(),
            config.run_key.0.to_hex()
        )));
    }
    let checkpoint = match reader
        .checkpoints()?
        .into_iter()
        .rev()
        .find(|(_, record)| record.state.is_some())
    {
        Some((_, record)) => Some(read_checkpoint(checkpoint_root, &record)?),
        None => None,
    };
    if let Some(body) = &checkpoint
        && body.run_key != config.run_key.0.to_hex()
    {
        return Err(RecoveryError::Lineage(
            "checkpoint of another run".to_string(),
        ));
    }
    Ok((tail, read_chained_rows(&reader)?, checkpoint))
}

/// Recovery (module docs).
pub fn recover_kernel<'a>(
    config: &'a KernelConfig,
    sources: Vec<SymbolSource<'a>>,
    tape: &Tape,
    ledger_path: &Path,
    checkpoint_root: &Path,
) -> Result<Recovered<'a>, RecoveryError> {
    let (tail, rows, checkpoint) = read_verified_ledger(config, ledger_path, checkpoint_root)?;
    let last_row_at = rows.iter().map(|(_, _, at)| *at).max();
    let checkpoint_at = checkpoint.as_ref().map(|body| Ts(body.decision_at_us));
    let total = rows.len();
    let matched = Rc::new(Cell::new(0));
    let heads = rows.iter().map(|(_, head, _)| *head).collect();
    let sink = LedgerReplaySink::new(&config.run_key, heads, matched.clone());
    let mut kernel = Kernel::create(config, sources, Some(Box::new(sink)))?;
    let mut next_step = 0;
    let mut checkpoint_checked = checkpoint.is_none();
    for step in &tape.steps {
        let at = step.batch.decision_at;
        let checkpoint_due = checkpoint_at.is_some_and(|c| at <= c);
        let rows_due = matched.get() < total && last_row_at.is_some_and(|last| at <= last);
        if !checkpoint_due && !rows_due {
            break;
        }
        kernel.step(&step.batch, &step.payloads)?;
        next_step += 1;
        if let Some(body) = checkpoint.as_ref().filter(|b| b.decision_at_us == at.0) {
            validate_checkpoint_state(&kernel, body)?;
            checkpoint_checked = true;
        }
    }
    if !checkpoint_checked
        || matched.get() != total
        || kernel.chain().count() != tail.chain.last_seq
        || kernel.chain().head() != tail.chain.head
    {
        return Err(RecoveryError::Divergence {
            ordinal: matched.get() as u64 + 1,
        });
    }
    kernel.replace_sink(None);
    Ok(Recovered {
        verified: kernel.chain().count(),
        kernel,
        next_step,
        checkpoint,
    })
}

/// At the checkpoint's barrier the rebuilt state must equal the checkpoint's summary.
fn validate_checkpoint_state(
    kernel: &Kernel<'_>,
    body: &CheckpointBody,
) -> Result<(), RecoveryError> {
    let digest = canonical_digest(DECISION_SUMMARY_TAG, &kernel.state().build_summary())?;
    if digest.to_hex() != body.decision_digest
        || kernel.chain().count() != body.chain_seq
        || kernel.chain().head().to_hex() != body.chain_head
        || kernel.confirmation().accounting != body.accounting_boundary
    {
        return Err(RecoveryError::Checkpoint {
            path: String::new(),
            reason: "rebuilt decision state differs from the checkpoint".to_string(),
        });
    }
    if let Some(expected) = &body.ledger_task
        && &kernel.capture_ledger_snapshot(Ts(body.decision_at_us))? != expected
    {
        return Err(RecoveryError::Checkpoint {
            path: String::new(),
            reason: "rebuilt ledger owner differs from the checkpoint".into(),
        });
    }
    Ok(())
}
