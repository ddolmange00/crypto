//! The real copy pauses at its bounded worker callback while native P0 appends continue.
use super::*;
use crypto_store::tape::{TapeSealControl, TapeSealPhase, TapeSealStage, UninterruptedTapeSeal};
use std::sync::{
    Mutex,
    atomic::{AtomicBool, Ordering},
    mpsc,
};

struct PausedCopy {
    first: AtomicBool,
    entered: mpsc::SyncSender<()>,
    resume: Mutex<mpsc::Receiver<()>>,
}

impl TapeSealControl for PausedCopy {
    fn checkpoint(&self, stage: TapeSealStage) -> Result<(), TapeError> {
        if stage == TapeSealStage::CopyBatch && !self.first.swap(true, Ordering::AcqRel) {
            self.entered
                .send(())
                .map_err(|e| TapeError::Policy(e.to_string()))?;
            self.resume
                .lock()
                .map_err(|_| TapeError::Policy("fixture gate poisoned".into()))?
                .recv_timeout(std::time::Duration::from_secs(30))
                .map_err(|e| TapeError::Policy(e.to_string()))?;
        }
        Ok(())
    }
}

pub(super) fn with_budget<T>(cap: u64, read: impl FnOnce(&TapeSealBudget<'_>) -> T) -> T {
    let zone = ZoneCap {
        zone: "Z2".into(),
        cap_bytes: cap,
    };
    let preflight = Preflight {
        min_free: ByteSize(10),
        write_multiplier: DecimalMilli(1500),
    };
    read(&TapeSealBudget {
        zone: &zone,
        preflight: &preflight,
        free_space: &Free(100 * GIB),
    })
}

fn fixture(
    active: &Path,
    sealed: &Path,
    bounds: &SealedTapeLimits,
    policy: TapePolicy,
    cap: u64,
) -> Result<TapeWriter, Box<dyn Error>> {
    let mut writer =
        TapeWriter::open_with_sealed(active, sealed, options(policy, cap), bounds.clone())?;
    assert_eq!(writer.allocate_ingest_sequence(0, Ts(H12))?, 0);
    writer.append(&records(H12, 1, 3)?)?;
    writer.append(&records(H13, 4, 1)?)?;
    Ok(writer)
}

fn plan(
    writer: &mut TapeWriter,
    sealed: &Path,
    bounds: &SealedTapeLimits,
    cap: u64,
) -> Result<crypto_store::tape::TapeSealJob, TapeError> {
    with_budget(cap, |budget| {
        writer
            .plan_next_closed_hour_seal(sealed, Ts(H13 + TAPE_SEAL_GRACE.0), bounds, budget)?
            .ok_or_else(|| TapeError::Policy("fixture has no closed native hour candidate".into()))
    })
}

#[test]
fn cached_hours_preserve_actual_gaps_r11_only_prefix_and_cold_candidates() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let policy = TapePolicy::default();
    let h14 = H13 + Dur::HOUR.0;
    let h16 = h14 + 2 * Dur::HOUR.0;
    let now = Ts(h16 + Dur::HOUR.0 + TAPE_SEAL_GRACE.0);
    let mut writer =
        TapeWriter::open_with_sealed(&active, &sealed, options(policy, 9 * GIB), bounds.clone())?;
    assert_eq!(writer.next_closed_unsealed_hour(now)?, None);
    assert_eq!(writer.allocate_ingest_sequence(0, Ts(H12))?, 0);
    // An allocation within the existing lease creates neither a record nor an hour.
    assert_eq!(writer.allocate_ingest_sequence(1, Ts(H13))?, 1);
    assert_eq!(writer.next_seq(), 2);
    assert_eq!(
        writer.next_closed_unsealed_hour(now)?,
        None,
        "elapsed grace cannot terminate the native open source"
    );
    assert_eq!(
        writer.allocate_ingest_sequence(policy.ingest_sequence_block_size, Ts(h14))?,
        policy.ingest_sequence_block_size
    );
    assert_eq!(
        writer.allocate_ingest_sequence(2 * policy.ingest_sequence_block_size, Ts(h16))?,
        2 * policy.ingest_sequence_block_size
    );
    let prefix = writer.prefix()?;
    let high_water = writer.reserved_ingest_end()?;
    assert_eq!(writer.next_seq(), 4, "three real R11 metadata records only");
    assert_eq!(
        writer.next_closed_unsealed_hour(Ts(H13 + TAPE_SEAL_GRACE.0 - 1))?,
        None
    );
    assert_eq!(
        writer.next_closed_unsealed_hour(now)?,
        Some(SegmentId::hour_of(Ts(H12)))
    );
    assert!(
        with_budget(9 * GIB, |budget| writer.plan_closed_hour_seal(
            &sealed,
            SegmentId::hour_of(Ts(h14)),
            now,
            &bounds,
            budget
        ))
        .is_err(),
        "a real intermediate hour cannot be skipped"
    );
    assert_eq!(
        writer.hour_seal_status()?,
        None,
        "refused choice reserves no job"
    );
    let first = with_budget(9 * GIB, |budget| {
        let job = writer
            .plan_next_closed_hour_seal(&sealed, now, &bounds, budget)?
            .ok_or_else(|| TapeError::Policy("first R11 hour candidate".into()))?;
        assert_eq!(
            writer.next_closed_unsealed_hour(now)?,
            None,
            "one in-flight token"
        );
        writer.complete_hour_seal(job.execute(budget, &UninterruptedTapeSeal))
    })?;
    assert_eq!((first.first_seq, first.last_seq, first.rows), (1, 1, 1));
    assert_eq!(
        writer.next_closed_unsealed_hour(now)?,
        Some(SegmentId::hour_of(Ts(h14))),
        "empty H13 is absent; actual H14 remains before H16"
    );
    assert_eq!(writer.prefix()?, prefix);
    writer.close()?;

    let intermediate = SegmentId::hour_of(Ts(h14)).path(&active)?;
    let retained = dir.path().join("retained-original-H14.arrows");
    let original = fs::read(&intermediate)?;
    fs::rename(&intermediate, &retained)?;
    let missing =
        TapeWriter::open_with_sealed(&active, &sealed, options(policy, 9 * GIB), bounds.clone());
    let refused_missing = missing.is_err();
    drop(missing);
    fs::rename(&retained, &intermediate)?;
    assert!(
        refused_missing,
        "a missing actual intermediate hour is a physical prefix hole"
    );
    assert_eq!(fs::read(&intermediate)?, original);

    let mut writer =
        TapeWriter::open_with_sealed(&active, &sealed, options(policy, 9 * GIB), bounds.clone())?;
    assert_eq!(
        writer.next_closed_unsealed_hour(now)?,
        Some(SegmentId::hour_of(Ts(h14))),
        "startup uses the authenticated unsealed suffix, excluding retained certified originals"
    );
    for (hour, sequence) in [(h14, 2), (h16, 3)] {
        let seal = with_budget(9 * GIB, |budget| {
            let job = writer
                .plan_next_closed_hour_seal(&sealed, now, &bounds, budget)?
                .ok_or_else(|| TapeError::Policy("remaining R11 hour candidate".into()))?;
            writer.complete_hour_seal(job.execute(budget, &UninterruptedTapeSeal))
        })?;
        assert_eq!(
            (seal.day, seal.hour),
            (
                SegmentId::hour_of(Ts(hour)).day,
                SegmentId::hour_of(Ts(hour)).hour
            )
        );
        assert_eq!(
            (seal.first_seq, seal.last_seq, seal.rows),
            (sequence, sequence, 1)
        );
        assert_eq!(writer.prefix()?, prefix);
        assert_eq!(writer.reserved_ingest_end()?, high_water);
    }
    assert_eq!(writer.next_closed_unsealed_hour(now)?, None);
    assert_eq!(
        physical_prefix(&composed(&active, &sealed, &bounds)?)?,
        prefix
    );
    Ok(())
}

