use super::*;
use crate::checkpoint::{read_packed_checkpoint_receipts, verify_packed_checkpoint_receipt};
use crate::retention::{DEFAULT_SOURCE_REMOVAL_GRACE_MS, compute_file_sha256};
use std::fs::{File, Metadata};
use std::path::Component;

pub(super) fn validate_request(r: &CheckpointRetirementRequest) -> CheckpointRetirementResult<()> {
    r.checkpoint_limits.validate()?;
    if [r.approved_plan, r.current_plan, r.binding.run_key].contains(&Digest32([0; 32]))
        || r.binding.ledger_seq == 0
        || r.now_ms < 0
        || r.max_journal_bytes == 0
        || r.max_catalog_bytes == 0
        || r.eligible.is_empty()
        || !r
            .eligible
            .windows(2)
            .all(|rows| rows[0].original.path < rows[1].original.path)
    {
        return Err(fail("invalid approval, binding or candidate inventory"));
    }
    validate_owner_paths(&r.checkpoint_root, &r.checkpoint_directory, &r.archive_root)?;
    let catalog = read_packed_checkpoint_receipts(
        &r.checkpoint_root,
        &r.checkpoint_directory,
        r.checkpoint_limits,
        r.max_catalog_bytes,
    )?;
    let bases: BTreeSet<_> = catalog.iter().map(|row| &row.basis.path).collect();
    for receipt in &r.eligible {
        if r.protected.contains(&receipt.original.path)
            || bases.contains(&receipt.original.path)
            || !catalog.contains(receipt)
        {
            return Err(fail("candidate is protected, unregistered or changed"));
        }
    }
    Ok(())
}

pub(super) fn validate_owner_paths(
    root: &Path,
    directory: &str,
    archive: &Path,
) -> CheckpointRetirementResult<()> {
    validate_directory(root)?;
    validate_directory(archive)?;
    for name in [
        crate::retention::WRITER_LOCK_FILE,
        crate::retention::RETENTION_LOG_FILE,
    ] {
        validate_path(archive, name, true, false)?;
    }
    validate_path(root, directory, false, true)?;
    Ok(())
}

pub(super) fn read_approved_proofs(
    r: &CheckpointRetirementRequest,
    journal: &Journal,
) -> CheckpointRetirementResult<Vec<CheckpointRetirementProof>> {
    if journal.cancelled.is_some() {
        return Err(fail("approved checkpoint retirement was durably cancelled"));
    }
    if let Some(proofs) = read_prepared_proofs(&r.checkpoint_root, &r.binding, journal)? {
        if proofs.iter().any(|p| !r.eligible.contains(&p.receipt)) {
            return Err(fail("prepared source set changed or is no longer eligible"));
        }
        return Ok(proofs);
    }
    // Before the first durable intent only the exact reviewed plan can create a source manifest.
    if r.current_plan != r.approved_plan {
        return Err(fail(
            "approved plan changed without a durable source manifest",
        ));
    }
    let approval = CheckpointRetirementApproval {
        plan_digest: r.approved_plan,
        run_key: r.binding.run_key,
        ledger_seq: r.binding.ledger_seq,
        decision_hash: r.binding.decision_hash,
        source_set_digest: checkpoint_retirement_source_digest(&r.eligible).map_err(fail)?,
        source_count: r.eligible.len(),
        checkpoint_root: root_wire(&r.checkpoint_root)?,
    };
    Ok(r.eligible
        .iter()
        .cloned()
        .map(|receipt| CheckpointRetirementProof {
            approval: approval.clone(),
            receipt,
            prepared_source_set: None,
            cancellation_reason: None,
        })
        .collect())
}

pub(super) fn read_prepared_proofs(
    root: &Path,
    binding: &CheckpointRetirementBinding,
    journal: &Journal,
) -> CheckpointRetirementResult<Option<Vec<CheckpointRetirementProof>>> {
    let prior: Vec<_> = journal
        .prepared
        .values()
        .map(|row| {
            row.checkpoint_retirement
                .as_deref()
                .cloned()
                .ok_or_else(|| fail("prepared source proof absent"))
        })
        .collect::<CheckpointRetirementResult<_>>()?;
    let prior_approval = prior.first().map(|p| &p.approval);
    if let Some(approval) = prior_approval {
        if prior.iter().any(|p| &p.approval != approval)
            || approval.checkpoint_root != root_wire(root)?
            || approval.run_key != binding.run_key
            || approval.ledger_seq > binding.ledger_seq
            || (approval.ledger_seq == binding.ledger_seq
                && approval.decision_hash != binding.decision_hash)
            || prior.len() > approval.source_count
        {
            return Err(fail(
                "prepared approval differs from original native binding",
            ));
        }
        let receipts = prior
            .iter()
            .find_map(|p| p.prepared_source_set.as_ref())
            .ok_or_else(|| fail("first preparation lost its approved source manifest"))?;
        if receipts.len() != approval.source_count
            || checkpoint_retirement_source_digest(receipts).map_err(fail)?
                != approval.source_set_digest
            || prior.iter().any(|p| !receipts.contains(&p.receipt))
        {
            return Err(fail("prepared source set changed or is no longer eligible"));
        }
        return Ok(Some(
            receipts
                .iter()
                .cloned()
                .map(|receipt| CheckpointRetirementProof {
                    approval: approval.clone(),
                    receipt,
                    prepared_source_set: None,
                    cancellation_reason: None,
                })
                .collect(),
        ));
    }
    Ok(None)
}

