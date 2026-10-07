//! Exact retained input and deduplication owners. Original Tape/artifact binding is external.
use super::*;
use crypto_domain::symbol::{Symbol, Venue};
use serde::{Deserialize, Serialize};

#[derive(Debug, thiserror::Error)]
#[error("market snapshot: {0}")]
pub struct MarketSnapshotError(&'static str);

fn require(ok: bool, rule: &'static str) -> Result<(), MarketSnapshotError> {
    if ok {
        Ok(())
    } else {
        Err(MarketSnapshotError(rule))
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarketCursorSnapshot {
    pub capability: Capability,
    pub state: S,
    pub id: Option<u64>,
    pub source_at: Ts,
    pub economic_at: Ts,
    pub receipt: Ts,
    pub seen: Vec<(u64, Digest32, Ts)>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarketInputSnapshot {
    pub schema: String,
    pub venue: Venue,
    pub symbol: Symbol,
    pub captured_at: Ts,
    pub policy: MarketInputPolicy,
    pub cursors: Vec<MarketCursorSnapshot>,
    pub book: Option<MarketEvent>,
    pub trades: Vec<MarketEvent>,
    pub trade_bytes: usize,
    pub spreads: Vec<(Ts, Px)>,
    pub consumed_through: Option<Ts>,
}

impl MarketInputState {
    pub fn capture_snapshot(
        &self,
        venue: Venue,
        symbol: Symbol,
        at: Ts,
        policy: MarketInputPolicy,
    ) -> MarketInputSnapshot {
        MarketInputSnapshot {
            schema: "crypto.v3.MarketInputSnapshot.v1".into(),
            venue,
            symbol,
            captured_at: at,
            policy,
            cursors: self
                .cursors
                .iter()
                .map(|(cap, c)| MarketCursorSnapshot {
                    capability: *cap,
                    state: c.state,
                    id: c.id,
                    source_at: c.source_at,
                    economic_at: c.economic_at,
                    receipt: c.receipt,
                    seen: c
                        .seen
                        .iter()
                        .map(|(id, (digest, receipt))| (*id, *digest, *receipt))
                        .collect(),
                })
                .collect(),
            book: self.book.clone(),
            trades: self.trades.iter().cloned().collect(),
            trade_bytes: self.trade_bytes,
            spreads: self.spreads.iter().copied().collect(),
            consumed_through: self.consumed_through,
        }
    }

    pub fn restore_snapshot_checked(
        s: MarketInputSnapshot,
        venue: Venue,
        symbol: Symbol,
        at: Ts,
        policy: &MarketInputPolicy,
        max_entries: usize,
    ) -> Result<Self, MarketSnapshotError> {
        require(
            s.schema == "crypto.v3.MarketInputSnapshot.v1"
                && s.venue == venue
                && s.symbol == symbol
                && s.captured_at == at
                && s.policy == *policy,
            "schema/source/cut/policy differs",
        )?;
        let count = [s.cursors.len(), s.trades.len(), s.spreads.len()]
            .into_iter()
            .chain(s.cursors.iter().map(|c| c.seen.len()))
            .try_fold(0usize, |n, k| n.checked_add(k));
        require(
            count.is_some_and(|n| n <= max_entries)
                && s.trades.len() <= policy.max_window_trades
                && s.spreads.len() <= policy.max_spreads
                && s.consumed_through.is_none_or(|t| t <= at),
            "allocation/consume bound",
        )?;
        require(
            s.cursors
                .windows(2)
                .all(|w| w[0].capability < w[1].capability),
            "duplicate/unordered cursors",
        )?;
        let mut cursors = BTreeMap::new();
        for c in s.cursors {
            validate_cursor(&c, at, policy)?;
            cursors.insert(
                c.capability,
                Cursor {
                    state: c.state,
                    id: c.id,
                    source_at: c.source_at,
                    economic_at: c.economic_at,
                    receipt: c.receipt,
                    seen: c
                        .seen
                        .into_iter()
                        .map(|(id, digest, receipt)| (id, (digest, receipt)))
                        .collect(),
                },
            );
        }
        let valid = |e: &MarketEvent| accepted_event(e, &cursors, venue, symbol, at, policy);
        require(
            s.book
                .as_ref()
                .is_none_or(|e| matches!(e.fact, MarketFact::Book(_)) && valid(e)),
            "invalid retained book",
        )?;
        require(
            s.trades.iter().all(|e| {
                matches!(e.fact, MarketFact::Trade(_))
                    && valid(e)
                    && s.consumed_through
                        .is_none_or(|t| e.fact.economic_time() >= t)
            }) && s.trades.windows(2).all(|w| {
                w[0].fact.id() < w[1].fact.id()
                    && w[0].fact.economic_time() <= w[1].fact.economic_time()
            }),
            "invalid/duplicate/consumed retained print",
        )?;
        let bytes = s
            .trades
            .iter()
            .try_fold(0usize, |n, e| n.checked_add(event_bytes(e)));
        require(
            bytes == Some(s.trade_bytes) && s.trade_bytes <= policy.max_window_bytes,
            "retained print byte accounting differs",
        )?;
        require(
            s.spreads.iter().all(|(t, p)| *t <= at && p.0 >= 0),
            "invalid spread observation",
        )?;
        Ok(Self {
            cursors,
            book: s.book,
            trades: s.trades.into(),
            trade_bytes: s.trade_bytes,
            spreads: s.spreads.into(),
            consumed_through: s.consumed_through,
        })
    }
}

fn validate_cursor(
    c: &MarketCursorSnapshot,
    at: Ts,
    policy: &MarketInputPolicy,
) -> Result<(), MarketSnapshotError> {
    require(
        matches!(
            c.capability,
            Capability::BookTicker | Capability::OrderbookL2 | Capability::Trade
        ) && c.seen.len() <= policy.max_cursor_items
            && c.seen
                .len()
                .checked_mul(MarketInputPolicy::CURSOR_ITEM_BYTES)
                .is_some_and(|n| n <= policy.max_cursor_bytes)
            && c.seen.windows(2).all(|w| w[0].0 < w[1].0),
        "cursor owner/budget/order differs",
    )?;
    match c.id {
        None => require(
            c.state != S::Ready
                && c.seen.is_empty()
                && c.source_at == Ts(0)
                && c.economic_at == Ts(0)
                && c.receipt == Ts(0),
            "empty cursor contains admission",
        )?,
        Some(id) => require(
            c.economic_at <= c.source_at
                && c.source_at <= c.receipt
                && c.receipt <= at
                && c.seen
                    .iter()
                    .all(|(seen, _, receipt)| *seen <= id && *receipt <= at),
            "cursor time/identity differs",
        )?,
    }
    Ok(())
}

fn accepted_event(
    e: &MarketEvent,
    cursors: &BTreeMap<Capability, Cursor>,
    venue: Venue,
    symbol: Symbol,
    at: Ts,
    policy: &MarketInputPolicy,
) -> bool {
    use crate::kernel::event::EventPayload;
    let (payload, stream) = match &e.fact {
        MarketFact::Book(b) => (EventPayload::Book(b.clone()), "R7"),
        MarketFact::Trade(t) => (EventPayload::Trade(*t), "R9"),
    };
    e.valid
        && e.envelope.venue == venue
        && e.envelope.symbol == Some(symbol)
        && e.envelope.stream.as_str() == stream
        && e.fact.sync() == S::Ready
        && e.fact.validate_point_in_time(&e.envelope, at)
        && is_bounded_valid(e, policy)
        && payload.digest().is_ok_and(|d| d == e.envelope.payload_hash)
        && cursors.get(&e.fact.capability()).is_some_and(|c| {
            c.id.is_some_and(|id| id >= e.fact.id())
                && c.seen.get(&e.fact.id()).is_none_or(|(digest, receipt)| {
                    e.fact.source_digest().is_ok_and(|d| d == *digest)
                        && *receipt == e.fact.received_at()
                })
        })
}
