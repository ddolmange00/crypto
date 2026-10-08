//! Real typed checkpoint file, all native row families, and held-buffer refusal boundaries.
use super::*;
use crypto_domain::shadow::MarkSource;
use crypto_store::checkpoint::{CheckpointLimits, read_checkpoint, write_checkpoint};
use crypto_store::ledger::LockOwner;
use crypto_store::retention::{ByteSize, DecimalMilli};
use crypto_store::tape::TapePolicy;

const OPEN: i64 = 1_735_689_600_000_000; // 2025-01-01 UTC, M1 and M5 aligned.
const HUGE: i128 = 1_i128 << 100;
type TestResult = Result<(), Box<dyn std::error::Error>>;
mod read_control;

struct Plenty;
impl FreeSpaceProbe for Plenty {
    fn read_available_bytes(&self, _: &Path) -> std::io::Result<u64> {
        Ok(500 << 30)
    }
}

fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 100,
        max_string_bytes: 100_000,
    }
}

fn artifact_limits() -> CheckpointLimits {
    CheckpointLimits {
        max_file_bytes: 4 << 20,
        max_frame_bytes: 1 << 20,
        max_frame_uncompressed_bytes: 1 << 20,
        max_tokens: 100_000,
        max_text_bytes: 1 << 20,
        max_scalar_bytes: 4096,
        max_depth: 64,
        frame_rows: 128,
        frame_text_bytes: 4096,
    }
}

fn sink(root: &Path) -> Result<StoreRollupSink, LiveError> {
    StoreRollupSink::open(
        StoreSinkConfig {
            lake_root: root.join("uncreated-lake"),
            tape_root: root.join("tape"),
            producer: "native-buffer-test".into(),
            capture_id: "buffer-boot".into(),
            preflight: Preflight {
                min_free: ByteSize(10 << 30),
                write_multiplier: DecimalMilli(1500),
            },
            staging_zone: ZoneCap {
                zone: "Z7".into(),
                cap_bytes: 5 << 30,
            },
            tape: TapeOptions {
                owner: LockOwner::current("buffer-boot"),
                policy: TapePolicy::default(),
                zone: ZoneCap {
                    zone: "Z2".into(),
                    cap_bytes: 9 << 30,
                },
                sealed_through: 0,
            },
            window: Dur::HOUR,
        },
        &RecorderPolicy::initial(),
        Box::new(Plenty),
    )
}

fn fill(sink: &mut StoreRollupSink) -> Result<(), LiveError> {
    let available = OPEN + 61 * Dur::SECOND.0;
    sink.allocate_ingest_sequence(0, Ts(available))?;
    sink.record_bar(
        Symbol::BTC,
        BarRow {
            open_time_us: OPEN,
            revision: 0,
            available_at_us: available,
            open_e8: 100,
            high_e8: 110,
            low_e8: 90,
            close_e8: 105,
            volume_e8: HUGE,
            quote_volume_e8: Some(HUGE),
            trade_count: Some(1),
            taker_buy_volume_e8: Some(1),
            taker_buy_quote_volume_e8: Some(1),
        },
    )?;
    sink.record_mark(
        Symbol::BTC,
        MarkRow {
            open_time_us: OPEN,
            revision: 0,
            available_at_us: available,
            open_e8: 100,
            high_e8: 110,
            low_e8: 90,
            close_e8: 105,
            mark_source: MarkSource::MarkOfficial,
        },
    )?;
    sink.record_trade_minute(
        Symbol::BTC,
        TradeMinute {
            open_time: Ts(OPEN),
            available_at: Ts(available),
            taker_buy_volume: crypto_domain::num::Vol(HUGE),
            taker_sell_volume: crypto_domain::num::Vol(1),
            cvd: crypto_domain::num::Vol(HUGE - 1),
            agg_trade_count: 1,
            first_id: 10,
            last_id: 10,
        },
    )?;
    sink.record_open_interest(
        Symbol::BTC,
        OpenInterestRow {
            open_time_us: OPEN,
            revision: 0,
            available_at_us: available,
            sample_time_us: OPEN + Dur::SECOND.0,
            open_interest_e8: HUGE,
        },
    )?;
    sink.record_premium(
        Symbol::BTC,
        PremiumRow {
            open_time_us: OPEN,
            revision: 0,
            available_at_us: available,
            sample_time_us: OPEN + Dur::SECOND.0,
            mark_e8: 101,
            index_e8: 100,
            basis_e8: 1,
            last_funding_rate_e8: -1,
            next_funding_time_us: OPEN + 8 * Dur::HOUR.0,
            sample_source: MarkSource::MarkWs,
        },
    )?;
    sink.record_context(ContextRow::OpenInterestHist(
        Symbol::BTC,
        OpenInterestHistRow {
            open_time_us: OPEN,
            revision: 0,
            available_at_us: available,
            sum_open_interest_e8: HUGE,
        },
    ))?;
    sink.record_context(ContextRow::Positioning(
        Symbol::BTC,
        PositioningRow {
            open_time_us: OPEN,
            revision: 0,
            available_at_us: available,
            global_long_short_ratio_e8: 100_000_000,
            top_position_long_short_ratio_e8: 100_000_000,
        },
    ))?;
    sink.record_context(ContextRow::Funding(
        Symbol::BTC,
        FundingRow {
            open_time_us: OPEN,
            revision: 0,
            available_at_us: available,
            funding_time_us: OPEN + Dur::MINUTE.0,
            funding_interval_hours: 8,
            funding_rate_e8: -1,
        },
    ))?;
    sink.record_context(ContextRow::HlAssetCtx(
        Symbol::BTC,
        HlAssetCtxRow {
            open_time_us: OPEN,
            revision: 0,
            available_at_us: available,
            sample_time_us: OPEN + Dur::SECOND.0,
            open_interest_e8: HUGE,
            max_leverage: 40,
        },
    ))
}

