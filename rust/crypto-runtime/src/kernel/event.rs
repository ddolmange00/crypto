//! Step payloads: the facts an `EventEnvelope` of a `StepBatch` refers to (ARCHITECTURE.md §2
//! `EventEnvelope.payload_hash` · §3-3 registry R1 · R3 · R11 · §5-5 class order).
//!
//! The domain `StepBatch` carries envelopes only (`payload_hash`, no body); the kernel receives the
//! bodies beside it as a [`StepPayloads`] map keyed by `event_id`, and refuses a step whose
//! envelope has no body or a body whose canonical digest (tag [`PAYLOAD_TAG`]) is not the
//! envelope's `payload_hash` — the Tape stays the single identity of what the kernel read.
//!
//! Kinds the 80 % kernel consumes: an inbox command (R11, class `AuthorityChanged`), a
//! capability fact (R11, class `Capability`), a confirmed 1m bar (R1, class `Bar`; higher TFs are
//! derived, ARCHITECTURE §3-10) and a mark minute (R3, class `Mark`, sources S1~S4 as
//! `crypto_shadow::protection::MarkMinute`).
use std::collections::BTreeMap;

use crypto_domain::authority::OperatorCommand;
use crypto_domain::bar::Bar;
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::envelope::{EventClass, EventEnvelope, Provenance, StreamId};
use crypto_domain::ids::{Digest32, EventId, canonical_digest};
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_shadow::protection::{MarkBar, MarkMinute, OfficialMark};
use serde::{Deserialize, Serialize};

/// Hash tag of a step payload body (the envelope's `payload_hash`).
pub const PAYLOAD_TAG: &str = "crypto.v3.KernelPayload.v1";
/// Hash tag of a Tape event id.
pub const EVENT_ID_TAG: &str = "crypto.v3.EventId.v1";

/// Mark 1m OHLC (the serializable form of `MarkBar`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarkOhlc {
    pub open: Px,
    pub high: Px,
    pub low: Px,
    pub close: Px,
}

impl MarkOhlc {
    pub fn to_bar(self) -> MarkBar {
        MarkBar {
            open: self.open,
            high: self.high,
            low: self.low,
            close: self.close,
        }
    }
}

/// One mark minute of a symbol as received (R3; sources S1~S4).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarkFact {
    pub open_time: Ts,
    pub ws: Option<MarkOhlc>,
    pub sampled: Option<MarkOhlc>,
    pub official: Option<(MarkOhlc, Ts)>,
    pub last: Option<MarkOhlc>,
}

impl MarkFact {
    pub fn to_minute(self) -> MarkMinute {
        MarkMinute {
            open_time: self.open_time,
            ws: self.ws.map(MarkOhlc::to_bar),
            sampled: self.sampled.map(MarkOhlc::to_bar),
            official: self.official.map(|(bar, received_at)| OfficialMark {
                bar: bar.to_bar(),
                received_at,
            }),
            last: self.last.map(MarkOhlc::to_bar),
        }
    }
}

/// A capability fact of a symbol (or of the process when `symbol` is `None`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CapabilityFact {
    pub capability: Capability,
    pub state: CapabilityState,
}

/// The body of one Tape event (module docs).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EventPayload {
    Operator(OperatorCommand),
    PackageActivation(crypto_domain::strategy_activation::PackageActivation),
    Capability(CapabilityFact),
    Bar(Bar),
    Mark(MarkFact),
}

impl EventPayload {
    /// Tape class of the body (§5-5 `class_rank`).
    pub fn class(&self) -> EventClass {
        match self {
            EventPayload::Operator(_) | EventPayload::PackageActivation(_) => {
                EventClass::AuthorityChanged
            }
            EventPayload::Capability(_) => EventClass::Capability,
            EventPayload::Bar(_) => EventClass::Bar,
            EventPayload::Mark(_) => EventClass::Mark,
        }
    }

