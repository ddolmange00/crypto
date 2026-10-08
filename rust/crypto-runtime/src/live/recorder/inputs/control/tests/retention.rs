use super::*;
use crypto_store::retention::{
    RetentionAction, RetentionAppliedRecord, RetentionAuditCursor, RetentionAuditFact,
    RetentionClass, SourceRole,
};

fn audit() -> EventPayload {
    EventPayload::RetentionAudit(RetentionAuditFact {
        previous: RetentionAuditCursor::default(),
        record: RetentionAppliedRecord {
            action: RetentionAction::Archived,
            policy_id: "isolated-audit".into(),
            class: RetentionClass::SorPermanent,
            source_role: SourceRole::Original,
            job_id: "native-pending-audit".into(),
            src_paths: vec!["original.arrows".into()],
            src_bytes: 100,
            logical_hash: Digest32([1; 32]).to_hex(),
            dst_path: "archive.parquet".into(),
            dst_sha256: Digest32([2; 32]).to_hex(),
            bytes_before: 100,
            bytes_after: 200,
            tier: "WARM".into(),
            prev_sha256: Digest32([0; 32]).to_hex(),
            at_ms: SEED.0 / 1000 - 1,
            checkpoint_retirement: None,
        },
    })
}

#[test]
fn original_audit_pending_recovers_once_with_unchanged_identity_and_budget() -> Fallible {
    let at = Ts(SEED.0 + 10 * Dur::SECOND.0);
    let mut inputs = DecisionInputs::new(SEED, policy())?;
    let body = audit();
    assert!(inputs.append_control(body.clone(), at, 1)?);
    assert!(!inputs.append_control(body.clone(), at, 2)?);
    let snapshot = inputs.capture_snapshot_checked(at, limits())?;
    let mut changed = snapshot.clone();
    if let EventPayload::RetentionAudit(fact) = &mut changed.pending[0].body {
        fact.record.dst_sha256 = Digest32([99; 32]).to_hex();
    }
    assert!(
        DecisionInputs::restore_snapshot_checked(changed, at, SEED, policy(), limits()).is_err()
    );
    assert!(
        DecisionInputs::restore_snapshot_checked(
            snapshot.clone(),
            at,
            SEED,
            policy(),
            SnapshotLimits {
                max_string_bytes: 256,
                ..limits()
            }
        )
        .is_err()
    );
    let mut duplicate = snapshot.clone();
    duplicate.pending.push(duplicate.pending[0].clone());
    assert!(
        DecisionInputs::restore_snapshot_checked(duplicate, at, SEED, policy(), limits()).is_err()
    );
    let wire = serde_json::to_vec(&snapshot)?;
    let mut restored = DecisionInputs::restore_snapshot_checked(
        serde_json::from_slice(&wire)?,
        at,
        SEED,
        policy(),
        limits(),
    )?;
    assert_eq!(
        serde_json::to_vec(&restored.capture_snapshot_checked(at, limits())?)?,
        wire
    );
    assert!(!restored.append_control(body.clone(), at, 3)?);
    let mut conflict = body.clone();
    if let EventPayload::RetentionAudit(fact) = &mut conflict {
        fact.record.job_id.push_str("-changed");
    }
    assert!(restored.append_control(conflict, at, 4).is_err());
    let due = SEED
        .checked_add(Dur::MINUTE)?
        .checked_add(policy().barrier.barrier_timeout)?;
    let step = restored.prepare(due)?.ok_or("audit closed cut")?;
    assert_eq!(step.batch.events.len(), 1);
    assert_eq!(step.payloads.values().next(), Some(&body));
    let encoded = crate::decision_tape::encode_step(&step)?;
    assert!(!encoded.is_empty());
    restored.commit(&step)?;
    assert_eq!(restored.pending_count(), 0);
    Ok(())
}
