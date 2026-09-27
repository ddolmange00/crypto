//! Map producer 7 — liquidation map (PLAN I38-b C90-17): synthetic inputs, no IO.
//!
//! Contracts checked: (1) PIT — a snapshot at `T` equals the snapshot of a runner that never held
//! any row admitted after `T`; (2) start independence — two runners whose inputs start at different
//! epochs agree once both hold the reading epoch; (3) a rising-OI buy-dominated interval places long
//! liquidations below the entry at the isolated-equivalent prices, and a later bar trading through
//! them consumes exactly those buckets; (4) zone pressure names a concentrated band a cluster and a
//! flat one not; (5) determinism — the same inputs give the same snapshot.
use crypto_domain::num::{Dur, Money, Px, Rate, Ts, Vol};
use crypto_domain::symbol::Symbol;
use crypto_map::liquidation::{
    LiqBucket, LiqInputs, LiqMapPolicy, LiqMapRunner, LiqMapSnapshot, LiqMinute, LiqOiPoint,
    LiqTopPoint, ZoneSide, evaluate_zone_pressure,
};

const E8: i64 = 100_000_000;
const MIN: i64 = 60_000_000;
/// 2026-08-06T00:00:00Z, a Thursday = a 7-day epoch boundary of the Unix epoch.
const EPOCH_0: i64 = 1_785_974_400_000_000;

fn px(units: i64) -> Px {
    Px(units * E8)
}

/// Minutes `[from, from + count)` around `price`: taker buy share `buy_pct`, admitted at close.
fn minutes(from: i64, count: i64, price: i64, buy_pct: i64) -> Vec<LiqMinute> {
    (0..count)
        .map(|k| {
            let open = from + k * MIN;
            let volume = 10 * E8 as i128;
            let quote = volume * i128::from(price);
            LiqMinute {
                open_time: Ts(open),
                admitted_at: Ts(open + MIN),
                high: px(price + 5),
                low: px(price - 5),
                volume: Vol(volume),
                quote_volume: Vol(quote),
                taker_buy_quote: Vol(quote * i128::from(buy_pct) / 100),
            }
        })
        .collect()
}

/// 5m OI snapshots `[from, to]` rising by `step` coins each, admitted 5m after the snapshot.
fn oi(from: i64, to: i64, base: i64, step: i64) -> Vec<LiqOiPoint> {
    let mut out = Vec::new();
    let mut at = from;
    let mut value = base;
    while at <= to {
        out.push(LiqOiPoint {
            at: Ts(at),
            admitted_at: Ts(at + 5 * MIN),
            open_interest: Vol(i128::from(value) * i128::from(E8)),
        });
        at += 5 * MIN;
        value += step;
    }
    out
}

fn inputs(from: i64, to: i64, price: i64) -> LiqInputs {
    LiqInputs {
        minutes: minutes(from, (to - from) / MIN, price, 70),
        oi: oi(from, to, 1_000, 2),
        top: vec![LiqTopPoint {
            at: Ts(from),
            admitted_at: Ts(from + 5 * MIN),
            ratio: Rate(E8),
        }],
        hyperliquid: Vec::new(),
    }
}

fn run(inputs: LiqInputs, start: i64, at: i64) -> Result<Option<LiqMapSnapshot>, String> {
    let mut runner = LiqMapRunner::new(Symbol::BTC, LiqMapPolicy::INITIAL, inputs, Ts(start))
        .map_err(|e| e.to_string())?;
    runner.read_snapshot(Ts(at)).map_err(|e| e.to_string())
}

fn cut(mut full: LiqInputs, at: i64) -> LiqInputs {
    full.minutes.retain(|m| m.admitted_at.0 <= at);
    full.oi.retain(|p| p.admitted_at.0 <= at);
    full.top.retain(|p| p.admitted_at.0 <= at);
    full
}

#[test]
fn snapshot_reads_nothing_admitted_after_decision_time() -> Result<(), String> {
    let week = 7 * Dur::DAY.0;
    let end = EPOCH_0 + 2 * week;
    let full = inputs(EPOCH_0, end, 100_000);
    let at = EPOCH_0 + week + 3 * Dur::DAY.0 + 17 * MIN;
    let with_future = run(full.clone(), EPOCH_0, at)?;
    let without = run(cut(full, at), EPOCH_0, at)?;
    assert!(with_future.is_some(), "an epoch-old accumulator exists");
    assert_eq!(with_future, without);
    Ok(())
}

