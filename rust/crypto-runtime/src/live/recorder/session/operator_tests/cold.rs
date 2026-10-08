//! Original verified recovery suffix and native WAL adoption, no historical receipt inference.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;

fn checkpoint_limits() -> crate::live::recorder::checkpoint::RecorderCheckpointLimits {
    use crate::kernel::snapshot::KernelSnapshotLimits;
    use crate::kernel::state::snapshot::CampaignSnapshotLimits;
    use crypto_shadow::protection::ProtectionSnapshotLimits;
    crate::live::recorder::checkpoint::RecorderCheckpointLimits {
        artifact: crypto_store::checkpoint::CheckpointLimits {
            max_file_bytes: 64 << 20,
            max_frame_bytes: 4 << 20,
            max_frame_uncompressed_bytes: 4 << 20,
            max_tokens: 1_000_000,
            max_text_bytes: 32 << 20,
            max_scalar_bytes: 65536,
            max_depth: 128,
            frame_rows: 4096,
            frame_text_bytes: 65536,
        },
        kernel: KernelSnapshotLimits {
            owner: SnapshotLimits {
                max_entries: 100_000,
                max_string_bytes: 100_000,
            },
            campaign: CampaignSnapshotLimits {
                max_entries: 100_000,
                max_string_bytes: 100_000,
                protection: ProtectionSnapshotLimits {
                    max_pending_minutes: 1000,
                    max_line_history: 1000,
                    max_filled_versions: 1000,
                },
            },
        },
        live: SnapshotLimits {
            max_entries: 100_000,
            max_string_bytes: 100_000,
        },
    }
}
fn resident_policy() -> crate::live::recorder::resident::ResidentPolicy {
    crate::live::recorder::resident::ResidentPolicy {
        stream: crypto_map::producers::StreamLimits {
            max_bars_per_tf: 1024,
            max_zones: 4096,
            max_revisions: 16384,
            max_live_members: 4096,
        },
        inputs: input_policy(),
        live: LivePolicy::initial(),
        recorder: RecorderPolicy::initial(),
    }
}

#[test]
fn verified_cold_suffix_preserves_original_noop_cut_but_does_not_guess_prior_checkpoint_receipts()
-> Fallible<()> {
    use crate::live::recorder::checkpoint::recovery::recover_recorder_from_checkpoint;
    use crate::recovery::full_state::CheckpointRecovery;
    let root = tempfile::tempdir()?;
    let config = kernel_fixture::synthetic_config()?;
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(writer(root.path(), &config)?)),
    )?;
    let mut core = recorder();
    let mut sink = tape(root.path())?;
    let mut cache = OperatorReceiptCache::new(receipt_limits());
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    let prior = command(
        1,
        OperatorCommandKind::KillEntries,
        Ts(SYNTH_START + 10 * Dur::SECOND.0),
    )?;
    session.append_control(
        &mut core,
        &mut sink,
        EventPayload::Operator(prior.clone()),
        prior.requested_at_us,
    )?;
    assert!(session.execute_ready_observed(&mut core, &mut sink, cut(1), &mut cache)?);
    session.record_recorder_checkpoint(
        &mut core,
        root.path(),
        "state",
        cut(1),
        checkpoint_limits(),
    )?;
    let pointer = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?
    .verify()?
    .last_seq;
    for (seq, kind, second) in [
        (2, OperatorCommandKind::KillFlatten, 10),
        (3, OperatorCommandKind::KillEntries, 11),
    ] {
        let c = command(seq, kind, Ts(SYNTH_START + MINUTE + second * Dur::SECOND.0))?;
        session.append_control(
            &mut core,
            &mut sink,
            EventPayload::Operator(c.clone()),
            c.requested_at_us,
        )?;
    }
    assert!(session.execute_ready_observed(&mut core, &mut sink, cut(2), &mut cache)?);
    let position = session.checkpoint_position_checked(cut(2))?.clone();
    let expected = cache.read_rows(Some(3), cut(2));
    let chain = *session.kernel().chain();
    let summary = session.kernel().state().build_summary();
    drop(session);
    drop(core);
    drop(kernel);
    drop(sink);
    let ledger = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?;
    let ledger_before = ledger.verify()?;
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let records = tape.records().collect::<Result<Vec<_>, _>>()?;
    let end = records.last().ok_or("original physical Tape EOF")?.tape_seq;
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: root.path(),
        checkpoint_seq: pointer,
        tape: &tape,
        tape_range: Some((1, end)),
        artifact_limits: checkpoint_limits().artifact,
        kernel_limits: checkpoint_limits().kernel,
    };
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        checkpoint_limits().live,
    )?;
    assert_eq!(recovered.last_cut(), Some(&position));
    assert_eq!(*recovered.kernel().chain(), chain);
    assert_eq!(recovered.kernel().state().build_summary(), summary);
    let cold = recovered.read_operator_receipts(cut(2));
    for seq in [2, 3] {
        assert_eq!(receipt(&cold, seq)?, receipt(&expected, seq)?);
    }
    assert_eq!(receipt(&cold, 3)?["receipt_detail"], "NO_OP");
    assert!(
        receipt(&cold, 1).is_err(),
        "pre-checkpoint no-op has no retained exact application witness"
    );
    let mut only_latest = OperatorReceiptCache::new(receipt_limits());
    only_latest.observe_queued(&prior, cut(2));
    assert_eq!(
        receipt(&only_latest.read_rows(Some(3), cut(2)), 1)?["state"],
        "MISSING"
    );
    assert_eq!(ledger.verify()?, ledger_before);
    let wrong_eof = CheckpointRecovery {
        read_control: input.read_control.clone(),
        tape_range: Some((1, end + 1)),
        ..input
    };
    assert!(
        recover_recorder_from_checkpoint(
            &config,
            sources()?,
            &wrong_eof,
            Ts(SYNTH_START),
            &resident_policy(),
            checkpoint_limits().live
        )
        .is_err(),
        "failed full EOF must not return a receipt owner even after native suffix rows matched"
    );
    Ok(())
}

