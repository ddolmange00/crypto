//! Certified copies preserve the real physical prefix, reservation high-water and cold suffix.
#[path = "sealed/archive.rs"]
mod archive;
#[path = "sealed/async_seal.rs"]
mod async_seal;
#[path = "sealed/parts.rs"]
mod parts;
use super::*;
use crypto_domain::num::Dur;
use crypto_store::retention::{ByteSize, DecimalMilli, FreeSpaceProbe, Preflight};
use crypto_store::tape::{
    SealedTapeLimits, TAPE_CATALOG_FILE, TAPE_SEAL_GRACE, TapePrefix, TapeSealBudget,
    physical_row_bytes,
};
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;
use parquet::basic::Compression;
use std::fs::File;
use std::io::{self, Seek, SeekFrom, Write};

const H12: i64 = H13 - Dur::HOUR.0;

fn limits() -> SealedTapeLimits {
    SealedTapeLimits {
        max_catalog_bytes: 64 * 1024,
        max_catalog_hours: 24,
        max_sources_per_hour: 16,
        max_rows_per_hour: 128,
        max_source_bytes_per_hour: 1 << 20,
        max_parquet_bytes_per_hour: 1 << 20,
        max_record_bytes: 64 * 1024,
        read_batch_rows: 2,
    }
}

struct Free(u64);
impl FreeSpaceProbe for Free {
    fn read_available_bytes(&self, _: &Path) -> io::Result<u64> {
        Ok(self.0)
    }
}

fn seal(
    writer: &mut TapeWriter,
    sealed: &Path,
    hour: i64,
    bounds: &SealedTapeLimits,
) -> Result<crypto_store::tape::HourSeal, TapeError> {
    let zone = ZoneCap {
        zone: "Z2".into(),
        cap_bytes: 9 * GIB,
    };
    let preflight = Preflight {
        min_free: ByteSize(10),
        write_multiplier: DecimalMilli(1500),
    };
    let free = Free(100 * GIB);
    writer.seal_closed_hour(
        sealed,
        SegmentId::hour_of(Ts(hour)),
        Ts(hour + Dur::HOUR.0 + TAPE_SEAL_GRACE.0),
        bounds,
        &TapeSealBudget {
            zone: &zone,
            preflight: &preflight,
            free_space: &free,
        },
    )
}

fn composed(
    active: &Path,
    sealed: &Path,
    bounds: &SealedTapeLimits,
) -> Result<Vec<crypto_store::tape::StoredTapeRecord>, TapeError> {
    TapeReader::open_with_sealed(active, sealed, bounds)?
        .records()
        .collect()
}

fn physical_prefix(rows: &[crypto_store::tape::StoredTapeRecord]) -> Result<TapePrefix, TapeError> {
    let mut prefix = TapePrefix::new(1)?;
    for row in rows {
        prefix.append_canonical(&physical_row_bytes(row.tape_seq, &row.record)?);
    }
    Ok(prefix)
}

fn fixture_bytes(root: &Path) -> io::Result<u64> {
    fs::read_dir(root)?.try_fold(0_u64, |bytes, entry| {
        let entry = entry?;
        let metadata = entry.metadata()?;
        let held = if metadata.is_dir() {
            fixture_bytes(&entry.path())?
        } else {
            metadata.len()
        };
        Ok(bytes + held)
    })
}

#[test]
fn explicit_hourly_writer_caps_both_z2_owners_and_refuses_a_different_zone() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let mut other_zone = options(TapePolicy::default(), 9 * GIB);
    other_zone.zone.zone = "Z3".into();
    assert!(TapeWriter::open_with_sealed(&active, &sealed, other_zone, bounds.clone()).is_err());
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    writer.append(&records(H12, 1, 2)?)?;
    writer.close()?;
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    seal(&mut writer, &sealed, H12, &bounds)?;
    writer.close()?;
    let policy = TapePolicy::default();
    let active_bytes = fixture_bytes(&active)?;
    let sealed_bytes = fixture_bytes(&sealed)?;
    let cap = active_bytes + policy.max_segment_bytes + sealed_bytes / 2;
    let mut writer = TapeWriter::open_with_sealed(&active, &sealed, options(policy, cap), bounds)?;
    assert!(
        fixture_bytes(&active)? + policy.max_segment_bytes < cap,
        "active root alone fits"
    );
    let prefix = writer.prefix()?;
    let next = writer.next_seq();
    assert!(
        matches!(
            writer.append(&records(H13, 3, 1)?),
            Err(TapeError::ZoneFull { .. })
        ),
        "both retained Z2 owners must fit before a new segment opens"
    );
    assert_eq!(writer.prefix()?, prefix);
    assert_eq!(writer.next_seq(), next);
    Ok(())
}

