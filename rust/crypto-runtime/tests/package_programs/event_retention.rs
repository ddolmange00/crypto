//! Actual native LSM events across the six-day logical retention boundary.
//! No operating stores or recovered trading state; physical compaction must not decide visibility.
use super::super::{Fallible, kernel_fixture};
use super::first_fill::fixture::{config, source, warm_book};
use crypto_domain::bar::Bar;
use crypto_domain::level::{LevelEvent, LevelEventKind};
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_runtime::kernel::KernelConfig;
use crypto_runtime::kernel::event::StepInputs;
use crypto_runtime::kernel::symbol::{SymbolLane, SymbolStepOut};
use crypto_runtime::replay::driver::BookContext;
use crypto_runtime::strategy_registry::RegistryCardSelector;
use kernel_fixture::{HOUR, MINUTE, SYNTH_START};
use std::collections::BTreeMap;

fn boundary_input() -> Fallible<(Vec<Bar>, Ts)> {
    let mut bars = (0..120)
        .map(|i| kernel_fixture::minute_bar(SYNTH_START + i * MINUTE, 100.0, 100.05, 99.95, 100.0))
        .collect::<Fallible<Vec<_>>>()?;
    bars[60] = kernel_fixture::minute_bar(SYNTH_START + HOUR, 100.0, 100.05, 99.7, 100.0)?;
    // Runtime feed's documented six-day search window; the private producer module stays private.
    let boundary = Ts(SYNTH_START + HOUR + MINUTE + 6 * 24 * HOUR);
    for close in [boundary.0 - MINUTE, boundary.0, boundary.0 + MINUTE] {
        // Fresh native events on the other injected levels keep expired rows below the
        // physical compaction threshold. Logical visibility must still end at the boundary.
        bars.push(kernel_fixture::minute_bar(
            close - MINUTE,
            100.0,
            109.1,
            99.7,
            100.0,
        )?);
    }
    Ok((bars, boundary))
}

fn apply_at(
    config: &KernelConfig,
    lane: &mut SymbolLane<'_>,
    bar: Option<&Bar>,
    at: Ts,
) -> Fallible<SymbolStepOut> {
    let caps = BTreeMap::new();
    let selector = RegistryCardSelector {
        current: &config.package_registry,
        previous: &config.package_registry,
        observed: &caps,
        previous_observed: &caps,
        barrier: at,
        previous_barrier: Some(Ts(at.0 - MINUTE)),
    };
    let mut inputs = StepInputs::default();
    if let Some(bar) = bar {
        let step = kernel_fixture::bar_step(bar)?;
        inputs.bars.insert(
            Symbol::BTC,
            vec![(step.batch.events[0].event_id, bar.clone())],
        );
    }
    Ok(lane.apply_bars_and_closes(
        &inputs,
        at,
        &BookContext {
            campaigns: &[],
            fills: &[],
            btc: &[],
            packages: &selector,
            late: false,
        },
    )?)
}

fn seed_prefix(
    config: &KernelConfig,
    lane: &mut SymbolLane<'_>,
    bars: &[Bar],
) -> Fallible<LevelEvent> {
    let mut original = None;
    for bar in bars {
        let at = bar.close_time()?;
        let out = apply_at(config, lane, Some(bar), at)?;
        if at == Ts(SYNTH_START + HOUR + MINUTE) {
            original = out
                .events
                .iter()
                .find(|e| e.kind == LevelEventKind::Touch && e.view_id.level_id.0 == 11)
                .copied();
        }
    }
    original.ok_or_else(|| "actual original TOUCH".into())
}