#[test]
fn nine_native_buffers_roundtrip_through_actual_typed_arrow_checkpoint() -> TestResult {
    let dir = tempfile::tempdir()?;
    let mut sink = sink(dir.path())?;
    fill(&mut sink)?;
    let at = Ts(OPEN + 121 * Dur::SECOND.0);
    let saved = sink.capture_snapshot_checked(at, limits())?;
    assert!(!dir.path().join("uncreated-lake").exists());
    assert_eq!(saved.budget_usage()?.max_entries, 18);
    assert_eq!(saved.counters.jobs_staged, 0);
    assert_eq!(saved.counters.tape_records, 1);
    assert_eq!(saved.next_tape_seq, 2);
    assert_eq!(saved.bars[0].rows[0].volume_e8, HUGE);
    assert_eq!(saved.hl_asset_ctx[0].venue, Venue::Hyperliquid);
    let pointer = write_checkpoint(dir.path(), "checkpoint", &saved, artifact_limits())?;
    let decoded: StoreSinkSnapshot = read_checkpoint(dir.path(), &pointer, artifact_limits())?;
    assert_eq!(decoded, saved);
    let prepared = decoded.validate_checked(at, limits())?;
    assert_eq!(prepared.into_snapshot(), saved);
    assert_eq!(sink.capture_snapshot_checked(at, limits())?, saved);
    assert!(!dir.path().join("uncreated-lake").exists());
    Ok(())
}

