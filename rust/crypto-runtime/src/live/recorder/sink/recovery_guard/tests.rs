//! Exact held authority, finite quarantine and native coverage release against a real empty lake.
use super::*;
use std::path::Path;

use crypto_domain::num::{Px, Vol};
use crypto_domain::shadow::MarkSource;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_store::lake::{
    LakeReadGuard, PublicationBudget, PublicationHistory, PublicationRequest,
};
use crypto_store::ledger::LockOwner;
use crypto_store::retention::{ByteSize, DecimalMilli};
use crypto_store::tape::TapePolicy;

use crate::live::census::CensusSource;
use crate::live::endpoint::{PublicRestRequest, RestEndpoint};
use crate::live::ingest::{AggTradePageReceipt, AggTradePollReceipt, IngestInput};
use crate::live::normalize::MarketPayload;
use crate::live::normalize::rest::decode_rest_body;
use crate::live::policy::LivePolicy;
use crate::live::recorder::context::ContextRollups;
use crate::live::recorder::core::RecorderCore;
use crate::live::rollup::MarkMinuteBuilder;

const START: i64 = 1_735_689_600_000_000;
type TestResult = Result<(), Box<dyn std::error::Error>>;

fn at(seconds: i64) -> Ts {
    Ts(START + seconds * Dur::SECOND.0)
}

struct Allow;
impl LakeReadGuard for Allow {
    fn validate_read(&self, _: Symbol, _: i64, _: i64) -> Result<(), String> {
        Ok(())
    }
}
struct Plenty;
impl FreeSpaceProbe for Plenty {
    fn read_available_bytes(&self, _: &Path) -> std::io::Result<u64> {
        Ok(500 << 30)
    }
}

