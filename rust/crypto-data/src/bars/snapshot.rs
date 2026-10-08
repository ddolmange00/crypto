//! Owned, exact checkpoint of the retained aggregator working set. No historical lake reads.
use crypto_domain::bar::{Bar, BarFields, SeriesId};
use crypto_domain::canonical::TaggedHasher;
use crypto_domain::error::ContractError;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::{Dur, Ts};
use crypto_domain::time::Tf;
use serde::{Deserialize, Serialize};

use super::{AggregationScope, BarAggregator, find_sealed_overlap};
use crate::bars::aggregate::compute_interval;
use crate::bars::{BarError, BarStatus, Coverage, DerivedInterval, EmptyIntervalSemantics};

/// Full-history scope stays v1. Intraday-only owners emit v2 and need their explicit reader.
pub const BAR_AGGREGATOR_SNAPSHOT_VERSION: u32 = 1;

fn identity_value<T: Serialize>(hash: &mut TaggedHasher, value: &T) -> Result<(), ContractError> {
    hash.update(&canonical_digest("crypto.v3.BarAggregatorIdentityChunk.v1", value)?.0);
    Ok(())
}

fn identity_rows<T: Serialize>(
    hash: &mut TaggedHasher,
    label: &str,
    rows: impl IntoIterator<Item = T>,
) -> Result<(), ContractError> {
    identity_value(hash, &("begin", label))?;
    let mut rows = rows.into_iter();
    let mut count = 0usize;
    loop {
        let chunk: Vec<T> = rows.by_ref().take(1024).collect();
        if chunk.is_empty() {
            break;
        }
        count = count
            .checked_add(chunk.len())
            .ok_or(ContractError::Invariant {
                object: "BarAggregatorSnapshotIdentity",
                rule: "row count overflow",
            })?;
        identity_value(hash, &chunk)?;
    }
    identity_value(hash, &("end", label, count))
}

impl BarAggregator {
    /// Binds the actual retained owner state, including unfinished source intervals.
    /// Encodes at most 1024 borrowed map entries per chunk; no owned snapshot is built.
    pub fn capture_snapshot_identity(&self) -> Result<Digest32, ContractError> {
        let mut hash = TaggedHasher::new("crypto.v3.BarAggregatorSnapshotIdentity.v1");
        identity_value(
            &mut hash,
            &(
                self.scope.snapshot_version(),
                self.source,
                Tf::M1,
                self.target.series_id,
                self.target.semantics,
                self.scope.derived(),
                self.scope.sealing(),
                self.first_minute,
                self.boundary,
            ),
        )?;
        identity_rows(&mut hash, "minutes", self.minutes.iter())?;
        identity_rows(&mut hash, "pending", self.pending.iter())?;
        // DerivedInterval's native Serialize includes coverage, status, late/revises,
        // and the complete optional Bar, without a lossy display projection.
        identity_rows(&mut hash, "materialized", self.materialized.iter())?;
        identity_rows(&mut hash, "sealed", self.sealed.iter())?;
        Ok(Digest32(hash.finalize()))
    }
}

/// Compound map/set keys are explicit entries, in Rust `(Tf, Ts)` order, never JSON map keys.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BarIntervalKey {
    pub tf: Tf,
    pub open_time: Ts,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
/// Legacy wire name: D1-aligned for v1; M15-aligned for intraday v2.
pub struct SealedDayRange {
    pub start: Ts,
    pub end: Ts,
}

/// Latest materialized record, including its original emission stamps. `bar` is rechecked by
/// the domain constructor during restoration rather than trusted as deserialized state.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DerivedIntervalSnapshot {
    pub series_id: SeriesId,
    pub tf: Tf,
    pub open_time: Ts,
    pub late: bool,
    pub revises: bool,
    pub coverage: Coverage,
    pub status: BarStatus,
    pub bar: Option<BarFields>,
}

