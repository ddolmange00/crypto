//! Authenticated within-window Store buffers survive owner replacement without premature staging.
use super::market_recovery::sealed_source::{TapeSource, archive_closed_prefix, open_sink};
use super::*;
use crypto_store::lake::{
    LakeReadGuard, LakeRow, PublicationBudget, PublicationHistory, PublicationRequest,
    StagingWindow, load_staging_job,
};

struct Allow;
impl LakeReadGuard for Allow {
    fn validate_read(&self, _: Symbol, _: i64, _: i64) -> Result<(), String> {
        Ok(())
    }
}

fn staged_bytes(lake: &std::path::Path) -> Fallible<BTreeMap<std::path::PathBuf, Vec<u8>>> {
    let mut files = BTreeMap::new();
    let staging = lake.join("_staging");
    if staging.exists() {
        for job in std::fs::read_dir(staging)? {
            for entry in std::fs::read_dir(job?.path())? {
                let path = entry?.path();
                if path.is_file() {
                    files.insert(path.clone(), std::fs::read(path)?);
                }
            }
        }
    }
    Ok(files)
}

#[test]
fn actual_store_checkpoint_restores_unstaged_core5_bars_once_with_original_receipts() -> Fallible<()>
{
    for publish_before_crash in [false, true] {
        for source in [
            TapeSource::Active,
            TapeSource::Retained,
            TapeSource::SealedOnly,
        ] {
            for reused in [false, true] {
                restore_buffered_case(publish_before_crash, source, reused)?;
            }
        }
    }
    Ok(())
}

