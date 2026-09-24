//! Ingest refusals: a listed part file that no longer matches its manifest record is never merged
//! (review L-02), an applied job_id whose staged files differ from the applied ones is refused
//! (L-16, `staged_digest`), and the lake zone cap of storage policy row f refuses before the
//! writer lock (L-04, ARCHITECTURE.md §3-0 DP-5).
use std::fs::{self, File};

use crypto_domain::symbol::{Symbol, Venue};
use crypto_store::lake::{
    BarRow, IngestRequest, LakeError, LakeRow, LakeStream, ZoneCap, execute_lake_ingest,
    load_lake_manifest, load_lake_schema, resolve_lake_path,
};

use crate::fixture::{
    FixedFreeSpace, GB, JAN_31, Job, Lake, MINUTE, NOW, TestResult, bars, part_files,
    test_preflight,
};

#[test]
fn a_changed_listed_file_refuses_the_next_ingest() -> TestResult {
    let lake = Lake::new()?;
    lake.ingest(&Job::bars(Symbol::BTC, "a").stage(&lake.lake, &[bars(JAN_31, 100)])?)?;
    let manifest_before = fs::read(lake.manifest_path())?;
    let part = resolve_lake_path(&lake.lake, &part_files(&lake.lake)?[0]);
    let mut bytes = fs::read(&part)?;
    let middle = bytes.len() / 2;
    bytes[middle] ^= 0x5a;
    fs::write(&part, &bytes)?;
    let dir = Job::bars(Symbol::BTC, "b").stage(&lake.lake, &[bars(JAN_31 + 50 * MINUTE, 100)])?;
    let result = lake.ingest(&dir);
    assert!(
        matches!(result, Err(LakeError::IntegrityMismatch { .. })),
        "{result:?}"
    );
    assert_eq!(fs::read(lake.manifest_path())?, manifest_before);
    assert!(dir.join("job.json").exists() && !dir.join(".inflight").exists());
    Ok(())
}

#[test]
fn an_applied_job_id_with_other_staged_bytes_is_refused() -> TestResult {
    let lake = Lake::new()?;
    let job = Job::bars(Symbol::BTC, "a");
    let rows = bars(JAN_31, 30);
    lake.ingest(&job.stage(&lake.lake, std::slice::from_ref(&rows))?)?;
    let manifest_before = fs::read(lake.manifest_path())?;
    // Same sources (same job_id) and rows, other staged bytes: ZSTD record-batch bodies.
    let schema = load_lake_schema(LakeStream::Bars1m)?;
    let batch = BarRow::build_batch(&rows, &schema.arrow_schema)?;
    let range = (30, JAN_31, JAN_31 + 29 * MINUTE);
    let dir = job.stage_batches(
        &lake.lake,
        &schema.arrow_schema,
        &[vec![batch]],
        &[range],
        true,
    )?;
    let result = lake.ingest(&dir);
    assert!(
        matches!(result, Err(LakeError::AppliedJobChanged { .. })),
        "{result:?}"
    );
    assert_eq!(fs::read(lake.manifest_path())?, manifest_before);
    assert!(dir.join("job.json").exists());
    Ok(())
}

#[test]
fn the_lake_zone_cap_refuses_before_the_writer_lock() -> TestResult {
    let lake = Lake::new()?;
    lake.ingest(&Job::bars(Symbol::BTC, "a").stage(&lake.lake, &[bars(JAN_31, 100)])?)?;
    let catalog_bytes: u64 = 1_000;
    fs::write(
        lake.lake.join("_catalog.duckdb"),
        vec![0u8; catalog_bytes as usize],
    )?;
    let dir = Job::bars(Symbol::BTC, "b").stage(&lake.lake, &[bars(JAN_31 + 100 * MINUTE, 50)])?;
    let listed: u64 = load_lake_manifest(&lake.manifest_path(), Venue::BinanceUm)?
        .manifest
        .series
        .iter()
        .flat_map(|series| &series.files)
        .map(|file| file.bytes.unsigned_abs())
        .sum();
    let planned = fs::metadata(dir.join("part-000000.arrows"))?.len();
    let needed = listed + catalog_bytes + planned;
    let request = |cap_bytes: u64| IngestRequest {
        lake_root: lake.lake.clone(),
        job_dir: dir.clone(),
        preflight: test_preflight(),
        zone_cap: ZoneCap {
            zone: "Z1".to_string(),
            cap_bytes,
        },
    };
    let plenty = FixedFreeSpace(500 * GB);
    let holder = File::create(lake.lake.join(".writer.lock"))?;
    holder.try_lock()?;
    let refused = execute_lake_ingest(&request(needed - 1), &plenty, NOW);
    assert!(
        matches!(refused, Err(LakeError::ZoneCapExceeded { lake_bytes, planned_bytes, .. })
            if lake_bytes == listed + catalog_bytes && planned_bytes == planned),
        "the cap is checked before the held lock: {refused:?}"
    );
    drop(holder);
    execute_lake_ingest(&request(needed), &plenty, NOW)?;
    Ok(())
}
