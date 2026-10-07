//! Bounded SQLite read-only substrate. Only Python operator_command owns inbox writes.
use rusqlite::{Connection, OpenFlags};
use std::collections::BTreeSet;
use std::path::Path;
use std::time::Duration;
use thiserror::Error;

pub mod activation;

#[derive(Debug, Clone, Copy)]
pub struct InboxReadLimits {
    pub max_file_bytes: u64,
    pub max_rows: usize,
    pub max_text_bytes: usize,
    pub max_single_text_bytes: usize,
    pub busy_timeout: Duration,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct InboxRow {
    pub seq: i64,
    pub nonce: String,
    pub command: String,
    pub reason: String,
    pub requested_by: String,
    pub requested_at_us: i64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct InboxRows {
    pub rows: Vec<InboxRow>,
    pub more_pending: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Error)]
pub enum InboxReadError {
    #[error("operator inbox is missing")]
    Missing,
    #[error("operator inbox file cannot be read")]
    Io,
    #[error("operator inbox SQLite read failed")]
    Sqlite,
    #[error("operator inbox schema differs")]
    Schema,
    #[error("operator inbox read budget exceeded or invalid")]
    Budget,
    #[error("operator inbox original column type is invalid")]
    Malformed,
    #[error("operator inbox no longer contains the durable native cursor")]
    Cursor,
}

pub fn read_inbox_rows(
    path: &Path,
    after_seq: i64,
    genesis_at_us: i64,
    limits: InboxReadLimits,
) -> Result<InboxRows, InboxReadError> {
    if after_seq < 0 || genesis_at_us < 0 {
        return Err(InboxReadError::Budget);
    }
    let connection = open_readonly_inbox(path, limits)?;
    validate_schema(&connection, limits.max_text_bytes)?;
    read_operator_rows(&connection, after_seq, genesis_at_us, limits)
}

fn open_readonly_inbox(path: &Path, limits: InboxReadLimits) -> Result<Connection, InboxReadError> {
    if limits.max_rows == 0
        || limits.max_rows >= i64::MAX as usize
        || limits.max_file_bytes == 0
        || limits.max_text_bytes == 0
        || limits.max_single_text_bytes == 0
        || limits.busy_timeout.is_zero()
    {
        return Err(InboxReadError::Budget);
    }
    validate_files(path, limits.max_file_bytes)?;
    let connection = Connection::open_with_flags(
        path,
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )
    .map_err(|_| InboxReadError::Sqlite)?;
    connection
        .busy_timeout(limits.busy_timeout)
        .map_err(|_| InboxReadError::Sqlite)?;
    connection
        .execute_batch("PRAGMA query_only=ON; BEGIN;")
        .map_err(|_| InboxReadError::Sqlite)?;
    Ok(connection)
}

fn read_operator_rows(
    connection: &Connection,
    after_seq: i64,
    genesis_at_us: i64,
    limits: InboxReadLimits,
) -> Result<InboxRows, InboxReadError> {
    if after_seq > 0 {
        let exists: bool = connection
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM operator_command WHERE seq=?1)",
                [after_seq],
                |row| row.get(0),
            )
            .map_err(|_| InboxReadError::Sqlite)?;
        if !exists {
            return Err(InboxReadError::Cursor);
        }
    }
    let mut statement = connection
        .prepare(
            "SELECT seq, nonce, command, reason, requested_by, requested_at_us \
         FROM operator_command WHERE seq > ?1 AND \
         (requested_at_us >= ?2 OR typeof(requested_at_us) != 'integer') \
         ORDER BY seq LIMIT ?3",
        )
        .map_err(|_| InboxReadError::Schema)?;
    let mut cursor = statement
        .query((after_seq, genesis_at_us, limits.max_rows as i64 + 1))
        .map_err(|_| InboxReadError::Sqlite)?;
    let mut rows = Vec::new();
    let mut text_bytes = 0usize;
    let mut more_pending = false;
    while let Some(row) = cursor.next().map_err(|_| InboxReadError::Sqlite)? {
        if rows.len() == limits.max_rows {
            more_pending = true;
            break;
        }
        let seq = row
            .get_ref(0)
            .map_err(|_| InboxReadError::Malformed)?
            .as_i64()
            .map_err(|_| InboxReadError::Malformed)?;
        let requested_at_us = row
            .get_ref(5)
            .map_err(|_| InboxReadError::Malformed)?
            .as_i64()
            .map_err(|_| InboxReadError::Malformed)?;
        let mut text = Vec::with_capacity(4);
        for index in 1..=4 {
            let value = row
                .get_ref(index)
                .map_err(|_| InboxReadError::Malformed)?
                .as_str()
                .map_err(|_| InboxReadError::Malformed)?;
            text_bytes = text_bytes
                .checked_add(value.len())
                .ok_or(InboxReadError::Budget)?;
            if value.len() > limits.max_single_text_bytes || text_bytes > limits.max_text_bytes {
                return Err(InboxReadError::Budget);
            }
            text.push(value.to_owned());
        }
        let mut text = text.into_iter();
        rows.push(InboxRow {
            seq,
            nonce: text.next().ok_or(InboxReadError::Malformed)?,
            command: text.next().ok_or(InboxReadError::Malformed)?,
            reason: text.next().ok_or(InboxReadError::Malformed)?,
            requested_by: text.next().ok_or(InboxReadError::Malformed)?,
            requested_at_us,
        });
    }
    Ok(InboxRows { rows, more_pending })
}

