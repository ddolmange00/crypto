//! Archive publication never removes original evidence; fixture retirement is a rename only.
#[path = "archive/cold_unarchived.rs"]
mod cold_unarchived;
#[path = "archive/worker.rs"]
mod worker;
use super::async_seal::with_budget;
use super::*;
use crypto_store::retention::{
    ArchiveBounds, ArchiveRequest, COLD_REPLICA_FILE, COLD_REPLICA_FORMAT, CheckedColdReplica,
    ColdReplicaBudget, ColdReplicaFile, ColdReplicaReceipt, ColdReplicaRoot, RetentionClass,
    SourceRole, load_manifest_bounded,
};
use crypto_store::tape::UninterruptedTapeSeal;
use crypto_store::tape::sealed::TapeArchiveOwner;
use sha2::{Digest, Sha256};
use std::path::PathBuf;

fn owner(root: &Path, bounds: &SealedTapeLimits) -> TapeArchiveOwner {
    TapeArchiveOwner {
        root: root.to_path_buf(),
        store: "tape".into(),
        bounds: ArchiveBounds {
            max_manifest_bytes: bounds.max_catalog_bytes,
            max_jobs: bounds.max_catalog_hours,
            max_sources: bounds.max_sources_per_hour,
            max_source_bytes: bounds.max_source_bytes_per_hour,
            max_rows: bounds.max_rows_per_hour,
            max_copy_bytes: bounds.max_parquet_bytes_per_hour,
            read_batch_rows: bounds.read_batch_rows,
        },
    }
}

fn request(
    active: &Path,
    owner: &TapeArchiveOwner,
    certificate: &crypto_store::tape::HourSeal,
) -> Result<ArchiveRequest, Box<dyn Error>> {
    let active = fs::canonicalize(active)?;
    let date = SegmentId {
        day: certificate.day,
        hour: certificate.hour,
        seg: 0,
    }
    .day_dir()?;
    Ok(ArchiveRequest {
        archive_root: fs::canonicalize(&owner.root)?,
        store: owner.store.clone(),
        partition: format!("year={}/month={}", &date[..4], &date[4..6]),
        class: RetentionClass::RawRolling,
        source_role: SourceRole::Original,
        policy_id: "fixture-i".into(),
        schema_version: "crypto.v3.tape.v1".into(),
        sources: certificate
            .sources
            .iter()
            .map(|s| {
                SegmentId {
                    day: certificate.day,
                    hour: certificate.hour,
                    seg: s.segment,
                }
                .path(&active)
            })
            .collect::<Result<Vec<_>, _>>()?,
        source_removal_grace_ms: crypto_store::retention::DEFAULT_SOURCE_REMOVAL_GRACE_MS,
        preflight: Preflight {
            min_free: ByteSize(10),
            write_multiplier: DecimalMilli(1500),
        },
    })
}

fn publish(
    writer: &mut TapeWriter,
    active: &Path,
    owner: &TapeArchiveOwner,
    certificate: &crypto_store::tape::HourSeal,
) -> Result<crypto_store::tape::sealed::TapeArchiveReceipt, Box<dyn Error>> {
    let request = request(active, owner, certificate)?;
    with_budget(9 * GIB, |budget| {
        Ok(writer.publish_verified_archive(
            certificate.first_seq,
            &request,
            budget,
            Ts(H13 + TAPE_SEAL_GRACE.0),
        )?)
    })
}

fn read_archive(
    active: &Path,
    sealed: &Path,
    limits: &SealedTapeLimits,
    owner: &TapeArchiveOwner,
) -> Result<Vec<crypto_store::tape::StoredTapeRecord>, TapeError> {
    TapeReader::open_with_archive(active, sealed, limits, owner)?
        .records()
        .collect()
}

/// Task-owned fixture paths only; all files remain inside this TempDir.
fn retain_sources(
    active: &Path,
    sealed_files: &[std::path::PathBuf],
    retained: &Path,
) -> TestResult {
    fs::create_dir_all(retained)?;
    for (_, path) in crypto_store::tape::list_segments(active)? {
        fs::rename(
            &path,
            retained.join(path.file_name().ok_or("native file name")?),
        )?;
    }
    for path in sealed_files {
        fs::rename(
            path,
            retained.join(path.file_name().ok_or("sealed file name")?),
        )?;
    }
    Ok(())
}

struct ColdFixture {
    dir: TempDir,
    root: PathBuf,
    origins: Vec<PathBuf>,
    owner: TapeArchiveOwner,
    bounds: SealedTapeLimits,
    receipt: ColdReplicaReceipt,
    rows: Vec<crypto_store::tape::StoredTapeRecord>,
    prefix: TapePrefix,
    highwater: u64,
    next: u64,
}

fn cold_file(root: usize, path: &str, bytes: &[u8]) -> ColdReplicaFile {
    ColdReplicaFile {
        root,
        path: path.into(),
        bytes: bytes.len() as u64,
        sha256: crypto_domain::canonical::encode_hex(&Sha256::digest(bytes)),
    }
}

fn write_cold_receipt(root: &Path, receipt: &ColdReplicaReceipt) -> Result<String, Box<dyn Error>> {
    let bytes = crypto_domain::canonical::encode_canonical(&serde_json::to_value(receipt)?)?;
    fs::write(root.join(COLD_REPLICA_FILE), &bytes)?;
    Ok(crypto_domain::canonical::encode_hex(&Sha256::digest(
        &bytes,
    )))
}

