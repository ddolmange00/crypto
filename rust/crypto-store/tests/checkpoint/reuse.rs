use super::*;
use crypto_store::checkpoint::{
    CheckpointBasis, checkpoint_dependencies, write_checkpoint_with_basis,
};

fn reuse_limits() -> CheckpointLimits {
    CheckpointLimits {
        frame_rows: 1024,
        frame_text_bytes: 65536,
        max_tokens: 500_000,
        max_text_bytes: 4 * 1024 * 1024,
        ..limits()
    }
}

#[derive(Serialize, Deserialize)]
struct Evolving {
    prefix: Vec<u64>,
    rows: Vec<Common>,
    native: Fixture,
}

fn evolving() -> Evolving {
    Evolving {
        prefix: vec![7, 8, 9],
        rows: (0..12_000)
            .map(|id| Common {
                id,
                text: format!("candle-{id:08}-origin"),
            })
            .collect(),
        native: fixture(),
    }
}

#[test]
fn shifted_changed_and_appended_state_reuses_exact_tokens_and_scalar_bits() -> TestResult {
    let root = TempDir::new()?;
    let policy = reuse_limits();
    let mut state = evolving();
    let original = write_checkpoint(root.path(), "checkpoints", &state, policy)?;
    let basis = CheckpointBasis::prepare(root.path(), &original, policy, 2 * 1024 * 1024)?;
    state.prefix.extend(10..75);
    state.rows.drain(..13);
    state.rows[91].text = "changed incumbent value".into();
    state.rows.extend((12_000..12_050).map(|id| Common {
        id,
        text: format!("new-{id}"),
    }));
    let full = write_checkpoint(root.path(), "checkpoints", &state, policy)?;
    let reused = write_checkpoint_with_basis(root.path(), "checkpoints", &state, policy, &basis)?;
    assert!(
        reused.bytes < full.bytes / 2,
        "unchanged history must actually be reused: {} vs {}",
        reused.bytes,
        full.bytes
    );
    let loaded: Evolving = read_checkpoint(root.path(), &reused, policy)?;
    // The standalone serializer binds all original float bits, 128-bit values and serde shapes.
    let decoded = write_checkpoint(root.path(), "checkpoints", &loaded, policy)?;
    assert_eq!(decoded.sha256, full.sha256);
    assert_eq!(
        checkpoint_dependencies(root.path(), &reused, policy)?,
        vec![original.clone()]
    );
    assert!(checkpoint_dependencies(root.path(), &original, policy)?.is_empty());
    let repeated = write_checkpoint_with_basis(root.path(), "checkpoints", &state, policy, &basis)?;
    assert_eq!(repeated, reused);
    assert!(CheckpointBasis::prepare(root.path(), &reused, policy, 2 * 1024 * 1024).is_err());
    assert!(CheckpointBasis::prepare(root.path(), &original, policy, 32).is_err());
    Ok(())
}

#[test]
fn replica_requires_its_own_basis_and_missing_or_changed_basis_never_falls_back() -> TestResult {
    let root = TempDir::new()?;
    let replica = TempDir::new()?;
    let policy = reuse_limits();
    let state = evolving();
    let original = write_checkpoint(root.path(), "checkpoints", &state, policy)?;
    let basis = CheckpointBasis::prepare(root.path(), &original, policy, 2 * 1024 * 1024)?;
    let reused = write_checkpoint_with_basis(root.path(), "checkpoints", &state, policy, &basis)?;
    fs::create_dir(replica.path().join("checkpoints"))?;
    fs::copy(
        root.path().join(&reused.path),
        replica.path().join(&reused.path),
    )?;
    assert!(read_checkpoint::<Evolving>(replica.path(), &reused, policy).is_err());
    fs::copy(
        root.path().join(&original.path),
        replica.path().join(&original.path),
    )?;
    assert!(read_checkpoint::<Evolving>(replica.path(), &reused, policy).is_ok());
    let mut bytes = fs::read(root.path().join(&original.path))?;
    let last = bytes.len() - 1;
    bytes[last] ^= 1;
    fs::write(root.path().join(&original.path), bytes)?;
    assert!(read_checkpoint::<Evolving>(root.path(), &reused, policy).is_err());
    assert!(write_checkpoint_with_basis(root.path(), "new", &state, policy, &basis).is_err());
    assert!(!root.path().join("new").exists());
    assert!(write_checkpoint_with_basis(replica.path(), "new", &state, policy, &basis).is_err());
    Ok(())
}

