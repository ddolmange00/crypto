//! Actual immutable lake/staging publication history; fixture files only.
#[path = "publication/empty.rs"]
mod empty;
#[path = "publication/read_control.rs"]
mod read_control;
use crate::fixture::{
    AllowAll, AnyResult, DenyWindow, FEB_01, FixedFreeSpace, GB, Job, Lake, MINUTE, NOW,
    TestResult, bar, mark, part_files, test_preflight,
};
use crypto_domain::{
    shadow::MarkSource,
    symbol::{Symbol, Venue},
};
use crypto_store::lake::{
    BarRow, LakeRow, LiveStagingOutcome, LiveStagingRequest, MarkRow, PublicationBudget,
    PublicationDisposition, PublicationHistory, PublicationRequest, StagingWindow, TradeRow,
    ZoneCap, resolve_lake_path, write_live_staging_job,
};
use crypto_store::ledger::Watermark;
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
};

fn budget() -> PublicationBudget {
    PublicationBudget {
        max_rows: 100,
        max_files: 100,
        max_jobs: 100,
        max_bytes: 64 << 20,
    }
}
fn request(lake: &Lake) -> PublicationRequest<'_> {
    PublicationRequest {
        lake_root: &lake.lake,
        window: StagingWindow {
            t0_us: FEB_01,
            t1_us: FEB_01 + 60 * MINUTE,
        },
        cutoff_us: NOW,
        budget: budget(),
    }
}
fn stage<R: LakeRow>(lake: &Lake, rows: &[R]) -> AnyResult<PathBuf> {
    stage_as(lake, rows, "publication-test")
}
fn stage_as<R: LakeRow>(lake: &Lake, rows: &[R], capture_id: &str) -> AnyResult<PathBuf> {
    let preflight = test_preflight();
    let zone = ZoneCap {
        zone: "Z7".into(),
        cap_bytes: GB,
    };
    let outcome = write_live_staging_job(
        &LiveStagingRequest {
            lake_root: &lake.lake,
            venue: if R::STREAM == crypto_store::lake::LakeStream::HlAssetCtx1m {
                Venue::Hyperliquid
            } else {
                Venue::BinanceUm
            },
            symbol: Symbol::BTC,
            window: StagingWindow {
                t0_us: FEB_01,
                t1_us: FEB_01 + 60 * MINUTE,
            },
            producer: "publication fixture",
            capture_id,
            created_at_us: NOW,
            watermark: Watermark::W0,
            preflight: &preflight,
            staging_zone: &zone,
        },
        rows,
        &FixedFreeSpace(500 * GB),
    )?;
    match outcome {
        LiveStagingOutcome::Staged { job_dir, .. } => Ok(job_dir),
        _ => Err("expected new staging job".into()),
    }
}
struct Fixture {
    lake: Lake,
    bar: BarRow,
    mark: MarkRow,
    trade: TradeRow,
    mark_job: PathBuf,
}
fn fixture() -> AnyResult<Fixture> {
    let lake = Lake::new()?;
    let bar = bar(FEB_01, 0);
    lake.ingest(
        &Job::bars(Symbol::BTC, "publication-bars").stage(&lake.lake, &[vec![bar.clone()]])?,
    )?;
    let mark = mark(FEB_01, 0);
    let trade = TradeRow {
        open_time_us: FEB_01,
        revision: 0,
        available_at_us: bar.available_at_us,
        taker_buy_volume_e8: 150_000_000,
        taker_sell_volume_e8: 50_000_000,
        cvd_e8: 100_000_000,
        agg_trade_count: 3,
        first_agg_trade_id: 10,
        last_agg_trade_id: 12,
    };
    let mark_job = stage(&lake, std::slice::from_ref(&mark))?;
    stage(&lake, std::slice::from_ref(&trade))?;
    Ok(Fixture {
        lake,
        bar,
        mark,
        trade,
        mark_job,
    })
}
fn files(root: &Path) -> AnyResult<BTreeMap<PathBuf, Vec<u8>>> {
    fn visit(root: &Path, out: &mut BTreeMap<PathBuf, Vec<u8>>) -> std::io::Result<()> {
        for entry in fs::read_dir(root)? {
            let path = entry?.path();
            if path.is_dir() {
                visit(&path, out)?;
            } else {
                out.insert(path.clone(), fs::read(path)?);
            }
        }
        Ok(())
    }
    let mut out = BTreeMap::new();
    visit(root, &mut out)?;
    Ok(out)
}

