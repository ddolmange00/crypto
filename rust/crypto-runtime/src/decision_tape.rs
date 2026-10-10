//! Bounded write-ahead records per exact kernel decision cut (ARCHITECTURE §5-5).
//!
//! R11 ClockTick records bind original event order, typed bodies and recorded barrier. Small
//! cuts use one v1 record; larger cuts end with a whole-content seal. These records are metadata,
//! not extra kernel inputs. The caller appends all rows in one existing `TapeWriter` append
//! before applying the step; this codec owns no IO.
use std::collections::BTreeSet;

use crypto_domain::capability::CapabilityState;
use crypto_domain::envelope::{EventClass, EventEnvelope, Provenance, StreamId, TapeOrderKey};
use crypto_domain::ids::{EventId, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::step::StepBatch;
use crypto_domain::symbol::Venue;
use crypto_store::tape::{StoredTapeRecord, TapePolicy, TapeRecord};
use serde::{Deserialize, Serialize};

use crate::kernel::event::{EVENT_ID_TAG, EventPayload, StepPayloads, sort_step_events};
use crate::replay::kernel_run::TapeStep;
use crate::replay::market_input::MarketFact;

mod bounds;
mod chunks;
mod minute_admission;
mod positioned;
#[cfg(feature = "live")]
pub(crate) use positioned::position_for_receipt;
mod recorder;
mod worker_lifecycle;
pub use minute_admission::{
    MINUTE_ADMISSION_MAX_BYTES, MINUTE_ADMISSION_VERSION, MinuteAdmission,
    MinuteAdmissionDirective, MinuteAdmissionReceipt, PositionedMinuteAdmission,
    decode_minute_admission, decode_stored_minute_admission, encode_minute_admission,
    minute_admission_for_receipt,
};
pub use positioned::{
    DecisionTapePosition, PositionedTapeItem, PositionedTapeReader, PositionedTapeStep,
    decode_positioned_items, decode_positioned_steps,
};
pub use recorder::decode_recorder_steps;
pub use worker_lifecycle::{
    WORKER_FAULT_MAX_BYTES, WORKER_FAULT_VERSION, WorkerFaultOwner, WorkerFaultRecord,
    WorkerTermination, decode_worker_fault, encode_worker_fault,
};

pub const DECISION_CUT_VERSION: &str = "crypto.v3.DecisionCut.v1";
pub const QUOTE_CUT_VERSION: &str = "crypto.v3.DecisionCut.v3";
pub const DECISION_CUT_ID_TAG: &str = "crypto.v3.DecisionCutId.v1";
pub use chunks::{DECISION_CHUNK_VERSION, DECISION_CONTENT_TAG, DECISION_SEAL_VERSION};

/// One cut is one atomic writer append. Bounds reuse Tape's declared record/append limits;
/// the total byte ceiling includes every outer envelope, chunk header and final seal.
#[derive(Debug, Clone, Copy)]
pub struct DecisionTapePolicy {
    pub max_record_bytes: usize,
    pub max_records_per_cut: usize,
    pub max_cut_bytes: usize,
}

impl Default for DecisionTapePolicy {
    fn default() -> Self {
        let tape = TapePolicy::default();
        Self {
            max_record_bytes: tape.max_record_bytes,
            max_records_per_cut: tape.max_records_per_append,
            max_cut_bytes: tape.max_record_bytes * tape.max_records_per_append,
        }
    }
}

#[derive(Debug, thiserror::Error)]
#[error("decision Tape: {0}")]
pub struct DecisionTapeError(String);

fn invalid(detail: impl ToString) -> DecisionTapeError {
    DecisionTapeError(detail.to_string())
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct EventBody {
    event_id: EventId,
    body: EventPayload,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct DecisionCut {
    version: String,
    batch: StepBatch,
    bodies: Vec<EventBody>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    execution: Option<crate::kernel::position_resume::QuoteExecution>,
}

/// Small cuts retain their original v1 bytes. Large cuts return ordered chunks followed by
/// one seal; the caller must pass the entire returned vector to a single TapeWriter append.
pub fn encode_step(step: &TapeStep) -> Result<Vec<TapeRecord>, DecisionTapeError> {
    encode_step_with_policy(step, DecisionTapePolicy::default())
}

pub fn encode_step_with_policy(
    step: &TapeStep,
    policy: DecisionTapePolicy,
) -> Result<Vec<TapeRecord>, DecisionTapeError> {
    bounds::validate_policy(policy)?;
    let pairs = chunks::prepare_pairs(step, policy)?;
    validate_step(step)?;
    // Pair bytes are a lower bound on v1 bytes. Avoid materializing a whole large v1 cut.
    if pairs.iter().map(|(_, bytes)| *bytes).sum::<usize>() > policy.max_record_bytes {
        return chunks::encode(step, pairs, policy);
    }
    let bodies = step
        .batch
        .events
        .iter()
        .map(|event| {
            step.payloads
                .get(&event.event_id)
                .cloned()
                .map(|body| EventBody {
                    event_id: event.event_id,
                    body,
                })
                .ok_or_else(|| invalid("event has no typed body"))
        })
        .collect::<Result<Vec<_>, _>>()?;
    let cut = DecisionCut {
        version: if step.execution.is_some() {
            QUOTE_CUT_VERSION
        } else {
            DECISION_CUT_VERSION
        }
        .to_string(),
        batch: step.batch.clone(),
        bodies,
        execution: step.execution.clone(),
    };
    let record = build_record(&cut)?;
    if bounds::record_bytes(&record, policy.max_cut_bytes.min(policy.max_record_bytes)).is_ok() {
        return Ok(vec![record]);
    }
    chunks::encode(step, pairs, policy)
}

/// Decode in consumed order. Strictly increasing decision times reject reordered/extra cuts.
/// To detect an absent *whole* cut, use `decode_stored_steps` with its expected sequence range.
pub fn decode_steps(records: &[TapeRecord]) -> Result<Vec<TapeStep>, DecisionTapeError> {
    decode_steps_with_policy(records, DecisionTapePolicy::default())
}

pub fn decode_steps_with_policy(
    records: &[TapeRecord],
    policy: DecisionTapePolicy,
) -> Result<Vec<TapeStep>, DecisionTapeError> {
    decode_records(records.iter(), policy, false)
}

fn decode_records<'a>(
    records: impl Iterator<Item = &'a TapeRecord>,
    policy: DecisionTapePolicy,
    allow_capture: bool,
) -> Result<Vec<TapeStep>, DecisionTapeError> {
    bounds::validate_policy(policy)?;
    let mut records = records.peekable();
    let mut steps = Vec::new();
    let mut previous = None;
    let mut recorder = recorder::RecorderTapeState::default();
    while let Some(record) = records.next() {
        // Skip only outside a cut. The chunk decoder consumes the original iterator, so a
        // capture row interleaved into an atomic decision append cannot disappear here.
        if allow_capture && recorder.is_capture_record(record)? {
            continue;
        }
        let step = if record
            .payload
            .get("version")
            .and_then(serde_json::Value::as_str)
            == Some(DECISION_CHUNK_VERSION)
        {
            chunks::decode(record, &mut records, policy)?
        } else {
            decode_step(record, policy)?
        };
        recorder.validate_step(&step)?;
        if previous.is_some_and(|at| step.batch.decision_at <= at) {
            return Err(invalid("decision cuts are duplicated or out of order"));
        }
        previous = Some(step.batch.decision_at);
        steps.push(step);
    }
    Ok(steps)
}

/// Verify the caller's inclusive expected row range, including missing first/last/full cuts.
/// An empty range is represented by `None` and admits only an empty slice.
pub fn decode_stored_steps(
    records: &[StoredTapeRecord],
    expected: Option<(u64, u64)>,
) -> Result<Vec<TapeStep>, DecisionTapeError> {
    validate_stored_range(records, expected)?;
    decode_records(
        records.iter().map(|stored| &stored.record),
        DecisionTapePolicy::default(),
        false,
    )
}

fn validate_stored_range(
    records: &[StoredTapeRecord],
    expected: Option<(u64, u64)>,
) -> Result<(), DecisionTapeError> {
    match expected {
        None if records.is_empty() => return Ok(()),
        Some((first, last)) if first > 0 && last >= first => {
            let count = last.checked_sub(first).and_then(|n| n.checked_add(1));
            if count != u64::try_from(records.len()).ok() {
                return Err(invalid("decision cut sequence range is incomplete"));
            }
            for (offset, record) in records.iter().enumerate() {
                if record.tape_seq != first + offset as u64 {
                    return Err(invalid("decision cut sequence is missing or out of order"));
                }
            }
        }
        _ => return Err(invalid("invalid expected decision cut sequence range")),
    }
    Ok(())
}

fn decode_step(
    record: &TapeRecord,
    policy: DecisionTapePolicy,
) -> Result<TapeStep, DecisionTapeError> {
    bounds::record_bytes(record, policy.max_record_bytes.min(policy.max_cut_bytes))?;
    let cut: DecisionCut = serde_json::from_value(record.payload.clone()).map_err(invalid)?;
    let version = if cut.execution.is_some() {
        QUOTE_CUT_VERSION
    } else {
        DECISION_CUT_VERSION
    };
    if cut.version != version || build_record(&cut)? != *record {
        return Err(invalid(
            "cut version, canonical body, envelope, key or digest mismatch",
        ));
    }
    if cut.bodies.len() != cut.batch.events.len() {
        return Err(invalid("cut has missing or extra typed bodies"));
    }
    let mut payloads = StepPayloads::new();
    for (body, envelope) in cut.bodies.into_iter().zip(&cut.batch.events) {
        if body.event_id != envelope.event_id || payloads.insert(body.event_id, body.body).is_some()
        {
            return Err(invalid(
                "cut typed bodies are duplicated or out of event order",
            ));
        }
    }
    let step = TapeStep {
        execution: cut.execution,
        batch: cut.batch,
        payloads,
    };
    validate_step(&step)?;
    Ok(step)
}

fn build_record(cut: &DecisionCut) -> Result<TapeRecord, DecisionTapeError> {
    build_typed_record(cut, cut.batch.decision_at, &cut.version)
}

fn build_typed_record<T: Serialize>(
    value: &T,
    at: Ts,
    version: &str,
) -> Result<TapeRecord, DecisionTapeError> {
    let payload = serde_json::to_value(value).map_err(invalid)?;
    let payload_hash = canonical_digest(version, &payload).map_err(invalid)?;
    // The outer clock belongs to the single Binance public-data runtime. Original venues of
    // every input remain in the inner envelopes and participate in the cut digest.
    let venue = Venue::BinanceUm;
    let envelope = EventEnvelope {
        event_id: EventId(
            canonical_digest(DECISION_CUT_ID_TAG, &(venue, at, payload_hash)).map_err(invalid)?,
        ),
        venue,
        symbol: None,
        stream: StreamId::from_registry("R11").ok_or_else(|| invalid("R11 registry missing"))?,
        source_event_time: None,
        received_at: at,
        available_at: at,
        venue_seq: None,
        ingest_seq: None,
        schema_version: 1,
        source_revision: 0,
        payload_hash,
        provenance: Provenance::ADirect,
        quality: CapabilityState::Ready,
        capability_id: None,
    };
    Ok(TapeRecord {
        key: TapeOrderKey::new(
            at,
            EventClass::ClockTick,
            None,
            None,
            Some(venue),
            None,
            None,
        ),
        envelope,
        payload,
    })
}

fn validate_step(step: &TapeStep) -> Result<(), DecisionTapeError> {
    if let Some(execution) = &step.execution {
        execution
            .validate(step.batch.decision_at)
            .map_err(invalid)?;
        if execution.kind == crate::kernel::position_resume::QuoteExecutionKind::Anchor
            && (!step.batch.events.is_empty() || !step.payloads.is_empty())
        {
            return Err(invalid("handoff anchor contains executable inputs"));
        }
        if !step.is_analysis()
            && step.payloads.values().any(|body| {
                !matches!(
                    body,
                    EventPayload::Trade(_)
                        | EventPayload::Operator(_)
                        | EventPayload::InboxAvailability(_)
                        | EventPayload::PackageActivation(_)
                        | EventPayload::RetentionAudit(_)
                        | EventPayload::Capability(_)
                )
            })
        {
            return Err(invalid("quote-only cut contains analysis inputs"));
        }
        for trade in &execution.trades {
            if !step.batch.events.iter().any(|event| event.symbol == Some(trade.symbol)
                && matches!(step.payloads.get(&event.event_id), Some(EventPayload::Trade(fact)) if fact.price == trade.price && fact.trade_time == trade.source_at)) {
                return Err(invalid("current trade differs from its recorded source"));
            }
        }
    }
    if step.batch.events.len() != step.payloads.len() {
        return Err(invalid("step has missing or extra typed bodies"));
    }
    let mut seen = BTreeSet::new();
    for envelope in &step.batch.events {
        if !seen.insert(envelope.event_id) {
            return Err(invalid("step has duplicate event ids"));
        }
        let payload = step
            .payloads
            .get(&envelope.event_id)
            .ok_or_else(|| invalid("step event has no typed body"))?;
        validate_event(envelope, payload, step.batch.decision_at)?;
    }
    sort_step_events(&step.batch, &step.payloads).map_err(invalid)?;
    Ok(())
}

fn validate_event(
    envelope: &EventEnvelope,
    payload: &EventPayload,
    decision_at: Ts,
) -> Result<(), DecisionTapeError> {
    let stream = match payload {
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
    };
    let digest = payload.digest().map_err(invalid)?;
    let id = EventId(
        canonical_digest(
            EVENT_ID_TAG,
            &(
                stream,
                envelope.symbol,
                envelope.available_at,
                envelope.ingest_seq,
                digest,
            ),
        )
        .map_err(invalid)?,
    );
    if envelope.stream.as_str() != stream
        || envelope.payload_hash != digest
        || envelope.event_id != id
    {
        return Err(invalid(
            "typed event stream, payload digest or event id mismatch",
        ));
    }
    if envelope.received_at > envelope.available_at
        || envelope.available_at > decision_at
        || envelope
            .source_event_time
            .is_some_and(|at| at > envelope.received_at)
    {
        return Err(invalid(
            "event receipt/source/availability is not point-in-time",
        ));
    }
    let market = match payload {
        EventPayload::Funding(funding) => {
            funding.validate(envelope, decision_at).map_err(invalid)?;
            None
        }
        EventPayload::Positioning(fact) => {
            fact.validate(envelope, decision_at).map_err(invalid)?;
            None
        }
        EventPayload::TradeMinute(fact) => {
            fact.validate(envelope, decision_at).map_err(invalid)?;
            None
        }
        EventPayload::Liquidation(fact) => {
            fact.validate(envelope, decision_at).map_err(invalid)?;
            None
        }
        EventPayload::Book(book) => Some(MarketFact::Book(book.clone())),
        EventPayload::Trade(trade) => Some(MarketFact::Trade(*trade)),
        EventPayload::Operator(command) if command.requested_at_us > envelope.available_at => {
            return Err(invalid("operator request is after admission"));
        }
        EventPayload::Mark(mark)
            if mark
                .open_time
                .0
                .checked_add(crypto_domain::num::Dur::MINUTE.0)
                .is_none() =>
        {
            return Err(invalid("mark close time overflows"));
        }
        _ => None,
    };
    if market.is_some_and(|fact| {
        envelope.symbol.is_none() || !fact.validate_point_in_time(envelope, decision_at)
    }) {
        return Err(invalid("market event identity is not point-in-time"));
    }
    Ok(())
}
