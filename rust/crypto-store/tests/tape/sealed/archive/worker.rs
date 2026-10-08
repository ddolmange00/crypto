//! Original writer archive worker/cache/tier admission. Every path is a task-owned TempDir.
use super::*;
use crypto_store::tape::sealed::TapeArchiveAdmission;
use std::path::PathBuf;

#[test]
fn controlled_original_archive_open_preserves_sealed_prefix_on_every_read_refusal() -> TestResult {
    use crate::read_control::probe;
    use std::sync::atomic::Ordering;
    let fixture = ArchiveFixture::new(16 << 20, 0)?;
    let expected = fixture.writer.prefix()?;
    let next = fixture.writer.next_seq();
    let highwater = fixture.writer.reserved_ingest_end()?;
    let certificate = fixture.certificate.clone();
    fixture.writer.close()?;
    let original_paths: Vec<_> = crypto_store::tape::list_segments(&fixture.active)?
        .into_iter()
        .map(|(_, path)| path)
        .chain(std::iter::once(certificate.path(&fixture.sealed)?))
        .collect();
    let originals: Vec<_> = original_paths
        .into_iter()
        .map(|path| Ok((path.clone(), fs::read(path)?)))
        .collect::<Result<_, std::io::Error>>()?;
    let open_controlled = |control: &crypto_store::checkpoint::CheckpointReadControl| {
        TapeWriter::open_with_archive_admission_controlled(
            &fixture.active,
            &fixture.sealed,
            options(
                TapePolicy {
                    max_segment_bytes: 8192,
                    ..TapePolicy::default()
                },
                9 * GIB,
            ),
            fixture.limits.clone(),
            fixture.owner.clone(),
            TapeArchiveAdmission {
                tier_cap_bytes: 16 << 20,
                stores: vec!["h".into(), "other".into()],
            },
            control,
        )
    };
    let (control, calls) = probe(usize::MAX);
    let writer = open_controlled(&control)?;
    assert_eq!(writer.prefix()?, expected);
    assert_eq!(writer.next_seq(), next);
    assert_eq!(writer.reserved_ingest_end()?, highwater);
    writer.close()?;
    for at in 0..calls.load(Ordering::Relaxed) {
        assert!(
            open_controlled(&probe(at).0).is_err(),
            "archive probe {at} returned a writer"
        );
        for (path, bytes) in &originals {
            assert_eq!(fs::read(path)?, *bytes);
        }
    }
    let writer = open_controlled(&Default::default())?;
    assert_eq!(writer.prefix()?, expected);
    assert_eq!(writer.next_seq(), next);
    assert_eq!(writer.reserved_ingest_end()?, highwater);
    Ok(())
}

struct ArchiveFixture {
    _directory: TempDir,
    active: PathBuf,
    sealed: PathBuf,
    owner: TapeArchiveOwner,
    limits: SealedTapeLimits,
    writer: TapeWriter,
    certificate: crypto_store::tape::HourSeal,
}
impl ArchiveFixture {
    fn new(tier_cap: u64, other_bytes: usize) -> Result<Self, Box<dyn Error>> {
        Self::with_source_ending(tier_cap, other_bytes, true)
    }
    fn with_source_ending(
        tier_cap: u64,
        other_bytes: usize,
        terminated: bool,
    ) -> Result<Self, Box<dyn Error>> {
        let directory = TempDir::new()?;
        let active = directory.path().join("active");
        let sealed = directory.path().join("sealed");
        let archive = directory.path().join("archive");
        let limits = limits();
        let mut owner = owner(&archive, &limits);
        owner.store = "h".into();
        let foreign = archive.join("SOR_PERMANENT").join("other");
        fs::create_dir_all(&foreign)?;
        fs::write(
            foreign.join("original-other-store.bin"),
            vec![0; other_bytes],
        )?;
        let policy = TapePolicy {
            max_segment_bytes: 8192,
            ..TapePolicy::default()
        };
        let admission = TapeArchiveAdmission {
            tier_cap_bytes: tier_cap,
            stores: vec![owner.store.clone(), "other".into()],
        };
        let mut writer = TapeWriter::open_with_archive_admission(
            &active,
            &sealed,
            options(policy, 9 * GIB),
            limits.clone(),
            owner.clone(),
            admission.clone(),
        )?;
        let sequence = writer.allocate_ingest_sequence(0, Ts(H12))?;
        writer.append(&[record(H12 + 1, sequence)?])?;
        if terminated {
            writer.close()?;
        } else {
            drop(writer);
        }
        let mut writer = TapeWriter::open_with_archive_admission(
            &active,
            &sealed,
            options(policy, 9 * GIB),
            limits.clone(),
            owner.clone(),
            admission,
        )?;
        let certificate = seal(&mut writer, &sealed, H12, &limits)?;
        Ok(Self {
            _directory: directory,
            active,
            sealed,
            owner,
            limits,
            writer,
            certificate,
        })
    }
    fn plan(&mut self) -> Result<crypto_store::tape::TapeSealJob, Box<dyn Error>> {
        with_budget(9 * GIB, |budget| -> Result<_, Box<dyn Error>> {
            self.writer
                .plan_next_verified_archive("fixture-h", budget, Ts(H13 + TAPE_SEAL_GRACE.0))?
                .ok_or_else(|| "no cached original archive candidate".into())
        })
    }
}