fn validate_files(path: &Path, limit: u64) -> Result<(), InboxReadError> {
    let metadata = std::fs::symlink_metadata(path).map_err(|error| {
        if error.kind() == std::io::ErrorKind::NotFound {
            InboxReadError::Missing
        } else {
            InboxReadError::Io
        }
    })?;
    if !metadata.file_type().is_file() {
        return Err(InboxReadError::Io);
    }
    let mut bytes = metadata.len();
    for suffix in ["-wal", "-shm", "-journal", ".lock"] {
        let mut sidecar = path.as_os_str().to_os_string();
        sidecar.push(suffix);
        match std::fs::symlink_metadata(Path::new(&sidecar)) {
            Ok(meta) if meta.file_type().is_file() => {
                bytes = bytes
                    .checked_add(meta.len())
                    .ok_or(InboxReadError::Budget)?;
            }
            Ok(_) => return Err(InboxReadError::Io),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
            Err(_) => return Err(InboxReadError::Io),
        }
    }
    if bytes > limit {
        return Err(InboxReadError::Budget);
    }
    Ok(())
}

fn validate_schema(connection: &Connection, max_schema_bytes: usize) -> Result<(), InboxReadError> {
    let mut statement = connection
        .prepare(
            "SELECT name,type,pk,\"notnull\" FROM pragma_table_info('operator_command') LIMIT 7",
        )
        .map_err(|_| InboxReadError::Schema)?;
    let columns = statement
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, i64>(2)?,
                row.get::<_, i64>(3)?,
            ))
        })
        .map_err(|_| InboxReadError::Schema)?
        .collect::<Result<Vec<_>, _>>()
        .map_err(|_| InboxReadError::Schema)?;
    let expected = [
        ("seq", "INTEGER", 1, 0),
        ("nonce", "TEXT", 0, 0),
        ("command", "TEXT", 0, 0),
        ("reason", "TEXT", 0, 1),
        ("requested_by", "TEXT", 0, 0),
        ("requested_at_us", "INTEGER", 0, 0),
    ];
    if columns.len() != expected.len()
        || !columns
            .iter()
            .zip(expected)
            .all(|((name, kind, pk, not_null), (n, k, p, nn))| {
                name == n && kind.eq_ignore_ascii_case(k) && *pk == p && *not_null == nn
            })
    {
        return Err(InboxReadError::Schema);
    }
    let sql: String = connection
        .query_row(
            "SELECT CASE WHEN length(CAST(sql AS BLOB)) <= ?1 THEN sql ELSE NULL END \
             FROM sqlite_master WHERE type='table' AND name='operator_command'",
            [i64::try_from(max_schema_bytes).map_err(|_| InboxReadError::Budget)?],
            |row| row.get(0),
        )
        .map_err(|_| InboxReadError::Schema)?;
    if !sql.to_ascii_uppercase().contains("AUTOINCREMENT") {
        return Err(InboxReadError::Schema);
    }
    let mut indices = connection
        .prepare(
            "SELECT name,\"unique\",partial FROM pragma_index_list('operator_command') LIMIT 2",
        )
        .map_err(|_| InboxReadError::Schema)?;
    let indices = indices
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, i64>(1)?,
                row.get::<_, i64>(2)?,
            ))
        })
        .map_err(|_| InboxReadError::Schema)?
        .collect::<Result<Vec<_>, _>>()
        .map_err(|_| InboxReadError::Schema)?;
    let mut unique_nonce = false;
    if indices.len() != 1 {
        return Err(InboxReadError::Schema);
    }
    for (name, unique, partial) in indices {
        if unique != 1 || partial != 0 {
            continue;
        }
        // Bind the index name through SQLite's table-valued pragma; never interpolate SQL.
        let mut index = connection
            .prepare("SELECT name FROM pragma_index_info(?1) LIMIT 2")
            .map_err(|_| InboxReadError::Schema)?;
        let columns = index
            .query_map([name], |row| row.get::<_, String>(0))
            .map_err(|_| InboxReadError::Schema)?
            .collect::<Result<BTreeSet<_>, _>>()
            .map_err(|_| InboxReadError::Schema)?;
        unique_nonce |= columns == BTreeSet::from(["nonce".to_string()]);
    }
    if !unique_nonce {
        return Err(InboxReadError::Schema);
    }
    Ok(())
}

#[cfg(test)]
mod tests;
