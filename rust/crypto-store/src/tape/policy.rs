//! Tape writer policy values, `# unverified initial` with their source on the field (I34
//! measurement locks them, ARCHITECTURE.md §5-10).
use super::error::TapeError;

const MIB: u64 = 1 << 20;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TapePolicy {
    /// Hard physical IPC file bound including schema and EOS. An append may span segments;
    /// its acknowledgement follows every fragment's fsync. `# unverified initial` 64 MiB — source:
    /// ARCHITECTURE.md §3-7 Z2 "일 300MB 가정" = 12.5 MB/hour, so one hour normally fits one
    /// segment with 5× headroom.
    pub max_segment_bytes: u64,
    /// Largest canonical record (envelope + payload). `# unverified initial` 64 KiB — no external
    /// source; 4× the 16 KiB ledger row limit (§6-2), room for an R7 top-20 snapshot.
    pub max_record_bytes: usize,
    /// Records per append (one step's inputs). `# unverified initial` 4096 — no external source.
    pub max_records_per_append: usize,
    /// Input identities reserved by one durable metadata append. `# unverified initial` 4096:
    /// amortizes fsync across dequeue frames without retaining raw L2. Unused identities are
    /// burned on reopen; this is a namespace budget, not a market-data retention period.
    pub ingest_sequence_block_size: u64,
}

impl Default for TapePolicy {
    fn default() -> Self {
        TapePolicy {
            max_segment_bytes: 64 * MIB,
            max_record_bytes: 64 * 1024,
            max_records_per_append: 4096,
            ingest_sequence_block_size: 4096,
        }
    }
}

impl TapePolicy {
    pub fn validate(&self) -> Result<(), TapeError> {
        if self.max_segment_bytes == 0 || self.max_record_bytes == 0 {
            return Err(TapeError::Policy(
                "max_segment_bytes and max_record_bytes must be positive".to_string(),
            ));
        }
        if self.max_records_per_append == 0 {
            return Err(TapeError::Policy(
                "max_records_per_append must be positive".to_string(),
            ));
        }
        if self.ingest_sequence_block_size == 0 || self.ingest_sequence_block_size > i64::MAX as u64
        {
            return Err(TapeError::Policy(
                "invalid ingest sequence block size".into(),
            ));
        }
        super::writer::bounded::validate_segment_bound(self.max_segment_bytes)?;
        Ok(())
    }
}
