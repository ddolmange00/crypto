//! Confirmed owner restoration and a real checkpoint missed by a truncated Tape.
mod kernel_fixture;

use crypto_domain::canonical::tagged_hash;
use crypto_domain::fingerprint::RunKey;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::chain::{DurableTransition, HashChain};
use crypto_runtime::kernel::Kernel;
use crypto_runtime::kernel::boundary::{AccountingBoundary, BOUNDARY_SCHEMA};
use crypto_runtime::kernel::ledger::snapshot::{LedgerTaskSnapshot, VerifiedLedgerCheckpoint};
use crypto_runtime::kernel::ledger::{
    LedgerQueuePolicy, LedgerSink, LedgerSinkError, LedgerTask, WriterSink,
};
use crypto_runtime::recovery::{build_checkpoint_body, recover_kernel, write_checkpoint_file};
use crypto_runtime::replay::kernel_run::Tape;
use crypto_store::ledger::{
    CheckpointFile, LedgerPolicy, LedgerReader, TransitionRecord, Watermark,
};
use kernel_fixture::{
    Fallible, MINUTE, SYNTH_START, bars_step, open_ledger_writer, synthetic_config,
};

fn transition(at: Ts, nonce: u8) -> Fallible<DurableTransition> {
    Ok(DurableTransition::build(
        K::AuthorityChanged,
        at,
        &serde_json::json!({"test_nonce": nonce}),
    )?)
}

fn boundary(run_key: RunKey, effect: &DurableTransition) -> Fallible<DurableTransition> {
    Ok(DurableTransition::build(
        K::AccountingBoundary,
        effect.available_at,
        &AccountingBoundary {
            schema: BOUNDARY_SCHEMA.into(),
            run_key,
            decision_at: effect.available_at,
            effects_count: 1,
            effects_digest: canonical_digest(
                "crypto.v3.AccountingEffects.v1",
                &vec![effect.digest()?],
            )?,
            decision_digest: Digest32([21; 32]),
            registry_digest: Digest32([22; 32]),
            native_consumptions: vec![],
            pending_sources_digest: Digest32([23; 32]),
            opposite_inventory: vec![],
        },
    )?)
}

#[test]
fn exact_physical_anchor_restores_owner_and_continues_chain_after_a_later_crash_prefix()
-> Fallible<()> {
    let dir = tempfile::Builder::new()
        .prefix("ledger_snapshot_")
        .tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let run = RunKey(Digest32([7; 32]));
    let at = Ts(SYNTH_START + MINUTE);
    let mut task = LedgerTask::new(
        HashChain::genesis(&run),
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&path, run)?,
            watermark: Watermark::W0,
        })),
        LedgerQueuePolicy::INITIAL,
    );
    let effect = transition(at, 1)?;
    task.submit(vec![effect.clone(), boundary(run, &effect)?])?;
    let snapshot = task.capture_snapshot(run, at)?;
    let bytes = serde_json::to_vec(&snapshot)?;
    let snapshot: LedgerTaskSnapshot = serde_json::from_slice(&bytes)?;
    let file = CheckpointFile {
        sha256: Digest32(tagged_hash("test.owner", &bytes)),
        path: "snapshot.json".into(),
        bytes: bytes.len() as u64,
    };
    std::fs::write(dir.path().join(&file.path), bytes)?;
    task.record_checkpoint(file.clone(), at)?;
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let pointer_seq = reader.checkpoints()?.last().ok_or("checkpoint")?.0;
    let before = task.confirmation();
    let later = transition(Ts(at.0 + MINUTE), 2)?;
    task.submit(vec![later.clone()])?;
    let after = *task.chain();
    // Pointer rows advance SQLite seq, not the decision chain. A later partial commit
    // must remain outside the checkpoint and must never be silently swallowed.
    let anchor = VerifiedLedgerCheckpoint::read(&reader, pointer_seq, run)?;
    assert_eq!(anchor.physical_seq(), pointer_seq);
    assert!(pointer_seq > snapshot.chain_seq);
    assert_eq!(anchor.file(), &file);
    let mut restored = LedgerTask::restore_snapshot_checked(
        snapshot.clone(),
        &anchor,
        snapshot.pending_sources_digest,
        LedgerQueuePolicy::INITIAL,
    )?;
    assert_eq!(restored.confirmation(), before);
    let durable_rows = reader.verify()?.last_seq;
    restored.submit(vec![later])?;
    assert_eq!(*restored.chain(), after);
    assert_eq!(
        reader.verify()?.last_seq,
        durable_rows,
        "restore has no writer"
    );
    assert!(
        VerifiedLedgerCheckpoint::read(&reader, pointer_seq, RunKey(Digest32([8; 32]))).is_err()
    );
    assert!(VerifiedLedgerCheckpoint::read(&reader, 1, run).is_err());
    for field in 0..6 {
        let mut bad = snapshot.clone();
        match field {
            0 => bad.schema.push('x'),
            1 => bad.chain_seq += 1,
            2 => bad.chain_head = Digest32([88; 32]),
            3 => bad.captured_at.0 += MINUTE,
            4 => bad.confirmed_accounting = None,
            _ => bad.pending_sources_digest = Some(Digest32([77; 32])),
        }
        assert!(
            LedgerTask::restore_snapshot_checked(
                bad,
                &anchor,
                snapshot.pending_sources_digest,
                LedgerQueuePolicy::INITIAL
            )
            .is_err()
        );
    }
    Ok(())
}

