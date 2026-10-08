use super::*;
use crypto_store::checkpoint::{
    PACKED_CATALOG_FILE, read_packed_checkpoint_receipts, record_packed_checkpoint_verification,
};

#[test]
fn durable_copy_receipt_keeps_first_verification_time_and_never_removes_sources() -> TestResult {
    let root = TempDir::new()?;
    let policy = policy();
    let mut state = rows();
    let basis = write_checkpoint(root.path(), "checkpoints", &state, policy)?;
    state[5].text = "first updated state".into();
    let original = write_checkpoint(root.path(), "checkpoints", &state, policy)?;
    let raw = fs::read(root.path().join(&original.path))?;
    let packed = pack_checkpoint(root.path(), &original, &basis, policy, 1 << 20, 2 << 20)?;
    let receipt = record_packed_checkpoint_verification(
        root.path(),
        "checkpoints",
        &packed,
        policy,
        1 << 20,
        1000,
    )?;
    let path = root.path().join("checkpoints").join(PACKED_CATALOG_FILE);
    let recorded = fs::read(&path)?;
    assert_eq!(
        record_packed_checkpoint_verification(
            root.path(),
            "checkpoints",
            &packed,
            policy,
            1 << 20,
            2000,
        )?,
        receipt
    );
    assert_eq!(fs::read(&path)?, recorded);
    assert_eq!(
        read_packed_checkpoint_receipts(root.path(), "checkpoints", policy, 1 << 20)?,
        vec![receipt.clone()]
    );
    assert!(
        record_packed_checkpoint_verification(
            root.path(),
            "checkpoints",
            &packed,
            policy,
            1 << 20,
            999,
        )
        .is_err()
    );
    assert_eq!(fs::read(root.path().join(&original.path))?, raw);
    // A later copy has an independent clock; insertion must preserve the prior receipt.
    state[6].text = "second updated state".into();
    let next = write_checkpoint(root.path(), "checkpoints", &state, policy)?;
    let next = pack_checkpoint(root.path(), &next, &basis, policy, 1 << 20, 2 << 20)?;
    record_packed_checkpoint_verification(
        root.path(),
        "checkpoints",
        &next,
        policy,
        1 << 20,
        3000,
    )?;
    let loaded = read_packed_checkpoint_receipts(root.path(), "checkpoints", policy, 1 << 20)?;
    assert_eq!(loaded.len(), 2);
    assert!(loaded.contains(&receipt));
    assert!(root.path().join(&original.path).exists() && root.path().join(&basis.path).exists());
    let files = fs::read_dir(root.path().join("checkpoints"))?.collect::<Result<Vec<_>, _>>()?;
    assert!(!files.iter().any(|entry| {
        entry
            .path()
            .extension()
            .is_some_and(|extension| extension == "partial")
    }));
    Ok(())
}

#[test]
fn catalog_cannot_certify_modified_copy_or_exceed_caller_budget() -> TestResult {
    let root = TempDir::new()?;
    let policy = policy();
    let mut state = rows();
    let basis = write_checkpoint(root.path(), "checkpoints", &state, policy)?;
    state[5].text = "updated".into();
    let original = write_checkpoint(root.path(), "checkpoints", &state, policy)?;
    let packed = pack_checkpoint(root.path(), &original, &basis, policy, 1 << 20, 2 << 20)?;
    let path = root.path().join("checkpoints").join(PACKED_CATALOG_FILE);
    assert!(
        record_packed_checkpoint_verification(
            root.path(),
            "checkpoints",
            &packed,
            policy,
            10,
            1000
        )
        .is_err()
    );
    assert!(!path.exists());
    record_packed_checkpoint_verification(
        root.path(),
        "checkpoints",
        &packed,
        policy,
        1 << 20,
        1000,
    )?;
    let before = fs::read(&path)?;
    assert!(read_packed_checkpoint_receipts(root.path(), "checkpoints", policy, 10).is_err());
    let physical = root.path().join(&packed.physical.path);
    let mut bad = fs::read(&physical)?;
    *bad.last_mut().ok_or("empty packed copy")? ^= 1;
    fs::write(physical, bad)?;
    assert!(
        record_packed_checkpoint_verification(
            root.path(),
            "checkpoints",
            &packed,
            policy,
            1 << 20,
            2000
        )
        .is_err()
    );
    assert_eq!(fs::read(path)?, before);
    assert_eq!(
        read_checkpoint::<Vec<Common>>(root.path(), &original, policy)?,
        state
    );
    Ok(())
}
