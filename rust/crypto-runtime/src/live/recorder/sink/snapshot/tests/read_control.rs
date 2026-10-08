use super::*;
use crypto_store::checkpoint::CheckpointReadControl;
use crypto_store::lake::{LakeReadGuard, PublicationBudget, PublicationRequest};
use std::sync::{
    Arc,
    atomic::{AtomicUsize, Ordering},
};

struct Allow;
impl LakeReadGuard for Allow {
    fn validate_read(&self, _: Symbol, _: i64, _: i64) -> Result<(), String> {
        Ok(())
    }
}

fn probe(stop: usize) -> (CheckpointReadControl, Arc<AtomicUsize>) {
    let count = Arc::new(AtomicUsize::new(0));
    let calls = count.clone();
    (
        CheckpointReadControl::new(move || {
            if calls.fetch_add(1, Ordering::Relaxed) == stop {
                Err(std::io::Error::other("cancel buffer adoption"))
            } else {
                Ok(())
            }
        }),
        count,
    )
}

#[test]
fn interrupted_prefix_authentication_and_nine_buffer_adoption_are_atomic() -> TestResult {
    let dir = tempfile::tempdir()?;
    let lake = dir.path().join("uncreated-lake");
    std::fs::create_dir(&lake)?;
    let mut original = sink(dir.path())?;
    fill(&mut original)?;
    let captured_at = Ts(OPEN + 121 * Dur::SECOND.0);
    let saved = original.capture_snapshot_checked(captured_at, limits())?;
    // Advance real physical Tape after the saved checkpoint. This forces old-prefix replay,
    // not the equality fast path, while adding no market or economic effect.
    let next_lease = original
        .tape_writer()
        .reserved_ingest_end()?
        .ok_or("ingest lease absent")?;
    original.allocate_ingest_sequence(next_lease, Ts(captured_at.0 + 1))?;
    assert!(original.tape_writer().next_seq() > saved.next_tape_seq);
    drop(original);
    let at = Ts(OPEN + 150 * Dur::SECOND.0);
    let history = PublicationHistory::load(
        &PublicationRequest {
            lake_root: &lake,
            window: StagingWindow {
                t0_us: OPEN,
                t1_us: OPEN + 2 * Dur::MINUTE.0,
            },
            cutoff_us: at.0,
            budget: PublicationBudget {
                max_rows: 100,
                max_files: 100,
                max_jobs: 100,
                max_bytes: 64 << 20,
            },
        },
        &Allow,
    )?;
    let mut candidate = sink(dir.path())?;
    let before = candidate.capture_snapshot_checked(at, limits())?;
    let files: Vec<_> = crypto_store::tape::list_segments(&dir.path().join("tape"))?
        .into_iter()
        .map(|(_, path)| Ok((path.clone(), std::fs::read(path)?)))
        .collect::<Result<_, std::io::Error>>()?;
    let prepared = saved.clone().validate_checked(captured_at, limits())?;
    let (control, calls) = probe(usize::MAX);
    drop(candidate.prepare_checkpoint_buffers_controlled(
        prepared.clone(),
        &history,
        at,
        &control,
    )?);
    assert_eq!(candidate.capture_snapshot_checked(at, limits())?, before);
    for stop in 0..calls.load(Ordering::Relaxed) {
        assert!(
            candidate
                .prepare_checkpoint_buffers_controlled(
                    prepared.clone(),
                    &history,
                    at,
                    &probe(stop).0
                )
                .is_err(),
            "partial buffer adoption escaped at {stop}"
        );
        assert_eq!(candidate.capture_snapshot_checked(at, limits())?, before);
        for (path, bytes) in &files {
            assert_eq!(std::fs::read(path)?, *bytes);
        }
        assert!(!lake.join("_staging").exists());
    }
    let adoption = candidate.prepare_checkpoint_buffers_controlled(
        prepared,
        &history,
        at,
        &Default::default(),
    )?;
    candidate.apply_checkpoint_buffers(adoption);
    let mut expected = saved;
    expected.captured_at = at;
    expected.next_tape_seq = before.next_tape_seq;
    expected.tape_prefix = before.tape_prefix;
    assert_eq!(candidate.capture_snapshot_checked(at, limits())?, expected);
    Ok(())
}
