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
//! `crypto_shadow::protection::MarkMinute`), and bounded PIT Book/Trade facts (both Book class).
use std::collections::BTreeMap;
mod funding;
pub use funding::{FundingEvent, FundingFact};
mod positioning;
pub use positioning::{PositioningEvent, PositioningFact};
mod liquidation;
pub use liquidation::{LiquidationEvent, LiquidationFact};
mod trade_minute;
pub use trade_minute::{TradeMinuteEvent, TradeMinuteFact, TradeMinuteIds, TradeMinuteStatsFact};

pub use crate::replay::market_input::{BookFact, BookSource, TradeFact};
use crate::replay::market_input::{MarketEvent, MarketFact};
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

/// Local readonly inbox health, recorded with its observation receipt. Recovery cannot clear kill.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InboxAvailability {
    pub readable: bool,
    pub reason: String,
}

/// The body of one Tape event (module docs).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EventPayload {
    Operator(OperatorCommand),
    InboxAvailability(InboxAvailability),
    PackageActivation(crypto_domain::strategy_activation::PackageActivation),
    RetentionAudit(crypto_store::retention::RetentionAuditFact),
    Capability(CapabilityFact),
    Bar(Bar),
    Mark(MarkFact),
    Book(BookFact),
    Trade(TradeFact),
    TradeMinute(TradeMinuteFact),
    Funding(FundingFact),
    Positioning(PositioningFact),
    Liquidation(LiquidationFact),
}

impl EventPayload {
    /// Tape class of the body (§5-5 `class_rank`).
    pub fn class(&self) -> EventClass {
        match self {
            EventPayload::Operator(_)
            | EventPayload::InboxAvailability(_)
            | EventPayload::PackageActivation(_) => EventClass::AuthorityChanged,
            EventPayload::Capability(_) => EventClass::Capability,
            EventPayload::RetentionAudit(_) => EventClass::ClockTick,
            EventPayload::Bar(_) => EventClass::Bar,
            EventPayload::Mark(_) => EventClass::Mark,
            EventPayload::Book(_) | EventPayload::Trade(_) => EventClass::Book,
            EventPayload::TradeMinute(_) => EventClass::Deriv,
            EventPayload::Funding(_) | EventPayload::Positioning(_) => EventClass::Deriv,
            EventPayload::Liquidation(LiquidationFact::Minute { .. }) => EventClass::Bar,
            EventPayload::Liquidation(_) => EventClass::Deriv,
        }
    }

