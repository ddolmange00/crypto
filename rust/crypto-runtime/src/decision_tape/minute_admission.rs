//! Typed R11 permission, anchored before its physical row. This is never a decision input.
use crypto_domain::fingerprint::RunKey;
use crypto_domain::ids::Digest32;
use crypto_domain::num::Dur;
use crypto_domain::time::Tf;
use crypto_store::tape::{TapePrefix, TapeReceipt};

use super::*;

pub const MINUTE_ADMISSION_VERSION: &str = "crypto.v3.MinuteAdmission.v1";
/// Fixed metadata only: no pages, symbols, provider text or dynamically growing collections.
pub const MINUTE_ADMISSION_MAX_BYTES: usize = 8 * 1024;
const MAX_MINUTE_ROWS: u16 = 1500;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", deny_unknown_fields)]
pub enum MinuteAdmissionDirective {
    Range {
        start: Ts,
        end: Ts,
        limit: u16,
        authorized_at: Ts,
    },
    Finished {
        through: Ts,
    },
}

/// Permission applies to the fixed CORE5 public Binance minute sources. Run, holdout and
/// confirmed native ownership are checked by the recovery/session owner, never inferred here.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MinuteAdmission {
    pub version: String,
    pub run_key: RunKey,
    pub genesis_at: Ts,
    pub last_cut: Option<DecisionTapePosition>,
    pub confirmed_through: Ts,
    pub chain_count: u64,
    pub chain_head: Digest32,
    pub holdout_head: Digest32,
    pub before_tape_seq: u64,
    pub before: TapePrefix,
    pub ingest_seq: u64,
    pub observed_at: Ts,
    pub directive: MinuteAdmissionDirective,
}