pub(super) fn verify_source(
    r: &CheckpointRetirementRequest,
    proof: &CheckpointRetirementProof,
    journal: &Journal,
) -> CheckpointRetirementResult<(PathBuf, bool, String)> {
    let receipt = &proof.receipt;
    if receipt
        .verified_at_ms
        .checked_add(DEFAULT_SOURCE_REMOVAL_GRACE_MS)
        .is_none_or(|due| due > r.now_ms)
    {
        return Err(fail("approved source is still within reader grace"));
    }
    for pointer in [&receipt.physical, &receipt.basis] {
        validate_path(&r.checkpoint_root, &pointer.path, false, false)?;
    }
    verify_packed_checkpoint_receipt(
        &r.checkpoint_root,
        &r.checkpoint_directory,
        receipt,
        r.checkpoint_limits,
    )?;
    let path = r.checkpoint_root.join(&receipt.original.path);
    let present = validate_path(&r.checkpoint_root, &receipt.original.path, true, false)?;
    if present {
        authenticate_raw(&r.checkpoint_root, &receipt.original, r.checkpoint_limits)?;
    } else if !journal.prepared.contains_key(&receipt.original.path) {
        return Err(fail(
            "original absent without this approved durable preparation",
        ));
    }
    let (plain_sha, _) =
        compute_file_sha256(&r.checkpoint_root.join(&receipt.physical.path)).map_err(fail)?;
    for recorded in [
        journal.prepared.get(&receipt.original.path),
        journal.removed.get(&receipt.original.path),
    ]
    .into_iter()
    .flatten()
    {
        if recorded
            .checkpoint_retirement
            .as_deref()
            .is_none_or(|saved| saved.approval != proof.approval || saved.receipt != proof.receipt)
            || recorded.dst_sha256 != plain_sha
        {
            return Err(fail("prepared/completed physical identity changed"));
        }
    }
    Ok((path, present, plain_sha))
}

pub(super) fn authenticate_raw(
    root: &Path,
    pointer: &crate::ledger::CheckpointFile,
    limits: CheckpointLimits,
) -> CheckpointRetirementResult<()> {
    validate_path(root, &pointer.path, false, false)?;
    let mut source = File::open(root.join(&pointer.path))?;
    super::super::artifact::authenticate(&mut source, pointer, limits)
}

fn is_link(metadata: &Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        metadata.file_type().is_symlink() || metadata.file_attributes() & 0x400 != 0
    }
    #[cfg(not(windows))]
    {
        metadata.file_type().is_symlink()
    }
}

pub(super) fn validate_directory(path: &Path) -> CheckpointRetirementResult<()> {
    if !path.is_absolute() {
        return Err(fail("maintenance owner must be absolute"));
    }
    for ancestor in path.ancestors() {
        let metadata = std::fs::symlink_metadata(ancestor)?;
        if !metadata.is_dir() || is_link(&metadata) {
            return Err(fail(
                "maintenance owner traverses a link/reparse/non-directory",
            ));
        }
    }
    Ok(())
}

pub(super) fn validate_path(
    root: &Path,
    relative: &str,
    absent_leaf: bool,
    directory: bool,
) -> CheckpointRetirementResult<bool> {
    if relative.is_empty()
        || relative.contains(['\\', ':'])
        || relative
            .split('/')
            .any(|v| v.is_empty() || v == "." || v == ".." || v.chars().any(char::is_control))
    {
        return Err(fail("non-normal maintenance source path"));
    }
    let mut path = root.to_path_buf();
    let mut components = Path::new(relative).components().peekable();
    while let Some(component) = components.next() {
        if !matches!(component, Component::Normal(_)) {
            return Err(fail("source escapes maintenance owner"));
        }
        path.push(component);
        let last = components.peek().is_none();
        let metadata = match std::fs::symlink_metadata(&path) {
            Ok(metadata) => metadata,
            Err(error) if last && absent_leaf && error.kind() == std::io::ErrorKind::NotFound => {
                return Ok(false);
            }
            Err(error) => return Err(error.into()),
        };
        if is_link(&metadata)
            || ((!last || directory) && !metadata.is_dir())
            || (last && !directory && !metadata.is_file())
        {
            return Err(fail("source traverses link/reparse or has wrong file kind"));
        }
    }
    Ok(true)
}