fn copy_cold_file(
    receipt: &mut ColdReplicaReceipt,
    cold: &Path,
    root: usize,
    original: &Path,
) -> TestResult {
    let owner = &receipt.roots[root];
    let relative = original.strip_prefix(&owner.origin_root)?;
    let destination = cold.join(&owner.replica_path).join(relative);
    fs::create_dir_all(destination.parent().ok_or("cold parent")?)?;
    fs::copy(original, &destination)?;
    receipt.files.push(cold_file(
        root,
        &relative
            .to_str()
            .ok_or("UTF-8 relative path")?
            .replace('\\', "/"),
        &fs::read(&destination)?,
    ));
    Ok(())
}

fn cold_fixture() -> Result<ColdFixture, Box<dyn Error>> {
    cold_fixture_layout(false)
}

fn cold_fixture_layout(nested: bool) -> Result<ColdFixture, Box<dyn Error>> {
    let dir = TempDir::new()?;
    let (active, sealed, archive) = if nested {
        let anchor = dir.path().join("native");
        (
            anchor.join("data/runtime_v3/tape"),
            anchor.join("data/lake/tape"),
            anchor.join("data/archive"),
        )
    } else {
        (
            dir.path().join("active"),
            dir.path().join("sealed"),
            dir.path().join("archive"),
        )
    };
    let bounds = limits();
    let mut owner = owner(&archive, &bounds);
    let mut writer = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
        owner.clone(),
    )?;
    let seq = writer.allocate_ingest_sequence(0, Ts(H12))?;
    writer.append(&[record(H12 + 1, seq)?])?;
    writer.close()?;
    let mut writer = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
        owner.clone(),
    )?;
    let certificate = seal(&mut writer, &sealed, H12, &bounds)?;
    let archived = publish(&mut writer, &active, &owner, &certificate)?;
    let seq = writer.allocate_ingest_sequence(0, Ts(H13))?;
    writer.append(&[record(H13 + 1, seq)?])?;
    let prefix = writer.prefix()?;
    let highwater = writer
        .reserved_ingest_end()?
        .ok_or("original lease highwater")?;
    let next = writer.next_seq();
    writer.close()?;
    let rows = read_archive(&active, &sealed, &bounds, &owner)?;
    let origins = [active, sealed, archive]
        .iter()
        .map(fs::canonicalize)
        .collect::<Result<Vec<_>, _>>()?;
    owner.root = origins[2].clone();
    let root = dir.path().join("cold");
    fs::create_dir_all(&root)?;
    let mut receipt = ColdReplicaReceipt {
        format: COLD_REPLICA_FORMAT.into(),
        roots: origins
            .iter()
            .zip(["active", "sealed", "archive"])
            .map(|(origin, path)| ColdReplicaRoot {
                origin_root: origin.clone(),
                replica_path: path.into(),
            })
            .collect(),
        files: Vec::new(),
    };
    for mapping in &receipt.roots {
        fs::create_dir_all(root.join(&mapping.replica_path))?;
    }
    let hour = SegmentId::hour_of(Ts(H12));
    for (id, path) in crypto_store::tape::list_segments(&origins[0])? {
        if !id.is_same_hour(&hour) {
            copy_cold_file(&mut receipt, &root, 0, &path)?;
        }
    }
    copy_cold_file(&mut receipt, &root, 1, &origins[1].join(TAPE_CATALOG_FILE))?;
    copy_cold_file(
        &mut receipt,
        &root,
        2,
        &crypto_store::retention::manifest_path(&owner.root, &owner.store),
    )?;
    copy_cold_file(
        &mut receipt,
        &root,
        2,
        &fs::canonicalize(archived.copy_path)?,
    )?;
    write_cold_receipt(&root, &receipt)?;
    // These three native roots belong only to this TempDir. No originals are deleted; the
    // exact cold scenario cannot satisfy origin canonicalize/read by accident after this rename.
    let owned = fs::canonicalize(dir.path())?;
    for (index, origin) in origins.iter().enumerate() {
        assert!(origin.starts_with(&owned));
        fs::rename(
            origin,
            dir.path().join(format!("retained-original-{index}")),
        )?;
        assert!(!origin.exists());
    }
    Ok(ColdFixture {
        dir,
        root,
        origins,
        owner,
        bounds,
        receipt,
        rows,
        prefix,
        highwater,
        next,
    })
}

fn read_checked_cold(
    fixture: &ColdFixture,
    receipt: &ColdReplicaReceipt,
) -> Result<CheckedColdReplica, Box<dyn Error>> {
    read_checked_cold_origins(fixture, receipt, &fixture.origins)
}

fn read_checked_cold_origins(
    fixture: &ColdFixture,
    receipt: &ColdReplicaReceipt,
    expected_origins: &[PathBuf],
) -> Result<CheckedColdReplica, Box<dyn Error>> {
    let sha = write_cold_receipt(&fixture.root, receipt)?;
    with_budget(9 * GIB, |budget| {
        Ok(CheckedColdReplica::read(
            &fixture.root,
            expected_origins,
            &sha,
            &ColdReplicaBudget {
                max_receipt_bytes: fixture.bounds.max_catalog_bytes,
                max_files: fixture.bounds.max_catalog_hours * fixture.bounds.max_sources_per_hour,
                max_file_bytes: fixture
                    .bounds
                    .max_source_bytes_per_hour
                    .max(fixture.bounds.max_parquet_bytes_per_hour),
                max_text_bytes: fixture.bounds.max_catalog_bytes as usize,
                zone: budget.zone,
                preflight: budget.preflight,
                free_space: budget.free_space,
            },
        )?)
    })
}

fn cold_reader(
    fixture: &ColdFixture,
    checked: &CheckedColdReplica,
) -> Result<TapeReader, TapeError> {
    TapeReader::open_with_cold_replica(
        &fixture.origins[0],
        &fixture.origins[1],
        &fixture.bounds,
        &fixture.owner,
        checked,
    )
}

