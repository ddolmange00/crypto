//! The normal Kernel consumes the same confirmed Tape with borrowed complete history or an
//! owned seed that must derive future H1/H4 history from admitted minutes. No injected map.
mod kernel_fixture;
#[path = "kernel_stream_history/seed_tail.rs"]
mod seed_tail;

use crypto_domain::bar::Bar;
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_map::producers::{MapStream, StreamLimits};
use crypto_runtime::dump::book::{BarBook, MAP_TFS};
use crypto_runtime::kernel::{Kernel, KernelConfig, KernelError, OwnedSymbolSource, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use kernel_fixture::{Fallible, HOUR, MINUTE, SYNTH_START};
use std::collections::BTreeSet;

// Fixture capacity, not production tuning: 371 daily bars meet the unchanged D1 minimum and
// cover the default H1/H4 lookbacks. The 32h Tape crosses eight new H4 closes after the seed.
const SEED_DAYS: i64 = 371;
const LIVE_HOURS: i64 = 32;

fn limits() -> StreamLimits {
    StreamLimits {
        max_bars_per_tf: 10_000,
        max_zones: 20_000,
        max_revisions: 1_000_000,
        max_live_members: 20_000,
    }
}

fn candle(minute: i64) -> Fallible<Bar> {
    let price = |m: i64| {
        let h = m as f64 / 60.0;
        10_000.0
            + 600.0 * (std::f64::consts::TAU * h / 96.0).sin()
            + 160.0 * (std::f64::consts::TAU * h / 12.0).sin()
            + 20.0 * (std::f64::consts::TAU * h / 0.5).sin()
    };
    let (open, close) = (price(minute), price(minute + 1));
    kernel_fixture::minute_bar(
        SYNTH_START + minute * MINUTE,
        open,
        open.max(close) + 1.0,
        open.min(close) - 1.0,
        close,
    )
}

fn history() -> Fallible<(BarBook, BarBook, Vec<Bar>)> {
    history_with(None)
}

/// Complete and seed books; both keep 15m bars from `m15_from` when given (D-50 15m sTF).
fn history_with(m15_from: Option<Ts>) -> Fallible<(BarBook, BarBook, Vec<Bar>)> {
    let create = || -> Fallible<BarBook> {
        Ok(match m15_from {
            Some(from) => BarBook::create_with_m15(Venue::BinanceUm, Symbol::BTC, from)?,
            None => BarBook::new(Venue::BinanceUm, Symbol::BTC)?,
        })
    };
    let mut complete = create()?;
    let mut seed = create()?;
    let mut decisions = Vec::new();
    for minute in -SEED_DAYS * 24 * 60..LIVE_HOURS * 60 {
        let bar = candle(minute)?;
        complete.apply_minute(bar.clone())?;
        if minute < 0 {
            seed.apply_minute(bar.clone())?;
        } else {
            decisions.push(bar.clone());
        }
        if (minute + 1) % 1440 == 0 {
            complete.materialize_through(bar.close_time()?)?;
            if minute < 0 {
                seed.materialize_through(bar.close_time()?)?;
            }
        }
    }
    complete.materialize_through(Ts(SYNTH_START + LIVE_HOURS * HOUR))?;
    seed.materialize_through(Ts(SYNTH_START))?;
    Ok((complete, seed, decisions))
}

#[test]
fn owned_seed_derives_future_history_with_identical_kernel_transitions() -> Fallible<()> {
    let config = kernel_fixture::synthetic_config()?;
    assert!(config.injections.is_empty());
    let (complete, seed, bars) = history()?;
    let mapped = run_owned_against_borrowed(&config, complete, seed, bars)?;
    for (tf, hour) in [("H1", 1), ("H1", 32), ("H4", 4), ("H4", 32)] {
        assert!(
            mapped.contains(&(tf.into(), Ts(SYNTH_START + hour * HOUR))),
            "new {tf} close at +{hour}h must apply a nonempty real map"
        );
    }
    Ok(())
}

/// D-50: an owned (resident) history with a 15m lane derives 15m bars and pivots from admitted
/// minutes, checkpoints and restores its 15m sections mid-run, and steps exactly like the
/// borrowed replay of the same complete history.
#[test]
fn owned_m15_lane_matches_borrowed_replay_across_owned_checkpoint() -> Fallible<()> {
    let mut config = kernel_fixture::synthetic_config()?;
    config.stfs = vec![Tf::M15, Tf::H1, Tf::H4];
    let m15_from = crypto_runtime::dump::map_close::compute_m15_history_start(
        &config.stfs,
        &config.policies.map,
        Ts(SYNTH_START),
        config.trend_bars,
    )?
    .ok_or("15m sTF keeps 15m bars")?;
    let (complete, seed, bars) = history_with(Some(m15_from))?;
    assert!(seed.is_tracking_m15() && complete.is_tracking_m15());
    assert!(
        seed.read_closed(Tf::M15, Ts(i64::MIN), Ts(SYNTH_START))
            .is_some_and(|closed| !closed.is_empty())
    );
    let mapped = run_owned_against_borrowed(&config, complete, seed, bars)?;
    assert!(
        mapped
            .iter()
            .any(|(tf, at)| tf == "M15" && at.0 % HOUR != 0),
        "a 15m close between hours must apply a nonempty real map"
    );
    for (tf, hour) in [("H1", 1), ("H1", 32), ("H4", 4), ("H4", 32)] {
        assert!(
            mapped.contains(&(tf.into(), Ts(SYNTH_START + hour * HOUR))),
            "new {tf} close at +{hour}h must still apply a nonempty real map"
        );
    }
    Ok(())
}

/// Steps the borrowed (complete history) and owned (seed + admitted minutes) kernels over the same
/// Tape, restoring the owned history from a checkpoint mid-run; returns the nonempty map closes.
fn run_owned_against_borrowed(
    config: &KernelConfig,
    complete: BarBook,
    seed: BarBook,
    bars: Vec<Bar>,
) -> Fallible<BTreeSet<(String, Ts)>> {
    let history_start = Ts(SYNTH_START - SEED_DAYS * 24 * HOUR);
    let last_close = Ts(SYNTH_START + LIVE_HOURS * HOUR);
    for tf in [Tf::H1, Tf::H4] {
        assert!(
            complete
                .read_closed(tf, Ts(SYNTH_START), last_close)
                .is_some_and(|closed| !closed.is_empty())
        );
        assert!(
            seed.read_closed(tf, Ts(SYNTH_START), Ts(SYNTH_START))
                .is_some_and(|closed| closed.is_empty()),
            "owned seed cannot preload future {tf:?} bars"
        );
    }
    let mut borrowed = Kernel::create(
        config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &complete,
            history_start,
            last_close,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    let mut owned = Kernel::create_owned(
        config,
        vec![OwnedSymbolSource {
            symbol: Symbol::BTC,
            book: seed,
            history_start,
            last_close: Ts(SYNTH_START),
            context: &EMPTY_CONTEXT,
            limits: limits(),
        }],
        None,
    )?;
    let mut mapped = BTreeSet::new();
    let mut level_events = 0;
    for bar in bars {
        let step = kernel_fixture::bar_step(&bar)?;
        let expected = borrowed.step(&step.batch, &step.payloads)?;
        let actual = owned.step(&step.batch, &step.payloads)?;
        assert_eq!(actual, expected, "decision {:?}", step.batch.decision_at);
        assert_eq!(owned.chain(), borrowed.chain());
        if step.batch.decision_at == Ts(SYNTH_START + 8 * HOUR + MINUTE) {
            restore_owned_history(&mut owned, step.batch.decision_at, config)?;
            assert_eq!(owned.chain(), borrowed.chain());
            assert_eq!(
                owned.state().build_summary(),
                borrowed.state().build_summary()
            );
        }
        for row in actual {
            if row.kind == K::MapRevision
                && row.payload["views"]
                    .as_array()
                    .is_some_and(|views| !views.is_empty())
            {
                mapped.insert((
                    row.payload["stf"].as_str().ok_or("map stf")?.to_string(),
                    row.available_at,
                ));
            }
            if row.kind == K::LevelEvent {
                level_events += 1;
            }
        }
    }
    assert!(level_events > 0, "actual LSM transitions must be exercised");
    assert_eq!(
        owned.state().build_summary(),
        borrowed.state().build_summary()
    );
    assert!(owned.quarantined().is_empty());
    Ok(mapped)
}

fn restore_owned_history(kernel: &mut Kernel<'_>, at: Ts, config: &KernelConfig) -> Fallible<()> {
    let budget = SnapshotLimits {
        max_entries: 20_000_000,
        max_string_bytes: 1_000_000,
    };
    let started = std::time::Instant::now();
    let mut saved = kernel.capture_owned_history_snapshot(at)?;
    let wire = serde_json::to_vec(&saved)?;
    // A pre-retention checkpoint carries cumulative revisions. Rebuild that exact producer
    // from its authenticated bar prefix, without introducing any future bars or new decisions.
    for symbol in &mut saved.symbols {
        let current = MapStream::restore_snapshot_checked(
            symbol.stream.clone(),
            symbol.symbol,
            config.tick,
            &config.policies.map,
            symbol.limits,
            at,
            budget,
        )?;
        let producer_at = current.read_applied_at().ok_or("producer cut")?;
        let m15 = current.is_tracking_m15().then_some(Tf::M15);
        let mut bars = Vec::new();
        for tf in MAP_TFS.into_iter().chain(m15) {
            bars.extend_from_slice(current.read_retained_bars(tf)?);
        }
        let mut cumulative = if m15.is_some() {
            MapStream::create_with_m15(
                symbol.symbol,
                config.tick,
                &config.policies.map,
                symbol.limits,
            )?
        } else {
            MapStream::new(
                symbol.symbol,
                config.tick,
                &config.policies.map,
                symbol.limits,
            )?
        };
        cumulative.apply_closed(&bars, producer_at)?;
        let counts = cumulative.measure_book();
        assert!(
            counts.revisions > counts.zones,
            "actual obsolete revision prefix"
        );
        symbol.stream = cumulative.capture_snapshot_checked(at)?;
    }
    let capture_ms = started.elapsed().as_millis();
    let restored_at = std::time::Instant::now();
    kernel.restore_owned_history_snapshot_checked(saved, at, budget)?;
    let restore_ms = restored_at.elapsed().as_millis();
    assert_eq!(
        serde_json::to_vec(&kernel.capture_owned_history_snapshot(at)?)?,
        wire,
        "a checkpoint taken immediately after cold restore must already be compact"
    );
    eprintln!(
        "owned history checkpoint: bytes={}, capture_json_ms={capture_ms}, decode_restore_ms={restore_ms}",
        wire.len()
    );
    Ok(())
}

#[test]
fn owned_seed_refuses_unmaterialized_future_minute() -> Fallible<()> {
    let config = kernel_fixture::synthetic_config()?;
    let mut book = BarBook::new(Venue::BinanceUm, Symbol::BTC)?;
    // This minute has no future derived H1 bar yet. Validation must inspect the aggregator's
    // native-minute watermark rather than only the map TF series.
    book.apply_minute(candle(0)?)?;
    let result = Kernel::create_owned(
        &config,
        vec![OwnedSymbolSource {
            symbol: Symbol::BTC,
            book,
            history_start: Ts(SYNTH_START),
            last_close: Ts(SYNTH_START),
            context: &EMPTY_CONTEXT,
            limits: limits(),
        }],
        None,
    );
    assert!(result.is_err(), "seed contains a minute after its PIT cut");
    Ok(())
}

#[test]
fn owned_history_refusal_stays_latched_for_a_valid_successor_minute() -> Fallible<()> {
    let config = kernel_fixture::synthetic_config()?;
    let create = || -> Fallible<Kernel<'_>> {
        let mut book = BarBook::new(Venue::BinanceUm, Symbol::BTC)?;
        book.apply_minute(candle(-1)?)?;
        Ok(Kernel::create_owned(
            &config,
            vec![OwnedSymbolSource {
                symbol: Symbol::BTC,
                book,
                history_start: Ts(SYNTH_START - MINUTE),
                last_close: Ts(SYNTH_START),
                context: &EMPTY_CONTEXT,
                limits: limits(),
            }],
            None,
        )?)
    };
    let mut owned = create()?;
    let checkpoint = owned.capture_owned_history_snapshot(config.genesis_at)?;
    let summary = owned.state().build_summary();
    let chain = *owned.chain();
    // No earlier decision exists: the kernel accepts this valid first barrier and finalized
    // payload. The minute reaches DriverHistory, which rejects its close equal to the seed cut.
    let repeated_seed = kernel_fixture::bar_step(&candle(-1)?)?;
    let error = owned
        .step(&repeated_seed.batch, &repeated_seed.payloads)
        .err()
        .ok_or("a seed minute cannot be appended as a new live minute")?;
    assert!(matches!(
        &error,
        KernelError::Dump(crypto_runtime::dump::DumpError::History(_))
    ));
    assert!(
        error
            .to_string()
            .contains("owned live minute does not follow seed cut"),
        "failure must originate in the actual history driver: {error}"
    );
    assert_eq!(owned.state().build_summary(), summary);
    assert_eq!(*owned.chain(), chain);

    assert!(
        owned
            .capture_owned_history_snapshot(config.genesis_at)
            .is_err()
    );
    assert!(
        owned
            .restore_owned_history_snapshot_checked(
                checkpoint,
                config.genesis_at,
                SnapshotLimits {
                    max_entries: 100_000,
                    max_string_bytes: 10_000
                }
            )
            .is_err(),
        "component import must not clear the existing history failure latch"
    );

    let normal = kernel_fixture::bar_step(&candle(0)?)?;
    let mut fresh = create()?;
    fresh.step(&normal.batch, &normal.payloads)?;
    let error = owned
        .step(&normal.batch, &normal.payloads)
        .err()
        .ok_or("valid input cannot revive a partially failed history owner")?;
    assert!(matches!(
        &error,
        KernelError::Dump(crypto_runtime::dump::DumpError::History(_))
    ));
    let detail = error.to_string();
    assert!(detail.contains("history refused earlier"), "{detail}");
    assert!(detail.contains("owned live minute does not follow seed cut"));
    assert_eq!(owned.state().build_summary(), summary);
    assert_eq!(*owned.chain(), chain);
    assert!(owned.quarantined().is_empty());
    Ok(())
}
