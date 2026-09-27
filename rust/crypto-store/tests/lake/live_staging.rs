//! Live capture staging (crypto_store::lake::live_staging; ARCHITECTURE.md §3-2 rows f · g ·
//! §3-3 R5 · R6 · R9 · §3-7 W4 · §5-3 live available_at = received_at): typed rows → a
//! RECEIVED_AT staging job that the unchanged `lake ingest` accepts.
use std::fs;

use crypto_domain::shadow::MarkSource;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_store::lake::{
    BarRow, LakeError, LakeReader, LakeRow, LiveStagingOutcome, LiveStagingRequest,
    OpenInterestRow, PremiumRow, RowRule, StagingWindow, TradeRow, ZoneCap, load_lake_manifest,
    load_staging_job, write_live_staging_job,
};
use crypto_store::ledger::Watermark;
use crypto_store::retention::RetentionError;

use crate::fixture::{
    AllowAll, AnyResult, FEB_01, FixedFreeSpace, GB, JAN_31, Job, LAG, Lake, MINUTE, NOW,
    TestResult, bar, bars, edit_job_json, test_preflight,
};

const PLENTY: FixedFreeSpace = FixedFreeSpace(500 * GB);
/// Irregular receipt delays (µs after the minute close): live available_at is not a formula.
const DELAYS: [i64; 3] = [120_000, 3_400_000, 61_000_000];

fn staging_zone() -> ZoneCap {
    ZoneCap {
        zone: "Z7".to_string(),
        cap_bytes: 5 * GB,
    }
}

fn request<'a>(
    lake: &'a Lake,
    zone: &'a ZoneCap,
    preflight: &'a crypto_store::retention::Preflight,
    watermark: Watermark,
) -> LiveStagingRequest<'a> {
    LiveStagingRequest {
        lake_root: &lake.lake,
        venue: Venue::BinanceUm,
        symbol: Symbol::BTC,
        window: StagingWindow {
            t0_us: FEB_01,
            t1_us: FEB_01 + 60 * MINUTE,
        },
        producer: "crypto-runtime record test",
        capture_id: "boot-test",
        created_at_us: NOW,
        watermark,
        preflight,
        staging_zone: zone,
    }
}

fn received(index: usize) -> i64 {
    let open = FEB_01 + index as i64 * MINUTE;
    open + MINUTE + DELAYS[index % DELAYS.len()]
}

fn trades() -> Vec<TradeRow> {
    (0..3)
        .map(|i| TradeRow {
            open_time_us: FEB_01 + i as i64 * MINUTE,
            revision: 0,
            available_at_us: received(i),
            taker_buy_volume_e8: 150_000_000,
            taker_sell_volume_e8: 50_000_000,
            cvd_e8: 100_000_000,
            agg_trade_count: 3,
            first_agg_trade_id: 10 + 3 * i as i64,
            last_agg_trade_id: 12 + 3 * i as i64,
        })
        .collect()
}

fn open_interest() -> Vec<OpenInterestRow> {
    (0..3)
        .map(|i| OpenInterestRow {
            open_time_us: FEB_01 + i as i64 * MINUTE,
            revision: 0,
            available_at_us: received(i),
            sample_time_us: FEB_01 + i as i64 * MINUTE + 59_000_000,
            open_interest_e8: 8_000_000_000_000 + i as i128,
        })
        .collect()
}

fn premiums() -> Vec<PremiumRow> {
    (0..3)
        .map(|i| PremiumRow {
            open_time_us: FEB_01 + i as i64 * MINUTE,
            revision: 0,
            available_at_us: received(i),
            sample_time_us: FEB_01 + i as i64 * MINUTE + 55_000_000,
            mark_e8: 6_500_000_000_000,
            index_e8: 6_499_000_000_000,
            basis_e8: 1_000_000_000,
            last_funding_rate_e8: 10_000,
            next_funding_time_us: FEB_01 + 8 * 60 * MINUTE,
            sample_source: MarkSource::MarkSampled,
        })
        .collect()
}

/// Stages `rows`, ingests the job, reads the series back at a decision time after every receipt.
fn stage_ingest_read<R: LakeRow>(lake: &Lake, rows: &[R]) -> AnyResult<Vec<R>> {
    let zone = staging_zone();
    let preflight = test_preflight();
    let outcome = write_live_staging_job(
        &request(lake, &zone, &preflight, Watermark::W0),
        rows,
        &PLENTY,
    )?;
    let LiveStagingOutcome::Staged { job_dir, .. } = outcome else {
        return Err("expected a new job".into());
    };
    lake.ingest(&job_dir)?;
    assert!(!job_dir.exists(), "ingest removes the applied job");
    let reader = LakeReader::open(&lake.lake, Venue::BinanceUm, &AllowAll)?;
    let read = reader.read_rows::<R>(Symbol::BTC, FEB_01, FEB_01 + 60 * MINUTE, NOW)?;
    Ok(read.rows)
}

#[test]
fn live_rows_of_every_new_stream_are_staged_ingested_and_read_back_unchanged() -> TestResult {
    let lake = Lake::new()?;
    assert_eq!(stage_ingest_read(&lake, &trades())?, trades());
    assert_eq!(stage_ingest_read(&lake, &open_interest())?, open_interest());
    assert_eq!(stage_ingest_read(&lake, &premiums())?, premiums());
    // A receipt later than the decision time is not visible (PIT on the live available_at).
    let reader = LakeReader::open(&lake.lake, Venue::BinanceUm, &AllowAll)?;
    let early =
        reader.read_rows::<TradeRow>(Symbol::BTC, FEB_01, FEB_01 + 3 * MINUTE, received(1))?;
    assert_eq!(early.rows.len(), 2);
    Ok(())
}

