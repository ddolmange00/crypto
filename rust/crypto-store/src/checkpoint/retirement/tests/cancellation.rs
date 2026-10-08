use super::*;

fn request(f: &Fixture) -> CheckpointRetirementCancellationRequest {
    let r = &f.request;
    CheckpointRetirementCancellationRequest {
        checkpoint_root: r.checkpoint_root.clone(),
        checkpoint_directory: r.checkpoint_directory.clone(),
        archive_root: r.archive_root.clone(),
        approved_plan: r.approved_plan,
        binding: r.binding.clone(),
        checkpoint_limits: r.checkpoint_limits,
        max_catalog_bytes: r.max_catalog_bytes,
        max_journal_bytes: r.max_journal_bytes,
        now_ms: r.now_ms,
        reason: "new checkpoint protects a formerly eligible source".into(),
    }
}

fn cancel(f: &Fixture) -> CheckpointRetirementResult<CheckpointRetirementCancellationOutcome> {
    cancel_checkpoint_retirement(&request(f), |_, approval| {
        if approval.ledger_seq != f.request.binding.ledger_seq
            || approval.decision_hash != f.request.binding.decision_hash
        {
            return Err(fail("fixture approved prefix changed"));
        }
        Ok(())
    })
}

#[test]
fn cancellation_preserves_remaining_originals_and_recovers_only_already_unlinked_effects()
-> Fallible {
    for boundary in [
        RetirementBoundary::PreparedSource,
        RetirementBoundary::Prepared,
        RetirementBoundary::Unlinked,
        RetirementBoundary::Completed,
    ] {
        let mut f = fixture()?;
        assert!(
            execute_with_observer(&f.request, |at| {
                if at == boundary {
                    Err(fail("isolated original crash"))
                } else {
                    Ok(())
                }
            })
            .is_err()
        );
        let path = f
            .request
            .eligible
            .last()
            .ok_or("missing second source")?
            .original
            .path
            .clone();
        f.request.protected.insert(path.clone());
        assert!(execute_checkpoint_retirement(&f.request).is_err());
        let present: Vec<_> = f
            .request
            .eligible
            .iter()
            .filter_map(|r| {
                let path = f.request.checkpoint_root.join(&r.original.path);
                path.exists().then_some(path)
            })
            .map(|path| Ok((path.clone(), fs::read(path)?)))
            .collect::<Fallible<_>>()?;
        let outcome = cancel(&f)?;
        assert!(outcome.cancelled);
        assert_eq!(outcome.approved_sources, 2);
        assert_eq!(outcome.completed_sources, 2 - present.len());
        assert_eq!(
            outcome.completed_records_recovered_this_call,
            usize::from(boundary == RetirementBoundary::Unlinked)
        );
        assert_eq!(outcome.files_unlinked_this_call, 0);
        assert_eq!(outcome.bytes_unlinked_this_call, 0);
        assert!(!outcome.native_p3_commit_verified);
        for (path, bytes) in present {
            assert_eq!(fs::read(path)?, bytes);
        }
        assert_recoverable(&f)?;
        let log = retention_log_path(&f.request.archive_root);
        let before = fs::read(&log)?;
        let repeated = cancel(&f)?;
        assert_eq!(repeated.recorded_reason, Some(request(&f).reason.clone()));
        assert_eq!(repeated.audit_cursor, outcome.audit_cursor);
        assert_eq!(repeated.completed_records_recovered_this_call, 0);
        assert_eq!(fs::read(&log)?, before);
        let rows = read_retention_audit_batch(
            &f.request.archive_root,
            RetentionAuditCursor::default(),
            Ts(f.request.now_ms * 1000),
        )?;
        let last = &rows.last().ok_or("cancellation not written")?.record;
        assert_eq!(last.action, RetentionAction::CheckpointRetirementCancelled);
        assert_eq!(
            (last.src_bytes, last.bytes_before, last.bytes_after),
            (0, 0, 0)
        );
        assert_eq!(
            read_checkpoint_retirement_cancellation(
                &f.request.archive_root,
                f.request.binding.run_key,
                Ts(f.request.now_ms * 1000),
                f.request.max_journal_bytes
            )?,
            Some(outcome.audit_cursor)
        );
        f.request.protected.remove(&path);
        assert!(
            execute_checkpoint_retirement(&f.request)
                .err()
                .ok_or("revoked plan resumed")?
                .to_string()
                .contains("cancelled")
        );
        // A separately approved plan can select just the surviving originals. The old source
        // set, logical pointers, completed effects and cancellation line are never rewritten.
        f.request
            .eligible
            .retain(|r| f.request.checkpoint_root.join(&r.original.path).exists());
        f.request.approved_plan = Digest32([9; 32]);
        f.request.current_plan = f.request.approved_plan;
        let completed = execute_checkpoint_retirement(&f.request)?;
        assert_eq!(completed.files_unlinked_this_call, f.request.eligible.len());
        assert!(fs::read(&log)?.starts_with(&before));
        assert_recoverable(&f)?;
    }
    Ok(())
}

