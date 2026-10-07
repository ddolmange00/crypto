//! Archive work uses the exact existing P3 supervisor/token/drain. No transport or live store.
use super::*;
use crypto_store::retention::ArchiveBounds;
use crypto_store::tape::sealed::{TapeArchiveAdmission, TapeArchiveOwner};
use std::fs;

struct ArchiveFixture {
    fixture: Fixture,
    owner: TapeArchiveOwner,
}
impl ArchiveFixture {
    fn new() -> Result<Self, Box<dyn Error>> {
        let fixture = Fixture::new()?;
        let Fixture {
            _directory,
            active,
            sealed,
            limits,
            writer,
        } = fixture;
        writer.close()?;
        let owner = TapeArchiveOwner {
            root: _directory.path().join("archive"),
            store: "h".into(),
            bounds: ArchiveBounds {
                max_manifest_bytes: limits.max_catalog_bytes,
                max_jobs: limits.max_catalog_hours,
                max_sources: limits.max_sources_per_hour,
                max_source_bytes: limits.max_source_bytes_per_hour,
                max_rows: limits.max_rows_per_hour,
                max_copy_bytes: limits.max_parquet_bytes_per_hour,
                read_batch_rows: limits.read_batch_rows,
            },
        };
        let mut writer = TapeWriter::open_with_archive_admission(
            &active,
            &sealed,
            options(),
            limits.clone(),
            owner.clone(),
            TapeArchiveAdmission {
                tier_cap_bytes: 16 * GIB,
                stores: vec!["h".into()],
            },
        )?;
        let budget = owned_budget();
        let borrowed = TapeSealBudget {
            zone: &budget.zone,
            preflight: &budget.preflight,
            free_space: budget.free_space.as_ref(),
        };
        let job = writer
            .plan_next_closed_part_seal(&sealed, Ts(H13 + TAPE_SEAL_GRACE.0), &limits, &borrowed)?
            .ok_or("original closed part")?;
        writer.complete_part_seal(job.execute(&borrowed, &UninterruptedTapeSeal))?;
        Ok(Self {
            fixture: Fixture {
                _directory,
                active,
                sealed,
                limits,
                writer,
            },
            owner,
        })
    }
    fn plan(&mut self) -> Result<TapeSealJob, Box<dyn Error>> {
        let budget = owned_budget();
        let borrowed = TapeSealBudget {
            zone: &budget.zone,
            preflight: &budget.preflight,
            free_space: budget.free_space.as_ref(),
        };
        self.fixture
            .writer
            .plan_next_verified_archive(
                "storage-policy-fixture/h",
                &borrowed,
                Ts(H13 + TAPE_SEAL_GRACE.0),
            )?
            .ok_or_else(|| "no original cached archive job".into())
    }
}
#[tokio::test]
async fn original_archive_worker_append_then_canceled_drain_preserves_seq_prefix_and_exclusive_owner()
-> TestResult {
    let mut archive = ArchiveFixture::new()?;
    let (watermark, watermark_rx) = watch::channel(Watermark::W0);
    let (stop, stop_rx) = watch::channel(false);
    let pressure = P0Pressure::default();
    let mut supervisor = SealSupervisor::new(watermark_rx, stop_rx, pressure.clone());
    let (gate, resume) = CopyGate::new();
    supervisor.dispatch(archive.plan()?, owned_budget(), gate.clone())?;
    gate.wait().await?;
    assert!(matches!(
        TapeWriter::open(&archive.fixture.active, options()),
        Err(TapeError::WriterBusy { .. })
    ));
    let step = pressure.enter_step();
    archive.fixture.writer.allocate_ingest_sequence(
        2 * TapePolicy::default().ingest_sequence_block_size,
        Ts(H13 + 10_000),
    )?;
    drop(step);
    let prefix = archive.fixture.writer.prefix()?;
    let next = archive.fixture.writer.next_seq();
    let highwater = archive.fixture.writer.reserved_ingest_end()?;
    let mut draining = Box::pin(supervisor.drain());
    assert!(std::future::poll_fn(|cx| Poll::Ready(draining.as_mut().poll(cx).is_pending())).await);
    drop(draining);
    assert!(supervisor.status().in_flight);
    resume.send(())?;
    match supervisor.drain().await.ok_or("archive terminal worker")? {
        SealWorkerEvent::Completion(completion) => {
            assert!(completion.is_archive());
            let io = completion.io()?.ok_or("archive worker I/O")?;
            assert!(io.source_read_bytes > 0 && io.source_read_bytes <= io.source_read_limit);
            assert!(io.parquet_write_bytes > 0 && io.parquet_write_bytes <= io.parquet_write_limit);
            let receipt = archive
                .fixture
                .writer
                .complete_verified_archive(*completion)?;
            assert!(receipt.copy_path.is_file());
        }
        SealWorkerEvent::Terminated(reason) => {
            return Err(format!("archive worker lost: {reason:?}").into());
        }
    }
    assert_eq!(
        (
            archive.fixture.writer.prefix()?,
            archive.fixture.writer.next_seq(),
            archive.fixture.writer.reserved_ingest_end()?
        ),
        (prefix, next, highwater)
    );
    assert!(!supervisor.status().in_flight);
    assert_eq!(
        supervisor.status().last_outcome,
        Some(SealWorkerOutcome::Published)
    );
    assert!(supervisor.drain().await.is_none());
    archive.fixture.writer.close()?;
    let cold = TapeWriter::open_with_archive_admission(
        &archive.fixture.active,
        &archive.fixture.sealed,
        options(),
        archive.fixture.limits,
        archive.owner,
        TapeArchiveAdmission {
            tier_cap_bytes: 16 * GIB,
            stores: vec!["h".into()],
        },
    )?;
    assert_eq!(
        (cold.prefix()?, cold.next_seq(), cold.reserved_ingest_end()?),
        (prefix, next, highwater)
    );
    drop((watermark, stop));
    Ok(())
}

