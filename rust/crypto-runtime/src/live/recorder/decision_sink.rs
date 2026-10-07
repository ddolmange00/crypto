//! Durable decision cuts share the existing Tape owner with capture write-ahead.
use crypto_store::tape::{TapeReceipt, TapeRecord, TapeWriter};

use crate::live::error::LiveError;
use crypto_domain::num::Ts;

pub trait IngestSequenceSink {
    fn allocate_ingest_sequence(&mut self, minimum: u64, at: Ts) -> Result<u64, LiveError>;
}

impl IngestSequenceSink for TapeWriter {
    fn allocate_ingest_sequence(&mut self, minimum: u64, at: Ts) -> Result<u64, LiveError> {
        TapeWriter::allocate_ingest_sequence(self, minimum, at).map_err(|error| LiveError::Sink {
            detail: error.to_string(),
        })
    }
}

/// Accept a whole encoded cut in one append. An error must propagate to the decision failure
/// latch; capture's best-effort write-ahead behavior cannot acknowledge a failed decision cut.
pub trait DecisionCutSink: IngestSequenceSink {
    fn write_decision_cut(&mut self, records: &[TapeRecord]) -> Result<TapeReceipt, LiveError>;
}

impl DecisionCutSink for TapeWriter {
    fn write_decision_cut(&mut self, records: &[TapeRecord]) -> Result<TapeReceipt, LiveError> {
        self.append(records).map_err(|error| LiveError::Sink {
            detail: error.to_string(),
        })
    }
}