#[test]
fn cancellation_requires_prior_intent_and_does_not_relabel_completed_work() -> Fallible {
    let f = fixture()?;
    assert!(cancel(&f).is_err());
    assert!(!retention_log_path(&f.request.archive_root).exists());
    execute_checkpoint_retirement(&f.request)?;
    let log = retention_log_path(&f.request.archive_root);
    let before = fs::read(&log)?;
    let completed = cancel(&f)?;
    assert!(!completed.cancelled);
    assert_eq!(completed.completed_sources, 2);
    assert_eq!(completed.files_unlinked_this_call, 0);
    assert_eq!(fs::read(log)?, before);
    Ok(())
}

#[test]
fn cancellation_refuses_unknown_binding_corrupt_missing_replacement_and_insufficient_log_budget()
-> Fallible {
    let f = fixture()?;
    assert!(
        execute_with_observer(&f.request, |at| {
            if at == RetirementBoundary::Prepared {
                Err(fail("prepared"))
            } else {
                Ok(())
            }
        })
        .is_err()
    );
    let log = retention_log_path(&f.request.archive_root);
    let before = fs::read(&log)?;
    let mut unknown = request(&f);
    unknown.approved_plan = Digest32([8; 32]);
    assert!(cancel_checkpoint_retirement(&unknown, |_, _| Ok(())).is_err());
    let mut wrong = request(&f);
    wrong.binding.run_key = Digest32([7; 32]);
    assert!(cancel_checkpoint_retirement(&wrong, |_, _| Ok(())).is_err());
    let mut limited = request(&f);
    limited.max_journal_bytes = before.len();
    assert!(cancel_checkpoint_retirement(&limited, |_, _| Ok(())).is_err());
    assert!(
        cancel_checkpoint_retirement(&request(&f), |_, _| Err(fail("original prefix changed")))
            .is_err()
    );
    assert_eq!(fs::read(&log)?, before);
    assert_recoverable(&f)?;

    let f = fixture()?;
    assert!(
        execute_with_observer(&f.request, |at| {
            if at == RetirementBoundary::Unlinked {
                Err(fail("unlinked"))
            } else {
                Ok(())
            }
        })
        .is_err()
    );
    let receipt = f.request.eligible.first().ok_or("missing first source")?;
    fs::write(
        f.request.checkpoint_root.join(&receipt.physical.path),
        b"corrupt replacement",
    )?;
    let log = retention_log_path(&f.request.archive_root);
    let before = fs::read(&log)?;
    assert!(cancel(&f).is_err());
    assert_eq!(fs::read(log)?, before);
    Ok(())
}

