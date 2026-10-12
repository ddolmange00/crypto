//! Healthy native producer checkpoint. A refused producer cannot be relabeled healthy;
//! its containing history owner must persist the terminal failure latch separately.
use super::*;
use crate::producers::cluster::snapshot::ZoneBookSnapshot;
use crate::producers::snapshot::require;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};
use series::snapshot::OwnedSeriesSetSnapshot;
use timeline::snapshot::TimelineSnapshot;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MapStreamSnapshot {
    schema: String,
    captured_at: Ts,
    symbol: Symbol,
    tick: Px,
    policy: Digest32,
    limits: StreamLimits,
    series: OwnedSeriesSetSnapshot,
    book: ZoneBookSnapshot,
    timeline: TimelineSnapshot,
    at: Option<Ts>,
    unscaled: u32,
}
mod artifact;
impl<'a> MapStream<'a> {
    pub fn capture_snapshot_checked(
        &self,
        captured_at: Ts,
    ) -> Result<MapStreamSnapshot, ProducerError> {
        require(
            self.refusal.is_none() && self.at.is_none_or(|at| at <= captured_at),
            "cannot checkpoint refused/future map stream as healthy",
        )?;
        Ok(MapStreamSnapshot {
            schema: "crypto.v3.MapStreamSnapshot.v1".into(),
            captured_at,
            symbol: self.symbol,
            tick: self.tick,
            policy: canonical_digest("crypto.v3.MapStreamPolicy.v1", self.policy)?,
            limits: self.limits,
            series: self.series.capture_snapshot(),
            book: self.book.capture_snapshot(),
            timeline: self.timeline.capture_snapshot(),
            at: self.at,
            unscaled: self.unscaled,
        })
    }
    pub fn restore_snapshot_checked(
        s: MapStreamSnapshot,
        symbol: Symbol,
        tick: Px,
        policy: &'a MapPolicy,
        limits: StreamLimits,
        captured_at: Ts,
        budget: SnapshotLimits,
    ) -> Result<Self, ProducerError> {
        require(
            s.schema == "crypto.v3.MapStreamSnapshot.v1"
                && s.captured_at == captured_at
                && s.symbol == symbol
                && s.tick == tick
                && s.limits == limits
                && s.policy == canonical_digest("crypto.v3.MapStreamPolicy.v1", policy)?
                && s.at.is_none_or(|at| at <= captured_at),
            "map stream snapshot schema/cut/source/policy/limits differs",
        )?;
        let count = s
            .book
            .allocation_count()
            .and_then(|b| b.checked_add(s.timeline.allocation_count()?))
            .and_then(|n| n.checked_add(s.series.series.len()))
            .and_then(|n| {
                s.series.series.iter().try_fold(n, |n, series| {
                    n.checked_add(series.bars.len())?
                        .checked_add(series.atr.len())?
                        .checked_add(series.wilder.seed.len())
                })
            });
        let strings = s
            .series
            .series
            .iter()
            .try_fold(s.schema.len(), |n, series| {
                n.checked_add(series.wilder.schema.len())
            });
        require(
            count.is_some_and(|n| n <= budget.max_entries)
                && strings.is_some_and(|n| n <= budget.max_string_bytes),
            "map stream snapshot allocation exceeds bound",
        )?;
        let mut restored = Self::new(symbol, tick, policy, limits)?;
        restored.series = OwnedSeriesSet::restore_snapshot_checked(
            s.series,
            symbol,
            s.at,
            policy.atr_period,
            limits.max_bars_per_tf,
            budget,
        )?;
        let at = s.at.unwrap_or(captured_at);
        let series = restored.series.view(at);
        restored.book =
            ZoneBook::restore_snapshot_checked(s.book, symbol, policy, &series, at, budget)?;
        restored.timeline = DeltaTimeline::restore_snapshot_checked(
            s.timeline,
            &restored.book,
            at,
            budget.max_entries,
        )?;
        let counts = restored.book.measure();
        require(
            counts.zones <= limits.max_zones
                && counts.revisions <= limits.max_revisions
                && counts.live_members <= limits.max_live_members
                && (s.at.is_some()
                    || (counts.zones == 0 && restored.series.len() == 0 && s.unscaled == 0)),
            "map stream snapshot native capacity/origin differs",
        )?;
        restored.at = s.at;
        restored.unscaled = s.unscaled;
        Ok(restored)
    }

    /// Read the original producer cut without consuming another bar or advancing the clock.
    pub fn read_restored_facts(&self) -> Result<Option<PitFacts>, ProducerError> {
        if let Some(error) = &self.refusal {
            return Err(error.clone());
        }
        Ok(self.at.map(|at| {
            let atrs = self.series.view(at).read_atrs(at);
            self.book.build_pit_facts(at, self.unscaled, atrs)
        }))
    }

    pub fn read_applied_at(&self) -> Option<Ts> {
        self.at
    }

    /// Original indexed input retained by this producer, for same-cut source binding.
    pub fn read_retained_bars(
        &self,
        tf: crypto_domain::time::Tf,
    ) -> Result<&[crypto_domain::bar::Bar], ProducerError> {
        let view = self.series.view(self.at.unwrap_or(Ts(0)));
        Ok(view.get(tf)?.bars)
    }
}