#[test]
fn sealed_only_cold_reopen_keeps_every_physical_row_and_burns_unused_ingest_range() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    let first = writer.allocate_ingest_sequence(0, Ts(H12))?;
    writer.append(&[record(H12 + 1, first)?])?;
    let unused = writer.allocate_ingest_sequence(0, Ts(H12 + 2))?;
    assert_eq!(unused, 1);
    let block = writer.reserved_ingest_end()?.ok_or("lease high-water")?;
    writer.close()?;
    let before = composed(&active, &sealed, &bounds)?;
    assert_eq!(
        before.len(),
        2,
        "physical lease and capture both participate"
    );
    let checkpoint_prefix = physical_prefix(&before)?;
    let checkpoint_next = before.last().ok_or("last physical row")?.tape_seq + 1;
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    let certificate = seal(&mut writer, &sealed, H12, &bounds)?;
    assert_eq!(certificate.prefix_after, checkpoint_prefix);
    assert_eq!(
        composed(&active, &sealed, &bounds)?,
        before,
        "authenticated retained originals deduplicate"
    );
    assert!(certificate.path(&sealed)?.is_file());
    for (_, original) in crypto_store::tape::list_segments(&active)? {
        assert!(original.is_file());
    }
    let parquet = File::open(certificate.path(&sealed)?)?;
    let parquet = ParquetRecordBatchReaderBuilder::try_new(parquet)?;
    assert!(
        parquet
            .metadata()
            .row_groups()
            .iter()
            .flat_map(|g| g.columns())
            .all(|c| matches!(c.compression(), Compression::ZSTD(_)))
    );
    assert_eq!(
        seal(&mut writer, &sealed, H12, &bounds)?,
        certificate,
        "retry is idempotent"
    );
    writer.close()?;
    // Simulate a cold store with only the published copies. Move fixture-owned originals,
    // rather than exercising any production deletion or retention approval.
    fs::rename(
        active.join(SegmentId::hour_of(Ts(H12)).day_dir()?),
        dir.path().join("retained-originals"),
    )?;
    assert_eq!(composed(&active, &sealed, &bounds)?, before);
    let mut recovered = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    assert_eq!(recovered.prefix()?, checkpoint_prefix);
    assert_eq!(recovered.next_seq(), checkpoint_next);
    assert_eq!(recovered.reserved_ingest_end()?, Some(block));
    recovered.validate_ingest_origin()?;
    let granted = recovered.allocate_ingest_sequence(unused + 1, Ts(H13))?;
    assert_eq!(
        granted, block,
        "cold reopen burns the entire durable unused reservation"
    );
    let suffix = recovered.append(&[record(H13 + 1, granted)?])?;
    let all = recovered
        .with_locked_reader(|reader| reader.records().collect::<Result<Vec<_>, _>>())??;
    assert_eq!(&all[..before.len()], before.as_slice());
    assert_eq!(suffix.prefix, physical_prefix(&all)?);
    assert_eq!(
        all[before.len()].tape_seq,
        checkpoint_next,
        "suffix begins at the original checkpoint sequence"
    );
    recovered.close()?;
    let reopened = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds,
    )?;
    assert_eq!(reopened.prefix()?, suffix.prefix);
    assert_eq!(
        reopened.next_seq(),
        suffix.seqs.ok_or("suffix range")?.1 + 1
    );
    Ok(())
}

