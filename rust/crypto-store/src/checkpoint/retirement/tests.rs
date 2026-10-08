use super::*;
use crate::checkpoint::{
    pack_checkpoint, read_checkpoint, record_packed_checkpoint_verification, write_checkpoint,
};
use crate::retention::{
    DEFAULT_SOURCE_REMOVAL_GRACE_MS, read_retention_audit_batch, retention_log_path,
};
use std::collections::BTreeMap;
use std::fs;
use std::io::Write;
mod cancellation;

type Fallible<T = ()> = Result<T, Box<dyn std::error::Error>>;

fn execute_checkpoint_retirement(
    request: &CheckpointRetirementRequest,
) -> CheckpointRetirementResult<CheckpointRetirementOutcome> {
    super::execute_checkpoint_retirement(request, |_, approval| {
        if approval.ledger_seq != request.binding.ledger_seq
            || approval.decision_hash != request.binding.decision_hash
        {
            return Err(fail("fixture has no authenticated advanced prefix"));
        }
        Ok(())
    })
}

fn execute_with_observer(
    request: &CheckpointRetirementRequest,
    observer: impl FnMut(RetirementBoundary) -> CheckpointRetirementResult<()>,
) -> CheckpointRetirementResult<CheckpointRetirementOutcome> {
    super::execute_with_admission(request, |_, _| Ok(()), observer)
}

struct Fixture {
    _directory: tempfile::TempDir,
    request: CheckpointRetirementRequest,
    expected: BTreeMap<String, Vec<String>>,
    basis: crate::ledger::CheckpointFile,
}

fn fixture() -> Fallible<Fixture> {
    let directory = tempfile::tempdir()?;
    let root = directory.path().canonicalize()?;
    fs::create_dir(root.join("archive"))?;
    let limits = CheckpointLimits {
        max_file_bytes: 1 << 20,
        max_frame_bytes: 1 << 20,
        max_frame_uncompressed_bytes: 4 << 20,
        max_tokens: 100_000,
        max_text_bytes: 1 << 20,
        max_scalar_bytes: 65536,
        max_depth: 32,
        frame_rows: 1024,
        frame_text_bytes: 65536,
    };
    let mut values: Vec<_> = (0..3000)
        .map(|i| format!("immutable-checkpoint-value-{i:08}"))
        .collect();
    let basis = write_checkpoint(&root, "state", &values, limits)?;
    let mut expected = BTreeMap::new();
    let mut eligible = Vec::new();
    for id in 0..2 {
        values[id] = format!("distinct original {id}");
        let original = write_checkpoint(&root, "state", &values, limits)?;
        let copy = pack_checkpoint(&root, &original, &basis, limits, 1 << 20, 1 << 20)?;
        eligible.push(record_packed_checkpoint_verification(
            &root,
            "state",
            &copy,
            limits,
            1 << 20,
            1000,
        )?);
        expected.insert(original.path, values.clone());
    }
    eligible.sort_by(|a, b| a.original.path.cmp(&b.original.path));
    let request = CheckpointRetirementRequest {
        checkpoint_root: root.clone(),
        checkpoint_directory: "state".into(),
        archive_root: root.join("archive"),
        approved_plan: Digest32([3; 32]),
        current_plan: Digest32([3; 32]),
        binding: CheckpointRetirementBinding {
            run_key: Digest32([4; 32]),
            ledger_seq: 42,
            decision_hash: Digest32([5; 32]),
        },
        eligible,
        protected: BTreeSet::from([basis.path.clone()]),
        checkpoint_limits: limits,
        max_catalog_bytes: 1 << 20,
        max_journal_bytes: 1 << 20,
        now_ms: 1000 + DEFAULT_SOURCE_REMOVAL_GRACE_MS,
    };
    Ok(Fixture {
        _directory: directory,
        request,
        expected,
        basis,
    })
}