#[tokio::test]
async fn archive_w4_stop_and_cancel_leave_original_certificate_unpublished_to_archive_then_retry()
-> TestResult {
    for expected in [
        SealDebt::Watermark,
        SealDebt::StopRequested,
        SealDebt::Canceled,
    ] {
        let mut archive = ArchiveFixture::new()?;
        let prefix = archive.fixture.writer.prefix()?;
        let next = archive.fixture.writer.next_seq();
        let catalog = fs::read(archive.fixture.sealed.join(TAPE_CATALOG_FILE))?;
        let original_paths = crypto_store::tape::list_segments(&archive.fixture.active)?;
        let (watermark, watermark_rx) = watch::channel(Watermark::W0);
        let (stop, stop_rx) = watch::channel(false);
        let mut supervisor = SealSupervisor::new(watermark_rx, stop_rx, P0Pressure::default());
        let (gate, resume) = CopyGate::new();
        supervisor.dispatch(archive.plan()?, owned_budget(), gate.clone())?;
        gate.wait().await?;
        match expected {
            SealDebt::Watermark => {
                watermark.send_replace(Watermark::W4);
            }
            SealDebt::StopRequested => {
                stop.send_replace(true);
            }
            _ => {
                assert!(supervisor.cancel());
            }
        }
        resume.send(())?;
        match supervisor.drain().await.ok_or("archive refused worker")? {
            SealWorkerEvent::Completion(completion) => {
                assert!(completion.is_archive());
                assert!(completion.certificate().is_err());
                assert!(
                    archive
                        .fixture
                        .writer
                        .complete_verified_archive(*completion)
                        .is_err()
                );
            }
            SealWorkerEvent::Terminated(reason) => {
                return Err(format!("archive refusal lost: {reason:?}").into());
            }
        }
        assert_eq!(
            supervisor.status().last_outcome,
            Some(SealWorkerOutcome::Failed(expected))
        );
        assert_eq!(
            fs::read(archive.fixture.sealed.join(TAPE_CATALOG_FILE))?,
            catalog
        );
        assert_eq!(
            (
                archive.fixture.writer.prefix()?,
                archive.fixture.writer.next_seq()
            ),
            (prefix, next)
        );
        assert!(original_paths.iter().all(|(_, p)| p.is_file()));
        assert!(!supervisor.status().in_flight);
        watermark.send_replace(Watermark::W0);
        stop.send_replace(false);
        assert!(supervisor.can_dispatch());
        supervisor.dispatch(
            archive.plan()?,
            owned_budget(),
            Arc::new(UninterruptedTapeSeal),
        )?;
        match supervisor.drain().await.ok_or("archive retry")? {
            SealWorkerEvent::Completion(completion) => {
                archive
                    .fixture
                    .writer
                    .complete_verified_archive(*completion)?;
            }
            SealWorkerEvent::Terminated(reason) => {
                return Err(format!("archive retry lost: {reason:?}").into());
            }
        }
        assert_eq!(
            (
                archive.fixture.writer.prefix()?,
                archive.fixture.writer.next_seq()
            ),
            (prefix, next)
        );
        assert!(original_paths.iter().all(|(_, p)| p.is_file()));
    }
    Ok(())
}

#[tokio::test]
async fn panicked_archive_worker_reaps_only_terminal_owner_and_requires_checked_cold_accounting()
-> TestResult {
    let mut archive = ArchiveFixture::new()?;
    let original = (
        archive.fixture.writer.prefix()?,
        archive.fixture.writer.next_seq(),
        archive.fixture.writer.reserved_ingest_end()?,
    );
    let catalog = fs::read(archive.fixture.sealed.join(TAPE_CATALOG_FILE))?;
    let (watermark, watermark_rx) = watch::channel(Watermark::W0);
    let (stop, stop_rx) = watch::channel(false);
    let mut supervisor = SealSupervisor::new(watermark_rx, stop_rx, P0Pressure::default());
    supervisor.dispatch(archive.plan()?, owned_budget(), Arc::new(PanicCopy))?;
    assert!(matches!(
        supervisor.drain().await,
        Some(SealWorkerEvent::Terminated(SealDebt::WorkerPanicked))
    ));
    assert_eq!(
        archive
            .fixture
            .writer
            .hour_seal_status()?
            .ok_or("failed original token")?
            .phase,
        TapeSealPhase::Failed
    );
    archive.fixture.writer.reap_failed_hour_seal()?;
    assert!(
        archive.plan().is_err(),
        "panic leaves explicit unknown composed accounting"
    );
    assert_eq!(
        (
            archive.fixture.writer.prefix()?,
            archive.fixture.writer.next_seq(),
            archive.fixture.writer.reserved_ingest_end()?
        ),
        original
    );
    assert_eq!(
        fs::read(archive.fixture.sealed.join(TAPE_CATALOG_FILE))?,
        catalog
    );
    archive.fixture.writer.close()?;
    let cold = TapeWriter::open_with_archive_admission(
        &archive.fixture.active,
        &archive.fixture.sealed,
        options(),
        archive.fixture.limits,
        archive.owner,
        TapeArchiveAdmission {
            tier_cap_bytes: 16 * GIB,
            stores: vec!["h".into()],
        },
    )?;
    assert_eq!(
        (cold.prefix()?, cold.next_seq(), cold.reserved_ingest_end()?),
        original
    );
    drop((watermark, stop));
    Ok(())
}