#[test]
fn cached_torn_first_hour_refuses_dispatch_without_skipping_to_closed_successor() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let writer = fixture(&active, &sealed, &bounds, TapePolicy::default(), 9 * GIB)?;
    let prefix = writer.prefix()?;
    writer.close()?;
    let source = SegmentId::hour_of(Ts(H12)).path(&active)?;
    let original = fs::read(&source)?;
    // Leave a partial EOS message. A clean boundary without any EOS is recoverable, but
    // a partial message must still block later hours and preserve all original bytes.
    File::options()
        .write(true)
        .open(&source)?
        .set_len(original.len() as u64 - 7)?;
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    let now = Ts(H13 + Dur::HOUR.0 + TAPE_SEAL_GRACE.0);
    assert_eq!(writer.prefix()?, prefix);
    assert!(writer.next_closed_unsealed_hour(now).is_err());
    assert!(
        with_budget(9 * GIB, |budget| {
            writer.plan_next_closed_hour_seal(&sealed, now, &bounds, budget)
        })
        .is_err()
    );
    assert_eq!(writer.hour_seal_status()?, None);
    assert!(!sealed.join(TAPE_CATALOG_FILE).exists());
    assert_eq!(writer.prefix()?, prefix);
    assert_eq!(fs::read(&source)?, original[..original.len() - 7]);
    Ok(())
}

