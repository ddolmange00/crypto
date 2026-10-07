//! Consumed triggers and armed SCOUTs (PB-CORE 소비 키 · T06 · T18; SC-CORE 재진입과 TTL "SCOUT
//! 무장은 (card_id, episode_id)당 1회"). Checkpointed with the book; append-only in meaning — an
//! entry is never removed, so a consumed trigger cannot come back (T18).
use std::collections::BTreeSet;

use serde::{Deserialize, Serialize};

use crypto_domain::ids::{CardId, Digest32, EpisodeId};
use crypto_domain::num::Ts;

use super::TriggerHit;

mod snapshot;
pub use snapshot::TriggerLedgerSnapshot;

/// `(card_id, episode_id)` of an armed SCOUT.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ScoutKey {
    pub card_id: CardId,
    pub episode_id: EpisodeId,
}

/// Outcome of consuming a trigger.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Consumption {
    Recorded,
    /// The same `consume_key` was consumed before: a no-op (T06 · T18).
    AlreadyConsumed,
    /// The trigger's time box ended at or before `decision_at`: not consumable.
    Expired,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TriggerLedger {
    consumed: BTreeSet<Digest32>,
    scouts: BTreeSet<ScoutKey>,
    #[serde(default)]
    conditions: BTreeSet<Digest32>,
}

impl TriggerLedger {
    pub fn is_condition_consumed(&self, key: &Digest32) -> bool {
        self.conditions.contains(key)
    }

    /// Append only: reset epochs produce new keys; old consumption is never erased.
    pub fn record_condition_consumption(&mut self, key: Digest32) -> bool {
        self.conditions.insert(key)
    }

    pub fn is_consumed(&self, consume_key: &Digest32) -> bool {
        self.consumed.contains(consume_key)
    }

    pub fn is_scout_armed(&self, key: ScoutKey) -> bool {
        self.scouts.contains(&key)
    }

    /// Consumes `hit` once: expired → [`Consumption::Expired`] (nothing recorded), seen before →
    /// [`Consumption::AlreadyConsumed`].
    pub fn record_consumption(&mut self, hit: &TriggerHit, decision_at: Ts) -> Consumption {
        if hit.valid_until.is_some_and(|end| decision_at >= end) {
            return Consumption::Expired;
        }
        if self.consumed.insert(hit.event.consume_key) {
            Consumption::Recorded
        } else {
            Consumption::AlreadyConsumed
        }
    }

    /// Arms the episode's SCOUT; `false` when it was armed before.
    pub fn record_scout_armed(&mut self, key: ScoutKey) -> bool {
        self.scouts.insert(key)
    }
}