/// Only state already retained by `BarAggregator`; capture does not expand its retention horizon.
/// Minutes and sealed ranges ascend by time, interval entries by `(Tf, open_time)`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BarAggregatorSnapshot {
    pub schema_version: u32,
    pub source: SeriesId,
    pub source_tf: Tf,
    pub derived_series: SeriesId,
    pub semantics: EmptyIntervalSemantics,
    pub derived_tfs: Vec<Tf>,
    pub minutes: Vec<BarFields>,
    pub first_minute: Option<Ts>,
    pub pending: Vec<BarIntervalKey>,
    pub materialized: Vec<DerivedIntervalSnapshot>,
    pub sealed: Vec<SealedDayRange>,
    pub boundary: Option<Ts>,
}

fn require(condition: bool, reason: &'static str) -> Result<(), BarError> {
    if condition {
        Ok(())
    } else {
        Err(BarError::InvalidSnapshot { reason })
    }
}

fn validate_order<T: Ord>(previous: &mut Option<T>, next: T) -> Result<(), BarError> {
    require(
        previous.as_ref().is_none_or(|held| held < &next),
        "entries must be strictly ordered without duplicates",
    )?;
    *previous = Some(next);
    Ok(())
}

impl BarAggregator {
    pub fn capture_snapshot(&self) -> BarAggregatorSnapshot {
        BarAggregatorSnapshot {
            schema_version: self.scope.snapshot_version(),
            source: self.source,
            source_tf: Tf::M1,
            derived_series: self.target.series_id,
            semantics: self.target.semantics,
            derived_tfs: self.scope.derived().to_vec(),
            minutes: self
                .minutes
                .values()
                .map(|bar| bar.clone().into_fields())
                .collect(),
            first_minute: self.first_minute,
            pending: self
                .pending
                .iter()
                .map(|&(tf, open_time)| BarIntervalKey { tf, open_time })
                .collect(),
            materialized: self
                .materialized
                .values()
                .map(DerivedIntervalSnapshot::capture)
                .collect(),
            sealed: self
                .sealed
                .iter()
                .map(|(&start, &end)| SealedDayRange { start, end })
                .collect(),
            boundary: self.boundary,
        }
    }

    /// Builds a fresh aggregator atomically; malformed snapshots never alter an existing instance.
    pub fn restore_snapshot_checked(snapshot: BarAggregatorSnapshot) -> Result<Self, BarError> {
        Self::restore_scoped_snapshot(snapshot, false)
    }

    /// Only an intraday consumer can accept v2; v1 is restored unchanged for an explicit
    /// one-way migration on its next input. Full bar/history owners continue to require v1.
    pub fn restore_intraday_snapshot_checked(
        snapshot: BarAggregatorSnapshot,
    ) -> Result<Self, BarError> {
        Self::restore_scoped_snapshot(snapshot, true)
    }

    fn restore_scoped_snapshot(
        snapshot: BarAggregatorSnapshot,
        intraday: bool,
    ) -> Result<Self, BarError> {
        require(
            snapshot.schema_version == BAR_AGGREGATOR_SNAPSHOT_VERSION
                || (intraday
                    && snapshot.schema_version == AggregationScope::Intraday.snapshot_version()),
            "unsupported schema version",
        )?;
        let mut restored = if snapshot.schema_version == BAR_AGGREGATOR_SNAPSHOT_VERSION {
            Self::new(snapshot.source)?
        } else {
            Self::new_intraday(snapshot.source)?
        };
        require(
            snapshot.source_tf == Tf::M1
                && snapshot.derived_tfs.as_slice() == restored.scope.derived(),
            "timeframe contract differs",
        )?;
        require(
            snapshot.derived_series == restored.target.series_id
                && snapshot.semantics == restored.target.semantics,
            "derived identity or venue semantics differs",
        )?;
        if let Some(boundary) = snapshot.boundary {
            restored.validate_boundary(boundary)?;
        }
        restored.boundary = snapshot.boundary;
        restored.first_minute = snapshot.first_minute;
        restored.restore_minutes(snapshot.minutes)?;
        restored.restore_sealed(snapshot.sealed)?;
        restored.restore_pending(snapshot.pending)?;
        restored.restore_materialized(snapshot.materialized)?;
        restored.validate_snapshot_relations()?;
        Ok(restored)
    }

