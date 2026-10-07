//! Full-ledger verification (ARCHITECTURE.md §5-7 chain, §6-4 recovery): seq 1, 2, … without a
//! gap, every payload canonical and within the row limit, every transition row's stored
//! `chain_seq` = the next chained ordinal `n` and its stored head = the recomputed `h_n`, every
//! `Checkpoint` row carrying the running `(ordinal, h)` in its payload and columns, and every
//! digest-path row's content file present with its recorded sha256 and length (the same check the
//! writer makes before committing such a row). Any violation refuses the ledger
//! ([`LedgerError::Corrupt`]); nothing is repaired.
use std::path::Path;

use crypto_domain::canonical::encode_canonical;
use crypto_domain::fingerprint::{DecisionChain, RunKey};
use crypto_domain::transition::DurableTransitionKind;
use rusqlite::Connection;
use serde_json::Value;

use super::blob::{blob_dir_of, read_blob};
use super::error::LedgerError;
use super::record::{
    CheckpointRecord, ExternalPayloadRef, LedgerRow, claims_external_key,
    compute_transition_digest, kind_name, parse_external_ref,
};
use super::schema::{ROW_PAYLOAD_LIMIT_BYTES, read_page};

/// Verified end of a ledger: where the next append continues.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LedgerTail {
    /// Last ledger seq (0 = empty ledger).
    pub last_seq: u64,
    /// Chain after the last chained transition; `chain.last_seq` = its chained ordinal (count of
    /// non-checkpoint rows), never a ledger seq.
    pub chain: DecisionChain,
    /// Chained transitions since the last `Checkpoint` row.
    pub chained_since_mark: u64,
}

impl LedgerTail {
    pub fn genesis(genesis: &RunKey) -> LedgerTail {
        LedgerTail {
            last_seq: 0,
            chain: DecisionChain::genesis(genesis),
            chained_since_mark: 0,
        }
    }
}

/// Streams every row in pages of `page_rows` and verifies it (module docs).
pub(crate) fn verify_ledger(
    conn: &Connection,
    path: &Path,
    genesis: &RunKey,
    page_rows: usize,
) -> Result<LedgerTail, LedgerError> {
    verify_ledger_with_payload_reader(conn, path, genesis, page_rows, |reference| {
        read_blob(&blob_dir_of(path), reference).map(|_| ())
    })
}

/// Same row/chain pass; a checked read owner supplies only physical payload lookup.
pub(crate) fn verify_ledger_with_payload_reader(
    conn: &Connection,
    path: &Path,
    genesis: &RunKey,
    page_rows: usize,
    mut read_payload: impl FnMut(&ExternalPayloadRef) -> Result<(), LedgerError>,
) -> Result<LedgerTail, LedgerError> {
    let mut tail = LedgerTail::genesis(genesis);
    loop {
        let page = read_page(conn, path, tail.last_seq, page_rows)?;
        if page.is_empty() {
            return Ok(tail);
        }
        for row in &page {
            tail = verify_row(path, tail, row, &mut read_payload)?;
        }
    }
}

fn verify_row(
    path: &Path,
    mut tail: LedgerTail,
    row: &LedgerRow,
    read_payload: &mut impl FnMut(&ExternalPayloadRef) -> Result<(), LedgerError>,
) -> Result<LedgerTail, LedgerError> {
    let corrupt = |reason: String| LedgerError::corrupt(path, row.seq, reason);
    if row.seq != tail.last_seq + 1 {
        return Err(corrupt(format!(
            "seq gap: expected {}, found {}",
            tail.last_seq + 1,
            row.seq
        )));
    }
    let value = validate_payload(row).map_err(corrupt)?;
    if claims_external_key(&value) {
        let reference = parse_external_ref(&value)
            .ok_or_else(|| corrupt("malformed digest-path reference".to_string()))?;
        read_payload(&reference)
            .map_err(|error| corrupt(format!("digest-path content: {error}")))?;
    }
    match row.kind {
        DurableTransitionKind::SegmentOpened | DurableTransitionKind::SegmentSealed => {
            return Err(corrupt(format!(
                "{:?} row in a single-file ledger (rotation is not implemented, I34-b)",
                row.kind
            )));
        }
        DurableTransitionKind::Checkpoint => {
            let record: CheckpointRecord = serde_json::from_value(value)
                .map_err(|error| corrupt(format!("checkpoint payload: {error}")))?;
            let running = (tail.chain.last_seq, tail.chain.head);
            if (record.chain.seq, record.chain.head) != running
                || (row.chain_seq, row.chain_head) != running
            {
                return Err(corrupt(format!(
                    "checkpoint chain ({}, {:?}) differs from the running chain ({}, {:?})",
                    record.chain.seq, record.chain.head, running.0, running.1
                )));
            }
            tail.chained_since_mark = 0;
        }
        kind => {
            let name = kind_name(kind).map_err(|error| corrupt(error.to_string()))?;
            let digest = compute_transition_digest(&name, row.available_at, &row.payload);
            let ordinal = tail.chain.last_seq + 1;
            if row.chain_seq != ordinal {
                return Err(corrupt(format!(
                    "chain_seq {} is not the next chained ordinal {ordinal}",
                    row.chain_seq
                )));
            }
            let head = tail
                .chain
                .push(ordinal, digest)
                .map_err(|error| corrupt(error.to_string()))?;
            if head != row.chain_head {
                return Err(corrupt(format!(
                    "chain mismatch: stored {:?}, recomputed {:?}",
                    row.chain_head, head
                )));
            }
            tail.chained_since_mark += 1;
        }
    }
    tail.last_seq = row.seq;
    Ok(tail)
}

/// Payload = canonical JSON object within the row limit; returns the parsed value.
fn validate_payload(row: &LedgerRow) -> Result<Value, String> {
    if row.payload.len() > ROW_PAYLOAD_LIMIT_BYTES {
        return Err(format!(
            "payload {} bytes above the row limit",
            row.payload.len()
        ));
    }
    let value: Value =
        serde_json::from_str(&row.payload).map_err(|error| format!("payload json: {error}"))?;
    if !value.is_object() {
        return Err("payload is not a JSON object".to_string());
    }
    let canonical = encode_canonical(&value).map_err(|error| error.to_string())?;
    if canonical != row.payload.as_bytes() {
        return Err("payload is not canonical JSON".to_string());
    }
    Ok(value)
}
