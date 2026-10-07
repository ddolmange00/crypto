use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::num::{Px, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::atr::snapshot::RawFloatSnapshot;
use crypto_map::atr::{WilderState, WilderStateSnapshot};

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn bar(hour: i64, width: i64) -> Result<Bar, crypto_domain::error::ContractError> {
    Bar::try_from(BarFields {
        series_id: SeriesId {
            venue: Venue::BinanceUm,
            symbol: Symbol::BTC,
            origin: SeriesOrigin::Native,
        },
        tf: Tf::H1,
        open_time: Ts(hour * 3_600_000_000),
        open: Px(10_000_000_000),
        high: Px(10_000_000_000 + width),
        low: Px(10_000_000_000),
        close: Px(10_000_000_000),
        volume: Vol(0),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })
}

fn roundtrip(state: &WilderState) -> Result<WilderState, Box<dyn std::error::Error>> {
    let snapshot = state.capture_snapshot();
    let json = serde_json::to_vec(&snapshot)?;
    let decoded: WilderStateSnapshot = serde_json::from_slice(&json)?;
    assert_eq!(snapshot, decoded);
    Ok(WilderState::restore_snapshot_checked(decoded, 3, 3)?)
}

#[test]
fn seed_order_and_every_continuation_cut_roundtrip_exactly() -> TestResult {
    let native = vec![
        bar(0, 0)?,
        bar(1, 17)?,
        bar(2, 1_000_000_001)?,
        bar(3, 3)?,
        bar(4, 27)?,
        bar(7, 0)?,
        bar(8, 12)?,
        bar(9, 0)?,
    ];
    let json = serde_json::to_vec(&native)?;
    let bars: Vec<Bar> = serde_json::from_slice(&json)?;
    assert_eq!(native, bars);
    for cut in 0..bars.len() {
        let mut uninterrupted = WilderState::new(3)?;
        for pair in bars[..=cut].windows(2) {
            uninterrupted.advance(&pair[0], &pair[1])?;
        }
        let mut restored = roundtrip(&uninterrupted)?;
        for pair in bars[cut..].windows(2) {
            assert_eq!(
                uninterrupted.advance(&pair[0], &pair[1])?.map(f64::to_bits),
                restored.advance(&pair[0], &pair[1])?.map(f64::to_bits)
            );
            assert_eq!(
                uninterrupted.capture_snapshot(),
                restored.capture_snapshot()
            );
        }
    }
    Ok(())
}

#[test]
fn zero_atr_survives_gap_and_later_positive_recurrence() -> TestResult {
    let mut state = WilderState::new(3)?;
    for hour in 1..=3 {
        assert_eq!(state.advance(&bar(hour - 1, 0)?, &bar(hour, 0)?)?, None);
    }
    assert_eq!(
        state.capture_snapshot().atr,
        Some(RawFloatSnapshot(0.0f64.to_bits()))
    );
    assert_eq!(state.advance(&bar(3, 0)?, &bar(6, 0)?)?, None);
    assert!(state.capture_snapshot().seed.is_empty());
    let mut restored = roundtrip(&state)?;
    let expected = state.advance(&bar(6, 0)?, &bar(7, 300_000_000)?)?;
    assert_eq!(
        expected.map(f64::to_bits),
        restored
            .advance(&bar(6, 0)?, &bar(7, 300_000_000)?)?
            .map(f64::to_bits)
    );
    assert_eq!(expected, Some(1.0));
    Ok(())
}

#[test]
fn malformed_recurrence_memory_is_rejected() -> TestResult {
    let empty = WilderState::new(3)?.capture_snapshot();
    let mut bad = empty.clone();
    bad.schema.push('x');
    assert!(WilderState::restore_snapshot_checked(bad, 3, 3).is_err());
    assert!(WilderState::restore_snapshot_checked(empty.clone(), 4, 3).is_err());
    let mut bad = empty.clone();
    bad.period = 1;
    assert!(WilderState::restore_snapshot_checked(bad, 1, 3).is_err());
    for value in [f64::NAN, f64::INFINITY, -1.0, -0.0] {
        let mut bad = empty.clone();
        bad.seed.push(RawFloatSnapshot(value.to_bits()));
        assert!(WilderState::restore_snapshot_checked(bad, 3, 3).is_err());
        let mut bad = empty.clone();
        bad.atr = Some(RawFloatSnapshot(value.to_bits()));
        assert!(WilderState::restore_snapshot_checked(bad, 3, 3).is_err());
    }
    let mut bad = empty.clone();
    bad.seed = vec![RawFloatSnapshot(0); 3];
    assert!(WilderState::restore_snapshot_checked(bad, 3, 3).is_err());
    let mut bad = empty.clone();
    bad.seed.push(RawFloatSnapshot(0));
    bad.atr = Some(RawFloatSnapshot(0));
    assert!(WilderState::restore_snapshot_checked(bad, 3, 3).is_err());
    let mut bounded = empty;
    bounded.seed.push(RawFloatSnapshot(0));
    assert!(WilderState::restore_snapshot_checked(bounded, 3, 0).is_err());
    Ok(())
}