fn common_anchor_fixture() -> Result<(ColdFixture, PathBuf), Box<dyn Error>> {
    let mut fixture = cold_fixture_layout(true)?;
    let anchor = fs::canonicalize(fixture.dir.path().join("native"))?;
    let kernel = fixture.root.join("kernel");
    let descendants = ["data/runtime_v3/tape", "data/lake/tape", "data/archive"];
    for (mapping, descendant) in fixture.receipt.roots.iter().zip(descendants) {
        let target = kernel.join(descendant);
        fs::create_dir_all(target.parent().ok_or("descendant parent")?)?;
        fs::rename(fixture.root.join(&mapping.replica_path), target)?;
    }
    for file in &mut fixture.receipt.files {
        file.path = format!("{}/{}", descendants[file.root], file.path);
        file.root = 0;
    }
    fixture.receipt.roots = vec![ColdReplicaRoot {
        origin_root: anchor.clone(),
        replica_path: "kernel".into(),
    }];
    let owned = fs::canonicalize(fixture.dir.path())?;
    assert!(anchor.starts_with(&owned));
    fs::rename(&anchor, fixture.dir.path().join("retained-native-anchor"))?;
    assert!(!anchor.exists());
    Ok((fixture, anchor))
}

#[test]
fn cold_replica_descendant_reader_preserves_nested_native_owners_from_one_absent_origin_anchor()
-> TestResult {
    let (fixture, anchor) = common_anchor_fixture()?;
    let checked =
        read_checked_cold_origins(&fixture, &fixture.receipt, std::slice::from_ref(&anchor))?;
    assert!(fixture.origins.iter().all(|root| !root.exists()));
    assert_eq!(
        checked.read_root(&anchor)?,
        fs::canonicalize(fixture.root.join("kernel"))?
    );
    for (original, descendant) in
        fixture
            .origins
            .iter()
            .zip(["data/runtime_v3/tape", "data/lake/tape", "data/archive"])
    {
        assert_eq!(
            checked.read_root(original)?,
            fs::canonicalize(fixture.root.join("kernel").join(descendant))?
        );
    }
    assert_eq!(
        checked.read_root(&anchor.join("data/runtime_v3"))?,
        fs::canonicalize(fixture.root.join("kernel/data/runtime_v3"))?
    );
    for file in &fixture.receipt.files {
        assert_eq!(
            checked.read_file(&anchor.join(&file.path))?,
            fs::canonicalize(fixture.root.join("kernel").join(&file.path))?
        );
    }
    let restored = cold_reader(&fixture, &checked)?
        .records()
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(restored, fixture.rows);
    assert_eq!(physical_prefix(&restored)?, fixture.prefix);
    assert_eq!(restored.first().ok_or("original seq1")?.tape_seq, 1);
    assert_eq!(
        restored.last().ok_or("original EOF")?.tape_seq + 1,
        fixture.next
    );
    let catalog = checked.read_file(&fixture.origins[1].join(TAPE_CATALOG_FILE))?;
    assert_eq!(
        fs::read(catalog)?,
        fs::read(
            fixture
                .dir
                .path()
                .join("retained-original-1")
                .join(TAPE_CATALOG_FILE)
        )?
    );
    Ok(())
}

#[test]
fn cold_replica_descendant_reader_refuses_unreceipted_empty_namespace_escape_and_file_change()
-> TestResult {
    let (fixture, anchor) = common_anchor_fixture()?;
    let checked =
        read_checked_cold_origins(&fixture, &fixture.receipt, std::slice::from_ref(&anchor))?;
    assert!(
        checked.read_root(Path::new("data/lake")).is_err(),
        "no cwd-derived origin authority"
    );
    // Windows verbatim PathBuf::join resolves `..` before the reader sees it.
    // Append the raw spelling so the caller-path guard is actually exercised.
    for descendant in [
        "data/../data/lake".to_owned(),
        "data/./lake".to_owned(),
        "data/lake/./tape".to_owned(),
        format!("data/lake/tape/./{TAPE_CATALOG_FILE}"),
    ] {
        let mut origin = anchor.as_os_str().to_os_string();
        origin.push(std::path::MAIN_SEPARATOR_STR);
        origin.push(descendant.replace('/', std::path::MAIN_SEPARATOR_STR));
        let origin = PathBuf::from(origin);
        assert!(
            checked.read_root(&origin).is_err(),
            "normal descendant components only"
        );
        assert!(
            checked.read_file(&origin).is_err(),
            "file mapping shares the caller-path guard"
        );
    }
    assert!(
        checked
            .read_root(&anchor.with_file_name("other-native").join("data/lake"))
            .is_err(),
        "no sibling origin mapping"
    );
    assert!(
        checked
            .read_root(&fixture.origins[1].join(TAPE_CATALOG_FILE))
            .is_err(),
        "a file is not a directory proof"
    );
    assert!(
        checked.read_file(&fixture.origins[1]).is_err(),
        "a directory is not a receipted file"
    );

    let empty = fixture.root.join("kernel/data/lake/empty_sealed");
    fs::create_dir_all(&empty)?;
    let empty_origin = anchor.join("data/lake/empty_sealed");
    assert!(
        checked.read_root(&empty_origin).is_err(),
        "an existing empty child cannot become a sealed owner"
    );
    assert!(
        TapeReader::open_with_cold_replica(
            &fixture.origins[0],
            &empty_origin,
            &fixture.bounds,
            &fixture.owner,
            &checked
        )
        .is_err()
    );
    fs::rename(empty, fixture.dir.path().join("retained-empty-child"))?;
    let unreceipted = fixture.root.join("kernel/data/lake/unreceipted.bin");
    fs::write(&unreceipted, b"not a receipted native input")?;
    assert!(
        checked
            .read_file(&anchor.join("data/lake/unreceipted.bin"))
            .is_err()
    );
    assert!(
        cold_reader(&fixture, &checked).is_err(),
        "native composition still checks the exact inventory"
    );
    fs::rename(
        unreceipted,
        fixture.dir.path().join("retained-unreceipted.bin"),
    )?;

    let file = fixture
        .receipt
        .files
        .first()
        .ok_or("receipted original file")?;
    let path = fixture.root.join("kernel").join(&file.path);
    let original = fs::read(&path)?;
    let mut changed = original.clone();
    changed[0] ^= 1;
    fs::write(&path, changed)?;
    assert!(
        checked.read_file(&anchor.join(&file.path)).is_err(),
        "public file mapping rechecks exact SHA/bytes"
    );
    fs::write(path, original)?;

    let mut overlapping = fixture.receipt.clone();
    let child_anchor = anchor.join("data/runtime_v3");
    overlapping.roots.push(ColdReplicaRoot {
        origin_root: child_anchor.clone(),
        replica_path: "another-root".into(),
    });
    assert!(
        read_checked_cold_origins(&fixture, &overlapping, &[anchor, child_anchor]).is_err(),
        "anchors remain disjoint; descendants cannot add a second authority"
    );
    Ok(())
}

