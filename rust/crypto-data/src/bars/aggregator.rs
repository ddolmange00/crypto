//! Per-source aggregator: applies native 1m revisions and materializes derived records at barrier
//! boundaries (rules: the `bars` module docs). No IO.
use std::cmp::Ordering;
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::bar::{Bar, SeriesId, SeriesOrigin};
use crypto_domain::num::Ts;
use crypto_domain::time::{Tf, TimeError, tf_rank};

use super::aggregate::{DerivedTarget, build_gap, compute_interval};
use super::{BarError, BarStatus, DERIVED_TFS, DerivedInterval, EmptyIntervalSemantics};

/// Effect of one offered source minute.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MinuteApplied {
    /// First bar of this minute.
    Inserted,
    /// A higher `bar_source_revision` replaced the applied one.
    Revised { from: u32, to: u32 },
    /// Same revision and OHLCV as the applied bar: nothing changes.
    Duplicate,
}

/// Records of one materialization, in emission order, and the pending intervals it settles.
struct Materialization {
    records: Vec<DerivedInterval>,
    settled: Vec<(Tf, Ts)>,
}

/// Bar SSOT of one native `(venue, symbol)` 1m source and its derived series.
#[derive(Debug, Clone)]
pub struct BarAggregator {
    source: SeriesId,
    target: DerivedTarget,
    /// Applied source minutes, highest revision per open time.
    minutes: BTreeMap<Ts, Bar>,
    /// Derived intervals whose inputs changed since they were last materialized.
    pending: BTreeSet<(Tf, Ts)>,
    /// Latest record per derived interval (emitted or restored).
    materialized: BTreeMap<(Tf, Ts), DerivedInterval>,
    /// Boundary of the previous materialization or restore.
    boundary: Option<Ts>,
}

impl BarAggregator {
    /// Aggregator of the native series `source`; its empty-interval rule follows the venue.
    pub fn new(source: SeriesId) -> Result<BarAggregator, BarError> {
        if source.origin != SeriesOrigin::Native {
            return Err(BarError::SourceNotNative { series_id: source });
        }
        Ok(BarAggregator {
            source,
            target: DerivedTarget {
                series_id: SeriesId {
                    origin: SeriesOrigin::Derived,
                    ..source
                },
                semantics: EmptyIntervalSemantics::for_venue(source.venue),
            },
            minutes: BTreeMap::new(),
            pending: BTreeSet::new(),
            materialized: BTreeMap::new(),
            boundary: None,
        })
    }

    pub fn source(&self) -> SeriesId {
        self.source
    }

    /// Series id of every record (source venue/symbol, origin `Derived`).
    pub fn derived_series(&self) -> SeriesId {
        self.target.series_id
    }

    pub fn semantics(&self) -> EmptyIntervalSemantics {
        self.target.semantics
    }

    /// Applies a finalized native 1m bar: a new minute, a correction (higher revision) or an
    /// identical duplicate. Refused: a lower revision, other values under the applied revision,
    /// and a NO_TRADE minute inserted into a FINALIZED interval (module rules).
    pub fn apply_minute(&mut self, bar: Bar) -> Result<MinuteApplied, BarError> {
        self.validate_minute(&bar)?;
        let applied = match self.minutes.get(&bar.open_time) {
            None => MinuteApplied::Inserted,
            Some(held) => evaluate_offer(held, &bar)?,
        };
        if applied == MinuteApplied::Duplicate {
            return Ok(applied);
        }
        let intervals = DERIVED_TFS
            .into_iter()
            .map(|tf| Ok((tf, tf.bar_open(bar.open_time)?)))
            .collect::<Result<Vec<_>, TimeError>>()?;
        if applied == MinuteApplied::Inserted {
            self.validate_no_trade_insert(bar.open_time, &intervals)?;
        }
        self.pending.extend(intervals);
        self.minutes.insert(bar.open_time, bar);
        Ok(applied)
    }

