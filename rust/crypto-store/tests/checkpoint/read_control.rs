use super::*;
use crypto_store::checkpoint::{
    CheckpointBasis, CheckpointReadControl, pack_checkpoint, read_checkpoint_controlled,
    read_checkpoint_with_seed_controlled, write_checkpoint_with_basis,
};
use std::sync::{
    Arc,
    atomic::{AtomicBool, AtomicUsize, Ordering},
};

struct StopAtRow {
    stop: Arc<AtomicBool>,
    consumed: Arc<AtomicUsize>,
}
impl<'de> serde::de::DeserializeSeed<'de> for StopAtRow {
    type Value = Vec<u64>;
    fn deserialize<D: serde::Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        d.deserialize_seq(self)
    }
}

impl<'de> serde::de::Visitor<'de> for StopAtRow {
    type Value = Vec<u64>;
    fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("rows with an operator stop arriving after row 256")
    }
    fn visit_seq<A: serde::de::SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
        let mut rows = Vec::new();
        while let Some(row) = seq.next_element::<u64>()? {
            rows.push(row);
            self.consumed.fetch_add(1, Ordering::SeqCst);
            if row == 256 {
                self.stop.store(true, Ordering::SeqCst);
            }
        }
        Ok(rows)
    }
}

#[test]
fn interrupted_direct_reused_and_packed_reads_return_no_partial_state_and_can_resume() -> TestResult
{
    let root = TempDir::new()?;
    let cold = TempDir::new()?;
    let policy = CheckpointLimits {
        frame_rows: 1024,
        frame_text_bytes: 65536,
        ..limits()
    };
    let mut rows: Vec<u64> = (0..12000).collect();
    let basis = write_checkpoint(root.path(), "state", &rows, policy)?;
    let index = CheckpointBasis::prepare(root.path(), &basis, policy, 2 << 20)?;
    rows[0] = 900_000;
    let direct = write_checkpoint(root.path(), "state", &rows, policy)?;
    let reused = write_checkpoint_with_basis(root.path(), "state", &rows, policy, &index)?;
    let packed = pack_checkpoint(root.path(), &direct, &basis, policy, 1 << 20, 2 << 20)?;
    fs::create_dir(cold.path().join("state"))?;
    for file in [&packed.physical, &basis] {
        fs::copy(root.path().join(&file.path), cold.path().join(&file.path))?;
    }
    assert!(!cold.path().join(&direct.path).exists());
    let original = fs::read(root.path().join(&direct.path))?;
    for (path, pointer) in [
        (root.path(), &direct),
        (root.path(), &reused),
        (cold.path(), &direct),
    ] {
        let stop = Arc::new(AtomicBool::new(false));
        let consumed = Arc::new(AtomicUsize::new(0));
        let signal = stop.clone();
        let control = CheckpointReadControl::new(move || {
            if signal.load(Ordering::SeqCst) {
                // Interrupted must not cause Read::read_exact to retry forever.
                Err(std::io::Error::new(
                    std::io::ErrorKind::Interrupted,
                    "fixture operator stop",
                ))
            } else {
                Ok(())
            }
        });
        let error = read_checkpoint_with_seed_controlled(
            path,
            pointer,
            policy,
            StopAtRow {
                stop,
                consumed: consumed.clone(),
            },
            &control,
        )
        .err()
        .ok_or("interrupted read unexpectedly returned decoded state")?;
        assert!(error.to_string().contains("fixture operator stop"));
        assert!(consumed.load(Ordering::SeqCst) > 0);
        assert!(
            consumed.load(Ordering::SeqCst) < rows.len(),
            "stop must interrupt decoding, not just the return"
        );
        let restored: Vec<u64> =
            read_checkpoint_controlled(path, pointer, policy, &CheckpointReadControl::default())?;
        assert_eq!(restored, rows);
    }
    assert_eq!(fs::read(root.path().join(&direct.path))?, original);
    assert!(
        !cold.path().join(&direct.path).exists(),
        "no expanded original was synthesized"
    );
    Ok(())
}

#[test]
fn basis_stop_refuses_partial_index_but_never_inhibits_later_final_publication() -> TestResult {
    let root = TempDir::new()?;
    let policy = CheckpointLimits {
        frame_rows: 1024,
        frame_text_bytes: 65536,
        ..limits()
    };
    let rows: Vec<u64> = (0..12000).collect();
    let original = write_checkpoint(root.path(), "state", &rows, policy)?;
    let stop = Arc::new(AtomicBool::new(false));
    let signal = stop.clone();
    let control = CheckpointReadControl::new(move || {
        if signal.load(Ordering::SeqCst) {
            Err(std::io::Error::other("fixture basis stop"))
        } else {
            Ok(())
        }
    });
    let basis =
        CheckpointBasis::prepare_controlled(root.path(), &original, policy, 2 << 20, &control)?;
    stop.store(true, Ordering::SeqCst);
    assert!(
        CheckpointBasis::prepare_controlled(root.path(), &original, policy, 2 << 20, &control)
            .is_err()
    );
    assert!(
        crypto_store::checkpoint::checkpoint_dependencies_controlled(
            root.path(),
            &original,
            policy,
            &control
        )
        .is_err()
    );
    let mut final_rows = rows;
    final_rows.push(12000);
    let final_file =
        write_checkpoint_with_basis(root.path(), "state", &final_rows, policy, &basis)?;
    assert_eq!(
        read_checkpoint::<Vec<u64>>(root.path(), &final_file, policy)?,
        final_rows
    );
    Ok(())
}
