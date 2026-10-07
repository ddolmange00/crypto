//! Guarded CORE5 seed loading against an isolated staged lake, never operating data.
#![cfg(feature = "live")]
mod kernel_fixture;
#[path = "resident_seed_loading/tail.rs"]
mod tail;
use crypto_data::barrier::BarrierPolicy;
use crypto_domain::{
    canonical::encode_canonical,
    num::Ts,
    symbol::{CORE_SYMBOLS, Symbol, Venue},
};
use crypto_map::producers::StreamLimits;
use crypto_runtime::live::{
    policy::LivePolicy,
    recorder::{
        RecorderPolicy,
        inputs::DecisionInputPolicy,
        resident::{PreparedResident, ResidentPolicy, ResidentSeed},
    },
};
use crypto_runtime::replay::kernel_run::KernelRunSpec;
use crypto_store::{
    lake::{
        BarRow, IngestRequest, LiveStagingOutcome, LiveStagingRequest, StagingWindow, ZoneCap,
        execute_lake_ingest, write_live_staging_job,
    },
    ledger::Watermark,
    retention::{ByteSize, DecimalMilli, FreeSpaceProbe, Preflight},
};
use kernel_fixture::Fallible;
use serde_json::json;
use std::{collections::BTreeMap, io, path::Path};
const MIN: i64 = 60_000_000;
const FROM: i64 = 1_706_745_600_000_000;
const CUT: i64 = FROM + 60 * MIN;
struct Plenty;
impl FreeSpaceProbe for Plenty {
    fn read_available_bytes(&self, _: &Path) -> io::Result<u64> {
        Ok(500 << 30)
    }
}
fn row(open: i64, revision: i32, available: i64, price: i64) -> BarRow {
    BarRow {
        open_time_us: open,
        revision,
        available_at_us: available,
        open_e8: price,
        high_e8: price + 100,
        low_e8: price - 100,
        close_e8: price,
        volume_e8: 100_000_000,
        quote_volume_e8: Some(i128::from(price)),
        trade_count: Some(1),
        taker_buy_volume_e8: Some(50_000_000),
        taker_buy_quote_volume_e8: Some(i128::from(price) / 2),
    }
}
fn ingest(root: &Path, symbol: Symbol, rows: &[BarRow], capture: &str) -> Fallible<()> {
    let lake = root.join("lake");
    std::fs::create_dir_all(&lake)?;
    let preflight = Preflight {
        min_free: ByteSize(1 << 20),
        write_multiplier: DecimalMilli(1500),
    };
    let cap = ZoneCap {
        zone: "fixture".into(),
        cap_bytes: 1 << 30,
    };
    let staged = write_live_staging_job(
        &LiveStagingRequest {
            lake_root: &lake,
            venue: Venue::BinanceUm,
            symbol,
            window: StagingWindow {
                t0_us: rows[0].open_time_us,
                t1_us: rows[rows.len() - 1].open_time_us + MIN,
            },
            producer: "resident seed isolated fixture",
            capture_id: capture,
            created_at_us: CUT + 86_400_000_000,
            watermark: Watermark::W0,
            preflight: &preflight,
            staging_zone: &cap,
        },
        rows,
        &Plenty,
    )?;
    let job_dir = match staged {
        LiveStagingOutcome::Staged { job_dir, .. }
        | LiveStagingOutcome::AlreadyStaged { job_dir, .. } => job_dir,
    };
    execute_lake_ingest(
        &IngestRequest {
            lake_root: lake,
            job_dir,
            preflight,
            zone_cap: cap,
        },
        &Plenty,
        CUT + 86_400_000_000,
    )?;
    Ok(())
}
fn ledger(path: &Path, locked: bool) -> Fallible<()> {
    let mut bytes = encode_canonical(
        &json!({"schema":"crypto.v3.holdout_ledger.v1","seq":1,"prev_sha256":"0".repeat(64),"kind":if locked{"FINAL_LOCK"}else{"RESEARCH"},"id":"RESIDENT-ISOLATED","identity":null,"unit":if locked{Some("RESIDENT-FIXTURE")}else{None},"venue":"*","symbols":["BTC","ETH","SOL","XRP","BNB"],"reason":"isolated seed fixture","source":"test","created_at_us":FROM-MIN,"window":{"t0_us":FROM,"t1_us":CUT,"end_open":false}}),
    )?;
    bytes.push(b'\n');
    std::fs::write(path, bytes)?;
    Ok(())
}
fn fixture_spec(root: &Path) -> Fallible<KernelRunSpec> {
    let mut spec = kernel_fixture::lake_spec("resident-seed-loading", CUT, 0, false);
    spec.symbols = CORE_SYMBOLS.to_vec();
    spec.lake_root = root.join("lake");
    spec.ledger = root.join("holdout.jsonl");
    ledger(&spec.ledger, false)?;
    let macro_dir = root.join("lake/macro");
    std::fs::create_dir_all(&macro_dir)?;
    std::fs::write(
        macro_dir.join("macro_calendar.v1.json"),
        serde_json::to_vec(&json!({
            "schema": "crypto.v3.macro_calendar.v1", "coverage": {
                "start_us": FROM - 86_400 * 1_000_000, "end_us": FROM + 86_400 * 1_000_000
            }, "events": []
        }))?,
    )?;
    std::fs::write(
        macro_dir.join("us_macro_daily.v1.json"),
        serde_json::to_vec(&json!({
            "schema": "crypto.v3.us_macro_daily.v1", "series": [
                {"id": "SP500", "observations": []}, {"id": "VIXCLS", "observations": []},
                {"id": "DGS10", "observations": []}, {"id": "DTWEXBGS", "observations": []}
            ]
        }))?,
    )?;
    std::fs::write(
        macro_dir.join("macro_surprise.v1.json"),
        serde_json::to_vec(&json!({
            "schema": "crypto.v3.macro_surprise.v1", "rows": []
        }))?,
    )?;
    Ok(spec)
}
fn starts() -> BTreeMap<Symbol, Ts> {
    CORE_SYMBOLS.into_iter().map(|s| (s, Ts(FROM))).collect()
}
fn policy() -> ResidentPolicy {
    let recorder = RecorderPolicy::initial();
    ResidentPolicy {
        stream: StreamLimits {
            max_bars_per_tf: 1024,
            max_zones: 4096,
            max_revisions: 16384,
            max_live_members: 4096,
        },
        inputs: DecisionInputPolicy {
            barrier: BarrierPolicy::INITIAL,
            max_pending_events: 128,
            max_pending_bytes: 256 * 1024,
            retained_minutes: 16,
            official_mark_window: recorder.mark_official_window,
            mark_close_grace: recorder.rollup_close_grace,
        },
        live: LivePolicy::initial(),
        recorder,
    }
}