    /// Emits every derived interval that closed by `boundary` with inputs changed since its last
    /// record, and under GAP every interval that closed in `(previous boundary, boundary]` without
    /// any minute, in the module's order.
    pub fn materialize_through(&mut self, boundary: Ts) -> Result<Vec<DerivedInterval>, BarError> {
        let materialization = self.build_materialization(boundary)?;
        self.apply_materialization(&materialization, boundary);
        Ok(materialization.records)
    }

    /// Cold boot: leaves the state `materialize_through(boundary)` would leave and emits nothing.
    /// Only an aggregator that has not reached a boundary yet can be restored.
    pub fn restore_through(&mut self, boundary: Ts) -> Result<(), BarError> {
        if let Some(previous) = self.boundary {
            return Err(BarError::RestoreAfterBoundary { previous });
        }
        let materialization = self.build_materialization(boundary)?;
        self.apply_materialization(&materialization, boundary);
        Ok(())
    }

    /// The still-open `tf` interval containing `boundary`, from the minutes before `boundary`
    /// (PROVISIONAL, never finalized); `None` without a minute yet. `boundary` may not precede the
    /// last materialization.
    pub fn read_provisional(
        &self,
        tf: Tf,
        boundary: Ts,
    ) -> Result<Option<DerivedInterval>, BarError> {
        validate_derived_tf(tf)?;
        self.validate_boundary(boundary)?;
        compute_interval(
            &self.minutes,
            self.target,
            tf,
            tf.bar_open(boundary)?,
            boundary,
        )
    }

    /// Latest record of every materialized `tf` interval, by open time.
    pub fn read_series(&self, tf: Tf) -> Result<Vec<&DerivedInterval>, BarError> {
        validate_derived_tf(tf)?;
        Ok(self
            .materialized
            .range((tf, Ts(i64::MIN))..=(tf, Ts(i64::MAX)))
            .map(|(_, record)| record)
            .collect())
    }

    fn validate_minute(&self, bar: &Bar) -> Result<(), BarError> {
        if bar.series_id != self.source {
            return Err(BarError::SeriesMismatch {
                expected: self.source,
                found: bar.series_id,
            });
        }
        if bar.tf != Tf::M1 {
            return Err(BarError::TfMismatch {
                expected: Tf::M1,
                found: bar.tf,
            });
        }
        if !bar.finalized {
            return Err(BarError::SourceNotFinalized {
                open_time: bar.open_time,
            });
        }
        Ok(())
    }

    /// A boundary lies on the 1m grid (§5-5) and never precedes the previous one.
    fn validate_boundary(&self, boundary: Ts) -> Result<(), BarError> {
        if !Tf::M1.is_bar_open(boundary)? {
            return Err(BarError::Time(TimeError::Misaligned {
                tf: Tf::M1,
                at: boundary,
            }));
        }
        match self.boundary {
            Some(previous) if boundary < previous => Err(BarError::BoundaryRegressed {
                previous,
                offered: boundary,
            }),
            _ => Ok(()),
        }
    }

    /// NO_TRADE premise (module rules): an inserted minute may not change a FINALIZED interval.
    fn validate_no_trade_insert(
        &self,
        open_time: Ts,
        intervals: &[(Tf, Ts)],
    ) -> Result<(), BarError> {
        if self.target.semantics != EmptyIntervalSemantics::NoTrade {
            return Ok(());
        }
        let finalized = intervals.iter().find(|&&key| {
            self.materialized
                .get(&key)
                .is_some_and(|held| held.status == BarStatus::Finalized)
        });
        match finalized {
            Some(&(tf, interval_open)) => Err(BarError::NoTradeIntoFinalized {
                open_time,
                tf,
                interval_open,
            }),
            None => Ok(()),
        }
    }