#[test]
fn crash_boundary_source_seals_archives_and_reopens_without_rewriting_original() -> TestResult {
    let mut fixture = ArchiveFixture::with_source_ending(16 << 20, 0, false)?;
    let originals = crypto_store::tape::list_segments(&fixture.active)?
        .into_iter()
        .map(|(_, path)| Ok((path.clone(), fs::read(path)?)))
        .collect::<Result<Vec<_>, std::io::Error>>()?;
    let expected = read_archive(
        &fixture.active,
        &fixture.sealed,
        &fixture.limits,
        &fixture.owner,
    )?;
    let prefix = fixture.writer.prefix()?;
    let completion = with_budget(9 * GIB, |budget| -> Result<_, Box<dyn Error>> {
        Ok(fixture.plan()?.execute(budget, &UninterruptedTapeSeal))
    })?;
    let receipt = fixture.writer.complete_verified_archive(completion)?;
    assert!(receipt.copy_path.is_file());
    assert_eq!(fixture.writer.prefix()?, prefix);
    for (path, bytes) in originals {
        assert_eq!(fs::read(path)?, bytes);
    }
    fixture.writer.close()?;
    retain_sources(
        &fixture.active,
        &[fixture.certificate.path(&fixture.sealed)?],
        &fixture._directory.path().join("fixture-retained-originals"),
    )?;
    assert_eq!(
        read_archive(
            &fixture.active,
            &fixture.sealed,
            &fixture.limits,
            &fixture.owner
        )?,
        expected
    );
    Ok(())
}

#[test]
fn cached_archive_plan_and_completion_do_no_catalog_io_and_keep_native_cold_origin() -> TestResult {
    let mut fixture = ArchiveFixture::new(16 << 20, 0)?;
    let prefix = fixture.writer.prefix()?;
    let next = fixture.writer.next_seq();
    let highwater = fixture.writer.reserved_ingest_end()?;
    let rows = read_archive(
        &fixture.active,
        &fixture.sealed,
        &fixture.limits,
        &fixture.owner,
    )?;
    let catalog = fixture.sealed.join(TAPE_CATALOG_FILE);
    let retained_catalog = fixture
        ._directory
        .path()
        .join("fixture-retained-catalog.json");
    fs::rename(&catalog, &retained_catalog)?;
    let job = fixture.plan()?;
    assert!(
        !catalog.exists(),
        "P0 planning must not reopen or rebuild the catalog"
    );
    drop(job);
    fixture.writer.reap_failed_hour_seal()?;
    fs::rename(&retained_catalog, &catalog)?;
    let job = fixture.plan()?;
    let completion = with_budget(9 * GIB, |budget| -> Result<_, Box<dyn Error>> {
        Ok(job.execute(budget, &UninterruptedTapeSeal))
    })?;
    assert!(completion.is_archive());
    assert_eq!(
        completion
            .certificate()
            .map_err(|error| error.to_string())?,
        &fixture.certificate
    );
    let io = completion.io()?.ok_or("archive I/O accounting")?;
    let source_bytes: u64 = fixture.certificate.sources.iter().map(|s| s.bytes).sum();
    assert!(io.source_read_bytes >= source_bytes);
    assert!(io.source_read_bytes <= io.source_read_limit);
    assert!(io.parquet_write_bytes > 0 && io.parquet_write_bytes <= io.parquet_write_limit);
    assert!(
        io.parquet_sha_read_bytes > 0 && io.parquet_sha_read_bytes <= io.parquet_sha_read_limit
    );
    assert_eq!(io.parquet_decoder_passes, 3);
    fs::rename(&catalog, &retained_catalog)?;
    let receipt = fixture.writer.complete_verified_archive(completion)?;
    assert!(receipt.copy_path.is_file());
    assert!(
        !catalog.exists(),
        "completion consumes opaque proof without catalog I/O"
    );
    fs::rename(&retained_catalog, &catalog)?;
    assert_eq!(
        (fixture.writer.prefix()?, fixture.writer.next_seq()),
        (prefix, next)
    );
    assert_eq!(fixture.writer.reserved_ingest_end()?, highwater);
    with_budget(9 * GIB, |budget| -> TestResult {
        assert!(
            fixture
                .writer
                .plan_next_verified_archive("fixture-h", budget, Ts(H13 + TAPE_SEAL_GRACE.0))?
                .is_none()
        );
        Ok(())
    })?;
    fixture.writer.close()?;
    retain_sources(
        &fixture.active,
        &[fixture.certificate.path(&fixture.sealed)?],
        &fixture._directory.path().join("fixture-retained-originals"),
    )?;
    assert_eq!(
        read_archive(
            &fixture.active,
            &fixture.sealed,
            &fixture.limits,
            &fixture.owner
        )?,
        rows
    );
    let cold = TapeWriter::open_with_archive_admission(
        &fixture.active,
        &fixture.sealed,
        options(
            TapePolicy {
                max_segment_bytes: 8192,
                ..TapePolicy::default()
            },
            9 * GIB,
        ),
        fixture.limits,
        fixture.owner.clone(),
        TapeArchiveAdmission {
            tier_cap_bytes: 16 << 20,
            stores: vec![fixture.owner.store, "other".into()],
        },
    )?;
    assert_eq!(
        (cold.prefix()?, cold.next_seq(), cold.reserved_ingest_end()?),
        (prefix, next, highwater)
    );
    Ok(())
}

