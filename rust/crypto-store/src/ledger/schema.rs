//! Ledger SQLite schema, PRAGMAs and the page read shared by the writer and the reader.
//!
//! PRAGMAs = ARCHITECTURE.md §6-2 "PRAGMA(생성 시)": `journal_mode=WAL, synchronous=FULL,
//! auto_vacuum=NONE, wal_autocheckpoint=1000, journal_size_limit=67108864`. `auto_vacuum` and
//! `journal_mode` persist in the file (set once at creation, `auto_vacuum` before the first table);
//! the other three are per connection and set on every writer open.
//!
//! Append-only is enforced twice: the module code issues INSERT only, and triggers abort any row
//! change or removal statement from any connection (an external rw tool included).
use std::path::Path;
use std::time::Duration;

use crypto_domain::fingerprint::RunKey;
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use rusqlite::{Connection, TransactionBehavior, params};

use super::error::LedgerError;
use super::record::{LedgerRow, parse_kind};

/// Format label stored in `ledger_meta`.
pub const LEDGER_FORMAT: &str = "crypto.v3.ledger.v1";
/// Row payload limit, bytes of canonical JSON: ARCHITECTURE.md §6-2 "페이로드 ≤ 16KB" (T116).
pub const ROW_PAYLOAD_LIMIT_BYTES: usize = 16 * 1024;
/// §6-2 `wal_autocheckpoint=1000` (pages).
const WAL_AUTOCHECKPOINT_PAGES: i64 = 1000;
/// §6-2 `journal_size_limit=67108864` (bytes).
const JOURNAL_SIZE_LIMIT_BYTES: i64 = 67_108_864;

const TRIGGER_NAMES: [&str; 4] = [
    "ledger_append_only_update",
    "ledger_append_only_delete",
    "ledger_meta_append_only_update",
    "ledger_meta_append_only_delete",
];

fn build_schema_sql() -> String {
    format!(
        "CREATE TABLE ledger_meta (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            format TEXT NOT NULL,
            genesis_run_key TEXT NOT NULL
        ) STRICT;
        CREATE TABLE ledger (
            seq INTEGER PRIMARY KEY CHECK (seq >= 1),
            kind TEXT NOT NULL,
            available_at_us INTEGER NOT NULL,
            payload TEXT NOT NULL CHECK (length(CAST(payload AS BLOB)) <= {limit}),
            chain_seq INTEGER NOT NULL CHECK (chain_seq >= 0),
            chain_head BLOB NOT NULL CHECK (length(chain_head) = 32)
        ) STRICT;
        CREATE TRIGGER {t0} BEFORE UPDATE ON ledger
            BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
        CREATE TRIGGER {t1} BEFORE DELETE ON ledger
            BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
        CREATE TRIGGER {t2} BEFORE UPDATE ON ledger_meta
            BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
        CREATE TRIGGER {t3} BEFORE DELETE ON ledger_meta
            BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;",
        limit = ROW_PAYLOAD_LIMIT_BYTES,
        t0 = TRIGGER_NAMES[0],
        t1 = TRIGGER_NAMES[1],
        t2 = TRIGGER_NAMES[2],
        t3 = TRIGGER_NAMES[3],
    )
}

const INSERT_META_SQL: &str =
    "INSERT INTO ledger_meta (id, format, genesis_run_key) VALUES (1, ?1, ?2)";
pub(crate) const INSERT_ROW_SQL: &str = "INSERT INTO ledger (seq, kind, available_at_us, payload, chain_seq, chain_head) VALUES (?1, ?2, ?3, ?4, ?5, ?6)";
const SELECT_PAGE_SQL: &str = "SELECT seq, kind, available_at_us, payload, chain_seq, chain_head FROM ledger \
     WHERE seq > ?1 ORDER BY seq LIMIT ?2";

