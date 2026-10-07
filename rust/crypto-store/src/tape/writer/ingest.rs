//! The existing physical Tape owns durable input namespace reservations.
use super::*;
use crate::tape::{IngestLease, build_ingest_lease, decode_ingest_lease};
use crypto_domain::num::Ts;

#[derive(Clone, Copy)]
pub(super) struct IngestLeaseState {
    next: u64,
    end: Option<u64>,
    complete_origin: bool,
    unreserved_prefix: bool,
}

impl IngestLeaseState {
    pub(super) fn new(complete_origin: bool) -> Self {
        Self {
            next: 0,
            end: None,
            complete_origin,
            unreserved_prefix: false,
        }
    }

    pub(super) fn observe(&mut self, record: &TapeRecord) -> Result<(), TapeError> {
        if let Some(lease) = decode_ingest_lease(record)? {
            let expected_first = self.end.or(self.complete_origin.then_some(0));
            if (self.complete_origin && self.unreserved_prefix)
                || expected_first.is_some_and(|first| lease.first != first)
            {
                return Err(TapeError::Policy(
                    "ingest lease is discontinuous or follows unreserved prefix".into(),
                ));
            }
            self.end = Some(lease.end_exclusive);
            // Scan/reopen and arbitrary metadata append burn the entire range. Only a successful
            // allocate_ingest_sequence call may issue numbers from its own newly appended lease.
            self.next = lease.end_exclusive;
        } else if let Some(end) = self.end {
            if record
                .envelope
                .ingest_seq
                .is_some_and(|sequence| sequence >= end)
            {
                return Err(TapeError::Policy(
                    "capture sequence is outside reserved namespace".into(),
                ));
            }
        } else {
            self.unreserved_prefix = true;
        }
        Ok(())
    }
}

impl TapeWriter {
    /// Grants a fresh dequeue identity only after its range is durable. Reopen starts at the
    /// last reserved end, including a lease whose frame/cut was never recorded. This grants no
    /// checkpoint, market recurrence or execution authority. Legacy/archived origins need an
    /// authenticated namespace migration; their observed maximum is insufficient.
    pub fn allocate_ingest_sequence(&mut self, minimum: u64, at: Ts) -> Result<u64, TapeError> {
        self.validate_ingest_origin()?;
        let sequence = self.ingest.next.max(minimum);
        let limit = i64::MAX as u64;
        if sequence >= limit {
            return Err(TapeError::Policy("ingest namespace exhausted".into()));
        }
        if self.ingest.end.is_none_or(|end| sequence >= end) {
            let end_exclusive = sequence
                .checked_add(self.policy.ingest_sequence_block_size)
                .unwrap_or(limit)
                .min(limit);
            let record = build_ingest_lease(
                IngestLease {
                    // A requested jump burns the intervening namespace as well. Reservations
                    // stay contiguous, so coverage is provable with one bounded high-water.
                    first: self.ingest.end.unwrap_or(0),
                    end_exclusive,
                },
                at,
            )?;
            self.append(&[record])?;
        }
        self.ingest.next = sequence + 1;
        Ok(sequence)
    }

    /// Durable reservation high-water, distinct from the exact next in-memory allocation.
    pub fn reserved_ingest_end(&self) -> Result<Option<u64>, TapeError> {
        self.prefix()?;
        Ok(self.ingest.end)
    }

    pub fn validate_ingest_origin(&self) -> Result<(), TapeError> {
        self.prefix()?;
        if !self.ingest.complete_origin || self.ingest.unreserved_prefix {
            return Err(TapeError::Policy(
                "ingest namespace requires complete reserved origin".into(),
            ));
        }
        Ok(())
    }
}
