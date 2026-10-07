//! Capability census: per (core symbol × source) state with hysteresis (STRATEGY §3 OBS-01 states;
//! ARCHITECTURE §2 `CapabilityMask` · §6-1 `CapabilityDegraded/Recovered`; T118 "능력 진동").
//!
//! States used: READY, STALE, MISSING, GAPPED (a venue sequence break), RECOVERING. The other
//! OBS-01 states (OUT_OF_ORDER, CONFLICTED, DEGRADED) are not produced here.
//!
//! - A source never seen is MISSING (a gap is a tag, never a laundered value, OBS-01).
//! - READY → STALE when no frame came for `stale_after` (policy: 2 × the source's publication
//!   interval); STALE / GAPPED → MISSING after the silence window (`max(300 s, stale_after)`).
//! - A frame on a non-READY source starts RECOVERING; RECOVERING → READY only after frames stayed
//!   continuous (no gap beyond `stale_after`) for `recover_hold` (60 s). A gap inside RECOVERING
//!   falls back to the state recovery started from.
//! - **Durable = mask change.** Each transition carries the run-mask state (READY / DEGRADED /
//!   MISSING) before and after it; RECOVERING keeps the mask of the state it recovers from, so a
//!   flapping source moves between RECOVERING and its origin without a mask change. Only mask
//!   changes are `CapabilityDegraded/Recovered` candidates for the ledger (T118: durable events ≤
//!   smoothed transitions; `08_data_lifecycle.md` §4 "원장(평활 상태 전이만)").
//!
//! Decisions (canon silent): a reconnect (`record_watch_started`) restarts only the silence window
//! used to drop a WS kind (Arm A `binance_streams.py:1018` "starts its window from zero instead of
//! charging a reconnect gap"), never the state; a frame or gap first applies the transitions its
//! preceding silence implies (the gap happened even if nobody evaluated it), so the result does
//! not depend on how often `evaluate` ran.
mod snapshot;
pub use snapshot::{CapabilityCensusSnapshot, CensusEntrySnapshot, CensusSourceSnapshot};

use std::collections::BTreeMap;

use crypto_domain::capability::{CapabilityState, MaskState};
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;

use super::endpoint::{RestEndpoint, WsStreamKind};
use super::hyperliquid::HlInfoType;
use super::policy::LivePolicy;

/// Where a capability observation comes from.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum CensusSource {
    Ws(WsStreamKind),
    Rest(RestEndpoint),
    /// Hyperliquid read-only info request (R13, PLAN I38-b).
    Hyperliquid(HlInfoType),
}

/// One census entry key.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct CensusKey {
    pub symbol: Symbol,
    pub source: CensusSource,
}

/// One state change of one entry.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CensusTransition {
    pub key: CensusKey,
    pub at: Ts,
    pub from: CapabilityState,
    pub to: CapabilityState,
    pub from_mask: MaskState,
    pub to_mask: MaskState,
}