/// Identity of a ledger file.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LedgerMeta {
    pub format: String,
    /// RunKey of `h_0 = H("crypto.v3.chain.genesis" ‖ RunKey)` (§5-7).
    pub genesis: RunKey,
}

/// Per-connection PRAGMAs of the writer.
pub(crate) fn apply_writer_pragmas(
    conn: &Connection,
    path: &Path,
    busy_timeout: Duration,
) -> Result<(), LedgerError> {
    let sqlite = || LedgerError::sqlite(path);
    conn.busy_timeout(busy_timeout).map_err(sqlite())?;
    conn.pragma_update(None, "synchronous", "FULL")
        .map_err(sqlite())?;
    conn.pragma_update(None, "wal_autocheckpoint", WAL_AUTOCHECKPOINT_PAGES)
        .map_err(sqlite())?;
    conn.pragma_update(None, "journal_size_limit", JOURNAL_SIZE_LIMIT_BYTES)
        .map_err(sqlite())?;
    Ok(())
}

pub(crate) fn is_empty_database(conn: &Connection, path: &Path) -> Result<bool, LedgerError> {
    let objects: i64 = conn
        .query_row("SELECT count(*) FROM sqlite_master", [], |row| row.get(0))
        .map_err(LedgerError::sqlite(path))?;
    Ok(objects == 0)
}

/// Creates the schema of a new, empty file in one exclusive transaction.
pub(crate) fn initialize(
    conn: &mut Connection,
    path: &Path,
    genesis: &RunKey,
) -> Result<(), LedgerError> {
    let sqlite = || LedgerError::sqlite(path);
    conn.pragma_update(None, "auto_vacuum", "NONE")
        .map_err(sqlite())?;
    let mode: String = conn
        .pragma_update_and_check(None, "journal_mode", "WAL", |row| row.get(0))
        .map_err(sqlite())?;
    if !mode.eq_ignore_ascii_case("wal") {
        return Err(LedgerError::NotALedger {
            path: path.to_path_buf(),
            reason: format!("journal_mode WAL not available (got {mode})"),
        });
    }
    let tx = conn
        .transaction_with_behavior(TransactionBehavior::Exclusive)
        .map_err(sqlite())?;
    tx.execute_batch(&build_schema_sql()).map_err(sqlite())?;
    tx.execute(INSERT_META_SQL, params![LEDGER_FORMAT, genesis.0.to_hex()])
        .map_err(sqlite())?;
    tx.commit().map_err(sqlite())
}

/// Refuses a file without the ledger tables, the append-only triggers, WAL mode or
/// `auto_vacuum=NONE`, or with another format label; returns its identity.
pub(crate) fn validate_schema(conn: &Connection, path: &Path) -> Result<LedgerMeta, LedgerError> {
    validate_schema_with_read_mode(conn, path, false)
}

/// Immutable SQLite connections may report transient DELETE mode although the original
/// main-file header attests WAL. Only this explicit standalone snapshot reader has that case.
pub(crate) fn validate_immutable_schema(
    conn: &Connection,
    path: &Path,
) -> Result<LedgerMeta, LedgerError> {
    validate_wal_snapshot_header(path)?;
    validate_schema_with_read_mode(conn, path, true)
}

pub(crate) fn validate_wal_snapshot_header(path: &Path) -> Result<(), LedgerError> {
    use std::io::Read;
    let mut header = [0_u8; 20];
    std::fs::File::open(path)
        .map_err(LedgerError::io(path))?
        .read_exact(&mut header)
        .map_err(LedgerError::io(path))?;
    if &header[..16] != b"SQLite format 3\0" || header[18] != 2 || header[19] != 2 {
        return Err(LedgerError::NotALedger {
            path: path.to_path_buf(),
            reason:
                "cold immutable main-file header does not attest SQLite WAL read/write versions"
                    .into(),
        });
    }
    Ok(())
}