#[test]
fn cancelled_plan_scan_leaves_uncommitted_tail_untouched_and_binds_cancellation_reason() -> Fallible
{
    let f = fixture()?;
    assert!(
        execute_with_observer(&f.request, |at| {
            if at == RetirementBoundary::PreparedSource {
                Err(fail("partial preparation"))
            } else {
                Ok(())
            }
        })
        .is_err()
    );
    let outcome = cancel(&f)?;
    let mut changed_reason = request(&f);
    changed_reason.reason = "retry must not rewrite the original audit reason".into();
    let repeated = cancel_checkpoint_retirement(&changed_reason, |_, _| Ok(()))?;
    assert_eq!(repeated.recorded_reason, outcome.recorded_reason);
    assert_eq!(repeated.audit_cursor, outcome.audit_cursor);
    let log = retention_log_path(&f.request.archive_root);
    let mut bytes = fs::read(&log)?;
    bytes.extend_from_slice(b"uncommitted tail");
    fs::write(&log, &bytes)?;
    assert_eq!(
        read_checkpoint_retirement_cancellation(
            &f.request.archive_root,
            f.request.binding.run_key,
            Ts(f.request.now_ms * 1000),
            f.request.max_journal_bytes
        )?,
        Some(outcome.audit_cursor)
    );
    assert_eq!(fs::read(&log)?, bytes);
    let mut wrong = request(&f);
    wrong.reason = "\ninvalid control".into();
    assert!(cancel_checkpoint_retirement(&wrong, |_, _| Ok(())).is_err());
    assert_eq!(fs::read(log)?, bytes);
    Ok(())
}

#[test]
fn missing_original_during_partial_preparation_is_not_a_completed_retirement() -> Fallible {
    let f = fixture()?;
    assert!(
        execute_with_observer(&f.request, |at| {
            if at == RetirementBoundary::PreparedSource {
                Err(fail("partial preparation"))
            } else {
                Ok(())
            }
        })
        .is_err()
    );
    let source = &f.request.eligible.first().ok_or("source missing")?.original;
    fs::remove_file(f.request.checkpoint_root.join(&source.path))?;
    let log = retention_log_path(&f.request.archive_root);
    let before = fs::read(&log)?;
    assert!(
        cancel(&f)
            .err()
            .ok_or("unattributed loss was accepted")?
            .to_string()
            .contains("precedes complete batch preparation")
    );
    assert_eq!(fs::read(log)?, before);
    Ok(())
}

#[test]
fn committed_journal_refuses_completion_before_all_preparations_and_actions_after_cancellation()
-> Fallible {
    for cancelled in [false, true] {
        let f = fixture()?;
        assert!(
            execute_with_observer(&f.request, |at| {
                if at == RetirementBoundary::PreparedSource {
                    Err(fail("partial preparation"))
                } else {
                    Ok(())
                }
            })
            .is_err()
        );
        if cancelled {
            cancel(&f)?;
        }
        let now = Ts(f.request.now_ms * 1000);
        let mut journal = Journal::open(
            &f.request.archive_root,
            f.request.approved_plan,
            f.request.max_journal_bytes,
            now,
        )?;
        let first = journal
            .prepared
            .first_key_value()
            .ok_or("preparation missing")?
            .1;
        let mut proof = first
            .checkpoint_retirement
            .as_deref()
            .ok_or("proof missing")?
            .clone();
        proof.prepared_source_set = None;
        let invalid_sequence = build_record(
            &proof,
            &first.dst_sha256,
            RetentionAction::SourceRemoved,
            f.request.now_ms,
        )?;
        // Valid per-record hash and byte accounting are insufficient: the whole batch must
        // authorize the transition, even for history from an unrelated old plan.
        journal.append(&f.request.archive_root, invalid_sequence, now)?;
        let path = retention_log_path(&f.request.archive_root);
        let bytes = fs::read(&path)?;
        for approved in [f.request.approved_plan, Digest32([9; 32])] {
            assert!(
                Journal::open(
                    &f.request.archive_root,
                    approved,
                    f.request.max_journal_bytes,
                    now
                )
                .is_err()
            );
        }
        assert_eq!(fs::read(path)?, bytes);
        assert_recoverable(&f)?;
    }
    Ok(())
}
