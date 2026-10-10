//! The single ledger writer (`crypto-store::ledger::writer`, ARCHITECTURE.md §3-2 row a · §6-2).
//!
//! Every append is one `BEGIN EXCLUSIVE` transaction committed with `synchronous=FULL` before the
//! call returns (P0 semantics: durable before the caller proceeds). Rows keep the caller's order
//! (= kernel order = chain order); nothing is reordered by lane inside a batch.
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use crypto_domain::fingerprint::RunKey;
use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind;
use rusqlite::{Connection, OpenFlags, TransactionBehavior, params};
use serde_json::{Map, Value};

use super::blob::{blob_dir_of, read_blob, write_blob};
use super::chain::{LedgerTail, verify_ledger};
use super::error::LedgerError;
use super::lane::{Watermark, assess_admission};
use super::lock::{LedgerLock, LockOwner, create_ledger_lock};
use super::policy::LedgerPolicy;
use super::record::{
    ChainMark, CheckpointFile, CheckpointRecord, EXTERNAL_PAYLOAD_KEY, TransitionRecord,
    claims_external_key, compute_transition_digest, encode_payload, kind_name, parse_external_ref,
};
use super::schema::{
    INSERT_ROW_SQL, LedgerMeta, ROW_PAYLOAD_LIMIT_BYTES, apply_writer_pragmas, initialize,
    is_empty_database, validate_schema,
};
use crate::retention::budget::{FreeSpaceProbe, validate_storage_budget};
use crate::retention::policy::Preflight;

/// Everything [`LedgerWriter::open`] needs besides the path.
pub struct LedgerOptions {
    /// Genesis of the chain; a new ledger stores it, an existing one must match it.
    pub genesis: RunKey,
    pub owner: LockOwner,
    pub policy: LedgerPolicy,
    /// `[preflight]` of the storage policy (StorageBudget, C20-12).
    pub preflight: Preflight,
    pub free_space: Box<dyn FreeSpaceProbe + Send>,
}

/// Result of a committed append.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AppendReceipt {
    /// Seq range written, `None` for an empty batch.
    pub seqs: Option<(u64, u64)>,
    /// Tail after the commit.
    pub tail: LedgerTail,
    /// Partial-chain mark written in the same commit, if one fell due.
    pub mark: Option<ChainMark>,
}

/// Result of one `wal_checkpoint(TRUNCATE)` attempt (§4-2, busy_timeout 0).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct WalCheckpoint {
    /// SQLITE_BUSY: a reader or writer prevented completion (counted as a failed attempt).
    pub busy: bool,
    pub wal_frames: i64,
    pub checkpointed_frames: i64,
}

/// Which operation failed on the original writer connection.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WalCheckpointStage {
    SetNonblocking,
    Checkpoint,
    RestorePolicy,
}

/// A SQL checkpoint failure is debt only after the configured writer timeout was restored.
/// If restoration fails, both failures remain available and this owner must stop writing.
#[derive(Debug, thiserror::Error)]
#[error(
    "ledger WAL {stage:?}: {source}; checkpoint failure before restoration: {checkpoint_error:?}"
)]
pub struct WalCheckpointError {
    pub stage: WalCheckpointStage,
    #[source]
    pub source: Box<LedgerError>,
    pub checkpoint_error: Option<Box<LedgerError>>,
}

impl WalCheckpointError {
    /// Only known transient SQLite checkpoint causes can be debt. Unknown errors and
    /// configuration/restoration failures cannot establish a healthy original writer.
    pub fn is_checkpoint_debt(&self) -> bool {
        self.stage == WalCheckpointStage::Checkpoint
            && matches!(self.source.as_ref(), LedgerError::Sqlite { source, .. }
                if matches!(source.sqlite_error_code(),
                    Some(rusqlite::ErrorCode::DatabaseBusy
                        | rusqlite::ErrorCode::DatabaseLocked
                        | rusqlite::ErrorCode::OperationInterrupted)))
    }

