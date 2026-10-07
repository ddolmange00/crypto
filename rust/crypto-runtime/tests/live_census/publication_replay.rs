//! Actual checkpoint cursor -> original publication guard -> bounded native trade catch-up.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::live::recorder::core::RecorderCoreSnapshot;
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
fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 100_000,
        max_string_bytes: 1_000_000,
    }
}
fn trade_body(rows: &[(u64, i64)]) -> String {
    serde_json::Value::Array(
        rows.iter()
            .map(|(id, second)| {
                serde_json::json!({
                    "a":id,"p":"100","q":"1","f":id,"l":id,"T":T0_MS+second*1000,"m":false
                })
            })
            .collect(),
    )
    .to_string()
}
fn poll(
    core: &mut RecorderCore,
    sink: &mut StoreRollupSink,
    symbol: Symbol,
    from: Option<u64>,
    rows: &[(u64, i64)],
    at: Ts,
) -> TestResult {
    let request = PublicRestRequest::agg_trades(
        symbol,
        from,
        LivePolicy::initial().rest_poll.agg_trades_limit,
    )?;
    core.apply_input(rest_polled(&request, &trade_body(rows), at)?, sink)?;
    Ok(())
}
fn files(root: &Path) -> Result<BTreeMap<PathBuf, Vec<u8>>, Box<dyn Error>> {
    fn visit(path: &Path, out: &mut BTreeMap<PathBuf, Vec<u8>>) -> std::io::Result<()> {
        for entry in fs::read_dir(path)? {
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
fn published_fixture(root: &Path) -> Result<RecorderCoreSnapshot, Box<dyn Error>> {
    let policy = RecorderPolicy::initial();
    let mut sink =
        StoreRollupSink::open(store_sink_config(root), &policy, Box::new(PlentyOfSpace))?;
    let mut native = RecorderCore::new(LivePolicy::initial(), policy, at_ms(0));
    poll(
        &mut native,
        &mut sink,
        Symbol::BTC,
        None,
        &[(100, 10)],
        at_ms(11_000),
    )?;
    poll(
        &mut native,
        &mut sink,
        Symbol::BTC,
        Some(101),
        &[(101, 70)],
        at_ms(71_000),
    )?;
    let checkpoint = native.capture_snapshot_checked(at_ms(71_000), limits())?;
    assert_eq!(checkpoint.trades.len(), 1);
    assert_eq!(checkpoint.trades[0].1.last_id, Some(101));
    assert_eq!(checkpoint.trades[0].1.last_emitted, Some(at_ms(0)));
    poll(
        &mut native,
        &mut sink,
        Symbol::BTC,
        Some(102),
        &[(102, 80)],
        at_ms(81_000),
    )?;
    poll(
        &mut native,
        &mut sink,
        Symbol::BTC,
        Some(103),
        &[(103, 135)],
        at_ms(140_000),
    )?;
    poll(
        &mut native,
        &mut sink,
        Symbol::BTC,
        Some(104),
        &[],
        at_ms(240_000),
    )?;
    native.evaluate(at_ms(240_000), &mut sink)?;
    let done = sink.close(at_ms(240_000))?;
    assert_eq!(done.rows_staged, 2);
    assert_eq!(done.jobs_staged, 1);
    Ok(checkpoint)
}

#[test]
fn checkpoint_trade_replay_consumes_exact_publications_and_gap_cannot_attest_completion()
-> TestResult {
    for gap in [false, true] {
        let dir = tempfile::tempdir()?;
        let checkpoint = published_fixture(dir.path())?;
        let config = store_sink_config(dir.path());
        let lake = config.lake_root.clone();
        let before = files(&lake.join("_staging"))?;
        let mut core = RecorderCore::restore_snapshot_checked(
            serde_json::from_slice(&serde_json::to_vec(&checkpoint)?)?,
            at_ms(71_000),
            &LivePolicy::initial(),
            &RecorderPolicy::initial(),
            None,
            Some(checkpoint.sequencer.next - 1),
            limits(),
        )?;
        let history = PublicationHistory::load(
            &PublicationRequest {
                lake_root: &lake,
                window: StagingWindow {
                    t0_us: at_ms(0).0,
                    t1_us: at_ms(240_000).0,
                },
                cutoff_us: at_ms(240_000).0,
                budget: PublicationBudget {
                    max_rows: 100,
                    max_files: 100,
                    max_jobs: 100,
                    max_bytes: 64 << 20,
                },
            },
            &Allow,
        )?;
        let mut sink =
            StoreRollupSink::open(config, &RecorderPolicy::initial(), Box::new(PlentyOfSpace))?;
        sink.reconcile_checkpoint_publications(&mut core, history, at_ms(240_000), limits())?;
        assert_eq!(sink.read_pending_trade_publications(), Some(2));
        core.prepare_transport_restart(at_ms(240_000))?;
        assert!(sink.confirm_trade_publications(&core).is_err());
        let completion_at;
        if gap {
            poll(
                &mut core,
                &mut sink,
                Symbol::BTC,
                Some(104),
                &[(104, 250)],
                at_ms(251_000),
            )?;
            assert_eq!(core.counters().trade_gaps, 1);
            // A later legitimate short page clears catch-up, but cannot restore missing rows.
            poll(
                &mut core,
                &mut sink,
                Symbol::BTC,
                Some(105),
                &[(105, 260)],
                at_ms(270_000),
            )?;
            completion_at = at_ms(270_000);
            assert_eq!(sink.read_pending_trade_publications(), Some(2));
        } else {
            poll(
                &mut core,
                &mut sink,
                Symbol::BTC,
                Some(102),
                &[(102, 80), (103, 135)],
                at_ms(240_000),
            )?;
            assert_eq!(sink.read_pending_trade_publications(), Some(1));
            core.evaluate(at_ms(240_000), &mut sink)?;
            assert_eq!(sink.read_pending_trade_publications(), Some(0));
            assert!(
                sink.confirm_trade_publications(&core).is_err(),
                "BTC alone cannot prove CORE5 coverage"
            );
            completion_at = at_ms(240_000);
        }
        for symbol in CORE_SYMBOLS.into_iter().filter(|s| *s != Symbol::BTC) {
            poll(&mut core, &mut sink, symbol, None, &[], completion_at)?;
        }
        core.evaluate(completion_at, &mut sink)?;
        let state = core.capture_snapshot_checked(completion_at, limits())?;
        let btc = &state
            .trades
            .iter()
            .find(|(s, _)| *s == Symbol::BTC)
            .ok_or("BTC cursor")?
            .1;
        assert!(btc.catchup_until.is_none());
        assert!(
            btc.poll_covered_through
                .is_some_and(|at| at >= at_ms(240_000))
        );
        if gap {
            assert!(sink.confirm_trade_publications(&core).is_err());
        } else {
            sink.confirm_trade_publications(&core)?;
            assert_eq!(core.counters().trade_gaps, 0);
        }
        let done = sink.close(completion_at)?;
        assert_eq!(done.jobs_staged, 0);
        assert_eq!(done.rows_reconciled, if gap { 0 } else { 2 });
        assert_eq!(files(&lake.join("_staging"))?, before);
    }
    Ok(())
}

#[test]
fn actual_publications_resolve_sparse_sampled_marks_and_failed_preparation_keeps_core() -> TestResult
{
    let dir = tempfile::tempdir()?;
    let config = store_sink_config(dir.path());
    let lake = config.lake_root.clone();
    let policy = RecorderPolicy::initial();
    let mut original = StoreRollupSink::open(config, &policy, Box::new(PlentyOfSpace))?;
    let mut core = RecorderCore::new(LivePolicy::initial(), policy.clone(), at_ms(0));
    let request = PublicRestRequest::premium_index(Symbol::BTC);
    for second in [10, 70, 130, 190, 250] {
        core.apply_input(
            rest_polled(
                &request,
                &premium_index_body(Symbol::BTC, T0_MS + second * 1000),
                at_ms(second * 1000),
            )?,
            &mut original,
        )?;
    }
    let checkpoint = core.capture_snapshot_checked(at_ms(250_000), limits())?;
    let selector = &checkpoint
        .selectors
        .iter()
        .find(|(s, _)| *s == Symbol::BTC)
        .ok_or("BTC selector")?
        .1;
    assert_eq!(
        selector
            .pending
            .iter()
            .map(|row| row.open_time)
            .collect::<Vec<_>>(),
        vec![at_ms(60_000), at_ms(120_000), at_ms(180_000)]
    );
    assert!(
        selector
            .pending
            .iter()
            .all(|row| row.source == MarkSource::MarkSampled)
    );
    original.record_mark(Symbol::BTC, mark_row(60_000, MarkSource::MarkOfficial))?;
    original.record_mark(Symbol::BTC, mark_row(180_000, MarkSource::MarkWs))?;
    original.close(at_ms(300_000))?;
    let before_files = files(&lake.join("_staging"))?;
    let mut core = RecorderCore::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&checkpoint)?)?,
        at_ms(250_000),
        &LivePolicy::initial(),
        &policy,
        None,
        Some(checkpoint.sequencer.next - 1),
        limits(),
    )?;
    let load = || {
        PublicationHistory::load(
            &PublicationRequest {
                lake_root: &lake,
                window: StagingWindow {
                    t0_us: at_ms(0).0,
                    t1_us: at_ms(300_000).0,
                },
                cutoff_us: at_ms(300_000).0,
                budget: PublicationBudget {
                    max_rows: 100,
                    max_files: 100,
                    max_jobs: 100,
                    max_bytes: 64 << 20,
                },
            },
            &Allow,
        )
    };
    let before = serde_json::to_vec(&core.capture_snapshot_checked(at_ms(300_000), limits())?)?;
    let wrong = tempfile::tempdir()?;
    let wrong_config = store_sink_config(wrong.path());
    fs::create_dir_all(&wrong_config.lake_root)?;
    let mut wrong_sink = StoreRollupSink::open(wrong_config, &policy, Box::new(PlentyOfSpace))?;
    assert!(
        wrong_sink
            .reconcile_checkpoint_publications(&mut core, load()?, at_ms(300_000), limits())
            .is_err()
    );
    assert_eq!(
        serde_json::to_vec(&core.capture_snapshot_checked(at_ms(300_000), limits())?)?,
        before
    );
    assert_eq!(wrong_sink.read_pending_trade_publications(), None);
    assert_eq!(wrong_sink.close(at_ms(300_000))?.jobs_staged, 0);
    let mut sink = StoreRollupSink::open(
        store_sink_config(dir.path()),
        &policy,
        Box::new(PlentyOfSpace),
    )?;
    for budget in [
        SnapshotLimits {
            max_entries: 0,
            max_string_bytes: 1_000_000,
        },
        SnapshotLimits {
            max_entries: 100_000,
            max_string_bytes: 0,
        },
    ] {
        assert!(
            sink.reconcile_checkpoint_publications(&mut core, load()?, at_ms(300_000), budget)
                .is_err()
        );
        assert_eq!(
            serde_json::to_vec(&core.capture_snapshot_checked(at_ms(300_000), limits())?)?,
            before
        );
        assert_eq!(sink.read_pending_trade_publications(), None);
        assert_eq!(sink.counters().rows_reconciled, 0);
    }
    sink.reconcile_checkpoint_publications(&mut core, load()?, at_ms(300_000), limits())?;
    let after = core.capture_snapshot_checked(at_ms(300_000), limits())?;
    let selector = &after
        .selectors
        .iter()
        .find(|(s, _)| *s == Symbol::BTC)
        .ok_or("reconciled selector")?
        .1;
    assert_eq!(
        selector
            .pending
            .iter()
            .map(|row| row.open_time)
            .collect::<Vec<_>>(),
        vec![at_ms(120_000)]
    );
    assert_eq!(
        selector.last_emitted,
        checkpoint.selectors[0].1.last_emitted
    );
    let done = sink.close(at_ms(300_000))?;
    assert_eq!(done.jobs_staged, 0);
    assert_eq!(files(&lake.join("_staging"))?, before_files);
    Ok(())
}