#[test]
fn declared_tier_and_original_z2_are_independent_and_cached_peak_refuses_without_mutation()
-> TestResult {
    let limits = limits();
    let peak = limits.max_parquet_bytes_per_hour + 3 * limits.max_catalog_bytes;
    let other = 48 << 10;
    let mut fixture = ArchiveFixture::new(peak + other - 1, other as usize)?;
    let prefix = fixture.writer.prefix()?;
    let next = fixture.writer.next_seq();
    assert!(
        matches!(fixture.plan(), Err(error) if error.downcast_ref::<TapeError>()
        .is_some_and(|e| matches!(e, TapeError::ZoneFull { zone, .. } if zone == "archive-tier")))
    );
    assert!(fixture.writer.hour_seal_status()?.is_none());
    assert_eq!(
        (fixture.writer.prefix()?, fixture.writer.next_seq()),
        (prefix, next)
    );
    fixture.writer.append(&records(H13, 1, 1)?)?;
    assert!(
        !crypto_store::retention::manifest_path(&fixture.owner.root, &fixture.owner.store).exists()
    );
    Ok(())
}

#[test]
fn worker_rechecks_actual_other_store_bytes_under_shared_archive_lock_before_copy() -> TestResult {
    let limits = limits();
    let peak = limits.max_parquet_bytes_per_hour + 3 * limits.max_catalog_bytes;
    let mut fixture = ArchiveFixture::new(peak + 4096, 64)?;
    let prefix = fixture.writer.prefix()?;
    let next = fixture.writer.next_seq();
    let catalog = fs::read(fixture.sealed.join(TAPE_CATALOG_FILE))?;
    // An explicit other declared owner grew after cold census. No operational file is used.
    let other = fixture
        .owner
        .root
        .join("SOR_PERMANENT/other/original-other-store.bin");
    fs::write(other, vec![0; 8192])?;
    let job = fixture.plan()?;
    let completion = with_budget(9 * GIB, |budget| -> Result<_, Box<dyn Error>> {
        Ok(job.execute(budget, &UninterruptedTapeSeal))
    })?;
    assert!(completion.is_archive());
    assert!(completion.certificate().is_err());
    assert!(
        fixture
            .writer
            .complete_verified_archive(completion)
            .is_err()
    );
    assert_eq!(fs::read(fixture.sealed.join(TAPE_CATALOG_FILE))?, catalog);
    assert_eq!(
        (fixture.writer.prefix()?, fixture.writer.next_seq()),
        (prefix, next)
    );
    assert!(
        !crypto_store::retention::manifest_path(&fixture.owner.root, &fixture.owner.store).exists()
    );
    assert!(
        crypto_store::tape::list_segments(&fixture.active)?
            .iter()
            .all(|(_, p)| p.is_file())
    );
    // Failed peak reservation is released using actual bytes, rather than leaked or counted zero.
    fixture.writer.append(&records(H13, 1, 1)?)?;
    Ok(())
}