fn restore_buffered_case(publish_before_crash: bool, source: TapeSource, reused: bool) -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let config = kernel_config()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut core = core();
    let store = store_config(dir.path());
    let lake = store.lake_root.clone();
    std::fs::create_dir_all(&lake)?;
    let mut sink = open_sink(store, source)?;
    let cut_at = Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0);
    let observation_at = Ts(cut_at.0 + Dur::SECOND.0);
    let mut expected = BTreeMap::new();
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        for (index, symbol) in CORE_SYMBOLS.into_iter().enumerate() {
            let receipt =
                Ts(SYNTH_START + MINUTE + 2 * Dur::SECOND.0 + i64::try_from(index)? * 1000);
            let input = rest_bar(symbol, Ts(SYNTH_START), receipt, "101")?;
            let IngestInput::RestPolled { frames, .. } = &input else {
                return Err("REST bar input".into());
            };
            let MarketPayload::Kline(bar) = &frames[0].payload else {
                return Err("native decoded bar".into());
            };
            expected.insert(
                symbol,
                BarRow {
                    open_time_us: bar.open_time.0,
                    revision: 0,
                    available_at_us: receipt.0,
                    open_e8: bar.open.0,
                    high_e8: bar.high.0,
                    low_e8: bar.low.0,
                    close_e8: bar.close.0,
                    volume_e8: bar.volume.0,
                    quote_volume_e8: Some(bar.quote_volume.0),
                    trade_count: Some(bar.trade_count),
                    taker_buy_volume_e8: Some(bar.taker_buy_volume.0),
                    taker_buy_quote_volume_e8: Some(bar.taker_buy_quote_volume.0),
                },
            );
            core.apply_input_observed(input, &mut sink, &mut session)?;
        }
        assert!(session.execute_ready(&mut core, &mut sink, cut_at)?);
        assert_eq!(session.pending_count(), 0);
        let basis = if reused {
            let original = session.capture_store_checkpoint(&core, &sink, observation_at, limits())?
                .write_file(dir.path(), "state", limits().artifact)?;
            Some(crypto_store::checkpoint::CheckpointBasis::prepare(
                dir.path(), &original, limits().artifact, 2 << 20,
            )?)
        } else { None };
        session.record_store_checkpoint(
            &mut core,
            &sink,
            dir.path(),
            "state",
            observation_at,
            crypto_runtime::live::recorder::checkpoint::RecorderCheckpointPublication {
                limits: limits(), basis: basis.as_ref(),
            },
        )?;
    }
    assert_eq!(sink.counters().jobs_staged, 0);
    assert_eq!(sink.counters().rows_staged, 0);
    assert!(!lake.join("_staging").exists());
    let expected_chain = *kernel.chain();
    let expected_summary = kernel.state().build_summary();
    if publish_before_crash {
        let done = sink.close(observation_at)?;
        assert_eq!(done.jobs_staged, 5);
        assert_eq!(done.rows_staged, 5);
    } else {
        // A real post-checkpoint namespace reservation changes the physical Tape prefix,
        // without adding a decision or changing any saved rollup row.
        crypto_runtime::live::recorder::decision_sink::IngestSequenceSink::allocate_ingest_sequence(
            &mut sink,
            TapePolicy::default().ingest_sequence_block_size,
            if source == TapeSource::Active { observation_at } else {
                Ts(SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0 + Dur::HOUR.0)
            },
        )?;
        drop(sink); // Crash replacement: deliberately no Store close/release.
    }
    archive_closed_prefix(dir.path(), source)?;
    let original_files = staged_bytes(&lake)?;
    drop(core);
    drop(kernel);
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let before = ledger.verify()?;
    let checkpoint_seq = before.last_seq;
    let locked = open_sink(store_config(dir.path()), source)?;
    let native_sources = sources()?;
    let cold = locked.tape_writer().with_locked_reader(|tape| -> Fallible<_> {
        let last_tape = tape.records().try_fold(0u64, |_, row| row.map(|row| row.tape_seq))?;
        let cold_input = crypto_runtime::recovery::full_state::CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: dir.path(),
        checkpoint_seq,
        tape,
        tape_range: Some((1, last_tape)),
        artifact_limits: limits().artifact,
        kernel_limits: limits().kernel,
        };
        Ok(crypto_runtime::live::recorder::checkpoint::recovery::recover_recorder_from_checkpoint(
            &config,
            native_sources,
            &cold_input,
            Ts(SYNTH_START),
            &resident_policy(),
            limits().live,
        )?)
    })??;
    assert!(cold.has_sink_buffer_checkpoint());
    assert!(cold.awaiting_market_reconciliation());
    assert_eq!(cold.kernel().chain(), &expected_chain);
    drop(cold);
    drop(locked);
    let loaded = read_recorder_checkpoint(
        dir.path(),
        &ledger,
        checkpoint_seq,
        config.run_key,
        Ts(SYNTH_START),
        &resident_policy(),
        limits(),
    )?;
    let (kernel_state, restored_core, prepared, buffers) = loaded.into_parts();
    let mut kernel = Kernel::restore_captured_owned_state(
        &config,
        sources()?,
        kernel_state.into_captured(),
        &ledger,
        checkpoint_seq,
        limits().kernel,
    )?;
    {
        let restored_session = prepared.bind(&mut kernel, &restored_core)?;
        assert_eq!(restored_session.committed_cuts(), 1);
        assert_eq!(restored_session.pending_count(), 0);
    }
    assert_eq!(kernel.chain(), &expected_chain);
    assert_eq!(kernel.state().build_summary(), expected_summary);
    let history = PublicationHistory::load(
        &PublicationRequest {
            lake_root: &lake,
            window: StagingWindow {
                t0_us: SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0,
                t1_us: observation_at.0.div_euclid(MINUTE) * MINUTE,
            },
            cutoff_us: observation_at.0,
            budget: PublicationBudget {
                max_rows: 1000,
                max_files: 100,
                max_jobs: 100,
                max_bytes: 64 << 20,
            },
        },
        &Allow,
    )?;
    // Re-read the real authenticated artifact to mint a separate one-use handle.
    let rejected = read_recorder_checkpoint(
        dir.path(),
        &ledger,
        checkpoint_seq,
        config.run_key,
        Ts(SYNTH_START),
        &resident_policy(),
        limits(),
    )?;
    let (_, _, _, rejected_buffers) = rejected.into_parts();
    let mut wrong_config = store_config(dir.path());
    wrong_config.capture_id = "different-capture".into();
    let mut wrong_sink = open_sink(wrong_config, source)?;
    let sink_before =
        serde_json::to_vec(&wrong_sink.capture_snapshot_checked(observation_at, limits().live)?)?;
    assert!(
        wrong_sink
            .restore_checkpoint_buffers(
                rejected_buffers.ok_or("negative authenticated Store buffers")?,
                &history,
                observation_at,
            )
            .is_err()
    );
    assert_eq!(
        serde_json::to_vec(&wrong_sink.capture_snapshot_checked(observation_at, limits().live)?,)?,
        sink_before,
    );
    assert_eq!(staged_bytes(&lake)?, original_files);
    let rejected_done = wrong_sink.close(observation_at)?;
    assert_eq!(rejected_done.jobs_staged, 0);
    assert_eq!(rejected_done.rows_staged, 0);
    let mut sink = open_sink(store_config(dir.path()), source)?;
    sink.restore_checkpoint_buffers(
        buffers.ok_or("authenticated Store buffers")?,
        &history,
        observation_at,
    )?;
    {
        let session = read_recorder_checkpoint(
            dir.path(),
            &ledger,
            checkpoint_seq,
            config.run_key,
            Ts(SYNTH_START),
            &resident_policy(),
            limits(),
        )?
        .into_parts()
        .2
        .bind(&mut kernel, &restored_core)?;
        // The reopened sink has no cached append receipt: the actual complete Tape is checked.
        session.capture_store_checkpoint(&restored_core, &sink, observation_at, limits())?;
    }
    assert_eq!(staged_bytes(&lake)?, original_files);
    let done = sink.close(observation_at)?;
    assert_eq!(done.jobs_staged, if publish_before_crash { 0 } else { 5 });
    assert_eq!(done.rows_staged, if publish_before_crash { 0 } else { 5 });
    if publish_before_crash {
        assert_eq!(staged_bytes(&lake)?, original_files);
    }
    let mut actual = BTreeMap::new();
    for entry in std::fs::read_dir(lake.join("_staging"))? {
        let job = load_staging_job(&entry?.path())?;
        let reader = arrow::ipc::reader::StreamReader::try_new(
            std::fs::File::open(job.dir.join("part-000000.arrows"))?,
            None,
        )?;
        let mut rows = Vec::new();
        for batch in reader {
            rows.extend(
                BarRow::decode_batch(&batch?)
                    .map_err(|error| format!("staged bar decode: {error:?}"))?,
            );
        }
        assert_eq!(rows.len(), 1);
        assert!(actual.insert(job.job.symbol, rows.remove(0)).is_none());
    }
    assert_eq!(
        actual, expected,
        "all original row columns and dependency receipts survive"
    );
    assert_eq!(
        ledger.verify()?,
        before,
        "restoring/flushing Store rows does not step the kernel"
    );
    let empty = open_sink(store_config(dir.path()), source)?.close(observation_at)?;
    assert_eq!(empty.jobs_staged, 0);
    assert_eq!(empty.rows_staged, 0);
    Ok(())
}