#[test]
fn active_overlap_requires_the_complete_original_file_not_only_equal_decoded_rows() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    writer.append(&records(H12, 1, 2)?)?;
    writer.close()?;
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    seal(&mut writer, &sealed, H12, &bounds)?;
    writer.close()?;
    let original = crypto_store::tape::list_segments(&active)?[0].1.clone();
    fs::OpenOptions::new()
        .append(true)
        .open(&original)?
        .write_all(b"same rows, unauthenticated tail")?;
    assert!(TapeReader::open_with_sealed(&active, &sealed, &bounds).is_err());
    assert!(
        TapeWriter::open_with_sealed(
            &active,
            &sealed,
            options(TapePolicy::default(), 9 * GIB),
            bounds
        )
        .is_err()
    );
    Ok(())
}

#[test]
fn unlisted_same_hour_segment_and_postseal_append_are_refused() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    writer.append(&records(H12, 1, 1)?)?;
    writer.close()?;
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    let certificate = seal(&mut writer, &sealed, H12, &bounds)?;
    let prefix = writer.prefix()?;
    let next = writer.next_seq();
    assert!(writer.append(&records(H12 + 1, 2, 1)?).is_err());
    assert_eq!(writer.prefix()?, prefix);
    assert_eq!(writer.next_seq(), next);
    writer.close()?;
    let mut unknown = SegmentId::hour_of(Ts(H12));
    unknown.seg = certificate.sources.last().ok_or("source")?.segment + 1;
    fs::copy(
        SegmentId::hour_of(Ts(H12)).path(&active)?,
        unknown.path(&active)?,
    )?;
    assert!(TapeReader::open_with_sealed(&active, &sealed, &bounds).is_err());
    Ok(())
}

#[test]
fn corrupt_parquet_and_catalog_holes_are_hard_errors_even_with_originals_retained() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    writer.append(&records(H12, 1, 2)?)?;
    writer.close()?;
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    let certificate = seal(&mut writer, &sealed, H12, &bounds)?;
    writer.close()?;
    let parquet = certificate.path(&sealed)?;
    let bytes = fs::read(&parquet)?;
    fs::OpenOptions::new()
        .write(true)
        .open(&parquet)?
        .set_len((bytes.len() - 1) as u64)?;
    assert!(
        composed(&active, &sealed, &bounds).is_err(),
        "corrupt Parquet does not fall back to raw/torn tail"
    );
    fs::write(&parquet, &bytes)?;
    let catalog = sealed.join(TAPE_CATALOG_FILE);
    let original = fs::read(&catalog)?;
    let mut changed: Value = serde_json::from_slice(&original)?;
    changed["hours"][0]["first_seq"] = json!(2);
    fs::write(&catalog, serde_json::to_vec(&changed)?)?;
    assert!(TapeReader::open_with_sealed(&active, &sealed, &bounds).is_err());
    fs::write(&catalog, &original)?;
    let mut changed: Value = serde_json::from_slice(&original)?;
    changed["hours"][0]["prefix_after"]["digest"] = serde_json::to_value(Digest32([0; 32]))?;
    fs::write(&catalog, serde_json::to_vec(&changed)?)?;
    assert!(
        composed(&active, &sealed, &bounds).is_err(),
        "file/logical hashes do not replace physical prefix proof"
    );
    fs::write(&catalog, &original)?;
    let another = dir.path().join("another-active");
    fs::create_dir(&another)?;
    assert!(
        TapeReader::open_with_sealed(&another, &sealed, &bounds).is_err(),
        "catalog is bound to its source owner"
    );
    Ok(())
}

