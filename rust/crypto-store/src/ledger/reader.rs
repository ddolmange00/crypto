//! Read-only ledger access (runtime replay/recovery, audit tools): SQLite `SQLITE_OPEN_READ_ONLY`
//! (= URI `?mode=ro`), never creates a file, streams rows in seq order in pages. In WAL mode a
//! reader never blocks the writer's commit and sees every committed batch.
use std::path::{Path, PathBuf};
use std::sync::Arc;

use rusqlite::{Connection, OpenFlags};

use super::blob::{blob_dir_of, blob_path, read_blob_at};
use super::chain::{LedgerTail, verify_ledger_with_payload_reader};
use super::error::LedgerError;
use super::policy::LedgerPolicy;
use super::record::{CheckpointRecord, ExternalPayloadRef, LedgerRow};
use super::schema::{
    LedgerMeta, read_page, validate_immutable_schema, validate_schema, validate_wal_snapshot_header,
};
use crate::retention::CheckedColdReplica;

struct ColdLedgerFiles {
    origin: PathBuf,
    replica: Arc<CheckedColdReplica>,
}

pub struct LedgerReader {
    conn: Connection,
    path: PathBuf,
    meta: LedgerMeta,
    page_rows: usize,
    max_external_payload_bytes: u64,
    cold: Option<ColdLedgerFiles>,
}

