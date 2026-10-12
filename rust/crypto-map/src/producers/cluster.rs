//! Zone book: first-layer identity of producer anchors (STRATEGY §3 OBS-04 1층 "생산자별로 정체성을
//! 병합하고 대표 TF는 가장 높은 TF", `structure/book.py:365-425` semantics) replayed on the
//! [`Timeline`](super::observation::Timeline).
//!
//! Decision (canon silent on the first-layer merge distance, I23): an arriving anchor joins the
//! nearest live zone of its producer whose core (anchor range of the live members) it reaches within
//! `map.link × ATR` while the joined core stays within `map.core_cap × ATR` — OBS-04 view steps 3~4
//! on the first layer — where ATR is the ATR, at the arrival, of the finer of the anchor's and the
//! zone's representative timeframe (the anchor's own ATR, or the zone TF's latest usable ATR, which
//! stays in force across a GAPPED bar) (two structures are one identity only if they are one price at
//! the finer scale; the choice is symmetric in the pair). Ties go to the older zone. Otherwise the
//! anchor founds a zone. Assignments are never revisited, so identities are stable and a replay of
//! a prefix reproduces the same zones. Arm A instead re-clusters every window with a fee distance
//! (`structure/swing.py:_cluster`, average linkage), which OBS-03 #1 does not cite.
//!
//! 15m tier (D-50, `super` module decision 7): a 15m anchor joins only a zone whose representative
//! timeframe is 15m (a zone founded by and holding only 15m anchors) and a 1H-or-higher anchor never
//! joins such a zone. The 1H · 4H cards therefore read the same first-layer zones, ids, grades and
//! lineage whether or not the run feeds 15m bars, and a 15m close re-measures only 15m-tier zones (a
//! 1H-or-higher zone holds no 15m member to re-measure). A 15m pivot at the price of a 1H structure
//! is therefore its own first-layer zone; the 15m card's view (second layer) still merges the two
//! members by geometry.
use std::collections::BTreeMap;
use std::sync::Arc;

use crypto_domain::ids::LevelId;
use crypto_domain::level::LevelProducer;
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::{Tf, tf_rank};

use super::observation::{Batch, MemberKey, Observation};
use super::replay::BookCounts;
use super::series::SeriesSet;
use super::zone::{ZoneMember, ZoneState, compute_level_id, producer_of};
use super::{PitFacts, ProducerError, ZoneLineage};
use crate::atr::MapTfAtrs;
use crate::member::MapMember;
use crate::policy::MapPolicy;

pub(super) mod snapshot;

/// The 15m tier and the 1H-and-higher tier never share a first-layer zone (module docs).
fn is_same_tier(tf: Tf, zone_tf: Tf) -> bool {
    (tf == Tf::M15) == (zone_tf == Tf::M15)
}

/// Zone states and their revision chains. `lineages[i]` is the chain of `zones[i]`; the chains and
/// the id index are shared with the [`PitFacts`] snapshots ([`ZoneBook::build_pit_facts`]) and
/// copied on write only while a snapshot is still held (`Arc::make_mut`).
pub(crate) struct ZoneBook<'a> {
    symbol: Symbol,
    policy: &'a MapPolicy,
    zones: Vec<ZoneState>,
    lineages: Arc<Vec<ZoneLineage>>,
    ids: Arc<BTreeMap<LevelId, usize>>,
    member_zone: BTreeMap<MemberKey, usize>,
}

