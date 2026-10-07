use super::{BookSource, MarketEvent, MarketFact, MarketInputPolicy};
use crypto_domain::capability::{Capability, CapabilityState as S};
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Px, Ts};
use std::collections::{BTreeMap, VecDeque};

mod snapshot;
pub use snapshot::{MarketCursorSnapshot, MarketInputSnapshot, MarketSnapshotError};

#[derive(Debug, Clone)]
pub(super) struct Cursor {
    pub state: S,
    pub id: Option<u64>,
    pub source_at: Ts,
    pub economic_at: Ts,
    pub receipt: Ts,
    seen: BTreeMap<u64, (Digest32, Ts)>,
}
impl Default for Cursor {
    fn default() -> Self {
        Self {
            state: S::Missing,
            id: None,
            source_at: Ts(0),
            economic_at: Ts(0),
            receipt: Ts(0),
            seen: BTreeMap::new(),
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct MarketInputState {
    pub(super) cursors: BTreeMap<Capability, Cursor>,
    pub(super) book: Option<MarketEvent>,
    pub(super) trades: VecDeque<MarketEvent>,
    pub(super) trade_bytes: usize,
    pub(super) spreads: VecDeque<(Ts, Px)>,
    pub(super) consumed_through: Option<Ts>,
}

impl MarketInputState {
    pub fn selected_book_capability(&self) -> Option<Capability> {
        self.book.as_ref().map(|event| event.fact.capability())
    }

    /// Only three source cursors per symbol. Retention expires input memory, never ledger evidence.
    pub fn retain_at(&mut self, at: Ts, policy: &MarketInputPolicy) {
        let cutoff = Ts(at.0.saturating_sub(policy.window.0));
        while self
            .trades
            .front()
            .is_some_and(|e| e.fact.received_at() < cutoff)
        {
            if let Some(event) = self.trades.pop_front() {
                self.trade_bytes = self.trade_bytes.saturating_sub(event_bytes(&event));
            }
        }
        self.spreads.retain(|(t, _)| *t >= cutoff);
        for cursor in self.cursors.values_mut() {
            cursor.seen.retain(|_, (_, receipt)| *receipt >= cutoff);
        }
    }

    pub fn expire_at(&mut self, at: Ts, policy: &MarketInputPolicy) {
        for (cap, cursor) in &mut self.cursors {
            let max_age = match cap {
                Capability::Trade => policy.trade_max_age,
                Capability::BookTicker => policy.top_max_age,
                _ => policy.book_max_age,
            };
            if cursor.state == S::Ready && at.0.saturating_sub(cursor.economic_at.0) > max_age.0 {
                cursor.state = S::Stale;
            }
        }
    }

    pub fn states(&self) -> Vec<(Capability, S)> {
        self.cursors
            .iter()
            .map(|(cap, c)| (*cap, c.state))
            .collect()
    }

    pub fn apply_capability(&mut self, cap: Capability, state: S) {
        if matches!(
            cap,
            Capability::BookTicker | Capability::OrderbookL2 | Capability::Trade
        ) {
            let cursor = self.cursors.entry(cap).or_default();
            // A census assertion alone cannot supply a coherent book or print baseline.
            if state != S::Ready {
                cursor.state = state;
            }
        }
    }

    /// Invalid input becomes a recorded capability state, never a step error or a print.
    /// A duplicate cannot refresh freshness or recover a failed source.
    pub fn apply(&mut self, event: &MarketEvent, at: Ts, policy: &MarketInputPolicy) {
        let cap = event.fact.capability();
        let cursor = self.cursors.entry(cap).or_default();
        if !event.valid || !event.fact.validate_point_in_time(&event.envelope, at) {
            cursor.state = S::Degraded;
            return;
        }
        let Ok(digest) = event.fact.source_digest() else {
            cursor.state = S::Degraded;
            return;
        };
        if let Some((known, _)) = cursor.seen.get(&event.fact.id()) {
            if *known != digest {
                cursor.state = S::Conflicted;
            }
            return;
        }
        if cursor.id.is_some_and(|last| event.fact.id() <= last)
            || cursor.id.is_some()
                && (event.fact.source_time() < cursor.source_at
                    || event.fact.economic_time() < cursor.economic_at)
        {
            cursor.state = S::OutOfOrder;
            return;
        }
        if !is_bounded_valid(event, policy)
            || cursor.seen.len() >= policy.max_cursor_items
            || (cursor.seen.len() + 1).saturating_mul(MarketInputPolicy::CURSOR_ITEM_BYTES)
                > policy.max_cursor_bytes
        {
            cursor.state = S::Degraded;
            return;
        }
        let old_id = cursor.id;
        let old_state = cursor.state;
        cursor.id = Some(event.fact.id());
        cursor.source_at = event.fact.source_time();
        cursor.economic_at = event.fact.economic_time();
        cursor.receipt = event.fact.received_at();
        cursor
            .seen
            .insert(event.fact.id(), (digest, event.fact.received_at()));
        cursor.state = evaluate_state(event, old_id, old_state, event.fact.received_at(), policy);
        if cursor.state != S::Ready {
            return;
        }
        match &event.fact {
            MarketFact::Book(book) => {
                if self.spreads.len() == policy.max_spreads {
                    self.spreads.pop_front();
                }
                if policy.max_spreads > 0 {
                    self.spreads.push_back((
                        book.received_at,
                        Px(book.book.asks[0].px.0 - book.book.bids[0].px.0),
                    ));
                }
                self.book = Some(event.clone());
            }
            MarketFact::Trade(trade) => {
                if self
                    .consumed_through
                    .is_some_and(|end| trade.trade_time < end)
                {
                    cursor.state = S::OutOfOrder;
                } else if self.trades.len() >= policy.max_window_trades
                    || self.trade_bytes.saturating_add(event_bytes(event)) > policy.max_window_bytes
                {
                    cursor.state = S::Degraded;
                } else {
                    self.trade_bytes += event_bytes(event);
                    self.trades.push_back(event.clone());
                }
            }
        }
    }

    pub fn consume_through(&mut self, close: Ts) {
        self.consumed_through = Some(self.consumed_through.map_or(close, |old| old.max(close)));
        self.trades.retain(|event| match &event.fact {
            MarketFact::Trade(t) => t.trade_time >= close,
            _ => false,
        });
        self.trade_bytes = self.trades.iter().map(event_bytes).sum();
    }
}

fn event_bytes(event: &MarketEvent) -> usize {
    // Includes enum/envelope and VecDeque allocation allowance; no variable-size strings here.
    std::mem::size_of_val(event).saturating_mul(2)
}
fn is_bounded_valid(event: &MarketEvent, policy: &MarketInputPolicy) -> bool {
    match &event.fact {
        MarketFact::Book(b) => {
            b.book.bids.len() <= policy.max_levels_per_side
                && b.book.asks.len() <= policy.max_levels_per_side
                && (b.book.bids.len() + b.book.asks.len())
                    .saturating_mul(std::mem::size_of::<crypto_shadow::arms::BookLevel>())
                    .saturating_add(std::mem::size_of::<MarketEvent>())
                    <= policy.max_book_bytes
                && (b.source != BookSource::TopOnly
                    || b.book.bids.len() == 1 && b.book.asks.len() == 1)
                && b.book.is_coherent()
        }
        MarketFact::Trade(t) => t.price.0 > 0 && t.qty.0 > 0,
    }
}
fn evaluate_state(
    event: &MarketEvent,
    old_id: Option<u64>,
    old_state: S,
    at: Ts,
    policy: &MarketInputPolicy,
) -> S {
    let fact = &event.fact;
    if fact.sync() != S::Ready {
        return fact.sync();
    }
    let max_age = match fact {
        MarketFact::Book(b) if b.source == BookSource::TopOnly => policy.top_max_age,
        MarketFact::Book(_) => policy.book_max_age,
        MarketFact::Trade(_) => policy.trade_max_age,
    };
    if at.0.saturating_sub(fact.economic_time().0) > max_age.0 {
        return S::Stale;
    }
    let continuous = match fact {
        MarketFact::Book(b) => b.source == BookSource::TopOnly || b.previous_update_id == old_id,
        MarketFact::Trade(t) => old_id.and_then(|id| id.checked_add(1)) == Some(t.agg_trade_id),
    };
    if !fact.baseline() && old_id.is_some() && !continuous {
        return S::Gapped;
    }
    if !fact.baseline() && (old_id.is_none() || old_state != S::Ready) {
        return S::Recovering;
    }
    S::Ready
}