#[test]
fn map_is_independent_of_where_the_inputs_start() -> Result<(), String> {
    let week = 7 * Dur::DAY.0;
    let early = EPOCH_0 - week;
    let end = EPOCH_0 + 2 * week;
    let long = inputs(early, end, 100_000);
    let short = inputs(EPOCH_0, end, 100_000);
    let at = EPOCH_0 + week + Dur::DAY.0;
    let a = run(long, early, at)?;
    let b = run(short, EPOCH_0, at)?;
    assert!(
        a.is_some() && a == b,
        "both read the accumulator of epoch {EPOCH_0}"
    );
    // Before one epoch of history the map is not read.
    assert_eq!(
        run(inputs(EPOCH_0, end, 100_000), EPOCH_0, EPOCH_0 + Dur::DAY.0)?,
        None
    );
    Ok(())
}

fn mass(snapshot: &LiqMapSnapshot, pick: fn(&LiqBucket) -> i128) -> i128 {
    snapshot.buckets.iter().map(pick).sum()
}

#[test]
fn buy_side_new_exposure_liquidates_below_entry_and_a_flush_consumes_it() -> Result<(), String> {
    let week = 7 * Dur::DAY.0;
    let end = EPOCH_0 + week + Dur::DAY.0;
    let base = inputs(EPOCH_0, end, 100_000);
    let at = end;
    let map = run(base.clone(), EPOCH_0, at)?.ok_or("map")?;
    let long = mass(&map, |b| b.long_liq.0);
    let short = mass(&map, |b| b.short_liq.0);
    assert!(
        long > short,
        "70 % taker buys tilt new exposure long: {long} vs {short}"
    );
    // 10x long at 100000 with mmr 0.4 % = 90361.44: a long bucket holds it.
    let ten_x = map
        .buckets
        .iter()
        .find(|b| b.lo <= px(90_361) && px(90_361) < b.hi)
        .ok_or("10x long bucket")?;
    assert!(ten_x.long_liq.0 > 0);
    // A bar flushing to 95000 after `at` consumes every long bucket whose midpoint is ≥ 95000.
    let mut flushed = base;
    let mut flush = minutes(end, 1, 100_000, 50);
    flush[0].low = px(95_000);
    flushed.minutes.extend(flush);
    let after = run(flushed, EPOCH_0, end + MIN)?.ok_or("map")?;
    assert!(
        after
            .buckets
            .iter()
            .all(|b| b.mid() < px(95_000).0 || b.long_liq.0 == 0)
    );
    assert!(mass(&after, |b| b.long_liq.0) < long);
    assert!(
        after
            .buckets
            .iter()
            .any(|b| b.long_liq.0 > 0 && b.hi <= px(95_000))
    );
    Ok(())
}

#[test]
fn zone_pressure_names_a_concentrated_band_a_cluster() -> Result<(), String> {
    let policy = LiqMapPolicy::INITIAL;
    let bucket = |lo: i64, long: i128| LiqBucket {
        lo: px(lo),
        hi: px(lo + 100),
        long_liq: Money(long),
        short_liq: Money(0),
    };
    let mut buckets: Vec<LiqBucket> = (0..200)
        .map(|k| bucket(87_000 + 100 * k, 10 * E8 as i128))
        .collect();
    buckets[100] = bucket(97_000, 400 * E8 as i128);
    let snapshot = LiqMapSnapshot {
        symbol: Symbol::BTC,
        at: Ts(EPOCH_0),
        available_at: Ts(EPOCH_0),
        epoch: Ts(EPOCH_0),
        bucket_width: px(100),
        buckets,
        intervals: 100,
        intervals_with_oi: 100,
        intervals_with_venue: 0,
    };
    let hot = evaluate_zone_pressure(
        &snapshot,
        (px(97_050), px(97_100)),
        ZoneSide::Support,
        &policy,
    )
    .map_err(|e| e.to_string())?
    .ok_or("mass")?;
    assert!(hot.is_cluster, "{hot:?}");
    let flat = evaluate_zone_pressure(
        &snapshot,
        (px(95_500), px(95_600)),
        ZoneSide::Support,
        &policy,
    )
    .map_err(|e| e.to_string())?
    .ok_or("mass")?;
    assert!(!flat.is_cluster, "{flat:?}");
    let thin = LiqMapSnapshot {
        intervals_with_oi: 50,
        ..snapshot
    };
    assert_eq!(
        evaluate_zone_pressure(&thin, (px(97_050), px(97_100)), ZoneSide::Support, &policy)
            .map_err(|e| e.to_string())?,
        None,
        "OI coverage below the floor reads no pressure"
    );
    Ok(())
}

#[test]
fn same_inputs_give_the_same_snapshot() -> Result<(), String> {
    let week = 7 * Dur::DAY.0;
    let end = EPOCH_0 + week + 2 * Dur::DAY.0;
    let at = end - 3 * MIN;
    let a = run(inputs(EPOCH_0, end, 64_000), EPOCH_0, at)?;
    let b = run(inputs(EPOCH_0, end, 64_000), EPOCH_0, at)?;
    assert!(a.is_some());
    assert_eq!(a, b);
    Ok(())
}
