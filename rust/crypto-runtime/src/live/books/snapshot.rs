//! Exact reconstruction state, including outstanding request identity. Restoring this owner
//! does not resurrect sockets: the caller must deliver a new connection epoch on actual restart.
use super::*;
use crypto_data::orderbook::OrderBookSnapshot;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

const SCHEMA: &str = "crypto.v3.LiveBooks.v1";

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BookSlotSnapshot {
    pub symbol: Symbol,
    pub book: OrderBookSnapshot,
    pub connected: bool,
    pub connection_epoch_floor: u64,
    pub outstanding: Option<(u64, u64)>,
    pub next_request_at: Ts,
    pub state_at: Ts,
    pub source_state: CapabilityState,
    pub last_capability: Option<CapabilityState>,
    pub pending_invalidation: Option<(CapabilityState, Option<Ts>)>,
    pub last_published: Option<(u64, u64)>,
    pub baseline_required: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LiveBooksSnapshot {
    pub schema: String,
    pub slots: Vec<BookSlotSnapshot>,
    pub next_request_id: Option<u64>,
}

fn refuse(detail: impl std::fmt::Display) -> LiveError {
    LiveError::frame(format!("live books snapshot: {detail}"))
}

impl LiveBooksSnapshot {
    pub fn budget_usage(&self) -> Result<SnapshotLimits, LiveError> {
        let mut count = SnapshotLimits {
            max_entries: self.slots.len(),
            max_string_bytes: self.schema.len(),
        };
        for slot in &self.slots {
            let child = slot.book.budget_usage().map_err(refuse)?;
            count.max_entries = count
                .max_entries
                .checked_add(child.max_entries)
                .ok_or_else(|| refuse("entry count overflow"))?;
            count.max_string_bytes = count
                .max_string_bytes
                .checked_add(child.max_string_bytes)
                .ok_or_else(|| refuse("string count overflow"))?;
        }
        Ok(count)
    }
}

impl LiveBooks {
    pub fn capture_snapshot(&self) -> LiveBooksSnapshot {
        LiveBooksSnapshot {
            schema: SCHEMA.into(),
            next_request_id: self.next_request_id,
            slots: CORE_SYMBOLS
                .into_iter()
                .zip(&self.slots)
                .map(|(symbol, s)| BookSlotSnapshot {
                    symbol,
                    book: s.book.capture_snapshot(),
                    connected: s.connected,
                    connection_epoch_floor: s.connection_epoch_floor,
                    outstanding: s.outstanding.map(|x| (x.request_id, x.generation)),
                    next_request_at: s.next_request_at,
                    state_at: s.state_at,
                    source_state: s.source_state,
                    last_capability: s.last_capability,
                    pending_invalidation: s.pending_invalidation,
                    last_published: s.last_published,
                    baseline_required: s.baseline_required,
                })
                .collect(),
        }
    }

    /// Atomic validation of every symbol. The enclosing authenticated artifact owns the cutoff.
    pub fn restore_snapshot_checked(
        snapshot: LiveBooksSnapshot,
        at: Ts,
        policy: BookPolicy,
        limits: SnapshotLimits,
    ) -> Result<Self, LiveError> {
        let usage = snapshot.budget_usage()?;
        if snapshot.schema != SCHEMA
            || snapshot.slots.len() != CORE_SYMBOLS.len()
            || usage.max_entries > limits.max_entries
            || usage.max_string_bytes > limits.max_string_bytes
            || snapshot.next_request_id == Some(0)
        {
            return Err(refuse("schema, count, request cursor or budget"));
        }
        // Reuse the publication bound linking native reconstruction to the kernel input contract.
        let mut books = Self::new(policy)?;
        let mut requests = std::collections::BTreeSet::new();
        for ((symbol, slot), s) in CORE_SYMBOLS
            .into_iter()
            .zip(&mut books.slots)
            .zip(snapshot.slots)
        {
            if s.symbol != symbol
                || s.state_at > at
                || s.pending_invalidation.is_some_and(|(state, known)| {
                    state == CapabilityState::Ready || known.is_some_and(|t| t > at)
                })
            {
                return Err(refuse("slot symbol/state time differs"));
            }
            let revision_id = s.book.revision.as_ref().map(|r| r.update_id);
            let book =
                OrderBook::restore_snapshot_checked(s.book, at, policy, limits).map_err(refuse)?;
            if (s.connected && (book.epoch() == 0 || book.epoch() < s.connection_epoch_floor))
                || (!s.connected
                    && (book.epoch() > s.connection_epoch_floor || !book.needs_snapshot()))
                || s.last_published
                    .is_some_and(|(epoch, id)| epoch == 0 || epoch > book.epoch() || id == 0)
                || (!s.baseline_required
                    && (!s.connected
                        || book.state() != CapabilityState::Ready
                        || s.source_state != CapabilityState::Ready
                        || s.last_capability != Some(CapabilityState::Ready)
                        || s.pending_invalidation.is_some()
                        || !s.last_published.is_some_and(|(epoch, id)| {
                            epoch == book.epoch()
                                && revision_id.is_some_and(|current| id <= current)
                        })))
            {
                return Err(refuse("connection/publication relation differs"));
            }
            if let Some((id, generation)) = s.outstanding
                && (!s.connected
                    || !book.needs_snapshot()
                    || id == 0
                    || !requests.insert(id)
                    || generation != book.invalidation_generation()
                    || generation == u64::MAX
                    || snapshot.next_request_id.is_some_and(|next| id >= next))
            {
                return Err(refuse("outstanding request identity differs"));
            }
            *slot = BookSlot {
                book,
                connected: s.connected,
                connection_epoch_floor: s.connection_epoch_floor,
                outstanding: s.outstanding.map(|(request_id, generation)| Outstanding {
                    request_id,
                    generation,
                }),
                next_request_at: s.next_request_at,
                state_at: s.state_at,
                source_state: s.source_state,
                last_capability: s.last_capability,
                pending_invalidation: s.pending_invalidation,
                last_published: s.last_published,
                baseline_required: s.baseline_required,
            };
        }
        books.next_request_id = snapshot.next_request_id;
        Ok(books)
    }
}
