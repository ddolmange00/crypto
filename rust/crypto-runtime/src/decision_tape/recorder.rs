//! Select exact cuts from the single recorder Tape without hiding gaps or unknown rows.
use crypto_domain::envelope::{EventClass, TapeOrderKey};
use crypto_domain::symbol::Venue;
use crypto_domain::time::Tf;
use crypto_store::tape::{StoredTapeRecord, TapeRecord};

use super::{
    DecisionTapeError, DecisionTapePolicy, decode_records, invalid, validate_stored_range,
};
use crate::replay::kernel_run::TapeStep;

/// Validate every row against the inclusive caller-owned sequence range before decoding cuts.
/// Known raw recorder rows are skipped only between complete cuts; unknown versions/streams,
/// malformed outer metadata, and a raw row interrupting a chunked cut are errors.
/// Raw payload semantics remain the capture normalizer's contract; replay consumes sealed cuts.
pub fn decode_recorder_steps(
    records: &[StoredTapeRecord],
    expected: Option<(u64, u64)>,
) -> Result<Vec<TapeStep>, DecisionTapeError> {
    validate_stored_range(records, expected)?;
    decode_records(
        records.iter().map(|stored| &stored.record),
        DecisionTapePolicy::default(),
        true,
    )
}

#[derive(Default)]
pub(super) struct RecorderTapeState {
    reserved_start: Option<u64>,
    reserved_end: Option<u64>,
}

impl RecorderTapeState {
    pub(super) fn is_capture_record(
        &mut self,
        record: &TapeRecord,
    ) -> Result<bool, DecisionTapeError> {
        self.is_capture_record_checked(record, true)
    }

    /// Suffix captures are physical evidence, never recovered kernel inputs.
    pub(super) fn is_checkpoint_suffix_capture(
        &mut self,
        record: &TapeRecord,
    ) -> Result<bool, DecisionTapeError> {
        self.is_capture_record_checked(record, false)
    }

    fn is_capture_record_checked(
        &mut self,
        record: &TapeRecord,
        check_source_time: bool,
    ) -> Result<bool, DecisionTapeError> {
        if let Some(lease) = crypto_store::tape::decode_ingest_lease(record).map_err(invalid)? {
            if self.reserved_end.is_some_and(|end| lease.first != end) {
                return Err(invalid("recorder ingest reservations are discontinuous"));
            }
            self.reserved_start = Some(lease.first);
            self.reserved_end = Some(lease.end_exclusive);
            return Ok(true);
        }
        if let Some(admission) = super::decode_minute_admission(record)? {
            self.validate_admission(&admission)?;
            return Err(invalid("minute admission requires the positioned item API"));
        }
        if let Some(fault) = super::decode_worker_fault(record)? {
            self.validate_worker_fault(&fault)?;
            return Err(invalid("worker fault requires the positioned item API"));
        }
        let capture = is_raw_capture_record(record, check_source_time)?;
        if capture {
            self.validate_sequence(record.envelope.ingest_seq)?;
        }
        Ok(capture)
    }

    pub(super) fn validate_step(&self, step: &TapeStep) -> Result<(), DecisionTapeError> {
        for event in &step.batch.events {
            self.validate_sequence(event.ingest_seq)?;
        }
        Ok(())
    }

    pub(super) fn validate_admission(
        &self,
        admission: &super::MinuteAdmission,
    ) -> Result<(), DecisionTapeError> {
        if !self
            .reserved_start
            .zip(self.reserved_end)
            .is_some_and(|(start, end)| start <= admission.ingest_seq && admission.ingest_seq < end)
        {
            return Err(invalid(
                "minute admission input lacks its durable ingest reservation",
            ));
        }
        Ok(())
    }

    pub(super) fn validate_worker_fault(
        &self,
        fault: &super::WorkerFaultRecord,
    ) -> Result<(), DecisionTapeError> {
        if !self
            .reserved_start
            .zip(self.reserved_end)
            .is_some_and(|(start, end)| start <= fault.ingest_seq && fault.ingest_seq < end)
        {
            return Err(invalid(
                "worker fault lacks its original durable ingest reservation",
            ));
        }
        Ok(())
    }

    fn validate_sequence(&self, sequence: Option<u64>) -> Result<(), DecisionTapeError> {
        if let (Some(sequence), Some(end)) = (sequence, self.reserved_end)
            && sequence >= end
        {
            return Err(invalid("recorder input exceeds durable ingest reservation"));
        }
        Ok(())
    }
}

fn is_raw_capture_record(
    record: &TapeRecord,
    check_source_time: bool,
) -> Result<bool, DecisionTapeError> {
    if record.payload.get("version").is_some() {
        return Ok(false);
    }
    let (stream, class, tf) = match record.payload.get("kind").and_then(|v| v.as_str()) {
        Some("KLINE_1M") => ("R1", EventClass::Bar, Some(Tf::M1)),
        Some("MARK_SAMPLE") => ("R6", EventClass::Mark, None),
        Some("MARK_KLINE_1M") => ("R3", EventClass::Mark, None),
        Some("OPEN_INTEREST") => ("R5", EventClass::Deriv, None),
        _ => return Err(invalid("unknown recorder Tape record")),
    };
    let envelope = &record.envelope;
    let key = TapeOrderKey::new(
        envelope.available_at,
        class,
        tf,
        envelope.symbol,
        Some(envelope.venue),
        envelope.venue_seq,
        envelope.ingest_seq,
    );
    if envelope.stream.as_str() != stream
        || envelope.venue != Venue::BinanceUm
        || envelope.symbol.is_none()
        || envelope.ingest_seq.is_none()
        || envelope.received_at != envelope.available_at
        || ((check_source_time || stream != "R6")
            && envelope
                .source_event_time
                .is_some_and(|at| at > envelope.received_at))
        || record.key != key
    {
        return Err(invalid("raw recorder Tape identity mismatch"));
    }
    Ok(true)
}