    /// Registry stream of the body (§3-3).
    fn stream_id(&self) -> &'static str {
        match self {
            EventPayload::Operator(_)
            | EventPayload::PackageActivation(_)
            | EventPayload::Capability(_) => "R11",
            EventPayload::Bar(_) => "R1",
            EventPayload::Mark(_) => "R3",
        }
    }

    pub fn digest(&self) -> Result<Digest32, crypto_domain::error::ContractError> {
        canonical_digest(PAYLOAD_TAG, self)
    }
}

/// Bodies of a step's envelopes by event id.
pub type StepPayloads = BTreeMap<EventId, EventPayload>;

/// What the Tape builder knows about one event besides its body.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EnvelopeFacts {
    pub venue: Venue,
    pub symbol: Option<Symbol>,
    pub source_event_time: Option<Ts>,
    pub available_at: Ts,
    pub ingest_seq: Option<u64>,
    pub provenance: Provenance,
}

/// The envelope of `payload`: `event_id` = digest of (stream, symbol, available_at, ingest_seq,
/// payload hash), `received_at` = `available_at` (replay: PIT availability).
pub fn build_envelope(
    facts: EnvelopeFacts,
    payload: &EventPayload,
) -> Result<EventEnvelope, crypto_domain::error::ContractError> {
    let payload_hash = payload.digest()?;
    let stream = payload.stream_id();
    let event_id = EventId(canonical_digest(
        EVENT_ID_TAG,
        &(
            stream,
            facts.symbol,
            facts.available_at,
            facts.ingest_seq,
            payload_hash,
        ),
    )?);
    let stream =
        StreamId::from_registry(stream).ok_or(crypto_domain::error::ContractError::Invariant {
            object: "EventEnvelope",
            rule: "stream in the kernel input registry",
        })?;
    Ok(EventEnvelope {
        event_id,
        venue: facts.venue,
        symbol: facts.symbol,
        stream,
        source_event_time: facts.source_event_time,
        received_at: facts.available_at,
        available_at: facts.available_at,
        venue_seq: None,
        ingest_seq: facts.ingest_seq,
        schema_version: 1,
        source_revision: 0,
        payload_hash,
        provenance: facts.provenance,
        quality: CapabilityState::Ready,
        capability_id: None,
    })
}

/// The bodies of one step, split by class and symbol in Tape order (§5-5 total-order key).
#[derive(Debug, Clone, Default)]
pub struct StepInputs {
    pub operators: Vec<OperatorCommand>,
    pub package_activations: Vec<crypto_domain::strategy_activation::PackageActivation>,
    pub capabilities: Vec<(Option<Symbol>, CapabilityFact)>,
    /// Confirmed 1m bars per symbol (open-time order) with their event ids.
    pub bars: BTreeMap<Symbol, Vec<(EventId, Bar)>>,
    pub marks: BTreeMap<Symbol, Vec<MarkFact>>,
}

impl StepInputs {
    /// The event a symbol's reducers answer for in this step (its first bar; else a digest of the
    /// symbol and the barrier, so a quarantine key always exists).
    pub fn bar_event(&self, symbol: Symbol) -> EventId {
        self.bars
            .get(&symbol)
            .and_then(|bars| bars.first())
            .map(|(id, _)| *id)
            .unwrap_or(EventId(Digest32([0; 32])))
    }
}