    /// Registry stream of the body (§3-3).
    fn stream_id(&self) -> &'static str {
        match self {
            EventPayload::Operator(_)
            | EventPayload::InboxAvailability(_)
            | EventPayload::PackageActivation(_)
            | EventPayload::RetentionAudit(_)
            | EventPayload::Capability(_) => "R11",
            EventPayload::Bar(_) => "R1",
            EventPayload::Mark(_) => "R3",
            EventPayload::Book(_) => "R7",
            EventPayload::Trade(_) | EventPayload::TradeMinute(_) => "R9",
            EventPayload::Funding(_) => "R4",
            EventPayload::Positioning(_) => "R12",
            EventPayload::Liquidation(fact) => fact.stream(),
        }
    }

    pub fn digest(&self) -> Result<Digest32, crypto_domain::error::ContractError> {
        canonical_digest(PAYLOAD_TAG, self)
    }

    pub fn tf(&self) -> Option<crypto_domain::time::Tf> {
        match self {
            Self::Bar(bar) => Some(bar.tf),
            Self::Liquidation(LiquidationFact::Minute { .. }) => Some(crypto_domain::time::Tf::M1),
            _ => None,
        }
    }

    fn market_fact(&self) -> Option<MarketFact> {
        match self {
            Self::Book(b) => Some(MarketFact::Book(b.clone())),
            Self::Trade(t) => Some(MarketFact::Trade(*t)),
            _ => None,
        }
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
    let market = payload.market_fact();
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
        source_event_time: market
            .as_ref()
            .map(MarketFact::source_time)
            .or(facts.source_event_time),
        received_at: match payload {
            EventPayload::Funding(funding) => funding.received_at,
            EventPayload::Positioning(fact) => fact.received_at,
            EventPayload::Liquidation(fact) => fact.received_at(),
            EventPayload::TradeMinute(fact) => fact.available_at,
            _ => market
                .as_ref()
                .map_or(facts.available_at, MarketFact::received_at),
        },
        available_at: facts.available_at,
        venue_seq: market.as_ref().map(MarketFact::id),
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
    /// Original economic barrier, distinct from the actual receipt/dequeue decision cut.
    pub boundary: Option<Ts>,
    pub operators: Vec<OperatorCommand>,
    pub inbox: Vec<InboxAvailability>,
    /// Original Tape order across commands and health, including the observation instant.
    pub authority: Vec<(Ts, EventPayload)>,
    pub package_activations: Vec<crypto_domain::strategy_activation::PackageActivation>,
    pub retention_audits: Vec<crypto_store::retention::RetentionAuditFact>,
    pub capabilities: Vec<(Option<Symbol>, CapabilityFact)>,
    /// Confirmed 1m bars per symbol (open-time order) with their event ids.
    pub bars: BTreeMap<Symbol, Vec<(EventId, Bar)>>,
    pub marks: BTreeMap<Symbol, Vec<MarkFact>>,
    pub market: Vec<MarketEvent>,
    pub funding: Vec<FundingEvent>,
    pub positioning: Vec<PositioningEvent>,
    pub liquidation: Vec<LiquidationEvent>,
    pub trade_minutes: Vec<TradeMinuteEvent>,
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
        EventPayload::Operator(command) => {
            if envelope.symbol.is_some() || command.requested_at_us > envelope.available_at {
                Err("operator command source/time differs")
            } else {
                Ok(())
            }
        }
        EventPayload::InboxAvailability(fact) => {
            if envelope.symbol.is_some() || fact.reason.is_empty() || fact.reason.len() > 256 {
                Err("inbox observation scope/reason differs")
            } else {
                Ok(())
            }
        }
        EventPayload::Capability(_) => Ok(()),
        EventPayload::RetentionAudit(fact) => {
            if envelope.symbol.is_some()
                || envelope.source_event_time != Some(fact.source_time()?)
                || envelope.received_at != envelope.available_at
            {
                Err("retention audit source/scope differs")
            } else {
                fact.next_cursor(envelope.available_at).map(|_| ())
            }
        }
        EventPayload::Funding(fact) => fact.validate(envelope, decision_at),
        EventPayload::Positioning(fact) => fact.validate(envelope, decision_at),
        EventPayload::Liquidation(fact) => fact.validate(envelope, decision_at),
        EventPayload::TradeMinute(fact) => fact.validate(envelope, decision_at),
        EventPayload::Book(_) | EventPayload::Trade(_) => {
            if payload
                .market_fact()
                .is_some_and(|f| f.validate_point_in_time(envelope, decision_at))
            {
                Ok(())
            } else {
                Err("market source/receipt/availability identity is not point-in-time")
            }
        }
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
    // Market input failures are capabilities. sort_step_events preserves the rejected
    // identity but never admits its book/prints to a decision reading.
    if payload.market_fact().is_some() {
        return Ok(payload);
    }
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
    let mut inputs = StepInputs {
        boundary: Some(batch.boundary),
        ..StepInputs::default()
    };
    for envelope in &batch.events {
        if matches!(envelope.stream.as_str(), "R7" | "R9")
            && !payloads
                .get(&envelope.event_id)
                .is_some_and(|p| p.market_fact().is_some() || matches!(p, EventPayload::TradeMinute(_)))
        {
            let caps: &[Capability] = if envelope.stream.as_str() == "R9" {
                &[Capability::Trade]
            } else {
                &[Capability::BookTicker, Capability::OrderbookL2]
            };
            inputs.capabilities.extend(caps.iter().map(|capability| {
                (
                    envelope.symbol,
                    CapabilityFact {
                        capability: *capability,
                        state: CapabilityState::Degraded,
                    },
                )
            }));
            continue;
        }
        let payload = read_checked_body(envelope, payloads, batch.decision_at)?;
        let tf = payload.tf();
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
    for (_, envelope, payload) in keyed {
        match (payload, envelope.symbol) {
            (EventPayload::Operator(command), None) => {
                inputs.operators.push(command.clone());
                inputs
                    .authority
                    .push((envelope.available_at, payload.clone()));
            }
            (EventPayload::InboxAvailability(fact), None) => {
                inputs.inbox.push(fact.clone());
                inputs
                    .authority
                    .push((envelope.available_at, payload.clone()));
            }
            (EventPayload::Operator(_) | EventPayload::InboxAvailability(_), Some(_)) => {
                return Err(refuse(
                    "local control observation needs global scope".into(),
                ));
            }
            (EventPayload::PackageActivation(command), None) => {
                inputs.package_activations.push(command.clone())
            }
            (EventPayload::PackageActivation(_), Some(_)) => {
                return Err(refuse("package activation is process scoped".to_string()));
            }
            (EventPayload::RetentionAudit(fact), None) => inputs.retention_audits.push(fact.clone()),
            (EventPayload::RetentionAudit(_), Some(_)) => {
                return Err(refuse("retention audit is process scoped".into()));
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
            (EventPayload::Funding(fact), Some(_)) => inputs.funding.push(FundingEvent {
                envelope: envelope.clone(),
                fact: *fact,
            }),
            (EventPayload::Positioning(fact), Some(_)) => {
                inputs.positioning.push(PositioningEvent {
                    envelope: envelope.clone(),
                    fact: *fact,
                })
            }
            (EventPayload::Liquidation(fact), Some(_)) => {
                inputs.liquidation.push(LiquidationEvent {
                    envelope: envelope.clone(),
                    fact: *fact,
                })
            }
            (EventPayload::TradeMinute(fact), Some(_)) => {
                inputs.trade_minutes.push(TradeMinuteEvent { envelope: envelope.clone(), fact: *fact })
            }
            (EventPayload::Book(_) | EventPayload::Trade(_), _) => {
                if let Some(fact) = payload.market_fact() {
                    inputs.market.push(MarketEvent {
                        envelope: envelope.clone(),
                        fact,
                        valid: envelope.symbol.is_some()
                            && envelope.stream.as_str() == payload.stream_id()
                            && payload
                                .digest()
                                .is_ok_and(|digest| digest == envelope.payload_hash)
                            && validate_point_in_time(envelope, payload, batch.decision_at).is_ok(),
                    });
                }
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