    /// The compatibility API returns the same primary error as before: restoration takes
    /// precedence when it also failed. The checked API retains the checkpoint error too.
    pub fn into_ledger_error(self) -> LedgerError {
        *self.source
    }
}

fn try_checkpoint_with_policy(
    set_nonblocking: impl FnOnce() -> Result<(), LedgerError>,
    checkpoint: impl FnOnce() -> Result<WalCheckpoint, LedgerError>,
    restore_policy: impl FnOnce() -> Result<(), LedgerError>,
) -> Result<WalCheckpoint, WalCheckpointError> {
    set_nonblocking().map_err(|source| WalCheckpointError {
        stage: WalCheckpointStage::SetNonblocking,
        source: Box::new(source),
        checkpoint_error: None,
    })?;
    let result = checkpoint();
    if let Err(source) = restore_policy() {
        return Err(WalCheckpointError {
            stage: WalCheckpointStage::RestorePolicy,
            source: Box::new(source),
            checkpoint_error: result.err().map(Box::new),
        });
    }
    result.map_err(|source| WalCheckpointError {
        stage: WalCheckpointStage::Checkpoint,
        source: Box::new(source),
        checkpoint_error: None,
    })
}

/// Sizes of the ledger files and the §4-2 WAL thresholds.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LedgerHealth {
    pub db_bytes: u64,
    pub wal_bytes: u64,
    pub wal_alarm: bool,
    pub wal_degraded: bool,
}

struct PlannedRow {
    seq: u64,
    chain_seq: u64,
    kind_name: String,
    available_at: Ts,
    payload: String,
    head: [u8; 32],
}

struct EncodedRecord {
    kind: DurableTransitionKind,
    kind_name: String,
    available_at: Ts,
    payload: String,
}

pub struct LedgerWriter {
    conn: Connection,
    path: PathBuf,
    blob_dir: PathBuf,
    meta: LedgerMeta,
    policy: LedgerPolicy,
    preflight: Preflight,
    free_space: Box<dyn FreeSpaceProbe + Send>,
    tail: LedgerTail,
    /// One bounded materialized position owner, committed with its accounting fence.
    /// This contains no market history and never changes an append-only ledger row.
    position_resume: Option<(Ts, Vec<u8>)>,
    position_checkpoint: bool,
    /// Declared last: dropped after the connection closes.
    _lock: LedgerLock,
}

impl LedgerWriter {
    /// Takes the lockfile, opens or creates the ledger, verifies the whole chain and positions
    /// the writer at the verified tail. A torn WAL tail is discarded by SQLite's own recovery
    /// (that batch was never acknowledged); any row-level violation refuses the open.
    pub fn open(path: &Path, options: LedgerOptions) -> Result<LedgerWriter, LedgerError> {
        options.policy.validate()?;
        if let Some(parent) = path.parent().filter(|p| !p.as_os_str().is_empty()) {
            fs::create_dir_all(parent).map_err(LedgerError::io(parent))?;
        }
        let lock = create_ledger_lock(path, &options.owner)?;
        let flags = OpenFlags::SQLITE_OPEN_READ_WRITE
            | OpenFlags::SQLITE_OPEN_CREATE
            | OpenFlags::SQLITE_OPEN_NO_MUTEX;
        let mut conn =
            Connection::open_with_flags(path, flags).map_err(LedgerError::sqlite(path))?;
        apply_writer_pragmas(&conn, path, options.policy.writer_busy_timeout)?;
        if is_empty_database(&conn, path)? {
            initialize(&mut conn, path, &options.genesis)?;
        }
        let meta = validate_schema(&conn, path)?;
        if meta.genesis != options.genesis {
            return Err(LedgerError::GenesisMismatch {
                path: path.to_path_buf(),
                stored: meta.genesis,
                requested: options.genesis,
            });
        }
        let tail = verify_ledger(&conn, path, &meta.genesis, options.policy.reader_page_rows)?;
        Ok(LedgerWriter {
            conn,
            path: path.to_path_buf(),
            blob_dir: blob_dir_of(path),
            meta,
            policy: options.policy,
            preflight: options.preflight,
            free_space: options.free_space,
            tail,
            position_resume: None,
            position_checkpoint: false,
            _lock: lock,
        })
    }

