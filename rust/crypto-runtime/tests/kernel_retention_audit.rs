//! Real P3 commit, original Tape replay and authenticated checkpoint restoration of audit facts.
mod checkpoint_retirement_fixture;
mod kernel_fixture;
use crypto_domain::envelope::Provenance;
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::decision_tape::{decode_positioned_steps, encode_step};
use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, build_envelope};
use crypto_runtime::kernel::ledger::WriterSink;
use crypto_runtime::kernel::snapshot::{KernelSnapshotLimits, artifact::read_kernel_checkpoint};
use crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits;
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::context::ContextSeries;
use crypto_runtime::replay::kernel_run::TapeStep;
use crypto_shadow::protection::ProtectionSnapshotLimits;
use crypto_store::checkpoint::CheckpointLimits;
use crypto_store::ledger::{LedgerPolicy, LedgerReader, Watermark};
use crypto_store::retention::{
    RetentionAction, RetentionAppliedRecord, RetentionAuditCursor, RetentionAuditFact,
    RetentionClass, SourceRole,
};
use crypto_store::tape::{TapeOptions, TapePolicy, TapeReader, TapeWriter};
use kernel_fixture::*;

fn fact(previous: RetentionAuditCursor, n: u8) -> RetentionAuditFact {
    RetentionAuditFact {
        previous,
        record: RetentionAppliedRecord {
            action: RetentionAction::Archived,
            policy_id: "isolated-native-retention".into(),
            class: RetentionClass::SorPermanent,
            source_role: SourceRole::Original,
            job_id: format!("isolated-{n}"),
            src_paths: vec!["source.arrows".into()],
            src_bytes: 400,
            logical_hash: Digest32([n; 32]).to_hex(),
            dst_path: "copy.parquet".into(),
            dst_sha256: Digest32([n + 1; 32]).to_hex(),
            bytes_before: 400,
            bytes_after: 500,
            tier: "WARM".into(),
            prev_sha256: previous.sha256.to_hex(),
            at_ms: SYNTH_START / 1000,
            checkpoint_retirement: None,
        },
    }
}
fn at(minute: i64) -> Ts {
    Ts(SYNTH_START + minute * MINUTE)
}
fn step(minute: i64, facts: &[RetentionAuditFact]) -> Fallible<TapeStep> {
    let mut step = bars_step(at(minute), &[])?;
    let mut fields = step.batch.into_fields();
    for (i, fact) in facts.iter().enumerate() {
        let body = EventPayload::RetentionAudit(fact.clone());
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: None,
                source_event_time: Some(fact.source_time()?),
                available_at: at(minute),
                ingest_seq: Some(i as u64 + 1),
                provenance: Provenance::ADirect,
            },
            &body,
        )?;
        step.payloads.insert(envelope.event_id, body);
        fields.events.push(envelope);
    }
    fields.events.reverse();
    step.batch = crypto_domain::step::StepBatch::try_from(fields)?;
    Ok(step)
}
fn limits() -> KernelSnapshotLimits {
    KernelSnapshotLimits {
        owner: SnapshotLimits {
            max_entries: 30_000,
            max_string_bytes: 30_000,
        },
        campaign: CampaignSnapshotLimits {
            max_entries: 30_000,
            max_string_bytes: 30_000,
            protection: ProtectionSnapshotLimits {
                max_pending_minutes: 1000,
                max_line_history: 1000,
                max_filled_versions: 1000,
            },
        },
    }
}
fn file_limits() -> CheckpointLimits {
    CheckpointLimits {
        max_file_bytes: 64 << 20,
        max_frame_bytes: 4 << 20,
        max_frame_uncompressed_bytes: 4 << 20,
        max_tokens: 1_000_000,
        max_text_bytes: 32 << 20,
        max_scalar_bytes: 65536,
        max_depth: 128,
        frame_rows: 4096,
        frame_text_bytes: 65536,
    }
}

#[test]
fn audit_checkpoint_and_original_tape_replay_preserve_hash_and_authority() -> Fallible<()> {
    let a = fact(RetentionAuditCursor::default(), 1);
    let b = fact(a.next_cursor(at(1))?, 2);
    assert_audit_roundtrip(a, b)
}