fn assert_recoverable(f: &Fixture) -> Fallible {
    assert!(f.request.checkpoint_root.join(&f.basis.path).exists());
    for receipt in &f.request.eligible {
        let state: Vec<String> = read_checkpoint(
            &f.request.checkpoint_root,
            &receipt.original,
            f.request.checkpoint_limits,
        )?;
        assert_eq!(state, f.expected[&receipt.original.path]);
    }
    Ok(())
}

#[test]
fn interrupted_preparation_and_unlink_converge_without_duplicate_audit_or_state_change() -> Fallible
{
    for boundary in [
        RetirementBoundary::PreparedSource,
        RetirementBoundary::Prepared,
        RetirementBoundary::Unlinked,
        RetirementBoundary::Completed,
    ] {
        let mut f = fixture()?;
        let original_bytes: u64 = f.request.eligible.iter().map(|r| r.original.bytes).sum();
        assert!(
            execute_with_observer(&f.request, |at| if at == boundary {
                Err(fail("isolated crash boundary"))
            } else {
                Ok(())
            })
            .is_err()
        );
        assert_recoverable(&f)?;
        // The first durable line already owns the whole approved set. Changed current plans
        // cannot add new files to that set or prevent completion of a partial preparation.
        f.request.current_plan = Digest32([8; 32]);
        let completed = execute_checkpoint_retirement(&f.request)?;
        assert_eq!(completed.completed_sources, 2);
        assert!(!completed.native_p3_commit_verified);
        assert!(completed.bytes_unlinked_this_call <= original_bytes);
        assert!(
            f.request.eligible.iter().all(|r| !f
                .request
                .checkpoint_root
                .join(&r.original.path)
                .exists())
        );
        assert_recoverable(&f)?;
        let path = retention_log_path(&f.request.archive_root);
        let before = fs::read(&path)?;
        let repeated = execute_checkpoint_retirement(&f.request)?;
        assert_eq!(repeated.bytes_unlinked_this_call, 0);
        assert_eq!(repeated.files_unlinked_this_call, 0);
        assert_eq!(fs::read(path)?, before);
        let facts = read_retention_audit_batch(
            &f.request.archive_root,
            RetentionAuditCursor::default(),
            Ts(f.request.now_ms * 1000),
        )?;
        assert_eq!(facts.len(), 4);
        assert!(facts[..2].iter().all(|v| v.record.action
            == RetentionAction::CheckpointRetirementPrepared
            && v.record.bytes_before == v.record.bytes_after));
        assert_eq!(
            facts[2..]
                .iter()
                .map(|v| v.record.src_bytes as u64)
                .sum::<u64>(),
            original_bytes
        );
    }
    Ok(())
}

#[test]
fn retirement_refuses_grace_protected_unknown_or_changed_approval_and_reserves_completion()
-> Fallible {
    let mut f = fixture()?;
    f.request.now_ms -= 1;
    assert!(execute_checkpoint_retirement(&f.request).is_err());
    f.request.now_ms += 1;
    let source = f.request.eligible[0].original.path.clone();
    f.request.protected.insert(source.clone());
    assert!(execute_checkpoint_retirement(&f.request).is_err());
    f.request.protected.remove(&source);
    f.request.current_plan = Digest32([8; 32]);
    assert!(execute_checkpoint_retirement(&f.request).is_err());
    f.request.current_plan = f.request.approved_plan;
    f.request.max_journal_bytes = 1024;
    assert!(execute_checkpoint_retirement(&f.request).is_err());
    assert!(!retention_log_path(&f.request.archive_root).exists());
    assert!(
        f.request.eligible.iter().all(|r| f
            .request
            .checkpoint_root
            .join(&r.original.path)
            .exists())
    );
    f.request.max_journal_bytes = 1 << 20;
    assert!(
        execute_with_observer(&f.request, |at| if at == RetirementBoundary::Prepared {
            Err(fail("prepared"))
        } else {
            Ok(())
        })
        .is_err()
    );
    let before = fs::read(retention_log_path(&f.request.archive_root))?;
    f.request.binding.ledger_seq += 1;
    assert!(execute_checkpoint_retirement(&f.request).is_err());
    f.request.binding.ledger_seq -= 1;
    // Prepared intent never conceals corruption of an original that still exists.
    fs::write(f.request.checkpoint_root.join(source), b"wrong original")?;
    assert!(execute_checkpoint_retirement(&f.request).is_err());
    assert_eq!(
        fs::read(retention_log_path(&f.request.archive_root))?,
        before
    );
    Ok(())
}

