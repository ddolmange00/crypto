//! CORE-only live L2 materialization. Pure reconstruction owns continuity; this adapter owns
//! connection/request identity and the facts consumed at an exact decision cut. It owns no IO.
//!
//! Clone before preparing a cut and retain the original until Tape append and kernel application
//! succeed. Failed write-ahead must not consume pending invalidations or published cursors.
mod snapshot;
use crypto_data::orderbook::{BookPolicy, DepthSnapshot, DepthUpdate, OrderBook};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::envelope::EventClass;
use crypto_domain::num::Ts;
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, symbol_rank};
use crypto_shadow::arms::{BookLevel, BookSnapshot};
pub use snapshot::{BookSlotSnapshot, LiveBooksSnapshot};

use super::census::CensusSource;
use super::depth_fetch::SnapshotRequest;
use super::endpoint::{RestEndpoint, WsStreamKind};
use super::error::LiveError;
use super::normalize::{DecodedFrame, MarketPayload};
use crate::kernel::event::{BookFact, BookSource, CapabilityFact, EventPayload};
use crate::replay::market_input::MarketInputPolicy;

#[derive(Debug, Clone, Copy)]
struct Outstanding {
    request_id: u64,
    generation: u64,
}

#[derive(Debug, Clone)]
struct BookSlot {
    book: OrderBook,
    connected: bool,
    connection_epoch_floor: u64,
    outstanding: Option<Outstanding>,
    next_request_at: Ts,
    state_at: Ts,
    source_state: CapabilityState,
    last_capability: Option<CapabilityState>,
    pending_invalidation: Option<(CapabilityState, Option<Ts>)>,
    last_published: Option<(u64, u64)>,
    baseline_required: bool,
}

impl BookSlot {
    fn new(book: OrderBook) -> Self {
        Self {
            book,
            connected: false,
            connection_epoch_floor: 0,
            outstanding: None,
            next_request_at: Ts(0),
            state_at: Ts(0),
            source_state: CapabilityState::Missing,
            last_capability: None,
            pending_invalidation: None,
            last_published: None,
            baseline_required: true,
        }
    }

    fn matches_request(&self, request: SnapshotRequest) -> bool {
        self.connected
            && self.book.epoch() == request.epoch
            && self.book.invalidation_generation() < u64::MAX
            && self.outstanding.is_some_and(|pending| {
                pending.request_id == request.request_id
                    && pending.generation == self.book.invalidation_generation()
            })
    }

    fn record_invalidation(&mut self, at: Ts) {
        self.outstanding = None;
        self.baseline_required = true;
        self.state_at = self.state_at.max(at);
        // One remembered invalidation is sufficient to clear the consumer's old coherent book;
        // the current state is emitted separately. Storage never grows with transient failures.
        self.remember_invalidation(self.book.state(), Some(at));
    }

    fn remember_invalidation(&mut self, state: CapabilityState, at: Option<Ts>) {
        // Prefer a concrete failure over the initial reconnect's Recovering marker.
        if self.pending_invalidation.is_none()
            || self.pending_invalidation.is_some_and(|(old, _)| {
                old == CapabilityState::Recovering && state != CapabilityState::Recovering
            })
        {
            self.pending_invalidation = Some((state, at));
        }
    }

    fn effective_state(&self) -> CapabilityState {
        if self.source_state != CapabilityState::Ready {
            self.source_state
        } else {
            self.book.state()
        }
    }

    fn record_change(&mut self, previous_generation: u64, at: Ts) {
        self.state_at = self.state_at.max(at);
        if self.book.invalidation_generation() != previous_generation
            || self.book.invalidation_generation() == u64::MAX
        {
            self.record_invalidation(at);
        }
    }

    fn invalidate(&mut self, state: CapabilityState, at: Ts) {
        self.book.invalidate(state);
        self.record_invalidation(at);
    }
}