struct LostTapeAcknowledgement<'a>(&'a mut TapeWriter);
impl crate::live::recorder::decision_sink::IngestSequenceSink for LostTapeAcknowledgement<'_> {
    fn allocate_ingest_sequence(&mut self, minimum: u64, at: Ts) -> Result<u64, LiveError> {
        self.0
            .allocate_ingest_sequence(minimum, at)
            .map_err(|error| LiveError::frame(error.to_string()))
    }
}
impl DecisionCutSink for LostTapeAcknowledgement<'_> {
    fn write_decision_cut(
        &mut self,
        records: &[crypto_store::tape::TapeRecord],
    ) -> Result<crypto_store::tape::TapeReceipt, LiveError> {
        self.0
            .append(records)
            .map_err(|error| LiveError::frame(error.to_string()))?;
        Err(LiveError::frame(
            "isolated acknowledgement lost after original complete R11 append",
        ))
    }
}

#[test]
fn original_unapplied_wal_cut_receipt_appears_only_after_guarded_native_adoption_and_tail_checks()
-> Fallible<()> {
    use crate::live::recorder::checkpoint::recovery::recover_recorder_from_checkpoint;
    use crate::recovery::full_state::CheckpointRecovery;
    let root = tempfile::tempdir()?;
    let config = kernel_fixture::synthetic_config()?;
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(writer(root.path(), &config)?)),
    )?;
    let mut core = recorder();
    let mut sink = tape(root.path())?;
    let mut cache = OperatorReceiptCache::new(receipt_limits());
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    assert!(session.execute_ready_observed(&mut core, &mut sink, cut(1), &mut cache)?);
    session.record_recorder_checkpoint(
        &mut core,
        root.path(),
        "state",
        cut(1),
        checkpoint_limits(),
    )?;
    let pointer = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?
    .verify()?
    .last_seq;
    for (seq, kind, second) in [
        (1, OperatorCommandKind::KillFlatten, 10),
        (2, OperatorCommandKind::KillEntries, 11),
    ] {
        let c = command(seq, kind, Ts(SYNTH_START + MINUTE + second * Dur::SECOND.0))?;
        cache.observe_queued(&c, c.requested_at_us);
        session.append_control(
            &mut core,
            &mut sink,
            EventPayload::Operator(c.clone()),
            c.requested_at_us,
        )?;
    }
    assert!(
        session
            .execute_ready_observed(
                &mut core,
                &mut LostTapeAcknowledgement(&mut sink),
                cut(2),
                &mut cache
            )
            .is_err()
    );
    assert_eq!(session.committed_cuts(), 1);
    assert_eq!(session.kernel().state().last_inbox_seq, None);
    assert!(
        cache
            .read_rows(None, cut(2))
            .iter()
            .filter(|row| row["kind"] == "OPERATOR_RECEIPT")
            .all(|row| row["state"] != "APPLIED")
    );
    drop(session);
    drop(core);
    drop(kernel);
    let ledger = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?;
    let original_tail = ledger.verify()?;
    let reader = TapeReader::open(&root.path().join("tape"))?;
    let records = reader.records().collect::<Result<Vec<_>, _>>()?;
    let end = records.last().ok_or("complete original WAL EOF")?.tape_seq;
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: root.path(),
        checkpoint_seq: pointer,
        tape: &reader,
        tape_range: Some((1, end)),
        artifact_limits: checkpoint_limits().artifact,
        kernel_limits: checkpoint_limits().kernel,
    };
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        checkpoint_limits().live,
    )?;
    assert_eq!(recovered.completed_steps(), 1);
    assert_eq!(recovered.inputs().write_ahead_cuts(), 1);
    assert!(receipt(&recovered.read_operator_receipts(cut(2)), 1).is_err());
    assert_eq!(ledger.verify()?, original_tail);
    let original_prefix = sink.prefix()?;
    let recovered = recovered.apply_write_ahead(&sink, writer(root.path(), &config)?)?;
    assert_eq!(recovered.completed_steps(), 2);
    assert_eq!(recovered.inputs().write_ahead_cuts(), 0);
    assert_eq!(recovered.kernel().state().last_inbox_seq, Some(2));
    let rows = recovered.read_operator_receipts(cut(2));
    assert_eq!(receipt(&rows, 1)?["state"], "APPLIED");
    assert_eq!(receipt(&rows, 1)?["receipt_detail"], "MODE_CHANGED");
    assert_eq!(receipt(&rows, 2)?["state"], "APPLIED");
    assert_eq!(receipt(&rows, 2)?["receipt_detail"], "NO_OP");
    assert_eq!(receipt(&rows, 2)?["confirmed_cut_us"], cut(2).0);
    assert_eq!(
        receipt(&rows, 2)?["tape_content_digest"],
        recovered
            .last_cut()
            .ok_or("original WAL cut")?
            .content_digest
            .to_hex()
    );
    assert_eq!(
        sink.prefix()?,
        original_prefix,
        "adoption must not append/reissue an original Tape row"
    );
    let actual_tail = ledger.verify()?;
    assert_eq!(
        actual_tail.chain.last_seq,
        recovered.kernel().chain().count()
    );
    assert_eq!(actual_tail.chain.head, recovered.kernel().chain().head());
    validated(rows, cut(2))?;
    Ok(())
}