fn guarded_sink(
    root: &Path,
    held: BTreeMap<(Symbol, Ts), MarkRow>,
    cap: usize,
) -> Result<StoreRollupSink, Box<dyn std::error::Error>> {
    let lake = root.join("lake");
    std::fs::create_dir(&lake)?;
    let history = PublicationHistory::load(
        &PublicationRequest {
            lake_root: &lake,
            window: StagingWindow {
                t0_us: at(0).0,
                t1_us: at(180).0,
            },
            cutoff_us: at(180).0,
            budget: PublicationBudget {
                max_rows: 10,
                max_files: 10,
                max_jobs: 10,
                max_bytes: 1 << 20,
            },
        },
        &Allow,
    )?;
    assert!(history.read_mark(Symbol::BTC, at(60).0).is_none());
    let mut sink = StoreRollupSink::open(
        StoreSinkConfig {
            lake_root: lake,
            tape_root: root.join("tape"),
            producer: "recovery-guard-test".into(),
            capture_id: "guard-boot".into(),
            preflight: Preflight {
                min_free: ByteSize(10 << 30),
                write_multiplier: DecimalMilli(1500),
            },
            staging_zone: ZoneCap {
                zone: "Z7".into(),
                cap_bytes: 5 << 30,
            },
            tape: TapeOptions {
                owner: LockOwner::current("guard-boot"),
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
    )?;
    sink.reconcile_publications(history)?;
    sink.recovery = Some(RecoveryPublications::new(held, cap)?);
    Ok(sink)
}

fn held_mark() -> Result<MarkRow, LiveError> {
    let mut builder = MarkMinuteBuilder::new(MarkSource::MarkWs);
    assert!(builder.record_sample(at(0), Px(100), at(0))?.is_none());
    assert!(builder.record_sample(at(60), Px(100), at(60))?.is_none());
    builder
        .record_sample(at(120), Px(100), at(120))?
        .ok_or_else(|| sink_error("native held minute missing"))
}

fn trade(seconds: i64, id: u64) -> TradeMinute {
    TradeMinute {
        open_time: at(seconds),
        available_at: at(seconds + 61),
        taker_buy_volume: Vol(2),
        taker_sell_volume: Vol(1),
        cvd: Vol(1),
        agg_trade_count: 1,
        first_id: id,
        last_id: id,
    }
}

#[test]
fn native_r1_requires_original_symbol_cursor_and_postboot_receipt() -> TestResult {
    let directory = tempfile::tempdir()?;
    let mut sink = guarded_sink(directory.path(), BTreeMap::new(), 10)?;
    let row = BarRow {
        open_time_us: at(60).0,
        revision: 0,
        available_at_us: at(181).0,
        open_e8: 100,
        high_e8: 102,
        low_e8: 99,
        close_e8: 101,
        volume_e8: 10,
        quote_volume_e8: Some(1000),
        trade_count: Some(1),
        taker_buy_volume_e8: Some(2),
        taker_buy_quote_volume_e8: Some(200),
    };
    let before = sink.counters.clone();
    let prefix = sink.tape.prefix()?;
    let error = sink
        .record_bar(Symbol::BTC, row.clone())
        .unwrap_err()
        .to_string();
    assert!(error.contains("historical publication evidence unavailable"));
    assert!(error.contains("stream=bars_1m symbol=BTC"));
    for floor in [
        None,
        Some((Symbol::ETH, at(60))),
        Some((Symbol::BTC, at(120))),
    ] {
        assert!(
            sink.record_native_recovery_bar(Symbol::BTC, row.clone(), floor)
                .is_err()
        );
    }
    let mut old_receipt = row.clone();
    old_receipt.available_at_us = at(180).0;
    assert!(
        sink.record_native_recovery_bar(Symbol::BTC, old_receipt, Some((Symbol::BTC, at(60))))
            .is_err()
    );
    let mut outside = row.clone();
    outside.open_time_us = at(-60).0;
    assert!(
        sink.record_native_recovery_bar(Symbol::BTC, outside, Some((Symbol::BTC, at(-60))))
            .is_err()
    );
    assert!(sink.bars.is_empty());
    assert_eq!(sink.counters, before);
    assert_eq!(sink.tape.prefix()?, prefix);
    sink.record_native_recovery_bar(Symbol::BTC, row.clone(), Some((Symbol::BTC, at(60))))?;
    assert_eq!(sink.bars.values().flatten().collect::<Vec<_>>(), vec![&row]);
    assert_eq!(sink.tape.prefix()?, prefix);
    Ok(())
}

#[test]
fn native_context_requires_original_stream_symbol_cursor_and_new_receipt() -> TestResult {
    let directory = tempfile::tempdir()?;
    let mut sink = guarded_sink(directory.path(), BTreeMap::new(), 10)?;
    let row = OpenInterestHistRow {
        open_time_us: at(0).0,
        revision: 0,
        available_at_us: at(181).0,
        sum_open_interest_e8: 10,
    };
    let empty = ContextRollups::default();
    let source = RestEndpoint::OpenInterestHist5m;
    let grant = empty
        .read_publication_boundary(source, Symbol::BTC)?
        .ok_or("native OI boundary")?;
    let wrong_symbol = empty
        .read_publication_boundary(source, Symbol::ETH)?
        .ok_or("native other symbol")?;
    let wrong_stream = empty
        .read_publication_boundary(RestEndpoint::GlobalLongShortAccountRatio5m, Symbol::BTC)?
        .ok_or("native ratio boundary")?;
    let mut original = ContextRollups::default();
    original.apply(
        Symbol::BTC,
        CensusSource::Rest(source),
        &MarketPayload::OpenInterestHist {
            at: at(0),
            open_interest: Vol(10),
        },
        at(61),
    )?;
    let consumed = original
        .read_publication_boundary(source, Symbol::BTC)?
        .ok_or("original OI boundary")?;
    let before = sink.counters.clone();
    let prefix = sink.tape.prefix()?;
    assert!(
        sink.record_context(ContextRow::OpenInterestHist(Symbol::BTC, row.clone()))
            .is_err()
    );
    for boundary in [
        None,
        Some(&wrong_symbol),
        Some(&wrong_stream),
        Some(&consumed),
    ] {
        assert!(
            sink.record_native_recovery_context(
                ContextRow::OpenInterestHist(Symbol::BTC, row.clone()),
                boundary
            )
            .is_err()
        );
    }
    let mut old_receipt = row.clone();
    old_receipt.available_at_us = at(180).0;
    assert!(
        sink.record_native_recovery_context(
            ContextRow::OpenInterestHist(Symbol::BTC, old_receipt),
            Some(&grant)
        )
        .is_err()
    );
    let mut outside = row.clone();
    outside.open_time_us = at(-60).0;
    assert!(
        sink.record_native_recovery_context(
            ContextRow::OpenInterestHist(Symbol::BTC, outside),
            Some(&grant)
        )
        .is_err()
    );
    assert!(sink.oi_hist.is_empty());
    assert_eq!(sink.counters, before);
    assert_eq!(sink.tape.prefix()?, prefix);
    sink.record_native_recovery_context(
        ContextRow::OpenInterestHist(Symbol::BTC, row.clone()),
        Some(&grant),
    )?;
    assert_eq!(
        sink.oi_hist.values().flatten().collect::<Vec<_>>(),
        vec![&row]
    );
    assert_eq!(sink.tape.prefix()?, prefix);
    Ok(())
}

#[test]
fn exact_native_held_mark_consumes_once_and_alterations_preserve_authority() -> TestResult {
    let directory = tempfile::tempdir()?;
    let original = held_mark()?;
    let held = BTreeMap::from([((Symbol::BTC, at(60)), original.clone())]);
    let mut sink = guarded_sink(directory.path(), held.clone(), 1)?;
    let counters = sink.counters.clone();
    let prefix = sink.tape.prefix()?;
    let mut variants = Vec::new();
    let mut changed = original.clone();
    changed.high_e8 += 1;
    variants.push(changed);
    let mut changed = original.clone();
    changed.mark_source = MarkSource::MarkSampled;
    variants.push(changed);
    let mut changed = original.clone();
    changed.available_at_us += 1;
    variants.push(changed);
    for changed in variants {
        assert!(sink.record_mark(Symbol::BTC, changed).is_err());
        assert_eq!(sink.recovery.as_ref().unwrap().held_marks, held);
        assert!(sink.marks.is_empty());
        assert_eq!(sink.counters, counters);
        assert_eq!(sink.tape.prefix()?, prefix);
    }
    sink.record_mark(Symbol::BTC, original.clone())?;
    assert_eq!(sink.held_mark_count(), 0);
    let buffered = sink.marks.clone();
    assert_eq!(
        buffered.values().flatten().cloned().collect::<Vec<_>>(),
        vec![original.clone()]
    );
    assert!(sink.record_mark(Symbol::BTC, original).is_err());
    assert_eq!(sink.marks, buffered);
    assert_eq!(sink.counters, counters);
    assert_eq!(sink.tape.prefix()?, prefix);
    Ok(())
}

#[test]
fn held_and_quarantined_rows_share_one_finite_budget_with_idempotent_duplicates() -> TestResult {
    let original = held_mark()?;
    let held = BTreeMap::from([((Symbol::BTC, at(60)), original)]);
    assert!(RecoveryPublications::new(held.clone(), 0).is_err());
    let directory = tempfile::tempdir()?;
    let mut sink = guarded_sink(directory.path(), held, 3)?;
    sink.record_trade_minute(Symbol::BTC, trade(0, 10))?;
    // New-window output also remains behind the same release barrier.
    sink.record_trade_minute(Symbol::BTC, trade(180, 11))?;
    assert_eq!(sink.quarantined_trade_count(), 2);
    let before = sink.recovery.as_ref().unwrap().quarantined_trades.clone();
    sink.record_trade_minute(Symbol::BTC, trade(0, 10))?;
    let mut changed = trade(0, 10);
    changed.taker_buy_volume = Vol(3);
    changed.cvd = Vol(2);
    assert!(sink.record_trade_minute(Symbol::BTC, changed).is_err());
    assert!(
        sink.record_trade_minute(Symbol::BTC, trade(60, 12))
            .is_err()
    );
    assert_eq!(sink.recovery.as_ref().unwrap().quarantined_trades, before);
    assert_eq!(sink.held_mark_count(), 1);
    assert!(sink.trades.is_empty());
    assert_eq!(sink.counters, SinkCounters::default());
    Ok(())
}

#[test]
fn native_coverage_release_refuses_unknown_historical_output_and_allows_new_window() -> TestResult {
    let directory = tempfile::tempdir()?;
    let mut sink = guarded_sink(directory.path(), BTreeMap::new(), 3)?;
    let live = LivePolicy::initial();
    let mut core = RecorderCore::new(live.clone(), RecorderPolicy::initial(), at(0));
    let prepared = core.prepare_publication_reconciliation(
        sink.publication.as_ref().unwrap(),
        at(180),
        SnapshotLimits {
            max_entries: 100,
            max_string_bytes: 100_000,
        },
    )?;
    sink.trade_publications = Some(core.apply_publication_reconciliation(prepared));
    core.prepare_transport_restart(at(180))?;
    sink.record_trade_minute(Symbol::BTC, trade(0, 10))?;
    sink.record_trade_minute(Symbol::BTC, trade(180, 11))?;
    assert!(sink.release_recovered_trades(&core).is_err());
    assert_eq!(sink.quarantined_trade_count(), 2);
    assert!(sink.trades.is_empty());
    for symbol in CORE_SYMBOLS {
        let request = PublicRestRequest::agg_trades(symbol, None, live.rest_poll.agg_trades_limit)?;
        let frames = decode_rest_body(&request, b"[]", at(180))?;
        core.apply_input(
            IngestInput::RestPolled {
                endpoint: request.endpoint(),
                symbol,
                frames,
                trade_poll: Some(AggTradePollReceipt {
                    limit: live.rest_poll.agg_trades_limit,
                    pages: vec![AggTradePageReceipt {
                        from_id: None,
                        first_id: None,
                        last_id: None,
                        row_count: 0,
                        requested_at: at(180),
                        received_at: at(180),
                    }],
                }),
                at: at(180),
            },
            &mut sink,
        )?;
    }
    sink.release_recovered_trades(&core)?;
    assert_eq!(sink.quarantined_trade_count(), 0);
    let buffered = sink.trades.clone();
    assert_eq!(
        buffered.values().flatten().cloned().collect::<Vec<_>>(),
        vec![
            build_trade_row(&trade(0, 10))?,
            build_trade_row(&trade(180, 11))?
        ]
    );
    assert!(
        sink.record_trade_minute(Symbol::BTC, trade(60, 12))
            .is_err()
    );
    assert_eq!(sink.trades, buffered);
    sink.record_trade_minute(Symbol::BTC, trade(240, 12))?;
    assert_eq!(sink.trades.values().map(Vec::len).sum::<usize>(), 3);
    assert_eq!(sink.quarantined_trade_count(), 0);
    assert_eq!(sink.counters, SinkCounters::default());
    Ok(())
}

#[test]
fn recheckpoint_roundtrip_preserves_held_receipts_and_unreleased_old_and_new_trade_rows()
-> TestResult {
    use crypto_store::checkpoint::{CheckpointLimits, read_checkpoint, write_checkpoint};
    let directory = tempfile::tempdir()?;
    let held = BTreeMap::from([((Symbol::BTC, at(60)), held_mark()?)]);
    let mut sink = guarded_sink(directory.path(), held.clone(), 3)?;
    let mut core = RecorderCore::new(LivePolicy::initial(), RecorderPolicy::initial(), at(0));
    let limits = SnapshotLimits {
        max_entries: 100,
        max_string_bytes: 100_000,
    };
    let prepared = core.prepare_publication_reconciliation(
        sink.publication.as_ref().unwrap(),
        at(180),
        limits,
    )?;
    sink.trade_publications = Some(core.apply_publication_reconciliation(prepared));
    sink.record_trade_minute(Symbol::BTC, trade(0, 10))?;
    sink.record_trade_minute(Symbol::BTC, trade(180, 11))?;
    let saved = sink.capture_snapshot_checked(at(300), limits)?;
    let exact = saved.budget_usage()?;
    assert!(
        sink.capture_snapshot_checked(
            at(300),
            SnapshotLimits {
                max_entries: exact.max_entries - 1,
                ..exact
            }
        )
        .is_err()
    );
    let codec = CheckpointLimits {
        max_file_bytes: 4 << 20,
        max_frame_bytes: 1 << 20,
        max_frame_uncompressed_bytes: 1 << 20,
        max_tokens: 100_000,
        max_text_bytes: 1 << 20,
        max_scalar_bytes: 4096,
        max_depth: 64,
        frame_rows: 128,
        frame_text_bytes: 4096,
    };
    let file = write_checkpoint(directory.path(), "checkpoint", &saved, codec)?;
    let decoded: super::super::StoreSinkSnapshot = read_checkpoint(directory.path(), &file, codec)?;
    assert_eq!(decoded, saved);
    let mut prepared = decoded.clone().validate_checked(at(300), limits)?;
    let reconciliation = prepared
        .take_reconciliation()
        .ok_or("reconciliation owners")?;
    let current = PublicationHistory::load(
        &PublicationRequest {
            lake_root: &directory.path().join("lake"),
            window: StagingWindow {
                t0_us: at(0).0,
                t1_us: at(300).0,
            },
            cutoff_us: at(300).0,
            budget: PublicationBudget {
                max_rows: 10,
                max_files: 10,
                max_jobs: 10,
                max_bytes: 1 << 20,
            },
        },
        &Allow,
    )?;
    current.validate_checkpoint_history(&reconciliation.history)?;
    let mut guard = RecoveryPublications::new(held.clone(), 3)?;
    guard.adopt_checkpoint(
        reconciliation.recovery.ok_or("original recovery guard")?,
        &current,
        at(300),
        limits,
    )?;
    assert_eq!(guard.held_marks, held);
    assert_eq!(
        guard.quarantined_trades,
        sink.recovery.as_ref().unwrap().quarantined_trades
    );
    assert!(!guard.released);
    // No proof grants release, and unknown new state cannot replace finite old obligations.
    let mut bad = serde_json::to_value(&decoded)?;
    bad["reconciliation"]["recovery"]["released"] = serde_json::Value::Bool(true);
    let bad: super::super::StoreSinkSnapshot = serde_json::from_value(bad)?;
    assert!(bad.validate_checked(at(300), limits).is_err());
    let mut bad = serde_json::to_value(&decoded)?;
    bad["reconciliation"]["replay"] = serde_json::Value::Null;
    let bad: super::super::StoreSinkSnapshot = serde_json::from_value(bad)?;
    assert!(bad.validate_checked(at(300), limits).is_err());
    assert_eq!(sink.quarantined_trade_count(), 2);
    assert!(sink.trades.is_empty());
    Ok(())
}

#[test]
fn backfill_deferred_held_mark_accepts_an_official_upgrade_while_others_stay_exact() -> TestResult {
    // 2026-10-08: resumes stalled forever on held marks an unfinished startup backfill blocked.
    let directory = tempfile::tempdir()?;
    let original = held_mark()?;
    let held = BTreeMap::from([
        ((Symbol::BTC, at(60)), original.clone()),
        ((Symbol::ETH, at(60)), original.clone()),
    ]);
    let mut sink = guarded_sink(directory.path(), held, 2)?;
    let moved = sink.defer_backfill_held_marks(|symbol, _| symbol == Symbol::BTC);
    assert_eq!(moved, 1);
    assert_eq!(sink.held_mark_count(), 1, "only the unblocked mark still gates the handoff");
    assert_eq!(sink.deferred_mark_count(), 1);
    assert_eq!(
        sink.recovery.as_ref().unwrap().entry_count()?,
        2,
        "deferred authority still counts and is checkpointed with the held marks"
    );
    let mut official = original.clone();
    official.mark_source = MarkSource::MarkOfficial;
    official.available_at_us += 30_000_000;
    let mut downgrade = original.clone();
    downgrade.mark_source = MarkSource::MarkSampled;
    assert!(sink.record_mark(Symbol::BTC, downgrade).is_err());
    assert!(
        sink.record_mark(Symbol::ETH, official.clone()).is_err(),
        "a held (not deferred) mark keeps exact authority"
    );
    sink.record_mark(Symbol::BTC, official.clone())?;
    assert_eq!(sink.deferred_mark_count(), 0);
    assert!(sink.record_mark(Symbol::BTC, official).is_err(), "consumed once");
    sink.record_mark(Symbol::ETH, original)?;
    assert_eq!(sink.held_mark_count(), 0);
    Ok(())
}