#[test]
fn cold_replica_reader_preserves_origin_seq1_prefix_and_lease_with_original_roots_absent()
-> TestResult {
    let fixture = cold_fixture()?;
    assert!(fixture.origins.iter().all(|root| !root.exists()));
    assert!(
        TapeReader::open_with_archive(
            &fixture.origins[0],
            &fixture.origins[1],
            &fixture.bounds,
            &fixture.owner
        )
        .is_err()
    );
    let checked = read_checked_cold(&fixture, &fixture.receipt)?;
    let reader = cold_reader(&fixture, &checked)?;
    let restored = reader.records().collect::<Result<Vec<_>, _>>()?;
    assert_eq!(restored, fixture.rows);
    assert_eq!(restored.first().ok_or("seq1 row")?.tape_seq, 1);
    assert_eq!(restored.last().ok_or("EOF row")?.tape_seq + 1, fixture.next);
    assert_eq!(physical_prefix(&restored)?, fixture.prefix);
    let leases = restored
        .iter()
        .map(|r| crypto_store::tape::decode_ingest_lease(&r.record))
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        leases.into_iter().flatten().map(|l| l.end_exclusive).max(),
        Some(fixture.highwater)
    );
    assert!(
        reader
            .scan()?
            .iter()
            .all(|s| s.end == SegmentEnd::Terminated)
    );
    let copied_catalog = fs::read(fixture.root.join("sealed").join(TAPE_CATALOG_FILE))?;
    let original_catalog = fs::read(
        fixture
            .dir
            .path()
            .join("retained-original-1")
            .join(TAPE_CATALOG_FILE),
    )?;
    assert_eq!(
        copied_catalog, original_catalog,
        "immutable owner/catalog bytes are not rewritten"
    );
    assert!(checked.total_bytes() > 0);
    Ok(())
}

