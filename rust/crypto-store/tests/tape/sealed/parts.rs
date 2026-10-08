//! Actual bounded IPC files, sequential part publication and seq-1 cold lease recovery.
use super::async_seal::with_budget;
use super::*;
use crypto_store::tape::UninterruptedTapeSeal;
use crypto_store::tape::sealed::{TapePartSeal, TapeSealIo};

const SMALL_SEGMENT: u64 = 8192;

#[test]
fn crashed_writer_at_complete_message_boundary_seals_without_changing_originals() -> TestResult {
    for part in [false, true] {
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
        let prefix = writer.prefix()?;
        drop(writer); // A real interrupted writer, not a rewritten fixture source.
        let path = crypto_store::tape::list_segments(&active)?[0].1.clone();
        let original = fs::read(&path)?;
        let mut writer = TapeWriter::open_with_sealed(
            &active,
            &sealed,
            options(TapePolicy::default(), 9 * GIB),
            bounds.clone(),
        )?;
        let now = Ts(H13 + TAPE_SEAL_GRACE.0);
        assert_eq!(
            writer.next_closed_unsealed_hour(now)?,
            Some(SegmentId::hour_of(Ts(H12)))
        );
        if part {
            let (sealed_part, _) = next_part(&mut writer, &sealed, &bounds, now)?;
            assert!(sealed_part.hour_complete);
            assert_eq!(sealed_part.certificate.rows, 2);
        } else {
            assert_eq!(seal(&mut writer, &sealed, H12, &bounds)?.rows, 2);
        }
        assert_eq!(fs::read(&path)?, original);
        assert_eq!(writer.prefix()?, prefix);
        writer.close()?;
        let reader = TapeReader::open_with_sealed(&active, &sealed, &bounds)?;
        let mut restored = crypto_store::tape::TapePrefix::new(1)?;
        reader.scan_with_prefix(Some(&mut restored))?;
        assert_eq!(restored, prefix);
    }
    Ok(())
}

fn small_limits() -> SealedTapeLimits {
    SealedTapeLimits {
        max_source_bytes_per_hour: SMALL_SEGMENT,
        ..limits()
    }
}

fn blob(at: i64, sequence: u64, size: usize) -> Result<TapeRecord, Box<dyn Error>> {
    let mut row = record(at, sequence)?;
    row.payload = json!({"blob": "x".repeat(size), "sequence": sequence as i64});
    Ok(row)
}

fn small_fixture(
    active: &Path,
    sealed: &Path,
    bounds: &SealedTapeLimits,
) -> Result<TapeWriter, Box<dyn Error>> {
    let policy = TapePolicy {
        max_segment_bytes: SMALL_SEGMENT,
        ..TapePolicy::default()
    };
    let mut writer =
        TapeWriter::open_with_sealed(active, sealed, options(policy, 9 * GIB), bounds.clone())?;
    writer.allocate_ingest_sequence(0, Ts(H12))?;
    let rows = (1..=4)
        .map(|seq| blob(H12 + seq as i64, seq, 4096))
        .collect::<Result<Vec<_>, _>>()?;
    writer.append(&rows)?;
    writer.append(&records(H13, 5, 1)?)?;
    Ok(writer)
}

fn next_part(
    writer: &mut TapeWriter,
    sealed: &Path,
    bounds: &SealedTapeLimits,
    now: Ts,
) -> Result<(TapePartSeal, TapeSealIo), Box<dyn Error>> {
    with_budget(9 * GIB, |budget| {
        let job = writer
            .plan_next_closed_part_seal(sealed, now, bounds, budget)?
            .ok_or("no next native part")?;
        let completion = job.execute(budget, &UninterruptedTapeSeal);
        let io = completion.io()?.ok_or("part I/O meter")?;
        let part = writer.complete_part_seal(completion)?;
        let source_bytes: u64 = part.certificate.sources.iter().map(|s| s.bytes).sum();
        assert_eq!(
            io.source_read_bytes,
            source_bytes * 4,
            "only four selected-source passes; no later suffix read"
        );
        assert_eq!(
            io.source_read_limit,
            (source_bytes + part.certificate.sources.len() as u64) * 4
        );
        assert_eq!(io.parquet_write_bytes, part.certificate.parquet_bytes);
        assert_eq!(
            io.parquet_sha_read_bytes,
            part.certificate.parquet_bytes * 2
        );
        assert!(io.parquet_write_bytes <= io.parquet_write_limit);
        assert!(io.parquet_sha_read_bytes <= io.parquet_sha_read_limit);
        Ok((part, io))
    })
}