#[test]
fn guarded_seed_pit_and_pinned_identity_survive_future_lake_growth() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let spec = fixture_spec(dir.path())?;
    for symbol in CORE_SYMBOLS {
        let rows: Vec<_> = (0..60)
            .filter(|i| symbol != Symbol::BTC || *i != 10)
            .map(|i| row(FROM + i * MIN, 0, FROM + (i + 1) * MIN, 100_000_000_000))
            .collect();
        ingest(dir.path(), symbol, &rows, "initial")?;
    }
    let initial = ResidentSeed::load(&spec, starts())?;
    let original = initial.books[&Symbol::BTC].capture_snapshot_checked(Ts(CUT))?;
    let prepared = PreparedResident::prepare(&spec, initial, policy(), None)?;
    let pinned = prepared.genesis().clone();
    for symbol in CORE_SYMBOLS {
        ingest(
            dir.path(),
            symbol,
            &[row(CUT, 0, CUT + MIN, 100_000_000_000)],
            "future",
        )?;
    }
    ingest(
        dir.path(),
        Symbol::BTC,
        &[row(FROM + 10 * MIN, 0, CUT + MIN, 200_000_000_000)],
        "late-original",
    )?;
    let loaded = ResidentSeed::load(&spec, starts())?;
    assert_eq!(
        loaded.books[&Symbol::BTC].capture_snapshot_checked(Ts(CUT))?,
        original
    );
    let unchanged = PreparedResident::prepare(&spec, loaded, policy(), Some(&pinned))?;
    assert_eq!(unchanged.genesis(), &pinned);
    // Store bars admit only revision zero. Use another actual original source, rather than
    // inventing a correction path: its previously absent minute was visible at the seed cut.
    let other = tempfile::tempdir()?;
    let other_spec = fixture_spec(other.path())?;
    for symbol in CORE_SYMBOLS {
        let rows: Vec<_> = (0..60)
            .map(|i| {
                row(
                    FROM + i * MIN,
                    0,
                    FROM + (i + 1) * MIN,
                    if symbol == Symbol::BTC && i == 10 {
                        150_000_000_000
                    } else {
                        100_000_000_000
                    },
                )
            })
            .collect();
        ingest(other.path(), symbol, &rows, "different-original")?;
    }
    let changed = ResidentSeed::load(&other_spec, starts())?;
    assert_ne!(
        changed.books[&Symbol::BTC].capture_snapshot_checked(Ts(CUT))?,
        original
    );
    assert!(PreparedResident::prepare(&other_spec, changed, policy(), Some(&pinned)).is_err());
    let locked = dir.path().join("locked.jsonl");
    ledger(&locked, true)?;
    let mut lock_spec = spec;
    lock_spec.ledger = locked;
    let error = ResidentSeed::load(&lock_spec, starts())
        .err()
        .ok_or("FINAL_LOCK seed unexpectedly loaded")?;
    assert!(error.to_string().contains("FINAL_LOCK"), "{error}");
    Ok(())
}