#[test]
fn paused_real_copy_allows_native_append_then_cold_prefix_and_r11_reopen() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let mut writer = fixture(&active, &sealed, &bounds, TapePolicy::default(), 9 * GIB)?;
    let dispatched = writer.prefix()?;
    let job = plan(&mut writer, &sealed, &bounds, 9 * GIB)?;
    assert!(
        plan(&mut writer, &sealed, &bounds, 9 * GIB).is_err(),
        "one explicit job only"
    );
    let (entered_tx, entered_rx) = mpsc::sync_channel(1);
    let (resume_tx, resume_rx) = mpsc::sync_channel(1);
    let worker = std::thread::spawn(move || {
        let control = PausedCopy {
            first: AtomicBool::new(false),
            entered: entered_tx,
            resume: Mutex::new(resume_rx),
        };
        with_budget(9 * GIB, |budget| job.execute(budget, &control))
    });
    entered_rx.recv_timeout(std::time::Duration::from_secs(30))?;
    let appended = writer.append(&records(H13 + 10_000, 5, 2)?);
    resume_tx.send(())?;
    let completed = worker.join().map_err(|_| "worker panicked")?;
    let receipt = appended?;
    assert_eq!(receipt.seqs, Some((6, 7)));
    assert_ne!(receipt.prefix, dispatched);
    assert_eq!(
        writer.hour_seal_status()?.ok_or("status")?.phase,
        TapeSealPhase::Published
    );
    let certificate = writer.complete_hour_seal(completed)?;
    assert_eq!(certificate.last_seq, 4, "R11 lease and original hour only");
    assert_eq!(
        writer.prefix()?,
        receipt.prefix,
        "seal never changes confirmed input identity"
    );
    let expected = composed(&active, &sealed, &bounds)?;
    assert_eq!(expected.len(), 7);
    assert_eq!(physical_prefix(&expected)?, receipt.prefix);
    writer.close()?;
    // Retain every original outside the active reader to exercise sealed-only cold consumption.
    for (id, path) in crypto_store::tape::list_segments(&active)? {
        if id.is_same_hour(&SegmentId::hour_of(Ts(H12))) {
            fs::rename(
                &path,
                dir.path().join(format!("retained-{}.arrows", id.seg)),
            )?;
        }
    }
    assert_eq!(composed(&active, &sealed, &bounds)?, expected);
    let mut cold = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds,
    )?;
    assert_eq!(cold.prefix()?, receipt.prefix);
    assert_eq!(cold.next_seq(), 8);
    assert_eq!(
        cold.allocate_ingest_sequence(1, Ts(H13 + 20_000))?,
        TapePolicy::default().ingest_sequence_block_size,
        "same physical R11 burn on cold reopen"
    );
    Ok(())
}

#[test]
fn canceled_or_changed_original_copy_preserves_checkpoint_and_never_publishes() -> TestResult {
    for mutate in [false, true] {
        let dir = TempDir::new()?;
        let active = dir.path().join("active");
        let sealed = dir.path().join("sealed");
        let bounds = limits();
        let mut writer = fixture(&active, &sealed, &bounds, TapePolicy::default(), 9 * GIB)?;
        let checkpoint = (writer.prefix()?, writer.next_seq());
        let original = crypto_store::tape::list_segments(&active)?[0].1.clone();
        let before = fs::read(&original)?;
        let job = plan(&mut writer, &sealed, &bounds, 9 * GIB)?;
        let (entered_tx, entered_rx) = mpsc::sync_channel(1);
        let (resume_tx, resume_rx) = mpsc::sync_channel(1);
        let worker = std::thread::spawn(move || {
            let control = PausedCopy {
                first: AtomicBool::new(false),
                entered: entered_tx,
                resume: Mutex::new(resume_rx),
            };
            with_budget(9 * GIB, |budget| job.execute(budget, &control))
        });
        entered_rx.recv_timeout(std::time::Duration::from_secs(30))?;
        if mutate {
            fs::OpenOptions::new()
                .append(true)
                .open(&original)?
                .write_all(b"mutation")?;
        } else {
            writer.cancel_hour_seal()?;
        }
        resume_tx.send(())?;
        let completed = worker.join().map_err(|_| "worker panicked")?;
        assert!(completed.certificate().is_err());
        assert_eq!(
            writer.hour_seal_status()?.ok_or("status")?.phase,
            TapeSealPhase::Failed,
            "unpublished debt remains visible until owner drains the outcome"
        );
        assert!(writer.complete_hour_seal(completed).is_err());
        assert_eq!((writer.prefix()?, writer.next_seq()), checkpoint);
        assert!(!sealed.join(TAPE_CATALOG_FILE).exists());
        assert!(original.exists());
        if !mutate {
            assert_eq!(fs::read(&original)?, before);
        }
    }
    Ok(())
}

