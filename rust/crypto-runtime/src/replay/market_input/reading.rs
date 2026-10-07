use super::{MarketEvent, MarketFact, MarketInputPolicy, MarketInputState};
use crypto_domain::capability::{Capability, CapabilityState as S};
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::{Px, Ts};
use crypto_shadow::arms::{AggTrade, BookSnapshot};
use serde::Serialize;

/// One PIT reading shared by quote, route, scenario mask and cost inputs.
pub struct MarketReading<'a> {
    pub book: Option<&'a BookSnapshot>,
    pub book_state: S,
    pub trade_state: S,
    pub spread_p95: Option<Px>,
}

#[derive(Debug, Clone, Serialize)]
pub struct MarketEvidence {
    pub schema: &'static str,
    pub model: &'static str,
    pub book: Option<MarketEvent>,
    pub trades: Vec<MarketEvent>,
    pub states: Vec<(Capability, S)>,
    pub spread_p95: Option<Px>,
    pub consumed_through: Option<Ts>,
    pub cursors: Vec<(Capability, Option<u64>, Ts)>,
    pub spreads: Vec<(Ts, Px)>,
}
impl MarketEvidence {
    pub fn digest(&self) -> Result<Digest32, crypto_domain::error::ContractError> {
        canonical_digest(self.schema, self)
    }
}
pub struct TradeWindow {
    pub prints: Option<Vec<AggTrade>>,
    pub evidence: MarketEvidence,
}
impl MarketInputState {
    pub fn read(&self, at: Ts, policy: &MarketInputPolicy) -> MarketReading<'_> {
        let state = |cap, age: i64| {
            self.cursors.get(&cap).map_or(S::Missing, |c| {
                if c.receipt > at {
                    S::Missing
                } else if c.state == S::Ready && at.0.saturating_sub(c.economic_at.0) > age {
                    S::Stale
                } else {
                    c.state
                }
            })
        };
        let mut book_state = self
            .cursors
            .iter()
            .filter(|(cap, _)| matches!(cap, Capability::BookTicker | Capability::OrderbookL2))
            .max_by_key(|(_, cursor)| cursor.receipt)
            .map_or(S::Missing, |(cap, _)| {
                state(
                    *cap,
                    if *cap == Capability::BookTicker {
                        policy.top_max_age.0
                    } else {
                        policy.book_max_age.0
                    },
                )
            });
        let book = self.book.as_ref().and_then(|event| {
            let age = if event.fact.capability() == Capability::BookTicker {
                policy.top_max_age
            } else {
                policy.book_max_age
            };
            book_state = state(event.fact.capability(), age.0);
            match &event.fact {
                MarketFact::Book(b) if book_state == S::Ready && b.received_at <= at => {
                    Some(&b.book)
                }
                _ => None,
            }
        });
        let mut spreads: Vec<_> = self
            .spreads
            .iter()
            .filter(|(t, _)| *t <= at && at.0.saturating_sub(t.0) <= policy.window.0)
            .map(|(_, p)| *p)
            .collect();
        spreads.sort_unstable();
        // Nearest-rank p95 of actual accepted revisions. Never label a lone quote p95.
        let spread_p95 = if book.is_some() && spreads.len() >= policy.min_spreads.max(2) {
            spreads.get((spreads.len() * 95).div_ceil(100) - 1).copied()
        } else {
            None
        };
        MarketReading {
            book,
            book_state,
            trade_state: state(Capability::Trade, policy.trade_max_age.0),
            spread_p95,
        }
    }

    pub fn evidence(&self, at: Ts, policy: &MarketInputPolicy) -> MarketEvidence {
        let reading = self.read(at, policy);
        MarketEvidence {
            schema: "crypto.v3.OrderMarketInputs.v1",
            model: crate::replay::kernel_run::KERNEL_ENGINE_VERSION,
            // Only the book the quote actually consumed (READY at `at`); states carry the rest.
            book: self
                .book
                .clone()
                .filter(|e| reading.book.is_some() && e.fact.received_at() <= at),
            trades: Vec::new(),
            states: self.states(),
            spread_p95: reading.spread_p95,
            consumed_through: self.consumed_through,
            cursors: self
                .cursors
                .iter()
                .map(|(cap, c)| (*cap, c.id, c.source_at))
                .collect(),
            spreads: self
                .spreads
                .iter()
                .copied()
                .filter(|(t, _)| *t <= at)
                .collect(),
        }
    }

    /// No liquidity from before this resting generation, beyond this closed minute, or
    /// arriving after the barrier. Empty READY prints are distinct from unavailable prints.
    pub fn read_window(
        &self,
        open: Ts,
        close: Ts,
        resting: Ts,
        at: Ts,
        policy: &MarketInputPolicy,
    ) -> TradeWindow {
        let reading = self.read(at, policy);
        let mut evidence = self.evidence(at, policy);
        let ready = reading.book.is_some()
            && reading.trade_state == S::Ready
            && at.0.saturating_sub(open.0) <= policy.window.0;
        let prints = ready.then(|| {
            self.trades
                .iter()
                .filter_map(|event| {
                    let MarketFact::Trade(t) = &event.fact else {
                        return None;
                    };
                    if t.trade_time < open
                        || t.trade_time <= resting
                        || t.received_at <= resting
                        || t.trade_time >= close
                        || t.received_at > at
                    {
                        return None;
                    }
                    evidence.trades.push(event.clone());
                    Some(AggTrade {
                        agg_id: t.agg_trade_id,
                        px: t.price,
                        qty: t.qty,
                        buyer_is_maker: t.buyer_is_maker,
                        event_time: t.trade_time,
                    })
                })
                .collect()
        });
        TradeWindow { prints, evidence }
    }
}
