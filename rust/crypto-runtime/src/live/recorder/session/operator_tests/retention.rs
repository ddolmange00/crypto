//! Poll retries cannot consume new original ingest leases; conflicts latch the session.
use super::*;
use crypto_domain::ids::Digest32;
use crypto_store::retention::{
    RetentionAction, RetentionAppliedRecord, RetentionAuditCursor, RetentionAuditFact,
    RetentionClass, SourceRole,
};

#[test]
fn repeated_retention_poll_preserves_original_ingest_lease_and_conflict_latches() -> Fallible<()> {
    let root = tempfile::tempdir()?;
    let config = kernel_fixture::synthetic_config()?;
    let mut kernel = Kernel::create(
        &config,
        Vec::new(),
        Some(Box::new(writer(root.path(), &config)?)),
    )?;
    let mut core = recorder();
    let mut sink = tape(root.path())?;
    let observed = Ts(SYNTH_START + 10 * Dur::SECOND.0);
    let original = EventPayload::RetentionAudit(RetentionAuditFact {
        previous: RetentionAuditCursor::default(),
        record: RetentionAppliedRecord {
            action: RetentionAction::Archived,
            policy_id: "isolated-native-audit".into(),
            class: RetentionClass::SorPermanent,
            source_role: SourceRole::Original,
            job_id: "original-retention-observation".into(),
            src_paths: vec!["source.arrows".into()],
            src_bytes: 100,
            logical_hash: Digest32([1; 32]).to_hex(),
            dst_path: "copy.parquet".into(),
            dst_sha256: Digest32([2; 32]).to_hex(),
            bytes_before: 100,
            bytes_after: 120,
            tier: "WARM".into(),
            prev_sha256: Digest32([0; 32]).to_hex(),
            at_ms: SYNTH_START / 1000,
            checkpoint_retirement: None,
        },
    });
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    session.append_control(&mut core, &mut sink, original.clone(), observed)?;
    let next_ingest = core.read_next_input_sequence();
    let tape_end = sink.next_seq();
    // More retries than one native ingest reservation block; bytes/identity must stay fixed.
    for _ in 0..2048 {
        session.append_control(&mut core, &mut sink, original.clone(), observed)?;
    }
    assert_eq!(core.read_next_input_sequence(), next_ingest);
    assert_eq!(sink.next_seq(), tape_end);
    let mut conflict = original;
    if let EventPayload::RetentionAudit(fact) = &mut conflict {
        fact.record.dst_sha256 = Digest32([99; 32]).to_hex();
    }
    assert!(
        session
            .append_control(&mut core, &mut sink, conflict, observed)
            .is_err()
    );
    assert!(
        session
            .execute_ready(&mut core, &mut sink, Ts(SYNTH_START + MINUTE))
            .is_err()
    );
    assert_eq!(sink.next_seq(), tape_end);
    let reader = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?;
    assert_eq!(reader.verify()?.last_seq, 0);
    Ok(())
}
