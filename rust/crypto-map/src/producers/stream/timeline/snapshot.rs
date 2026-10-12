//! Future calendar retirements and naked-POC watches. Their original ordering is retained.
use super::*;
use crate::producers::cluster::ZoneBook;
use crate::producers::snapshot::require;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct TimelineSnapshot {
    scheduled: Vec<(Ts, Vec<MemberKey>)>,
    naked: Vec<NakedWatch>,
}
mod artifact;
impl TimelineSnapshot {
    pub(crate) fn allocation_count(&self) -> Option<usize> {
        self.scheduled.iter().try_fold(
            self.scheduled.len().checked_add(self.naked.len())?,
            |n, (_, keys)| n.checked_add(keys.len()),
        )
    }
}
impl DeltaTimeline {
    pub(crate) fn capture_snapshot(&self) -> TimelineSnapshot {
        TimelineSnapshot {
            scheduled: self
                .scheduled
                .iter()
                .map(|(at, keys)| (*at, keys.clone()))
                .collect(),
            naked: self.naked.clone(),
        }
    }
    pub(crate) fn restore_snapshot_checked(
        s: TimelineSnapshot,
        book: &ZoneBook<'_>,
        at: Ts,
        max_entries: usize,
    ) -> Result<Self, ProducerError> {
        require(
            s.allocation_count().is_some_and(|n| n <= max_entries)
                && s.scheduled.windows(2).all(|w| w[0].0 < w[1].0),
            "timeline snapshot allocation/order differs",
        )?;
        let mut expected = BTreeSet::new();
        let mut naked = BTreeSet::new();
        for o in book.observations() {
            match o.key.source {
                // A 15m pivot (D-50) is scheduled to retire at its `retires_at`; every other pivot
                // lives through the history and is never scheduled.
                MemberSource::SwingPivot => {
                    if let Some(end) = o.retires_at {
                        expected.insert((end, o.key));
                    }
                }
                MemberSource::NakedPoc => {
                    naked.insert(o.key);
                }
                _ => {
                    expected.insert((o.key.tf.bar_close(o.available_at)?, o.key));
                }
            }
        }
        let mut scheduled = BTreeSet::new();
        for (due, keys) in &s.scheduled {
            require(
                *due > at && !keys.is_empty(),
                "timeline snapshot due cut differs",
            )?;
            for key in keys {
                require(
                    scheduled.insert((*due, *key)),
                    "timeline snapshot duplicate retirement",
                )?;
            }
        }
        require(
            scheduled == expected,
            "timeline snapshot retirement/member coverage differs",
        )?;
        let mut watched = BTreeSet::new();
        for w in &s.naked {
            require(
                w.key.source == MemberSource::NakedPoc
                    && watched.insert(w.key)
                    && w.low.is_finite()
                    && w.high.is_finite()
                    && w.low > 0.0
                    && w.low <= w.high
                    && Tf::H1.is_bar_open(w.next_open)?
                    && w.next_open <= at
                    && Tf::H1.bar_close(w.next_open)? > at,
                "timeline snapshot naked watch geometry/time differs",
            )?;
        }
        require(
            watched == naked,
            "timeline snapshot naked member coverage differs",
        )?;
        Ok(Self {
            scheduled: s.scheduled.into_iter().collect(),
            naked: s.naked,
        })
    }
}