#[test]
fn cold_replica_reader_refuses_missing_extra_sha_bytes_overlap_and_foreign_native_identity()
-> TestResult {
    let fixture = cold_fixture()?;
    let checked = read_checked_cold(&fixture, &fixture.receipt)?;
    let archive_file = fixture
        .receipt
        .files
        .iter()
        .position(|f| f.path.ends_with(".parquet"))
        .ok_or("archive copy")?;
    let file = &fixture.receipt.files[archive_file];
    let destination = fixture
        .root
        .join(&fixture.receipt.roots[file.root].replica_path)
        .join(&file.path);
    let original = fs::read(&destination)?;
    let mut changed = original.clone();
    changed[0] ^= 1;
    fs::write(&destination, &changed)?;
    assert!(
        read_checked_cold(&fixture, &fixture.receipt).is_err(),
        "exact receipt SHA"
    );
    assert!(
        cold_reader(&fixture, &checked).is_err(),
        "a checked receipt cannot hide a later container change"
    );
    fs::write(&destination, &original)?;
    let mut wrong_bytes = fixture.receipt.clone();
    wrong_bytes.files[archive_file].bytes += 1;
    assert!(
        read_checked_cold(&fixture, &wrong_bytes).is_err(),
        "exact receipt bytes"
    );
    fs::rename(
        &destination,
        fixture.dir.path().join("retained-replica.parquet"),
    )?;
    assert!(
        read_checked_cold(&fixture, &fixture.receipt).is_err(),
        "missing receipted range"
    );
    fs::rename(
        fixture.dir.path().join("retained-replica.parquet"),
        &destination,
    )?;
    let extra = fixture.root.join("unreceipted.bin");
    fs::write(&extra, b"extra")?;
    assert!(
        read_checked_cold(&fixture, &fixture.receipt).is_err(),
        "extra file is not silently skipped"
    );
    fs::rename(extra, fixture.dir.path().join("retained-extra.bin"))?;
    let mut duplicate = fixture.receipt.clone();
    duplicate.files.push(duplicate.files[archive_file].clone());
    assert!(
        read_checked_cold(&fixture, &duplicate).is_err(),
        "duplicate physical file"
    );
    let mut overlap = fixture.receipt.clone();
    overlap.roots[0].replica_path = "sealed".into();
    assert!(
        read_checked_cold(&fixture, &overlap).is_err(),
        "overlapping owner mappings"
    );
    let mut escape = fixture.receipt.clone();
    escape.files[archive_file].path = "../escaped.parquet".into();
    assert!(
        read_checked_cold(&fixture, &escape).is_err(),
        "receipt path confinement"
    );
    let mut wrong_origin = fixture.receipt.clone();
    wrong_origin.roots[0].origin_root = fixture.dir.path().join("foreign-origin");
    assert!(
        read_checked_cold(&fixture, &wrong_origin).is_err(),
        "caller-pinned original root"
    );

    // Repinning a metadata file's local SHA is insufficient to replace native origin or
    // certificate/job authority. The same original catalog validators still reject it.
    let catalog_file = fixture
        .receipt
        .files
        .iter()
        .position(|f| f.path == TAPE_CATALOG_FILE)
        .ok_or("catalog receipt")?;
    let catalog_path = fixture.root.join("sealed").join(TAPE_CATALOG_FILE);
    let original_catalog = fs::read(&catalog_path)?;
    let catalog: Value = serde_json::from_slice(&original_catalog)?;
    for mutation in 0..5 {
        let mut altered = catalog.clone();
        match mutation {
            0 => altered["active_root"] = json!(fixture.root.join("active")),
            1 => altered["archive"]["root"] = json!(fixture.root.join("archive")),
            2 => {
                let reference = altered["archive"]["certificates"][0].clone();
                altered["archive"]["certificates"]
                    .as_array_mut()
                    .ok_or("refs")?
                    .push(reference);
            }
            3 => altered["hours"][0]["first_seq"] = json!(2),
            _ => altered["archive"]["certificates"][0]["job_digest"] = json!("0".repeat(64)),
        }
        let bytes = crypto_domain::canonical::encode_canonical(&altered)?;
        fs::write(&catalog_path, &bytes)?;
        let mut receipt = fixture.receipt.clone();
        receipt.files[catalog_file] = cold_file(1, TAPE_CATALOG_FILE, &bytes);
        let checked = read_checked_cold(&fixture, &receipt)?;
        assert!(
            cold_reader(&fixture, &checked).is_err(),
            "native catalog mutation {mutation}"
        );
    }
    fs::write(&catalog_path, original_catalog)?;
    let manifest_file = fixture
        .receipt
        .files
        .iter()
        .position(|f| f.path.starts_with("_manifest/"))
        .ok_or("manifest receipt")?;
    let manifest_path = fixture
        .root
        .join("archive")
        .join(&fixture.receipt.files[manifest_file].path);
    let original_manifest = fs::read(&manifest_path)?;
    let mut manifest: Value = serde_json::from_slice(&original_manifest)?;
    manifest["jobs"][0]["sources"][0]["path"] =
        json!(fixture.dir.path().join("foreign-original.arrows"));
    let bytes = crypto_domain::canonical::encode_canonical(&manifest)?;
    fs::write(&manifest_path, &bytes)?;
    let mut receipt = fixture.receipt.clone();
    receipt.files[manifest_file] = cold_file(2, &receipt.files[manifest_file].path, &bytes);
    assert!(
        cold_reader(&fixture, &read_checked_cold(&fixture, &receipt)?).is_err(),
        "original source/job digest"
    );
    fs::write(&manifest_path, original_manifest)?;

    // A fully receipted IPC file still cannot overlap a completed certified original hour.
    let active_file = fixture
        .receipt
        .files
        .iter()
        .find(|f| f.root == 0)
        .ok_or("active suffix")?;
    let active_bytes = fs::read(fixture.root.join("active").join(&active_file.path))?;
    let overlap_id = SegmentId {
        seg: MAX_SEGMENT_INDEX,
        ..SegmentId::hour_of(Ts(H12))
    };
    let overlap_path = overlap_id.path(&fixture.root.join("active"))?;
    fs::write(&overlap_path, &active_bytes)?;
    let mut receipt = fixture.receipt.clone();
    let tail = overlap_path
        .strip_prefix(fixture.root.join("active"))?
        .to_str()
        .ok_or("overlap path")?
        .replace('\\', "/");
    receipt.files.push(cold_file(0, &tail, &active_bytes));
    let checked = read_checked_cold(&fixture, &receipt)?;
    assert!(
        cold_reader(&fixture, &checked).is_err(),
        "uncertified active overlap"
    );
    Ok(())
}

#[test]
fn cold_replica_reader_keeps_caller_receipt_count_text_file_zone_and_preflight_fences() -> TestResult
{
    let fixture = cold_fixture()?;
    let sha = write_cold_receipt(&fixture.root, &fixture.receipt)?;
    let baseline = read_checked_cold(&fixture, &fixture.receipt)?;
    let receipt_bytes = fs::metadata(fixture.root.join(COLD_REPLICA_FILE))?.len();
    let maximum_file = fixture
        .receipt
        .files
        .iter()
        .map(|file| file.bytes)
        .max()
        .ok_or("maximum file")?;
    let insufficient_zone = ZoneCap {
        zone: "Z2".into(),
        cap_bytes: baseline.total_bytes() - 1,
    };
    let insufficient_free = Free(9);
    for mutation in 0..7 {
        let result = with_budget(9 * GIB, |original| {
            let mut budget = ColdReplicaBudget {
                max_receipt_bytes: fixture.bounds.max_catalog_bytes,
                max_files: fixture.bounds.max_catalog_hours * fixture.bounds.max_sources_per_hour,
                max_file_bytes: fixture
                    .bounds
                    .max_source_bytes_per_hour
                    .max(fixture.bounds.max_parquet_bytes_per_hour),
                max_text_bytes: fixture.bounds.max_catalog_bytes as usize,
                zone: original.zone,
                preflight: original.preflight,
                free_space: original.free_space,
            };
            match mutation {
                0 => budget.max_receipt_bytes = receipt_bytes - 1,
                1 => budget.max_files = fixture.receipt.files.len() - 1,
                2 => budget.max_file_bytes = maximum_file - 1,
                3 => budget.max_text_bytes = COLD_REPLICA_FORMAT.len(),
                4 => budget.zone = &insufficient_zone,
                5 => budget.free_space = &insufficient_free,
                _ => {}
            }
            let digest = if mutation == 6 {
                "0".repeat(64)
            } else {
                sha.clone()
            };
            CheckedColdReplica::read(&fixture.root, &fixture.origins, &digest, &budget)
        });
        assert!(result.is_err(), "caller cold replica fence {mutation}");
    }
    let path = fixture.root.join(COLD_REPLICA_FILE);
    fs::rename(&path, fixture.dir.path().join("retained-receipt.json"))?;
    assert!(
        cold_reader(&fixture, &baseline).is_err(),
        "an earlier checked handle must also reject a disappeared receipt"
    );
    assert!(
        with_budget(9 * GIB, |original| CheckedColdReplica::read(
            &fixture.root,
            &fixture.origins,
            &sha,
            &ColdReplicaBudget {
                max_receipt_bytes: fixture.bounds.max_catalog_bytes,
                max_files: fixture.bounds.max_catalog_hours * fixture.bounds.max_sources_per_hour,
                max_file_bytes: fixture.bounds.max_source_bytes_per_hour,
                max_text_bytes: fixture.bounds.max_catalog_bytes as usize,
                zone: original.zone,
                preflight: original.preflight,
                free_space: original.free_space,
            },
        ))
        .is_err(),
        "a missing receipt cannot silently initialize an empty reader"
    );
    Ok(())
}