impl<'a> ZoneBook<'a> {
    pub fn new(symbol: Symbol, policy: &'a MapPolicy) -> ZoneBook<'a> {
        ZoneBook {
            symbol,
            policy,
            zones: Vec::new(),
            lineages: Arc::new(Vec::new()),
            ids: Arc::new(BTreeMap::new()),
            member_zone: BTreeMap::new(),
        }
    }

    /// Applies one instant: bar closes, arrivals (higher TF first), retirements, then one revision
    /// per changed zone dated `at`.
    pub fn apply_batch(
        &mut self,
        series: &SeriesSet<'_>,
        at: Ts,
        mut batch: Batch,
    ) -> Result<(), ProducerError> {
        batch
            .bar_closes
            .sort_by_key(|(tf, index)| (tf_rank(*tf), *index));
        for (tf, index) in batch.bar_closes {
            self.apply_bar_close(series, at, tf, index)?;
        }
        batch
            .arrivals
            .sort_by_key(|observation| observation.key.arrival_order());
        for observation in batch.arrivals {
            self.apply_arrival(series, at, observation)?;
        }
        batch.retirements.sort();
        for key in batch.retirements {
            self.apply_retirement(series, at, key)?;
        }
        if !self.zones.iter().any(|zone| zone.changed) {
            return Ok(());
        }
        let context = (self.symbol, self.policy);
        let lineages = Arc::make_mut(&mut self.lineages);
        for (zone, lineage) in self.zones.iter_mut().zip(lineages.iter_mut()) {
            if zone.changed {
                zone.record_revision(at, context, &mut lineage.revisions)?;
            }
        }
        Ok(())
    }

    fn apply_bar_close(
        &mut self,
        series: &SeriesSet<'_>,
        at: Ts,
        tf: Tf,
        index: usize,
    ) -> Result<(), ProducerError> {
        let tf_series = series.get(tf)?;
        let bar = tf_series.bars.get(index).ok_or(ProducerError::Book {
            rule: "bar close outside its series",
        })?;
        let needed = self.policy.held_break_closes;
        let close = (tf, index, tf_series.follows_gap(index));
        for zone in self.zones.iter_mut().filter(|zone| {
            zone.producer == LevelProducer::SwingPivot
                && !zone.dissolved
                && is_same_tier(tf, zone.rep_tf)
        }) {
            zone.update_on_bar_close(at, close, bar, needed)?;
        }
        Ok(())
    }

    fn apply_arrival(
        &mut self,
        series: &SeriesSet<'_>,
        at: Ts,
        observation: Observation,
    ) -> Result<(), ProducerError> {
        let index = match self.resolve_zone(series, at, &observation)? {
            Some(index) => index,
            None => self.create_zone(at, &observation)?,
        };
        if self.member_zone.insert(observation.key, index).is_some() {
            return Err(ProducerError::Book {
                rule: "one member key arrived twice",
            });
        }
        let (symbol, policy) = (self.symbol, self.policy);
        let zone = self.zones.get_mut(index).ok_or(ProducerError::Book {
            rule: "member assigned to a missing zone",
        })?;
        zone.formed_at = zone.formed_at.min(observation.key.formed_at);
        zone.members.push(ZoneMember {
            observation,
            reaction: None,
        });
        zone.update_geometry(at, series, policy)?;
        zone.record_pivot_lineage(at, symbol, series, policy.held_break_closes)?;
        zone.changed = true;
        Ok(())
    }

    /// The live zone of the observation's producer it joins, if any (module rule).
    fn resolve_zone(
        &self,
        series: &SeriesSet<'_>,
        at: Ts,
        observation: &Observation,
    ) -> Result<Option<usize>, ProducerError> {
        let producer = producer_of(observation.key.source);
        let mut best: Option<(i64, usize)> = None;
        for (index, zone) in self.zones.iter().enumerate() {
            if zone.producer != producer
                || zone.dissolved
                || !is_same_tier(observation.key.tf, zone.rep_tf)
            {
                continue;
            }
            let ruler_tf = observation.key.tf.min(zone.rep_tf);
            let ruler = if ruler_tf == observation.key.tf {
                observation.atr
            } else {
                series
                    .get(ruler_tf)?
                    .scale_at(at)
                    .ok_or(ProducerError::AtrUnavailable { tf: ruler_tf, at })?
            };
            let Some(distance) = zone.evaluate_join(observation.anchor, ruler, self.policy) else {
                continue;
            };
            if best.is_none_or(|(nearest, _)| distance < nearest) {
                best = Some((distance, index));
            }
        }
        Ok(best.map(|(_, index)| index))
    }

    fn create_zone(&mut self, at: Ts, founder: &Observation) -> Result<usize, ProducerError> {
        let level_id = compute_level_id(self.symbol, founder.key)?;
        let index = self.zones.len();
        if Arc::make_mut(&mut self.ids)
            .insert(level_id, index)
            .is_some()
        {
            return Err(ProducerError::LevelIdCollision { level_id });
        }
        let zone = ZoneState::create(level_id, founder, at);
        Arc::make_mut(&mut self.lineages).push(ZoneLineage {
            level_id,
            producer: zone.producer,
            revisions: Vec::new(),
        });
        self.zones.push(zone);
        Ok(index)
    }

    fn apply_retirement(
        &mut self,
        series: &SeriesSet<'_>,
        at: Ts,
        key: MemberKey,
    ) -> Result<(), ProducerError> {
        let index = self.member_zone.remove(&key).ok_or(ProducerError::Book {
            rule: "retirement of a member that never arrived",
        })?;
        let policy = self.policy;
        let zone = self.zones.get_mut(index).ok_or(ProducerError::Book {
            rule: "member assigned to a missing zone",
        })?;
        zone.members.retain(|member| member.observation.key != key);
        if zone.members.is_empty() {
            zone.dissolved = true;
        } else {
            zone.update_geometry(at, series, policy)?;
        }
        zone.changed = true;
        Ok(())
    }

    /// Facts at `decision_at` after every batch through it: the zone lineages so far (shared, not
    /// copied), the live members ordered by anchor and the map-TF ATRs in force (`atrs`, read by
    /// the caller from its series at `decision_at`).
    pub fn build_pit_facts(&self, decision_at: Ts, unscaled: u32, atrs: MapTfAtrs) -> PitFacts {
        let symbol = self.symbol;
        let mut members: Vec<MapMember> = self
            .zones
            .iter()
            .filter(|zone| !zone.dissolved)
            .flat_map(|zone| {
                zone.members
                    .iter()
                    .map(move |member| member.observation.to_member(zone.level_id, symbol))
            })
            .collect();
        members.sort_by_key(|member| {
            (
                member.anchor,
                tf_rank(member.tf),
                member.source,
                member.formed_at,
                member.kind,
            )
        });
        PitFacts {
            symbol,
            decision_at,
            zones: Arc::clone(&self.lineages),
            zone_index: Arc::clone(&self.ids),
            members,
            unscaled,
            atrs,
        }
    }

    /// Current sizes.
    pub fn measure(&self) -> BookCounts {
        let live = self.zones.iter().filter(|zone| !zone.dissolved);
        let revisions = self.lineages.iter().map(|lineage| lineage.revisions.len());
        BookCounts {
            zones: self.zones.len(),
            live_zones: live.clone().count(),
            revisions: revisions.sum(),
            live_members: live.map(|zone| zone.members.len()).sum(),
        }
    }

    /// Current-cut readers need only the final revision. Immutable snapshots already handed to
    /// other readers stay intact through COW; original seed/Tape remains the historical source.
    pub(crate) fn retain_current_revisions(&mut self) {
        let lineages = Arc::make_mut(&mut self.lineages);
        for lineage in lineages {
            if lineage.revisions.len() > 1
                && let Some(last) = lineage.revisions.pop()
            {
                // Release both the prefix's nested allocations and the old Vec capacity.
                lineage.revisions = vec![last];
            }
        }
    }
}
