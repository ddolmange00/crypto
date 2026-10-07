//! Genuine unarchived catalogs do not require an unevidenced archive namespace.
use super::*;

fn unarchived_fixture(
    include_sealed_sources: bool,
) -> Result<(ColdFixture, PathBuf), Box<dyn Error>> {
    let dir = TempDir::new()?;
    let origin = dir.path().join("native");
    let active = origin.join("data/runtime_v3/tape");
    let sealed = origin.join("data/lake/tape");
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
    assert_eq!(unused, first + 1);
    let sealed_highwater = writer.reserved_ingest_end()?.ok_or("original lease")?;
    let sealed_prefix = writer.prefix()?;
    writer.close()?;
    let mut writer = TapeWriter::open_with_sealed(
        &active,
        &sealed,
        options(TapePolicy::default(), 9 * GIB),
        bounds.clone(),
    )?;
    let certificate = seal(&mut writer, &sealed, H12, &bounds)?;
    assert_eq!(certificate.prefix_after, sealed_prefix);
    let granted = writer.allocate_ingest_sequence(unused + 1, Ts(H13))?;
    assert_eq!(
        granted, sealed_highwater,
        "reopen burns the unused reservation"
    );
    writer.append(&[record(H13 + 1, granted)?])?;
    let highwater = writer.reserved_ingest_end()?.ok_or("suffix lease")?;
    assert!(
        highwater > granted + 1,
        "an unused suffix reservation remains"
    );
    let prefix = writer.prefix()?;
    let next = writer.next_seq();
    writer.close()?;

    let anchor = fs::canonicalize(&origin)?;
    let active = fs::canonicalize(active)?;
    let sealed = fs::canonicalize(sealed)?;
    let archive_owner = owner(&anchor.join("data/archive"), &bounds);
    assert!(
        !archive_owner.root.exists(),
        "producer never opens an archive owner"
    );
    let catalog_path = sealed.join(TAPE_CATALOG_FILE);
    let catalog: Value = serde_json::from_slice(&fs::read(&catalog_path)?)?;
    assert!(catalog.get("archive").is_none_or(Value::is_null));
    let reader = TapeReader::open_with_sealed(&active, &sealed, &bounds)?;
    let rows = reader.records().collect::<Result<Vec<_>, _>>()?;
    assert_eq!(rows.len(), 4, "two genuine leases and two native captures");
    assert!(
        reader
            .scan()?
            .iter()
            .all(|source| source.end == SegmentEnd::Terminated)
    );
    assert_eq!(physical_prefix(&rows)?, prefix);

    let root = dir.path().join("cold");
    fs::create_dir_all(root.join("kernel"))?;
    let mut receipt = ColdReplicaReceipt {
        format: COLD_REPLICA_FORMAT.into(),
        roots: vec![ColdReplicaRoot {
            origin_root: anchor.clone(),
            replica_path: "kernel".into(),
        }],
        files: Vec::new(),
    };
    for (id, path) in crypto_store::tape::list_segments(&active)? {
        if include_sealed_sources || !id.is_same_hour(&SegmentId::hour_of(Ts(H12))) {
            copy_cold_file(&mut receipt, &root, 0, &path)?;
        }
    }
    copy_cold_file(&mut receipt, &root, 0, &catalog_path)?;
    copy_cold_file(
        &mut receipt,
        &root,
        0,
        &fs::canonicalize(certificate.path(&sealed)?)?,
    )?;
    write_cold_receipt(&root, &receipt)?;
    assert!(anchor.starts_with(fs::canonicalize(dir.path())?));
    fs::rename(&anchor, dir.path().join("retained-original"))?;
    assert!(!anchor.exists());
    Ok((
        ColdFixture {
            dir,
            root,
            origins: vec![active, sealed],
            owner: archive_owner,
            bounds,
            receipt,
            rows,
            prefix,
            highwater,
            next,
        },
        anchor,
    ))
}

