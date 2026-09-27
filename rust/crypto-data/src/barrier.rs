//! Barrier state machine and the Tape total-order key (ARCHITECTURE §2 `StepBatch`/`BarrierClosed`
//! · §5-5 "전순서 키 · barrier · step 적용 순서"; STRATEGY §3 OBS-01; PLAN I24 C40-06, T92c). No IO,
//! no wall clock: every instant this module compares against is a caller-supplied [`Ts`], never
//! read from the system clock (§5-9 "커널 step = 단일 스레드 동기 함수").
//!
//! **Gap found (report, not invented):** the §5-5 total-order key needs an event's `EventClass`
//! and, for the Bar class, its [`Tf`]. [`EventEnvelope`] (crypto-domain `envelope.rs`) carries
//! neither field, and [`StreamId`]/[`STREAM_REGISTRY`] is not a total function to `EventClass`
//! either — R11 alone covers `AuthorityChanged`, `Capability` and `Text` classes
//! (ARCHITECTURE §3-3), so a stream id cannot be mapped to one class. This module therefore does
//! not derive class/tf from the envelope; [`ClassifiedEvent`] carries them as the producer already
//! knows them when the envelope is built (e.g. the bar aggregator that names its own `Tf`).
//! [`tape_order_key`] derives only the parts the envelope itself carries: `available_at`, `symbol`,
//! `venue`, `venue_seq`, `ingest_seq`.
//!
//! **Barrier** (§5-5 "barrier"): one [`BarrierState`] per 1m grid boundary `B`, closing when every
//! `CORE_SYMBOLS` confirmed 1m bar for `B` has [`BarrierState::admit`]ted, or when the caller's
//! `now >= B + policy.barrier_timeout` ([`BarrierState::try_close`]). A missing symbol is simply
//! absent from `present_mask` (MISSING, its cards NOT_READY downstream) — this module raises no
//! error for it. An arrival naming an earlier boundary than the one currently open is late
//! ([`Admission::Late`]): its barrier already closed, so it belongs in the next `StepBatch`'s
//! `events`, not this barrier's `present_mask` (§5-5 "늦게 온 봉"). This module does not set the
//! domain [`Bar::late`](crypto_domain::bar::Bar) flag itself — that is the bar aggregator's
//! concern (`crypto_data::bars`) when it materializes the same arrival as a `Bar`; `Admission::Late`
//! is this module's own signal for the same event.
//!
//! **Total order and admission** ([`build_step_batch`]): sorts a step's [`ClassifiedEvent`]s by
//! [`TapeOrderKey`] (derived `Ord`, §5-5 field order) and refuses two events that land on the same
//! key (§5-5 "유일하지 않으면 적재 거부") — this subsumes the "null seq" case: with no `venue_seq`
//! or `ingest_seq`, two events collide exactly when every earlier key field also matches, which is
//! the same equality check as the general one. Sorting is by [`Vec::sort_by`] (stable defined
//! order, not `sort_unstable*`, per the kernel `clippy.toml`), so the result and its
//! `canonical_digest` are the same for every permutation of one batch (T92c).
use std::cmp::Ordering;
use std::collections::BTreeSet;

use crypto_domain::envelope::{EventClass, EventEnvelope, TapeOrderKey};
use crypto_domain::error::ContractError;
use crypto_domain::num::{Dur, NumError, Ts};
use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch, StepBatchFields};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};
use crypto_domain::time::Tf;

/// `step.barrier_timeout` (ARCHITECTURE §5-5 barrier row: `# unverified initial`, "I34 p99로
/// 잠금"). No measured p99 was found in this repository; the Binance USDⓈ-M kline WebSocket stream
/// is documented to push candle updates on a ~250ms cadence
/// (`developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/Kline-Candlestick-Streams`),
/// which is the fastest source for a just-closed confirmed bar. This policy's value is not that
/// cadence itself but slack over it — REST fallback latency has no documented SLA, and the barrier
/// waits for the slowest of 5 symbols — so it is a reasoned multiple, not a measurement: 3s
/// (12× the push cadence). I34 replaces it with the measured live p99.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BarrierPolicy {
    pub barrier_timeout: Dur,
}

impl BarrierPolicy {
    /// The documented 3 s (type docs; `# unverified initial`, I34 replaces it with the live p99).
    pub const INITIAL: BarrierPolicy = BarrierPolicy {
        barrier_timeout: Dur(3 * Dur::SECOND.0),
    };
}

/// An event plus the class/tf its producer already knows (module doc "Gap found"). `envelope`
/// carries the rest of the §5-5 key.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ClassifiedEvent {
    pub envelope: EventEnvelope,
    pub class: EventClass,
    /// The bar timeframe (Bar class only); `None` for every other class.
    pub tf: Option<Tf>,
}

/// Tape total-order key (§5-5) of a classified event.
pub fn tape_order_key(event: &ClassifiedEvent) -> TapeOrderKey {
    TapeOrderKey::new(
        event.envelope.available_at,
        event.class,
        event.tf,
        event.envelope.symbol,
        Some(event.envelope.venue),
        event.envelope.venue_seq,
        event.envelope.ingest_seq,
    )
}

