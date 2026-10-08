//! Per-source aggregator: applies native 1m revisions and materializes derived records at barrier
//! boundaries (rules: the `bars` module docs). No IO.
use std::cmp::Ordering;
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::bar::{Bar, SeriesId, SeriesOrigin};
use crypto_domain::num::{Dur, Ts};
use crypto_domain::time::{Tf, TimeError, tf_rank};

use super::aggregate::{DerivedTarget, build_gap, compute_interval};
use super::{BarError, BarStatus, DerivedInterval, EmptyIntervalSemantics};

#[path = "aggregation_scope.rs"]
mod aggregation_scope;
use aggregation_scope::AggregationScope;

#[path = "snapshot.rs"]
mod snapshot;
pub use snapshot::{
    BAR_AGGREGATOR_SNAPSHOT_VERSION, BarAggregatorSnapshot, BarIntervalKey,
    DerivedIntervalSnapshot, SealedDayRange,
};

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

/// Size of the working set (applied minutes, interval records), or what one
/// [`BarAggregator::apply_retention`] pass dropped.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct WorkingSetSize {
    pub minutes: usize,
    pub records: usize,
}

/// Bar SSOT of one native `(venue, symbol)` 1m source and its derived series.
#[derive(Debug, Clone)]
pub struct BarAggregator {
    source: SeriesId,
    scope: AggregationScope,
    target: DerivedTarget,
    /// Applied source minutes, highest revision per open time (minus sealed days).
    minutes: BTreeMap<Ts, Bar>,
    /// Earliest minute ever applied (the GAP materialization start); kept across retention.
    first_minute: Option<Ts>,
    /// Derived intervals whose inputs changed since they were last materialized.
    pending: BTreeSet<(Tf, Ts)>,
    /// Latest record per derived interval (emitted or restored), minus sealed intervals.
    materialized: BTreeMap<(Tf, Ts), DerivedInterval>,
    /// Sealed source intervals as merged `[start, end)` ranges (D1 full scope, M15 intraday).
    sealed: BTreeMap<Ts, Ts>,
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
            scope: AggregationScope::Full,
            target: DerivedTarget {
                series_id: SeriesId {
                    origin: SeriesOrigin::Derived,
                    ..source
                },
                semantics: EmptyIntervalSemantics::for_venue(source.venue),
            },
            minutes: BTreeMap::new(),
            first_minute: None,
            pending: BTreeSet::new(),
            materialized: BTreeMap::new(),
            sealed: BTreeMap::new(),
            boundary: None,
        })
    }

    /// M5/M15 consumer, using the same source/revision/gap folds. A complete M15 interval can
    /// be sealed once consumed; GAPPED intervals remain repairable. No H1..MO1 output is owned.
    pub fn new_intraday(source: SeriesId) -> Result<Self, BarError> {
        let mut owner = Self::new(source)?;
        owner.scope = AggregationScope::Intraday;
        Ok(owner)
    }

    /// One-way owner migration after restoring an old full-scope input checkpoint. Source
    /// minutes and emitted M5/M15 records remain exact; ordinary retention seals only complete
    /// intervals. The original artifact and historical source evidence are never touched.
    pub fn retain_intraday_inputs(&mut self) {
        if self.scope == AggregationScope::Full {
            self.scope = AggregationScope::Intraday;
            let tfs = self.scope.derived();
            self.pending.retain(|(tf, _)| tfs.contains(tf));
            self.materialized.retain(|(tf, _), _| tfs.contains(tf));
        }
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

    /// Narrow resident seed repair: the sole unadmitted minute immediately before the original
    /// seed cut. This only checks ownership; ordinary apply/revision and retention rules remain
    /// unchanged. An already finalized, pending or sealed interval cannot be reconstructed.
    pub fn validate_seed_tail_reconstruction(&self, tail: Ts, seed: Ts) -> Result<(), BarError> {
        let require = |ok, reason| {
            if ok {
                Ok(())
            } else {
                Err(BarError::SeedTailReconstruction { reason })
            }
        };
        require(
            self.target.semantics == EmptyIntervalSemantics::Gap
                && self.boundary == Some(seed)
                && tail.checked_add(Dur::MINUTE)? == seed
                && Tf::M1.is_bar_open(tail)?
                && self.first_minute.is_some()
                && self.minutes.range(tail..).next().is_none(),
            "expected exactly one absent native minute at the original normalized seed cut",
        )?;
        let intervals = self
            .scope
            .derived()
            .iter()
            .copied()
            .map(|tf| Ok((tf, tf.bar_open(tail)?)))
            .collect::<Result<Vec<_>, TimeError>>()?;
        self.validate_unsealed(tail, &intervals)?;
        for (tf, open) in intervals {
            let close = tf.bar_close(open)?;
            if close <= seed {
                require(
                    close == seed
                        && !self.pending.contains(&(tf, open))
                        && self
                            .materialized
                            .get(&(tf, open))
                            .is_some_and(|record| record.status == BarStatus::Gapped),
                    "seed-tail reconstruction may only complete a settled original GAPPED close",
                )?;
            }
        }
        Ok(())
    }

    /// The native tail is still retained or its whole UTC day was sealed by the ordinary
    /// verified retention contract. No minute values are rewritten or synthesized here.
    pub fn has_consumed_seed_tail(&self, seed: Ts) -> Result<bool, BarError> {
        let open = seed.checked_sub(Dur::MINUTE)?;
        Ok(self
            .minutes
            .get(&open)
            .is_some_and(|bar| bar.finalized && bar.late && bar.bar_source_revision == 0)
            || find_sealed_overlap(&self.sealed, open, seed).is_some())
    }

    /// Applies a finalized native 1m bar: a new minute, a correction (higher revision) or an
    /// identical duplicate. Refused: a lower revision, other values under the applied revision,
    /// a NO_TRADE minute inserted into a FINALIZED interval, and any offer into an interval sealed
    /// by [`BarAggregator::apply_retention`] (module rules).
    pub fn apply_minute(&mut self, bar: Bar) -> Result<MinuteApplied, BarError> {
        self.validate_minute(&bar)?;
        let intervals = self
            .scope
            .derived()
            .iter()
            .copied()
            .map(|tf| Ok((tf, tf.bar_open(bar.open_time)?)))
            .collect::<Result<Vec<_>, TimeError>>()?;
        self.validate_unsealed(bar.open_time, &intervals)?;
        let applied = match self.minutes.get(&bar.open_time) {
            None => MinuteApplied::Inserted,
            Some(held) => evaluate_offer(held, &bar)?,
        };
        if applied == MinuteApplied::Duplicate {
            return Ok(applied);
        }
        if applied == MinuteApplied::Inserted {
            self.validate_no_trade_insert(bar.open_time, &intervals)?;
            let first = self
                .first_minute
                .map_or(bar.open_time, |t| t.min(bar.open_time));
            self.first_minute = Some(first);
        }
        self.pending.extend(intervals);
        self.minutes.insert(bar.open_time, bar);
        Ok(applied)
    }

    /// Seals complete source intervals after all timeframes owned by this consumer closed:
    /// full scope uses UTC days after D1/W1/MO1, intraday scope uses M15. GAPPED source remains
    /// repairable. A later offer into a sealed interval is explicitly refused in either scope.
    pub fn apply_retention(&mut self) -> Result<WorkingSetSize, BarError> {
        let mut dropped = WorkingSetSize::default();
        let Some(boundary) = self.boundary else {
            return Ok(dropped);
        };
        let mut cursor = self.minutes.keys().next().copied();
        while let Some(minute) = cursor {
            let open = self.scope.seal_unit().bar_open(minute)?;
            let close = self.scope.seal_unit().bar_close(open)?;
            if self.is_interval_sealable(open, boundary)? {
                let doomed: Vec<Ts> = self.minutes.range(open..close).map(|(t, _)| *t).collect();
                for open_time in doomed {
                    self.minutes.remove(&open_time);
                    dropped.minutes += 1;
                }
                self.record_sealed_interval(open, close);
            }
            cursor = self.minutes.range(close..).next().map(|(t, _)| *t);
        }
        let mut doomed = Vec::new();
        for &(tf, open) in self.materialized.keys() {
            if find_sealed_overlap(&self.sealed, open, tf.bar_close(open)?).is_some() {
                doomed.push((tf, open));
            }
        }
        for key in doomed {
            self.materialized.remove(&key);
            dropped.records += 1;
        }
        Ok(dropped)
    }

    /// Current working-set size (the retention test's and the caller's memory gauge).
    pub fn read_working_set(&self) -> WorkingSetSize {
        WorkingSetSize {
            minutes: self.minutes.len(),
            records: self.materialized.len(),
        }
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
        self.validate_derived_tf(tf)?;
        self.validate_boundary(boundary)?;
        compute_interval(
            &self.minutes,
            self.target,
            tf,
            tf.bar_open(boundary)?,
            boundary,
        )
    }

    /// Latest record of every materialized `tf` interval still held, by open time (records of
    /// intervals sealed by [`BarAggregator::apply_retention`] are dropped).
    pub fn read_series(&self, tf: Tf) -> Result<Vec<&DerivedInterval>, BarError> {
        self.validate_derived_tf(tf)?;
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

    /// Retention (module rules): no offer may change an interval that meets a sealed day, since
    /// its dropped minutes can no longer be re-folded.
    fn validate_unsealed(&self, open_time: Ts, intervals: &[(Tf, Ts)]) -> Result<(), BarError> {
        for &(tf, interval_open) in intervals {
            let close = tf.bar_close(interval_open)?;
            if find_sealed_overlap(&self.sealed, interval_open, close).is_some() {
                return Err(BarError::Sealed {
                    open_time,
                    tf,
                    interval_open,
                });
            }
        }
        Ok(())
    }

    /// All enclosing intervals required by this scope are finalized and no longer pending.
    /// A previously sealed enclosing interval was already complete and cannot change.
    fn is_interval_sealable(&self, source_open: Ts, boundary: Ts) -> Result<bool, BarError> {
        for &tf in self.scope.sealing() {
            let open = tf.bar_open(source_open)?;
            let close = tf.bar_close(open)?;
            let settled = find_sealed_overlap(&self.sealed, open, close).is_some()
                || self
                    .materialized
                    .get(&(tf, open))
                    .is_some_and(|record| record.status == BarStatus::Finalized);
            if close > boundary || !settled || self.pending.contains(&(tf, open)) {
                return Ok(false);
            }
        }
        Ok(true)
    }

    /// Adds a complete source interval to the sealed ranges, merging adjacent ones.
    fn record_sealed_interval(&mut self, open: Ts, close: Ts) {
        let (mut start, mut end) = (open, close);
        if let Some((&before, &before_end)) = self.sealed.range(..=open).next_back()
            && before_end >= open
        {
            start = before;
            end = end.max(before_end);
        }
        if let Some(&after_end) = self.sealed.get(&close) {
            self.sealed.remove(&close);
            end = end.max(after_end);
        }
        self.sealed.insert(start, end);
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
        for &tf in self.scope.derived() {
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
        let first = match (self.target.semantics, self.first_minute) {
            (EmptyIntervalSemantics::Gap, Some(first)) => first,
            _ => return Ok(Vec::new()),
        };
        let mut gaps = Vec::new();
        for &tf in self.scope.derived() {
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

    fn validate_derived_tf(&self, tf: Tf) -> Result<(), BarError> {
        if self.scope.derived().contains(&tf) {
            Ok(())
        } else {
            Err(BarError::NotDerivedTf { tf })
        }
    }
}

/// The sealed range meeting `[open, close)`, if any (ranges are disjoint and ascending, so only the
/// last one starting before `close` can meet it).
fn find_sealed_overlap(sealed: &BTreeMap<Ts, Ts>, open: Ts, close: Ts) -> Option<(Ts, Ts)> {
    sealed
        .range(..close)
        .next_back()
        .filter(|(_, end)| **end > open)
        .map(|(start, end)| (*start, *end))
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