#[test]
fn small_publication_budget_does_not_truncate_state_or_require_reserving_the_basis_again()
-> TestResult {
    let root = TempDir::new()?;
    let policy = reuse_limits();
    let state = evolving();
    let original = write_checkpoint(root.path(), "checkpoints", &state, policy)?;
    let basis = CheckpointBasis::prepare(root.path(), &original, policy, 2 * 1024 * 1024)?;
    let small = CheckpointLimits {
        max_file_bytes: original.bytes / 4,
        max_frame_bytes: original.bytes / 4,
        ..policy
    };
    let reused = write_checkpoint_with_basis(root.path(), "checkpoints", &state, small, &basis)?;
    assert!(reused.bytes < small.max_file_bytes);
    assert!(read_checkpoint::<Evolving>(root.path(), &reused, policy).is_ok());
    let too_small = CheckpointLimits {
        max_file_bytes: 512,
        max_frame_bytes: 512,
        ..policy
    };
    assert!(matches!(
        write_checkpoint_with_basis(root.path(), "refused", &state, too_small, &basis),
        Err(CheckpointError::Limit("file bytes"))
    ));
    assert_eq!(fs::read_dir(root.path().join("refused"))?.count(), 0);
    Ok(())
}

#[test]
fn expanded_reference_stream_still_obeys_tokens_text_and_caller_owner_limits() -> TestResult {
    let root = TempDir::new()?;
    let policy = reuse_limits();
    let rows: Vec<u64> = (0..12_000).collect();
    let original = write_checkpoint(root.path(), "checkpoints", &rows, policy)?;
    let basis = CheckpointBasis::prepare(root.path(), &original, policy, 2 * 1024 * 1024)?;
    let expanded: Vec<u64> = rows.iter().chain(rows.iter()).copied().collect();
    let reused =
        write_checkpoint_with_basis(root.path(), "checkpoints", &expanded, policy, &basis)?;
    assert!(
        read_checkpoint::<Vec<u64>>(
            root.path(),
            &reused,
            CheckpointLimits {
                max_tokens: 15_000,
                ..policy
            }
        )
        .is_err()
    );
    assert!(read_checkpoint_with_seed(root.path(), &reused, policy, CallerRows(15_000)).is_err());
    let text: Vec<String> = (0..4000).map(|i| format!("value-{i:05}")).collect();
    let original = write_checkpoint(root.path(), "checkpoints", &text, policy)?;
    let basis = CheckpointBasis::prepare(root.path(), &original, policy, 2 * 1024 * 1024)?;
    let reused = write_checkpoint_with_basis(root.path(), "checkpoints", &text, policy, &basis)?;
    assert!(
        read_checkpoint::<Vec<String>>(
            root.path(),
            &reused,
            CheckpointLimits {
                max_text_bytes: 20_000,
                ..policy
            }
        )
        .is_err()
    );
    Ok(())
}

fn publish_corrupt(root: &std::path::Path, bytes: Vec<u8>) -> TestResultPointer {
    let sha256 = Digest32(tagged_hash(SNAPSHOT_TAG, &bytes));
    let pointer = CheckpointFile {
        sha256,
        path: format!("checkpoints/{}.cpipc", sha256.to_hex()),
        bytes: bytes.len() as u64,
    };
    fs::write(root.join(&pointer.path), bytes)?;
    Ok(pointer)
}
type TestResultPointer = Result<CheckpointFile, Box<dyn Error>>;

#[test]
fn authenticated_bad_references_and_paths_are_rejected_before_returning_state() -> TestResult {
    let root = TempDir::new()?;
    let policy = reuse_limits();
    let state = evolving();
    let original = write_checkpoint(root.path(), "checkpoints", &state, policy)?;
    let basis = CheckpointBasis::prepare(root.path(), &original, policy, 2 * 1024 * 1024)?;
    let reused = write_checkpoint_with_basis(root.path(), "checkpoints", &state, policy, &basis)?;
    let bytes = fs::read(root.path().join(&reused.path))?;
    let reference_at = 8 + 32 + 8 + 4 + original.path.len();
    assert_eq!(bytes[reference_at], 2);
    for (offset, value) in [(1, u64::MAX), (9, u64::MAX), (17, 0)] {
        let mut corrupt = bytes.clone();
        corrupt[reference_at + offset..reference_at + offset + 8]
            .copy_from_slice(&value.to_le_bytes());
        let pointer = publish_corrupt(root.path(), corrupt)?;
        assert!(read_checkpoint::<Evolving>(root.path(), &pointer, policy).is_err());
    }
    let mut corrupt = bytes.clone();
    corrupt[reference_at + 25] ^= 1;
    let pointer = publish_corrupt(root.path(), corrupt)?;
    assert!(read_checkpoint::<Evolving>(root.path(), &pointer, policy).is_err());
    let mut corrupt = bytes.clone();
    let path_at = 8 + 32 + 8 + 4;
    corrupt[path_at..path_at + 3].copy_from_slice(b"../");
    let pointer = publish_corrupt(root.path(), corrupt)?;
    assert!(read_checkpoint::<Evolving>(root.path(), &pointer, policy).is_err());
    assert!(checkpoint_dependencies(root.path(), &pointer, policy).is_err());
    let mut corrupt = bytes;
    corrupt.push(0);
    let pointer = publish_corrupt(root.path(), corrupt)?;
    assert!(read_checkpoint::<Evolving>(root.path(), &pointer, policy).is_err());
    Ok(())
}