struct RefuseCopy;
impl TapeSealControl for RefuseCopy {
    fn checkpoint(&self, stage: TapeSealStage) -> Result<(), TapeError> {
        if stage == TapeSealStage::CopyBatch {
            Err(TapeError::Policy(
                "fixture actual P0-pressure/W4 refusal".into(),
            ))
        } else {
            Ok(())
        }
    }
}

#[test]
fn worker_failure_and_abandoned_job_keep_originals_and_allow_explicit_reap() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let mut bounds = limits();
    let mut writer = fixture(&active, &sealed, &bounds, TapePolicy::default(), 9 * GIB)?;
    let checkpoint = (writer.prefix()?, writer.next_seq());
    let job = plan(&mut writer, &sealed, &bounds, 9 * GIB)?;
    drop(job);
    assert_eq!(
        writer.hour_seal_status()?.ok_or("status")?.phase,
        TapeSealPhase::Failed
    );
    writer.reap_failed_hour_seal()?;
    assert_eq!(
        writer.next_closed_unsealed_hour(Ts(H13 + TAPE_SEAL_GRACE.0))?,
        Some(SegmentId::hour_of(Ts(H12))),
        "abandoned job keeps the same candidate"
    );
    let job = plan(&mut writer, &sealed, &bounds, 9 * GIB)?;
    let failed = with_budget(9 * GIB, |budget| job.execute(budget, &RefuseCopy));
    assert!(writer.complete_hour_seal(failed).is_err());
    assert_eq!(
        writer.next_closed_unsealed_hour(Ts(H13 + TAPE_SEAL_GRACE.0))?,
        Some(SegmentId::hour_of(Ts(H12))),
        "worker refusal cannot advance the hour"
    );
    bounds.max_parquet_bytes_per_hour = 1;
    let job = plan(&mut writer, &sealed, &bounds, 9 * GIB)?;
    let failed = with_budget(9 * GIB, |budget| {
        job.execute(budget, &UninterruptedTapeSeal)
    });
    assert!(writer.complete_hour_seal(failed).is_err());
    assert_eq!((writer.prefix()?, writer.next_seq()), checkpoint);
    assert!(!sealed.join(TAPE_CATALOG_FILE).exists());
    assert_eq!(crypto_store::tape::list_segments(&active)?.len(), 2);
    bounds.max_parquet_bytes_per_hour = limits().max_parquet_bytes_per_hour;
    let retry = plan(&mut writer, &sealed, &bounds, 9 * GIB)?;
    let completed = with_budget(9 * GIB, |budget| {
        retry.execute(budget, &UninterruptedTapeSeal)
    });
    assert_eq!(writer.complete_hour_seal(completed)?.last_seq, 4);
    assert_eq!((writer.prefix()?, writer.next_seq()), checkpoint);
    assert_eq!(
        writer.next_closed_unsealed_hour(Ts(H13 + TAPE_SEAL_GRACE.0))?,
        None,
        "successful retry removes only H12; H13 is still the open source"
    );
    Ok(())
}

#[test]
fn retired_writer_job_cannot_publish_and_reopened_writer_refuses_its_completion() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let mut writer = fixture(&active, &sealed, &bounds, TapePolicy::default(), 9 * GIB)?;
    let checkpoint = writer.prefix()?;
    let job = plan(&mut writer, &sealed, &bounds, 9 * GIB)?;
    drop(writer);
    assert!(
        matches!(
            TapeWriter::open_with_sealed(
                &active,
                &sealed,
                options(TapePolicy::default(), 9 * GIB),
                bounds.clone()
            ),
            Err(TapeError::WriterBusy { .. })
        ),
        "worker retains original lease until termination"
    );
    let stale = with_budget(9 * GIB, |budget| {
        job.execute(budget, &UninterruptedTapeSeal)
    });
    assert!(stale.certificate().is_err());
    let mut reopened = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    let own_job = plan(&mut reopened, &sealed, &bounds, 9 * GIB)?;
    assert!(reopened.complete_hour_seal(stale).is_err());
    assert_eq!(reopened.prefix()?, checkpoint);
    assert!(!sealed.join(TAPE_CATALOG_FILE).exists());
    drop(own_job);
    reopened.reap_failed_hour_seal()?;
    Ok(())
}