#[test]
fn native_published_archive_generic_maintenance_refuses_unapproved_tape_retirement_only()
-> TestResult {
    use arrow::array::{ArrayRef, Int64Array};
    use arrow::datatypes::{DataType, Field, Schema};
    use arrow::ipc::writer::StreamWriter;
    use arrow::record_batch::RecordBatch;
    use crypto_store::retention::{JobState, execute_archive_maintenance, publish_verified_copy};
    use std::sync::Arc;

    let mut fixture = ArchiveFixture::new(16 << 20, 0)?;
    let job = fixture.plan()?;
    let completion = with_budget(9 * GIB, |budget| -> Result<_, Box<dyn Error>> {
        Ok(job.execute(budget, &UninterruptedTapeSeal))
    })?;
    fixture.writer.complete_verified_archive(completion)?;
    let prefix = fixture.writer.prefix()?;
    let next = fixture.writer.next_seq();
    let highwater = fixture.writer.reserved_ingest_end()?;
    let originals = crypto_store::tape::list_segments(&fixture.active)?
        .into_iter()
        .map(|(_, p)| Ok((p.clone(), fs::read(p)?)))
        .collect::<io::Result<Vec<_>>>()?;
    let manifest_path = crypto_store::retention::manifest_path(&fixture.owner.root, "h");
    let native_manifest = fs::read(&manifest_path)?;
    let publication_at = (H13 + TAPE_SEAL_GRACE.0).div_euclid(1000);

    // A separate ordinary owner is deliberately not a Tape schema or h source namespace.
    let ordinary = fixture._directory.path().join("ordinary-original.arrows");
    let schema = Arc::new(Schema::new(vec![Field::new(
        "value",
        DataType::Int64,
        false,
    )]));
    let columns: Vec<ArrayRef> = vec![Arc::new(Int64Array::from(vec![1, 2, 3]))];
    let batch = RecordBatch::try_new(schema.clone(), columns)?;
    let mut source = StreamWriter::try_new(File::create(&ordinary)?, &schema)?;
    source.write(&batch)?;
    source.finish()?;
    drop(source);
    let request = ArchiveRequest {
        archive_root: fixture.owner.root.clone(),
        store: "ordinary".into(),
        partition: "year=2026/month=09".into(),
        class: RetentionClass::RawRolling,
        source_role: SourceRole::Original,
        policy_id: "fixture-ordinary".into(),
        schema_version: "fixture.ordinary.v1".into(),
        sources: vec![ordinary.clone()],
        source_removal_grace_ms: crypto_store::retention::DEFAULT_SOURCE_REMOVAL_GRACE_MS,
        preflight: Preflight {
            min_free: ByteSize(10),
            write_multiplier: DecimalMilli(1500),
        },
    };
    publish_verified_copy(
        &request,
        &fixture.owner.bounds,
        &Free(100 * GIB),
        publication_at,
    )?;
    let outcome = execute_archive_maintenance(
        &fixture.owner.root,
        &["h", "ordinary"],
        &|_| Ok(()),
        crypto_store::retention::DEFAULT_SOURCE_REMOVAL_GRACE_MS,
        publication_at + crypto_store::retention::DEFAULT_SOURCE_REMOVAL_GRACE_MS + 1,
    )?;
    assert_eq!(outcome.refused.len(), 1);
    assert_eq!(outcome.refused[0].job.store, "h");
    assert!(
        outcome.refused[0]
            .reason
            .contains("NATIVE_TAPE_RETIREMENT_PROOF_REQUIRED")
    );
    assert_eq!(outcome.applied.len(), 1);
    assert_eq!(outcome.applied[0].job.store, "ordinary");
    assert!(
        !ordinary.exists(),
        "ordinary AfterGrace cleanup remains enabled only in this fixture"
    );
    assert_eq!(fs::read(manifest_path)?, native_manifest);
    assert!(
        load_manifest_bounded(&fixture.owner.root, "h", &fixture.owner.bounds)?
            .jobs
            .iter()
            .all(|job| job.state == JobState::Verified)
    );
    for (path, original) in originals {
        assert_eq!(fs::read(path)?, original);
    }
    assert_eq!(
        (
            fixture.writer.prefix()?,
            fixture.writer.next_seq(),
            fixture.writer.reserved_ingest_end()?
        ),
        (prefix, next, highwater)
    );
    fixture.writer.with_locked_reader(|reader| -> TestResult {
        let actual: Vec<_> = reader.records().collect::<Result<_, _>>()?;
        assert_eq!(physical_prefix(&actual)?, prefix);
        Ok(())
    })??;
    Ok(())
}
