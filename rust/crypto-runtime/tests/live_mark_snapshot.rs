//! Exact observed samples, including first-partial discard and silent timer continuation.
#![cfg(feature = "live")]
use crypto_domain::num::{Dur, Px, Ts};
use crypto_domain::shadow::MarkSource;
use crypto_runtime::live::rollup::{MarkMinuteBuilder, MarkMinuteBuilderSnapshot};
type Fallible = Result<(), Box<dyn std::error::Error>>;
const START: i64 = 1_704_067_200_000_000;

#[test]
fn mark_builder_json_preserves_native_partial_ohlc_and_timer_continuation() -> Fallible {
    for source in [MarkSource::MarkWs, MarkSource::MarkSampled] {
        let mut native = MarkMinuteBuilder::new(source);
        for (offset, price) in [(10, 100), (70, 105), (80, 110), (90, 101)] {
            let at = Ts(START + offset * Dur::SECOND.0);
            assert!(
                native
                    .record_sample(at, Px(price * 100_000_000), Ts(at.0 + 1000))?
                    .is_none()
            );
            let dto: MarkMinuteBuilderSnapshot =
                serde_json::from_slice(&serde_json::to_vec(&native.capture_snapshot())?)?;
            let restored =
                MarkMinuteBuilder::restore_snapshot_checked(dto, Ts(at.0 + 1000), source)?;
            assert_eq!(restored.capture_snapshot(), native.capture_snapshot());
        }
        assert_eq!(native.dropped_partial(), 1);
        let cutoff = Ts(START + 91 * Dur::SECOND.0);
        let mut restored =
            MarkMinuteBuilder::restore_snapshot_checked(native.capture_snapshot(), cutoff, source)?;
        // A late minute must be counted equally, without changing observed OHLC.
        let late = Ts(START + 20 * Dur::SECOND.0);
        assert!(
            native
                .record_sample(late, Px(99 * 100_000_000), cutoff)?
                .is_none()
        );
        assert!(
            restored
                .record_sample(late, Px(99 * 100_000_000), cutoff)?
                .is_none()
        );
        let due = Ts(START + 2 * Dur::MINUTE.0 + 3 * Dur::SECOND.0);
        let left = native.close_due(due, Dur::SECOND)?;
        let right = restored.close_due(due, Dur::SECOND)?;
        assert_eq!(left, right);
        let row = left.ok_or("observed full minute")?;
        assert_eq!(
            (row.open_e8, row.high_e8, row.low_e8, row.close_e8),
            (
                105 * 100_000_000,
                110 * 100_000_000,
                101 * 100_000_000,
                101 * 100_000_000
            )
        );
        assert_eq!(native.capture_snapshot(), restored.capture_snapshot());
        let at = Ts(due.0 + Dur::MINUTE.0);
        assert_eq!(
            native.record_sample(at, Px(107 * 100_000_000), at)?,
            restored.record_sample(at, Px(107 * 100_000_000), at)?
        );
        assert_eq!(native.capture_snapshot(), restored.capture_snapshot());
    }
    Ok(())
}

#[test]
fn mark_builder_refuses_wrong_source_pit_geometry_and_partial_history() -> Fallible {
    let mut native = MarkMinuteBuilder::new(MarkSource::MarkWs);
    native.record_sample(
        Ts(START + 10 * Dur::SECOND.0),
        Px(100_000_000),
        Ts(START + 11 * Dur::SECOND.0),
    )?;
    let dto = native.capture_snapshot();
    let at = Ts(START + 12 * Dur::SECOND.0);
    assert!(
        MarkMinuteBuilder::restore_snapshot_checked(dto.clone(), at, MarkSource::MarkSampled)
            .is_err()
    );
    for case in 0..5 {
        let mut bad = dto.clone();
        match case {
            0 => bad.schema.push('x'),
            1 => bad.open.as_mut().ok_or("open")?.open_time = Ts(START + Dur::MINUTE.0),
            2 => bad.open.as_mut().ok_or("open")?.low = Px(200_000_000),
            3 => bad.first_is_partial = false,
            _ => bad.dropped_partial = 1,
        }
        assert!(MarkMinuteBuilder::restore_snapshot_checked(bad, at, MarkSource::MarkWs).is_err());
    }
    Ok(())
}
