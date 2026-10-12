//! Exact append-only series state. Restoring keeps original indices; derived close/run metadata
//! is rebuilt from complete retained bars, never from a truncated or rebased tail.
//!
//! The set is the five map timeframes in `TFS` order, then a sixth 15m entry only when the set
//! owns a 15m series (D-50, `super` module docs). A set without 15m captures exactly the five
//! entries it always did, so its snapshot bytes and hashes are unchanged; restoring five entries
//! yields a set without 15m.
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

use crate::atr::WilderStateSnapshot;
use crate::atr::snapshot::RawFloatSnapshot;

use super::{Bar, OwnedSeries, OwnedSeriesSet, ProducerError, Symbol, TFS, Tf, Ts, WilderState};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OwnedSeriesSnapshot {
    pub tf: Tf,
    pub bars: Vec<Bar>,
    pub atr: Vec<Option<RawFloatSnapshot>>,
    pub wilder: WilderStateSnapshot,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OwnedSeriesSetSnapshot {
    pub series: Vec<OwnedSeriesSnapshot>,
}
mod artifact;

fn require(holds: bool, rule: &'static str) -> Result<(), ProducerError> {
    if holds {
        Ok(())
    } else {
        Err(ProducerError::Replay { rule })
    }
}

impl OwnedSeriesSet {
    pub(crate) fn capture_snapshot(&self) -> OwnedSeriesSetSnapshot {
        OwnedSeriesSetSnapshot {
            series: self
                .0
                .iter()
                .chain(self.1.as_ref())
                .map(|series| OwnedSeriesSnapshot {
                    tf: series.tf,
                    bars: series.bars.clone(),
                    atr: series
                        .atr
                        .iter()
                        .map(|value| value.map(|value| RawFloatSnapshot(value.to_bits())))
                        .collect(),
                    wilder: series.wilder.capture_snapshot(),
                })
                .collect(),
        }
    }

    pub(crate) fn restore_snapshot_checked(
        snapshot: OwnedSeriesSetSnapshot,
        symbol: Symbol,
        at: Option<Ts>,
        period: u32,
        max_bars_per_tf: usize,
        budget: SnapshotLimits,
    ) -> Result<Self, ProducerError> {
        // Five map timeframes, then 15m only for a set that owned one (module docs).
        let m15 = (snapshot.series.len() == TFS.len() + 1).then_some(Tf::M15);
        let order: Vec<Tf> = TFS.into_iter().chain(m15).collect();
        require(
            snapshot.series.len() == order.len(),
            "series snapshot requires five timeframes (and 15m when owned)",
        )?;
        let mut entries = snapshot.series.len();
        let mut bytes = 0usize;
        for (series, tf) in snapshot.series.iter().zip(order) {
            require(series.tf == tf, "series snapshot timeframe order mismatch")?;
            require(
                series.bars.len() <= max_bars_per_tf,
                "series snapshot exceeds bar limit",
            )?;
            require(
                series.bars.len() == series.atr.len(),
                "series snapshot ATR alignment mismatch",
            )?;
            for count in [
                series.bars.len(),
                series.atr.len(),
                series.wilder.seed.len(),
            ] {
                entries = entries.checked_add(count).ok_or(ProducerError::Replay {
                    rule: "series snapshot entry overflow",
                })?;
            }
            bytes = bytes
                .checked_add(series.wilder.schema.len())
                .ok_or(ProducerError::Replay {
                    rule: "series snapshot string overflow",
                })?;
        }
        require(
            entries <= budget.max_entries && bytes <= budget.max_string_bytes,
            "series snapshot budget exceeded",
        )?;
        let mut restored = Vec::with_capacity(snapshot.series.len());
        for series in snapshot.series {
            restored.push(restore_series(
                series,
                symbol,
                at,
                period,
                budget.max_entries,
            )?);
        }
        let m15 = match m15 {
            Some(_) => restored.pop(),
            None => None,
        };
        let series = restored.try_into().map_err(|_| ProducerError::Replay {
            rule: "series snapshot timeframe count mismatch",
        })?;
        Ok(Self(series, m15))
    }
}

fn restore_series(
    snapshot: OwnedSeriesSnapshot,
    symbol: Symbol,
    at: Option<Ts>,
    period: u32,
    max_entries: usize,
) -> Result<OwnedSeries, ProducerError> {
    let wilder =
        WilderState::restore_snapshot_checked(snapshot.wilder.clone(), period, max_entries)?;
    let mut derived = OwnedSeries::new(snapshot.tf, period)?;
    // Native append verifies source consistency, finalized TF bars, monotonic nonoverlap and cut.
    // This cold ATR-only pass verifies every saved float bit and the final raw recurrence.
    for (index, (bar, expected)) in snapshot.bars.iter().zip(&snapshot.atr).enumerate() {
        let cut = at.ok_or(ProducerError::Replay {
            rule: "nonempty series snapshot has no cut",
        })?;
        derived.append(bar, symbol, cut, None, snapshot.bars.len())?;
        require(
            derived.atr[index].map(|value| RawFloatSnapshot(value.to_bits())) == *expected,
            "series snapshot ATR differs from native recurrence",
        )?;
    }
    require(
        derived.wilder.capture_snapshot() == snapshot.wilder,
        "series snapshot final recurrence differs from native bars",
    )?;
    Ok(OwnedSeries {
        tf: snapshot.tf,
        bars: snapshot.bars,
        closes: derived.closes,
        atr: snapshot
            .atr
            .into_iter()
            .map(|value| value.map(|value| f64::from_bits(value.0)))
            .collect(),
        runs: derived.runs,
        wilder,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_domain::bar::{BarFields, SeriesId, SeriesOrigin};
    use crypto_domain::num::{Px, Vol};
    use crypto_domain::symbol::Venue;

    fn budget() -> SnapshotLimits {
        SnapshotLimits {
            max_entries: 100,
            max_string_bytes: 1024,
        }
    }

    fn bar(hour: i64) -> Result<Bar, crypto_domain::error::ContractError> {
        Bar::try_from(BarFields {
            series_id: SeriesId {
                venue: Venue::BinanceUm,
                symbol: Symbol::BTC,
                origin: SeriesOrigin::Derived,
            },
            tf: Tf::H1,
            open_time: Ts(hour * 3_600_000_000),
            open: Px(10_000_000_000),
            high: Px(10_000_000_000 + hour * 17),
            low: Px(10_000_000_000),
            close: Px(10_000_000_000),
            volume: Vol(0),
            finalized: true,
            bar_source_revision: 0,
            late: false,
        })
    }

    #[test]
    fn exact_series_restore_preserves_indices_and_gap_recurrence()
    -> Result<(), Box<dyn std::error::Error>> {
        let bars = [bar(0)?, bar(1)?, bar(2)?, bar(3)?, bar(6)?];
        let at = Ts(7 * 3_600_000_000);
        let mut owner = OwnedSeriesSet::new(3)?;
        owner.append(&bars, Symbol::BTC, at, None, 10)?;
        let dto = owner.capture_snapshot();
        let decoded = dto.clone();
        let mut restored = OwnedSeriesSet::restore_snapshot_checked(
            decoded,
            Symbol::BTC,
            Some(at),
            3,
            10,
            budget(),
        )?;
        assert_eq!(owner.0[4].closes, restored.0[4].closes);
        assert_eq!(owner.0[4].runs, restored.0[4].runs);
        assert_eq!(dto, restored.capture_snapshot());
        let later = bar(7)?;
        owner.append(
            std::slice::from_ref(&later),
            Symbol::BTC,
            Ts(8 * 3_600_000_000),
            Some(at),
            10,
        )?;
        restored.append(&[later], Symbol::BTC, Ts(8 * 3_600_000_000), Some(at), 10)?;
        assert_eq!(owner.capture_snapshot(), restored.capture_snapshot());
        Ok(())
    }

    #[test]
    fn malformed_series_refuses_shape_future_data_and_fabricated_atr()
    -> Result<(), Box<dyn std::error::Error>> {
        let mut owner = OwnedSeriesSet::new(3)?;
        let at = Ts(4 * 3_600_000_000);
        owner.append(
            &[bar(0)?, bar(1)?, bar(2)?, bar(3)?],
            Symbol::BTC,
            at,
            None,
            10,
        )?;
        let dto = owner.capture_snapshot();
        let restore = |dto, cut, cap, bounds| {
            OwnedSeriesSet::restore_snapshot_checked(dto, Symbol::BTC, cut, 3, cap, bounds)
        };
        let mut bad = dto.clone();
        bad.series.swap(0, 1);
        assert!(restore(bad, Some(at), 10, budget()).is_err());
        let mut bad = dto.clone();
        bad.series[4].atr[3] = Some(RawFloatSnapshot(1.0f64.to_bits()));
        assert!(restore(bad, Some(at), 10, budget()).is_err());
        let mut bad = dto.clone();
        bad.series[4].wilder.atr = Some(RawFloatSnapshot(0));
        assert!(restore(bad, Some(at), 10, budget()).is_err());
        let mut bad = dto.clone();
        bad.series[4].atr.pop();
        assert!(restore(bad, Some(at), 10, budget()).is_err());
        assert!(restore(dto.clone(), None, 10, budget()).is_err());
        assert!(restore(dto.clone(), Some(Ts(1)), 10, budget()).is_err());
        assert!(restore(dto.clone(), Some(at), 1, budget()).is_err());
        assert!(
            restore(
                dto,
                Some(at),
                10,
                SnapshotLimits {
                    max_entries: 1,
                    ..budget()
                }
            )
            .is_err()
        );
        Ok(())
    }
}