#[test]
fn original_publications_ignore_download_and_compaction_caches_but_refuse_unmarked_jobs()
-> TestResult {
    let f = fixture()?;
    let staging = f.lake.lake.join("_staging");
    let downloads = staging.join("_download/binance_um");
    let compaction = staging.join(".compact");
    fs::create_dir_all(&downloads)?;
    fs::create_dir_all(&compaction)?;
    fs::write(downloads.join("source.zip"), b"original archive cache")?;
    fs::write(staging.join("_download/job.json"), b"not a staging job")?;
    fs::write(compaction.join("part-inflight.parquet"), b"inflight only")?;
    let before = files(&f.lake.lake)?;
    let history = PublicationHistory::load(&request(&f.lake), &AllowAll)?;
    assert_eq!(
        history.read_mark(Symbol::BTC, f.mark.open_time_us),
        Some(&f.mark)
    );
    assert_eq!(
        history.assess_buffered_bar(Symbol::BTC, &f.bar)?,
        PublicationDisposition::AlreadyPublished
    );
    assert_eq!(
        history.assess_mark(Symbol::BTC, &f.mark)?,
        PublicationDisposition::AlreadyPublished
    );
    let mut changed = f.mark.clone();
    changed.close_e8 += 1;
    assert!(history.assess_mark(Symbol::BTC, &changed).is_err());
    let mut bounded = request(&f.lake);
    bounded.budget.max_jobs = 0;
    assert!(PublicationHistory::load(&bounded, &AllowAll).is_err());
    let guard = DenyWindow {
        symbol: Symbol::BTC,
        t0: FEB_01,
        t1: FEB_01 + MINUTE,
    };
    assert!(PublicationHistory::load(&request(&f.lake), &guard).is_err());
    assert_eq!(files(&f.lake.lake)?, before);
    // Ordinary unfinished/forged jobs retain their original fail-closed metadata contract.
    fs::create_dir(staging.join("unmarked-recovery"))?;
    let originals = files(&f.lake.lake)?;
    assert!(PublicationHistory::load(&request(&f.lake), &AllowAll).is_err());
    assert_eq!(files(&f.lake.lake)?, originals);
    Ok(())
}

#[test]
fn mixed_ingested_and_staged_publications_keep_exact_identity_and_original_receipt() -> TestResult {
    let f = fixture()?;
    let before = files(&f.lake.lake)?;
    let history = PublicationHistory::load(&request(&f.lake), &AllowAll)?;
    let mut bar = f.bar.clone();
    let mut mark = f.mark.clone();
    let mut trade = f.trade.clone();
    bar.available_at_us += MINUTE;
    mark.available_at_us += MINUTE;
    trade.available_at_us += MINUTE;
    assert!(matches!(
        history.assess_bar(Symbol::BTC, &bar)?,
        PublicationDisposition::AlreadyPublished
    ));
    assert!(matches!(
        history.assess_mark(Symbol::BTC, &mark)?,
        PublicationDisposition::AlreadyPublished
    ));
    assert!(matches!(
        history.assess_trade(Symbol::BTC, &trade)?,
        PublicationDisposition::AlreadyPublished
    ));
    bar.close_e8 += 1;
    assert!(history.assess_bar(Symbol::BTC, &bar).is_err());
    mark.mark_source = MarkSource::MarkWs;
    assert!(history.assess_mark(Symbol::BTC, &mark).is_err());
    trade.first_agg_trade_id += 1;
    trade.last_agg_trade_id += 1;
    assert!(history.assess_trade(Symbol::BTC, &trade).is_err());
    let mut early = f.bar.clone();
    early.available_at_us -= 1;
    assert!(history.assess_bar(Symbol::BTC, &early).is_err());
    assert!(history.assess_bar(Symbol::ETH, &f.bar).is_err());
    assert!(
        history
            .assess_bar(Symbol::BTC, &crate::fixture::bar(FEB_01 + MINUTE, 0))
            .is_err()
    );
    assert!(
        history
            .assess_bar(Symbol::BTC, &crate::fixture::bar(FEB_01 - MINUTE, 0))
            .is_err()
    );
    assert!(matches!(
        history.assess_bar(Symbol::BTC, &crate::fixture::bar(FEB_01 + 60 * MINUTE, 0))?,
        PublicationDisposition::New
    ));
    assert_eq!(
        files(&f.lake.lake)?,
        before,
        "history loading/assessment never publishes or edits files"
    );
    Ok(())
}

