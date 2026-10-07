use super::*;
use crypto_domain::capability::CapabilityState as S;
use std::collections::BTreeSet;

pub(super) fn valid_times(source: Ts, transaction: Ts, receipt: Ts) -> bool {
    transaction.0 >= 0 && transaction <= source && source <= receipt
}
pub(super) fn valid_levels(levels: &[(Px, Qty)], snapshot: bool) -> bool {
    let mut seen = BTreeSet::new();
    levels
        .iter()
        .all(|(p, q)| p.0 > 0 && if snapshot { q.0 > 0 } else { q.0 >= 0 } && seen.insert(*p))
}

impl OrderBook {
    pub fn apply_snapshot(&mut self, epoch: u64, snapshot: DepthSnapshot) -> S {
        if epoch != self.epoch {
            return self.state;
        }
        // Only an outstanding resynchronization can replace a synchronized source.
        if !self.needs_snapshot {
            return self.state;
        }
        let n = self.policy.publish_levels;
        if snapshot.last_update_id == 0
            || !valid_times(
                snapshot.source_time,
                snapshot.transaction_time,
                snapshot.received_at,
            )
            || snapshot.bids.len() < n
            || snapshot.asks.len() < n
            || snapshot.bids.len() > self.policy.max_levels_per_side
            || snapshot.asks.len() > self.policy.max_levels_per_side
            || !valid_levels(&snapshot.bids, true)
            || !valid_levels(&snapshot.asks, true)
            || snapshot.bids.iter().map(|(p, _)| p).max()
                >= snapshot.asks.iter().map(|(p, _)| p).min()
        {
            self.invalidate(S::Degraded);
            return self.state;
        }
        self.revision = Some(Revision {
            bid_floor: snapshot
                .bids
                .iter()
                .map(|(p, _)| *p)
                .min()
                .unwrap_or_default(),
            ask_ceiling: snapshot
                .asks
                .iter()
                .map(|(p, _)| *p)
                .max()
                .unwrap_or_default(),
            bids: snapshot.bids.into_iter().collect(),
            asks: snapshot.asks.into_iter().collect(),
            update_id: snapshot.last_update_id,
            source_time: snapshot.source_time,
            transaction_time: snapshot.transaction_time,
            received_at: snapshot.received_at,
            last: None,
        });
        self.needs_snapshot = false;
        self.state = S::Recovering;
        while let Some(update) = self.pending.pop_front() {
            self.buffered_levels = self.buffered_levels.saturating_sub(update.levels());
            self.apply_to_revision(update);
            if self.needs_snapshot {
                break;
            }
        }
        self.state
    }

    pub fn apply_diff(&mut self, epoch: u64, update: DepthUpdate) -> S {
        if epoch != self.epoch {
            return self.state;
        }
        if update.final_update_id == 0
            || update.first_update_id > update.final_update_id
            || update.prev_final_update_id >= update.final_update_id
            || !valid_times(
                update.source_time,
                update.transaction_time,
                update.received_at,
            )
            || update.levels() > self.policy.max_buffered_levels
            || !valid_levels(&update.bids, false)
            || !valid_levels(&update.asks, false)
        {
            self.invalidate(S::Degraded);
            return self.state;
        }
        if self.revision.is_some() {
            self.apply_to_revision(update);
        } else {
            if let Some(old) = self
                .pending
                .iter()
                .find(|old| old.final_update_id == update.final_update_id)
            {
                if !old.same_source(&update) {
                    self.invalidate(S::Conflicted);
                }
                return self.state;
            }
            if self.pending.len() >= self.policy.max_buffered_diffs
                || self.buffered_levels.saturating_add(update.levels())
                    > self.policy.max_buffered_levels
            {
                self.invalidate(S::Degraded);
                return self.state;
            }
            self.buffered_levels += update.levels();
            self.pending.push_back(update);
        }
        self.state
    }

    fn apply_to_revision(&mut self, update: DepthUpdate) {
        let Some(r) = self.revision.as_mut() else {
            return;
        };
        if update.final_update_id < r.update_id {
            return;
        }
        if let Some(last) = &r.last {
            if update.final_update_id == r.update_id {
                if !last.same_source(&update) {
                    self.invalidate(S::Conflicted);
                }
                return;
            }
            if update.prev_final_update_id != r.update_id {
                self.invalidate(S::Gapped);
                return;
            }
            if update.source_time < last.source_time
                || update.transaction_time < last.transaction_time
            {
                self.invalidate(S::OutOfOrder);
                return;
            }
        } else if update.first_update_id > r.update_id {
            self.invalidate(S::Gapped);
            return;
        }
        if !apply_side(
            &mut r.bids,
            &update.bids,
            r.bid_floor,
            true,
            self.policy.max_levels_per_side,
        ) || !apply_side(
            &mut r.asks,
            &update.asks,
            r.ask_ceiling,
            false,
            self.policy.max_levels_per_side,
        ) || r.bids.len() < self.policy.publish_levels
            || r.asks.len() < self.policy.publish_levels
            || r.bids
                .last_key_value()
                .zip(r.asks.first_key_value())
                .is_none_or(|((b, _), (a, _))| b >= a)
        {
            self.invalidate(S::Degraded);
            return;
        }
        r.update_id = update.final_update_id;
        r.source_time = r.source_time.max(update.source_time);
        r.transaction_time = r.transaction_time.max(update.transaction_time);
        r.received_at = r.received_at.max(update.received_at);
        r.last = Some(update);
        self.state = S::Ready;
    }
}

fn apply_side(
    side: &mut BTreeMap<Px, Qty>,
    changes: &[(Px, Qty)],
    boundary: Px,
    bid: bool,
    cap: usize,
) -> bool {
    for (price, qty) in changes {
        // Outside the snapshot interval, untouched prices are unknown. They cannot fill top-N.
        if (bid && *price < boundary) || (!bid && *price > boundary) {
            continue;
        }
        if qty.0 == 0 {
            side.remove(price);
        } else {
            if !side.contains_key(price) && side.len() >= cap {
                return false;
            }
            side.insert(*price, *qty);
        }
    }
    true
}