    fn restore_minutes(&mut self, minutes: Vec<BarFields>) -> Result<(), BarError> {
        let mut previous = None;
        for fields in minutes {
            let bar = Bar::try_from(fields)?;
            self.validate_minute(&bar)?;
            validate_order(&mut previous, bar.open_time)?;
            self.minutes.insert(bar.open_time, bar);
        }
        Ok(())
    }

    fn restore_sealed(&mut self, ranges: Vec<SealedDayRange>) -> Result<(), BarError> {
        let mut previous_end = None;
        for range in ranges {
            require(
                range.start < range.end
                    && self.scope.seal_unit().is_bar_open(range.start)?
                    && self.scope.seal_unit().is_bar_open(range.end)?,
                "sealed ranges must contain whole source intervals",
            )?;
            require(
                previous_end.is_none_or(|end| end < range.start),
                "sealed ranges must be ordered, disjoint and merged",
            )?;
            let boundary = self.boundary.ok_or(BarError::InvalidSnapshot {
                reason: "sealed state requires a boundary",
            })?;
            let last_day = self
                .scope
                .seal_unit()
                .bar_open(range.end.checked_sub(Dur::MINUTE)?)?;
            for &tf in self.scope.sealing() {
                require(
                    tf.bar_close(tf.bar_open(last_day)?)? <= boundary,
                    "sealed day has an open sealing interval",
                )?;
            }
            require(
                self.minutes.range(range.start..range.end).next().is_none(),
                "sealed day contains retained minutes",
            )?;
            previous_end = Some(range.end);
            self.sealed.insert(range.start, range.end);
        }
        Ok(())
    }

    fn restore_pending(&mut self, pending: Vec<BarIntervalKey>) -> Result<(), BarError> {
        let mut previous = None;
        for key in pending {
            self.validate_derived_tf(key.tf)?;
            let close = key.tf.bar_close(key.open_time)?;
            validate_order(&mut previous, (key.tf, key.open_time))?;
            require(
                find_sealed_overlap(&self.sealed, key.open_time, close).is_none(),
                "pending interval overlaps sealed state",
            )?;
            require(
                self.minutes.range(key.open_time..close).next().is_some(),
                "pending interval has no source minute",
            )?;
            self.pending.insert((key.tf, key.open_time));
        }
        Ok(())
    }

    fn restore_materialized(
        &mut self,
        records: Vec<DerivedIntervalSnapshot>,
    ) -> Result<(), BarError> {
        let mut previous = None;
        for snapshot in records {
            let key = (snapshot.tf, snapshot.open_time);
            validate_order(&mut previous, key)?;
            let record = snapshot.restore(self)?;
            self.materialized.insert(key, record);
        }
        Ok(())
    }

    fn validate_snapshot_relations(&self) -> Result<(), BarError> {
        match self.first_minute {
            None => require(
                self.minutes.is_empty()
                    && self.pending.is_empty()
                    && self.materialized.is_empty()
                    && self.sealed.is_empty(),
                "state exists without first minute",
            )?,
            Some(first) => {
                require(
                    Tf::M1.is_bar_open(first)?,
                    "first minute is not minute aligned",
                )?;
                require(
                    self.minutes.contains_key(&first)
                        || find_sealed_overlap(&self.sealed, first, Tf::M1.bar_close(first)?)
                            .is_some(),
                    "first minute is neither retained nor sealed",
                )?;
                // A migrated v1 owner may already have sealed the initial partial UTC day
                // under NO_TRADE. Preserve that original witness in the narrower scope.
                let first_day = Tf::D1.bar_open(first)?;
                require(
                    self.minutes.keys().all(|&open| open >= first)
                        && self.sealed.keys().all(|&start| start >= first_day),
                    "state precedes first minute",
                )?;
            }
        }
        // Every retained source interval is either dirty, materialized, or frozen by retention.
        for &minute in self.minutes.keys() {
            for &tf in self.scope.derived() {
                let open = tf.bar_open(minute)?;
                let close = tf.bar_close(open)?;
                if find_sealed_overlap(&self.sealed, open, close).is_none() {
                    require(
                        self.pending.contains(&(tf, open))
                            || self.materialized.contains_key(&(tf, open)),
                        "source interval is missing pending/materialized state",
                    )?;
                }
            }
        }
        for (&(tf, open), record) in &self.materialized {
            let close = tf.bar_close(open)?;
            let current = compute_interval(&self.minutes, self.target, tf, open, close)?;
            if self.pending.contains(&(tf, open)) {
                let current = current.ok_or(BarError::PendingWithoutSource {
                    tf,
                    open_time: open,
                })?;
                require(
                    record.coverage.present <= current.coverage.present
                        && record.revision() < current.revision(),
                    "pending revision does not advance retained inputs",
                )?;
            } else {
                match current {
                    Some(mut current) => {
                        current.late = record.late;
                        current.revises = record.revises;
                        if let Some(bar) = current.bar.take() {
                            let mut fields = bar.into_fields();
                            fields.late = record.late;
                            current.bar = Some(Bar::try_from(fields)?);
                        }
                        require(
                            &current == record,
                            "settled materialized record disagrees with retained inputs",
                        )?;
                    }
                    None => require(
                        record.bar.is_none(),
                        "materialized bar has no retained inputs",
                    )?,
                }
            }
        }
        // Check counter/volume overflow even for pending open higher timeframes.
        for &(tf, open) in &self.pending {
            compute_interval(&self.minutes, self.target, tf, open, tf.bar_close(open)?)?;
        }
        Ok(())
    }
}