#[test]
fn actual_over_64_mib_hour_splits_one_append_and_restores_all_physical_rows_and_leases()
-> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let policy = TapePolicy::default();
    let bounds = SealedTapeLimits {
        max_catalog_bytes: 1 << 20,
        max_catalog_hours: 24,
        max_sources_per_hour: 256,
        max_rows_per_hour: 1_000_000,
        max_source_bytes_per_hour: 64 << 20,
        max_parquet_bytes_per_hour: 128 << 20,
        max_record_bytes: policy.max_record_bytes,
        read_batch_rows: 1024,
    };
    let mut writer =
        TapeWriter::open_with_sealed(&active, &sealed, options(policy, 9 * GIB), bounds.clone())?;
    writer.allocate_ingest_sequence(0, Ts(H12))?;
    let rows = (0..4096)
        .map(|seq| blob(H12 + seq as i64, seq, 17 * 1024))
        .collect::<Result<Vec<_>, _>>()?;
    let receipt = writer.append(&rows)?;
    drop(rows);
    assert_eq!(receipt.seqs, Some((2, 4097)));
    assert!(
        receipt.segment.is_some_and(|id| id.seg > 0),
        "one append really crossed files"
    );
    let h12_sources: Vec<_> = crypto_store::tape::list_segments(&active)?
        .into_iter()
        .filter(|(id, _)| id.hour == 12)
        .collect();
    let sizes = h12_sources
        .iter()
        .map(|(_, p)| fs::metadata(p).map(|m| m.len()))
        .collect::<Result<Vec<_>, _>>()?;
    assert!(sizes.iter().sum::<u64>() > 64 << 20);
    assert!(sizes.iter().all(|n| *n <= policy.max_segment_bytes));
    writer.allocate_ingest_sequence(4096, Ts(H13))?;
    writer.append(&records(H13, 4096, 1)?)?;
    let original = (
        writer.prefix()?,
        writer.next_seq(),
        writer.reserved_ingest_end()?,
    );
    let now = Ts(H13 + TAPE_SEAL_GRACE.0);
    let (first, _) = next_part(&mut writer, &sealed, &bounds, now)?;
    assert!(!first.hour_complete);
    assert_eq!(first.certificate.first_seq, 1);
    assert!(first.certificate.path(&sealed)? != first.path(&sealed)?);
    assert_eq!(
        writer.next_closed_unsealed_hour(now)?,
        Some(SegmentId::hour_of(Ts(H12)))
    );
    writer.close()?;
    let mut writer =
        TapeWriter::open_with_sealed(&active, &sealed, options(policy, 9 * GIB), bounds.clone())?;
    assert_eq!(
        (
            writer.prefix()?,
            writer.next_seq(),
            writer.reserved_ingest_end()?
        ),
        original
    );
    let (last, _) = next_part(&mut writer, &sealed, &bounds, now)?;
    assert!(last.hour_complete);
    assert_eq!(
        last.certificate.prefix_before,
        first.certificate.prefix_after
    );
    assert_eq!(last.certificate.prefix_after, receipt.prefix);
    assert_eq!(last.certificate.last_seq, 4097);
    let later = Ts(H13 + Dur::HOUR.0 + TAPE_SEAL_GRACE.0);
    let (h13, _) = next_part(&mut writer, &sealed, &bounds, later)?;
    assert!(h13.hour_complete);
    assert_eq!(h13.certificate.prefix_after, original.0);
    assert!(writer.next_closed_unsealed_hour(later)?.is_none());
    writer.close()?;
    // Retain every original outside the active owner; this fixture exercises copies-only cold.
    let retained = dir.path().join("retained-originals");
    fs::create_dir(&retained)?;
    for (id, path) in crypto_store::tape::list_segments(&active)? {
        fs::rename(
            path,
            retained.join(format!("{}-{:02}-{:04}.arrows", id.day, id.hour, id.seg)),
        )?;
    }
    let mut cold =
        TapeWriter::open_with_sealed(&active, &sealed, options(policy, 9 * GIB), bounds.clone())?;
    assert_eq!(
        (cold.prefix()?, cold.next_seq(), cold.reserved_ingest_end()?),
        original
    );
    let recovered_count = cold.with_locked_reader(|reader| {
        reader.records().try_fold(0_u64, |count, row| {
            let row = row?;
            if (2..=4097).contains(&row.tape_seq) {
                let sequence = row.tape_seq - 2;
                assert_eq!(row.record.key.ingest_seq, Some(sequence));
                assert_eq!(row.record.key.available_at, Ts(H12 + sequence as i64));
                assert_eq!(row.record.payload["sequence"], sequence as i64);
                assert_eq!(
                    row.record.payload["blob"].as_str().map(str::len),
                    Some(17 * 1024)
                );
            }
            Ok::<_, TapeError>(count + 1)
        })
    })??;
    assert_eq!(recovered_count, original.1 - 1);
    assert_eq!(
        cold.allocate_ingest_sequence(0, Ts(H13 + 2 * Dur::HOUR.0))?,
        8192,
        "reserved high-water burns unused names"
    );
    assert!(fs::read_dir(&retained)?.count() >= 3);
    Ok(())
}