#[test]
fn multiple_segments_and_hours_keep_one_origin_and_catalog_bounds_on_read_and_write() -> TestResult
{
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(
            TapePolicy {
                max_segment_bytes: 8192,
                ..TapePolicy::default()
            },
            9 * GIB,
        ),
        bounds.clone(),
    )?;
    for (at, seq) in [(H12, 1), (H12 + 1, 2)] {
        let mut row = record(at, seq)?;
        row.payload = json!({"blob": "x".repeat(4096)});
        writer.append(&[row])?;
    }
    writer.append(&records(H13, 3, 1)?)?;
    writer.close()?;
    let original = composed(&active, &sealed, &bounds)?;
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    let short = SealedTapeLimits {
        max_sources_per_hour: 1,
        ..bounds.clone()
    };
    assert!(seal(&mut writer, &sealed, H12, &short).is_err());
    let first = seal(&mut writer, &sealed, H12, &bounds)?;
    assert_eq!(first.sources.len(), 2);
    let one_hour = SealedTapeLimits {
        max_catalog_hours: 1,
        ..bounds.clone()
    };
    assert!(seal(&mut writer, &sealed, H13, &one_hour).is_err());
    let second = seal(&mut writer, &sealed, H13, &bounds)?;
    assert_eq!(second.prefix_before, first.prefix_after);
    assert_eq!(second.prefix_after, physical_prefix(&original)?);
    assert_eq!(composed(&active, &sealed, &bounds)?, original);
    assert!(TapeReader::open_with_sealed(&active, &sealed, &one_hour).is_err());
    assert!(
        TapeReader::open_with_sealed(
            &active,
            &sealed,
            &SealedTapeLimits {
                max_catalog_bytes: 1,
                ..bounds.clone()
            }
        )
        .is_err()
    );
    writer.close()?;
    fs::rename(
        active.join(SegmentId::hour_of(Ts(H12)).day_dir()?),
        dir.path().join("retained-all-originals"),
    )?;
    assert_eq!(composed(&active, &sealed, &bounds)?, original);
    Ok(())
}

#[test]
fn parquet_write_cap_cannot_publish_partial_copy_or_poison_active_origin() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    writer.append(&records(H12, 1, 2)?)?;
    writer.close()?;
    let original = composed(&active, &sealed, &bounds)?;
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    let small = SealedTapeLimits {
        max_parquet_bytes_per_hour: 1,
        ..bounds.clone()
    };
    assert!(seal(&mut writer, &sealed, H12, &small).is_err());
    assert!(!sealed.join(TAPE_CATALOG_FILE).exists());
    assert_eq!(
        composed(&active, &sealed, &bounds)?,
        original,
        "unpublished bounded temporary is not read as Tape data"
    );
    seal(&mut writer, &sealed, H12, &bounds)?;
    assert_eq!(composed(&active, &sealed, &bounds)?, original);
    Ok(())
}

#[test]
fn hour_grace_closed_stream_and_each_admission_bound_are_enforced_before_publish() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    writer.append(&records(H12, 1, 2)?)?;
    assert!(
        seal(&mut writer, &sealed, H12, &bounds).is_err(),
        "currently open segment cannot seal"
    );
    writer.close()?;
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    let zone = ZoneCap {
        zone: "Z2".into(),
        cap_bytes: 9 * GIB,
    };
    let free = Free(100 * GIB);
    let preflight = Preflight {
        min_free: ByteSize(10),
        write_multiplier: DecimalMilli(1500),
    };
    let budget = TapeSealBudget {
        zone: &zone,
        preflight: &preflight,
        free_space: &free,
    };
    assert!(
        writer
            .seal_closed_hour(
                &sealed,
                SegmentId::hour_of(Ts(H12)),
                Ts(H13 + TAPE_SEAL_GRACE.0 - 1),
                &bounds,
                &budget
            )
            .is_err()
    );
    for small in [
        SealedTapeLimits {
            max_rows_per_hour: 1,
            ..bounds.clone()
        },
        SealedTapeLimits {
            max_source_bytes_per_hour: 1,
            ..bounds.clone()
        },
        SealedTapeLimits {
            max_catalog_bytes: 1,
            ..bounds.clone()
        },
    ] {
        assert!(seal(&mut writer, &sealed, H12, &small).is_err());
        assert!(!sealed.join(TAPE_CATALOG_FILE).exists());
    }
    let no_space = Free(0);
    assert!(
        writer
            .seal_closed_hour(
                &sealed,
                SegmentId::hour_of(Ts(H12)),
                Ts(H13 + TAPE_SEAL_GRACE.0),
                &bounds,
                &TapeSealBudget {
                    zone: &zone,
                    preflight: &preflight,
                    free_space: &no_space
                }
            )
            .is_err()
    );
    let small_zone = ZoneCap {
        zone: "Z2".into(),
        cap_bytes: 1,
    };
    assert!(
        writer
            .seal_closed_hour(
                &sealed,
                SegmentId::hour_of(Ts(H12)),
                Ts(H13 + TAPE_SEAL_GRACE.0),
                &bounds,
                &TapeSealBudget {
                    zone: &small_zone,
                    preflight: &preflight,
                    free_space: &free
                }
            )
            .is_err()
    );
    assert!(!sealed.join(TAPE_CATALOG_FILE).exists());
    seal(&mut writer, &sealed, H12, &bounds)?;
    Ok(())
}

