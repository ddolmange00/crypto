//! Per-symbol fault domains (ARCHITECTURE §5-9; STRATEGY §9 EXEC-05 독소 사건; T104).
//!
//! A symbol's scenario and campaign reducers run inside `std::panic::catch_unwind` on the kernel
//! thread (protection never moves to another thread, §5-9). A panic re-delivers the same event to
//! the reducer; the third panic on the same `event_id` writes `EventQuarantined{event_id, symbol,
//! panic_hash}` and freezes that symbol's scenario and campaign reducers for the rest of the run
//! (step ③ protection and its fills continue: they never call a frozen reducer). The quarantine
//! enters the DecisionHash like every transition, and a replay reproduces it (deterministic
//! reducers panic deterministically).
//!
//! Decisions (canon silent):
//! - **Re-delivery without rollback**: the retry calls the reducer again on the state the panic
//!   left (the reducers are not cloned per step — a map/LSM/book clone per 1m step would dominate
//!   the step cost). A reducer that panics before mutating (every injected fault) retries cleanly;
//!   a reducer that panics after mutating is quarantined by its third panic in the same step.
//! - `panic_hash` = digest of the panic message (`&str` / `String` payloads; other payloads hash
//!   the fixed text `"non-string panic"`).
//! - **Failure injection** ([`FaultPlan`]): `(symbol, decision_at)` pairs whose reducer panics
//!   before running — the only way the F22 / T104 tests reach this path; every real run passes an
//!   empty plan.
use std::collections::{BTreeMap, BTreeSet};
use std::panic::{AssertUnwindSafe, catch_unwind};

use crypto_domain::ids::{EventId, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;

use super::payload::QuarantinePayload;

pub mod snapshot;
pub use snapshot::QuarantineBookSnapshot;

/// Panics on the same event before quarantine (§5-9 "3회").
pub const QUARANTINE_PANICS: u8 = 3;
/// Hash tag of a panic message.
pub const PANIC_TAG: &str = "crypto.v3.PanicMessage.v1";

/// Failure injection (module docs).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct FaultPlan {
    pub reducer_panics: BTreeSet<(Symbol, Ts)>,
}

/// Outcome of a guarded call.
pub enum Guarded<R> {
    Ran(R),
    /// The symbol was already quarantined: the reducer did not run.
    Frozen,
    /// Third panic now: the reducer is frozen from here on.
    Quarantined(QuarantinePayload),
}

/// Panic counts and frozen symbols of a run.
#[derive(Debug, Default)]
pub struct QuarantineBook {
    panics: BTreeMap<(Symbol, EventId), u8>,
    frozen: BTreeSet<Symbol>,
}

fn panic_text(payload: &(dyn std::any::Any + Send)) -> String {
    if let Some(text) = payload.downcast_ref::<&str>() {
        (*text).to_string()
    } else if let Some(text) = payload.downcast_ref::<String>() {
        text.clone()
    } else {
        "non-string panic".to_string()
    }
}

impl QuarantineBook {
    pub fn frozen(&self) -> BTreeSet<Symbol> {
        self.frozen.clone()
    }

    pub fn is_frozen(&self, symbol: Symbol) -> bool {
        self.frozen.contains(&symbol)
    }

    /// Runs `reducer` for `symbol` answering for `event_id` (module docs).
    pub fn run_guarded<R>(
        &mut self,
        symbol: Symbol,
        event_id: EventId,
        at: Ts,
        faults: &FaultPlan,
        mut reducer: impl FnMut() -> R,
    ) -> Guarded<R> {
        if self.frozen.contains(&symbol) {
            return Guarded::Frozen;
        }
        let inject = faults.reducer_panics.contains(&(symbol, at));
        loop {
            let attempt = catch_unwind(AssertUnwindSafe(|| {
                if inject {
                    std::panic::resume_unwind(Box::new(format!(
                        "injected reducer fault ({symbol} at {})",
                        at.0
                    )));
                }
                reducer()
            }));
            let payload = match attempt {
                Ok(result) => return Guarded::Ran(result),
                Err(payload) => payload,
            };
            let count = self.panics.entry((symbol, event_id)).or_insert(0);
            *count += 1;
            if *count >= QUARANTINE_PANICS {
                self.frozen.insert(symbol);
                let text = panic_text(payload.as_ref());
                let panic_hash = canonical_digest(PANIC_TAG, &text)
                    .map(|digest| digest.to_hex())
                    .unwrap_or_default();
                return Guarded::Quarantined(QuarantinePayload {
                    event_id: event_id.0.to_hex(),
                    symbol,
                    panic_hash,
                    panics: *count,
                });
            }
        }
    }
}