fn validate_schema_with_read_mode(
    conn: &Connection,
    path: &Path,
    immutable: bool,
) -> Result<LedgerMeta, LedgerError> {
    let not_ledger = |reason: String| LedgerError::NotALedger {
        path: path.to_path_buf(),
        reason,
    };
    let sqlite = || LedgerError::sqlite(path);
    for (object, kind) in [("ledger", "table"), ("ledger_meta", "table")]
        .into_iter()
        .chain(TRIGGER_NAMES.iter().map(|name| (*name, "trigger")))
    {
        let present: i64 = conn
            .query_row(
                "SELECT count(*) FROM sqlite_master WHERE type = ?1 AND name = ?2",
                params![kind, object],
                |row| row.get(0),
            )
            .map_err(sqlite())?;
        if present != 1 {
            return Err(not_ledger(format!("{kind} {object} missing")));
        }
    }
    let mode: String = conn
        .pragma_query_value(None, "journal_mode", |row| row.get(0))
        .map_err(sqlite())?;
    let auto_vacuum: i64 = conn
        .pragma_query_value(None, "auto_vacuum", |row| row.get(0))
        .map_err(sqlite())?;
    let valid_mode =
        mode.eq_ignore_ascii_case("wal") || (immutable && mode.eq_ignore_ascii_case("delete"));
    if !valid_mode || auto_vacuum != 0 {
        return Err(not_ledger(format!(
            "journal_mode {mode} / auto_vacuum {auto_vacuum}, expected wal / 0"
        )));
    }
    let (format, genesis): (String, String) = conn
        .query_row(
            "SELECT format, genesis_run_key FROM ledger_meta WHERE id = 1",
            [],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .map_err(sqlite())?;
    if format != LEDGER_FORMAT {
        return Err(not_ledger(format!(
            "format {format}, expected {LEDGER_FORMAT}"
        )));
    }
    let genesis = Digest32::from_hex(&genesis)
        .map_err(|error| not_ledger(format!("genesis_run_key: {error}")))?;
    Ok(LedgerMeta {
        format,
        genesis: RunKey(genesis),
    })
}

/// Rows with `seq > after_seq`, ascending, at most `limit`.
pub(crate) fn read_page(
    conn: &Connection,
    path: &Path,
    after_seq: u64,
    limit: usize,
) -> Result<Vec<LedgerRow>, LedgerError> {
    let sqlite = || LedgerError::sqlite(path);
    let after = i64::try_from(after_seq)
        .map_err(|_| LedgerError::corrupt(path, after_seq, "seq beyond i64"))?;
    let limit = i64::try_from(limit).unwrap_or(i64::MAX);
    let mut statement = conn.prepare_cached(SELECT_PAGE_SQL).map_err(sqlite())?;
    let raw = statement
        .query_map(params![after, limit], |row| {
            Ok((
                row.get::<_, i64>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, i64>(2)?,
                row.get::<_, String>(3)?,
                row.get::<_, i64>(4)?,
                row.get::<_, Vec<u8>>(5)?,
            ))
        })
        .map_err(sqlite())?;
    let mut rows = Vec::new();
    for item in raw {
        let (seq, kind, available_at, payload, chain_seq, head) = item.map_err(sqlite())?;
        let seq = u64::try_from(seq).map_err(|_| LedgerError::corrupt(path, 0, "negative seq"))?;
        let kind = parse_kind(&kind)
            .ok_or_else(|| LedgerError::corrupt(path, seq, format!("unknown kind {kind:?}")))?;
        let chain_seq = u64::try_from(chain_seq)
            .map_err(|_| LedgerError::corrupt(path, seq, "negative chain_seq"))?;
        let chain_head = <[u8; 32]>::try_from(head.as_slice())
            .map(Digest32)
            .map_err(|_| LedgerError::corrupt(path, seq, "chain_head is not 32 bytes"))?;
        rows.push(LedgerRow {
            seq,
            kind,
            available_at: Ts(available_at),
            payload,
            chain_seq,
            chain_head,
        });
    }
    Ok(rows)
}
