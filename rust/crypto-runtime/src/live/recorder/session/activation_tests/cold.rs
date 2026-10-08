//! Full native Store checkpoints and original physical R11/P0 recovery, no injected readiness.
use super::*;
use crate::live::recorder::checkpoint::{
    RecorderCheckpointLimits,
    recovery::{RecorderRecovery, recover_recorder_from_checkpoint_guarded_observed},
};
use crate::live::recorder::decision_sink::IngestSequenceSink;
use crate::live::recorder::resident::ResidentPolicy;
use crate::recovery::full_state::CheckpointRecovery;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_store::holdout::HoldoutLedger;

fn checkpoint_limits() -> RecorderCheckpointLimits {
    use crate::kernel::snapshot::KernelSnapshotLimits;
    use crate::kernel::state::snapshot::CampaignSnapshotLimits;
    use crypto_shadow::protection::ProtectionSnapshotLimits;
    // Same explicit bounded artifact/owner budget as the original operator cold fixture.
    RecorderCheckpointLimits {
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
fn policy() -> ResidentPolicy {
    ResidentPolicy {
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
fn guard() -> Fallible<HoldoutLedger> {
    let root = tempfile::tempdir()?;
    let path = root.path().join("activation_fixture_holdout.jsonl");
    let row = serde_json::json!({
        "created_at_us": SYNTH_START, "id": "ACTIVATION-COLD-FIXTURE",
        "identity": null, "kind": "BURNED", "prev_sha256": "0".repeat(64),
        "reason": "isolated original activation cold fixture",
        "schema": crypto_store::holdout::LEDGER_SCHEMA, "seq": 1,
        "source": "session/activation_tests/cold.rs",
        "symbols": crypto_domain::symbol::CORE_SYMBOLS.map(|symbol| symbol.code()),
        "unit": null, "venue": "*",
        "window": {"end_open": false, "t0_us": SYNTH_START - MINUTE,
            "t1_us": SYNTH_START + 24 * 60 * MINUTE}
    });
    let mut bytes = crypto_domain::canonical::encode_canonical(&row)?;
    bytes.push(b'\n');
    std::fs::write(&path, bytes)?;
    Ok(HoldoutLedger::load(&path)?)
}
fn restore<'a>(
    root: &Path,
    config: &'a KernelConfig,
    pointer: u64,
    tape: &TapeReader,
    end: u64,
) -> Fallible<RecorderRecovery<'a>> {
    let ledger = LedgerReader::open(&root.join("ledger.sqlite3"), &LedgerPolicy::default())?;
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: root,
        checkpoint_seq: pointer,
        tape,
        tape_range: Some((1, end)),
        artifact_limits: checkpoint_limits().artifact,
        kernel_limits: checkpoint_limits().kernel,
    };
    Ok(recover_recorder_from_checkpoint_guarded_observed(
        config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &policy(),
        checkpoint_limits().live,
        &guard()?,
        limits().inbox,
    )?)
}
fn physical_end(tape: &TapeReader) -> Fallible<u64> {
    tape.records()
        .try_fold(0, |_, row| Ok(row?.tape_seq))
        .map_err(|error: crypto_store::tape::TapeError| error.into())
}
fn pointer(root: &Path) -> Fallible<u64> {
    Ok(
        LedgerReader::open(&root.join("ledger.sqlite3"), &LedgerPolicy::default())?
            .verify()?
            .last_seq,
    )
}
fn pending_bytes(
    inputs: &crate::live::recorder::inputs::DecisionInputsSnapshot,
) -> Fallible<Vec<u8>> {
    Ok(serde_json::to_vec(&inputs.pending)?)
}

#[test]
fn activation_cold_covered_consumption_and_native_suffix_keep_exact_pending_and_original_receipts()
-> Fallible<()> {
    let root = tempfile::tempdir()?;
    let config = first_trade_fixture::config()?;
    let original = request(&config);
    let original_hash = request_hash(&original)?;
    let mut conflict = original.clone();
    conflict.expected_generation = 1;
    let conflict_hash = request_hash(&conflict)?;
    let mut future = original.clone();
    future.command_id = "original-future-activation".into();
    future.nonce = "original-future-activation-nonce".into();
    future.expected_generation = 1;
    future.requested_at = at(2);
    let future_hash = request_hash(&future)?;
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(writer(root.path(), &config)?)),
    )?;
    let authority = kernel.state().authority.clone();
    let mut core = core();
    let mut sink = store(root.path())?;
    let mut cache = ActivationReceiptCache::new(limits());
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    warm_sources(&mut core, &mut sink, &mut session)?;
    for (minute, command) in [(1, original.clone()), (2, conflict.clone())] {
        observe_source(&mut core, &mut sink, &mut session, minute)?;
        session.append_package_activation(&mut core, &mut sink, command, at(minute))?;
        assert!(session.execute_ready_observed(&mut core, &mut sink, at(minute), &mut cache)?);
        assert_eq!(session.pending_count(), 0);
    }
    assert!(
        crate::projection::activation::read_original_journal_receipt(session.kernel(), &conflict)?
            .is_none()
    );
    assert_eq!(
        receipt(&cache.read_rows(at(2)), conflict_hash)?["state"],
        "REFUSED"
    );
    assert_eq!(session.kernel().state().authority, authority);
    session.append_package_activation(&mut core, &mut sink, future.clone(), at(2))?;
    let pending = session
        .capture_snapshot_checked(&core, at(2), checkpoint_limits().live)?
        .inputs;
    assert_eq!(pending.pending.len(), 1);
    assert!(matches!(&pending.pending[0].body, EventPayload::PackageActivation(v) if v == &future));
    session.record_store_checkpoint(
        &mut core,
        &sink,
        root.path(),
        "state",
        at(2),
        checkpoint_limits(),
    )?;
    let cp = pointer(root.path())?;
    let cp_tape = TapeReader::open(&root.path().join("tape"))?;
    let cp_end = physical_end(&cp_tape)?;
    let mut covered = restore(root.path(), &config, cp, &cp_tape, cp_end)?;
    assert_eq!(covered.completed_steps(), 2);
    assert_eq!(
        pending_bytes(&covered.durable_pending_snapshot(at(2), checkpoint_limits().live)?)?,
        pending_bytes(&pending)?
    );
    let covered_cache = covered
        .take_recovered_activation_receipts()
        .ok_or("covered cache")?;
    assert!(covered_cache.history_is_complete());
    for hash in [original_hash, conflict_hash] {
        assert!(covered_cache.has_consumed_request(hash));
        assert!(!covered_cache.has_committed_request(hash));
        assert!(
            receipt(&covered_cache.read_rows(at(2)), hash).is_err(),
            "covered consumption is not historical APPLIED proof"
        );
    }
    assert!(!covered_cache.has_consumed_request(future_hash));
    assert_eq!(covered.kernel().state().authority, authority);
    assert_eq!(
        crate::projection::activation::read_original_journal_receipt(covered.kernel(), &original)?
            .ok_or("original journal")?
            .applied_at,
        at(1)
    );
    drop(covered);
    assert!(
        restore(root.path(), &config, cp, &cp_tape, cp_end + 1).is_err(),
        "early EOF cannot return a completed history owner"
    );
    drop(cp_tape);
    observe_source(&mut core, &mut sink, &mut session, 3)?;
    assert!(session.execute_ready_observed(&mut core, &mut sink, at(3), &mut cache)?);
    let suffix_position = session.checkpoint_position_checked(at(3))?.clone();
    let expected_rows = cache.read_rows(at(3));
    let expected = receipt(&expected_rows, future_hash)?.clone();
    let expected_chain = *session.kernel().chain();
    let expected_pending = session
        .capture_snapshot_checked(&core, at(3), checkpoint_limits().live)?
        .inputs;
    assert_eq!(session.kernel().state().authority, authority);
    drop(session);
    drop(core);
    drop(kernel);
    drop(sink);
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let ledger = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?;
    let tail = ledger.verify()?;
    let mut cold = restore(root.path(), &config, cp, &tape, physical_end(&tape)?)?;
    assert_eq!(cold.completed_steps(), 3);
    assert_eq!(cold.last_cut(), Some(&suffix_position));
    assert_eq!(*cold.kernel().chain(), expected_chain);
    assert_eq!(cold.kernel().state().authority, authority);
    assert_eq!(
        pending_bytes(&cold.durable_pending_snapshot(at(3), checkpoint_limits().live)?)?,
        pending_bytes(&expected_pending)?
    );
    let cold_cache = cold
        .take_recovered_activation_receipts()
        .ok_or("suffix cache")?;
    assert!(cold_cache.history_is_complete());
    assert!(cold_cache.has_consumed_request(future_hash));
    assert_eq!(
        receipt(&cold_cache.read_rows(at(3)), future_hash)?,
        &expected
    );
    assert_eq!(expected["state"], "APPLIED");
    assert_eq!(expected["activation_applied_at_us"], at(3).0);
    assert_eq!(expected["confirmed_cut_us"], suffix_position.decision_at.0);
    assert_eq!(
        expected["tape_content_digest"],
        suffix_position.content_digest.to_hex()
    );
    assert!(receipt(&cold_cache.read_rows(at(3)), original_hash).is_err());
    assert_eq!(
        crate::projection::activation::read_original_journal_receipt(cold.kernel(), &original)?
            .ok_or("old applied journal")?
            .applied_at,
        at(1)
    );
    assert_eq!(
        ledger.verify()?,
        tail,
        "cold observation changes no original durable row"
    );
    Ok(())
}