#[test]
fn an_uncommitted_torn_completion_is_rederived_from_intent_with_exact_copy_verification() -> Fallible
{
    let f = fixture()?;
    assert!(
        execute_with_observer(&f.request, |at| if at == RetirementBoundary::Unlinked {
            Err(fail("after unlink"))
        } else {
            Ok(())
        })
        .is_err()
    );
    let path = retention_log_path(&f.request.archive_root);
    let before = fs::read(&path)?;
    let tail = b"{\"uncommitted fixture";
    let mut writer = fs::OpenOptions::new().append(true).open(&path)?;
    writer.write_all(tail)?;
    writer.sync_all()?;
    drop(writer);
    let done = execute_checkpoint_retirement(&f.request)?;
    assert_eq!(done.removed_uncommitted_log_tail_bytes, tail.len() as u64);
    assert!(fs::read(path)?.starts_with(&before));
    assert_eq!(done.completed_sources, 2);
    assert_recoverable(&f)?;
    Ok(())
}

#[test]
fn partial_preparation_keeps_the_exact_approved_set_when_new_candidates_appear() -> Fallible {
    let mut f = fixture()?;
    assert!(
        execute_with_observer(&f.request, |at| {
            if at == RetirementBoundary::PreparedSource {
                Err(fail("partial prepare"))
            } else {
                Ok(())
            }
        })
        .is_err()
    );
    let values = vec!["new unapproved candidate".to_string(); 3000];
    let new_source = write_checkpoint(
        &f.request.checkpoint_root,
        "state",
        &values,
        f.request.checkpoint_limits,
    )?;
    let copy = pack_checkpoint(
        &f.request.checkpoint_root,
        &new_source,
        &f.basis,
        f.request.checkpoint_limits,
        1 << 20,
        1 << 20,
    )?;
    let new_receipt = record_packed_checkpoint_verification(
        &f.request.checkpoint_root,
        "state",
        &copy,
        f.request.checkpoint_limits,
        1 << 20,
        f.request.now_ms,
    )?;
    f.request.eligible.push(new_receipt);
    f.request
        .eligible
        .sort_by(|a, b| a.original.path.cmp(&b.original.path));
    f.expected.insert(new_source.path.clone(), values);
    f.request.current_plan = Digest32([8; 32]);
    let done = execute_checkpoint_retirement(&f.request)?;
    assert_eq!(done.completed_sources, 2);
    assert_eq!(done.files_unlinked_this_call, 2);
    assert!(f.request.checkpoint_root.join(&new_source.path).exists());
    assert_recoverable(&f)?;
    let facts = read_retention_audit_batch(
        &f.request.archive_root,
        RetentionAuditCursor::default(),
        Ts(f.request.now_ms * 1000),
    )?;
    assert_eq!(facts.len(), 4);
    assert_eq!(
        facts
            .iter()
            .filter(|v| v
                .record
                .checkpoint_retirement
                .as_ref()
                .unwrap()
                .prepared_source_set
                .is_some())
            .count(),
        1
    );
    let mut altered = facts[0].clone();
    altered
        .record
        .checkpoint_retirement
        .as_mut()
        .unwrap()
        .prepared_source_set
        .as_mut()
        .unwrap()
        .pop();
    assert!(altered.next_cursor(Ts(f.request.now_ms * 1000)).is_err());
    Ok(())
}
