//! First genuine cut can be a durable suffix or a failed-write WAL suffix of a zero-cut artifact.
use super::super::sealed_source::{TapeSource, archive_closed_prefix, open_sink};
use super::*;
use crypto_runtime::kernel::ledger::{LedgerSink, LedgerSinkError};
use crypto_store::ledger::TransitionRecord;

struct RefuseEconomic;
impl LedgerSink for RefuseEconomic {
    fn append(&mut self, _: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        Err(LedgerSinkError::Failed(
            "fixture first-cut ledger refusal".into(),
        ))
    }
}

#[test]
fn zero_cut_original_pending_is_consumed_once_by_durable_or_exact_wal_first_cut() -> Fallible<()> {
    let baseline = first_suffix(false, TapeSource::Active)?;
    assert_eq!(baseline, first_suffix(true, TapeSource::Active)?);
    for source in [TapeSource::Retained, TapeSource::SealedOnly] {
        assert_eq!(baseline, first_suffix(false, source)?);
        assert_eq!(baseline, first_suffix(true, source)?);
    }
    Ok(())
}

fn first_suffix(wal: bool, source: TapeSource) -> Fallible<Vec<u8>> {
    first_suffix_with_stop(wal, source, false)
}

#[test]
fn stop_after_wal_commit_discards_candidate_and_cold_restart_never_rebooks_the_cut() -> Fallible<()>
{
    assert_eq!(
        first_suffix(true, TapeSource::Active)?,
        first_suffix_with_stop(true, TapeSource::Active, true)?,
    );
    Ok(())
}