#[test]
fn legacy_archive_only_reopen_preserves_full_physical_rows_prefix_and_unused_lease() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let archive = dir.path().join("archive");
    let bounds = limits();
    let owner = owner(&archive, &bounds);
    let policy = TapePolicy {
        max_segment_bytes: 8192,
        ..TapePolicy::default()
    };
    let mut writer = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(policy, 9 * GIB),
        bounds.clone(),
        owner.clone(),
    )?;
    let sequence = writer.allocate_ingest_sequence(0, Ts(H12))?;
    writer.append(&[record(H12 + 1, sequence)?])?;
    assert_eq!(writer.allocate_ingest_sequence(0, Ts(H12 + 2))?, 1);
    let highwater = writer.reserved_ingest_end()?.ok_or("original high-water")?;
    let prefix = writer.prefix()?;
    let next = writer.next_seq();
    writer.close()?;
    let before = read_archive(&active, &sealed, &bounds, &owner)?;
    let mut writer = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(policy, 9 * GIB),
        bounds.clone(),
        owner.clone(),
    )?;
    let certificate = seal(&mut writer, &sealed, H12, &bounds)?;
    assert_eq!(
        serde_json::from_slice::<Value>(&fs::read(sealed.join(TAPE_CATALOG_FILE))?)?["format"],
        1
    );
    let receipt = publish(&mut writer, &active, &owner, &certificate)?;
    assert!(certificate.path(&sealed)?.is_file());
    assert!(
        crypto_store::tape::list_segments(&active)?
            .iter()
            .all(|(_, p)| p.is_file())
    );
    assert_eq!(writer.prefix()?, prefix);
    assert_eq!(writer.next_seq(), next);
    assert_eq!(writer.reserved_ingest_end()?, Some(highwater));
    assert_eq!(
        publish(&mut writer, &active, &owner, &certificate)?,
        receipt,
        "same original job is idempotent"
    );
    let manifest = load_manifest_bounded(&owner.root, &owner.store, &owner.bounds)?;
    assert_eq!(manifest.jobs.len(), 1);
    let original_job = &manifest.jobs[0];
    assert_eq!(
        receipt.job_id.len(),
        32,
        "existing archive job wire identity"
    );
    assert_eq!(
        receipt.job_id,
        crypto_store::retention::compute_job_id(
            &manifest.store,
            &original_job.partition,
            &original_job.input_gen,
        )?
    );
    let binding: Value = serde_json::from_slice(&fs::read(sealed.join(TAPE_CATALOG_FILE))?)?;
    assert_eq!(
        binding["archive"]["certificates"][0]["job_id"].as_str(),
        Some(receipt.job_id.as_str())
    );
    for key in ["certificate_digest", "job_digest"] {
        assert_eq!(
            binding["archive"]["certificates"][0][key]
                .as_str()
                .ok_or("native digest")?
                .len(),
            64
        );
    }
    assert_eq!(
        manifest.jobs[0].state,
        crypto_store::retention::JobState::Verified
    );
    assert!(manifest.jobs[0].source_removed_at_ms.is_none());
    assert!(
        !owner.root.join("retention_log.jsonl").exists(),
        "no generic post-publication maintenance"
    );
    let parquet = ParquetRecordBatchReaderBuilder::try_new(File::open(&receipt.copy_path)?)?;
    assert!(matches!(
        parquet.metadata().row_group(0).column(0).compression(),
        Compression::ZSTD(_)
    ));
    writer.close()?;
    retain_sources(
        &active,
        &[certificate.path(&sealed)?],
        &dir.path().join("retained-originals"),
    )?;
    assert_eq!(read_archive(&active, &sealed, &bounds, &owner)?, before);
    assert!(
        TapeReader::open_with_sealed(&active, &sealed, &bounds).is_err(),
        "archive owner cannot be inferred from metadata"
    );
    let mut cold =
        TapeWriter::open_with_archive(&active, &sealed, options(policy, 9 * GIB), bounds, owner)?;
    assert_eq!(cold.prefix()?, prefix);
    assert_eq!(cold.next_seq(), next);
    assert_eq!(cold.reserved_ingest_end()?, Some(highwater));
    assert_eq!(
        cold.with_locked_reader(|reader| reader.records().collect::<Result<Vec<_>, _>>())??,
        before
    );
    assert_eq!(
        cold.allocate_ingest_sequence(0, Ts(H13 + 3 * Dur::MINUTE.0))?,
        highwater,
        "unused original reservations are burned"
    );
    Ok(())
}

