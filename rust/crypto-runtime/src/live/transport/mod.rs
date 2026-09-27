//! tokio transports of the public ingest: REST GET client and WebSocket lane, with deadlines and
//! a bounded reconnect backoff. They accept only allowlist values
//! ([`crate::live::endpoint::PublicRestRequest`], [`crate::live::endpoint::PublicWsSubscription`])
//! — no method, header or URL parameter exists
//! to reach anything else — and send no credential, key or signature of any kind.
pub mod rest;
pub mod ws;

use std::time::Duration;

use crypto_domain::num::Dur;

use super::policy::TransportPolicy;

/// `Dur` (µs) → `std::time::Duration`; a negative value is zero (policy validation refuses it).
pub fn to_std_duration(duration: Dur) -> Duration {
    Duration::from_micros(u64::try_from(duration.0).unwrap_or(0))
}

/// Exponential reconnect delay: `start`, `2·start`, … capped at `cap`; [`ReconnectBackoff::reset`]
/// after a connection that delivered frames (Arm A `binance_streams.py:986` / `:1014`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ReconnectBackoff {
    start: Dur,
    cap: Dur,
    next: Dur,
}

impl ReconnectBackoff {
    pub fn new(policy: &TransportPolicy) -> ReconnectBackoff {
        ReconnectBackoff {
            start: policy.reconnect_backoff_start,
            cap: policy.reconnect_backoff_cap,
            next: policy.reconnect_backoff_start,
        }
    }

    /// Delay before the next attempt; doubles the following one up to the cap.
    pub fn next_delay(&mut self) -> Dur {
        let delay = self.next;
        self.next = Dur(self.next.0.saturating_mul(2)).min(self.cap);
        delay
    }

    pub fn reset(&mut self) {
        self.next = self.start;
    }
}
