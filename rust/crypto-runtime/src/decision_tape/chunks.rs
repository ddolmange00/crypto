//! Ordered event/body chunks, committed only by their final barrier/count/content seal.
use crypto_domain::canonical::{TaggedHasher, encode_canonical};
use crypto_domain::ids::Digest32;
use crypto_domain::step::{BarrierClosed, StepBatchFields};

use super::*;

pub const DECISION_CHUNK_VERSION: &str = "crypto.v3.DecisionCutChunk.v2";
pub const DECISION_SEAL_VERSION: &str = "crypto.v3.DecisionCutSeal.v2";
pub(super) const QUOTE_SEAL_VERSION: &str = "crypto.v3.DecisionCutSeal.v3";
/// Digest of canonical JSON `[barrier, [{body, envelope}, ...]]`, independent of chunk sizes.
pub const DECISION_CONTENT_TAG: &str = "crypto.v3.DecisionCutContent.v2";

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct EventPair {
    envelope: EventEnvelope,
    body: EventPayload,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Chunk {
    version: String,
    cut_digest: Digest32,
    decision_at: Ts,
    chunk_index: usize,
    first_event: usize,
    events: Vec<EventPair>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Seal {
    version: String,
    cut_digest: Digest32,
    barrier: BarrierClosed,
    total_events: usize,
    total_chunks: usize,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    execution: Option<crate::kernel::position_resume::QuoteExecution>,
}

struct ContentHasher {
    hasher: TaggedHasher,
    events: usize,
}

impl ContentHasher {
    fn new(barrier: &BarrierClosed) -> Result<Self, DecisionTapeError> {
        let mut hasher = TaggedHasher::new(DECISION_CONTENT_TAG);
        hasher.update(b"[");
        hasher.update(
            &encode_canonical(&serde_json::to_value(barrier).map_err(invalid)?).map_err(invalid)?,
        );
        hasher.update(b",[");
        Ok(Self { hasher, events: 0 })
    }
    fn append(&mut self, pair: &EventPair) -> Result<(), DecisionTapeError> {
        if self.events > 0 {
            self.hasher.update(b",");
        }
        self.hasher.update(&pair_bytes(pair)?);
        self.events += 1;
        Ok(())
    }
    fn finish(
        mut self,
        execution: Option<&crate::kernel::position_resume::QuoteExecution>,
    ) -> Result<Digest32, DecisionTapeError> {
        self.hasher.update(b"]");
        if let Some(execution) = execution {
            self.hasher.update(b",");
            self.hasher.update(
                &encode_canonical(&serde_json::to_value(execution).map_err(invalid)?)
                    .map_err(invalid)?,
            );
        }
        self.hasher.update(b"]");
        Ok(Digest32(self.hasher.finalize()))
    }
}

fn pair_bytes(pair: &EventPair) -> Result<Vec<u8>, DecisionTapeError> {
    encode_canonical(&serde_json::to_value(pair).map_err(invalid)?).map_err(invalid)
}

pub(super) fn prepare_pairs(
    step: &TapeStep,
    policy: DecisionTapePolicy,
) -> Result<Vec<(EventPair, usize)>, DecisionTapeError> {
    #[derive(Serialize)]
    struct BorrowedPair<'a> {
        envelope: &'a EventEnvelope,
        body: &'a EventPayload,
    }
    bounds::preflight(&step.batch.barrier, policy.max_record_bytes)?;
    let mut pairs = Vec::new();
    let mut total = 0;
    for envelope in &step.batch.events {
        let body = step
            .payloads
            .get(&envelope.event_id)
            .ok_or_else(|| invalid("event has no typed body"))?;
        bounds::preflight(&BorrowedPair { envelope, body }, policy.max_record_bytes)?;
        let pair = EventPair {
            envelope: envelope.clone(),
            body: body.clone(),
        };
        let bytes = pair_bytes(&pair)?.len();
        bounds::add_bytes(&mut total, bytes, policy.max_cut_bytes)?;
        pairs.push((pair, bytes));
    }
    Ok(pairs)
}

pub(super) fn encode(
    step: &TapeStep,
    pairs: Vec<(EventPair, usize)>,
    policy: DecisionTapePolicy,
) -> Result<Vec<TapeRecord>, DecisionTapeError> {
    let mut hasher = ContentHasher::new(&step.batch.barrier)?;
    for (pair, _) in &pairs {
        hasher.append(pair)?;
    }
    let cut_digest = hasher.finish(step.execution.as_ref())?;
    let mut pairs = pairs.into_iter().peekable();
    let mut records = Vec::new();
    let mut first_event = 0;
    let mut total_bytes = 0;
    while pairs.peek().is_some() {
        if records.len() + 1 >= policy.max_records_per_cut {
            return Err(invalid("cut chunks plus seal exceed max_records_per_cut"));
        }
        let mut chunk = Chunk {
            version: DECISION_CHUNK_VERSION.to_string(),
            cut_digest,
            decision_at: step.batch.decision_at,
            chunk_index: records.len(),
            first_event,
            events: Vec::new(),
        };
        // Empty-array overhead is constant for this chunk. Adding items changes only their
        // canonical bytes and commas; the outer digests always have fixed-width hex encoding.
        let header = build_typed_record(&chunk, chunk.decision_at, DECISION_CHUNK_VERSION)?;
        let mut bytes = bounds::record_bytes(&header, policy.max_record_bytes)?;
        while let Some((_, pair_bytes)) = pairs.peek() {
            let added = *pair_bytes + usize::from(!chunk.events.is_empty());
            if bytes
                .checked_add(added)
                .is_none_or(|sum| sum > policy.max_record_bytes)
            {
                break;
            }
            let (pair, _) = pairs
                .next()
                .ok_or_else(|| invalid("missing prepared event"))?;
            bytes += added;
            chunk.events.push(pair);
        }
        if chunk.events.is_empty() {
            return Err(invalid("event with chunk envelope exceeds record limit"));
        }
        first_event += chunk.events.len();
        let record = build_typed_record(&chunk, chunk.decision_at, DECISION_CHUNK_VERSION)?;
        let actual = bounds::record_bytes(&record, policy.max_record_bytes)?;
        if actual != bytes {
            return Err(invalid("chunk canonical size accounting mismatch"));
        }
        bounds::add_bytes(&mut total_bytes, actual, policy.max_cut_bytes)?;
        records.push(record);
    }
    if records.is_empty() || records.len() >= policy.max_records_per_cut {
        return Err(invalid(
            "empty multi-record cut or no capacity for final seal",
        ));
    }
    let seal = Seal {
        version: if step.execution.is_some() {
            QUOTE_SEAL_VERSION
        } else {
            DECISION_SEAL_VERSION
        }
        .to_string(),
        cut_digest,
        barrier: step.batch.barrier.clone(),
        total_events: first_event,
        total_chunks: records.len(),
        execution: step.execution.clone(),
    };
    let record = build_typed_record(&seal, step.batch.decision_at, &seal.version)?;
    bounds::add_bytes(
        &mut total_bytes,
        bounds::record_bytes(&record, policy.max_record_bytes)?,
        policy.max_cut_bytes,
    )?;
    records.push(record);
    Ok(records)
}

pub(super) fn decode<'a>(
    first: &'a TapeRecord,
    records: &mut impl Iterator<Item = &'a TapeRecord>,
    policy: DecisionTapePolicy,
) -> Result<TapeStep, DecisionTapeError> {
    let mut events = Vec::new();
    let mut payloads = StepPayloads::new();
    let mut total_bytes = 0;
    let mut chunks = 0;
    let mut digest = None;
    let mut at = None;
    let mut current = first;
    loop {
        if chunks + 1 >= policy.max_records_per_cut {
            return Err(invalid("cut chunks plus seal exceed max_records_per_cut"));
        }
        bounds::add_bytes(
            &mut total_bytes,
            bounds::record_bytes(current, policy.max_record_bytes)?,
            policy.max_cut_bytes,
        )?;
        let chunk: Chunk = serde_json::from_value(current.payload.clone()).map_err(invalid)?;
        if chunk.version != DECISION_CHUNK_VERSION
            || chunk.chunk_index != chunks
            || chunk.first_event != events.len()
            || chunk.events.is_empty()
            || digest.is_some_and(|value| value != chunk.cut_digest)
            || at.is_some_and(|value| value != chunk.decision_at)
            || build_typed_record(&chunk, chunk.decision_at, DECISION_CHUNK_VERSION)? != *current
        {
            return Err(invalid(
                "chunk order, cut identity, canonical envelope or digest mismatch",
            ));
        }
        digest = Some(chunk.cut_digest);
        at = Some(chunk.decision_at);
        for pair in chunk.events {
            validate_event(&pair.envelope, &pair.body, chunk.decision_at)?;
            if payloads.insert(pair.envelope.event_id, pair.body).is_some() {
                return Err(invalid("chunk contains duplicate event ids"));
            }
            events.push(pair.envelope);
        }
        chunks += 1;
        current = records
            .next()
            .ok_or_else(|| invalid("cut is missing its final seal"))?;
        if !matches!(
            current
                .payload
                .get("version")
                .and_then(serde_json::Value::as_str),
            Some(DECISION_SEAL_VERSION | QUOTE_SEAL_VERSION)
        ) {
            continue;
        }
        bounds::add_bytes(
            &mut total_bytes,
            bounds::record_bytes(current, policy.max_record_bytes)?,
            policy.max_cut_bytes,
        )?;
        let seal: Seal = serde_json::from_value(current.payload.clone()).map_err(invalid)?;
        if Some(seal.cut_digest) != digest
            || Some(seal.barrier.closed_at) != at
            || seal.total_events != events.len()
            || seal.total_chunks != chunks
            || seal.version
                != if seal.execution.is_some() {
                    QUOTE_SEAL_VERSION
                } else {
                    DECISION_SEAL_VERSION
                }
            || build_typed_record(&seal, seal.barrier.closed_at, &seal.version)? != *current
        {
            return Err(invalid(
                "cut seal counts, barrier, identity or canonical digest mismatch",
            ));
        }
        let batch = StepBatch::try_from(StepBatchFields {
            decision_at: seal.barrier.closed_at,
            boundary: seal.barrier.boundary,
            events,
            barrier: seal.barrier,
        })
        .map_err(invalid)?;
        let step = TapeStep {
            batch,
            payloads,
            execution: seal.execution,
        };
        validate_step(&step)?;
        let mut hasher = ContentHasher::new(&step.batch.barrier)?;
        for envelope in &step.batch.events {
            let body = step
                .payloads
                .get(&envelope.event_id)
                .ok_or_else(|| invalid("decoded event has no typed body"))?;
            hasher.append(&EventPair {
                envelope: envelope.clone(),
                body: body.clone(),
            })?;
        }
        if hasher.finish(step.execution.as_ref())? != seal.cut_digest {
            return Err(invalid("whole cut content digest mismatch"));
        }
        return Ok(step);
    }
}
