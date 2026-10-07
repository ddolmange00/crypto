//! Native context/sample continuation at an authenticated dequeue cutoff; no network or stores.
#![cfg(feature = "live")]

use crypto_domain::num::{Dur, Px, Rate, Ts, Vol};
use crypto_domain::shadow::MarkSource;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use crypto_runtime::live::census::CensusSource;
use crypto_runtime::live::endpoint::RestEndpoint;
use crypto_runtime::live::hyperliquid::{HlAssetCtx, HlInfoType};
use crypto_runtime::live::normalize::{MarkSample, MarketPayload};
use crypto_runtime::live::recorder::context::{ContextRollups, ContextRollupsSnapshot};
use crypto_runtime::live::recorder::samples::{
    LastSampleBuilder, LastSampleBuilderSnapshot, build_open_interest_row, build_premium_row,
};

type TestResult = Result<(), Box<dyn std::error::Error>>;
const T0: i64 = 1_790_380_800_000_000;
fn at(seconds: i64) -> Ts {
    Ts(T0 + seconds * Dur::SECOND.0)
}
fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 100,
        max_string_bytes: 4096,
    }
}
fn json_roundtrip<T: serde::Serialize + serde::de::DeserializeOwned>(
    dto: &T,
) -> Result<T, serde_json::Error> {
    serde_json::from_slice(&serde_json::to_vec(dto)?)
}

#[test]
fn oi_sample_json_restore_keeps_latest_sample_cursor_and_native_closure() -> TestResult {
    let mut original = LastSampleBuilder::<i64>::default();
    original.record_sample(at(2), 100, at(3))?;
    original.record_sample(at(40), 200, at(41))?;
    original.record_sample(at(20), 999, at(42))?;
    let dto = original.capture_snapshot();
    let mut restored = LastSampleBuilder::restore_snapshot_checked(
        json_roundtrip(&dto)?,
        at(42),
        limits(),
        |s| build_open_interest_row(s).map(|_| ()),
    )?;
    let closing = original
        .record_sample(at(61), 300, at(65))?
        .ok_or("closed minute missing")?;
    let restored_closing = restored
        .record_sample(at(61), 300, at(65))?
        .ok_or("restored closure missing")?;
    assert_eq!(closing.sample, 200);
    assert_eq!(
        build_open_interest_row(&closing)?,
        build_open_interest_row(&restored_closing)?
    );
    for builder in [&mut original, &mut restored] {
        builder.record_sample(at(50), 400, at(66))?;
    }
    assert_eq!(original.dropped_late(), 1);
    let dto = original.capture_snapshot();
    let mut restored = LastSampleBuilder::restore_snapshot_checked(
        json_roundtrip(&dto)?,
        at(180),
        limits(),
        |s| build_open_interest_row(s).map(|_| ()),
    )?;
    // The minute is overdue at capture; restoration must keep it until the same timer input.
    assert_eq!(restored.capture_snapshot(), dto);
    assert_eq!(
        original.close_due(at(180), Dur::MINUTE)?,
        restored.close_due(at(180), Dur::MINUTE)?
    );
    assert_eq!(original.capture_snapshot(), restored.capture_snapshot());
    Ok(())
}

#[test]
fn premium_sample_json_restore_preserves_source_and_native_timer_row() -> TestResult {
    let mut original = LastSampleBuilder::default();
    let sample = MarkSample {
        mark: Px(110),
        index: Px(100),
        funding_rate: Rate(-2),
        next_funding_time: at(3600),
    };
    original.record_sample(at(4), (sample.clone(), MarkSource::MarkWs), at(5))?;
    let mut restored = LastSampleBuilder::restore_snapshot_checked(
        json_roundtrip(&original.capture_snapshot())?,
        at(5),
        limits(),
        |s| build_premium_row(s).map(|_| ()),
    )?;
    let a = original
        .close_due(at(120), Dur::MINUTE)?
        .ok_or("timer closure missing")?;
    let b = restored
        .close_due(at(120), Dur::MINUTE)?
        .ok_or("restored timer closure missing")?;
    assert_eq!(build_premium_row(&a)?, build_premium_row(&b)?);
    assert_eq!(original.capture_snapshot(), restored.capture_snapshot());
    Ok(())
}