#[test]
fn publication_guard_cutoff_and_each_import_budget_refuse_real_fixture() -> TestResult {
    let f = fixture()?;
    let before = files(&f.lake.lake)?;
    let guard = DenyWindow {
        symbol: Symbol::BTC,
        t0: FEB_01,
        t1: FEB_01 + MINUTE,
    };
    assert!(PublicationHistory::load(&request(&f.lake), &guard).is_err());
    let mut early = request(&f.lake);
    early.window.t1_us = FEB_01 + MINUTE;
    early.cutoff_us = f.bar.available_at_us - 1;
    let invisible = PublicationHistory::load(&early, &AllowAll)?;
    assert!(invisible.assess_bar(Symbol::BTC, &f.bar).is_err());
    assert!(invisible.assess_mark(Symbol::BTC, &f.mark).is_err());
    assert!(invisible.assess_trade(Symbol::BTC, &f.trade).is_err());
    // Lake and staging both preserve original row availability; later job publication is not
    // falsely claimed to have existed at this cutoff. We authenticate files existing now.
    early.cutoff_us = f.bar.available_at_us;
    let visible = PublicationHistory::load(&early, &AllowAll)?;
    assert_eq!(
        visible.assess_bar(Symbol::BTC, &f.bar)?,
        PublicationDisposition::AlreadyPublished
    );
    assert_eq!(
        visible.assess_mark(Symbol::BTC, &f.mark)?,
        PublicationDisposition::AlreadyPublished
    );
    assert_eq!(
        visible.assess_trade(Symbol::BTC, &f.trade)?,
        PublicationDisposition::AlreadyPublished
    );
    for case in 0..4 {
        let mut bounded = request(&f.lake);
        match case {
            0 => bounded.budget.max_rows = 2,
            1 => bounded.budget.max_files = 1,
            2 => bounded.budget.max_jobs = 1,
            _ => bounded.budget.max_bytes = 1,
        }
        assert!(
            PublicationHistory::load(&bounded, &AllowAll).is_err(),
            "budget case {case}"
        );
    }
    assert_eq!(files(&f.lake.lake)?, before);
    Ok(())
}

#[test]
fn actual_listed_part_and_staged_arrow_byte_corruption_refuse_history() -> TestResult {
    for staged in [false, true] {
        let f = fixture()?;
        let path = if staged {
            f.mark_job.join("part-000000.arrows")
        } else {
            resolve_lake_path(&f.lake.lake, &part_files(&f.lake.lake)?[0])
        };
        let mut bytes = fs::read(&path)?;
        let middle = bytes.len() / 2;
        bytes[middle] ^= 0x5a;
        fs::write(&path, &bytes)?;
        let changed = files(&f.lake.lake)?;
        assert!(
            PublicationHistory::load(&request(&f.lake), &AllowAll).is_err(),
            "staged={staged}"
        );
        assert_eq!(
            files(&f.lake.lake)?,
            changed,
            "refusal does not repair evidence"
        );
    }
    Ok(())
}