/// Exactly one bounded reconstruction and one outstanding snapshot reservation per CORE symbol.
#[derive(Debug, Clone)]
pub struct LiveBooks {
    slots: [BookSlot; CORE_SYMBOLS.len()],
    next_request_id: Option<u64>,
}

impl LiveBooks {
    pub(crate) fn read_connection_floor(&self) -> u64 {
        self.slots
            .iter()
            .map(|s| s.connection_epoch_floor.max(s.book.epoch()))
            .max()
            .unwrap_or(0)
    }

    pub(crate) fn latest_state_at(&self) -> Ts {
        self.slots.iter().map(|s| s.state_at).max().unwrap_or(Ts(0))
    }
    pub fn initial() -> Self {
        Self::with_book(OrderBook::initial())
    }

    pub fn new(policy: BookPolicy) -> Result<Self, LiveError> {
        if policy.publish_levels > MarketInputPolicy::INITIAL.max_levels_per_side {
            return Err(LiveError::Policy {
                detail: "live L2 publication exceeds the kernel's bounded book contract"
                    .to_string(),
            });
        }
        let book = OrderBook::new(policy).map_err(|error| LiveError::Policy {
            detail: error.to_string(),
        })?;
        Ok(Self::with_book(book))
    }

    fn with_book(book: OrderBook) -> Self {
        Self {
            slots: std::array::from_fn(|_| BookSlot::new(book.clone())),
            next_request_id: Some(1),
        }
    }

    /// Called after handshake: a strictly newer epoch permits buffering and snapshot requests.
    pub fn begin_connection(
        &mut self,
        epoch: u64,
        symbols: impl IntoIterator<Item = Symbol>,
        at: Ts,
    ) -> bool {
        let mut changed = false;
        for symbol in symbols {
            let slot = &mut self.slots[usize::from(symbol_rank(symbol))];
            if epoch >= slot.connection_epoch_floor && slot.book.begin_epoch(epoch) {
                slot.connected = true;
                slot.next_request_at = at;
                slot.record_invalidation(at);
                changed = true;
            }
        }
        changed
    }

    /// Connecting/ended events invalidate this and older epochs. Advancing the book epoch is
    /// reserved for successful handshake, so a failed connection never permits REST recovery.
    pub fn disconnect(&mut self, epoch: u64, at: Ts) {
        for slot in &mut self.slots {
            if slot.book.epoch() <= epoch {
                slot.connected = false;
                slot.connection_epoch_floor = slot.connection_epoch_floor.max(epoch);
                slot.invalidate(CapabilityState::Missing, at);
            }
        }
    }

    /// An undecodable public depth frame may hide a revision needed for continuity. Invalidate
    /// connected books of this epoch conservatively; keep the connection eligible for resync.
    pub fn invalidate_current(&mut self, epoch: u64, at: Ts) {
        for slot in &mut self.slots {
            if slot.connected && slot.book.epoch() == epoch {
                slot.invalidate(CapabilityState::Degraded, at);
            }
        }
    }

    pub fn apply_diff(&mut self, epoch: u64, frame: &DecodedFrame) -> Result<(), LiveError> {
        let slot = &mut self.slots[usize::from(symbol_rank(frame.symbol))];
        if !slot.connected || epoch != slot.book.epoch() {
            return Ok(());
        }
        let update = match build_depth_update(frame) {
            Ok(update) => update,
            Err(error) => {
                slot.invalidate(CapabilityState::Degraded, frame.received_at);
                return Err(error);
            }
        };
        let generation = slot.book.invalidation_generation();
        slot.book.apply_diff(epoch, update);
        slot.record_change(generation, frame.received_at);
        Ok(())
    }

