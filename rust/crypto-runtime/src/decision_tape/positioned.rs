//! Exact physical decision-cut anchors; immutable capture rows are outside cut identities.
use crypto_domain::canonical::TaggedHasher;
use crypto_domain::ids::Digest32;
use crypto_store::tape::TapePrefix;
#[cfg(feature = "live")]
use crypto_store::tape::TapeReceipt;

use super::*;

const POSITION_TAG: &str = "crypto.v3.DecisionTapePosition.v1";
mod stream;
pub use stream::PositionedTapeReader;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DecisionTapePosition {
    pub first_seq: u64,
    pub last_seq: u64,
    pub decision_at: Ts,
    pub content_digest: Digest32,
    pub prefix_first_seq: u64,
    pub prefix_digest: Digest32,
}

#[derive(Debug, Clone)]
pub struct PositionedTapeStep {
    pub position: DecisionTapePosition,
    pub step: TapeStep,
}

/// Permission is exposed in original physical order before any following cuts. It is never
/// inferred from a cut and cannot disappear as a generic recorder capture row.
#[derive(Debug, Clone)]
pub enum PositionedTapeItem {
    /// Known captures and leases retain original physical rows for whole-page verification.
    Capture(StoredTapeRecord),
    Admission(PositionedMinuteAdmission),
    Step(PositionedTapeStep),
}

pub fn decode_positioned_items(
    records: &[StoredTapeRecord],
    expected: Option<(u64, u64)>,
    allow_capture: bool,
) -> Result<Vec<PositionedTapeItem>, DecisionTapeError> {
    let mut reader =
        PositionedTapeReader::new(records.iter().cloned().map(Ok), expected, allow_capture)?;
    let mut items = Vec::new();
    while let Some(item) = reader.next_item() {
        items.push(item?);
    }
    Ok(items)
}

/// Verify the complete physical range, then retain each native cut's exact consumed rows.
pub fn decode_positioned_steps(
    records: &[StoredTapeRecord],
    expected: Option<(u64, u64)>,
    allow_capture: bool,
) -> Result<Vec<PositionedTapeStep>, DecisionTapeError> {
    validate_stored_range(records, expected)?;
    let policy = DecisionTapePolicy::default();
    bounds::validate_policy(policy)?;
    let mut cursor = 0;
    let mut previous = None;
    let mut recorder = recorder::RecorderTapeState::default();
    let mut steps = Vec::new();
    let prefix_first_seq = expected.map_or(1, |(first, _)| first);
    let mut prefix = TapePrefix::new(prefix_first_seq).map_err(invalid)?;
    while cursor < records.len() {
        let first = cursor;
        let record = &records[cursor].record;
        cursor += 1;
        if allow_capture && recorder.is_capture_record(record)? {
            let bytes = physical_row_bytes(&records[first], policy)?;
            prefix.append_canonical(&bytes);
            continue;
        }
        let step = if record
            .payload
            .get("version")
            .and_then(serde_json::Value::as_str)
            == Some(DECISION_CHUNK_VERSION)
        {
            // The native chunk decoder sees every physical row, including interleaved raw
            // captures. Its consumed cursor includes the seal and nothing after that seal.
            let mut remaining = records[cursor..].iter().map(|stored| &stored.record);
            let before = remaining.len();
            let step = chunks::decode(record, &mut remaining, policy)?;
            cursor += before - remaining.len();
            step
        } else {
            decode_step(record, policy)?
        };
        recorder.validate_step(&step)?;
        if previous.is_some_and(|at| step.batch.decision_at <= at) {
            return Err(invalid("decision cuts are duplicated or out of order"));
        }
        previous = Some(step.batch.decision_at);
        let consumed = &records[first..cursor];
        let position = DecisionTapePosition {
            first_seq: consumed[0].tape_seq,
            last_seq: consumed[consumed.len() - 1].tape_seq,
            decision_at: step.batch.decision_at,
            content_digest: physical_digest(consumed, policy, &mut prefix)?,
            prefix_first_seq,
            prefix_digest: prefix.digest,
        };
        steps.push(PositionedTapeStep { position, step });
    }
    Ok(steps)
}

fn physical_digest(
    rows: &[StoredTapeRecord],
    policy: DecisionTapePolicy,
    prefix: &mut TapePrefix,
) -> Result<Digest32, DecisionTapeError> {
    let mut hasher = TaggedHasher::new(POSITION_TAG);
    hasher.update(&rows[0].tape_seq.to_le_bytes());
    hasher.update(&rows[rows.len() - 1].tape_seq.to_le_bytes());
    hasher.update(&(rows.len() as u64).to_le_bytes());
    for stored in rows {
        let bytes = physical_row_bytes(stored, policy)?;
        hasher.update(&(bytes.len() as u64).to_le_bytes());
        hasher.update(&bytes);
        prefix.append_canonical(&bytes);
    }
    Ok(Digest32(hasher.finalize()))
}

pub(super) fn physical_row_bytes(
    stored: &StoredTapeRecord,
    policy: DecisionTapePolicy,
) -> Result<Vec<u8>, DecisionTapeError> {
    bounds::record_bytes(&stored.record, policy.max_record_bytes)?;
    crypto_store::tape::physical_row_bytes(stored.tape_seq, &stored.record).map_err(invalid)
}

#[cfg(feature = "live")]
pub(crate) fn position_for_receipt(
    records: &[TapeRecord],
    receipt: TapeReceipt,
    at: Ts,
) -> Result<DecisionTapePosition, DecisionTapeError> {
    let (first, last) = receipt
        .seqs
        .ok_or_else(|| invalid("decision append has no physical rows"))?;
    if first == 0
        || last < first
        || last - first + 1 != records.len() as u64
        || receipt.prefix.first_seq == 0
        || receipt.prefix.first_seq > first
    {
        return Err(invalid("decision receipt physical range differs"));
    }
    let mut hasher = TaggedHasher::new(POSITION_TAG);
    hasher.update(&first.to_le_bytes());
    hasher.update(&last.to_le_bytes());
    hasher.update(&(records.len() as u64).to_le_bytes());
    for (offset, record) in records.iter().enumerate() {
        bounds::record_bytes(record, DecisionTapePolicy::default().max_record_bytes)?;
        let bytes = crypto_store::tape::physical_row_bytes(first + offset as u64, record)
            .map_err(invalid)?;
        hasher.update(&(bytes.len() as u64).to_le_bytes());
        hasher.update(&bytes);
    }
    Ok(DecisionTapePosition {
        first_seq: first,
        last_seq: last,
        decision_at: at,
        content_digest: Digest32(hasher.finalize()),
        prefix_first_seq: receipt.prefix.first_seq,
        prefix_digest: receipt.prefix.digest,
    })
}