struct UnconfirmedSink {
    failed: bool,
}
impl LedgerSink for UnconfirmedSink {
    fn append(&mut self, _: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if self.failed {
            Err(LedgerSinkError::Failed("injected".into()))
        } else {
            Err(LedgerSinkError::Lagging("injected".into()))
        }
    }
}

#[test]
fn pending_or_failed_effects_cannot_be_captured_even_after_sink_replacement() -> Fallible<()> {
    let run = RunKey(Digest32([7; 32]));
    let at = Ts(SYNTH_START + MINUTE);
    for failed in [false, true] {
        let mut task = LedgerTask::new(
            HashChain::genesis(&run),
            Some(Box::new(UnconfirmedSink { failed })),
            LedgerQueuePolicy::INITIAL,
        );
        assert_eq!(task.submit(vec![transition(at, 1)?]).is_err(), failed);
        assert!(task.capture_snapshot(run, at).is_err());
        task.replace_sink(None);
        assert!(task.capture_snapshot(run, at).is_err());
    }
    Ok(())
}

#[test]
fn checkpoint_barrier_must_be_reached_even_when_the_ledger_has_no_chained_rows() -> Fallible<()> {
    let config = synthetic_config()?;
    let dir = tempfile::Builder::new()
        .prefix("checkpoint_cut_")
        .tempdir()?;
    let ledger = dir.path().join("ledger.sqlite3");
    let at = Ts(SYNTH_START + MINUTE);
    let step = bars_step(at, &[])?;
    let mut kernel = Kernel::create(
        &config,
        vec![],
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&ledger, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    kernel.step(&step.batch, &step.payloads)?;
    assert!(build_checkpoint_body(&kernel, config.run_key, 1, Ts(at.0 + MINUTE)).is_err());
    let body = build_checkpoint_body(&kernel, config.run_key, 1, at)?;
    assert!(body.ledger_task.is_some());
    assert_eq!(kernel.chain().count(), 0);
    let file = write_checkpoint_file(dir.path(), "checkpoints", &body)?;
    kernel.record_checkpoint(file, at)?;
    drop(kernel);
    let mut tape = Tape {
        steps: vec![],
        tape_hash: Digest32([7; 32]),
    };
    assert!(recover_kernel(&config, vec![], &tape, &ledger, dir.path()).is_err());
    tape.steps.push(step);
    let recovered = recover_kernel(&config, vec![], &tape, &ledger, dir.path())?;
    assert_eq!(recovered.next_step, 1);
    assert_eq!(
        Some(recovered.kernel.capture_ledger_snapshot(at)?),
        body.ledger_task
    );
    // A v1 body from before owner snapshots still decodes and replays under the old contract.
    let mut legacy = serde_json::to_value(&body)?;
    legacy
        .as_object_mut()
        .ok_or("object")?
        .remove("ledger_task");
    let legacy: crypto_runtime::recovery::CheckpointBody = serde_json::from_value(legacy)?;
    assert!(legacy.ledger_task.is_none());
    let mut kernel = recovered.kernel;
    kernel.replace_sink(Some(Box::new(WriterSink {
        writer: open_ledger_writer(&ledger, config.run_key)?,
        watermark: Watermark::W0,
    })));
    kernel.record_checkpoint(
        write_checkpoint_file(dir.path(), "checkpoints", &legacy)?,
        at,
    )?;
    drop(kernel);
    recover_kernel(&config, vec![], &tape, &ledger, dir.path())?;
    Ok(())
}