#[test]
fn all_nine_buffer_families_require_exact_original_receipt_across_lake_and_staging() -> TestResult {
    use crypto_store::lake::{
        FundingRow, HlAssetCtxRow, OpenInterestHistRow, OpenInterestRow, PositioningRow, PremiumRow,
    };
    let lake = Lake::new()?;
    let available = FEB_01 + 2 * MINUTE;
    let wide = 1_i128 << 80;
    let mut bar = bar(FEB_01, 0);
    bar.available_at_us = available;
    let mut mark = mark(FEB_01, 0);
    mark.available_at_us = available;
    let trade = TradeRow {
        open_time_us: FEB_01,
        revision: 0,
        available_at_us: available,
        taker_buy_volume_e8: wide,
        taker_sell_volume_e8: wide / 2,
        cvd_e8: wide / 2,
        agg_trade_count: 3,
        first_agg_trade_id: 10,
        last_agg_trade_id: 12,
    };
    let oi = OpenInterestRow {
        open_time_us: FEB_01,
        revision: 0,
        available_at_us: available,
        sample_time_us: FEB_01 + 1_000_000,
        open_interest_e8: wide,
    };
    let premium = PremiumRow {
        open_time_us: FEB_01,
        revision: 0,
        available_at_us: available,
        sample_time_us: FEB_01 + 1_000_000,
        mark_e8: 100_000_000,
        index_e8: 99_000_000,
        basis_e8: 1_000_000,
        last_funding_rate_e8: 100,
        next_funding_time_us: FEB_01 + 8 * 60 * MINUTE,
        sample_source: MarkSource::MarkSampled,
    };
    let oi_hist = OpenInterestHistRow {
        open_time_us: FEB_01,
        revision: 0,
        available_at_us: available,
        sum_open_interest_e8: wide,
    };
    let positioning = PositioningRow {
        open_time_us: FEB_01,
        revision: 0,
        available_at_us: available,
        global_long_short_ratio_e8: 100_000_000,
        top_position_long_short_ratio_e8: 150_000_000,
    };
    let funding = FundingRow {
        open_time_us: FEB_01,
        revision: 0,
        available_at_us: available,
        funding_time_us: FEB_01 + MINUTE,
        funding_interval_hours: 8,
        funding_rate_e8: -100,
    };
    let hl = HlAssetCtxRow {
        open_time_us: FEB_01,
        revision: 0,
        available_at_us: available,
        sample_time_us: FEB_01 + 1_000_000,
        open_interest_e8: wide,
        max_leverage: 40,
    };
    let empty = PublicationHistory::load(&request(&lake), &AllowAll)?;
    assert_eq!(
        empty.assess_buffered_trade(Symbol::BTC, &trade)?,
        PublicationDisposition::New
    );
    let bar_job = stage(&lake, std::slice::from_ref(&bar))?;
    lake.ingest(&bar_job)?;
    stage(&lake, std::slice::from_ref(&mark))?;
    stage(&lake, std::slice::from_ref(&trade))?;
    // A later original publication may contain a superset of the checkpoint buffer rows.
    let mut later_oi = oi.clone();
    later_oi.open_time_us += MINUTE;
    later_oi.sample_time_us += MINUTE;
    stage(&lake, &[oi.clone(), later_oi])?;
    stage(&lake, std::slice::from_ref(&premium))?;
    stage(&lake, std::slice::from_ref(&oi_hist))?;
    stage(&lake, std::slice::from_ref(&positioning))?;
    stage(&lake, std::slice::from_ref(&funding))?;
    let hl_job = stage(&lake, std::slice::from_ref(&hl))?;
    lake.ingest(&hl_job)?;
    let history = PublicationHistory::load(&request(&lake), &AllowAll)?;
    macro_rules! exact {
        ($method:ident, $row:ident) => {{
            assert_eq!(
                history.$method(Symbol::BTC, &$row)?,
                PublicationDisposition::AlreadyPublished
            );
            let mut changed = $row.clone();
            changed.available_at_us += 1;
            assert!(
                history.$method(Symbol::BTC, &changed).is_err(),
                "buffer receipt is immutable"
            );
        }};
    }
    exact!(assess_buffered_bar, bar);
    exact!(assess_buffered_mark, mark);
    exact!(assess_buffered_trade, trade);
    exact!(assess_buffered_open_interest, oi);
    exact!(assess_buffered_premium, premium);
    exact!(assess_buffered_oi_hist, oi_hist);
    exact!(assess_buffered_positioning, positioning);
    exact!(assess_buffered_funding, funding);
    exact!(assess_buffered_hl_asset_ctx, hl);
    let mut unpublished = oi;
    unpublished.open_time_us += 3 * MINUTE;
    unpublished.sample_time_us += 3 * MINUTE;
    unpublished.available_at_us += 3 * MINUTE;
    assert_eq!(
        history.assess_buffered_open_interest(Symbol::BTC, &unpublished)?,
        PublicationDisposition::New
    );
    let mut wrong = trade;
    wrong.taker_buy_volume_e8 += 1;
    wrong.cvd_e8 += 1;
    assert!(history.assess_buffered_trade(Symbol::BTC, &wrong).is_err());
    Ok(())
}

