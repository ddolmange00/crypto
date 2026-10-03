//! I47 stance and missing-input contracts, entirely synthetic.
use crypto_domain::num::{Dur, E8, Ts, Vol};
use crypto_domain::scenario::{EvidenceSource, EvidenceStance};
use crypto_domain::symbol::Side;
use crypto_scenario::cot_ctx::{CotPolicy, CotWeek, evaluate_cot};
use crypto_scenario::data_axes::{AxisDirection, AxisReading};
use crypto_scenario::liquidity_ctx::{LiquidityPolicy, SupplyRow, evaluate_liquidity};
use crypto_scenario::oi_aggregate_ctx::{OiAggregatePolicy, OiAggregateRow, evaluate_oi_aggregate};
use crypto_scenario::sentiment_ctx::{SentimentPolicy, SentimentRow, evaluate_sentiment};

fn assert_stances(reading: Option<AxisReading>, source: EvidenceSource, support: Side) {
    let opposite = match support {
        Side::Long => Side::Short,
        Side::Short => Side::Long,
    };
    assert_eq!(
        reading
            .and_then(|r| r.item(source, support))
            .map(|i| i.stance),
        Some(EvidenceStance::Supporting)
    );
    assert_eq!(
        reading
            .and_then(|r| r.item(source, opposite))
            .map(|i| i.stance),
        Some(EvidenceStance::Conflicting)
    );
}

#[test]
fn sentiment_stances_silence_unknown_and_cadence() {
    let p = SentimentPolicy::INITIAL;
    for (value, side) in [(20, Side::Long), (80, Side::Short)] {
        let rows = [SentimentRow {
            at_us: 0,
            available_at_us: 1,
            value,
        }];
        assert_stances(
            evaluate_sentiment(&rows, Ts(1), &p),
            EvidenceSource::FearGreed,
            side,
        );
        assert!(evaluate_sentiment(&rows, Ts(0), &p).is_none());
        assert!(evaluate_sentiment(&rows, Ts(p.max_age.0 + 1), &p).is_none());
    }
    let rows = [SentimentRow {
        at_us: 0,
        available_at_us: 0,
        value: 50,
    }];
    assert_eq!(
        evaluate_sentiment(&rows, Ts(0), &p).map(|r| r.direction),
        Some(AxisDirection::Silent)
    );
    assert!(evaluate_sentiment(&[], Ts(0), &p).is_none());
}

#[test]
fn liquidity_exact_i128_change_stances_and_daily_gaps() {
    let p = LiquidityPolicy::INITIAL;
    let base = 25_000_000_000_000_000_000i128; // Above u64 too; no float conversion.
    for (change, side) in [(2, Side::Long), (-1, Side::Short)] {
        let mut rows: Vec<_> = (0..=30)
            .map(|day| SupplyRow {
                at_us: day * Dur::DAY.0,
                available_at_us: day * Dur::DAY.0 + 1,
                total_circulating_usd_e8: Vol(base),
            })
            .collect();
        rows[30].total_circulating_usd_e8 = Vol(base + base * change / 100);
        let at = Ts(30 * Dur::DAY.0 + 1);
        assert_stances(
            evaluate_liquidity(&rows, at, &p),
            EvidenceSource::StablecoinLiquidity,
            side,
        );
        assert!(evaluate_liquidity(&rows, Ts(at.0 - 1), &p).is_none());
        assert!(evaluate_liquidity(&rows, Ts(30 * Dur::DAY.0 + p.max_age.0 + 1), &p).is_none());
        rows.remove(15);
        assert!(evaluate_liquidity(&rows, at, &p).is_none());
    }
    let rows: Vec<_> = (0..=30)
        .map(|d| SupplyRow {
            at_us: d * Dur::DAY.0,
            available_at_us: d * Dur::DAY.0,
            total_circulating_usd_e8: Vol(base),
        })
        .collect();
    assert_eq!(
        evaluate_liquidity(&rows, Ts(30 * Dur::DAY.0), &p).map(|r| r.direction),
        Some(AxisDirection::Silent)
    );
    assert!(evaluate_liquidity(&rows[..25], Ts(30 * Dur::DAY.0), &p).is_none());
}