#[test]
fn actual_retention_boundary_hides_expired_touch_while_fresh_other_tracks_remain() -> Fallible<()> {
    let config = config()?;
    let (bars, boundary) = boundary_input()?;
    let book = warm_book(&bars)?;
    let mut lane = SymbolLane::create(
        &config,
        source(&book, bars.last().ok_or("bars")?.close_time()?),
    )?;
    let old = seed_prefix(&config, &mut lane, &bars[..120])?;
    let mut fresh = Vec::new();
    for bar in &bars[120..] {
        let at = bar.close_time()?;
        fresh.extend(apply_at(&config, &mut lane, Some(bar), at)?.events);
        restore_inputs(&config, &mut lane, at)?;
        if at <= boundary {
            assert_eq!(lane.find_event(&old.idempotency_key()), Some(old));
            assert!(lane.read_track_events(old.track_id).contains(&old));
        } else {
            assert!(fresh.iter().any(|e| e.track_id != old.track_id));
            assert_eq!(lane.find_event(&old.idempotency_key()), None);
            assert!(!lane.read_track_events(old.track_id).contains(&old));
        }
    }
    let quiet = apply_at(&config, &mut lane, None, Ts(boundary.0 + 2 * MINUTE))?;
    assert!(quiet.events.is_empty());
    assert_eq!(lane.find_event(&old.idempotency_key()), None);
    for e in fresh {
        assert_eq!(lane.find_event(&e.idempotency_key()), Some(e));
        assert!(lane.read_track_events(e.track_id).contains(&e));
    }
    Ok(())
}

#[test]
fn actual_retention_expires_during_input_gap_and_accepts_fresh_recovery_events() -> Fallible<()> {
    let config = config()?;
    let (mut bars, boundary) = boundary_input()?;
    bars.truncate(120);
    let recovery_at = Ts(boundary.0 + HOUR - MINUTE);
    let recovered = kernel_fixture::minute_bar(recovery_at.0 - MINUTE, 100.0, 109.1, 99.7, 100.0)?;
    bars.push(recovered.clone());
    let book = warm_book(&bars)?;
    let mut lane = SymbolLane::create(&config, source(&book, recovery_at))?;
    let old = seed_prefix(&config, &mut lane, &bars[..120])?;
    let quiet = apply_at(&config, &mut lane, None, boundary)?;
    assert!(quiet.events.is_empty());
    assert_eq!(lane.find_event(&old.idempotency_key()), Some(old));
    assert!(lane.read_track_events(old.track_id).contains(&old));
    let quiet = apply_at(&config, &mut lane, None, Ts(boundary.0 + MINUTE))?;
    assert!(quiet.events.is_empty());
    restore_inputs(&config, &mut lane, Ts(boundary.0 + MINUTE))?;
    assert_eq!(lane.find_event(&old.idempotency_key()), None);
    let retained = lane.read_track_events(old.track_id);
    assert!(!retained.contains(&old));
    // A later native emission on this same track has not reached its own expiry yet.
    // Physical prefix compaction must retain it and reset the logical start correctly.
    assert!(!retained.is_empty());
    for event in retained {
        assert!(event.available_at >= Ts(boundary.0 + MINUTE - 6 * 24 * HOUR));
        assert_eq!(lane.find_event(&event.idempotency_key()), Some(event));
    }
    let recovery = apply_at(&config, &mut lane, Some(&recovered), recovery_at)?;
    assert!(!recovery.events.is_empty());
    for event in recovery.events {
        assert!(event.available_at > old.available_at);
        assert_eq!(lane.find_event(&event.idempotency_key()), Some(event));
        assert!(lane.read_track_events(event.track_id).contains(&event));
    }
    assert_eq!(lane.find_event(&old.idempotency_key()), None);
    assert!(!lane.read_track_events(old.track_id).contains(&old));
    Ok(())
}

fn restore_inputs(config: &KernelConfig, lane: &mut SymbolLane<'_>, at: Ts) -> Fallible<()> {
    let bytes = serde_json::to_vec(&lane.capture_input_snapshot(config.venue, at)?)?;
    lane.restore_input_snapshot_checked(
        serde_json::from_slice(&bytes)?,
        config.venue,
        at,
        crypto_domain::snapshot::SnapshotLimits {
            max_entries: 65536,
            max_string_bytes: 65536,
        },
    )?;
    assert_eq!(
        serde_json::to_vec(&lane.capture_input_snapshot(config.venue, at)?)?,
        bytes
    );
    Ok(())
}