struct LostTapeAcknowledgement<'a>(&'a mut StoreRollupSink);
impl IngestSequenceSink for LostTapeAcknowledgement<'_> {
    fn allocate_ingest_sequence(&mut self, minimum: u64, at: Ts) -> Result<u64, LiveError> {
        self.0.allocate_ingest_sequence(minimum, at)
    }
}
impl DecisionCutSink for LostTapeAcknowledgement<'_> {
    fn write_decision_cut(
        &mut self,
        records: &[crypto_store::tape::TapeRecord],
    ) -> Result<crypto_store::tape::TapeReceipt, LiveError> {
        self.0.write_decision_cut(records)?;
        Err(LiveError::frame(
            "isolated ACK loss after complete original activation R11 append",
        ))
    }
}

#[test]
fn activation_cold_unapplied_wal_becomes_consumed_only_after_original_native_commit() -> Fallible<()>
{
    let root = tempfile::tempdir()?;
    let config = first_trade_fixture::config()?;
    let original = request(&config);
    let hash = request_hash(&original)?;
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(writer(root.path(), &config)?)),
    )?;
    let authority = kernel.state().authority.clone();
    let mut core = core();
    let mut sink = store(root.path())?;
    let mut cache = ActivationReceiptCache::new(limits());
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    warm_sources(&mut core, &mut sink, &mut session)?;
    observe_source(&mut core, &mut sink, &mut session, 1)?;
    assert!(session.execute_ready_observed(&mut core, &mut sink, at(1), &mut cache)?);
    session.append_package_activation(&mut core, &mut sink, original.clone(), at(1))?;
    let pending = session
        .capture_snapshot_checked(&core, at(1), checkpoint_limits().live)?
        .inputs;
    assert_eq!(pending.pending.len(), 1);
    let original_sequence = pending.pending[0]
        .envelope
        .ingest_seq
        .ok_or("original pending allocation")?;
    session.record_store_checkpoint(
        &mut core,
        &sink,
        root.path(),
        "state",
        at(1),
        checkpoint_limits(),
    )?;
    let cp = pointer(root.path())?;
    observe_source(&mut core, &mut sink, &mut session, 2)?;
    let pending_count = session.pending_count();
    assert!(
        session
            .execute_ready_observed(
                &mut core,
                &mut LostTapeAcknowledgement(&mut sink),
                at(2),
                &mut cache
            )
            .is_err()
    );
    assert_eq!(session.pending_count(), pending_count);
    assert_eq!(session.committed_cuts(), 1);
    assert_eq!(
        session
            .kernel()
            .state()
            .package_registry
            .snapshot()
            .generation,
        0
    );
    assert_eq!(session.kernel().state().authority, authority);
    assert!(!cache.has_consumed_request(hash));
    drop(session);
    drop(core);
    drop(kernel);
    let ledger = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?;
    let tail = ledger.verify()?;
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let end = physical_end(&tape)?;
    let mut probe = restore(root.path(), &config, cp, &tape, end)?;
    assert_eq!(probe.completed_steps(), 1);
    assert_eq!(probe.inputs().write_ahead_cuts(), 1);
    assert_eq!(
        pending_bytes(&probe.durable_pending_snapshot(at(1), checkpoint_limits().live)?)?,
        pending_bytes(&pending)?
    );
    let before = probe
        .take_recovered_activation_receipts()
        .ok_or("pre-WAL cache")?;
    assert!(before.history_is_complete());
    assert!(!before.has_consumed_request(hash));
    assert!(!before.has_committed_request(hash));
    assert!(receipt(&before.read_rows(at(2)), hash).is_err());
    drop(probe);
    assert_eq!(ledger.verify()?, tail);
    // This isolated second recovery starts the same original proof afresh; production WAL
    // still shares its one existing locked reader and does not reissue a Tape row.
    let recovered = restore(root.path(), &config, cp, &tape, end)?;
    let prefix = sink.tape_writer().prefix()?;
    let mut adopted = recovered.apply_write_ahead_guarded(
        sink.tape_writer(),
        writer(root.path(), &config)?,
        &guard()?,
    )?;
    assert_eq!(adopted.completed_steps(), 2);
    assert_eq!(adopted.inputs().write_ahead_cuts(), 0);
    assert_eq!(adopted.kernel().state().authority, authority);
    assert!(
        adopted
            .durable_pending_snapshot(at(2), checkpoint_limits().live)?
            .pending
            .is_empty()
    );
    let position = adopted.last_cut().ok_or("native WAL position")?.clone();
    let applied_tail = ledger.verify()?;
    adopted = adopted.apply_write_ahead_guarded(
        sink.tape_writer(),
        writer(root.path(), &config)?,
        &guard()?,
    )?;
    assert_eq!(
        ledger.verify()?,
        applied_tail,
        "second adoption produces no second native P0"
    );
    assert_eq!(sink.tape_writer().prefix()?, prefix);
    let after = adopted
        .take_recovered_activation_receipts()
        .ok_or("post-WAL cache")?;
    assert!(after.history_is_complete());
    assert!(after.has_consumed_request(hash));
    let output = after.read_rows(at(2));
    let row = receipt(&output, hash)?;
    assert_eq!(row["state"], "APPLIED");
    assert_eq!(row["activation_applied_at_us"], at(2).0);
    assert_eq!(row["confirmed_cut_us"], at(2).0);
    assert_eq!(row["source_ingest_seq"], original_sequence.to_string());
    assert_eq!(row["tape_content_digest"], position.content_digest.to_hex());
    assert_eq!(row["tape_prefix_digest"], position.prefix_digest.to_hex());
    assert_eq!(
        ledger
            .rows_after(0)
            .collect::<Result<Vec<_>, _>>()?
            .iter()
            .filter(|row| row.kind == K::PackageActivation)
            .count(),
        1
    );
    assert_eq!(
        applied_tail.chain.last_seq,
        adopted.kernel().chain().count()
    );
    assert_eq!(applied_tail.chain.head, adopted.kernel().chain().head());
    Ok(())
}

