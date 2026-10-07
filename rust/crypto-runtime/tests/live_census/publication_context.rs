//! Native REST context re-publication into an isolated reopened Store.
use super::*;
use crypto_runtime::live::normalize::SequencedFrame;
use crypto_runtime::live::recorder::inputs::FrameObserver;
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
#[derive(Default)]
struct Observed(usize);
impl FrameObserver for Observed {
    fn observe_frame(&mut self, _: &SequencedFrame) -> Result<(), LiveError> {
        self.0 += 1;
        Ok(())
    }
}
fn files(root: &Path) -> Result<BTreeMap<PathBuf, Vec<u8>>, Box<dyn Error>> {
    let mut out = BTreeMap::new();
    for entry in fs::read_dir(root)? {
        let path = entry?.path();
        if path.is_dir() {
            out.extend(files(&path)?);
        } else {
            out.insert(path.clone(), fs::read(path)?);
        }
    }
    Ok(out)
}
fn requests() -> Result<Vec<(PublicRestRequest, String)>, LiveError> {
    let mut out = Vec::new();
    for endpoint in [
        RestEndpoint::OpenInterestHist5m,
        RestEndpoint::GlobalLongShortAccountRatio5m,
        RestEndpoint::TopLongShortPositionRatio5m,
    ] {
        out.push((PublicRestRequest::futures_data_5m(endpoint, Symbol::BTC, 3)?,
            format!(r#"[{{"symbol":"BTCUSDT","sumOpenInterest":"1000.5","longShortRatio":"1.25","timestamp":"{T0_MS}"}}]"#)));
    }
    out.push((PublicRestRequest::funding_rate(Symbol::BTC, 3)?, format!(
        r#"[{{"symbol":"BTCUSDT","fundingTime":{},"fundingRate":"0.0001","markPrice":"100"}},{{"symbol":"BTCUSDT","fundingTime":{},"fundingRate":"0.0002","markPrice":"100"}}]"#,
        T0_MS + 60_000 - 8 * 3_600_000, T0_MS + 60_000)));
    Ok(out)
}

#[test]
fn native_context_republication_suppresses_original_rows_and_conflicts_latch_before_observer()
-> TestResult {
    for conflicting in 0..4 {
        let dir = tempfile::tempdir()?;
        let policy = RecorderPolicy::initial();
        let config = store_sink_config(dir.path());
        let lake = config.lake_root.clone();
        let requests = requests()?;
        let mut sink = StoreRollupSink::open(config, &policy, Box::new(PlentyOfSpace))?;
        let mut core = RecorderCore::new(LivePolicy::initial(), policy.clone(), at_ms(0));
        for (request, body) in &requests {
            core.apply_input(rest_polled(request, body, at_ms(70_000))?, &mut sink)?;
        }
        let original = sink.close(at_ms(90_000))?;
        assert_eq!(original.rows_staged, 3);
        assert_eq!(original.jobs_staged, 3);
        let before = files(&lake.join("_staging"))?;
        let history = PublicationHistory::load(
            &PublicationRequest {
                lake_root: &lake,
                window: StagingWindow {
                    t0_us: at_ms(0).0,
                    t1_us: at_ms(60_000).0,
                },
                cutoff_us: at_ms(90_000).0,
                budget: PublicationBudget {
                    max_rows: 100,
                    max_files: 100,
                    max_jobs: 100,
                    max_bytes: 64 << 20,
                },
            },
            &Allow,
        )?;
        let mut sink = StoreRollupSink::open(
            store_sink_config(dir.path()),
            &policy,
            Box::new(PlentyOfSpace),
        )?;
        sink.reconcile_publications(history)?;
        let mut replay = RecorderCore::new(LivePolicy::initial(), policy.clone(), at_ms(0));
        for (request, body) in &requests {
            replay.apply_input(rest_polled(request, body, at_ms(80_000))?, &mut sink)?;
        }
        assert_eq!(sink.counters().rows_reconciled, 3);

        // Fresh native context cursors ensure the changed row reaches the publication guard.
        let mut bad = RecorderCore::new(LivePolicy::initial(), policy.clone(), at_ms(0));
        let mut observer = Observed::default();
        if conflicting == 1 || conflicting == 2 {
            let other = if conflicting == 1 { 2 } else { 1 };
            let (request, body) = &requests[other];
            bad.apply_input_observed(
                rest_polled(request, body, at_ms(81_000))?,
                &mut sink,
                &mut observer,
            )?;
            assert_eq!(observer.0, 1); // The unmatched native ratio half is retained, not published.
        }
        let seen = observer.0;
        let (request, body) = &requests[conflicting];
        let changed = match conflicting {
            0 => body.replace("1000.5", "1001.5"),
            1 | 2 => body.replace("1.25", "1.50"),
            _ => body.replace("0.0002", "0.0003"),
        };
        assert_ne!(&changed, body);
        let prefix_frames = if conflicting == 3 {
            // The first settlement supplies the next row's interval. It emits no context
            // publication and therefore legitimately reaches the observer before failure.
            let frames = decode_rest_body(request, changed.as_bytes(), at_ms(82_000))?;
            assert_eq!(frames.len(), 2);
            assert!(matches!(
                frames[0].payload,
                crypto_runtime::live::normalize::MarketPayload::FundingSettlement {
                    interval_hours: None,
                    ..
                }
            ));
            assert!(matches!(
                frames[1].payload,
                crypto_runtime::live::normalize::MarketPayload::FundingSettlement {
                    interval_hours: Some(8),
                    ..
                }
            ));
            1
        } else {
            0
        };
        assert!(
            bad.apply_input_observed(
                rest_polled(request, &changed, at_ms(82_000))?,
                &mut sink,
                &mut observer
            )
            .is_err()
        );
        assert_eq!(observer.0, seen + prefix_frames);
        assert!(bad.last_decision_position_checked().is_err());
        assert!(
            bad.apply_input(rest_polled(request, body, at_ms(83_000))?, &mut sink)
                .is_err()
        );
        let done = sink.close(at_ms(90_000))?;
        assert_eq!(done.rows_staged, 0);
        assert_eq!(done.jobs_staged, 0);
        assert_eq!(files(&lake.join("_staging"))?, before);
    }
    Ok(())
}