/// Point-in-time bound of one event (§5-5 PIT; STRATEGY lookahead S0): the event is available
/// by `decision_at`, a bar closed by it, a mark minute closed by it and its official mark
/// published by it. The step refuses a batch that breaks it (`KernelError::Batch`), so no stage
/// (trigger feed, LSM intrabar, slip and equity, thesis, fills, protection) ever reads a later
/// fact.
fn validate_point_in_time(
    envelope: &EventEnvelope,
    payload: &EventPayload,
    decision_at: Ts,
) -> Result<(), &'static str> {
    if envelope.available_at > decision_at {
        return Err("available after decision_at");
    }
    match payload {
        EventPayload::Bar(bar) => match bar.close_time() {
            Ok(close) if close <= decision_at => Ok(()),
            Ok(_) => Err("bar closes after decision_at"),
            Err(_) => Err("bar has no close time"),
        },
        EventPayload::Mark(fact) => {
            let close = Ts(fact.open_time.0 + crypto_domain::num::Dur::MINUTE.0);
            if close > decision_at {
                Err("mark minute closes after decision_at")
            } else if fact.official.is_some_and(|(_, at)| at > decision_at) {
                Err("official mark published after decision_at")
            } else {
                Ok(())
            }
        }
        EventPayload::PackageActivation(request) => {
            if request.requested_at > envelope.available_at {
                Err("package activation requested after its admission time")
            } else {
                Ok(())
            }
        }
        EventPayload::Operator(_) | EventPayload::Capability(_) => Ok(()),
    }
}

/// The body of `envelope`: present, matching its `payload_hash`, known by `decision_at`.
fn read_checked_body<'p>(
    envelope: &EventEnvelope,
    payloads: &'p StepPayloads,
    decision_at: Ts,
) -> Result<&'p EventPayload, super::KernelError> {
    let refuse = |detail: String| super::KernelError::Batch(detail);
    let id = envelope.event_id.0.to_hex();
    let payload = payloads
        .get(&envelope.event_id)
        .ok_or_else(|| refuse(format!("no body for event {id}")))?;
    if payload.digest()? != envelope.payload_hash {
        return Err(refuse(format!(
            "body of event {id} does not match its payload_hash"
        )));
    }
    validate_point_in_time(envelope, payload, decision_at).map_err(|rule| {
        refuse(format!(
            "event {id} is not known at decision_at {decision_at:?}: {rule}"
        ))
    })?;
    Ok(payload)
}

/// Checks the payload of every envelope and splits the step (module docs).
pub fn sort_step_events(
    batch: &crypto_domain::step::StepBatch,
    payloads: &StepPayloads,
) -> Result<StepInputs, super::KernelError> {
    let refuse = |detail: String| super::KernelError::Batch(detail);
    let mut keyed = Vec::new();
    for envelope in &batch.events {
        let payload = read_checked_body(envelope, payloads, batch.decision_at)?;
        let tf = match payload {
            EventPayload::Bar(bar) => Some(bar.tf),
            _ => None,
        };
        let key = crypto_domain::envelope::TapeOrderKey::new(
            envelope.available_at,
            payload.class(),
            tf,
            envelope.symbol,
            Some(envelope.venue),
            envelope.venue_seq,
            envelope.ingest_seq,
        );
        keyed.push((key, envelope, payload));
    }
    keyed.sort_by(|a, b| a.0.cmp(&b.0).then(a.1.event_id.cmp(&b.1.event_id)));
    let mut inputs = StepInputs::default();
    for (_, envelope, payload) in keyed {
        match (payload, envelope.symbol) {
            (EventPayload::Operator(command), _) => inputs.operators.push(command.clone()),
            (EventPayload::PackageActivation(command), None) => {
                inputs.package_activations.push(command.clone())
            }
            (EventPayload::PackageActivation(_), Some(_)) => {
                return Err(refuse("package activation is process scoped".to_string()));
            }
            (EventPayload::Capability(fact), symbol) => inputs.capabilities.push((symbol, *fact)),
            (EventPayload::Bar(bar), Some(symbol)) => inputs
                .bars
                .entry(symbol)
                .or_default()
                .push((envelope.event_id, bar.clone())),
            (EventPayload::Mark(fact), Some(symbol)) => {
                inputs.marks.entry(symbol).or_default().push(*fact)
            }
            (_, None) => return Err(refuse("a bar or mark event needs a symbol".to_string())),
        }
    }
    for bars in inputs.bars.values_mut() {
        bars.sort_by_key(|(_, bar)| bar.open_time);
    }
    inputs.operators.sort_by_key(|command| command.seq);
    Ok(inputs)
}
