//! Original-writer closed-source attestations. Metadata only; native cold open reconstructs it.
use std::collections::VecDeque;

use crate::tape::sealed::SealedTapeLimits;
use crate::tape::{SegmentId, TapeError, TapePrefix};

#[derive(Debug, Clone)]
pub(crate) struct ClosedSourceProof {
    pub(crate) id: SegmentId,
    pub(crate) bytes: u64,
    pub(crate) sha256: String,
    pub(crate) first_seq: u64,
    pub(crate) last_seq: u64,
    pub(crate) rows: u64,
    pub(crate) prefix_before: TapePrefix,
    pub(crate) prefix_after: TapePrefix,
    // Cold reopen owns the writer lease: clean message-boundary EOF is closed to further
    // appends just like EOS. Preserve its exact disposition as well as its full file hash.
    pub(crate) terminated: bool,
}

pub(super) struct ClosedSources(VecDeque<ClosedSourceProof>);

impl ClosedSources {
    pub(super) fn new(proofs: Vec<ClosedSourceProof>, certified: u64) -> Self {
        Self(
            proofs
                .into_iter()
                .filter(|p| p.last_seq > certified)
                .collect(),
        )
    }
    pub(super) fn reserve(&mut self, count: usize) -> Result<(), TapeError> {
        self.0
            .try_reserve(count)
            .map_err(|e| TapeError::Policy(format!("closed Tape metadata: {e}")))
    }
    pub(super) fn push(&mut self, proof: ClosedSourceProof) {
        self.0.push_back(proof);
    }
    pub(super) fn select(
        &self,
        hour: SegmentId,
        limits: &SealedTapeLimits,
    ) -> Result<(Vec<ClosedSourceProof>, bool), TapeError> {
        let mut out = Vec::new();
        let mut bytes = 0_u64;
        let mut rows = 0_u64;
        let mut complete = true;
        for proof in self.0.iter().take_while(|p| p.id.is_same_hour(&hour)) {
            let next_bytes = bytes
                .checked_add(proof.bytes)
                .ok_or_else(|| TapeError::Policy("part source bytes overflow".into()))?;
            let next_rows = rows
                .checked_add(proof.rows)
                .ok_or_else(|| TapeError::Policy("part rows overflow".into()))?;
            if next_bytes > limits.max_source_bytes_per_hour
                || next_rows > limits.max_rows_per_hour
                || out.len() == limits.max_sources_per_hour
            {
                complete = false;
                break;
            }
            bytes = next_bytes;
            rows = next_rows;
            out.push(proof.clone());
        }
        if out.is_empty() {
            return Err(TapeError::Policy(
                "next closed source is missing or cannot fit one bounded Tape part".into(),
            ));
        }
        Ok((out, complete))
    }
    pub(super) fn confirm(&mut self, last_seq: u64) {
        while self.0.front().is_some_and(|p| p.last_seq <= last_seq) {
            self.0.pop_front();
        }
    }
}
