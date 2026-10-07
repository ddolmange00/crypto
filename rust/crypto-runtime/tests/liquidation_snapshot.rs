#![allow(clippy::unwrap_used)]

use crypto_domain::num::{Dur, Px, Ts, Vol};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use crypto_map::liquidation::{
    LiqInputs, LiqMapPolicy, LiqMapRunner, LiqMinute, LiqOiPoint, LiqRunnerSnapshot,
};

const E8: i128 = 100_000_000;
const LIMITS: SnapshotLimits = SnapshotLimits {
    max_entries: 10_000,
    max_string_bytes: 10_000,
};

fn policy() -> LiqMapPolicy {
    LiqMapPolicy {
        epoch: Dur(20 * Dur::MINUTE.0),
        ..LiqMapPolicy::INITIAL
    }
}

fn inputs() -> LiqInputs {
    let mut minutes: Vec<_> = (0..100)
        .map(|index| {
            let quote = 10 * E8 * 100_000;
            LiqMinute {
                open_time: Ts(index * Dur::MINUTE.0),
                admitted_at: Ts((index + 1) * Dur::MINUTE.0),
                high: Px(100_005 * E8 as i64),
                low: Px(99_995 * E8 as i64),
                volume: Vol(10 * E8),
                quote_volume: Vol(quote),
                taker_buy_quote: Vol(quote * 7 / 10),
            }
        })
        .collect();
    // A post-interval admitted minute consumes the returned read view before the next 5m plan.
    minutes[21].low = Px(90_000 * E8 as i64);
    minutes[21].high = Px(110_000 * E8 as i64);
    let oi = (0..=20)
        .map(|index| LiqOiPoint {
            at: Ts(index * 5 * Dur::MINUTE.0),
            admitted_at: Ts(index * 5 * Dur::MINUTE.0),
            open_interest: Vol((1000
                + if index < 8 {
                    index * 10
                } else {
                    80 - (index - 8) * 2
                }) as i128
                * E8),
        })
        .collect();
    LiqInputs {
        minutes,
        oi,
        ..LiqInputs::default()
    }
}

fn restore(owner: &mut LiqMapRunner, snapshot: LiqRunnerSnapshot, at: Ts) {
    let bytes = serde_json::to_vec(&snapshot).unwrap();
    let prepared = owner
        .prepare_snapshot_checked(serde_json::from_slice(&bytes).unwrap(), at, LIMITS)
        .unwrap();
    owner.apply_snapshot(prepared);
}

#[test]
fn json_continuation_preserves_accrual_decay_view_consumption_and_epochs() {
    let full = inputs();
    let mut original = LiqMapRunner::new(Symbol::BTC, policy(), full.clone(), Ts(0)).unwrap();
    let mut restored = LiqMapRunner::new(Symbol::BTC, policy(), full, Ts(0)).unwrap();
    let mut last_mass = None;
    for minute in [20, 22, 25, 40, 42, 45, 60, 65, 80] {
        let at = Ts(minute * Dur::MINUTE.0);
        let expected = original.read_snapshot(at).unwrap().unwrap();
        let actual = restored.read_snapshot(at).unwrap().unwrap();
        assert_eq!(actual, expected);
        let mass: i128 = actual.buckets.iter().map(|bucket| bucket.total()).sum();
        if minute == 20 {
            assert!(mass > 0);
            last_mass = Some(mass);
        }
        if minute == 22 {
            assert!(
                mass < last_mass.unwrap(),
                "admitted minute consumes read-view mass"
            );
        }
        let saved = original.capture_snapshot_checked(at).unwrap();
        assert_eq!(restored.capture_snapshot_checked(at).unwrap(), saved);
        restore(&mut restored, saved.clone(), at);
        assert_eq!(restored.capture_snapshot_checked(at).unwrap(), saved);
        assert_eq!(restored.read_snapshot(at).unwrap(), Some(expected));
    }
}

#[test]
fn malformed_or_changed_binding_is_refused_without_mutation() {
    let at = Ts(25 * Dur::MINUTE.0);
    let full = inputs();
    let mut owner = LiqMapRunner::new(Symbol::BTC, policy(), full.clone(), Ts(0)).unwrap();
    owner.read_snapshot(at).unwrap();
    let saved = owner.capture_snapshot_checked(at).unwrap();
    let mut changed = full;
    changed.minutes[99].quote_volume.0 += 1; // Future immutable data is bound, but never copied.
    let different = LiqMapRunner::new(Symbol::BTC, policy(), changed, Ts(0)).unwrap();
    assert!(
        different
            .prepare_snapshot_checked(saved.clone(), at, LIMITS)
            .is_err()
    );
    for case in [
        "schema", "future", "epoch", "counter", "width", "mass", "order", "cursor",
    ] {
        let mut s = saved.clone();
        match case {
            "schema" => s.schema = "unsupported".into(),
            "future" => s.last_read = Some(Ts(at.0 + 1)),
            "epoch" => s.accumulators[0].epoch.0 += Dur::MINUTE.0,
            "counter" => s.accumulators[0].intervals += 1,
            "width" => s.accumulators[0].width = Some(0),
            "mass" => s.accumulators[0].long[0].1.0 = -1,
            "order" => s.accumulators[0].long.swap(0, 1),
            _ => s.next_start.0 += Dur::MINUTE.0,
        }
        assert!(
            owner.prepare_snapshot_checked(s, at, LIMITS).is_err(),
            "accepted {case}"
        );
        assert_eq!(owner.capture_snapshot_checked(at).unwrap(), saved);
    }
    assert!(
        owner
            .prepare_snapshot_checked(
                saved.clone(),
                at,
                SnapshotLimits {
                    max_entries: 1,
                    ..LIMITS
                }
            )
            .is_err()
    );
    assert_eq!(owner.capture_snapshot_checked(at).unwrap(), saved);
}

#[test]
fn chunked_binding_is_deterministic_and_binds_future_rows_and_policy() {
    let mut full = inputs();
    let template = full.minutes[99];
    for index in 100..2050 {
        let mut row = template;
        row.open_time = Ts(index * Dur::MINUTE.0);
        row.admitted_at = Ts((index + 1) * Dur::MINUTE.0);
        full.minutes.push(row);
    }
    let first = LiqMapRunner::new(Symbol::BTC, policy(), full.clone(), Ts(0)).unwrap();
    let second = LiqMapRunner::new(Symbol::BTC, policy(), full.clone(), Ts(0)).unwrap();
    let saved = first.capture_snapshot_checked(Ts(0)).unwrap();
    assert_eq!(saved, second.capture_snapshot_checked(Ts(0)).unwrap());
    assert!(
        second
            .prepare_snapshot_checked(saved.clone(), Ts(0), LIMITS)
            .is_ok()
    );
    for index in [1023, 1024, 2049] {
        let original = full.minutes[index].quote_volume;
        full.minutes[index].quote_volume.0 += 1;
        let changed = LiqMapRunner::new(Symbol::BTC, policy(), full.clone(), Ts(0)).unwrap();
        assert!(
            changed
                .prepare_snapshot_checked(saved.clone(), Ts(0), LIMITS)
                .is_err()
        );
        full.minutes[index].quote_volume = original;
    }
    let changed_policy = LiqMapPolicy {
        decay_per_step_ppb: policy().decay_per_step_ppb - 1,
        ..policy()
    };
    let changed = LiqMapRunner::new(Symbol::BTC, changed_policy, full, Ts(0)).unwrap();
    assert!(
        changed
            .prepare_snapshot_checked(saved, Ts(0), LIMITS)
            .is_err()
    );
}