#[test]
fn a_live_job_extends_a_historical_series_and_keeps_its_publish_lag() -> TestResult {
    let lake = Lake::new()?;
    let history =
        Job::bars(Symbol::BTC, "BTCUSDT-1m-2024-01").stage(&lake.lake, &[bars(JAN_31, 10)])?;
    lake.ingest(&history)?;
    let live: Vec<BarRow> = (0..3)
        .map(|i| BarRow {
            available_at_us: received(i),
            ..bar(FEB_01 + i as i64 * MINUTE, 0)
        })
        .collect();
    assert_eq!(stage_ingest_read(&lake, &live)?, live);
    let manifest = load_lake_manifest(&lake.manifest_path(), Venue::BinanceUm)?.manifest;
    let series = manifest.series.first().ok_or("series")?;
    assert_eq!(series.publish_lag_us, LAG);
    assert_eq!(series.rows, 13);
    assert!(
        series
            .sources
            .iter()
            .any(|s| s.uri == "capture:binance_um/bars_1m")
    );
    Ok(())
}

#[test]
fn staging_refusals_leave_no_job() -> TestResult {
    let lake = Lake::new()?;
    let zone = staging_zone();
    let preflight = test_preflight();
    let rows = trades();
    let stop = write_live_staging_job(
        &request(&lake, &zone, &preflight, Watermark::W4),
        &rows,
        &PLENTY,
    );
    assert!(
        matches!(stop, Err(LakeError::WatermarkStop { .. })),
        "{stop:?}"
    );
    let short = write_live_staging_job(
        &request(&lake, &zone, &preflight, Watermark::W1),
        &rows,
        &FixedFreeSpace(9 * GB),
    );
    assert!(
        matches!(
            short,
            Err(LakeError::Retention(
                RetentionError::InsufficientSpace { .. }
            ))
        ),
        "{short:?}"
    );
    let tiny = ZoneCap {
        zone: "Z7".to_string(),
        cap_bytes: 64,
    };
    let full = write_live_staging_job(
        &request(&lake, &tiny, &preflight, Watermark::W0),
        &rows,
        &PLENTY,
    );
    assert!(
        matches!(full, Err(LakeError::StagingZoneFull { .. })),
        "{full:?}"
    );
    let mut early = rows.clone();
    early[1].available_at_us = early[1].open_time_us + MINUTE - 1;
    let before_close = write_live_staging_job(
        &request(&lake, &zone, &preflight, Watermark::W0),
        &early,
        &PLENTY,
    );
    assert!(
        matches!(
            before_close,
            Err(LakeError::RowRule {
                rule: RowRule::AvailableAfterClose,
                ..
            })
        ),
        "{before_close:?}"
    );
    let mut broken = rows.clone();
    broken[0].cvd_e8 += 1;
    let value = write_live_staging_job(
        &request(&lake, &zone, &preflight, Watermark::W0),
        &broken,
        &PLENTY,
    );
    assert!(
        matches!(
            value,
            Err(LakeError::RowRule {
                rule: RowRule::CvdIsDelta,
                ..
            })
        ),
        "{value:?}"
    );
    assert!(!lake.lake.join("_staging").exists(), "nothing was staged");
    Ok(())
}

#[test]
fn the_same_rows_stage_once_and_a_capture_source_cannot_skip_the_publish_lag() -> TestResult {
    let lake = Lake::new()?;
    let zone = staging_zone();
    let preflight = test_preflight();
    let req = request(&lake, &zone, &preflight, Watermark::W0);
    let first = write_live_staging_job(&req, &trades(), &PLENTY)?;
    let again = write_live_staging_job(&req, &trades(), &PLENTY)?;
    let (
        LiveStagingOutcome::Staged {
            job_id, job_dir, ..
        },
        LiveStagingOutcome::AlreadyStaged { job_id: same, .. },
    ) = (first, again)
    else {
        return Err("expected Staged then AlreadyStaged".into());
    };
    assert_eq!(job_id, same);
    // A historical (Python) job may not claim RECEIVED_AT with an archive source.
    let history =
        Job::bars(Symbol::ETH, "ETHUSDT-1m-2024-01").stage(&lake.lake, &[bars(JAN_31, 3)])?;
    edit_job_json(&history, |job| {
        job["available_at_rule"] = "RECEIVED_AT".into()
    })?;
    let refused = load_staging_job(&history);
    assert!(
        matches!(&refused, Err(LakeError::JobInvalid { field, .. }) if field == "publish_lag_us"),
        "{refused:?}"
    );
    // The staged live job names its rule and single capture source.
    let job: serde_json::Value = serde_json::from_slice(&fs::read(job_dir.join("job.json"))?)?;
    assert_eq!(job["available_at_rule"], "RECEIVED_AT");
    assert_eq!(job["sources"][0]["uri"], "capture:binance_um/trades_1m");
    Ok(())
}

#[test]
fn a_live_row_available_after_the_job_was_written_is_refused() -> TestResult {
    let lake = Lake::new()?;
    let zone = staging_zone();
    let preflight = test_preflight();
    let mut req = request(&lake, &zone, &preflight, Watermark::W0);
    let rows = trades();
    // The job claims to be written before its last row was received.
    req.created_at_us = rows[2].available_at_us - 1;
    let refused = write_live_staging_job(&req, &rows, &PLENTY);
    assert!(
        matches!(
            refused,
            Err(LakeError::RowRule {
                rule: RowRule::AvailableBeforeStaging,
                ..
            })
        ),
        "{refused:?}"
    );
    assert!(!lake.lake.join("_staging").exists(), "nothing was staged");
    Ok(())
}
