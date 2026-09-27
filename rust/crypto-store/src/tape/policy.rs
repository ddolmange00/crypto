//! Tape writer policy values, `# unverified initial` with their source on the field (I34
//! measurement locks them, ARCHITECTURE.md §5-10).
use super::error::TapeError;

const MIB: u64 = 1 << 20;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TapePolicy {
    /// A segment rolls to the next index once it holds this many bytes (an append never splits,
    /// so a segment exceeds it by at most one append). `# unverified initial` 64 MiB — source:
    /// ARCHITECTURE.md §3-7 Z2 "일 300MB 가정" = 12.5 MB/hour, so one hour normally fits one
    /// segment with 5× headroom.
    pub max_segment_bytes: u64,
    /// Largest canonical record (envelope + payload). `# unverified initial` 64 KiB — no external
    /// source; 4× the 16 KiB ledger row limit (§6-2), room for an R7 top-20 snapshot.
    pub max_record_bytes: usize,
    /// Records per append (one step's inputs). `# unverified initial` 4096 — no external source.
    pub max_records_per_append: usize,
}

impl Default for TapePolicy {
    fn default() -> Self {
        TapePolicy {
            max_segment_bytes: 64 * MIB,
            max_record_bytes: 64 * 1024,
            max_records_per_append: 4096,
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
        Ok(())
    }
}