fn artifact_limits() -> crypto_store::checkpoint::CheckpointLimits {
    crypto_store::checkpoint::CheckpointLimits {
        max_file_bytes: 64 << 20,
        max_frame_bytes: 4 << 20,
        max_frame_uncompressed_bytes: 4 << 20,
        max_tokens: 1_000_000,
        max_text_bytes: 32 << 20,
        max_scalar_bytes: 65536,
        max_depth: 128,
        frame_rows: 4096,
        frame_text_bytes: 65536,
    }
}

fn rich_seed_context() -> crypto_runtime::replay::context::ContextSeries {
    use crypto_domain::num::{Dur, Px, Rate, Vol};
    use crypto_map::liquidation::{LiqInputs, LiqMinute, LiqOiPoint, LiqTopPoint, LiqVenuePoint};
    use crypto_runtime::replay::context::{
        ContextSeries, FundingPoint, LiqSeries, PositioningPoint,
    };
    use crypto_scenario::micro::{AggIdRange, TapeMinute, TradeMinuteStats, TradeRollup1m};
    ContextSeries {
        trades: vec![
            TradeRollup1m {
                open_time: Ts(FROM),
                available_at: Ts(FROM + MIN),
                tape: TapeMinute::Complete(TradeMinuteStats {
                    taker_buy: Vol(1i128 << 100),
                    taker_sell: Vol(17),
                    agg_ids: Some(AggIdRange {
                        first: u64::MAX - 1,
                        last: u64::MAX,
                    }),
                }),
            },
            TradeRollup1m {
                open_time: Ts(FROM + MIN),
                available_at: Ts(FROM + 2 * MIN),
                tape: TapeMinute::Gapped,
            },
            TradeRollup1m {
                open_time: Ts(FROM + 2 * MIN),
                available_at: Ts(FROM + 3 * MIN),
                tape: TapeMinute::Complete(TradeMinuteStats {
                    taker_buy: Vol(0),
                    taker_sell: Vol(0),
                    agg_ids: None,
                }),
            },
        ],
        trade_coverage: vec![
            (Ts(FROM), Ts(FROM + 3 * MIN)),
            (Ts(FROM + 7 * MIN), Ts(CUT)),
        ],
        funding: vec![FundingPoint {
            funding_time: Ts(FROM),
            admitted_at: Ts(FROM + 3 * MIN),
            interval: Dur(60 * MIN),
            rate: Rate(-123_457),
        }],
        funding_coverage: vec![(Ts(FROM), Ts(CUT))],
        // Preserve the original archive's tuple, including a row whose latency-model admission
        // is after seed_at. Reopening must never rerun or rewrite its admission mapping.
        positioning: vec![PositioningPoint {
            snapshot_at: Ts(CUT - 5 * MIN),
            admitted_at: Ts(CUT + 4 * MIN),
            crowd: Rate(175_000_003),
            top: Rate(225_000_009),
        }],
        positioning_coverage: vec![(Ts(FROM), Ts(CUT))],
        liquidation: Some(LiqSeries {
            data_start: Ts(FROM),
            inputs: LiqInputs {
                minutes: vec![LiqMinute {
                    open_time: Ts(FROM),
                    admitted_at: Ts(FROM + MIN),
                    high: Px(100_000_000_100),
                    low: Px(99_999_999_900),
                    volume: Vol(100_000_000),
                    quote_volume: Vol(100_000_000_000),
                    taker_buy_quote: Vol(50_000_000_000),
                }],
                oi: vec![LiqOiPoint {
                    at: Ts(FROM),
                    admitted_at: Ts(FROM + 5 * MIN),
                    open_interest: Vol(1i128 << 80),
                }],
                top: vec![LiqTopPoint {
                    at: Ts(FROM),
                    admitted_at: Ts(FROM + 5 * MIN),
                    ratio: Rate(225_000_009),
                }],
                hyperliquid: vec![LiqVenuePoint {
                    sample_time: Ts(FROM + 1_234),
                    admitted_at: Ts(FROM + MIN),
                    open_interest: Vol(1i128 << 75),
                    max_leverage: 50,
                }],
            },
        }),
    }
}