#[test]
fn parts_keep_one_hour_candidate_across_cold_and_do_not_read_a_larger_later_hour() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = small_limits();
    let mut writer = small_fixture(&active, &sealed, &bounds)?;
    let later_rows = (6..=25)
        .map(|seq| blob(H13 + seq as i64, seq, 4096))
        .collect::<Result<Vec<_>, _>>()?;
    writer.append(&later_rows)?;
    let original = (writer.prefix()?, writer.next_seq());
    let now = Ts(H13 + TAPE_SEAL_GRACE.0);
    assert!(writer.next_closed_unsealed_hour(Ts(now.0 - 1))?.is_none());
    let (first, _) = next_part(&mut writer, &sealed, &bounds, now)?;
    assert!(!first.hour_complete);
    let before = first.certificate.prefix_after;
    writer.close()?;
    let policy = TapePolicy {
        max_segment_bytes: SMALL_SEGMENT,
        ..TapePolicy::default()
    };
    let mut writer =
        TapeWriter::open_with_sealed(&active, &sealed, options(policy, 9 * GIB), bounds.clone())?;
    assert_eq!((writer.prefix()?, writer.next_seq()), original);
    let mut prefix = before;
    let mut count = 1;
    while writer.next_closed_unsealed_hour(now)?.is_some() {
        let (part, _) = next_part(&mut writer, &sealed, &bounds, now)?;
        assert_eq!(part.certificate.prefix_before, prefix);
        prefix = part.certificate.prefix_after;
        count += 1;
        assert!(count <= 8, "finite original source count");
        if part.hour_complete {
            break;
        }
    }
    assert!(count >= 3);
    assert_eq!(
        composed(&active, &sealed, &bounds)?.len() as u64,
        original.1 - 1
    );
    assert_eq!(
        writer.next_closed_unsealed_hour(now)?,
        None,
        "H13 still inside grace"
    );
    Ok(())
}