    pub fn tail(&self) -> LedgerTail {
        self.tail
    }

    pub fn meta(&self) -> &LedgerMeta {
        &self.meta
    }

    /// Stage the current position owner for its already planned AccountingBoundary.
    /// A refused/partial append cannot publish this candidate as current inventory.
    pub fn stage_position_resume(&mut self, at: Ts, bytes: Vec<u8>) -> Result<(), LedgerError> {
        if self.position_resume.is_some() {
            return Err(LedgerError::Policy(
                "previous position fence remains uncommitted".into(),
            ));
        }
        if bytes.is_empty() || bytes.len() as u64 > self.policy.max_bytes_per_commit {
            return Err(LedgerError::Policy(
                "position resume exceeds the existing commit byte bound".into(),
            ));
        }
        self.position_resume = Some((at, bytes));
        self.position_checkpoint = false;
        Ok(())
    }

    /// Publish a sealed positions-only artifact and its current-row pointer together.
    /// The original economic chain stays unchanged; the file is already fsynced.
    pub fn append_position_checkpoint(
        &mut self,
        file: CheckpointFile,
        at: Ts,
        bytes: Vec<u8>,
        watermark: Watermark,
    ) -> Result<AppendReceipt, LedgerError> {
        if !file.path.contains("/positions/") {
            return Err(LedgerError::Policy(
                "position checkpoint namespace differs".into(),
            ));
        }
        self.stage_position_resume(at, bytes)?;
        self.position_checkpoint = true;
        self.append_checkpoint(file, at, watermark)
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    /// Appends one step's transitions in one exclusive transaction (module docs of
    /// [`super`]); `watermark` = the runtime's current census step. All-or-nothing: on any error
    /// nothing is written and the tail is unchanged.
    pub fn append(
        &mut self,
        batch: &[TransitionRecord],
        watermark: Watermark,
    ) -> Result<AppendReceipt, LedgerError> {
        let encoded = batch
            .iter()
            .map(|record| self.encode_record(record))
            .collect::<Result<Vec<_>, _>>()?;
        if encoded.is_empty() {
            return Ok(AppendReceipt {
                seqs: None,
                tail: self.tail,
                mark: None,
            });
        }
        let bytes: u64 = encoded
            .iter()
            .map(|record| record.payload.len() as u64)
            .sum();
        self.validate_commit_bounds(encoded.len(), bytes)?;
        if assess_admission(encoded.iter().map(|record| record.kind), watermark)? {
            self.validate_budget(bytes)?;
        }
        let (rows, tail, mark) = self.plan_rows(encoded)?;
        self.commit(&rows)?;
        self.tail = tail;
        Ok(AppendReceipt {
            seqs: Some((rows[0].seq, tail.last_seq)),
            tail,
            mark,
        })
    }

    /// Records the pointer of a state checkpoint already written and fsynced outside the ledger
    /// (§4-2), with the running `(seq, h)`. Lane P3: shed at W4/W5.
    pub fn append_checkpoint(
        &mut self,
        file: CheckpointFile,
        available_at: Ts,
        watermark: Watermark,
    ) -> Result<AppendReceipt, LedgerError> {
        validate_checkpoint_path(&file.path)?;
        assess_admission([DurableTransitionKind::Checkpoint], watermark)?;
        let mark = ChainMark {
            seq: self.tail.chain.last_seq,
            head: self.tail.chain.head,
        };
        let row =
            self.build_checkpoint_row(self.tail.last_seq + 1, available_at, mark, Some(file))?;
        self.validate_budget(row.payload.len() as u64)?;
        self.commit(std::slice::from_ref(&row))?;
        self.tail.last_seq = row.seq;
        self.tail.chained_since_mark = 0;
        Ok(AppendReceipt {
            seqs: Some((row.seq, row.seq)),
            tail: self.tail,
            mark: Some(mark),
        })
    }

    /// Digest path (T116): stores the canonical payload of `record` as a content-addressed file
    /// (durable before return) and returns the record to append in its place, whose payload is
    /// `{"external_payload":{"bytes":…,"sha256":…}}`. Same lane admission as the record itself.
    pub fn externalize(
        &mut self,
        record: &TransitionRecord,
        watermark: Watermark,
    ) -> Result<TransitionRecord, LedgerError> {
        validate_appendable_kind(record.kind)?;
        let payload = encode_payload(record.kind, &record.payload)?;
        if payload.len() as u64 > self.policy.max_external_payload_bytes {
            return Err(LedgerError::InvalidRecord {
                kind: record.kind,
                reason: format!(
                    "payload {} bytes above max_external_payload_bytes {}",
                    payload.len(),
                    self.policy.max_external_payload_bytes
                ),
            });
        }
        if assess_admission([record.kind], watermark)? {
            self.validate_budget(payload.len() as u64)?;
        }
        let reference = write_blob(&self.blob_dir, payload.as_bytes())?;
        let reference =
            serde_json::to_value(reference).map_err(|error| LedgerError::InvalidRecord {
                kind: record.kind,
                reason: error.to_string(),
            })?;
        let mut payload = Map::new();
        payload.insert(EXTERNAL_PAYLOAD_KEY.to_string(), reference);
        Ok(TransitionRecord {
            kind: record.kind,
            available_at: record.available_at,
            payload: Value::Object(payload),
        })
    }

    /// One `PRAGMA wal_checkpoint(TRUNCATE)` with busy_timeout 0 (§4-2: never delays a P0
    /// commit), then the writer busy timeout is restored.
    pub fn try_truncate_wal(&mut self) -> Result<WalCheckpoint, LedgerError> {
        self.try_truncate_wal_checked()
            .map_err(WalCheckpointError::into_ledger_error)
    }

    /// Same original-connection attempt, with the failure stage and policy restoration proof.
    /// A file-size probe alone cannot replace this proof after a checkpoint SQL error.
    pub fn try_truncate_wal_checked(&mut self) -> Result<WalCheckpoint, WalCheckpointError> {
        try_checkpoint_with_policy(
            || {
                self.conn
                    .busy_timeout(std::time::Duration::ZERO)
                    .map_err(LedgerError::sqlite(&self.path))
            },
            || {
                self.conn
                    .query_row("PRAGMA wal_checkpoint(TRUNCATE)", [], |row| {
                        Ok(WalCheckpoint {
                            busy: row.get::<_, i64>(0)? != 0,
                            wal_frames: row.get(1)?,
                            checkpointed_frames: row.get(2)?,
                        })
                    })
                    .map_err(LedgerError::sqlite(&self.path))
            },
            || {
                self.conn
                    .busy_timeout(self.policy.writer_busy_timeout)
                    .map_err(LedgerError::sqlite(&self.path))
            },
        )
    }

    /// Current file sizes and the WAL alarm / degraded flags of §4-2.
    pub fn read_health(&self) -> Result<LedgerHealth, LedgerError> {
        let size_of = |path: &Path| match fs::metadata(path) {
            Ok(meta) => Ok(meta.len()),
            Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(0),
            Err(error) => Err(LedgerError::io(path)(error)),
        };
        let mut wal = self.path.as_os_str().to_os_string();
        wal.push("-wal");
        let wal_bytes = size_of(Path::new(&wal))?;
        Ok(LedgerHealth {
            db_bytes: size_of(&self.path)?,
            wal_bytes,
            wal_alarm: wal_bytes > self.policy.wal_alarm_bytes,
            wal_degraded: wal_bytes > self.policy.wal_degraded_bytes,
        })
    }

    fn encode_record(&self, record: &TransitionRecord) -> Result<EncodedRecord, LedgerError> {
        validate_appendable_kind(record.kind)?;
        let payload = encode_payload(record.kind, &record.payload)?;
        if payload.len() > ROW_PAYLOAD_LIMIT_BYTES {
            return Err(LedgerError::PayloadTooLarge {
                kind: record.kind,
                bytes: payload.len(),
                limit: ROW_PAYLOAD_LIMIT_BYTES,
            });
        }
        if claims_external_key(&record.payload) {
            self.validate_external_ref(record.kind, &record.payload)?;
        }
        Ok(EncodedRecord {
            kind: record.kind,
            kind_name: kind_name(record.kind)?,
            available_at: record.available_at,
            payload,
        })
    }

    /// A payload using the digest-path key must be exactly a reference whose file is present and
    /// verifies — the row is never committed ahead of its content.
    fn validate_external_ref(
        &self,
        kind: DurableTransitionKind,
        payload: &Value,
    ) -> Result<(), LedgerError> {
        let reference = parse_external_ref(payload).ok_or_else(|| LedgerError::InvalidRecord {
            kind,
            reason: format!("`{EXTERNAL_PAYLOAD_KEY}` is reserved for digest-path references"),
        })?;
        read_blob(&self.blob_dir, &reference).map(|_| ())
    }

    fn validate_commit_bounds(&self, rows: usize, bytes: u64) -> Result<(), LedgerError> {
        if rows > self.policy.max_rows_per_commit || bytes > self.policy.max_bytes_per_commit {
            return Err(LedgerError::BatchTooLarge {
                rows,
                bytes,
                max_rows: self.policy.max_rows_per_commit,
                max_bytes: self.policy.max_bytes_per_commit,
            });
        }
        Ok(())
    }

    fn validate_budget(&self, planned_bytes: u64) -> Result<(), LedgerError> {
        let volume = self.path.parent().unwrap_or(Path::new("."));
        validate_storage_budget(&*self.free_space, volume, &self.preflight, planned_bytes)?;
        Ok(())
    }

    /// Seq numbers, chain heads and, when due, the partial-chain mark. The mark never breaks the
    /// commit bound: it goes at the end of this commit when it fits, otherwise at the start of the
    /// next commit that has room (placement depends on the batch sequence only; the chain does not
    /// depend on it at all).
    fn plan_rows(
        &self,
        encoded: Vec<EncodedRecord>,
    ) -> Result<(Vec<PlannedRow>, LedgerTail, Option<ChainMark>), LedgerError> {
        let mut tail = self.tail;
        let mut rows = Vec::with_capacity(encoded.len() + 1);
        let mut bytes: u64 = encoded.iter().map(|r| r.payload.len() as u64).sum();
        let mut mark = None;
        if let Some(first) = encoded.first() {
            let extra = encoded.len();
            mark = self.push_mark_if_fits(
                &mut rows,
                &mut tail,
                &mut bytes,
                extra,
                first.available_at,
            )?;
        }
        let mut last_available_at = Ts(0);
        for record in encoded {
            let seq = tail.last_seq + 1;
            let chain_seq = tail.chain.last_seq + 1;
            let digest =
                compute_transition_digest(&record.kind_name, record.available_at, &record.payload);
            let head = tail
                .chain
                .push(chain_seq, digest)
                .map_err(|error| LedgerError::corrupt(&self.path, seq, error.to_string()))?;
            tail.last_seq = seq;
            tail.chained_since_mark += 1;
            last_available_at = record.available_at;
            rows.push(PlannedRow {
                seq,
                chain_seq,
                kind_name: record.kind_name,
                available_at: record.available_at,
                payload: record.payload,
                head: head.0,
            });
        }
        if mark.is_none() {
            mark =
                self.push_mark_if_fits(&mut rows, &mut tail, &mut bytes, 0, last_available_at)?;
        }
        Ok((rows, tail, mark))
    }

    /// Appends a due partial-chain mark to `rows` when `rows + 1 + reserved_rows` rows and the
    /// bytes still fit the commit bound.
    fn push_mark_if_fits(
        &self,
        rows: &mut Vec<PlannedRow>,
        tail: &mut LedgerTail,
        bytes: &mut u64,
        reserved_rows: usize,
        available_at: Ts,
    ) -> Result<Option<ChainMark>, LedgerError> {
        if tail.chained_since_mark < self.policy.partial_chain_interval {
            return Ok(None);
        }
        let point = ChainMark {
            seq: tail.chain.last_seq,
            head: tail.chain.head,
        };
        let row = self.build_checkpoint_row(tail.last_seq + 1, available_at, point, None)?;
        let next_bytes = *bytes + row.payload.len() as u64;
        let next_rows = rows.len() + 1 + reserved_rows;
        if next_rows > self.policy.max_rows_per_commit
            || next_bytes > self.policy.max_bytes_per_commit
        {
            return Ok(None);
        }
        *bytes = next_bytes;
        rows.push(row);
        tail.last_seq += 1;
        tail.chained_since_mark = 0;
        Ok(Some(point))
    }

    fn build_checkpoint_row(
        &self,
        seq: u64,
        available_at: Ts,
        mark: ChainMark,
        state: Option<CheckpointFile>,
    ) -> Result<PlannedRow, LedgerError> {
        let kind = DurableTransitionKind::Checkpoint;
        let record = CheckpointRecord { chain: mark, state };
        let value = serde_json::to_value(&record).map_err(|error| LedgerError::InvalidRecord {
            kind,
            reason: error.to_string(),
        })?;
        Ok(PlannedRow {
            seq,
            chain_seq: mark.seq,
            kind_name: kind_name(kind)?,
            available_at,
            payload: encode_payload(kind, &value)?,
            head: mark.head.0,
        })
    }

    fn commit(&mut self, rows: &[PlannedRow]) -> Result<(), LedgerError> {
        let resume = self.position_resume.as_ref().and_then(|(at, bytes)| {
            rows.iter()
                .find(|row| {
                    (row.kind_name == "AccountingBoundary"
                        || (self.position_checkpoint && row.kind_name == "Checkpoint"))
                        && row.available_at == *at
                })
                .map(|row| (row, bytes))
        });
        if let Some((_, bytes)) = resume {
            let total =
                rows.iter().map(|row| row.payload.len() as u64).sum::<u64>() + bytes.len() as u64;
            self.validate_commit_bounds(rows.len(), total)?;
        }
        let path = self.path.clone();
        let sqlite = || LedgerError::sqlite(&path);
        let tx = self
            .conn
            .transaction_with_behavior(TransactionBehavior::Exclusive)
            .map_err(sqlite())?;
        {
            let mut statement = tx.prepare_cached(INSERT_ROW_SQL).map_err(sqlite())?;
            for row in rows {
                let beyond = || LedgerError::corrupt(&path, row.seq, "seq beyond i64");
                let seq = i64::try_from(row.seq).map_err(|_| beyond())?;
                let chain_seq = i64::try_from(row.chain_seq).map_err(|_| beyond())?;
                statement
                    .execute(params![
                        seq,
                        row.kind_name,
                        row.available_at.0,
                        row.payload,
                        chain_seq,
                        row.head.as_slice()
                    ])
                    .map_err(sqlite())?;
            }
        }
        if let Some((row, bytes)) = resume {
            // The mutable projection is co-located with its immutable economic evidence.
            // One row is replaced only by a successfully committed new accounting fence.
            tx.execute_batch("CREATE TABLE IF NOT EXISTS position_resume (id INTEGER PRIMARY KEY CHECK(id=1), boundary_seq INTEGER NOT NULL, body BLOB NOT NULL, digest BLOB NOT NULL)")
                .map_err(sqlite())?;
            let digest =
                crypto_domain::canonical::tagged_hash("crypto.v3.PositionResume.v1", bytes);
            tx.execute("INSERT INTO position_resume(id,boundary_seq,body,digest) VALUES(1,?1,?2,?3) ON CONFLICT(id) DO UPDATE SET boundary_seq=excluded.boundary_seq,body=excluded.body,digest=excluded.digest",
                params![i64::try_from(row.seq).map_err(|_| LedgerError::Policy("position boundary seq overflow".into()))?, bytes, digest.as_slice()])
                .map_err(sqlite())?;
        }
        tx.commit().map_err(sqlite())?;
        if resume.is_some() {
            self.position_resume = None;
            self.position_checkpoint = false;
        }
        Ok(())
    }
}

/// `Checkpoint` rows come from [`LedgerWriter::append_checkpoint`] and the partial-chain marks;
/// `SegmentOpened/Sealed` wait for rotation (I34-b).
fn validate_appendable_kind(kind: DurableTransitionKind) -> Result<(), LedgerError> {
    let reason = match kind {
        DurableTransitionKind::Checkpoint => "Checkpoint rows are written by append_checkpoint",
        DurableTransitionKind::SegmentOpened | DurableTransitionKind::SegmentSealed => {
            "ledger rotation is not implemented (I34-b)"
        }
        _ => return Ok(()),
    };
    Err(LedgerError::InvalidRecord {
        kind,
        reason: reason.to_string(),
    })
}

/// Repository-relative, forward slashes, no `..` / empty segment.
fn validate_checkpoint_path(path: &str) -> Result<(), LedgerError> {
    let bad = path.is_empty()
        || path.starts_with('/')
        || path.contains('\\')
        || path.contains(':')
        || path
            .split('/')
            .any(|segment| segment.is_empty() || segment == "..");
    if bad {
        return Err(LedgerError::InvalidRecord {
            kind: DurableTransitionKind::Checkpoint,
            reason: format!("checkpoint path {path:?} is not repository-relative"),
        });
    }
    Ok(())
}

#[cfg(test)]
mod wal_tests {
    use super::*;
    use crate::retention::{ByteSize, DecimalMilli};
    use crypto_domain::ids::Digest32;
    use std::cell::Cell;