#[test]
fn invalid_buffer_time_keys_venue_identity_and_combined_budget_refuse() -> TestResult {
    let dir = tempfile::tempdir()?;
    let mut sink = sink(dir.path())?;
    fill(&mut sink)?;
    let at = Ts(OPEN + 121 * Dur::SECOND.0);
    let saved = sink.capture_snapshot_checked(at, limits())?;
    let mut cases = Vec::new();
    let mut bad = saved.clone();
    let duplicate = bad.bars[0].rows[0].clone();
    bad.bars[0].rows.push(duplicate);
    cases.push(bad);
    let mut bad = saved.clone();
    bad.bars.push(bad.bars[0].clone());
    cases.push(bad);
    let mut bad = saved.clone();
    bad.marks[0].rows[0].available_at_us = at.0 + 1;
    cases.push(bad);
    let mut bad = saved.clone();
    bad.trades[0].rows[0].revision = 1;
    cases.push(bad);
    let mut bad = saved.clone();
    bad.open_interest[0].rows[0].available_at_us = OPEN;
    cases.push(bad);
    let mut bad = saved.clone();
    bad.premium[0].rows[0].sample_time_us = OPEN + Dur::MINUTE.0;
    cases.push(bad);
    let mut bad = saved.clone();
    bad.oi_hist[0].window.t1_us += 1;
    cases.push(bad);
    let mut bad = saved.clone();
    bad.positioning[0].rows[0].open_time_us += 1;
    cases.push(bad);
    let mut bad = saved.clone();
    bad.funding[0].rows[0].funding_interval_hours = 0;
    cases.push(bad);
    let mut bad = saved.clone();
    bad.hl_asset_ctx[0].venue = Venue::BinanceUm;
    cases.push(bad);
    let mut bad = saved.clone();
    bad.marks[0].schema = "different-stream".into();
    cases.push(bad);
    let mut bad = saved.clone();
    bad.producer.clear();
    cases.push(bad);
    let mut bad = saved.clone();
    bad.lake_root = PathBuf::from("relative");
    cases.push(bad);
    let mut bad = saved.clone();
    bad.tape_prefix.first_seq = 0;
    cases.push(bad);
    let mut bad = saved.clone();
    bad.next_tape_seq = 0;
    cases.push(bad);
    let mut bad = saved.clone();
    bad.counters.tape_records = 2;
    cases.push(bad);
    for bad in cases {
        assert!(bad.validate_checked(at, limits()).is_err());
    }
    assert!(
        saved
            .clone()
            .validate_checked(Ts(at.0 + 1), limits())
            .is_err()
    );
    let exact = saved.budget_usage()?;
    assert!(saved.clone().validate_checked(at, exact).is_ok());
    assert!(
        sink.capture_snapshot_checked(
            at,
            SnapshotLimits {
                max_entries: 17,
                ..exact
            }
        )
        .is_err()
    );
    assert!(
        sink.capture_snapshot_checked(
            at,
            SnapshotLimits {
                max_string_bytes: exact.max_string_bytes - 1,
                ..exact
            }
        )
        .is_err()
    );
    assert_eq!(sink.capture_snapshot_checked(at, limits())?, saved);
    Ok(())
}

#[test]
fn observed_statistics_before_minute_close_survive_checkpoint_without_early_availability()
-> TestResult {
    use crate::live::census::CensusSource;
    use crate::live::endpoint::RestEndpoint;
    use crate::live::normalize::MarketPayload;
    use crate::live::recorder::context::ContextRollups;
    use crypto_domain::num::Vol;

    let dir = tempfile::tempdir()?;
    let mut sink = sink(dir.path())?;
    let mut context = ContextRollups::default();
    let receipt = Ts(OPEN + 30 * Dur::SECOND.0);
    for row in context.apply(
        Symbol::BTC,
        CensusSource::Rest(RestEndpoint::OpenInterestHist5m),
        &MarketPayload::OpenInterestHist {
            at: Ts(OPEN),
            open_interest: Vol(100),
        },
        receipt,
    )? {
        sink.record_context(row)?;
    }
    let saved = sink.capture_snapshot_checked(receipt, limits())?;
    assert_eq!(
        saved.oi_hist[0].rows[0].available_at_us,
        OPEN + Dur::MINUTE.0
    );
    let file = write_checkpoint(dir.path(), "checkpoint", &saved, artifact_limits())?;
    let decoded: StoreSinkSnapshot = read_checkpoint(dir.path(), &file, artifact_limits())?;
    assert_eq!(
        decoded
            .clone()
            .validate_checked(receipt, limits())?
            .into_snapshot(),
        saved
    );
    // A later receipt, a not-yet-observed snapshot, and a closed-price row are not this case.
    let mut later = decoded.clone();
    later.oi_hist[0].rows[0].available_at_us += 1;
    assert!(later.validate_checked(receipt, limits()).is_err());
    let mut future = decoded;
    future.oi_hist[0].rows[0].open_time_us += 5 * Dur::MINUTE.0;
    future.oi_hist[0].rows[0].available_at_us += 5 * Dur::MINUTE.0;
    assert!(future.validate_checked(receipt, limits()).is_err());
    sink.record_mark(
        Symbol::BTC,
        MarkRow {
            open_time_us: OPEN,
            revision: 0,
            available_at_us: OPEN + Dur::MINUTE.0,
            open_e8: 100,
            high_e8: 100,
            low_e8: 100,
            close_e8: 100,
            mark_source: MarkSource::MarkOfficial,
        },
    )?;
    assert!(sink.capture_snapshot_checked(receipt, limits()).is_err());
    Ok(())
}