impl DerivedIntervalSnapshot {
    fn capture(record: &DerivedInterval) -> Self {
        Self {
            series_id: record.series_id,
            tf: record.tf,
            open_time: record.open_time,
            late: record.late,
            revises: record.revises,
            coverage: record.coverage,
            status: record.status,
            bar: record.bar.clone().map(Bar::into_fields),
        }
    }

    fn restore(self, aggregator: &BarAggregator) -> Result<DerivedInterval, BarError> {
        aggregator.validate_derived_tf(self.tf)?;
        let close = self.tf.bar_close(self.open_time)?;
        let boundary = aggregator.boundary.ok_or(BarError::InvalidSnapshot {
            reason: "materialized state requires a boundary",
        })?;
        require(
            self.series_id == aggregator.target.series_id,
            "materialized series differs",
        )?;
        require(
            close <= boundary && (!self.late || close < boundary),
            "materialized time or late stamp is invalid",
        )?;
        require(
            find_sealed_overlap(&aggregator.sealed, self.open_time, close).is_none(),
            "materialized interval overlaps sealed state",
        )?;
        let expected = u32::try_from(close.duration_since(self.open_time)?.0 / Dur::MINUTE.0)
            .map_err(|_| BarError::InvalidSnapshot {
                reason: "coverage overflow",
            })?;
        require(
            self.coverage.expected == expected && self.coverage.present <= expected,
            "coverage is inconsistent with timeframe",
        )?;
        let finalized = self.coverage.is_complete()
            || aggregator.target.semantics == EmptyIntervalSemantics::NoTrade;
        require(
            self.status
                == if finalized {
                    BarStatus::Finalized
                } else {
                    BarStatus::Gapped
                },
            "materialized status differs from coverage/semantics",
        )?;
        let bar = self.bar.map(Bar::try_from).transpose()?;
        match &bar {
            Some(bar) => require(
                self.coverage.present > 0
                    && bar.series_id == self.series_id
                    && bar.tf == self.tf
                    && bar.open_time == self.open_time
                    && bar.late == self.late
                    && bar.finalized == finalized
                    && bar.bar_source_revision >= self.coverage.present,
                "materialized bar fields or revision differ",
            )?,
            None => require(
                self.coverage.present == 0 && self.status == BarStatus::Gapped && !self.revises,
                "empty materialized interval is not an unrevised gap",
            )?,
        }
        let first = aggregator.first_minute.ok_or(BarError::InvalidSnapshot {
            reason: "materialized interval has no first minute",
        })?;
        require(
            self.open_time >= self.tf.bar_open(first)?,
            "materialized interval precedes first minute",
        )?;
        Ok(DerivedInterval {
            series_id: self.series_id,
            tf: self.tf,
            open_time: self.open_time,
            late: self.late,
            revises: self.revises,
            coverage: self.coverage,
            status: self.status,
            bar,
        })
    }
}