    pub fn apply_snapshot(
        &mut self,
        request: SnapshotRequest,
        frame: &DecodedFrame,
    ) -> Result<(), LiveError> {
        let slot = &mut self.slots[usize::from(symbol_rank(request.symbol))];
        if !slot.matches_request(request) {
            return Ok(());
        }
        slot.outstanding = None;
        let snapshot = match build_depth_snapshot(request.symbol, frame) {
            Ok(snapshot) => snapshot,
            Err(error) => {
                slot.invalidate(CapabilityState::Degraded, frame.received_at);
                return Err(error);
            }
        };
        let generation = slot.book.invalidation_generation();
        slot.book.apply_snapshot(request.epoch, snapshot);
        slot.record_change(generation, frame.received_at);
        Ok(())
    }

    pub fn snapshot_failed(&mut self, request: SnapshotRequest, retry_at: Ts) {
        let slot = &mut self.slots[usize::from(symbol_rank(request.symbol))];
        if slot.matches_request(request) {
            slot.outstanding = None;
            slot.next_request_at = slot.next_request_at.max(retry_at);
        }
    }

    /// Reserve at most one request per connected symbol. Counter/generation exhaustion refuses
    /// new work instead of wrapping an identity and accepting an obsolete reply.
    pub fn pending_requests(&mut self, now: Ts) -> Vec<SnapshotRequest> {
        let mut requests = Vec::with_capacity(CORE_SYMBOLS.len());
        for (symbol, slot) in CORE_SYMBOLS.into_iter().zip(&mut self.slots) {
            if !slot.connected
                || !slot.book.needs_snapshot()
                || slot.outstanding.is_some()
                || slot.next_request_at > now
                || slot.book.invalidation_generation() == u64::MAX
            {
                continue;
            }
            let Some(request_id) = self.next_request_id else {
                if slot.book.state() != CapabilityState::Degraded {
                    slot.invalidate(CapabilityState::Degraded, now);
                }
                continue;
            };
            self.next_request_id = request_id.checked_add(1);
            slot.outstanding = Some(Outstanding {
                request_id,
                generation: slot.book.invalidation_generation(),
            });
            requests.push(SnapshotRequest {
                symbol,
                epoch: slot.book.epoch(),
                request_id,
            });
        }
        requests
    }

    /// A full bounded IO channel returns the reservation; it never creates a second request.
    pub fn cancel_request(&mut self, request: SnapshotRequest) {
        let slot = &mut self.slots[usize::from(symbol_rank(request.symbol))];
        if slot.matches_request(request) {
            slot.outstanding = None;
        }
    }

    /// Supply the existing depth census state at the current decision cut. A coherent snapshot
    /// does not replace its readiness/recovery hold. Census degradation preserves reconstruction
    /// and requests a fresh published baseline after the census recovers.
    pub fn set_source_state(&mut self, symbol: Symbol, state: CapabilityState) {
        let slot = &mut self.slots[usize::from(symbol_rank(symbol))];
        if slot.source_state != state && state != CapabilityState::Ready {
            slot.baseline_required = true;
            slot.remember_invalidation(state, None);
        }
        slot.source_state = state;
    }

    /// Original coherent receipt/source times are preserved; an unchanged source revision is
    /// silent. A remembered gap/disconnect occupies a cut of its own even after recovery:
    /// the existing kernel invalidates the old queue before a later cut admits the new baseline.
    pub fn take_facts(&mut self, at: Ts) -> Vec<(Symbol, EventPayload)> {
        let mut facts = Vec::new();
        for (symbol, slot) in CORE_SYMBOLS.into_iter().zip(&mut self.slots) {
            take_slot_facts(symbol, slot, at, &mut facts);
        }
        facts
    }
}