#[test]
fn legacy_v1_hour_remains_readable_before_v2_parts_and_catalog_rejects_bad_part_chain() -> TestResult
{
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let bounds = small_limits();
    let policy = TapePolicy {
        max_segment_bytes: SMALL_SEGMENT,
        ..TapePolicy::default()
    };
    let mut writer =
        TapeWriter::open_with_sealed(&active, &sealed, options(policy, 9 * GIB), bounds.clone())?;
    writer.allocate_ingest_sequence(0, Ts(H12))?;
    writer.append(&records(H12, 1, 1)?)?;
    writer.append(&records(H13, 2, 1)?)?;
    let old = seal(&mut writer, &sealed, H12, &bounds)?;
    let path = sealed.join(TAPE_CATALOG_FILE);
    let v1: Value = serde_json::from_slice(&fs::read(&path)?)?;
    assert_eq!(v1["format"], 1);
    assert!(v1.get("parts").is_none());
    let rows = (3..=5)
        .map(|seq| blob(H13 + seq as i64, seq, 4096))
        .collect::<Result<Vec<_>, _>>()?;
    writer.append(&rows)?;
    writer.append(&records(H13 + Dur::HOUR.0, 6, 1)?)?;
    let now = Ts(H13 + Dur::HOUR.0 + TAPE_SEAL_GRACE.0);
    let (first, _) = next_part(&mut writer, &sealed, &bounds, now)?;
    assert_eq!(first.certificate.prefix_before, old.prefix_after);
    assert!(!first.hour_complete);
    let original = composed(&active, &sealed, &bounds)?;
    let saved = fs::read(&path)?;
    let v2: Value = serde_json::from_slice(&saved)?;
    assert_eq!(v2["format"], 2);
    for change in 0..5 {
        let mut malformed = v2.clone();
        match change {
            0 => malformed["parts"][0]["certificate"]["first_seq"] = json!(old.last_seq),
            1 => malformed["parts"][0]["certificate"]["sources"][0]["segment"] = json!(9999),
            2 => malformed["parts"][0]["hour_complete"] = json!(true),
            3 => malformed["parts"][0]["unknown"] = json!(true),
            _ => {
                let duplicate = malformed["parts"][0].clone();
                malformed["parts"]
                    .as_array_mut()
                    .ok_or("parts array")?
                    .push(duplicate);
            }
        }
        fs::write(&path, serde_json::to_vec(&malformed)?)?;
        assert!(
            TapeReader::open_with_sealed(&active, &sealed, &bounds)
                .and_then(|r| r.scan())
                .is_err()
        );
    }
    fs::write(&path, saved)?;
    assert_eq!(composed(&active, &sealed, &bounds)?, original);
    let part_path = first.path(&sealed)?;
    let mut file = fs::OpenOptions::new().write(true).open(&part_path)?;
    file.write_all(b"FAIL")?;
    file.sync_all()?;
    assert!(
        TapeReader::open_with_sealed(&active, &sealed, &bounds)
            .and_then(|r| r.scan())
            .is_err()
    );
    Ok(())
}

#[test]
fn too_small_row_bound_is_preflight_only_and_partial_append_failure_requires_native_reopen()
-> TestResult {
    let dir = TempDir::new()?;
    let bad = TapePolicy {
        max_segment_bytes: 1,
        ..TapePolicy::default()
    };
    assert!(TapeWriter::open(&dir.path().join("bad"), options(bad, 9 * GIB)).is_err());
    let active = dir.path().join("active");
    let policy = TapePolicy {
        max_segment_bytes: SMALL_SEGMENT,
        ..TapePolicy::default()
    };
    let mut writer = TapeWriter::open(&active, options(policy, 20_000))?;
    writer.allocate_ingest_sequence(0, Ts(H12))?;
    let prior = writer.prefix()?;
    assert!(
        writer
            .append(&[blob(H12, 1, SMALL_SEGMENT as usize)?])
            .is_err()
    );
    assert_eq!(writer.prefix()?, prior);
    let rows = (1..=4)
        .map(|seq| blob(H12 + seq as i64, seq, 4096))
        .collect::<Result<Vec<_>, _>>()?;
    assert!(
        writer.append(&rows).is_err(),
        "actual original owner cap refuses later fragment"
    );
    assert!(
        writer.prefix().is_err(),
        "partly durable append has no authenticated receipt"
    );
    assert!(writer.allocate_ingest_sequence(0, Ts(H12)).is_err());
    assert!(writer.with_locked_reader(|_| ()).is_err());
    drop(writer);
    let cold = TapeWriter::open(&active, options(policy, 9 * GIB))?;
    assert!(cold.next_seq() > 2 && cold.next_seq() < 6);
    assert_eq!(cold.reserved_ingest_end()?, Some(4096));
    assert!(
        crypto_store::tape::list_segments(&active)?
            .iter()
            .all(|(_, p)| fs::metadata(p).is_ok_and(|m| m.len() <= SMALL_SEGMENT))
    );
    Ok(())
}