fn first_suffix_with_stop(
    wal: bool,
    source: TapeSource,
    stop_after_commit: bool,
) -> Fallible<Vec<u8>> {
    let root = tempfile::tempdir()?;
    std::fs::create_dir(root.path().join("lake"))?;
    let config = kernel_config()?;
    let path = root.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut core = core();
    let mut sink = open_sink(store_config(root.path()), source)?;
    let seed = Ts(SYNTH_START);
    let observed = Ts(SYNTH_START + 63 * Dur::SECOND.0);
    let cut = Ts(observed.0 + Dur::SECOND.0);
    let mut session = DecisionSession::new(&mut kernel, seed, policy())?;
    session.record_store_checkpoint(&mut core, &sink, root.path(), "state", seed, limits())?;
    for symbol in CORE_SYMBOLS {
        core.apply_input_observed(
            rest_bar(symbol, seed, observed, "101")?,
            &mut sink,
            &mut session,
        )?;
    }
    session.record_store_checkpoint(&mut core, &sink, root.path(), "state", observed, limits())?;
    let dto = session.capture_snapshot_checked(&core, observed, limits().live)?;
    assert!(dto.inputs.last_decision.is_none());
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let pointer = ledger.verify()?.last_seq;
    if wal {
        drop(session);
        kernel.replace_sink(Some(Box::new(RefuseEconomic)));
        session = DecisionSession::restore_snapshot_checked(
            &mut kernel,
            &core,
            dto,
            observed,
            seed,
            policy(),
            limits().live,
        )?;
        assert!(session.execute_ready(&mut core, &mut sink, cut).is_err());
        assert_eq!(ledger.verify()?.last_seq, pointer);
    } else {
        assert!(session.execute_ready(&mut core, &mut sink, cut)?);
        assert_eq!(session.pending_count(), 0);
    }
    drop(session);
    drop(kernel);
    drop(core);
    if source == TapeSource::Active {
        drop(sink);
    } else {
        sink.close(cut)?;
    }
    archive_closed_prefix(root.path(), source)?;
    let prefix_rows = ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    let locked = open_sink(store_config(root.path()), source)?;
    let original = locked
        .tape_writer()
        .with_locked_reader(|tape| tape.records().collect::<Result<Vec<_>, _>>())??;
    let end = original.last().ok_or("sealed first cut")?.tape_seq;
    let native_sources = sources()?;
    let interrupt = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    let signal = interrupt.clone();
    let stop_ledger = path.clone();
    let control = crypto_store::checkpoint::CheckpointReadControl::new(move || {
        if signal.load(std::sync::atomic::Ordering::SeqCst) {
            let tail = LedgerReader::open(&stop_ledger, &LedgerPolicy::default())
                .and_then(|reader| reader.verify())
                .map_err(std::io::Error::other)?;
            if tail.last_seq > pointer {
                return Err(std::io::Error::other(
                    "fixture operator stop after actual WAL commit",
                ));
            }
        }
        Ok(())
    });
    let mut recovered = locked.tape_writer().with_locked_reader(|tape| {
        recover_recorder_from_checkpoint(
            &config,
            native_sources,
            &CheckpointRecovery {
                read_control: control,
                ledger: &ledger,
                checkpoint_root: root.path(),
                checkpoint_seq: pointer,
                tape,
                tape_range: Some((1, end)),
                artifact_limits: limits().artifact,
                kernel_limits: limits().kernel,
            },
            seed,
            &resident_policy(),
            limits().live,
        )
    })??;
    assert_eq!(recovered.checkpoint_cut_count(), 0);
    assert_eq!(recovered.inputs().write_ahead_cuts(), u64::from(wal));
    assert_eq!(recovered.completed_steps(), u64::from(!wal));
    assert_eq!(
        recovered.inputs().consumed_pending_count(),
        if wal { 0 } else { 2 * CORE_SYMBOLS.len() }
    );
    if wal {
        assert_eq!(
            recovered
                .durable_pending_snapshot(cut, limits().live)?
                .last_decision,
            None
        );
        if stop_after_commit {
            interrupt.store(true, std::sync::atomic::Ordering::SeqCst);
            let before = ledger.verify()?;
            let error = recovered
                .apply_write_ahead(locked.tape_writer(), *writer(&path, &config)?)
                .err()
                .ok_or("operator stop must not export the candidate")?;
            assert!(
                error
                    .to_string()
                    .contains("fixture operator stop after actual WAL commit")
            );
            let committed = ledger.verify()?;
            assert!(
                committed.last_seq > before.last_seq,
                "the completed cut remains durable"
            );
            let native_sources = sources()?;
            recovered = locked.tape_writer().with_locked_reader(|tape| {
                recover_recorder_from_checkpoint(
                    &config,
                    native_sources,
                    &CheckpointRecovery {
                        read_control: Default::default(),
                        ledger: &ledger,
                        checkpoint_root: root.path(),
                        checkpoint_seq: pointer,
                        tape,
                        tape_range: Some((1, end)),
                        artifact_limits: limits().artifact,
                        kernel_limits: limits().kernel,
                    },
                    seed,
                    &resident_policy(),
                    limits().live,
                )
            })??;
            assert_eq!(
                ledger.verify()?,
                committed,
                "cold replay cannot duplicate committed effects"
            );
        } else {
            recovered =
                recovered.apply_write_ahead(locked.tape_writer(), *writer(&path, &config)?)?;
        }
        assert_eq!(recovered.inputs().write_ahead_cuts(), 0);
        assert_eq!(
            recovered.inputs().consumed_pending_count(),
            2 * CORE_SYMBOLS.len()
        );
        assert_eq!(
            ledger
                .rows_after(0)
                .take(prefix_rows.len())
                .collect::<Result<Vec<_>, _>>()?,
            prefix_rows
        );
    }
    assert_eq!(recovered.completed_steps(), 1);
    assert_eq!(recovered.last_cut().map(|p| p.decision_at), Some(cut));
    let pending = recovered.durable_pending_snapshot(cut, limits().live)?;
    assert_eq!(pending.last_decision, Some(cut));
    assert_eq!(pending.boundary, Ts(seed.0 + 2 * MINUTE));
    assert!(pending.pending.is_empty());
    assert_eq!(
        locked
            .tape_writer()
            .with_locked_reader(|tape| tape.records().collect::<Result<Vec<_>, _>>())??,
        original
    );
    Ok(serde_json::to_vec(
        recovered
            .kernel()
            .capture_full_state(cut, limits().kernel.campaign)?
            .sections(),
    )?)
}
