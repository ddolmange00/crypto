//! Separate typed activation transport through the original e-file read-only owner.
//! Its local sequence never advances authority, RegistryJournal or a native Tape cursor.
use super::{InboxReadError, InboxReadLimits, open_readonly_inbox, validate_schema};
use crypto_domain::canonical::encode_canonical;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::strategy_activation::{ACTIVATION_SCHEMA, PackageActivation};
use rusqlite::Connection;
use std::path::Path;

pub const ACTIVATION_CALLER: &str = "native:scripts.ops.crypto_ctl.queue_native_activation";
const TABLE: &str = "CREATE TABLE package_activation(seq INTEGER PRIMARY KEY AUTOINCREMENT, command_id TEXT NOT NULL UNIQUE, nonce TEXT NOT NULL UNIQUE, request_hash TEXT NOT NULL, request_body BLOB NOT NULL, requested_by TEXT NOT NULL, submitted_at_us INTEGER NOT NULL)";

#[derive(Debug, Clone, Copy)]
pub struct ActivationReadLimits {
    pub inbox: InboxReadLimits,
    /// Existing RegistryLimits, supplied by the native assembly owner.
    pub max_request_bytes: usize,
    pub max_command_receipts: usize,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ActivationInboxRow {
    pub transport_seq: i64,
    pub request: PackageActivation,
    pub request_hash: Digest32,
    pub requested_by: String,
    pub submitted_at: Ts,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ActivationInboxRows {
    pub rows: Vec<ActivationInboxRow>,
    pub more_pending: bool,
}

/// A missing table is an empty activation transport (legacy kill-only inbox).
/// All files, lock/journal peak, busy timeout and query-only ownership use the existing opener.
pub fn read_activation_rows(
    path: &Path,
    after_transport_seq: i64,
    limits: ActivationReadLimits,
) -> Result<ActivationInboxRows, InboxReadError> {
    if after_transport_seq < 0
        || limits.max_request_bytes == 0
        || limits.max_request_bytes > limits.inbox.max_text_bytes
        || limits.max_command_receipts == 0
    {
        return Err(InboxReadError::Budget);
    }
    let connection = open_readonly_inbox(path, limits.inbox)?;
    validate_schema(&connection, limits.inbox.max_text_bytes)?;
    let exists: bool = connection.query_row(
        "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='package_activation')",
        [], |row| row.get(0),
    ).map_err(|_| InboxReadError::Schema)?;
    if !exists {
        return Ok(ActivationInboxRows {
            rows: Vec::new(),
            more_pending: false,
        });
    }
    validate_activation_schema(&connection, limits)?;
    let mut statement = connection
        .prepare(
            "SELECT seq,command_id,nonce,request_hash,request_body,requested_by,submitted_at_us \
         FROM package_activation WHERE seq > ?1 ORDER BY seq LIMIT ?2",
        )
        .map_err(|_| InboxReadError::Schema)?;
    let mut cursor = statement
        .query((after_transport_seq, limits.inbox.max_rows as i64 + 1))
        .map_err(|_| InboxReadError::Sqlite)?;
    let mut rows = Vec::new();
    let mut bytes = 0usize;
    let mut previous = after_transport_seq;
    let mut more_pending = false;
    while let Some(row) = cursor.next().map_err(|_| InboxReadError::Sqlite)? {
        if rows.len() == limits.inbox.max_rows {
            more_pending = true;
            break;
        }
        let seq = row
            .get_ref(0)
            .map_err(|_| InboxReadError::Malformed)?
            .as_i64()
            .map_err(|_| InboxReadError::Malformed)?;
        let command_id = text(row, 1)?;
        let nonce = text(row, 2)?;
        let request_hash = text(row, 3)?;
        let body = row
            .get_ref(4)
            .map_err(|_| InboxReadError::Malformed)?
            .as_blob()
            .map_err(|_| InboxReadError::Malformed)?;
        let caller = text(row, 5)?;
        let submitted_at = row
            .get_ref(6)
            .map_err(|_| InboxReadError::Malformed)?
            .as_i64()
            .map_err(|_| InboxReadError::Malformed)?;
        if seq <= previous
            || submitted_at < 0
            || caller != ACTIVATION_CALLER
            || body.len() > limits.max_request_bytes
        {
            return Err(InboxReadError::Malformed);
        }
        let owned_bytes = [
            command_id.len(),
            nonce.len(),
            request_hash.len(),
            caller.len(),
            body.len(),
        ]
        .into_iter()
        .try_fold(0usize, usize::checked_add)
        .ok_or(InboxReadError::Budget)?;
        if [command_id, nonce, request_hash, caller]
            .iter()
            .any(|value| value.len() > limits.inbox.max_single_text_bytes)
            || owned_bytes > limits.inbox.max_text_bytes
        {
            return Err(InboxReadError::Budget);
        }
        if owned_bytes > limits.inbox.max_text_bytes.saturating_sub(bytes) {
            more_pending = true;
            break;
        }
        let request = decode_original_request(body, request_hash, limits.max_request_bytes)?;
        if request.command_id != command_id || request.nonce != nonce {
            return Err(InboxReadError::Malformed);
        }
        bytes += owned_bytes;
        previous = seq;
        rows.push(ActivationInboxRow {
            transport_seq: seq,
            request,
            request_hash: Digest32::from_hex(request_hash)
                .map_err(|_| InboxReadError::Malformed)?,
            requested_by: caller.to_owned(),
            submitted_at: Ts(submitted_at),
        });
    }
    Ok(ActivationInboxRows { rows, more_pending })
}

pub fn decode_original_request(
    body: &[u8],
    expected_hash: &str,
    max_bytes: usize,
) -> Result<PackageActivation, InboxReadError> {
    if max_bytes == 0 || body.len() > max_bytes {
        return Err(InboxReadError::Budget);
    }
    let request: PackageActivation =
        serde_json::from_slice(body).map_err(|_| InboxReadError::Malformed)?;
    if request.schema != ACTIVATION_SCHEMA
        || request.command_id.trim().is_empty()
        || request.nonce.trim().is_empty()
        || request.requested_at.0 < 0
    {
        return Err(InboxReadError::Malformed);
    }
    let hash = canonical_digest("crypto.v3.PackageActivation.v1", &request)
        .map_err(|_| InboxReadError::Malformed)?;
    let value = serde_json::to_value(&request).map_err(|_| InboxReadError::Malformed)?;
    if hash.to_hex() != expected_hash
        || encode_canonical(&value).map_err(|_| InboxReadError::Malformed)? != body
    {
        return Err(InboxReadError::Malformed);
    }
    Ok(request)
}

fn text<'a>(row: &'a rusqlite::Row<'_>, index: usize) -> Result<&'a str, InboxReadError> {
    row.get_ref(index)
        .map_err(|_| InboxReadError::Malformed)?
        .as_str()
        .map_err(|_| InboxReadError::Malformed)
}

fn validate_activation_schema(
    connection: &Connection,
    limits: ActivationReadLimits,
) -> Result<(), InboxReadError> {
    let sql: String = connection
        .query_row(
            "SELECT CASE WHEN length(CAST(sql AS BLOB)) <= ?1 THEN sql ELSE NULL END \
         FROM sqlite_master WHERE type='table' AND name='package_activation'",
            [i64::try_from(limits.inbox.max_text_bytes).map_err(|_| InboxReadError::Budget)?],
            |row| row.get(0),
        )
        .map_err(|_| InboxReadError::Schema)?;
    if sql != TABLE {
        return Err(InboxReadError::Schema);
    }
    let count: i64 = connection
        .query_row("SELECT count(*) FROM package_activation", [], |row| {
            row.get(0)
        })
        .map_err(|_| InboxReadError::Sqlite)?;
    if usize::try_from(count).map_err(|_| InboxReadError::Malformed)? > limits.max_command_receipts
    {
        return Err(InboxReadError::Budget);
    }
    Ok(())
}

#[cfg(test)]
mod tests;