#[test]
fn original_seed_artifact_is_lossless_and_independent_of_mutable_lake() -> Fallible<()> {
    use crypto_domain::snapshot::SnapshotLimits;
    let dir = tempfile::tempdir()?;
    let spec = fixture_spec(dir.path())?;
    for symbol in CORE_SYMBOLS {
        let rows: Vec<_> = (0..60)
            .filter(|i| symbol != Symbol::BTC || *i != 10)
            .map(|i| row(FROM + i * MIN, 0, FROM + (i + 1) * MIN, 100_000_000_000))
            .collect();
        ingest(dir.path(), symbol, &rows, "original-artifact")?;
    }
    let mut original = ResidentSeed::load(&spec, starts())?;
    original.contexts.insert(Symbol::BTC, rich_seed_context());
    let artifact =
        original.publish_artifact(&spec, dir.path(), "original-seed", artifact_limits())?;
    assert_eq!(
        original.publish_artifact(&spec, dir.path(), "original-seed", artifact_limits())?,
        artifact
    );
    assert!(artifact.path.ends_with(".cpipc"));
    let books: BTreeMap<_, _> = CORE_SYMBOLS
        .into_iter()
        .map(|symbol| {
            Ok((
                symbol,
                original.books[&symbol].capture_snapshot_checked(Ts(CUT))?,
            ))
        })
        .collect::<Fallible<_>>()?;
    let contexts = original.contexts.clone();
    let prepared = PreparedResident::prepare(&spec, original, policy(), None)?;
    let pinned = prepared.genesis();
    // This path has no lake or ledger. Artifact reopening authenticates the original owners;
    // it does not substitute data from a later/current source namespace.
    let mut unavailable_lake = spec.clone();
    unavailable_lake.lake_root = dir.path().join("never-created-lake");
    unavailable_lake.ledger = dir.path().join("never-created-ledger");
    let owner_limits = SnapshotLimits {
        max_entries: 100_000,
        max_string_bytes: 1 << 20,
    };
    let restored = ResidentSeed::read_artifact(
        &unavailable_lake,
        dir.path(),
        &artifact,
        pinned,
        artifact_limits(),
        owner_limits,
    )?;
    for symbol in CORE_SYMBOLS {
        assert_eq!(
            restored.books[&symbol].capture_snapshot_checked(Ts(CUT))?,
            books[&symbol]
        );
        assert_eq!(restored.contexts[&symbol].trades, contexts[&symbol].trades);
        assert_eq!(
            restored.contexts[&symbol].funding,
            contexts[&symbol].funding
        );
        assert_eq!(
            restored.contexts[&symbol].positioning,
            contexts[&symbol].positioning
        );
        assert_eq!(
            restored.contexts[&symbol].trade_coverage,
            contexts[&symbol].trade_coverage
        );
        assert_eq!(
            restored.contexts[&symbol].funding_coverage,
            contexts[&symbol].funding_coverage
        );
        assert_eq!(
            restored.contexts[&symbol].positioning_coverage,
            contexts[&symbol].positioning_coverage
        );
        assert_eq!(
            restored.contexts[&symbol].liquidation,
            contexts[&symbol].liquidation
        );
        assert_eq!(
            restored.contexts[&symbol].capture_snapshot_identity()?,
            contexts[&symbol].capture_snapshot_identity()?
        );
    }
    let prepared_again = PreparedResident::prepare(&spec, restored, policy(), Some(pinned))?;
    assert_eq!(prepared_again.genesis(), pinned);
    let mut changed_spec = spec.clone();
    changed_spec.tick = crypto_domain::num::Px(spec.tick.0 + 1);
    assert!(
        ResidentSeed::read_artifact(
            &changed_spec,
            dir.path(),
            &artifact,
            pinned,
            artifact_limits(),
            owner_limits,
        )
        .is_err()
    );
    assert!(
        ResidentSeed::read_artifact(
            &spec,
            dir.path(),
            &artifact,
            pinned,
            artifact_limits(),
            SnapshotLimits {
                max_entries: 100,
                ..owner_limits
            }
        )
        .is_err()
    );
    assert!(
        ResidentSeed::read_artifact(
            &spec,
            dir.path(),
            &artifact,
            pinned,
            artifact_limits(),
            SnapshotLimits {
                max_string_bytes: 1,
                ..owner_limits
            },
        )
        .is_err()
    );
    let mut small_file = artifact_limits();
    small_file.max_file_bytes = artifact.bytes - 1;
    small_file.max_frame_bytes = small_file.max_file_bytes;
    assert!(
        ResidentSeed::read_artifact(
            &spec,
            dir.path(),
            &artifact,
            pinned,
            small_file,
            owner_limits
        )
        .is_err()
    );
    // An authenticated alternate artifact still cannot replace the pinned original genesis.
    let mut changed = ResidentSeed::load(&spec, starts())?;
    let alternate =
        changed.publish_artifact(&spec, dir.path(), "original-seed", artifact_limits())?;
    assert_ne!(alternate.sha256, artifact.sha256);
    assert!(
        ResidentSeed::read_artifact(
            &spec,
            dir.path(),
            &alternate,
            pinned,
            artifact_limits(),
            owner_limits
        )
        .is_err()
    );
    Ok(())
}