fn ratio(
    rollups: &mut ContextRollups,
    symbol: Symbol,
    minute: i64,
    top: bool,
    receipt: i64,
) -> Result<
    Vec<crypto_runtime::live::recorder::context::ContextRow>,
    crypto_runtime::live::error::LiveError,
> {
    let endpoint = if top {
        RestEndpoint::TopLongShortPositionRatio5m
    } else {
        RestEndpoint::GlobalLongShortAccountRatio5m
    };
    rollups.apply(
        symbol,
        CensusSource::Rest(endpoint),
        &MarketPayload::LongShortRatio {
            at: at(minute),
            ratio: Rate(if top { 150_000_000 } else { 200_000_000 }),
        },
        at(receipt),
    )
}

#[test]
fn context_json_restore_joins_delayed_half_and_keeps_all_native_cursors() -> TestResult {
    let mut original = ContextRollups::default();
    original.apply(
        Symbol::BTC,
        CensusSource::Rest(RestEndpoint::OpenInterestHist5m),
        &MarketPayload::OpenInterestHist {
            at: at(0),
            open_interest: Vol(10),
        },
        at(20),
    )?;
    original.apply(
        Symbol::ETH,
        CensusSource::Rest(RestEndpoint::FundingRate),
        &MarketPayload::FundingSettlement {
            funding_time: at(1),
            rate: Rate(-20),
            interval_hours: Some(8),
        },
        at(21),
    )?;
    ratio(&mut original, Symbol::BTC, 0, false, 22)?;
    original.apply(
        Symbol::SOL,
        CensusSource::Hyperliquid(HlInfoType::MetaAndAssetCtxs),
        &MarketPayload::HlAssetCtx(HlAssetCtx {
            open_interest: Vol(30),
            max_leverage: 40,
        }),
        at(25),
    )?;
    let dto = original.capture_snapshot();
    // Last OI and funding rows are consumed even though their available_at closes after cutoff.
    let mut restored =
        ContextRollups::restore_snapshot_checked(json_roundtrip(&dto)?, at(30), limits())?;
    assert_eq!(restored.capture_snapshot(), dto);
    assert_eq!(
        ratio(&mut original, Symbol::BTC, 0, true, 100)?,
        ratio(&mut restored, Symbol::BTC, 0, true, 100)?
    );
    assert_eq!(
        original.close_due(at(120), Dur::MINUTE)?,
        restored.close_due(at(120), Dur::MINUTE)?
    );
    assert_eq!(
        ratio(&mut original, Symbol::BTC, 0, false, 130)?,
        ratio(&mut restored, Symbol::BTC, 0, false, 130)?
    );
    assert_eq!(original.capture_snapshot(), restored.capture_snapshot());
    Ok(())
}

#[test]
fn context_restore_retains_overdue_and_older_unjoined_halves_until_native_input() -> TestResult {
    let mut original = ContextRollups::default();
    ratio(&mut original, Symbol::BTC, 0, false, 5)?;
    ratio(&mut original, Symbol::BTC, 300, false, 310)?;
    ratio(&mut original, Symbol::BTC, 300, true, 315)?;
    let dto = original.capture_snapshot();
    assert_eq!(dto.pending.len(), 1);
    assert!(dto.pending[0].at < dto.last_positioning[0].1);
    let mut restored =
        ContextRollups::restore_snapshot_checked(json_roundtrip(&dto)?, at(1000), limits())?;
    assert_eq!(
        restored.capture_snapshot(),
        dto,
        "restoration does not expire a half"
    );
    assert_eq!(
        original.close_due(at(1001), Dur::MINUTE)?,
        restored.close_due(at(1001), Dur::MINUTE)?
    );
    assert_eq!(restored.positioning_unpaired, 1);
    assert_eq!(original.capture_snapshot(), restored.capture_snapshot());
    Ok(())
}