#[test]
fn activation_cold_original_history_budget_exhaustion_never_claims_complete_consumption()
-> Fallible<()> {
    let root = tempfile::tempdir()?;
    let config = first_trade_fixture::config()?;
    let native_cap = config
        .package_registry
        .read_limits()
        .ok_or("original registry budget")?
        .max_command_receipts;
    assert_eq!(native_cap, 8);
    let original = request(&config);
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(writer(root.path(), &config)?)),
    )?;
    let authority = kernel.state().authority.clone();
    let mut core = core();
    let mut sink = store(root.path())?;
    let mut cache = ActivationReceiptCache::new(limits());
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    warm_sources(&mut core, &mut sink, &mut session)?;
    let mut hashes = Vec::new();
    for index in 0..=native_cap {
        let minute = i64::try_from(index)?
            .checked_add(1)
            .ok_or("fixture minute")?;
        let mut command = original.clone();
        command.expected_generation = u64::try_from(index)?;
        hashes.push(request_hash(&command)?);
        observe_source(&mut core, &mut sink, &mut session, minute)?;
        session.append_package_activation(&mut core, &mut sink, command.clone(), at(minute))?;
        assert!(session.execute_ready_observed(&mut core, &mut sink, at(minute), &mut cache)?);
        assert_eq!(session.pending_count(), 0);
        if index != 0 {
            assert!(
                crate::projection::activation::read_original_journal_receipt(
                    session.kernel(),
                    &command
                )?
                .is_none(),
                "real nonce conflict P0 is deliberately absent from the original journal"
            );
        }
    }
    let last = i64::try_from(native_cap)?
        .checked_add(1)
        .ok_or("fixture last minute")?;
    assert_eq!(session.kernel().state().authority, authority);
    assert_eq!(
        session
            .kernel()
            .state()
            .package_registry
            .journal()
            .receipts
            .len(),
        1
    );
    session.record_store_checkpoint(
        &mut core,
        &sink,
        root.path(),
        "state",
        at(last),
        checkpoint_limits(),
    )?;
    let cp = pointer(root.path())?;
    drop(session);
    drop(core);
    drop(kernel);
    drop(sink);
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let mut recovered = restore(root.path(), &config, cp, &tape, physical_end(&tape)?)?;
    assert_eq!(
        recovered.completed_steps(),
        u64::try_from(native_cap)?
            .checked_add(1)
            .ok_or("cut count")?
    );
    assert_eq!(recovered.kernel().state().authority, authority);
    let restored = recovered
        .take_recovered_activation_receipts()
        .ok_or("bounded history cache")?;
    assert!(!restored.history_is_complete());
    for hash in hashes.iter().take(native_cap) {
        assert!(restored.has_consumed_request(*hash));
        assert!(!restored.has_committed_request(*hash));
    }
    assert!(!restored.has_consumed_request(*hashes.last().ok_or("overflow hash")?));
    assert_eq!(restored.read_rows(at(last))[0]["state"], "MISSING");
    assert_eq!(
        restored.read_rows(at(last))[0]["reason"],
        "ACTIVATION_CONSUMPTION_HISTORY_EXCEEDS_NATIVE_BUDGET"
    );
    let ledger = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?;
    assert_eq!(
        ledger
            .rows_after(0)
            .collect::<Result<Vec<_>, _>>()?
            .iter()
            .filter(|row| row.kind == K::PackageActivation)
            .count(),
        native_cap + 1
    );
    Ok(())
}
