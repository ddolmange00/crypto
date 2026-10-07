//! Worker source reads and file SHA reads are measured. Parquet decoder seeks are separately
//! bounded by its authenticated file size and fixed schema; these are not disk performance data.
use std::io::{self, Read};
use std::sync::{Arc, Mutex};

use super::SealedTapeLimits;
use crate::tape::TapeError;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TapeSealIo {
    pub source_read_bytes: u64,
    pub source_read_limit: u64,
    pub parquet_write_bytes: u64,
    pub parquet_write_limit: u64,
    pub parquet_sha_read_bytes: u64,
    pub parquet_sha_read_limit: u64,
    /// Checked decoder passes. Internal footer/column seeks are not metered here.
    pub parquet_decoder_passes: u8,
    pub parquet_decoder_file_bound: u64,
    pub catalog_read_byte_bound: u64,
}

pub(crate) struct IoMeter(Mutex<TapeSealIo>);

impl IoMeter {
    pub(super) fn new(
        source_bytes: u64,
        source_count: usize,
        limits: &SealedTapeLimits,
    ) -> Result<Arc<Self>, TapeError> {
        let overflow = || TapeError::Policy("Tape part I/O bound overflow".into());
        Ok(Arc::new(Self(Mutex::new(TapeSealIo {
            source_read_bytes: 0,
            // Original SHA, native inspection, copy, final original SHA. No history/suffix read.
            // Each pass permits one EOF probe per original; any extra byte is an error.
            source_read_limit: source_bytes
                .checked_add(source_count as u64)
                .and_then(|n| n.checked_mul(4))
                .ok_or_else(overflow)?,
            parquet_write_bytes: 0,
            parquet_write_limit: limits.max_parquet_bytes_per_hour,
            parquet_sha_read_bytes: 0,
            parquet_sha_read_limit: limits
                .max_parquet_bytes_per_hour
                .checked_add(1)
                .and_then(|n| n.checked_mul(2))
                .ok_or_else(overflow)?,
            parquet_decoder_passes: 2,
            parquet_decoder_file_bound: limits.max_parquet_bytes_per_hour,
            catalog_read_byte_bound: limits
                .max_catalog_bytes
                .checked_add(1)
                .and_then(|n| n.checked_mul(2))
                .ok_or_else(overflow)?,
        }))))
    }
    pub(super) fn archive(
        source_bytes: u64,
        source_count: usize,
        limits: &SealedTapeLimits,
    ) -> Result<Arc<Self>, TapeError> {
        let overflow = || TapeError::Policy("Tape archive I/O bound overflow".into());
        Ok(Arc::new(Self(Mutex::new(TapeSealIo {
            source_read_bytes: 0,
            // Before/after native SHA + IPC physical/logical checks (4 passes),
            // generic initial seal, copy and pre-promote source seal (3 passes).
            source_read_limit: source_bytes
                .checked_add(source_count as u64)
                .and_then(|n| n.checked_mul(7))
                .ok_or_else(overflow)?,
            parquet_write_bytes: 0,
            parquet_write_limit: limits.max_parquet_bytes_per_hour,
            parquet_sha_read_bytes: 0,
            // Retained native SHA, generic verify, adapter verify, native full verify.
            parquet_sha_read_limit: limits
                .max_parquet_bytes_per_hour
                .checked_add(1)
                .and_then(|n| n.checked_mul(4))
                .ok_or_else(overflow)?,
            parquet_decoder_passes: 3,
            parquet_decoder_file_bound: limits.max_parquet_bytes_per_hour,
            catalog_read_byte_bound: limits
                .max_catalog_bytes
                .checked_add(1)
                .and_then(|n| n.checked_mul(2))
                .ok_or_else(overflow)?,
        }))))
    }
    pub(super) fn record_read(&self, bytes: u64, source: bool) -> io::Result<()> {
        self.charge(
            bytes,
            if source {
                ReadKind::Source
            } else {
                ReadKind::ParquetSha
            },
        )
    }
    pub(super) fn snapshot(&self) -> Result<TapeSealIo, TapeError> {
        self.0
            .lock()
            .map(|io| *io)
            .map_err(|_| TapeError::Policy("Tape part I/O meter poisoned".into()))
    }
    pub(super) fn record_write(&self, bytes: u64) -> io::Result<()> {
        self.charge(bytes, ReadKind::Write)
    }
    fn charge(&self, bytes: u64, kind: ReadKind) -> io::Result<()> {
        let mut io = self
            .0
            .lock()
            .map_err(|_| io::Error::other("Tape I/O meter poisoned"))?;
        let (count, limit) = match kind {
            ReadKind::Source => (io.source_read_bytes, io.source_read_limit),
            ReadKind::ParquetSha => (io.parquet_sha_read_bytes, io.parquet_sha_read_limit),
            ReadKind::Write => (io.parquet_write_bytes, io.parquet_write_limit),
        };
        let next = count
            .checked_add(bytes)
            .filter(|n| *n <= limit)
            .ok_or_else(|| io::Error::other("Tape part exceeds admitted I/O byte bound"))?;
        match kind {
            ReadKind::Source => io.source_read_bytes = next,
            ReadKind::ParquetSha => io.parquet_sha_read_bytes = next,
            ReadKind::Write => io.parquet_write_bytes = next,
        }
        Ok(())
    }
}

#[derive(Clone, Copy)]
pub(super) enum ReadKind {
    Source,
    ParquetSha,
    Write,
}

pub(super) struct MeteredRead<R> {
    inner: R,
    meter: Option<Arc<IoMeter>>,
    kind: ReadKind,
    remaining: u64,
}

impl<R> MeteredRead<R> {
    pub(super) fn new(inner: R, meter: Option<Arc<IoMeter>>, kind: ReadKind, bound: u64) -> Self {
        Self {
            inner,
            meter,
            kind,
            remaining: bound,
        }
    }
}
impl<R: Read> Read for MeteredRead<R> {
    fn read(&mut self, bytes: &mut [u8]) -> io::Result<usize> {
        if bytes.is_empty() {
            return Ok(0);
        }
        if self.remaining == 0 {
            let mut probe = [0_u8; 1];
            let count = self.inner.read(&mut probe)?;
            if let Some(meter) = &self.meter {
                meter.charge(count as u64, self.kind)?;
            }
            if count != 0 {
                return Err(io::Error::other(
                    "Tape file grew past its authenticated byte bound",
                ));
            }
            return Ok(0);
        }
        let admitted = bytes
            .len()
            .min(usize::try_from(self.remaining).unwrap_or(usize::MAX));
        let count = self.inner.read(&mut bytes[..admitted])?;
        self.remaining -= count as u64;
        if let Some(meter) = &self.meter {
            meter.charge(count as u64, self.kind)?;
        }
        Ok(count)
    }
}

pub(super) fn hash_file(
    path: &std::path::Path,
    meter: Option<Arc<IoMeter>>,
    kind: ReadKind,
    bound: u64,
) -> Result<(String, u64), TapeError> {
    let file = std::fs::File::open(path).map_err(TapeError::io(path))?;
    let mut reader = crate::retention::durable::HashingReader::new(std::io::BufReader::new(
        MeteredRead::new(file, meter, kind, bound),
    ));
    let (digest, bytes) = reader.finish().map_err(TapeError::io(path))?;
    Ok((crypto_domain::canonical::encode_hex(&digest), bytes))
}