#[test]
fn z2_reserves_copy_catalog_and_active_segment_before_dispatch() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let policy = TapePolicy {
        max_segment_bytes: 4096,
        ..TapePolicy::default()
    };
    let writer = fixture(&active, &sealed, &bounds, policy, 9 * GIB)?;
    writer.close()?;
    let held = fixture_bytes(&active)? + fixture_bytes(&sealed)?;
    let copy_peak = bounds.max_parquet_bytes_per_hour + bounds.max_catalog_bytes;
    let cap = held + copy_peak + policy.max_segment_bytes - 1;
    let mut writer =
        TapeWriter::open_with_sealed(&active, &sealed, options(policy, cap), bounds.clone())?;
    let checkpoint = (writer.prefix()?, writer.next_seq());
    assert!(
        matches!(
            plan(&mut writer, &sealed, &bounds, cap),
            Err(TapeError::ZoneFull { .. })
        ),
        "held+copy fits, but must not consume the reserved concurrent P0 segment"
    );
    assert_eq!((writer.prefix()?, writer.next_seq()), checkpoint);
    assert!(!sealed.join(TAPE_CATALOG_FILE).exists());
    assert!(writer.hour_seal_status()?.is_none());
    Ok(())
}

#[test]
fn concurrent_active_tail_cannot_overcommit_seal_peak_and_worker_keeps_its_confirmed_prefix()
-> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let policy = TapePolicy {
        max_segment_bytes: 4096,
        ..TapePolicy::default()
    };
    let writer = fixture(&active, &sealed, &bounds, policy, 9 * GIB)?;
    writer.close()?;
    let cap = fixture_bytes(&active)?
        + fixture_bytes(&sealed)?
        + bounds.max_parquet_bytes_per_hour
        + bounds.max_catalog_bytes
        + policy.max_segment_bytes;
    let mut writer =
        TapeWriter::open_with_sealed(&active, &sealed, options(policy, cap), bounds.clone())?;
    let checkpoint = (writer.prefix()?, writer.next_seq());
    let job = plan(&mut writer, &sealed, &bounds, cap)?;
    let (entered_tx, entered_rx) = mpsc::sync_channel(1);
    let (resume_tx, resume_rx) = mpsc::sync_channel(1);
    let worker = std::thread::spawn(move || {
        let control = PausedCopy {
            first: AtomicBool::new(false),
            entered: entered_tx,
            resume: Mutex::new(resume_rx),
        };
        with_budget(cap, |budget| job.execute(budget, &control))
    });
    entered_rx.recv_timeout(std::time::Duration::from_secs(30))?;
    let mut large = record(H13 + 10_000, 5)?;
    large.payload = json!({"bounded_fixture": "x".repeat(8192)});
    let refused = writer.append(&[large]);
    resume_tx.send(())?;
    let completed = worker.join().map_err(|_| "worker panicked")?;
    assert!(
        refused.is_err(),
        "actual P0 writes cannot spend the reserved copy peak"
    );
    assert_eq!(
        writer.next_seq(),
        checkpoint.1,
        "failed append has no native receipt"
    );
    assert!(fixture_bytes(&active)? + fixture_bytes(&sealed)? <= cap);
    // A failed later append must not cancel a dispatched supervisor job's earlier valid prefix.
    let seal = writer.complete_hour_seal(completed)?;
    assert_eq!(seal.last_seq, 4);
    drop(writer);
    let cold = TapeWriter::open_with_sealed(&active, &sealed, options(policy, cap), bounds)?;
    assert_eq!(cold.prefix()?, checkpoint.0);
    assert_eq!(cold.next_seq(), checkpoint.1);
    Ok(())
}

#[test]
fn completed_result_cannot_be_adopted_by_a_different_reopened_writer() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let mut original = fixture(&active, &sealed, &bounds, TapePolicy::default(), 9 * GIB)?;
    let checkpoint = original.prefix()?;
    let job = plan(&mut original, &sealed, &bounds, 9 * GIB)?;
    let completed = with_budget(9 * GIB, |budget| {
        job.execute(budget, &UninterruptedTapeSeal)
    });
    assert!(completed.certificate().is_ok());
    let certificate_bytes = fs::read(sealed.join(TAPE_CATALOG_FILE))?;
    drop(original);
    let mut reopened = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds,
    )?;
    assert!(reopened.complete_hour_seal(completed).is_err());
    assert_eq!(fs::read(sealed.join(TAPE_CATALOG_FILE))?, certificate_bytes);
    assert_eq!(reopened.prefix()?, checkpoint);
    Ok(())
}