    fn sqlite_failure(code: i32) -> LedgerError {
        LedgerError::sqlite(Path::new("isolated-ledger.sqlite3"))(rusqlite::Error::SqliteFailure(
            rusqlite::ffi::Error::new(code),
            None,
        ))
    }

    #[test]
    fn injected_wal_stages_preserve_restoration_failure_and_original_sql_cause() {
        let called = Cell::new(false);
        let error = try_checkpoint_with_policy(
            || Err(sqlite_failure(rusqlite::ffi::SQLITE_NOMEM)),
            || {
                called.set(true);
                Err(sqlite_failure(rusqlite::ffi::SQLITE_LOCKED))
            },
            || {
                called.set(true);
                Ok(())
            },
        )
        .unwrap_err();
        assert_eq!(error.stage, WalCheckpointStage::SetNonblocking);
        assert!(!called.get());
        assert!(!error.is_checkpoint_debt());
        let error = try_checkpoint_with_policy(
            || Ok(()),
            || Err(sqlite_failure(rusqlite::ffi::SQLITE_LOCKED)),
            || Err(sqlite_failure(rusqlite::ffi::SQLITE_NOMEM)),
        )
        .unwrap_err();
        assert_eq!(error.stage, WalCheckpointStage::RestorePolicy);
        assert!(!error.is_checkpoint_debt());
        assert!(
            matches!(error.checkpoint_error.as_deref(), Some(LedgerError::Sqlite { source, .. })
            if source.sqlite_error_code() == Some(rusqlite::ErrorCode::DatabaseLocked))
        );
        assert!(
            matches!(error.into_ledger_error(), LedgerError::Sqlite { source, .. }
            if source.sqlite_error_code() == Some(rusqlite::ErrorCode::OutOfMemory))
        );
    }