#[test]
fn cot_trailing_published_weeks_stances_and_missing_week() {
    let p = CotPolicy::INITIAL;
    let weeks = |last| {
        (0..52)
            .map(|k| CotWeek {
                as_of_us: k * p.cadence.0,
                release_at_us: k * p.cadence.0 + 3 * Dur::DAY.0,
                available_at_us: k * p.cadence.0 + 3 * Dur::DAY.0 + 1,
                net_oi_e8: Some(if k == 51 {
                    last
                } else if k % 2 == 0 {
                    E8 / 100
                } else {
                    -E8 / 100
                }),
            })
            .collect::<Vec<_>>()
    };
    for (last, side) in [(E8 / 2, Side::Short), (-E8 / 2, Side::Long)] {
        let mut rows = weeks(last);
        let at = Ts(rows[51].available_at_us);
        assert_stances(
            evaluate_cot(&rows, at, &p),
            EvidenceSource::CotPositioning,
            side,
        );
        assert!(evaluate_cot(&rows, Ts(at.0 - 1), &p).is_none());
        assert!(evaluate_cot(&rows[..25], Ts(rows[24].available_at_us), &p).is_none());
        assert!(evaluate_cot(&rows, Ts(rows[51].release_at_us + p.max_age.0 + 1), &p).is_none());
        rows[51].net_oi_e8 = None;
        assert!(evaluate_cot(&rows, at, &p).is_none());
        rows[51].net_oi_e8 = Some(last);
        rows[0].net_oi_e8 = None;
        assert!(
            evaluate_cot(&rows, at, &p).is_some(),
            "historical incomplete week skipped, not zero-filled"
        );
    }
    let rows = weeks(E8 / 100);
    assert_eq!(
        evaluate_cot(&rows, Ts(rows[51].available_at_us), &p).map(|r| r.direction),
        Some(AxisDirection::Silent)
    );
    let mut with_gaps = rows.clone();
    // 52 published complete weeks spanning 104 calendar weeks; missing weeks never count as zero.
    for row in &mut with_gaps {
        row.as_of_us *= 2;
        row.release_at_us = row.as_of_us + 3 * Dur::DAY.0;
        row.available_at_us = row.release_at_us + 1;
    }
    let mut sparse = Vec::new();
    for row in with_gaps {
        if !sparse.is_empty() {
            sparse.push(CotWeek {
                as_of_us: row.as_of_us - p.cadence.0,
                release_at_us: row.release_at_us - p.cadence.0,
                available_at_us: row.available_at_us - p.cadence.0,
                net_oi_e8: None,
            });
        }
        sparse.push(row);
    }
    let sparse_at = Ts(sparse.last().expect("fixture has 52 weeks").available_at_us);
    assert_eq!(
        evaluate_cot(&rows, Ts(rows[51].available_at_us), &p).map(|r| r.value_e8),
        evaluate_cot(&sparse, sparse_at, &p).map(|r| r.value_e8),
        "the lookback counts published complete weeks, not calendar slots"
    );
}

#[test]
fn oi_normalized_funding_stances_silence_and_incomplete_windows() {
    let p = OiAggregatePolicy::INITIAL;
    let venues = || vec!["binance".into(), "bybit".into()];
    let rows = |rate| {
        (0..24)
            .map(|k| OiAggregateRow {
                at_us: k * Dur::HOUR.0,
                available_at_us: k * Dur::HOUR.0 + 1,
                complete: true,
                aggregate_single_base_e8: Some(100),
                weighted_funding_per_hour_e8: Some(rate),
                venues_expected: venues(),
                venues_present: venues(),
                weighted_funding_venues: venues(),
            })
            .collect::<Vec<_>>()
    };
    for (rate, side) in [(6250, Side::Short), (-6250, Side::Long)] {
        let mut r = rows(rate);
        let at = Ts(r[23].available_at_us);
        assert_stances(
            evaluate_oi_aggregate(&r, at, &p),
            EvidenceSource::OiAggregateFunding,
            side,
        );
        assert!(evaluate_oi_aggregate(&r, Ts(at.0 - 1), &p).is_none());
        assert!(evaluate_oi_aggregate(&r, Ts(r[23].at_us + p.max_age.0 + 1), &p).is_none());
        r[12].complete = false;
        assert!(evaluate_oi_aggregate(&r, at, &p).is_none());
    }
    let mut r = rows(1);
    let at = Ts(r[23].available_at_us);
    assert_eq!(
        evaluate_oi_aggregate(&r, at, &p).map(|r| r.direction),
        Some(AxisDirection::Silent)
    );
    r[12].weighted_funding_venues.pop();
    assert!(evaluate_oi_aggregate(&r, at, &p).is_none());
    let mut r = rows(6250);
    r.remove(12);
    assert!(evaluate_oi_aggregate(&r, at, &p).is_none());
}
