//! Read-only physical codec measurement. This is not native owner/ledger acceptance.
use std::io::Write;
use std::path::Path;

use super::super::artifact::{HashReader, authenticate, open_authenticated};
use super::super::token::{TokenSink, TokenSource};
use super::super::{CheckpointError, CheckpointLimits, Result};
use super::{CheckpointBasis, Sink, Source};
use crate::ledger::CheckpointFile;

#[derive(Debug, serde::Serialize)]
pub struct CheckpointReuseMeasurement {
    pub source_bytes: u64,
    pub encoded_bytes: u64,
    pub expanded_tokens: u64,
    pub index_bytes: usize,
}

struct Count(u64);
impl Write for Count {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        self.0 = self
            .0
            .checked_add(bytes.len() as u64)
            .ok_or_else(|| std::io::Error::other("measurement byte overflow"))?;
        Ok(bytes.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

impl CheckpointBasis {
    /// Re-encode an authenticated physical token stream into a byte counter, with no file writes.
    /// The caller must still validate typed native owners before a real checkpoint is published.
    pub fn measure_reuse(
        &self,
        root: &Path,
        source: &CheckpointFile,
        limits: CheckpointLimits,
    ) -> Result<CheckpointReuseMeasurement> {
        let mut basis_file = self.authenticate(root)?;
        let mut file = open_authenticated(root, source, limits)?;
        let exceeded = std::cell::Cell::new(false);
        let mut input = Source::new(root, HashReader::new(&mut file, limits, &exceeded), limits)?;
        let mut output = Sink::new(Count(0), limits, Some(self))?;
        let mut tokens = 0u64;
        while input.peek()?.is_some() {
            output.push(input.take()?)?;
            tokens = tokens
                .checked_add(1)
                .ok_or(CheckpointError::Limit("measurement tokens"))?;
        }
        input.finish()?.verify(source)?;
        let bytes = output.finish()?.0;
        authenticate(&mut file, source, limits)?;
        self.authenticate_handle(&mut basis_file)?;
        Ok(CheckpointReuseMeasurement {
            source_bytes: source.bytes,
            encoded_bytes: bytes,
            expanded_tokens: tokens,
            index_bytes: self.index_bytes(),
        })
    }
}