#[test]
fn archive_reference_survives_later_same_hour_parts_and_all_originals_can_be_retained_elsewhere()
-> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let archive = dir.path().join("archive");
    let bounds = SealedTapeLimits {
        max_rows_per_hour: 2,
        ..limits()
    };
    let owner = owner(&archive, &bounds);
    let policy = TapePolicy {
        max_segment_bytes: 8192,
        ..TapePolicy::default()
    };
    let mut writer = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(policy, 9 * GIB),
        bounds.clone(),
        owner.clone(),
    )?;
    let first = writer.allocate_ingest_sequence(0, Ts(H12))?;
    writer.append(&records(H12 + 1, first, 5)?)?;
    let original = writer.prefix()?;
    let next = writer.next_seq();
    let highwater = writer.reserved_ingest_end()?;
    writer.close()?;
    let before = read_archive(&active, &sealed, &bounds, &owner)?;
    let mut writer = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(policy, 9 * GIB),
        bounds.clone(),
        owner.clone(),
    )?;
    let mut files = Vec::new();
    let mut count = 0;
    loop {
        let part = with_budget(9 * GIB, |budget| {
            let job = writer
                .plan_next_closed_part_seal(&sealed, Ts(H13 + TAPE_SEAL_GRACE.0), &bounds, budget)?
                .ok_or("closed part")?;
            Ok::<_, Box<dyn Error>>(
                writer.complete_part_seal(job.execute(budget, &UninterruptedTapeSeal))?,
            )
        })?;
        count += 1;
        files.push(part.path(&sealed)?);
        publish(&mut writer, &active, &owner, &part.certificate)?;
        assert_eq!(writer.prefix()?, original);
        assert_eq!(writer.next_seq(), next);
        assert_eq!(read_archive(&active, &sealed, &bounds, &owner)?, before);
        if part.hour_complete {
            break;
        }
        assert!(count < 8, "finite original fixture parts");
    }
    assert_eq!(
        count, 3,
        "six genuine physical rows, two rows per bounded file/certificate"
    );
    let wire: Value = serde_json::from_slice(&fs::read(sealed.join(TAPE_CATALOG_FILE))?)?;
    assert_eq!(wire["format"], 3);
    assert_eq!(
        wire["archive"]["certificates"]
            .as_array()
            .ok_or("references")?
            .len(),
        count
    );
    writer.close()?;
    retain_sources(&active, &files, &dir.path().join("retained-originals"))?;
    assert_eq!(read_archive(&active, &sealed, &bounds, &owner)?, before);
    let cold =
        TapeWriter::open_with_archive(&active, &sealed, options(policy, 9 * GIB), bounds, owner)?;
    assert_eq!(cold.prefix()?, original);
    assert_eq!(cold.next_seq(), next);
    assert_eq!(cold.reserved_ingest_end()?, highwater);
    Ok(())
}

#[test]
fn archive_holes_duplicates_wrong_owner_and_changed_container_are_recovery_refusals() -> TestResult
{
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let archive = dir.path().join("archive");
    let bounds = limits();
    let owner = owner(&archive, &bounds);
    let mut writer = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
        owner.clone(),
    )?;
    writer.allocate_ingest_sequence(0, Ts(H12))?;
    writer.append(&records(H12 + 1, 0, 2)?)?;
    writer.close()?;
    let mut writer = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
        owner.clone(),
    )?;
    let certificate = seal(&mut writer, &sealed, H12, &bounds)?;
    let receipt = publish(&mut writer, &active, &owner, &certificate)?;
    writer.close()?;
    retain_sources(
        &active,
        &[certificate.path(&sealed)?],
        &dir.path().join("retained-originals"),
    )?;
    let catalog_path = sealed.join(TAPE_CATALOG_FILE);
    let original = fs::read(&catalog_path)?;
    let baseline: Value = serde_json::from_slice(&original)?;
    for mutation in 0..7 {
        let mut changed = baseline.clone();
        if mutation == 0 {
            changed["archive"]["certificates"][0]["first_seq"] = json!(certificate.first_seq + 1);
        }
        if mutation == 1 {
            let reference = changed["archive"]["certificates"][0].clone();
            changed["archive"]["certificates"]
                .as_array_mut()
                .ok_or("array")?
                .push(reference);
        }
        if mutation == 2 {
            changed["archive"]["store"] = json!("another_owner");
        }
        if mutation == 3 {
            changed["archive"]["certificates"][0]["job_id"] = json!("0".repeat(64));
        }
        if mutation == 4 {
            let original_id = receipt.job_id.as_bytes();
            let first = if original_id[0] == b'0' { '1' } else { '0' };
            changed["archive"]["certificates"][0]["job_id"] =
                json!(format!("{first}{}", &receipt.job_id[1..]));
        }
        for (number, key) in [(5, "certificate_digest"), (6, "job_digest")] {
            if mutation == number {
                let original_digest = baseline["archive"]["certificates"][0][key]
                    .as_str()
                    .ok_or("original native digest")?;
                let first = if original_digest.as_bytes()[0] == b'0' {
                    '1'
                } else {
                    '0'
                };
                changed["archive"]["certificates"][0][key] =
                    json!(format!("{first}{}", &original_digest[1..]));
            }
        }
        fs::write(
            &catalog_path,
            crypto_domain::canonical::encode_canonical(&changed)?,
        )?;
        assert!(read_archive(&active, &sealed, &bounds, &owner).is_err());
    }
    fs::write(&catalog_path, &original)?;
    let foreign = dir.path().join("foreign");
    fs::create_dir_all(&foreign)?;
    let other = TapeArchiveOwner {
        root: foreign,
        ..owner.clone()
    };
    assert!(read_archive(&active, &sealed, &bounds, &other).is_err());
    let manifest_path = crypto_store::retention::manifest_path(&owner.root, &owner.store);
    let manifest_bytes = fs::read(&manifest_path)?;
    let mut manifest: Value = serde_json::from_slice(&manifest_bytes)?;
    manifest["jobs"][0]["sources"][0]["path"] = json!(dir.path().join("foreign-original.arrows"));
    fs::write(
        &manifest_path,
        crypto_domain::canonical::encode_canonical(&manifest)?,
    )?;
    assert!(read_archive(&active, &sealed, &bounds, &owner).is_err());
    fs::write(&manifest_path, manifest_bytes)?;
    let bytes = fs::read(&receipt.copy_path)?;
    let mut changed = bytes.clone();
    changed[0] ^= 1;
    fs::write(&receipt.copy_path, &changed)?;
    assert!(read_archive(&active, &sealed, &bounds, &owner).is_err());
    fs::write(&receipt.copy_path, &bytes)?;
    fs::rename(
        &receipt.copy_path,
        dir.path().join("retained-archive.parquet"),
    )?;
    assert!(
        read_archive(&active, &sealed, &bounds, &owner).is_err(),
        "a missing original range cannot be skipped"
    );
    Ok(())
}