#[test]
fn all_published_row_families_recheckpoint_original_proofs_and_reject_changed_receipt() -> TestResult
{
    use crypto_store::lake::{LakeReadGuard, PublicationBudget, PublicationRequest};
    struct Allow;
    impl LakeReadGuard for Allow {
        fn validate_read(&self, _: Symbol, _: i64, _: i64) -> Result<(), String> {
            Ok(())
        }
    }
    let dir = tempfile::tempdir()?;
    let mut original = sink(dir.path())?;
    fill(&mut original)?;
    let at = Ts(OPEN + 121 * Dur::SECOND.0);
    let done = original.close(at)?;
    assert_eq!(done.rows_staged, 9);
    let lake = dir.path().join("uncreated-lake");
    let request = PublicationRequest {
        lake_root: &lake,
        window: StagingWindow {
            t0_us: OPEN,
            t1_us: OPEN + 2 * Dur::MINUTE.0,
        },
        cutoff_us: at.0,
        budget: PublicationBudget {
            max_rows: 100,
            max_files: 100,
            max_jobs: 100,
            max_bytes: 64 << 20,
        },
    };
    let history = PublicationHistory::load(&request, &Allow)?;
    let mut resumed = sink(dir.path())?;
    let mut core = crate::live::recorder::core::RecorderCore::new(
        crate::live::policy::LivePolicy::initial(),
        RecorderPolicy::initial(),
        Ts(OPEN),
    );
    core.prepare_transport_restart(at)?;
    resumed.reconcile_checkpoint_publications(&mut core, history, at, limits())?;
    assert_eq!(resumed.read_pending_trade_publications(), Some(1));
    let saved = resumed.capture_snapshot_checked(at, limits())?;
    let proof = &saved
        .reconciliation
        .as_ref()
        .ok_or("original publication proofs")?
        .history;
    let current = PublicationHistory::load(&request, &Allow)?;
    current.validate_checkpoint_history(proof)?;
    let replay = saved
        .reconciliation
        .as_ref()
        .ok_or("saved owners")?
        .replay
        .clone()
        .ok_or("saved trade obligations")?;
    let mut prepared = core.prepare_publication_reconciliation(&current, at, limits())?;
    prepared.adopt_checkpoint_replay(replay.clone(), &core, &current, at, limits())?;
    assert_eq!(
        core.apply_publication_reconciliation(prepared)
            .pending_count(),
        1
    );
    let mut native = core.capture_snapshot_checked(
        at,
        SnapshotLimits {
            max_entries: 1000,
            ..limits()
        },
    )?;
    replay.validate_native_checkpoint(&native)?;
    native.counters.trade_gaps += 1;
    assert!(replay.validate_native_checkpoint(&native).is_err());
    let pointer = write_checkpoint(dir.path(), "published-proof", &saved, artifact_limits())?;
    let decoded: StoreSinkSnapshot = read_checkpoint(dir.path(), &pointer, artifact_limits())?;
    assert_eq!(decoded, saved);
    decoded.clone().validate_checked(at, limits())?;
    // A serde_json::Value cannot retain the fixture's huge native i128. Serialize/deserialise the
    // typed DTO directly and change only the first original row receipt in its text representation.
    let text = serde_json::to_string(&decoded)?;
    let old_receipt = format!("\"available_at_us\":{}", OPEN + 61 * Dur::SECOND.0);
    let new_receipt = format!("\"available_at_us\":{}", OPEN + 62 * Dur::SECOND.0);
    assert!(text.contains(&old_receipt));
    let changed: StoreSinkSnapshot =
        serde_json::from_str(&text.replacen(&old_receipt, &new_receipt, 1))?;
    changed.clone().validate_checked(at, limits())?;
    assert!(
        current
            .validate_checkpoint_history(
                &changed
                    .reconciliation
                    .as_ref()
                    .ok_or("changed proof")?
                    .history
            )
            .is_err()
    );
    let exact = saved.budget_usage()?;
    assert!(
        resumed
            .capture_snapshot_checked(
                at,
                SnapshotLimits {
                    max_entries: exact.max_entries - 1,
                    ..exact
                }
            )
            .is_err()
    );
    assert_eq!(resumed.capture_snapshot_checked(at, limits())?, saved);
    Ok(())
}
