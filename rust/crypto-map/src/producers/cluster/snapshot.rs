//! Mutable producer zones and historical revisions, with original insertion and cursor order.
use super::*;
use crate::producers::observation::{MemberBand, PivotSide};
use crate::producers::snapshot::{lineage::LineageSnapshot, require};
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ZoneBookSnapshot {
    zones: Vec<ZoneState>,
    lineages: Vec<LineageSnapshot>,
    member_zone: Vec<(MemberKey, usize)>,
}
mod artifact;
impl ZoneBookSnapshot {
    pub(crate) fn has_complete_revision_history(&self) -> bool {
        self.lineages
            .iter()
            .all(LineageSnapshot::has_complete_revision_history)
    }

    pub(crate) fn allocation_count(&self) -> Option<usize> {
        self.zones
            .iter()
            .try_fold(
                self.zones.len().checked_add(self.member_zone.len())?,
                |n, z| n.checked_add(z.members.len())?.checked_add(z.touches.len()),
            )?
            .checked_add(
                self.lineages
                    .iter()
                    .try_fold(0usize, |n, l| n.checked_add(l.allocation_count()?))?,
            )
    }
}
impl<'a> ZoneBook<'a> {
    pub(crate) fn capture_snapshot(&self) -> ZoneBookSnapshot {
        ZoneBookSnapshot {
            zones: self.zones.clone(),
            lineages: self.lineages.iter().map(LineageSnapshot::capture).collect(),
            member_zone: self.member_zone.iter().map(|(k, i)| (*k, *i)).collect(),
        }
    }
    pub(crate) fn observations(&self) -> impl Iterator<Item = &Observation> {
        self.zones
            .iter()
            .flat_map(|z| z.members.iter().map(|m| &m.observation))
    }
    pub(crate) fn restore_snapshot_checked(
        s: ZoneBookSnapshot,
        symbol: Symbol,
        policy: &'a MapPolicy,
        series: &SeriesSet<'_>,
        at: Ts,
        budget: SnapshotLimits,
    ) -> Result<Self, ProducerError> {
        require(
            s.zones.len() == s.lineages.len()
                && s.allocation_count()
                    .is_some_and(|n| n <= budget.max_entries),
            "zone snapshot allocation/lineage count differs",
        )?;
        require(
            s.member_zone.windows(2).all(|w| w[0].0 < w[1].0),
            "zone snapshot member index duplicate/order differs",
        )?;
        let mut ids = BTreeMap::new();
        let mut members = BTreeMap::new();
        let mut lineages = Vec::with_capacity(s.lineages.len());
        for (index, (zone, saved)) in s.zones.iter().zip(s.lineages).enumerate() {
            require(
                ids.insert(zone.level_id, index).is_none()
                    && saved.level_id == zone.level_id
                    && saved.producer == zone.producer,
                "zone snapshot duplicate identity/lineage differs",
            )?;
            validate_zone(zone, series, policy, at)?;
            for member in &zone.members {
                require(
                    members.insert(member.observation.key, index).is_none(),
                    "zone snapshot member has multiple parents",
                )?;
            }
            let lineage = saved.restore(symbol, at)?;
            let last = lineage.revisions.last().ok_or(ProducerError::Book {
                rule: "snapshot lineage without final revision",
            })?;
            let z = &last.zone;
            require(
                z.producer == zone.producer
                    && z.confirmed_at == zone.confirmed_at
                    && z.formed_at == zone.formed_at
                    && z.structural_role == zone.role
                    && last.dissolved == zone.dissolved
                    && last.held == zone.held.map(|h| h.facts)
                    && z.touches.len() == zone.touches.len()
                    && z.touches
                        .iter()
                        .zip(&zone.touches)
                        .all(|(r, t)| r.touch_id == t.id && r.at == t.at),
                "zone snapshot final revision disagrees with current owner",
            )?;
            // A batch may retire several members. Internal geometry follows intermediate
            // removals; the final dissolved revision deliberately publishes the last live
            // revision's geometry. Both native values are retained, never normalized.
            if !zone.dissolved {
                require(
                    z.tf == zone.rep_tf && (z.lo, z.hi) == zone.band,
                    "live zone snapshot geometry differs from final revision",
                )?;
            }
            lineages.push(lineage);
        }
        require(
            members.iter().map(|(k, i)| (*k, *i)).eq(s.member_zone),
            "zone snapshot member ownership index differs",
        )?;
        Ok(Self {
            symbol,
            policy,
            zones: s.zones,
            lineages: Arc::new(lineages),
            ids: Arc::new(ids),
            member_zone: members,
        })
    }
}
fn validate_zone(
    z: &ZoneState,
    series: &SeriesSet<'_>,
    policy: &MapPolicy,
    at: Ts,
) -> Result<(), ProducerError> {
    require(
        !z.changed
            && z.formed_at <= z.confirmed_at
            && z.confirmed_at <= at
            && z.band.0 <= z.band.1
            && z.band.1.0.checked_sub(z.band.0.0).is_some()
            && z.dissolved == z.members.is_empty(),
        "zone snapshot uncommitted/malformed current state",
    )?;
    series.get(z.rep_tf)?;
    if let Some(rep) = z.members.iter().map(|m| m.observation.key.tf).max() {
        require(rep == z.rep_tf, "zone snapshot representative TF differs")?;
    }
    let mut touches = std::collections::BTreeSet::new();
    for t in &z.touches {
        require(
            t.start <= t.at
                && t.at < t.end
                && t.start < t.end
                && t.end <= at
                && touches.insert(t.id),
            "zone snapshot touch interval/identity differs",
        )?;
    }
    if let Some(h) = z.held {
        let source = series.get(h.tf)?;
        // Borrowed replay indices address the full immutable range, including future bars;
        // mutable cursors reach only the prefix closed at this exact producer cut. For the
        // streaming owner every retained bar is already closed, so this remains its full length.
        // A dissolved zone is never re-measured (`ZoneBook::apply_bar_close`), so its intact
        // cursor stays where its last member retired; only 15m-tier swing zones dissolve (D-50
        // pivot lifetime), every other swing zone keeps the exact current-cursor check.
        let closed = source.closed_count(at);
        require(
            z.producer == LevelProducer::SwingPivot
                && h.facts.held_at <= at
                && h.next_index <= closed
                && if h.facts.intact {
                    h.run < policy.held_break_closes && (z.dissolved || h.next_index == closed)
                } else {
                    h.run == policy.held_break_closes
                },
            "zone snapshot held cursor/run differs",
        )?;
    }
    for m in &z.members {
        let o = &m.observation;
        let source = series.get(o.key.tf)?;
        let closed = source.closed_count(at);
        require(
            producer_of(o.key.source) == z.producer
                && o.anchor.0 > 0
                && o.reference_close.0 > 0
                && o.key.formed_at <= o.available_at
                && o.available_at <= at
                && o.atr.is_finite()
                && o.atr > 0.0
                && (o.key.source == crate::member::MemberSource::VolumeHvn || o.key.ordinal == 0),
            "zone snapshot member identity/time/statistic differs",
        )?;
        match (o.pivot, m.reaction, o.band) {
            (Some(p), Some(r), MemberBand::Swing) => {
                require(
                    z.producer == LevelProducer::SwingPivot
                        && p.index < p.confirm_index
                        && p.confirm_index < closed
                        && p.confirm_index <= r.measured_through
                        && Some(r.measured_through) == closed.checked_sub(1)
                        && r.excursion >= 0
                        && o.available_at <= r.published_at
                        && r.published_at <= at,
                    "zone snapshot reaction/pivot cursor differs",
                )?;
                let pivot = &source.bars[p.index];
                let (kind, anchor) = match p.side {
                    PivotSide::High => (crate::member::AnchorKind::High, pivot.high),
                    PivotSide::Low => (crate::member::AnchorKind::Low, pivot.low),
                };
                require(
                    o.key.kind == kind
                        && o.anchor == anchor
                        && o.key.formed_at == pivot.open_time
                        && o.reference_close == pivot.close
                        && o.available_at == source.closes[p.confirm_index]
                        && source.atr[p.confirm_index].map(f64::to_bits) == Some(o.atr.to_bits())
                        && p.confirm_index - p.index
                            == policy.pivot_k.get(o.key.tf).unwrap_or(0) as usize
                        && source.is_contiguous(p.index, p.confirm_index),
                    "zone snapshot pivot source facts differ",
                )?;
            }
            (None, None, MemberBand::Fixed { lo, hi }) => {
                require(
                    z.producer != LevelProducer::SwingPivot && lo <= o.anchor && o.anchor <= hi,
                    "zone snapshot fixed member band differs",
                )?;
            }
            _ => {
                return Err(ProducerError::Book {
                    rule: "snapshot member reaction/band type differs",
                });
            }
        }
    }
    Ok(())
}