#[test]
fn local_archive_counts_against_original_z2_but_other_store_zone_does_not() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let archive = dir.path().join("archive");
    let bounds = limits();
    let owner = owner(&archive, &bounds);
    let policy = TapePolicy {
        max_segment_bytes: 8192,
        ..TapePolicy::default()
    };
    let mut writer = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(policy, 9 * GIB),
        bounds.clone(),
        owner.clone(),
    )?;
    writer.allocate_ingest_sequence(0, Ts(H12))?;
    writer.append(&records(H12 + 1, 0, 1)?)?;
    writer.close()?;
    let mut writer = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(policy, 9 * GIB),
        bounds.clone(),
        owner.clone(),
    )?;
    let certificate = seal(&mut writer, &sealed, H12, &bounds)?;
    publish(&mut writer, &active, &owner, &certificate)?;
    writer.close()?;
    let archive_bytes = fixture_bytes(&archive.join("RAW_ROLLING").join(&owner.store))?
        + fs::metadata(crypto_store::retention::manifest_path(
            &archive,
            &owner.store,
        ))?
        .len();
    let base = fixture_bytes(&active)? + fixture_bytes(&sealed)? + policy.max_segment_bytes;
    let cap = base + archive_bytes - 1;
    assert!(
        base < cap,
        "active+sealed alone fits this original owner cap"
    );
    let mut cold = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(policy, cap),
        bounds.clone(),
        owner.clone(),
    )?;
    let prefix = cold.prefix()?;
    let next = cold.next_seq();
    assert!(matches!(
        cold.append(&records(H13, 1, 1)?),
        Err(TapeError::ZoneFull { .. })
    ));
    assert_eq!(cold.prefix()?, prefix);
    assert_eq!(cold.next_seq(), next);
    cold.close()?;
    let foreign = archive.join("SOR_PERMANENT").join("different_zone");
    fs::create_dir_all(&foreign)?;
    fs::write(
        foreign.join("fixture.bin"),
        vec![0; (policy.max_segment_bytes * 8) as usize],
    )?;
    let mut cold = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(policy, base + archive_bytes + policy.max_segment_bytes),
        bounds,
        owner,
    )?;
    cold.append(&records(H13, 1, 1)?)?;
    Ok(())
}

#[test]
fn bounded_copy_failure_keeps_original_catalog_and_manifest_never_loads_past_bound() -> TestResult {
    let dir = TempDir::new()?;
    let active = dir.path().join("active");
    let sealed = dir.path().join("sealed");
    let archive = dir.path().join("archive");
    let bounds = limits();
    let mut owner = owner(&archive, &bounds);
    owner.bounds.max_copy_bytes = 1;
    let mut writer = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
        owner.clone(),
    )?;
    writer.allocate_ingest_sequence(0, Ts(H12))?;
    writer.append(&records(H12 + 1, 0, 1)?)?;
    writer.close()?;
    let mut writer = TapeWriter::open_with_archive(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
        owner.clone(),
    )?;
    let certificate = seal(&mut writer, &sealed, H12, &bounds)?;
    let catalog = fs::read(sealed.join(TAPE_CATALOG_FILE))?;
    let prefix = writer.prefix()?;
    let next = writer.next_seq();
    assert!(publish(&mut writer, &active, &owner, &certificate).is_err());
    assert_eq!(fs::read(sealed.join(TAPE_CATALOG_FILE))?, catalog);
    assert_eq!(writer.prefix()?, prefix);
    assert_eq!(writer.next_seq(), next);
    assert!(
        crypto_store::tape::list_segments(&active)?
            .iter()
            .all(|(_, p)| p.is_file())
    );
    let manifest = load_manifest_bounded(&owner.root, &owner.store, &owner.bounds)?;
    assert!(manifest.jobs.iter().all(|job| !job.state.is_published()));
    let tiny = ArchiveBounds {
        max_manifest_bytes: 1,
        ..owner.bounds.clone()
    };
    assert!(load_manifest_bounded(&owner.root, &owner.store, &tiny).is_err());
    let request = request(&active, &owner, &certificate)?;
    let mut original = fs::read(&request.sources[0])?;
    original.pop();
    let truncated = dir.path().join("truncated-owned-fixture.arrows");
    fs::write(&truncated, original)?;
    let eos_bounds = ArchiveBounds {
        max_copy_bytes: bounds.max_parquet_bytes_per_hour,
        ..owner.bounds.clone()
    };
    assert!(crypto_store::retention::compute_seal_bounded(&[truncated], &eos_bounds).is_err());
    Ok(())
}