#[test]
fn a_capture_reads_only_its_own_staged_originals_beside_another_runs_different_one() -> TestResult {
    // Another run's pending staging job may hold a different original for the same minute
    // (2026-10-07: a 15:41 run's live marks vs a later run's backfilled marks).
    let lake = Lake::new()?;
    let mut ours = bar(FEB_01, 0);
    ours.available_at_us = FEB_01 + 2 * MINUTE;
    let mut theirs = ours.clone();
    theirs.close_e8 += 1;
    stage_as(&lake, std::slice::from_ref(&theirs), "resident-other")?;
    stage_as(&lake, std::slice::from_ref(&ours), "resident-ours")?;
    assert!(
        PublicationHistory::load(&request(&lake), &AllowAll).is_err(),
        "all staging together still refuses two different originals"
    );
    let history =
        PublicationHistory::load_for_capture(&request(&lake), &AllowAll, "resident-ours", 0)?;
    assert_eq!(
        history.assess_buffered_bar(Symbol::BTC, &ours)?,
        PublicationDisposition::AlreadyPublished
    );
    assert!(history.assess_buffered_bar(Symbol::BTC, &theirs).is_err());
    let none = PublicationHistory::load_for_capture(&request(&lake), &AllowAll, "resident-new", 0)?;
    assert_eq!(
        none.assess_buffered_bar(Symbol::BTC, &ours)?,
        PublicationDisposition::New
    );
    Ok(())
}

#[test]
fn an_earlier_genesis_of_the_same_capture_is_not_this_lineages_publication() -> TestResult {
    // Same deterministic capture id, two geneses: the earlier one's job predates this lineage.
    let lake = Lake::new()?;
    let mut ours = bar(FEB_01, 0);
    ours.available_at_us = FEB_01 + 2 * MINUTE;
    let mut earlier = ours.clone();
    earlier.close_e8 += 1;
    stage_as(&lake, std::slice::from_ref(&earlier), "resident-same")?;
    assert!(
        PublicationHistory::load_for_capture(&request(&lake), &AllowAll, "resident-same", NOW + 1)?
            .assess_buffered_bar(Symbol::BTC, &ours)?
            == PublicationDisposition::New,
        "a job created before the lineage began is not its evidence"
    );
    assert!(
        PublicationHistory::load_for_capture(&request(&lake), &AllowAll, "resident-same", NOW)?
            .assess_buffered_bar(Symbol::BTC, &ours)
            .is_err(),
        "a job created at/after the lineage start is its evidence and differs"
    );
    Ok(())
}
