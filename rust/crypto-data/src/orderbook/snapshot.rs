//! Exact retained reconstruction state. Artifact authentication owns historical permission.
use super::state::{valid_levels, valid_times};
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use std::collections::BTreeSet;

#[derive(Debug, thiserror::Error)]
#[error("invalid or over-budget orderbook snapshot: {0}")]
pub struct OrderBookSnapshotError(&'static str);
type Result<T> = std::result::Result<T, OrderBookSnapshotError>;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BookPolicySnapshot {
    pub max_levels_per_side: usize,
    pub max_buffered_diffs: usize,
    pub max_buffered_levels: usize,
    pub publish_levels: usize,
}
impl From<BookPolicy> for BookPolicySnapshot {
    fn from(x: BookPolicy) -> Self {
        Self {
            max_levels_per_side: x.max_levels_per_side,
            max_buffered_diffs: x.max_buffered_diffs,
            max_buffered_levels: x.max_buffered_levels,
            publish_levels: x.publish_levels,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BookRevisionSnapshot {
    pub bids: Vec<(Px, Qty)>,
    pub asks: Vec<(Px, Qty)>,
    pub bid_floor: Px,
    pub ask_ceiling: Px,
    pub update_id: u64,
    pub source_time: Ts,
    pub transaction_time: Ts,
    pub received_at: Ts,
    pub last: Option<DepthUpdate>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OrderBookSnapshot {
    pub schema: String,
    pub policy: BookPolicySnapshot,
    pub epoch: u64,
    pub state: CapabilityState,
    pub needs_snapshot: bool,
    pub revision: Option<BookRevisionSnapshot>,
    pub pending: Vec<DepthUpdate>,
    pub buffered_levels: usize,
    pub invalidation_generation: u64,
}

fn add(count: &mut usize, n: usize) -> Result<()> {
    *count = count
        .checked_add(n)
        .ok_or(OrderBookSnapshotError("entry arithmetic"))?;
    Ok(())
}
fn diff_valid(x: &DepthUpdate, cutoff: Ts, policy: BookPolicy) -> bool {
    x.final_update_id != 0
        && x.first_update_id <= x.final_update_id
        && x.prev_final_update_id < x.final_update_id
        && valid_times(x.source_time, x.transaction_time, x.received_at)
        && x.received_at <= cutoff
        && x.bids
            .len()
            .checked_add(x.asks.len())
            .is_some_and(|n| n <= policy.max_buffered_levels)
        && valid_levels(&x.bids, false)
        && valid_levels(&x.asks, false)
}
fn ordered(levels: &[(Px, Qty)]) -> bool {
    levels.windows(2).all(|x| x[0].0 < x[1].0)
}

impl OrderBookSnapshot {
    pub fn budget_usage(&self) -> Result<SnapshotLimits> {
        let mut count = 1;
        add(&mut count, self.pending.len())?;
        for diff in &self.pending {
            add(&mut count, diff.bids.len())?;
            add(&mut count, diff.asks.len())?;
        }
        if let Some(r) = &self.revision {
            add(&mut count, 1)?;
            add(&mut count, r.bids.len())?;
            add(&mut count, r.asks.len())?;
            if let Some(diff) = &r.last {
                add(&mut count, 1)?;
                add(&mut count, diff.bids.len())?;
                add(&mut count, diff.asks.len())?;
            }
        }
        Ok(SnapshotLimits {
            max_entries: count,
            max_string_bytes: self.schema.len(),
        })
    }
}

impl OrderBook {
    pub fn capture_snapshot(&self) -> OrderBookSnapshot {
        OrderBookSnapshot {
            schema: "crypto.v3.OrderBook.v1".into(),
            policy: self.policy.into(),
            epoch: self.epoch,
            state: self.state,
            needs_snapshot: self.needs_snapshot,
            buffered_levels: self.buffered_levels,
            invalidation_generation: self.invalidation_generation,
            pending: self.pending.iter().cloned().collect(),
            revision: self.revision.as_ref().map(|r| BookRevisionSnapshot {
                bids: r.bids.iter().map(|(p, q)| (*p, *q)).collect(),
                asks: r.asks.iter().map(|(p, q)| (*p, *q)).collect(),
                bid_floor: r.bid_floor,
                ask_ceiling: r.ask_ceiling,
                update_id: r.update_id,
                source_time: r.source_time,
                transaction_time: r.transaction_time,
                received_at: r.received_at,
                last: r.last.clone(),
            }),
        }
    }

    pub fn restore_snapshot_checked(
        dto: OrderBookSnapshot,
        cutoff: Ts,
        expected: BookPolicy,
        limits: SnapshotLimits,
    ) -> Result<Self> {
        Self::new(expected).map_err(|_| OrderBookSnapshotError("policy"))?;
        let usage = dto.budget_usage()?;
        if usage.max_entries > limits.max_entries
            || usage.max_string_bytes > limits.max_string_bytes
        {
            return Err(OrderBookSnapshotError("allocation budget"));
        }
        if dto.schema != "crypto.v3.OrderBook.v1"
            || dto.policy != expected.into()
            || (dto.epoch > 0 && dto.invalidation_generation == 0)
            || dto.schema.len() > limits.max_string_bytes
        {
            return Err(OrderBookSnapshotError("schema/policy/strings"));
        }
        let mut count = 1;
        add(&mut count, dto.pending.len())?;
        let mut buffered = 0;
        let mut finals = BTreeSet::new();
        for x in &dto.pending {
            add(&mut buffered, x.bids.len())?;
            add(&mut buffered, x.asks.len())?;
            if !diff_valid(x, cutoff, expected) || !finals.insert(x.final_update_id) {
                return Err(OrderBookSnapshotError("pending diff"));
            }
        }
        add(&mut count, buffered)?;
        if buffered != dto.buffered_levels
            || buffered > expected.max_buffered_levels
            || dto.pending.len() > expected.max_buffered_diffs
        {
            return Err(OrderBookSnapshotError("buffer count"));
        }
        if dto.needs_snapshot != dto.revision.is_none() {
            return Err(OrderBookSnapshotError("snapshot latch"));
        }
        let revision = if let Some(r) = dto.revision {
            add(&mut count, 1)?;
            add(&mut count, r.bids.len())?;
            add(&mut count, r.asks.len())?;
            if !dto.pending.is_empty()
                || r.update_id == 0
                || !valid_times(r.source_time, r.transaction_time, r.received_at)
                || r.received_at > cutoff
                || r.bids.len() < expected.publish_levels
                || r.asks.len() < expected.publish_levels
                || r.bids.len() > expected.max_levels_per_side
                || r.asks.len() > expected.max_levels_per_side
                || !valid_levels(&r.bids, true)
                || !valid_levels(&r.asks, true)
                || !ordered(&r.bids)
                || !ordered(&r.asks)
                || r.bid_floor.0 <= 0
                || r.ask_ceiling.0 <= 0
                || r.bids.first().is_none_or(|(p, _)| *p < r.bid_floor)
                || r.asks.last().is_none_or(|(p, _)| *p > r.ask_ceiling)
                || r.bids
                    .last()
                    .zip(r.asks.first())
                    .is_none_or(|((b, _), (a, _))| b >= a)
            {
                return Err(OrderBookSnapshotError("revision geometry/coverage/PIT"));
            }
            if let Some(last) = &r.last {
                add(&mut count, 1)?;
                add(&mut count, last.bids.len())?;
                add(&mut count, last.asks.len())?;
                if dto.state != CapabilityState::Ready
                    || !diff_valid(last, cutoff, expected)
                    || last.final_update_id != r.update_id
                    || last.source_time > r.source_time
                    || last.transaction_time > r.transaction_time
                    || last.received_at > r.received_at
                {
                    return Err(OrderBookSnapshotError("last diff continuity"));
                }
                for (levels, changes, boundary, bid) in [
                    (&r.bids, &last.bids, r.bid_floor, true),
                    (&r.asks, &last.asks, r.ask_ceiling, false),
                ] {
                    for (price, qty) in changes {
                        if bid && *price < boundary || !bid && *price > boundary {
                            continue;
                        }
                        let current = levels
                            .binary_search_by_key(price, |(p, _)| *p)
                            .ok()
                            .map(|i| levels[i].1);
                        if (*qty == Qty(0) && current.is_some())
                            || (*qty != Qty(0) && current != Some(*qty))
                        {
                            return Err(OrderBookSnapshotError("last diff geometry"));
                        }
                    }
                }
            } else if dto.state != CapabilityState::Recovering
                || r.bids.first().map(|(p, _)| *p) != Some(r.bid_floor)
                || r.asks.last().map(|(p, _)| *p) != Some(r.ask_ceiling)
            {
                return Err(OrderBookSnapshotError("unbridged snapshot"));
            }
            Some(Revision {
                bids: r.bids.into_iter().collect(),
                asks: r.asks.into_iter().collect(),
                bid_floor: r.bid_floor,
                ask_ceiling: r.ask_ceiling,
                update_id: r.update_id,
                source_time: r.source_time,
                transaction_time: r.transaction_time,
                received_at: r.received_at,
                last: r.last,
            })
        } else {
            if dto.state == CapabilityState::Ready
                || (dto.invalidation_generation == 0 && dto.state != CapabilityState::Missing)
            {
                return Err(OrderBookSnapshotError("invalidated state"));
            }
            None
        };
        if count > limits.max_entries {
            return Err(OrderBookSnapshotError("entries"));
        }
        Ok(Self {
            policy: expected,
            epoch: dto.epoch,
            state: dto.state,
            needs_snapshot: dto.needs_snapshot,
            revision,
            pending: dto.pending.into(),
            buffered_levels: dto.buffered_levels,
            invalidation_generation: dto.invalidation_generation,
        })
    }
}