/// Why a barrier or step-batch operation was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum BarrierError {
    /// `offered` names a boundary later than the one this barrier is open for; a bar cannot arrive
    /// before its own barrier opens.
    #[error("bar arrival for boundary {offered:?} is ahead of the barrier open at {open:?}")]
    FutureBoundary { open: Ts, offered: Ts },
    /// Two events land on the same Tape order key (§5-5 "유일하지 않으면 적재 거부").
    #[error("two events share Tape order key {0:?} (§5-5 유일하지 않으면 적재 거부)")]
    DuplicateOrderKey(TapeOrderKey),
    #[error(transparent)]
    Contract(#[from] ContractError),
    #[error(transparent)]
    Num(#[from] NumError),
}

/// What admitting an arrival did.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Admission {
    /// Counted toward this barrier's `present_mask`.
    Counted,
    /// Named an earlier boundary than this barrier's own: the arrival is late (module doc).
    Late,
}

/// One 1m boundary's barrier over the 5 `CORE_SYMBOLS` (module doc "Barrier").
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BarrierState {
    boundary: Ts,
    present: BTreeSet<Symbol>,
    /// `available_at` of each admitted arrival, for `closed_at` on full arrival.
    arrived_at: Vec<Ts>,
}

impl BarrierState {
    /// Opens a barrier for `boundary` (the caller aligns it to the 1m grid; a misaligned boundary
    /// only surfaces when [`BarrierClosed`] is built, since alignment is that contract's own rule).
    pub fn open(boundary: Ts) -> BarrierState {
        BarrierState {
            boundary,
            present: BTreeSet::new(),
            arrived_at: Vec::new(),
        }
    }

    pub fn boundary(&self) -> Ts {
        self.boundary
    }

    pub fn present_mask(&self) -> BTreeSet<Symbol> {
        self.present.clone()
    }

    fn is_complete(&self) -> bool {
        CORE_SYMBOLS
            .iter()
            .all(|symbol| self.present.contains(symbol))
    }

    /// Admits `symbol`'s confirmed 1m bar for `boundary`. `boundary == self.boundary` counts
    /// toward `present_mask`; `boundary < self.boundary` is late (module doc); a `boundary` ahead
    /// of this barrier is a caller error ([`BarrierError::FutureBoundary`] — an arrival cannot
    /// belong to a barrier that has not opened yet).
    pub fn admit(
        &mut self,
        boundary: Ts,
        symbol: Symbol,
        available_at: Ts,
    ) -> Result<Admission, BarrierError> {
        match boundary.cmp(&self.boundary) {
            Ordering::Equal => {
                self.present.insert(symbol);
                self.arrived_at.push(available_at);
                Ok(Admission::Counted)
            }
            Ordering::Less => Ok(Admission::Late),
            Ordering::Greater => Err(BarrierError::FutureBoundary {
                open: self.boundary,
                offered: boundary,
            }),
        }
    }

    /// Closes on full arrival, or on timeout once `now >= boundary + policy.barrier_timeout`;
    /// `Ok(None)` while still open. A missing `CORE_SYMBOLS` member is simply absent from
    /// `present_mask` (§5-5 "미도착 심볼 = MISSING").
    pub fn try_close(
        &self,
        now: Ts,
        policy: &BarrierPolicy,
    ) -> Result<Option<BarrierClosed>, BarrierError> {
        let complete = self.is_complete();
        let timeout_at = self.boundary.checked_add(policy.barrier_timeout)?;
        if !complete && now < timeout_at {
            return Ok(None);
        }
        let closed_at = if complete {
            self.arrived_at
                .iter()
                .copied()
                .max()
                .unwrap_or(self.boundary)
        } else {
            now
        };
        let fields = BarrierClosedFields {
            boundary: self.boundary,
            present_mask: self.present_mask(),
            closed_at,
        };
        Ok(Some(BarrierClosed::try_from(fields)?))
    }
}

/// Builds the `StepBatch` a closed barrier admits: `events` in Tape total order (§5-5), refusing a
/// duplicate order key (module doc "Total order and admission").
pub fn build_step_batch(
    barrier: BarrierClosed,
    events: Vec<ClassifiedEvent>,
) -> Result<StepBatch, BarrierError> {
    let mut keyed: Vec<(TapeOrderKey, EventEnvelope)> = events
        .into_iter()
        .map(|event| (tape_order_key(&event), event.envelope))
        .collect();
    keyed.sort_by_key(|(key, _)| *key);
    if let Some(pair) = keyed.windows(2).find(|pair| pair[0].0 == pair[1].0) {
        return Err(BarrierError::DuplicateOrderKey(pair[0].0));
    }
    let decision_at = barrier.closed_at;
    let boundary = barrier.boundary;
    let events = keyed.into_iter().map(|(_, envelope)| envelope).collect();
    let fields = StepBatchFields {
        decision_at,
        boundary,
        events,
        barrier,
    };
    Ok(StepBatch::try_from(fields)?)
}