    #[test]
    fn injected_checkpoint_causes_never_treat_corrupt_or_unclassified_writer_as_debt() {
        for code in [
            rusqlite::ffi::SQLITE_LOCKED,
            rusqlite::ffi::SQLITE_CORRUPT,
            rusqlite::ffi::SQLITE_NOTADB,
            rusqlite::ffi::SQLITE_IOERR,
            rusqlite::ffi::SQLITE_FULL,
            rusqlite::ffi::SQLITE_ERROR,
        ] {
            let error =
                try_checkpoint_with_policy(|| Ok(()), || Err(sqlite_failure(code)), || Ok(()))
                    .unwrap_err();
            assert_eq!(error.stage, WalCheckpointStage::Checkpoint);
            assert_eq!(
                error.is_checkpoint_debt(),
                code == rusqlite::ffi::SQLITE_LOCKED
            );
        }
    }

    struct Free;
    impl FreeSpaceProbe for Free {
        fn read_available_bytes(&self, _: &Path) -> io::Result<u64> {
            Ok(100 << 30)
        }
    }

    type StoredRows = Vec<(i64, String, i64, String, i64, Vec<u8>)>;
    fn rows(writer: &LedgerWriter) -> Result<StoredRows, rusqlite::Error> {
        writer.conn.prepare("SELECT seq,kind,available_at_us,payload,chain_seq,chain_head FROM ledger ORDER BY seq")?
            .query_map([], |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?,
                row.get(3)?, row.get(4)?, row.get(5)?)))?.collect()
    }

    #[test]
    fn actual_same_connection_locked_checkpoint_restores_timeout_and_preserves_rows()
    -> Result<(), Box<dyn std::error::Error>> {
        let directory = tempfile::tempdir()?;
        let policy = LedgerPolicy::default();
        let expected_ms = i64::try_from(policy.writer_busy_timeout.as_millis())?;
        let mut writer = LedgerWriter::open(
            &directory.path().join("ledger.sqlite3"),
            LedgerOptions {
                genesis: RunKey(Digest32([7; 32])),
                owner: LockOwner::current("wal-stage-fixture"),
                policy,
                preflight: Preflight {
                    min_free: ByteSize(1 << 30),
                    write_multiplier: DecimalMilli(1500),
                },
                free_space: Box::new(Free),
            },
        )?;
        let record = TransitionRecord {
            kind: DurableTransitionKind::ProtectionMoved,
            available_at: Ts(1),
            payload: serde_json::json!({"stop": 3}),
        };
        writer.append(std::slice::from_ref(&record), Watermark::W0)?;
        let before = rows(&writer)?;
        let tail = writer.tail();
        writer.conn.execute_batch("BEGIN IMMEDIATE")?;
        let error = writer.try_truncate_wal_checked().unwrap_err();
        assert_eq!(error.stage, WalCheckpointStage::Checkpoint);
        assert!(error.is_checkpoint_debt());
        assert!(
            matches!(error.source.as_ref(), LedgerError::Sqlite { source, .. }
            if source.sqlite_error_code() == Some(rusqlite::ErrorCode::DatabaseLocked))
        );
        assert_eq!(
            writer
                .conn
                .query_row("PRAGMA busy_timeout", [], |row| row.get::<_, i64>(0))?,
            expected_ms
        );
        assert_eq!(rows(&writer)?, before);
        assert_eq!(writer.tail(), tail);
        // Compatibility wrapper delegates to the same checked policy-restoration path.
        assert!(writer.try_truncate_wal().is_err());
        assert_eq!(
            writer
                .conn
                .query_row("PRAGMA busy_timeout", [], |row| row.get::<_, i64>(0))?,
            expected_ms
        );
        writer.conn.execute_batch("ROLLBACK")?;
        assert!(!writer.try_truncate_wal_checked()?.busy);
        assert_eq!(rows(&writer)?, before);
        assert_eq!(writer.tail(), tail);
        writer.append(&[record], Watermark::W0)?;
        assert_eq!(writer.tail().chain.last_seq, tail.chain.last_seq + 1);
        Ok(())
    }
}