fn assert_audit_roundtrip(a: RetentionAuditFact, b: RetentionAuditFact) -> Fallible<()> {
    let config = synthetic_config()?;
    let book = synthetic_book(&[])?;
    let context = ContextSeries::default();
    let source = || SymbolSource {
        symbol: Symbol::BTC,
        book: &book,
        history_start: at(0),
        last_close: at(0),
        context: &context,
    };
    let root = tempfile::tempdir()?;
    let ledger = root.path().join("ledger.sqlite3");
    let mut original = Kernel::create(
        &config,
        vec![source()],
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&ledger, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    let initial_authority = original.state().authority.clone();
    let legacy = original
        .state()
        .capture_snapshot(&config, at(0), limits().campaign)?;
    let value = serde_json::to_value(&legacy)?;
    assert!(
        value.get("retention_audit").is_none(),
        "old checkpoint bytes stay unchanged"
    );
    let legacy = serde_json::from_value(value)?;
    let restored_legacy = crypto_runtime::kernel::state::DecisionState::restore_snapshot_checked(
        legacy,
        &config,
        at(0),
        limits().campaign,
        None,
    )?;
    assert!(restored_legacy.retention_audit.is_origin());
    let first = step(1, std::slice::from_ref(&a))?;
    let tape_root = root.path().join("tape");
    let mut writer = TapeWriter::open(
        &tape_root,
        TapeOptions {
            policy: TapePolicy::default(),
            zone: crypto_store::lake::ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            owner: crypto_store::ledger::LockOwner::current("retention-audit-test"),
            sealed_through: 0,
        },
    )?;
    writer.append(&encode_step(&first)?)?;
    original.step(&first.batch, &first.payloads)?;
    assert_eq!(original.confirmation().queued_rows, 0);
    let captured = original.capture_full_state(at(1), limits().campaign)?;
    assert_eq!(
        captured.sections().decision.retention_audit,
        a.next_cursor(at(1))?
    );
    let tape = TapeReader::open(&tape_root)?;
    let records = tape.records().collect::<Result<Vec<_>, _>>()?;
    let cuts = decode_positioned_steps(&records, Some((1, writer.next_seq() - 1)), false)?;
    let file = captured.write_file(
        root.path(),
        "state",
        1,
        Some(&cuts[0].position),
        file_limits(),
    )?;
    original.record_checkpoint(file, at(1))?;
    let reader = LedgerReader::open(&ledger, &LedgerPolicy::default())?;
    let seq = reader.verify()?.last_seq;
    let loaded = read_kernel_checkpoint(root.path(), &reader, seq, config.run_key, file_limits())?;
    let mut restored = Kernel::restore_captured_state(
        &config,
        vec![source()],
        loaded.into_captured(),
        &reader,
        seq,
        limits(),
    )?;
    for (minute, facts) in [(2, vec![a.clone()]), (3, vec![b.clone()])] {
        let next = step(minute, &facts)?;
        writer.append(&encode_step(&next)?)?;
        assert_eq!(
            original.step(&next.batch, &next.payloads)?,
            restored.step(&next.batch, &next.payloads)?
        );
        assert_eq!(original.chain(), restored.chain());
    }
    assert_eq!(original.state().authority, initial_authority);
    assert_eq!(original.state().last_inbox_seq, None);
    assert_eq!(original.state().retention_audit, b.next_cursor(at(3))?);
    let rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        rows.iter()
            .filter(|r| r.kind == K::RetentionApplied)
            .count(),
        2
    );
    assert!(
        rows.iter()
            .filter(|r| r.kind == K::RetentionApplied)
            .all(|r| crypto_store::ledger::lane_of(r.kind) == crypto_store::ledger::LedgerLane::P3)
    );
    let mut replay = Kernel::create(&config, vec![source()], None)?;
    let records = TapeReader::open(&tape_root)?
        .records()
        .collect::<Result<Vec<_>, _>>()?;
    for cut in decode_positioned_steps(&records, Some((1, writer.next_seq() - 1)), false)? {
        replay.step(&cut.step.batch, &cut.step.payloads)?;
    }
    assert_eq!(replay.chain().head(), reader.verify()?.chain.head);
    assert_eq!(
        replay.state().retention_audit,
        original.state().retention_audit
    );
    Ok(())
}