impl LedgerReader {
    /// One bounded position projection. Its immutable accounting row is verified by the
    /// runtime before ownership is restored; absence is the legacy migration case.
    pub fn read_position_resume(
        &self,
        max_bytes: u64,
    ) -> Result<Option<(u64, Vec<u8>)>, LedgerError> {
        let exists: i64 = self
            .conn
            .query_row(
                "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='position_resume'",
                [],
                |row| row.get(0),
            )
            .map_err(LedgerError::sqlite(&self.path))?;
        if exists == 0 {
            return Ok(None);
        }
        use rusqlite::OptionalExtension;
        let value: Option<(i64, Vec<u8>, Vec<u8>)> = self.conn.query_row("SELECT boundary_seq,body,digest FROM position_resume WHERE id=1 AND length(body)<=?1", [i64::try_from(max_bytes).unwrap_or(i64::MAX)], |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)))
            .optional().map_err(LedgerError::sqlite(&self.path))?;
        let Some((seq, bytes, digest)) = value else {
            return Err(LedgerError::Policy(
                "position resume missing or exceeds read byte bound".into(),
            ));
        };
        if seq <= 0
            || crypto_domain::canonical::tagged_hash("crypto.v3.PositionResume.v1", &bytes)
                .as_slice()
                != digest
        {
            return Err(LedgerError::Policy(
                "position resume integrity differs".into(),
            ));
        }
        Ok(Some((seq as u64, bytes)))
    }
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
        Self::open_at(path, policy, None)
    }

    /// Open the exact receipted database; original paths remain immutable payload identities.
    pub fn open_with_cold_replica(
        origin: &Path,
        policy: &LedgerPolicy,
        replica: Arc<CheckedColdReplica>,
    ) -> Result<LedgerReader, LedgerError> {
        policy.validate()?;
        let path = replica.read_file(origin)?;
        validate_standalone_snapshot(&path)?;
        validate_wal_snapshot_header(&path)?;
        Self::open_at(
            &path,
            policy,
            Some(ColdLedgerFiles {
                origin: origin.to_path_buf(),
                replica,
            }),
        )
    }

    fn open_at(
        path: &Path,
        policy: &LedgerPolicy,
        cold: Option<ColdLedgerFiles>,
    ) -> Result<LedgerReader, LedgerError> {
        policy.validate()?;
        std::fs::metadata(path).map_err(LedgerError::io(path))?;
        let flags = OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX;
        let (conn, meta) = if cold.is_some() {
            let uri = build_immutable_snapshot_uri(path)?;
            let conn = Connection::open_with_flags(uri, flags | OpenFlags::SQLITE_OPEN_URI)
                .map_err(LedgerError::sqlite(path))?;
            let meta = validate_immutable_schema(&conn, path)?;
            (conn, meta)
        } else {
            let conn =
                Connection::open_with_flags(path, flags).map_err(LedgerError::sqlite(path))?;
            let meta = validate_schema(&conn, path)?;
            (conn, meta)
        };
        Ok(LedgerReader {
            conn,
            path: path.to_path_buf(),
            meta,
            page_rows: policy.reader_page_rows,
            max_external_payload_bytes: policy.max_external_payload_bytes,
            cold,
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
        verify_ledger_with_payload_reader(
            &self.conn,
            &self.path,
            &self.meta.genesis,
            self.page_rows,
            |reference| self.read_external_payload(reference).map(|_| ()),
        )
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
        if reference.bytes > self.max_external_payload_bytes {
            return Err(LedgerError::ExternalPayload {
                path: blob_path(&blob_dir_of(&self.path), reference),
                reason: "declared payload exceeds reader policy".into(),
            });
        }
        let path = match &self.cold {
            Some(cold) => cold
                .replica
                .read_file(&blob_path(&blob_dir_of(&cold.origin), reference))?,
            None => blob_path(&blob_dir_of(&self.path), reference),
        };
        read_blob_at(&path, reference, self.max_external_payload_bytes)
    }
}

/// Only a complete main-database backup may be opened immutable; WAL sidecars are never
/// silently ignored or admitted as extra replica inventory by this read-only path.
fn validate_standalone_snapshot(path: &Path) -> Result<(), LedgerError> {
    for suffix in ["-wal", "-shm"] {
        let mut name = path.as_os_str().to_os_string();
        name.push(suffix);
        let sidecar = PathBuf::from(name);
        match std::fs::symlink_metadata(&sidecar) {
            Ok(_) => return Err(LedgerError::NotALedger { path: path.to_path_buf(),
                reason: "cold immutable snapshot requires a standalone database without WAL/SHM sidecars".into() }),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {},
            Err(error) => return Err(LedgerError::io(&sidecar)(error)),
        }
    }
    Ok(())
}

/// SQLite's URI parameter is applied only after checked replica confinement and file SHA.
/// Encode filename bytes, never let a filename '%'/'#'/'?' become a URI parameter or fragment.
fn build_immutable_snapshot_uri(path: &Path) -> Result<String, LedgerError> {
    let fail = |reason: &str| LedgerError::NotALedger {
        path: path.to_path_buf(),
        reason: reason.into(),
    };
    if !path.is_absolute() {
        return Err(fail("cold immutable physical path is not absolute"));
    }
    let text = path
        .to_str()
        .ok_or_else(|| fail("cold immutable physical path is not UTF-8"))?;
    let normalized = if cfg!(windows) {
        if let Some(tail) = text.strip_prefix("\\\\?\\UNC\\") {
            format!("//{}", tail.replace('\\', "/"))
        } else {
            let text = text.strip_prefix("\\\\?\\").unwrap_or(text);
            let text = text.replace('\\', "/");
            if text.starts_with("//") {
                text
            } else if text.as_bytes().get(1) == Some(&b':')
                && text.as_bytes()[0].is_ascii_alphabetic()
                && text.as_bytes().get(2) == Some(&b'/')
            {
                format!("/{text}")
            } else {
                return Err(fail(
                    "cold immutable physical path has an unsupported Windows namespace",
                ));
            }
        }
    } else {
        text.to_string()
    };
    let mut uri = String::from("file://");
    const HEX: &[u8; 16] = b"0123456789ABCDEF";
    for byte in normalized.bytes() {
        if byte.is_ascii_alphanumeric() || matches!(byte, b'/' | b':' | b'-' | b'_' | b'.' | b'~') {
            uri.push(char::from(byte));
        } else {
            uri.push('%');
            uri.push(char::from(HEX[usize::from(byte >> 4)]));
            uri.push(char::from(HEX[usize::from(byte & 15)]));
        }
    }
    uri.push_str("?mode=ro&immutable=1");
    Ok(uri)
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
