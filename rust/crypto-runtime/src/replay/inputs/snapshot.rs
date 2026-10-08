//! Exact retained cost bars and ordered touch-sweep owners; normal input wire is unchanged.
use super::*;
use crypto_data::bars::BarAggregatorSnapshot;
use crypto_domain::bar::BarFields;
use crypto_domain::num::{Px, Ts};
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FiveMinuteBarsSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub aggregator: BarAggregatorSnapshot,
    pub bars: Vec<BarFields>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrackSweepSnapshot {
    pub stf: Tf,
    pub track_id: LevelTrackId,
    pub low: Px,
    pub high: Px,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SweepBookSnapshot {
    pub schema: String,
    pub sweeps: Vec<TrackSweepSnapshot>,
}

fn require(ok: bool, rule: &'static str) -> Result<(), DumpError> {
    if ok {
        Ok(())
    } else {
        Err(DumpError::History(format!("input window snapshot: {rule}")))
    }
}

fn validate_cut(s: &BarAggregatorSnapshot, at: Ts) -> Result<(), DumpError> {
    require(
        s.boundary.is_none_or(|boundary| boundary <= at)
            && s.first_minute.is_none_or(|first| first <= at),
        "future aggregator cursor",
    )?;
    for minute in &s.minutes {
        require(
            Tf::M1.bar_close(minute.open_time)? <= at,
            "future source minute",
        )?;
    }
    Ok(())
}

impl FiveMinuteBars {
    pub fn capture_snapshot_checked(&self, at: Ts) -> Result<FiveMinuteBarsSnapshot, DumpError> {
        let aggregator = self.aggregator.capture_snapshot();
        validate_cut(&aggregator, at)?;
        for bar in &self.bars {
            require(bar.close_time()? <= at, "future retained five-minute bar")?;
        }
        Ok(FiveMinuteBarsSnapshot {
            schema: "crypto.v3.FiveMinuteBarsSnapshot.v1".into(),
            captured_at: at,
            aggregator,
            bars: self.bars.iter().cloned().map(Bar::into_fields).collect(),
        })
    }

    pub fn restore_snapshot_checked(
        s: FiveMinuteBarsSnapshot,
        venue: Venue,
        symbol: Symbol,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<Self, DumpError> {
        let count = [
            s.bars.len(),
            s.aggregator.minutes.len(),
            s.aggregator.pending.len(),
            s.aggregator.materialized.len(),
            s.aggregator.sealed.len(),
        ]
        .into_iter()
        .try_fold(0usize, |sum, count| sum.checked_add(count));
        require(
            count.is_some_and(|count| count <= limits.max_entries)
                && s.schema.len() <= limits.max_string_bytes
                && s.bars.len() <= RECENT_FIVE_MINUTES,
            "entry/string/retention bound exceeded",
        )?;
        require(
            s.schema == "crypto.v3.FiveMinuteBarsSnapshot.v1"
                && s.captured_at == at
                && s.aggregator.source
                    == SeriesId {
                        venue,
                        symbol,
                        origin: SeriesOrigin::Native,
                    },
            "schema/source/cut differs",
        )?;
        validate_cut(&s.aggregator, at)?;
        let derived = Self::new(venue, symbol)?
            .aggregator
            .capture_snapshot()
            .derived_series;
        let mut bars = Vec::with_capacity(s.bars.len());
        // Native late corrections append revised bars; physical order and repeats are meaningful.
        for fields in s.bars {
            let bar = Bar::try_from(fields)?;
            require(
                bar.tf == Tf::M5
                    && bar.series_id == derived
                    && bar.finalized
                    && bar.close_time()? <= at,
                "invalid retained bar owner/finality/time",
            )?;
            require(
                s.aggregator
                    .boundary
                    .is_some_and(|boundary| bar.close_time().is_ok_and(|close| close <= boundary)),
                "retained bar exceeds materialization cursor",
            )?;
            bars.push(bar);
        }
        let mut latest_by_open = BTreeMap::new();
        for bar in &bars {
            latest_by_open.insert(bar.open_time, bar);
        }
        for (open, bar) in latest_by_open {
            if let Ok(index) = s
                .aggregator
                .materialized
                .binary_search_by_key(&(Tf::M5, open), |record| (record.tf, record.open_time))
            {
                let record = &s.aggregator.materialized[index];
                require(
                    record.bar.as_ref() == Some(&bar.clone().into_fields()),
                    "last retained revision differs from materialized owner",
                )?;
            }
        }
        Ok(Self {
            aggregator: BarAggregator::restore_intraday_snapshot_checked(s.aggregator)?,
            bars,
        })
    }
}

impl SweepBook {
    pub fn capture_snapshot(&self) -> SweepBookSnapshot {
        SweepBookSnapshot {
            schema: "crypto.v3.SweepBookSnapshot.v1".into(),
            sweeps: self
                .sweeps
                .iter()
                .map(|((stf, track_id), sweep)| TrackSweepSnapshot {
                    stf: *stf,
                    track_id: *track_id,
                    low: sweep.low,
                    high: sweep.high,
                })
                .collect(),
        }
    }

    /// This owner has no clock/symbol fields. The enclosing driver binds those identities.
    pub fn restore_snapshot_checked(
        s: SweepBookSnapshot,
        allowed_stfs: &[Tf],
        limits: SnapshotLimits,
    ) -> Result<Self, DumpError> {
        require(
            s.schema == "crypto.v3.SweepBookSnapshot.v1"
                && s.schema.len() <= limits.max_string_bytes
                && s.sweeps.len() <= limits.max_entries,
            "schema/bounds differs",
        )?;
        let mut previous = None;
        let mut sweeps = BTreeMap::new();
        for sweep in s.sweeps {
            let key = (sweep.stf, sweep.track_id);
            require(
                allowed_stfs.contains(&sweep.stf) && previous.is_none_or(|old| old < key),
                "sweep timeframe/order/duplicate differs",
            )?;
            require(
                sweep.low.0 > 0 && sweep.low <= sweep.high,
                "sweep geometry differs",
            )?;
            previous = Some(key);
            sweeps.insert(
                key,
                TrackSweep {
                    track_id: sweep.track_id,
                    low: sweep.low,
                    high: sweep.high,
                },
            );
        }
        Ok(Self { sweeps })
    }
}