#[test]
fn actual_retirement_preparation_and_completion_replay_through_original_tape_and_p3() -> Fallible<()>
{
    use crypto_store::checkpoint::{
        CheckpointRetirementBinding, CheckpointRetirementRequest, execute_checkpoint_retirement,
        pack_checkpoint, record_packed_checkpoint_verification, write_checkpoint,
    };
    use crypto_store::retention::{DEFAULT_SOURCE_REMOVAL_GRACE_MS, read_retention_audit_batch};
    let directory = tempfile::tempdir()?;
    let root = directory.path().canonicalize()?;
    std::fs::create_dir(root.join("archive"))?;
    let mut values: Vec<_> = (0..3000).map(|i| format!("original-row-{i:08}")).collect();
    let basis = write_checkpoint(&root, "state", &values, file_limits())?;
    values[10] = "changed original value".into();
    let original = write_checkpoint(&root, "state", &values, file_limits())?;
    let packed = pack_checkpoint(&root, &original, &basis, file_limits(), 1 << 20, 1 << 20)?;
    let now = SYNTH_START / 1000;
    let receipt = record_packed_checkpoint_verification(
        &root,
        "state",
        &packed,
        file_limits(),
        1 << 20,
        now - DEFAULT_SOURCE_REMOVAL_GRACE_MS,
    )?;
    let request = CheckpointRetirementRequest {
        checkpoint_root: root.clone(),
        checkpoint_directory: "state".into(),
        archive_root: root.join("archive"),
        approved_plan: Digest32([3; 32]),
        current_plan: Digest32([3; 32]),
        binding: CheckpointRetirementBinding {
            run_key: synthetic_config()?.run_key.0,
            ledger_seq: 7,
            decision_hash: Digest32([5; 32]),
        },
        eligible: vec![receipt],
        protected: std::collections::BTreeSet::from([basis.path]),
        checkpoint_limits: file_limits(),
        max_catalog_bytes: 1 << 20,
        max_journal_bytes: 1 << 20,
        now_ms: now,
    };
    let done = execute_checkpoint_retirement(&request, |_, _| Ok(()))?;
    assert!(!done.native_p3_commit_verified);
    assert!(!root.join(&original.path).exists());
    assert_eq!(
        crypto_store::checkpoint::read_checkpoint::<Vec<String>>(&root, &original, file_limits())?,
        values
    );
    let facts = read_retention_audit_batch(
        &request.archive_root,
        RetentionAuditCursor::default(),
        at(1),
    )?;
    assert_eq!(facts.len(), 2);
    assert_eq!(
        facts[0].record.action,
        RetentionAction::CheckpointRetirementPrepared
    );
    assert_eq!(facts[1].record.action, RetentionAction::SourceRemoved);
    assert_audit_roundtrip(facts[0].clone(), facts[1].clone())
}

