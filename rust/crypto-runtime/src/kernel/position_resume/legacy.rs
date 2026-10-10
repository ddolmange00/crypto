//! One-time import of the position section of an authenticated legacy artifact.
//! History sections are streamed past; no map, chart or scenario owner is constructed.
use super::super::ledger::snapshot::{LedgerTaskSnapshot, VerifiedLedgerCheckpoint};
use super::*;
use crypto_store::checkpoint::{
    CheckpointLimits, CheckpointReadControl, read_checkpoint_controlled,
};
use serde::Deserialize;
use serde::de::IgnoredAny;

#[derive(Deserialize)]
struct PositionSections(
    String,
    String,
    crypto_domain::fingerprint::RunKey,
    Ts,
    IgnoredAny,
    DecisionStateSnapshot,
    LedgerTaskSnapshot,
    IgnoredAny,
    IgnoredAny,
    IgnoredAny,
    IgnoredAny,
);
#[derive(Deserialize)]
struct PositionFile {
    schema: String,
    sections: PositionSections,
}

pub fn read_legacy_positions(
    reader: &LedgerReader,
    config: &KernelConfig,
    root: &std::path::Path,
    artifact_limits: CheckpointLimits,
    control: &CheckpointReadControl,
) -> Result<
    (
        DecisionStateSnapshot,
        HashChain,
        Option<ConfirmedAccountingBoundary>,
    ),
    KernelError,
> {
    let (seq, _) = reader
        .checkpoints()
        .map_err(|error| KernelError::Ledger(error.to_string()))?
        .into_iter()
        .rev()
        .find(|(_, cp)| {
            cp.state
                .as_ref()
                .is_some_and(|file| !file.path.contains("/positions/"))
        })
        .ok_or_else(|| KernelError::Ledger("legacy position source checkpoint missing".into()))?;
    let anchor = VerifiedLedgerCheckpoint::read(reader, seq, config.run_key)?;
    let PositionFile {
        schema,
        sections:
            PositionSections(section_schema, engine, run_key, at, _, snapshot, ledger, _, _, _, _),
    } = read_checkpoint_controlled(root, anchor.file(), artifact_limits, control)
        .map_err(|error| KernelError::Ledger(error.to_string()))?;
    if schema != "crypto.v3.KernelStateCompanionFile.v2"
        || section_schema != "crypto.v3.KernelStateSections.v1"
        || engine != crate::replay::kernel_run::KERNEL_ENGINE_VERSION
        || run_key != config.run_key
        || snapshot.run_key != config.run_key
        || snapshot.captured_at != at
        || ledger.run_key != config.run_key
        || ledger.captured_at != at
        || ledger.confirmed_accounting != anchor.accounting()
        || ledger.chain_seq != anchor.chain().count()
        || ledger.chain_head != anchor.chain().head()
    {
        return Err(KernelError::Ledger(
            "legacy position source identity differs".into(),
        ));
    }
    for row in reader.rows_after(seq) {
        let row = row.map_err(|error| KernelError::Ledger(error.to_string()))?;
        if boundary::is_effect(row.kind)
            || row.kind == crypto_domain::transition::DurableTransitionKind::AccountingBoundary
        {
            return Err(KernelError::PositionResumeSuffix);
        }
    }
    let tail = reader
        .verify()
        .map_err(|error| KernelError::Ledger(error.to_string()))?;
    Ok((
        snapshot,
        HashChain::resume(tail.chain.last_seq, tail.chain.head),
        anchor.accounting(),
    ))
}