impl MinuteAdmission {
    pub fn validate(&self) -> Result<(), DecisionTapeError> {
        let integer_max = i64::MAX as u64;
        let closed = Tf::M1.bar_open(self.observed_at).map_err(invalid)?;
        if self.version != MINUTE_ADMISSION_VERSION
            || self.observed_at.0 < 0
            || self.genesis_at.0 < 0
            || self.genesis_at > self.observed_at
            || !Tf::M1.is_bar_open(self.genesis_at).map_err(invalid)?
            || self.confirmed_through.0 < 0
            || self.confirmed_through > closed
            || !Tf::M1
                .is_bar_open(self.confirmed_through)
                .map_err(invalid)?
            || self.before_tape_seq >= integer_max
            || self.chain_count > integer_max
            || self.ingest_seq >= integer_max
            || self.before.first_seq == 0
            || self.before.first_seq > self.before_tape_seq + 1
        {
            return Err(invalid(
                "minute admission version, cursor, time or integer bounds differ",
            ));
        }
        if let Some(cut) = &self.last_cut {
            if cut.first_seq == 0
                || cut.first_seq < self.before.first_seq
                || cut.last_seq < cut.first_seq
                || cut.last_seq > self.before_tape_seq
                || cut.prefix_first_seq != self.before.first_seq
                || cut.decision_at < self.genesis_at
                || cut.decision_at > self.observed_at
            {
                return Err(invalid(
                    "minute admission last cut is outside its original prefix or time",
                ));
            }
        } else if self.confirmed_through != self.genesis_at
            && self
                .confirmed_through
                .checked_add(Dur::MINUTE)
                .map_err(invalid)?
                != self.genesis_at
        {
            return Err(invalid("minute admission has no exact original seed tail"));
        }
        match self.directive {
            MinuteAdmissionDirective::Range {
                start,
                end,
                limit,
                authorized_at,
            } => {
                let span = end
                    .0
                    .checked_sub(start.0)
                    .ok_or_else(|| invalid("minute admission range overflows"))?;
                if start != self.confirmed_through
                    || !Tf::M1.is_bar_open(end).map_err(invalid)?
                    || span <= 0
                    || !(1..=MAX_MINUTE_ROWS).contains(&limit)
                    || span / Dur::MINUTE.0 > i64::from(limit)
                    || authorized_at != self.observed_at
                    || end > closed
                {
                    return Err(invalid(
                        "minute admission range differs from exact authorization observation",
                    ));
                }
            }
            MinuteAdmissionDirective::Finished { through } => {
                if through != self.confirmed_through || through != closed {
                    return Err(invalid(
                        "minute admission finish is not the actual current confirmed minute",
                    ));
                }
            }
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MinuteAdmissionReceipt {
    pub tape_sequence: u64,
    pub prefix_digest: Digest32,
    pub admission_digest: Digest32,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PositionedMinuteAdmission {
    pub admission: MinuteAdmission,
    pub receipt: MinuteAdmissionReceipt,
}

pub fn encode_minute_admission(
    admission: &MinuteAdmission,
) -> Result<TapeRecord, DecisionTapeError> {
    bounds::preflight(admission, MINUTE_ADMISSION_MAX_BYTES)?;
    admission.validate()?;
    let mut record =
        build_typed_record(admission, admission.observed_at, MINUTE_ADMISSION_VERSION)?;
    record.envelope.ingest_seq = Some(admission.ingest_seq);
    record.key = TapeOrderKey::new(
        admission.observed_at,
        EventClass::ClockTick,
        None,
        None,
        Some(Venue::BinanceUm),
        None,
        Some(admission.ingest_seq),
    );
    bounds::record_bytes(&record, MINUTE_ADMISSION_MAX_BYTES)?;
    Ok(record)
}

/// Checks the canonical outer R11 record. Physical prefix and durable lease need the stored
/// reader below; a canonical payload alone cannot manufacture an admission receipt.
pub fn decode_minute_admission(
    record: &TapeRecord,
) -> Result<Option<MinuteAdmission>, DecisionTapeError> {
    let version = record
        .payload
        .get("version")
        .and_then(serde_json::Value::as_str);
    if version != Some(MINUTE_ADMISSION_VERSION) {
        if version.is_some_and(|v| v.starts_with("crypto.v3.MinuteAdmission.")) {
            return Err(invalid("unsupported minute admission version"));
        }
        return Ok(None);
    }
    bounds::record_bytes(record, MINUTE_ADMISSION_MAX_BYTES)?;
    let admission = MinuteAdmission::deserialize(&record.payload).map_err(invalid)?;
    if encode_minute_admission(&admission)? != *record {
        return Err(invalid(
            "minute admission canonical payload, envelope, key or digest differs",
        ));
    }
    Ok(Some(admission))
}

pub fn decode_stored_minute_admission(
    stored: &StoredTapeRecord,
    before_tape_seq: u64,
    before: TapePrefix,
) -> Result<Option<PositionedMinuteAdmission>, DecisionTapeError> {
    let Some(admission) = decode_minute_admission(&stored.record)? else {
        return Ok(None);
    };
    if admission.before_tape_seq != before_tape_seq
        || admission.before != before
        || before_tape_seq.checked_add(1) != Some(stored.tape_seq)
    {
        return Err(invalid(
            "minute admission original pre-row sequence or physical prefix differs",
        ));
    }
    let mut after = before;
    after.append_canonical(&positioned::physical_row_bytes(
        stored,
        DecisionTapePolicy::default(),
    )?);
    Ok(Some(PositionedMinuteAdmission {
        admission,
        receipt: MinuteAdmissionReceipt {
            tape_sequence: stored.tape_seq,
            prefix_digest: after.digest,
            admission_digest: stored.record.envelope.payload_hash,
        },
    }))
}

/// Bind the same metadata to the real single-row append acknowledgement, before publication.
pub fn minute_admission_for_receipt(
    record: &TapeRecord,
    receipt: TapeReceipt,
) -> Result<PositionedMinuteAdmission, DecisionTapeError> {
    let admission = decode_minute_admission(record)?
        .ok_or_else(|| invalid("append is not a minute admission"))?;
    let seq = admission
        .before_tape_seq
        .checked_add(1)
        .ok_or_else(|| invalid("minute admission physical sequence exhausted"))?;
    if receipt.seqs != Some((seq, seq)) {
        return Err(invalid(
            "minute admission append receipt is not its exact single row",
        ));
    }
    let positioned = decode_stored_minute_admission(
        &StoredTapeRecord {
            tape_seq: seq,
            record: record.clone(),
        },
        admission.before_tape_seq,
        admission.before,
    )?
    .ok_or_else(|| invalid("minute admission append metadata missing"))?;
    if receipt.prefix.first_seq != admission.before.first_seq
        || receipt.prefix.digest != positioned.receipt.prefix_digest
    {
        return Err(invalid(
            "minute admission append receipt physical prefix differs",
        ));
    }
    Ok(positioned)
}