#[test]
fn cancelled_preparation_replays_through_tape_p3_and_checkpoint_without_removal() -> Fallible<()> {
    use crypto_store::checkpoint::{
        CheckpointRetirementBinding, CheckpointRetirementCancellationRequest,
        cancel_checkpoint_retirement, pack_checkpoint, record_packed_checkpoint_verification,
        write_checkpoint,
    };
    use crypto_store::retention::{DEFAULT_SOURCE_REMOVAL_GRACE_MS, read_retention_audit_batch};
    let directory = tempfile::tempdir()?;
    let root = directory.path().canonicalize()?;
    let archive = root.join("archive");
    std::fs::create_dir(&archive)?;
    let mut values: Vec<_> = (0..3000)
        .map(|i| format!("retained-original-{i:08}"))
        .collect();
    let basis = write_checkpoint(&root, "state", &values, file_limits())?;
    values[0] = "original survives cancellation".into();
    let original = write_checkpoint(&root, "state", &values, file_limits())?;
    let original_bytes = std::fs::read(root.join(&original.path))?;
    let packed = pack_checkpoint(&root, &original, &basis, file_limits(), 1 << 20, 1 << 20)?;
    let now = SYNTH_START / 1000;
    let receipt = record_packed_checkpoint_verification(
        &root,
        "state",
        &packed,
        file_limits(),
        1 << 20,
        now - DEFAULT_SOURCE_REMOVAL_GRACE_MS,
    )?;
    let binding = CheckpointRetirementBinding {
        run_key: synthetic_config()?.run_key.0,
        ledger_seq: 7,
        decision_hash: Digest32([5; 32]),
    };
    let approved = Digest32([3; 32]);
    checkpoint_retirement_fixture::write_prepared_fixture(
        &root,
        &archive,
        approved,
        binding.clone(),
        vec![receipt],
        now,
    )?;
    let cancelled = cancel_checkpoint_retirement(
        &CheckpointRetirementCancellationRequest {
            checkpoint_root: root.clone(),
            checkpoint_directory: "state".into(),
            archive_root: archive.clone(),
            approved_plan: approved,
            binding,
            checkpoint_limits: file_limits(),
            max_catalog_bytes: 1 << 20,
            max_journal_bytes: 1 << 20,
            now_ms: now,
            reason: "operator revoked prepared fixture".into(),
        },
        |_, _| Ok(()),
    )?;
    assert!(cancelled.cancelled);
    assert!(!cancelled.native_p3_commit_verified);
    assert_eq!(cancelled.files_unlinked_this_call, 0);
    assert_eq!(std::fs::read(root.join(&original.path))?, original_bytes);
    let facts = read_retention_audit_batch(&archive, RetentionAuditCursor::default(), at(1))?;
    assert_eq!(facts.len(), 2);
    assert_eq!(
        facts[1].record.action,
        RetentionAction::CheckpointRetirementCancelled
    );
    assert_audit_roundtrip(facts[0].clone(), facts[1].clone())
}

#[test]
fn gap_conflict_future_and_uncommitted_queue_cannot_publish_an_acknowledged_checkpoint()
-> Fallible<()> {
    let config = synthetic_config()?;
    let root = tempfile::tempdir()?;
    let ledger = root.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create(
        &config,
        Vec::new(),
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&ledger, config.run_key)?,
            watermark: Watermark::W4,
        })),
    )?;
    let a = fact(RetentionAuditCursor::default(), 1);
    let b = fact(a.next_cursor(at(1))?, 2);
    let gap = step(1, &[b])?;
    assert!(kernel.step(&gap.batch, &gap.payloads).is_err());
    assert!(kernel.state().retention_audit.is_origin());
    let mut future = a.clone();
    future.record.at_ms = at(2).0 / 1000;
    let future = step(1, &[future])?;
    assert!(kernel.step(&future.batch, &future.payloads).is_err());
    let first = step(1, std::slice::from_ref(&a))?;
    kernel.step(&first.batch, &first.payloads)?;
    assert!(kernel.confirmation().queued_rows > 0);
    assert!(kernel.capture_full_state(at(1), limits().campaign).is_err());
    let reader = LedgerReader::open(&ledger, &LedgerPolicy::default())?;
    assert!(
        !reader
            .rows_after(0)
            .collect::<Result<Vec<_>, _>>()?
            .iter()
            .any(|r| r.kind == K::RetentionApplied)
    );
    kernel.set_storage_watermark(Watermark::W0);
    let again = step(2, std::slice::from_ref(&a))?;
    kernel.step(&again.batch, &again.payloads)?;
    assert_eq!(kernel.confirmation().queued_rows, 0);
    assert_eq!(
        reader
            .rows_after(0)
            .collect::<Result<Vec<_>, _>>()?
            .iter()
            .filter(|r| r.kind == K::RetentionApplied)
            .count(),
        1
    );
    let before = kernel.chain().head();
    let mut conflict = a;
    conflict.record.dst_sha256 = Digest32([99; 32]).to_hex();
    let conflict = step(3, &[conflict])?;
    assert!(kernel.step(&conflict.batch, &conflict.payloads).is_err());
    assert_eq!(kernel.chain().head(), before);
    Ok(())
}
