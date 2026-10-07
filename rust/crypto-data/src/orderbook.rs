//! Bounded public depth reconstruction. No IO, prices/quantities remain exact e8 integers.
//! Snapshot overlap and subsequent `pu` chaining follow Binance USDⓈ-M's local-book contract.
//! Only prices inside both snapshot coverage boundaries can attest a coherent top-N book.
pub mod snapshot;
mod state;
pub use snapshot::{OrderBookSnapshot, OrderBookSnapshotError};

use crypto_domain::capability::CapabilityState;
use crypto_domain::num::{Px, Qty, Ts};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, VecDeque};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BookPolicy {
    pub max_levels_per_side: usize,
    pub max_buffered_diffs: usize,
    pub max_buffered_levels: usize,
    pub publish_levels: usize,
}

impl BookPolicy {
    /// Unverified initial RAM bounds: 4096 levels/side and at most 4096 buffered changed levels.
    /// top-20 is ARCH §3 R7; snapshot fetch uses the venue's maximum 1000 levels per side.
    pub const INITIAL: Self = Self {
        max_levels_per_side: 4096,
        max_buffered_diffs: 128,
        max_buffered_levels: 4096,
        publish_levels: 20,
    };
}

#[derive(Debug, thiserror::Error)]
#[error("orderbook policy requires nonzero bounds and publish_levels <= max_levels_per_side")]
pub struct BookError;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DepthSnapshot {
    pub last_update_id: u64,
    pub source_time: Ts,
    pub transaction_time: Ts,
    pub received_at: Ts,
    pub bids: Vec<(Px, Qty)>,
    pub asks: Vec<(Px, Qty)>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DepthUpdate {
    pub first_update_id: u64,
    pub final_update_id: u64,
    pub prev_final_update_id: u64,
    pub source_time: Ts,
    pub transaction_time: Ts,
    pub received_at: Ts,
    pub bids: Vec<(Px, Qty)>,
    pub asks: Vec<(Px, Qty)>,
}

impl DepthUpdate {
    fn same_source(&self, other: &Self) -> bool {
        self.first_update_id == other.first_update_id
            && self.final_update_id == other.final_update_id
            && self.prev_final_update_id == other.prev_final_update_id
            && self.source_time == other.source_time
            && self.transaction_time == other.transaction_time
            && self.bids == other.bids
            && self.asks == other.asks
    }
    fn levels(&self) -> usize {
        self.bids.len().saturating_add(self.asks.len())
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CoherentBook {
    pub epoch: u64,
    pub update_id: u64,
    pub source_time: Ts,
    pub transaction_time: Ts,
    pub received_at: Ts,
    pub bids: Vec<(Px, Qty)>,
    pub asks: Vec<(Px, Qty)>,
}

#[derive(Debug, Clone)]
struct Revision {
    bids: BTreeMap<Px, Qty>,
    asks: BTreeMap<Px, Qty>,
    bid_floor: Px,
    ask_ceiling: Px,
    update_id: u64,
    source_time: Ts,
    transaction_time: Ts,
    received_at: Ts,
    last: Option<DepthUpdate>,
}

#[derive(Debug, Clone)]
pub struct OrderBook {
    policy: BookPolicy,
    epoch: u64,
    state: CapabilityState,
    needs_snapshot: bool,
    revision: Option<Revision>,
    pending: VecDeque<DepthUpdate>,
    buffered_levels: usize,
    invalidation_generation: u64,
}

impl OrderBook {
    pub fn new(policy: BookPolicy) -> Result<Self, BookError> {
        if policy.publish_levels == 0
            || policy.max_buffered_diffs == 0
            || policy.max_buffered_levels == 0
            || policy.publish_levels > policy.max_levels_per_side
        {
            return Err(BookError);
        }
        Ok(Self::with_policy(policy))
    }
    pub fn initial() -> Self {
        Self::with_policy(BookPolicy::INITIAL)
    }
    fn with_policy(policy: BookPolicy) -> Self {
        Self {
            policy,
            epoch: 0,
            state: CapabilityState::Missing,
            needs_snapshot: true,
            revision: None,
            pending: VecDeque::new(),
            buffered_levels: 0,
            invalidation_generation: 0,
        }
    }
    /// Obsolete connection epochs cannot reset a newer source.
    pub fn begin_epoch(&mut self, epoch: u64) -> bool {
        if epoch <= self.epoch {
            return false;
        }
        self.epoch = epoch;
        self.invalidate(CapabilityState::Recovering);
        true
    }
    pub fn state(&self) -> CapabilityState {
        self.state
    }
    pub fn needs_snapshot(&self) -> bool {
        self.needs_snapshot
    }
    pub fn epoch(&self) -> u64 {
        self.epoch
    }
    pub fn invalidation_generation(&self) -> u64 {
        self.invalidation_generation
    }
    pub fn invalidate(&mut self, state: CapabilityState) {
        self.invalidation_generation = self.invalidation_generation.saturating_add(1);
        self.state = if state == CapabilityState::Ready {
            CapabilityState::Degraded
        } else {
            state
        };
        self.needs_snapshot = true;
        self.revision = None;
        self.pending.clear();
        self.buffered_levels = 0;
    }
    pub fn top(&self) -> Option<CoherentBook> {
        if self.state != CapabilityState::Ready {
            return None;
        }
        let r = self.revision.as_ref()?;
        Some(CoherentBook {
            epoch: self.epoch,
            update_id: r.update_id,
            source_time: r.source_time,
            transaction_time: r.transaction_time,
            received_at: r.received_at,
            bids: r
                .bids
                .iter()
                .rev()
                .take(self.policy.publish_levels)
                .map(|(p, q)| (*p, *q))
                .collect(),
            asks: r
                .asks
                .iter()
                .take(self.policy.publish_levels)
                .map(|(p, q)| (*p, *q))
                .collect(),
        })
    }
}
