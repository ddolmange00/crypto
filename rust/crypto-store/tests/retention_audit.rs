use crypto_domain::canonical::encode_canonical;
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use crypto_store::retention::{
    RetentionAction, RetentionAppliedRecord, RetentionAuditCursor, RetentionAuditFact,
    RetentionClass, SourceRole, read_retention_audit_batch, retention_log_path,
};
use std::fs;
type Fallible = Result<(), Box<dyn std::error::Error>>;
const AT: Ts = Ts(1_000_000);

fn record(previous: RetentionAuditCursor, job: usize) -> RetentionAppliedRecord {
    RetentionAppliedRecord {
        action: RetentionAction::Archived,
        policy_id: "isolated-storage".into(),
        class: RetentionClass::SorPermanent,
        source_role: SourceRole::Original,
        job_id: format!("isolated-job-{job}"),
        src_paths: vec!["original.arrows".into()],
        src_bytes: 100,
        logical_hash: Digest32([1; 32]).to_hex(),
        dst_path: "archive.parquet".into(),
        dst_sha256: Digest32([2; 32]).to_hex(),
        bytes_before: 100,
        bytes_after: 140,
        tier: "WARM".into(),
        prev_sha256: previous.sha256.to_hex(),
        at_ms: 100,
        checkpoint_retirement: None,
    }
}

fn root() -> Result<tempfile::TempDir, Box<dyn std::error::Error>> {
    let root = tempfile::tempdir()?;
    fs::write(
        root.path().join(crypto_store::retention::WRITER_LOCK_FILE),
        [],
    )?;
    Ok(root)
}

fn log(count: usize) -> Result<(Vec<u8>, Vec<RetentionAuditCursor>), Box<dyn std::error::Error>> {
    let mut bytes = Vec::new();
    let mut cursors = vec![RetentionAuditCursor::default()];
    for job in 0..count {
        let previous = *cursors.last().ok_or("cursor")?;
        let fact = RetentionAuditFact {
            previous,
            record: record(previous, job),
        };
        bytes.extend(encode_canonical(&serde_json::to_value(&fact.record)?)?);
        bytes.push(b'\n');
        cursors.push(fact.next_cursor(AT)?);
    }
    Ok((bytes, cursors))
}

#[test]
fn bounded_suffix_resumes_from_ack_without_modifying_the_log() -> Fallible {
    let root = root()?;
    let path = retention_log_path(root.path());
    assert!(
        read_retention_audit_batch(root.path(), RetentionAuditCursor::default(), AT)?.is_empty()
    );
    let (bytes, cursors) = log(19)?;
    fs::write(&path, &bytes)?;
    let a = read_retention_audit_batch(root.path(), cursors[0], AT)?;
    assert_eq!(a.len(), 8);
    assert_eq!(a[7].next_cursor(AT)?, cursors[8]);
    let b = read_retention_audit_batch(root.path(), cursors[8], AT)?;
    assert_eq!(b.len(), 8);
    let c = read_retention_audit_batch(root.path(), cursors[16], AT)?;
    assert_eq!(c.len(), 3);
    assert!(read_retention_audit_batch(root.path(), cursors[19], AT)?.is_empty());
    assert_eq!(fs::read(&path)?, bytes);
    Ok(())
}

#[test]
fn acknowledged_anchor_cannot_be_deleted_truncated_or_replaced() -> Fallible {
    let root = root()?;
    let path = retention_log_path(root.path());
    let (bytes, cursors) = log(3)?;
    assert!(read_retention_audit_batch(root.path(), cursors[2], AT).is_err());
    fs::write(&path, &bytes[..cursors[1].end as usize])?;
    assert!(read_retention_audit_batch(root.path(), cursors[2], AT).is_err());
    let mut changed = bytes.clone();
    changed[cursors[2].start as usize + 20] ^= 1;
    fs::write(&path, changed)?;
    assert!(read_retention_audit_batch(root.path(), cursors[2], AT).is_err());
    fs::write(&path, &bytes)?;
    assert_eq!(
        read_retention_audit_batch(root.path(), cursors[2], AT)?.len(),
        1
    );
    Ok(())
}

#[test]
fn a_visible_line_is_deferred_until_the_archive_writer_releases_its_commit_fence() -> Fallible {
    let root = root()?;
    let (bytes, cursors) = log(1)?;
    fs::write(retention_log_path(root.path()), bytes)?;
    let lease = fs::OpenOptions::new()
        .write(true)
        .open(root.path().join(crypto_store::retention::WRITER_LOCK_FILE))?;
    lease.try_lock()?;
    assert!(matches!(
        read_retention_audit_batch(root.path(), cursors[0], AT),
        Err(crypto_store::retention::RetentionError::WriterBusy { .. })
    ));
    drop(lease);
    assert_eq!(
        read_retention_audit_batch(root.path(), cursors[0], AT)?.len(),
        1
    );
    Ok(())
}

#[test]
fn incomplete_noncanonical_future_or_oversized_input_never_advances_ack() -> Fallible {
    let root = root()?;
    let path = retention_log_path(root.path());
    let (bytes, cursors) = log(2)?;
    for malformed in [
        bytes[..bytes.len() - 1].to_vec(),
        vec![b'x'; 65_537],
        [b" ".as_slice(), bytes.as_slice()].concat(),
    ] {
        fs::write(&path, &malformed)?;
        assert!(read_retention_audit_batch(root.path(), cursors[0], AT).is_err());
        assert_eq!(fs::read(&path)?, malformed);
    }
    fs::write(&path, &bytes)?;
    assert!(read_retention_audit_batch(root.path(), cursors[0], Ts(99_999)).is_err());
    let mut fact = RetentionAuditFact {
        previous: cursors[1],
        record: record(cursors[0], 2),
    };
    assert!(fact.next_cursor(AT).is_err());
    fact.record.prev_sha256 = cursors[1].sha256.to_hex();
    fact.record.bytes_after = 99;
    assert!(fact.next_cursor(AT).is_err());
    Ok(())
}
