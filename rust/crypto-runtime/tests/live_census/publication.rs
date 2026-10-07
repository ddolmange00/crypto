//! Actual Store publication guard; no transport or operating lake.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::live::normalize::MarketPayload;
use crypto_runtime::live::recorder::inputs::{DecisionInputPolicy, DecisionInputs};
use crypto_store::lake::{
    LakeReadGuard, PublicationBudget, PublicationHistory, PublicationRequest, StagingWindow,
};
use std::{collections::BTreeMap, fs, path::PathBuf};

struct Allow;
impl LakeReadGuard for Allow {
    fn validate_read(&self, _: Symbol, _: i64, _: i64) -> Result<(), String> {
        Ok(())
    }
}
fn history(root: &Path) -> Result<PublicationHistory, Box<dyn Error>> {
    Ok(PublicationHistory::load(
        &PublicationRequest {
            lake_root: root,
            window: StagingWindow {
                t0_us: at_ms(0).0,
                t1_us: at_ms(120_000).0,
            },
            cutoff_us: at_ms(120_000).0,
            budget: PublicationBudget {
                max_rows: 100,
                max_files: 100,
                max_jobs: 100,
                max_bytes: 64 << 20,
            },
        },
        &Allow,
    )?)
}
fn staging_files(root: &Path) -> Result<BTreeMap<PathBuf, Vec<u8>>, Box<dyn Error>> {
    fn visit(path: &Path, result: &mut BTreeMap<PathBuf, Vec<u8>>) -> std::io::Result<()> {
        for entry in fs::read_dir(path)? {
            let path = entry?.path();
            if path.is_dir() {
                visit(&path, result)?;
            } else {
                result.insert(path.clone(), fs::read(path)?);
            }
        }
        Ok(())
    }
    let mut result = BTreeMap::new();
    visit(root, &mut result)?;
    Ok(result)
}

#[test]
fn reopened_store_suppresses_three_original_publications_and_latches_historical_conflict()
-> TestResult {
    let dir = tempfile::tempdir()?;
    let config = store_sink_config(dir.path());
    let lake_root = config.lake_root.clone();
    let policy = RecorderPolicy::initial();
    let request = PublicRestRequest::klines_1m(Symbol::BTC, 2)?;
    let body = format!("[{}]", kline_row(T0_MS));
    let receipt = at_ms(61_000);
    let frames = decode_rest_body(&request, body.as_bytes(), receipt)?;
    let MarketPayload::Kline(bar) = &frames[0].payload else {
        return Err("native bar".into());
    };
    let original_bar = BarRow {
        open_time_us: bar.open_time.0,
        revision: 0,
        available_at_us: receipt.0,
        open_e8: bar.open.0,
        high_e8: bar.high.0,
        low_e8: bar.low.0,
        close_e8: bar.close.0,
        volume_e8: bar.volume.0,
        quote_volume_e8: Some(bar.quote_volume.0),
        trade_count: Some(bar.trade_count),
        taker_buy_volume_e8: Some(bar.taker_buy_volume.0),
        taker_buy_quote_volume_e8: Some(bar.taker_buy_quote_volume.0),
    };
    let original_mark = mark_row(0, MarkSource::MarkOfficial);
    let original_trade = TradeMinute {
        open_time: at_ms(0),
        available_at: receipt,
        taker_buy_volume: Vol(150_000_000),
        taker_sell_volume: Vol(50_000_000),
        agg_trade_count: 3,
        cvd: Vol(100_000_000),
        first_id: 10,
        last_id: 12,
    };
    let mut sink = StoreRollupSink::open(config, &policy, Box::new(PlentyOfSpace))?;
    let mut core = RecorderCore::new(LivePolicy::initial(), policy.clone(), at_ms(0));
    core.apply_input(rest_polled(&request, &body, receipt)?, &mut sink)?;
    sink.record_mark(Symbol::BTC, original_mark.clone())?;
    sink.record_trade_minute(Symbol::BTC, original_trade.clone())?;
    let first = sink.close(at_ms(120_000))?;
    assert_eq!(first.jobs_staged, 3);
    assert_eq!(first.rows_staged, 3);
    let staged_before = staging_files(&lake_root.join("_staging"))?;
    let mut sink = StoreRollupSink::open(
        store_sink_config(dir.path()),
        &policy,
        Box::new(PlentyOfSpace),
    )?;
    sink.reconcile_publications(history(&lake_root)?)?;
    let mut late_bar = original_bar.clone();
    late_bar.available_at_us = at_ms(121_000).0;
    let mut late_mark = original_mark;
    late_mark.available_at_us = at_ms(121_000).0;
    let mut late_trade = original_trade;
    late_trade.available_at = at_ms(121_000);
    sink.record_bar(Symbol::BTC, late_bar)?;
    sink.record_mark(Symbol::BTC, late_mark)?;
    sink.record_trade_minute(Symbol::BTC, late_trade)?;
    assert_eq!(sink.counters().rows_reconciled, 3);

    // A native decoded historical correction must fail before it can reach decision inputs.
    let mut conflicting: serde_json::Value = serde_json::from_str(&body)?;
    assert_eq!(conflicting[0][4].as_str(), Some("100.5"));
    conflicting[0][4] = serde_json::json!("100.50000001");
    let mut fresh = RecorderCore::new(LivePolicy::initial(), policy, at_ms(0));
    let mut inputs = DecisionInputs::new(
        at_ms(0),
        DecisionInputPolicy {
            barrier: crypto_data::barrier::BarrierPolicy::INITIAL,
            max_pending_events: 128,
            max_pending_bytes: 256 * 1024,
            retained_minutes: 16,
            official_mark_window: RecorderPolicy::initial().mark_official_window,
            mark_close_grace: RecorderPolicy::initial().rollup_close_grace,
        },
    )?;
    let input = rest_polled(&request, &conflicting.to_string(), at_ms(122_000))?;
    assert!(
        fresh
            .apply_input_observed(input, &mut sink, &mut inputs)
            .is_err()
    );
    assert_eq!(inputs.pending_count(), 0);
    assert!(fresh.last_decision_position_checked().is_err());
    assert!(
        fresh
            .capture_snapshot_checked(
                at_ms(122_000),
                SnapshotLimits {
                    max_entries: 100_000,
                    max_string_bytes: 100_000
                }
            )
            .is_err()
    );
    assert!(
        fresh
            .apply_input(rest_polled(&request, &body, at_ms(123_000))?, &mut sink)
            .is_err()
    );
    let second = sink.close(at_ms(124_000))?;
    assert_eq!(second.rows_reconciled, 3);
    assert_eq!(second.jobs_staged, 0);
    assert_eq!(second.rows_staged, 0);
    assert_eq!(staging_files(&lake_root.join("_staging"))?, staged_before);
    Ok(())
}
