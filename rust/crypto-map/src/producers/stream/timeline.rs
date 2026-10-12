//! New-close producer batches, with persistent calendar and naked-POC retirement cursors.
use std::collections::BTreeMap;

use crypto_domain::num::{Px, Ts};
use crypto_domain::time::Tf;

use crate::member::MemberSource;
use crate::policy::MapPolicy;
use crate::producers::observation::{Batch, MemberKey, Timeline};
use crate::producers::series::{SeriesSet, TfSeries};
use crate::producers::{
    PERIOD_TFS, PIVOT_TFS, ProducerError, WINDOW_TFS, compute_pivot_lifetime,
    naked_poc::{NakedObservation, build_naked_observation},
    period_levels::record_period_levels_after,
    pivots::record_pivots_after,
    read_bar_count, volume,
};

pub(super) mod snapshot;

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct NakedWatch {
    key: MemberKey,
    #[serde(with = "crate::producers::snapshot::exact_float")]
    low: f64,
    #[serde(with = "crate::producers::snapshot::exact_float")]
    high: f64,
    next_open: Ts,
}

#[derive(Default)]
pub(super) struct DeltaTimeline {
    scheduled: BTreeMap<Ts, Vec<MemberKey>>,
    naked: Vec<NakedWatch>,
}

impl DeltaTimeline {
    pub(super) fn build(
        &mut self,
        series: &SeriesSet<'_>,
        tick: Px,
        policy: &MapPolicy,
        after: Option<Ts>,
        at: Ts,
    ) -> Result<BTreeMap<Ts, Batch>, ProducerError> {
        let mut timeline = Timeline::default();
        for tf in PIVOT_TFS {
            let source = series.get(tf)?;
            let k = read_bar_count(policy.pivot_k.get(tf), "map.pivot_k")?;
            let lifetime = compute_pivot_lifetime(tf, policy)?;
            record_pivots_after(&mut timeline, source, (k, lifetime), after)?;
        }
        for tf in PERIOD_TFS {
            record_period_levels_after(
                &mut timeline,
                series.get(tf)?,
                tick,
                policy.period_width,
                after,
            )?;
        }
        for tf in WINDOW_TFS {
            record_window(&mut timeline, series, tf, policy, after)?;
        }
        self.record_sessions(&mut timeline, series, policy, after)?;
        let mut batches: BTreeMap<_, _> = timeline.into_batches().collect();
        // The batch API knows retirements only through its current decision time. The stream
        // schedules the next calendar close even when its bar/profile will be missing.
        for batch in batches.values_mut() {
            batch.retirements.clear();
            for observation in &batch.arrivals {
                if matches!(
                    observation.key.source,
                    MemberSource::PeriodHigh
                        | MemberSource::PeriodLow
                        | MemberSource::PeriodClose
                        | MemberSource::VolumePoc
                        | MemberSource::VolumeHvn
                ) {
                    let end = observation.key.tf.bar_close(observation.available_at)?;
                    self.scheduled.entry(end).or_default().push(observation.key);
                } else if let (MemberSource::SwingPivot, Some(end)) =
                    (observation.key.source, observation.retires_at)
                {
                    // 15m pivot lifetime (`super::super` module decision 7): only a stream that
                    // owns a 15m series (`MapStream::create_with_m15`) has such a pivot.
                    self.scheduled.entry(end).or_default().push(observation.key);
                }
            }
        }
        // The batch API files a 15m pivot's retirement at its `retires_at`, normally after this
        // decision time; that retirement is scheduled above, so the emptied future batch is
        // dropped (it would otherwise fall outside the decision interval). Without 15m every
        // batch is due by `at` and nothing is dropped.
        batches.retain(|due, batch| {
            *due <= at
                || !(batch.arrivals.is_empty()
                    && batch.bar_closes.is_empty()
                    && batch.retirements.is_empty()
                    && batch.unscaled == 0)
        });
        for tf in PIVOT_TFS {
            let source = series.get(tf)?;
            let first = after.map_or(0, |cut| source.closed_count(cut));
            for (index, close) in source.closes.iter().enumerate().skip(first) {
                batches
                    .entry(*close)
                    .or_default()
                    .bar_closes
                    .push((tf, index));
            }
        }
        while self
            .scheduled
            .first_key_value()
            .is_some_and(|(due, _)| *due <= at)
        {
            if let Some((due, keys)) = self.scheduled.pop_first() {
                batches.entry(due).or_default().retirements.extend(keys);
            }
        }
        let h1 = series.get(Tf::H1)?;
        let mut keep = Vec::with_capacity(self.naked.len());
        for mut watch in self.naked.drain(..) {
            if let Some(due) = watch.advance(h1, at)? {
                batches.entry(due).or_default().retirements.push(watch.key);
            } else {
                keep.push(watch);
            }
        }
        self.naked = keep;
        Ok(batches)
    }

    fn record_sessions(
        &mut self,
        timeline: &mut Timeline,
        series: &SeriesSet<'_>,
        policy: &MapPolicy,
        after: Option<Ts>,
    ) -> Result<(), ProducerError> {
        for (session_tf, sub_tf) in [(Tf::D1, Tf::H1), (Tf::W1, Tf::H1), (Tf::MO1, Tf::H4)] {
            let sessions = volume::build_session_profiles_after(
                series.get(sub_tf)?,
                session_tf,
                policy,
                after,
            )?;
            let source = series.get(session_tf)?;
            volume::record_session_members(timeline, &sessions, source)?;
            if session_tf != Tf::D1 {
                continue;
            }
            for session in &sessions {
                match build_naked_observation(session, source)? {
                    Some(NakedObservation {
                        observation,
                        band_low,
                        band_high,
                    }) => {
                        self.naked.push(NakedWatch {
                            key: observation.key,
                            low: band_low,
                            high: band_high,
                            next_open: session.close,
                        });
                        timeline.record(observation);
                    }
                    None => timeline.record_unscaled(session.close, 1),
                }
            }
        }
        Ok(())
    }
}

fn record_window(
    timeline: &mut Timeline,
    series: &SeriesSet<'_>,
    tf: Tf,
    policy: &MapPolicy,
    after: Option<Ts>,
) -> Result<(), ProducerError> {
    let window = read_bar_count(policy.vp_window.get(tf), "map.vp_window")?;
    volume::record_window_profiles_after(timeline, series.get(tf)?, window, policy, after)
}

impl NakedWatch {
    fn advance(&mut self, h1: &TfSeries<'_>, at: Ts) -> Result<Option<Ts>, ProducerError> {
        let first = h1
            .bars
            .partition_point(|bar| bar.open_time < self.next_open);
        for (index, bar) in h1.bars.iter().enumerate().skip(first) {
            if bar.open_time > self.next_open {
                return Ok(Some(Tf::H1.bar_close(self.next_open)?));
            }
            if bar.low.to_f64() <= self.high && bar.high.to_f64() >= self.low {
                return Ok(Some(h1.closes[index]));
            }
            self.next_open = h1.closes[index];
        }
        let missing_close = Tf::H1.bar_close(self.next_open)?;
        Ok((missing_close <= at).then_some(missing_close))
    }
}