impl CensusTransition {
    /// A run-mask change: the only kind that becomes a durable capability event.
    pub fn is_durable(&self) -> bool {
        self.from_mask != self.to_mask
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct Entry {
    state: CapabilityState,
    /// State RECOVERING started from (MISSING, STALE or GAPPED); its mask is held until READY.
    origin: CapabilityState,
    watched_since: Ts,
    last_frame_at: Option<Ts>,
    recovering_since: Option<Ts>,
    deliveries: u64,
}

impl Entry {
    fn new(at: Ts) -> Entry {
        Entry {
            state: CapabilityState::Missing,
            origin: CapabilityState::Missing,
            watched_since: at,
            last_frame_at: None,
            recovering_since: None,
            deliveries: 0,
        }
    }

    fn mask(&self) -> MaskState {
        match self.state {
            CapabilityState::Recovering => mask_of(self.origin),
            state => mask_of(state),
        }
    }

    /// Time without a frame, counted from the last frame or the latest watch start (the WS drop
    /// judgment only).
    fn silent_for(&self, now: Ts) -> i64 {
        let since = self
            .last_frame_at
            .map_or(self.watched_since, |last| last.max(self.watched_since));
        now.0.saturating_sub(since.0)
    }

    /// Time since the last frame (since the first watch when none came): the state clock. A
    /// reconnect does not reset it.
    fn frame_gap(&self, now: Ts) -> i64 {
        let since = self.last_frame_at.unwrap_or(self.watched_since);
        now.0.saturating_sub(since.0)
    }
}

fn mask_of(state: CapabilityState) -> MaskState {
    match state {
        CapabilityState::Ready => MaskState::Ready,
        CapabilityState::Missing => MaskState::Missing,
        _ => MaskState::Degraded,
    }
}

/// The census of one runtime.
#[derive(Debug, Clone)]
pub struct CapabilityCensus {
    policy: LivePolicy,
    entries: BTreeMap<CensusKey, Entry>,
}

impl CapabilityCensus {
    pub(crate) fn read_policy(&self) -> &LivePolicy {
        &self.policy
    }

    pub(crate) fn latest_observation_at(&self) -> Option<Ts> {
        self.entries
            .values()
            .flat_map(|e| [Some(e.watched_since), e.last_frame_at, e.recovering_since])
            .flatten()
            .max()
    }
    pub fn new(policy: LivePolicy) -> CapabilityCensus {
        CapabilityCensus {
            policy,
            entries: BTreeMap::new(),
        }
    }

    pub fn policy(&self) -> &LivePolicy {
        &self.policy
    }

    /// A subscription (WS) or poller (REST) for `key` started at `at`. Creates a MISSING entry, or
    /// restarts the silence window of an existing one; the state is unchanged.
    pub fn record_watch_started(&mut self, key: CensusKey, at: Ts) {
        self.entries
            .entry(key)
            .and_modify(|entry| entry.watched_since = at)
            .or_insert_with(|| Entry::new(at));
    }

    /// A frame (WS) or parsed response (REST) of `key` received at `at`. The time-driven
    /// transitions the silence before this frame implies are applied first (the same ones
    /// [`CapabilityCensus::evaluate`] would have made), so a frame after a long silence recovers
    /// from MISSING even when nobody evaluated in between.
    pub fn record_frame(&mut self, key: CensusKey, at: Ts) -> Vec<CensusTransition> {
        let policy = &self.policy;
        let entry = self.entries.entry(key).or_insert_with(|| Entry::new(at));
        let mut out = Vec::new();
        apply_elapsed(policy, key, entry, at, &mut out);
        entry.deliveries += 1;
        entry.last_frame_at = Some(at);
        match entry.state {
            CapabilityState::Ready | CapabilityState::Recovering => {}
            origin => start_recovery(key, entry, origin, at, &mut out),
        }
        promote_if_held(key, entry, at, policy.census.recover_hold.0, &mut out);
        out
    }

    /// A venue sequence break on `key` (depth `pu` mismatch, aggTrade id gap): GAPPED until frames
    /// are continuous for `recover_hold` again.
    pub fn record_gap(&mut self, key: CensusKey, at: Ts) -> Vec<CensusTransition> {
        let policy = &self.policy;
        let entry = self.entries.entry(key).or_insert_with(|| Entry::new(at));
        let mut out = Vec::new();
        apply_elapsed(policy, key, entry, at, &mut out);
        if entry.state != CapabilityState::Gapped {
            apply_state(key, entry, CapabilityState::Gapped, at, &mut out);
        }
        entry.recovering_since = None;
        out
    }

    /// Time-driven transitions at `now` for every entry, in key order.
    pub fn evaluate(&mut self, now: Ts) -> Vec<CensusTransition> {
        let mut out = Vec::new();
        for (key, entry) in &mut self.entries {
            apply_elapsed(&self.policy, *key, entry, now, &mut out);
        }
        out
    }

    /// State of `key`; a key never watched is MISSING.
    pub fn state(&self, key: CensusKey) -> CapabilityState {
        self.entries
            .get(&key)
            .map_or(CapabilityState::Missing, |entry| entry.state)
    }

    /// Run-mask state of `key`; a key never watched is MISSING.
    pub fn mask_state(&self, key: CensusKey) -> MaskState {
        self.entries
            .get(&key)
            .map_or(MaskState::Missing, Entry::mask)
    }

    /// Frames counted for `key`.
    pub fn deliveries(&self, key: CensusKey) -> u64 {
        self.entries.get(&key).map_or(0, |entry| entry.deliveries)
    }

    /// True when `kind` has delivered nothing on any of `symbols` for its silence window since the
    /// later of its last frame and its latest watch start (Arm A "SUBSCRIBED != DELIVERED": the
    /// kind is dropped from the next subscription and REST stays its SSOT). A symbol never watched
    /// makes the judgment false (nothing was asked yet).
    pub fn is_ws_kind_silent(&self, kind: WsStreamKind, symbols: &[Symbol], now: Ts) -> bool {
        let source = CensusSource::Ws(kind);
        let silence = self.policy.silence_window(source).0;
        !symbols.is_empty()
            && symbols.iter().all(|symbol| {
                self.entries
                    .get(&CensusKey {
                        symbol: *symbol,
                        source,
                    })
                    .is_some_and(|entry| entry.silent_for(now) >= silence)
            })
    }

    /// Every entry with its state, in key order.
    pub fn states(&self) -> Vec<(CensusKey, CapabilityState)> {
        self.entries
            .iter()
            .map(|(key, entry)| (*key, entry.state))
            .collect()
    }
}

/// Transitions implied by the silence of `entry` up to `now`: RECOVERING with a gap beyond the
/// stale bound falls back to its origin, READY goes STALE, a held RECOVERING goes READY, and
/// STALE / GAPPED silent for the silence window go MISSING.
fn apply_elapsed(
    policy: &LivePolicy,
    key: CensusKey,
    entry: &mut Entry,
    now: Ts,
    out: &mut Vec<CensusTransition>,
) {
    let stale_after = policy.stale_after(key.source).0;
    let silence = policy.silence_window(key.source).0;
    let silent_for = entry.frame_gap(now);
    if entry.state == CapabilityState::Recovering && silent_for > stale_after {
        let origin = entry.origin;
        apply_state(key, entry, origin, now, out);
    }
    match entry.state {
        CapabilityState::Ready if silent_for > stale_after => {
            apply_state(key, entry, CapabilityState::Stale, now, out);
        }
        CapabilityState::Recovering => {
            promote_if_held(key, entry, now, policy.census.recover_hold.0, out);
        }
        _ => {}
    }
    let degraded = matches!(
        entry.state,
        CapabilityState::Stale | CapabilityState::Gapped
    );
    if degraded && silent_for >= silence {
        apply_state(key, entry, CapabilityState::Missing, now, out);
    }
}

fn apply_state(
    key: CensusKey,
    entry: &mut Entry,
    to: CapabilityState,
    at: Ts,
    out: &mut Vec<CensusTransition>,
) {
    let from = entry.state;
    let from_mask = entry.mask();
    entry.state = to;
    if to != CapabilityState::Recovering {
        entry.recovering_since = None;
    }
    out.push(CensusTransition {
        key,
        at,
        from,
        to,
        from_mask,
        to_mask: entry.mask(),
    });
}

fn start_recovery(
    key: CensusKey,
    entry: &mut Entry,
    origin: CapabilityState,
    at: Ts,
    out: &mut Vec<CensusTransition>,
) {
    let from = entry.state;
    let from_mask = entry.mask();
    entry.origin = origin;
    entry.state = CapabilityState::Recovering;
    entry.recovering_since = Some(at);
    out.push(CensusTransition {
        key,
        at,
        from,
        to: CapabilityState::Recovering,
        from_mask,
        to_mask: entry.mask(),
    });
}

fn promote_if_held(
    key: CensusKey,
    entry: &mut Entry,
    at: Ts,
    hold: i64,
    out: &mut Vec<CensusTransition>,
) {
    let held = entry
        .recovering_since
        .is_some_and(|since| at.0.saturating_sub(since.0) >= hold);
    if entry.state == CapabilityState::Recovering && held {
        apply_state(key, entry, CapabilityState::Ready, at, out);
    }
}