    fn build_materialization(&self, boundary: Ts) -> Result<Materialization, BarError> {
        self.validate_boundary(boundary)?;
        let settled = self.read_due(boundary)?;
        let mut records = Vec::with_capacity(settled.len());
        for &(tf, open) in &settled {
            let mut record = compute_interval(&self.minutes, self.target, tf, open, boundary)?
                .ok_or(BarError::PendingWithoutSource {
                    tf,
                    open_time: open,
                })?;
            record.revises = self.materialized.contains_key(&(tf, open));
            records.push(record);
        }
        records.extend(self.build_gaps(boundary)?);
        let mut ordered = records
            .into_iter()
            .map(|record| Ok((compute_order_key(&record)?, record)))
            .collect::<Result<Vec<_>, BarError>>()?;
        ordered.sort_by_key(|(key, _)| *key);
        Ok(Materialization {
            records: ordered.into_iter().map(|(_, record)| record).collect(),
            settled,
        })
    }

    fn apply_materialization(&mut self, materialization: &Materialization, boundary: Ts) {
        for record in &materialization.records {
            self.materialized
                .insert((record.tf, record.open_time), record.clone());
        }
        for key in &materialization.settled {
            self.pending.remove(key);
        }
        self.boundary = Some(boundary);
    }

    /// Pending intervals closed by `boundary`.
    fn read_due(&self, boundary: Ts) -> Result<Vec<(Tf, Ts)>, BarError> {
        let mut due = Vec::new();
        for tf in DERIVED_TFS {
            for &(_, open) in self.pending.range((tf, Ts(i64::MIN))..=(tf, Ts(i64::MAX))) {
                // Opens ascend, so closes do: the first open interval ends the scan.
                if tf.bar_close(open)? > boundary {
                    break;
                }
                due.push((tf, open));
            }
        }
        Ok(due)
    }

    /// GAP only: grid intervals closing in `(previous boundary, boundary]`, not starting before
    /// the first applied minute, without any source minute.
    fn build_gaps(&self, boundary: Ts) -> Result<Vec<DerivedInterval>, BarError> {
        let first = match (self.target.semantics, self.minutes.keys().next()) {
            (EmptyIntervalSemantics::Gap, Some(&first)) => first,
            _ => return Ok(Vec::new()),
        };
        let mut gaps = Vec::new();
        for tf in DERIVED_TFS {
            let mut open = tf.bar_open(first)?;
            if let Some(previous) = self.boundary {
                // The interval containing `previous` is the first to close after it.
                open = open.max(tf.bar_open(previous)?);
            }
            loop {
                let close = tf.bar_close(open)?;
                if close > boundary {
                    break;
                }
                if self.minutes.range(open..close).next().is_none() {
                    gaps.push(build_gap(self.target, tf, open, boundary)?);
                }
                open = close;
            }
        }
        Ok(gaps)
    }
}

/// §5-5 order of bar records: close time, then `tf_rank` (MO1 first), then open time.
fn compute_order_key(record: &DerivedInterval) -> Result<(Ts, u8, Ts), BarError> {
    let close = record.tf.bar_close(record.open_time)?;
    Ok((close, tf_rank(record.tf), record.open_time))
}

/// Revision precedence of an offered minute against the applied one.
fn evaluate_offer(held: &Bar, offered: &Bar) -> Result<MinuteApplied, BarError> {
    let (from, to) = (held.bar_source_revision, offered.bar_source_revision);
    let same_ohlcv = held.open == offered.open
        && held.high == offered.high
        && held.low == offered.low
        && held.close == offered.close
        && held.volume == offered.volume;
    match to.cmp(&from) {
        Ordering::Greater => Ok(MinuteApplied::Revised { from, to }),
        Ordering::Equal if same_ohlcv => Ok(MinuteApplied::Duplicate),
        Ordering::Equal => Err(BarError::RevisionConflict {
            open_time: offered.open_time,
            revision: to,
        }),
        Ordering::Less => Err(BarError::StaleRevision {
            open_time: offered.open_time,
            held: from,
            offered: to,
        }),
    }
}

fn validate_derived_tf(tf: Tf) -> Result<(), BarError> {
    if DERIVED_TFS.contains(&tf) {
        Ok(())
    } else {
        Err(BarError::NotDerivedTf { tf })
    }
}
