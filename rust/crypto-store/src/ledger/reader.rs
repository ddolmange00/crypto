//! Read-only ledger access (runtime replay/recovery, audit tools): SQLite `SQLITE_OPEN_READ_ONLY`
//! (= URI `?mode=ro`), never creates a file, streams rows in seq order in pages. In WAL mode a
//! reader never blocks the writer's commit and sees every committed batch.
use std::path::{Path, PathBuf};

use rusqlite::{Connection, OpenFlags};

use super::blob::{blob_dir_of, read_blob};
use super::chain::{LedgerTail, verify_ledger};
use super::error::LedgerError;
use super::policy::LedgerPolicy;
use super::record::{CheckpointRecord, ExternalPayloadRef, LedgerRow};
use super::schema::{LedgerMeta, read_page, validate_schema};

pub struct LedgerReader {
    conn: Connection,
    path: PathBuf,
    meta: LedgerMeta,
    page_rows: usize,
}

impl LedgerReader {
    /// One committed row by sequence; bounded lookup, no historical ledger scan.
    pub fn read_row(&self, seq: u64) -> Result<Option<LedgerRow>, LedgerError> {
        if seq == 0 {
            return Ok(None);
        }
        Ok(read_page(&self.conn, &self.path, seq - 1, 1)?
            .into_iter()
            .find(|row| row.seq == seq))
    }

    /// Opens an existing ledger read-only; a missing file is an error (nothing is created).
    pub fn open(path: &Path, policy: &LedgerPolicy) -> Result<LedgerReader, LedgerError> {
        policy.validate()?;
        std::fs::metadata(path).map_err(LedgerError::io(path))?;
        let flags = OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX;
        let conn = Connection::open_with_flags(path, flags).map_err(LedgerError::sqlite(path))?;
        let meta = validate_schema(&conn, path)?;
        Ok(LedgerReader {
            conn,
            path: path.to_path_buf(),
            meta,
            page_rows: policy.reader_page_rows,
        })
    }

    pub fn meta(&self) -> &LedgerMeta {
        &self.meta
    }

    /// Rows with `seq > after_seq` in seq order (0 = from the first row), fetched page by page.
    /// Rows committed while iterating are included (append-only: they only extend the tail).
    pub fn rows_after(&self, after_seq: u64) -> LedgerRows<'_> {
        LedgerRows {
            reader: self,
            cursor: after_seq,
            page: Vec::new().into_iter(),
            done: false,
        }
    }

    /// Verifies the whole ledger against its genesis (seq, canonical payloads, chain).
    pub fn verify(&self) -> Result<LedgerTail, LedgerError> {
        verify_ledger(&self.conn, &self.path, &self.meta.genesis, self.page_rows)
    }

    /// Every `Checkpoint` row in seq order with its payload: the partial chain `(seq, h)` points
    /// and, where present, the state checkpoint pointer (cold boot = the last one with a state).
    pub fn checkpoints(&self) -> Result<Vec<(u64, CheckpointRecord)>, LedgerError> {
        let mut out = Vec::new();
        for row in self.rows_after(0) {
            let row = row?;
            if row.is_chained() {
                continue;
            }
            let record = row.checkpoint().ok_or_else(|| {
                LedgerError::corrupt(&self.path, row.seq, "unreadable checkpoint payload")
            })?;
            out.push((row.seq, record));
        }
        Ok(out)
    }

    /// Payload bytes of a digest-path row, verified against its reference.
    pub fn read_external_payload(
        &self,
        reference: &ExternalPayloadRef,
    ) -> Result<Vec<u8>, LedgerError> {
        read_blob(&blob_dir_of(&self.path), reference)
    }
}

/// Paged, owned-row iterator of [`LedgerReader::rows_after`]; stops after the first error.
pub struct LedgerRows<'a> {
    reader: &'a LedgerReader,
    cursor: u64,
    page: std::vec::IntoIter<LedgerRow>,
    done: bool,
}

impl Iterator for LedgerRows<'_> {
    type Item = Result<LedgerRow, LedgerError>;

    fn next(&mut self) -> Option<Self::Item> {
        if self.done {
            return None;
        }
        if let Some(row) = self.page.next() {
            self.cursor = row.seq;
            return Some(Ok(row));
        }
        let reader = self.reader;
        match read_page(&reader.conn, &reader.path, self.cursor, reader.page_rows) {
            Ok(page) if page.is_empty() => {
                self.done = true;
                None
            }
            Ok(page) => {
                self.page = page.into_iter();
                self.next()
            }
            Err(error) => {
                self.done = true;
                Some(Err(error))
            }
        }
    }
}