#[test]
fn checked_sample_restore_rejects_grid_chronology_pit_row_and_budget_damage() -> TestResult {
    let mut original = LastSampleBuilder::<i64>::default();
    original.record_sample(at(10), 5, at(10))?;
    let valid = original.capture_snapshot();
    let restore = |dto: LastSampleBuilderSnapshot<i64>, cutoff, bounds| {
        LastSampleBuilder::restore_snapshot_checked(dto, cutoff, bounds, |s| {
            build_open_interest_row(s).map(|_| ())
        })
    };
    let usage = valid.budget_usage()?;
    assert!(restore(valid.clone(), at(10), usage).is_ok());
    assert!(restore(valid.clone(), at(9), limits()).is_err());
    assert!(
        restore(
            valid.clone(),
            at(10),
            SnapshotLimits {
                max_entries: usage.max_entries - 1,
                ..usage
            }
        )
        .is_err()
    );
    assert!(
        restore(
            valid.clone(),
            at(10),
            SnapshotLimits {
                max_string_bytes: usage.max_string_bytes - 1,
                ..usage
            }
        )
        .is_err()
    );
    for damage in 0..5 {
        let mut dto = valid.clone();
        match damage {
            0 => dto.open.as_mut().ok_or("open")?.open_time = at(1),
            1 => dto.open.as_mut().ok_or("open")?.sample_time = at(60),
            2 => dto.open.as_mut().ok_or("open")?.sample = -1,
            3 => dto.last_emitted = Some(at(0)),
            _ => dto.schema.push('!'),
        }
        assert!(restore(dto, at(120), limits()).is_err(), "damage {damage}");
    }
    Ok(())
}

#[test]
fn checked_context_restore_rejects_duplicate_halves_cursors_and_nested_budgets() -> TestResult {
    let mut original = ContextRollups::default();
    ratio(&mut original, Symbol::BTC, 0, false, 5)?;
    original.apply(
        Symbol::SOL,
        CensusSource::Hyperliquid(HlInfoType::MetaAndAssetCtxs),
        &MarketPayload::HlAssetCtx(HlAssetCtx {
            open_interest: Vol(30),
            max_leverage: 40,
        }),
        at(10),
    )?;
    let valid = original.capture_snapshot();
    let restore = |dto: ContextRollupsSnapshot, bounds| {
        ContextRollups::restore_snapshot_checked(dto, at(20), bounds)
    };
    let usage = valid.budget_usage()?;
    assert!(restore(valid.clone(), usage).is_ok());
    assert!(
        restore(
            valid.clone(),
            SnapshotLimits {
                max_entries: usage.max_entries - 1,
                ..usage
            }
        )
        .is_err()
    );
    assert!(
        restore(
            valid.clone(),
            SnapshotLimits {
                max_string_bytes: usage.max_string_bytes - 1,
                ..usage
            }
        )
        .is_err()
    );
    for damage in 0..10 {
        let mut dto = valid.clone();
        match damage {
            0 => dto.pending.push(dto.pending[0].clone()),
            1 => dto.pending[0].top = Some((Rate(1), at(5))),
            2 => dto.pending[0].first_seen = Some(at(6)),
            3 => dto.pending[0].global = Some((Rate(0), at(5))),
            4 => dto.pending[0].global = Some((Rate(1), at(21))),
            5 => dto.pending[0].at = at(1),
            6 => dto.last_oi = vec![(Symbol::BTC, at(0)), (Symbol::BTC, at(0))],
            7 => dto.last_positioning = vec![(Symbol::BTC, at(1))],
            8 => dto.hl.push(dto.hl[0].clone()),
            _ => {
                dto.hl[0]
                    .1
                    .open
                    .as_mut()
                    .ok_or("hl open")?
                    .sample
                    .max_leverage = 0
            }
        }
        assert!(restore(dto, limits()).is_err(), "damage {damage}");
    }
    Ok(())
}
