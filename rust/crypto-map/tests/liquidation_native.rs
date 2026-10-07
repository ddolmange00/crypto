//! Actual interval arithmetic and accumulator consumption across the immutable/native seam.
use crypto_domain::num::{Dur, Px, Rate, Ts, Vol};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use crypto_map::liquidation::input_view::LiqInputView;
use crypto_map::liquidation::interval::build_interval_plan_view;
use crypto_map::liquidation::{
    LiqInputs, LiqMapPolicy, LiqMapRunner, LiqMinute, LiqOiPoint, LiqTopPoint, LiqVenuePoint,
};
const MIN: i64 = Dur::MINUTE.0;
const E8: i64 = 100_000_000;
fn minute(open: i64, admitted: i64) -> LiqMinute {
    LiqMinute {
        open_time: Ts(open),
        admitted_at: Ts(admitted),
        high: Px(100_005 * E8),
        low: Px(99_995 * E8),
        volume: Vol(10 * i128::from(E8)),
        quote_volume: Vol(1_000_000 * i128::from(E8)),
        taker_buy_quote: Vol(700_000 * i128::from(E8)),
    }
}
fn sources() -> (LiqInputs, LiqInputs) {
    let seed = LiqInputs {
        minutes: (0..5).map(|i| minute(i * MIN, (i + 1) * MIN)).collect(),
        oi: vec![
            LiqOiPoint {
                at: Ts(0),
                admitted_at: Ts(MIN),
                open_interest: Vol(1000 * i128::from(E8)),
            },
            LiqOiPoint {
                at: Ts(5 * MIN),
                admitted_at: Ts(6 * MIN),
                open_interest: Vol(1010 * i128::from(E8)),
            },
        ],
        ..LiqInputs::default()
    };
    let native = LiqInputs {
        minutes: (5..10).map(|i| minute(i * MIN, (i + 1) * MIN)).collect(),
        oi: vec![LiqOiPoint {
            at: Ts(10 * MIN),
            admitted_at: Ts(11 * MIN),
            open_interest: Vol(1020 * i128::from(E8)),
        }],
        top: vec![
            LiqTopPoint {
                at: Ts(5 * MIN),
                admitted_at: Ts(6 * MIN),
                ratio: Rate(E8),
            },
            LiqTopPoint {
                at: Ts(10 * MIN),
                admitted_at: Ts(11 * MIN),
                ratio: Rate(3 * E8),
            },
        ],
        hyperliquid: vec![
            LiqVenuePoint {
                sample_time: Ts(5 * MIN - 1),
                admitted_at: Ts(6 * MIN),
                open_interest: Vol(100 * i128::from(E8)),
                max_leverage: 40,
            },
            LiqVenuePoint {
                sample_time: Ts(10 * MIN - 1),
                admitted_at: Ts(11 * MIN),
                open_interest: Vol(110 * i128::from(E8)),
                max_leverage: 40,
            },
        ],
    };
    (seed, native)
}
fn policy() -> LiqMapPolicy {
    LiqMapPolicy {
        epoch: Dur(10 * MIN),
        ..LiqMapPolicy::INITIAL
    }
}
#[test]
fn original_map_consumes_native_oi_quote_taker_top_and_actual_venue_only_at_admission()
-> Result<(), Box<dyn std::error::Error>> {
    let (seed, native) = sources();
    let policy = policy();
    assert!(
        build_interval_plan_view(
            LiqInputView::with_native(&seed, &native, Ts(10 * MIN)),
            Symbol::BTC,
            Ts(5 * MIN),
            &policy
        )
        .is_none()
    );
    let plan = build_interval_plan_view(
        LiqInputView::with_native(&seed, &native, Ts(11 * MIN)),
        Symbol::BTC,
        Ts(5 * MIN),
        &policy,
    )
    .ok_or("native plan")?;
    assert_eq!(plan.admitted_at, Ts(11 * MIN));
    assert!(plan.has_primary_oi && plan.has_venue_oi);
    assert_eq!(plan.venues.len(), 2);
    assert_eq!(plan.venues[0].delta, 10 * i128::from(E8));
    assert!(
        plan.slices
            .iter()
            .all(|s| s.vwap == Px(100_000 * E8) && s.p_long_ppm == 850_000)
    );
    let mut runner = LiqMapRunner::new(Symbol::BTC, policy, seed.clone(), Ts(0))?;
    runner.read_snapshot(Ts(10 * MIN))?;
    let actual = runner
        .read_snapshot_with_inputs(Ts(11 * MIN), &native)?
        .ok_or("native accumulator")?;
    assert_eq!(actual.intervals, 2);
    assert_eq!(actual.intervals_with_oi, 2);
    assert_eq!(actual.intervals_with_venue, 1);
    let mut neutral = native.clone();
    neutral.top[1].ratio = Rate(E8);
    let mut twin = LiqMapRunner::new(Symbol::BTC, policy, seed, Ts(0))?;
    let neutral = twin
        .read_snapshot_with_inputs(Ts(11 * MIN), &neutral)?
        .ok_or("neutral map")?;
    assert!(
        actual.buckets.iter().map(|b| b.long_liq.0).sum::<i128>()
            > neutral.buckets.iter().map(|b| b.long_liq.0).sum::<i128>()
    );
    Ok(())
}
#[test]
fn delayed_extra_source_cannot_rewrite_processed_cut_when_cold_restored()
-> Result<(), Box<dyn std::error::Error>> {
    let (seed, mut native) = sources();
    native.top.clear();
    native.hyperliquid.clear();
    let policy = policy();
    let mut runner = LiqMapRunner::new(Symbol::BTC, policy, seed.clone(), Ts(0))?;
    runner.read_snapshot_with_inputs(Ts(11 * MIN), &native)?;
    let (_, late) = sources();
    native.top = late.top;
    native.hyperliquid = late.hyperliquid;
    for row in &mut native.top {
        row.admitted_at = Ts(12 * MIN);
    }
    for row in &mut native.hyperliquid {
        row.admitted_at = Ts(12 * MIN);
    }
    let expected = runner.read_snapshot_with_inputs(Ts(13 * MIN), &native)?;
    let saved = runner.capture_snapshot_checked(Ts(13 * MIN))?;
    let mut fresh = LiqMapRunner::new(Symbol::BTC, policy, seed, Ts(0))?;
    let prepared = fresh.prepare_snapshot_with_inputs(
        saved,
        Ts(13 * MIN),
        SnapshotLimits {
            max_entries: 1000,
            max_string_bytes: 1000,
        },
        &native,
    )?;
    fresh.apply_snapshot(prepared);
    assert_eq!(
        fresh.read_snapshot_with_inputs(Ts(13 * MIN), &native)?,
        expected
    );
    assert_eq!(expected.ok_or("map")?.intervals_with_venue, 0);
    Ok(())
}
#[test]
fn immutable_seed_value_correction_is_refused_without_changing_runner()
-> Result<(), Box<dyn std::error::Error>> {
    let (seed, mut native) = sources();
    let runner = LiqMapRunner::new(Symbol::BTC, policy(), seed.clone(), Ts(0))?;
    native.minutes.insert(0, seed.minutes[0]);
    runner.validate_native_inputs(&native)?;
    native.minutes[0].taker_buy_quote.0 += 1;
    assert!(runner.validate_native_inputs(&native).is_err());
    Ok(())
}

#[test]
fn oversized_native_oi_returns_arithmetic_refusal_instead_of_panicking()
-> Result<(), Box<dyn std::error::Error>> {
    let native = LiqInputs {
        minutes: vec![minute(0, MIN)],
        oi: vec![
            LiqOiPoint {
                at: Ts(0),
                admitted_at: Ts(MIN),
                open_interest: Vol(1),
            },
            LiqOiPoint {
                at: Ts(5 * MIN),
                admitted_at: Ts(6 * MIN),
                open_interest: Vol(i128::MAX / 2),
            },
        ],
        ..LiqInputs::default()
    };
    let mut runner = LiqMapRunner::new(Symbol::BTC, policy(), LiqInputs::default(), Ts(0))?;
    let refusal = runner
        .read_snapshot_with_inputs(Ts(6 * MIN), &native)
        .err()
        .ok_or("arithmetic refusal")?;
    assert!(refusal.to_string().contains("arithmetic overflow"));
    Ok(())
}