#[test]
fn torn_unterminated_and_trailing_byte_sources_keep_originals_and_never_publish() -> TestResult {
    for truncate in [Some(8), Some(11), None] {
        let dir = TempDir::new()?;
        let active = dir.path().join("active");
        let sealed = dir.path().join("sealed");
        let bounds = limits();
        let mut writer = TapeWriter::open_with_sealed(
            &active,
            &sealed,
            options(TapePolicy::default(), 9 * GIB),
            bounds.clone(),
        )?;
        writer.append(&records(H12, 1, 2)?)?;
        writer.close()?;
        let path = crypto_store::tape::list_segments(&active)?[0].1.clone();
        let mut file = fs::OpenOptions::new().read(true).write(true).open(&path)?;
        if let Some(tail) = truncate {
            let len = file.metadata()?.len();
            file.set_len(len - tail)?;
        } else {
            file.seek(SeekFrom::End(0))?;
            file.write_all(b"tail")?;
        }
        drop(file);
        let mut writer = TapeWriter::open_with_sealed(
            &active,
            &sealed,
            options(TapePolicy::default(), 9 * GIB),
            bounds.clone(),
        )?;
        assert!(seal(&mut writer, &sealed, H12, &bounds).is_err());
        assert!(path.is_file());
        assert!(!sealed.join(TAPE_CATALOG_FILE).exists());
    }
    Ok(())
}

#[test]
fn out_of_order_hour_and_missing_active_suffix_are_refused() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(
            TapePolicy {
                max_segment_bytes: 8192,
                ..TapePolicy::default()
            },
            9 * GIB,
        ),
        bounds.clone(),
    )?;
    writer.append(&records(H12, 1, 1)?)?;
    for (at, seq) in [(H13, 2), (H13 + 1, 3)] {
        let mut row = record(at, seq)?;
        row.payload = json!({"blob": "x".repeat(4096)});
        writer.append(&[row])?;
    }
    writer.close()?;
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    assert!(
        seal(&mut writer, &sealed, H13, &bounds).is_err(),
        "cannot skip an unsealed physical prefix"
    );
    seal(&mut writer, &sealed, H12, &bounds)?;
    writer.close()?;
    let mut missing = SegmentId::hour_of(Ts(H13));
    missing.seg = 0;
    fs::rename(
        missing.path(&active)?,
        dir.path().join("retained-missing-suffix.arrows"),
    )?;
    assert!(
        composed(&active, &sealed, &bounds).is_err(),
        "remaining seq3 cannot continue sealed seq1"
    );
    Ok(())
}

#[test]
fn publication_interruption_is_visible_and_exact_rebuild_can_adopt_completed_copy() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = limits();
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    writer.append(&records(H12, 1, 2)?)?;
    writer.close()?;
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    let certificate = seal(&mut writer, &sealed, H12, &bounds)?;
    writer.close()?;
    fs::rename(
        sealed.join(TAPE_CATALOG_FILE),
        dir.path().join("retained-catalog.json"),
    )?;
    assert!(
        TapeReader::open_with_sealed(&active, &sealed, &bounds).is_err(),
        "unpublished final file is not recovery authority"
    );
    let mut writer = TapeWriter::open(&active, options(TapePolicy::default(), 9 * GIB))?;
    let adopted = seal(&mut writer, &sealed, H12, &bounds)?;
    assert_eq!(adopted.parquet_sha256, certificate.parquet_sha256);
    assert_eq!(adopted.prefix_after, certificate.prefix_after);
    assert_eq!(composed(&active, &sealed, &bounds)?.len(), 2);
    Ok(())
}