fn take_slot_facts(
    symbol: Symbol,
    slot: &mut BookSlot,
    at: Ts,
    facts: &mut Vec<(Symbol, EventPayload)>,
) {
    if let Some((state, known_at)) = slot.pending_invalidation
        && known_at.is_none_or(|known_at| known_at <= at)
    {
        append_capability(symbol, slot, state, facts);
        slot.pending_invalidation = None;
        return;
    }
    if slot.state_at > at {
        return;
    }
    let state = slot.effective_state();
    append_capability(symbol, slot, state, facts);
    if state != CapabilityState::Ready {
        return;
    }
    let Some(top) = slot.book.top().filter(|top| top.received_at <= at) else {
        return;
    };
    if slot.last_published == Some((top.epoch, top.update_id)) {
        return;
    }
    let previous_update_id =
        slot.last_published.and_then(
            |(epoch, id)| {
                if epoch == top.epoch { Some(id) } else { None }
            },
        );
    let baseline = slot.baseline_required || previous_update_id.is_none();
    facts.push((
        symbol,
        EventPayload::Book(BookFact {
            source: BookSource::L2,
            update_id: top.update_id,
            previous_update_id,
            baseline,
            sync: CapabilityState::Ready,
            source_event_time: top.source_time,
            received_at: top.received_at,
            book: BookSnapshot {
                bids: top
                    .bids
                    .into_iter()
                    .map(|(px, qty)| BookLevel { px, qty })
                    .collect(),
                asks: top
                    .asks
                    .into_iter()
                    .map(|(px, qty)| BookLevel { px, qty })
                    .collect(),
            },
        }),
    ));
    slot.last_published = Some((top.epoch, top.update_id));
    slot.baseline_required = false;
}

fn append_capability(
    symbol: Symbol,
    slot: &mut BookSlot,
    state: CapabilityState,
    facts: &mut Vec<(Symbol, EventPayload)>,
) {
    if slot.last_capability != Some(state) {
        facts.push((
            symbol,
            EventPayload::Capability(CapabilityFact {
                capability: Capability::OrderbookL2,
                state,
            }),
        ));
        slot.last_capability = Some(state);
    }
}

fn build_depth_update(frame: &DecodedFrame) -> Result<DepthUpdate, LiveError> {
    let MarketPayload::DepthDiff(diff) = &frame.payload else {
        return Err(LiveError::frame("L2 update needs a depth diff"));
    };
    let source_time = validate_frame_identity(
        frame,
        CensusSource::Ws(WsStreamKind::Depth100ms),
        diff.final_update_id,
    )?;
    Ok(DepthUpdate {
        first_update_id: diff.first_update_id,
        final_update_id: diff.final_update_id,
        prev_final_update_id: diff.prev_final_update_id,
        source_time,
        transaction_time: diff.transaction_time,
        received_at: frame.received_at,
        bids: diff.bids.clone(),
        asks: diff.asks.clone(),
    })
}

fn build_depth_snapshot(symbol: Symbol, frame: &DecodedFrame) -> Result<DepthSnapshot, LiveError> {
    let MarketPayload::DepthSnapshot(snapshot) = &frame.payload else {
        return Err(LiveError::frame(
            "L2 baseline needs a public depth snapshot",
        ));
    };
    if frame.symbol != symbol {
        return Err(LiveError::frame(
            "L2 snapshot symbol differs from its request",
        ));
    }
    let source_time = validate_frame_identity(
        frame,
        CensusSource::Rest(RestEndpoint::DepthSnapshot),
        snapshot.last_update_id,
    )?;
    Ok(DepthSnapshot {
        last_update_id: snapshot.last_update_id,
        source_time,
        transaction_time: snapshot.transaction_time,
        received_at: frame.received_at,
        bids: snapshot.bids.clone(),
        asks: snapshot.asks.clone(),
    })
}

fn validate_frame_identity(
    frame: &DecodedFrame,
    source: CensusSource,
    id: u64,
) -> Result<Ts, LiveError> {
    if frame.source != source
        || frame.stream.as_str() != "R10"
        || frame.class != EventClass::Book
        || frame.tf.is_some()
        || frame.venue_seq != Some(id)
    {
        return Err(LiveError::frame(
            "depth frame metadata differs from its source identity",
        ));
    }
    frame
        .source_event_time
        .ok_or_else(|| LiveError::frame("depth frame has no venue output time E"))
}