#[test]
fn cold_unarchived_reader_preserves_native_seq1_prefix_and_lease_without_archive_namespace()
-> TestResult {
    for include_sealed_sources in [false, true] {
        let (fixture, anchor) = unarchived_fixture(include_sealed_sources)?;
        let checked =
            read_checked_cold_origins(&fixture, &fixture.receipt, std::slice::from_ref(&anchor))?;
        assert!(
            checked.read_root(&fixture.owner.root).is_err(),
            "no archive namespace is evidenced or invented"
        );
        assert!(!fixture.root.join("kernel/data/archive").exists());
        assert!(fixture.origins.iter().all(|origin| !origin.exists()));
        let reader = cold_reader(&fixture, &checked)?;
        let restored = reader.records().collect::<Result<Vec<_>, _>>()?;
        assert_eq!(restored, fixture.rows);
        assert_eq!(restored.first().ok_or("seq1")?.tape_seq, 1);
        assert_eq!(restored.last().ok_or("EOF")?.tape_seq + 1, fixture.next);
        assert_eq!(physical_prefix(&restored)?, fixture.prefix);
        let leases = restored
            .iter()
            .map(|row| crypto_store::tape::decode_ingest_lease(&row.record))
            .collect::<Result<Vec<_>, _>>()?;
        assert_eq!(
            leases
                .into_iter()
                .flatten()
                .map(|lease| lease.end_exclusive)
                .max(),
            Some(fixture.highwater)
        );
        assert!(
            reader
                .scan()?
                .iter()
                .all(|source| source.end == SegmentEnd::Terminated)
        );
        assert_eq!(
            fs::read(checked.read_file(&fixture.origins[1].join(TAPE_CATALOG_FILE))?)?,
            fs::read(
                fixture
                    .dir
                    .path()
                    .join("retained-original/data/lake/tape")
                    .join(TAPE_CATALOG_FILE)
            )?,
            "original catalog bytes and owner identity remain unchanged"
        );
    }
    Ok(())
}

#[test]
fn cold_unarchived_reader_refuses_missing_genuine_catalog_instead_of_empty_fallback() -> TestResult
{
    let (fixture, anchor) = unarchived_fixture(false)?;
    let checked =
        read_checked_cold_origins(&fixture, &fixture.receipt, std::slice::from_ref(&anchor))?;
    let catalog = checked.read_file(&fixture.origins[1].join(TAPE_CATALOG_FILE))?;
    fs::rename(
        &catalog,
        fixture.dir.path().join("retained-cold-catalog.json"),
    )?;
    assert!(
        cold_reader(&fixture, &checked).is_err(),
        "earlier authenticated inventory cannot hide a missing catalog"
    );
    let mut receipt = fixture.receipt.clone();
    receipt
        .files
        .retain(|file| file.path != format!("data/lake/tape/{TAPE_CATALOG_FILE}"));
    let checked = read_checked_cold_origins(&fixture, &receipt, std::slice::from_ref(&anchor))?;
    assert!(
        checked.read_root(&fixture.origins[1]).is_ok(),
        "genuine sealed Parquet still authenticates its directory"
    );
    assert!(
        cold_reader(&fixture, &checked).is_err(),
        "an unreceipted catalog cannot initialize an empty layout"
    );
    Ok(())
}

#[test]
fn cold_unarchived_reader_keeps_genuine_archive_binding_missing_namespace_a_refusal() -> TestResult
{
    let fixture = cold_fixture()?;
    let catalog_path = fixture.root.join("sealed").join(TAPE_CATALOG_FILE);
    let original_catalog = fs::read(&catalog_path)?;
    let catalog: Value = serde_json::from_slice(&original_catalog)?;
    assert!(catalog.get("archive").is_some_and(Value::is_object));
    fs::rename(
        fixture.root.join("archive"),
        fixture.dir.path().join("retained-cold-archive"),
    )?;
    let mut receipt = fixture.receipt.clone();
    receipt.roots.truncate(2);
    receipt.files.retain(|file| file.root < 2);
    let checked = read_checked_cold_origins(&fixture, &receipt, &fixture.origins[..2])?;
    assert!(checked.read_root(&fixture.owner.root).is_err());
    assert!(
        cold_reader(&fixture, &checked).is_err(),
        "genuine Some binding still requires its original archive namespace"
    );
    assert_eq!(fs::read(catalog_path)?, original_catalog);
    Ok(())
}
