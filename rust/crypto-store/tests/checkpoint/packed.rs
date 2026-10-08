use super::*;
use crypto_store::checkpoint::{
    CheckpointBasis, checkpoint_dependencies, checkpoint_physical_files, pack_checkpoint,
    packed_checkpoint_path, write_checkpoint_with_basis,
};
#[path = "packed/catalog.rs"]
mod catalog;

fn policy() -> CheckpointLimits {
    CheckpointLimits {
        frame_rows: 1024,
        frame_text_bytes: 65536,
        max_tokens: 500_000,
        max_text_bytes: 4 << 20,
        ..limits()
    }
}
fn rows() -> Vec<Common> {
    (0..12000)
        .map(|id| Common {
            id,
            text: format!("candle-{id:08}-origin"),
        })
        .collect()
}

#[test]
fn packed_original_keeps_the_ledger_hash_and_supports_typed_and_reused_cold_read() -> TestResult {
    let root = TempDir::new()?;
    let cold = TempDir::new()?;
    let policy = policy();
    let mut rows = rows();
    let basis = write_checkpoint(root.path(), "checkpoints", &rows, policy)?;
    rows.last_mut().ok_or("last")?.text = "changed original".into();
    let original = write_checkpoint(root.path(), "checkpoints", &rows, policy)?;
    let original_bytes = fs::read(root.path().join(&original.path))?;
    let packed = pack_checkpoint(root.path(), &original, &basis, policy, 1 << 20, 2 << 20)?;
    assert!(packed.physical.bytes < original.bytes / 2);
    assert!(packed.index_bytes <= 2 << 20);
    assert_eq!(fs::read(root.path().join(&original.path))?, original_bytes);
    assert_eq!(
        pack_checkpoint(root.path(), &original, &basis, policy, 1 << 20, 2 << 20)?.physical,
        packed.physical
    );
    // Copy only the physical dependency closure. No original state is synthesized on disk.
    fs::create_dir(cold.path().join("checkpoints"))?;
    for file in [&packed.physical, &basis] {
        fs::copy(root.path().join(&file.path), cold.path().join(&file.path))?;
    }
    let loaded: Vec<Common> = read_checkpoint(cold.path(), &original, policy)?;
    assert_eq!(loaded, rows);
    assert!(!cold.path().join(&original.path).exists());
    let physical = checkpoint_physical_files(cold.path(), &original, policy)?;
    assert_eq!(physical.len(), 2);
    assert!(physical.contains(&packed.physical) && physical.contains(&basis));
    // A V2 token reference can read its exact standalone basis through physical compaction.
    let token_basis = CheckpointBasis::prepare(cold.path(), &original, policy, 2 << 20)?;
    rows[4].text = "later state".into();
    let reused =
        write_checkpoint_with_basis(cold.path(), "checkpoints", &rows, policy, &token_basis)?;
    assert_eq!(
        read_checkpoint::<Vec<Common>>(cold.path(), &reused, policy)?,
        rows
    );
    assert_eq!(
        checkpoint_dependencies(cold.path(), &reused, policy)?,
        vec![original.clone()]
    );
    let expanded = write_checkpoint(cold.path(), "reconstructed", &loaded, policy)?;
    assert_eq!(expanded.sha256, original.sha256);
    assert_eq!(fs::read(cold.path().join(expanded.path))?, original_bytes);
    Ok(())
}

#[test]
fn packing_refuses_budget_bad_original_and_missing_or_modified_physical_basis() -> TestResult {
    let root = TempDir::new()?;
    let cold = TempDir::new()?;
    let policy = policy();
    let mut values = rows();
    let basis = write_checkpoint(root.path(), "checkpoints", &values, policy)?;
    values[0].id = 999999;
    let original = write_checkpoint(root.path(), "checkpoints", &values, policy)?;
    assert!(pack_checkpoint(root.path(), &original, &basis, policy, 64, 2 << 20).is_err());
    assert!(pack_checkpoint(root.path(), &original, &basis, policy, 1 << 20, 1).is_err());
    assert_eq!(fs::read_dir(root.path().join("checkpoints"))?.count(), 2);
    let packed = pack_checkpoint(root.path(), &original, &basis, policy, 1 << 20, 2 << 20)?;
    fs::create_dir(cold.path().join("checkpoints"))?;
    let destination = cold.path().join(&packed.physical.path);
    fs::copy(root.path().join(&packed.physical.path), &destination)?;
    assert!(read_checkpoint::<Vec<Common>>(cold.path(), &original, policy).is_err());
    fs::copy(root.path().join(&basis.path), cold.path().join(&basis.path))?;
    assert_eq!(
        read_checkpoint::<Vec<Common>>(cold.path(), &original, policy)?,
        values
    );
    let packed_bytes = fs::read(&destination)?;
    for offset in [8, packed_bytes.len() - 1] {
        let mut bad = packed_bytes.clone();
        bad[offset] ^= 1;
        fs::write(&destination, bad)?;
        assert!(read_checkpoint::<Vec<Common>>(cold.path(), &original, policy).is_err());
    }
    fs::write(&destination, &packed_bytes)?;
    let mut bad = fs::read(cold.path().join(&basis.path))?;
    let end = bad.len() - 1;
    bad[end] ^= 1;
    fs::write(cold.path().join(&basis.path), bad)?;
    assert!(read_checkpoint::<Vec<Common>>(cold.path(), &original, policy).is_err());
    // A corrupt present original is never silently replaced by a valid packed copy.
    fs::write(root.path().join(&original.path), b"bad original")?;
    assert!(read_checkpoint::<Vec<Common>>(root.path(), &original, policy).is_err());
    assert!(root.path().join(packed_checkpoint_path(&original)).exists());
    Ok(())
}
