//! Logical hashes of the lake (`manifest.v1.json` "Hashes", ARCHITECTURE.md §3-0 DP-7 · §5-6).
//!
//! - file `content_hash` and day leaf = `crate::retention::rows::LogicalHasher`
//!   (`crypto.v3.archive.rows.v2`: lake schema descriptor + canonical rows `crypto.v3.archive.row.v1`)
//!   over the rows in sort-key order — of one file, or of one UTC day of `open_time` across files;
//! - series `content_root` = `SHA-256("crypto.v3.lake.series.v1" ‖ 0x00 ‖ canonical JSON
//!   {"days":[["YYYY-MM-DD","<leaf>"],…],"lake_schema_sha256","stream","symbol","venue"})`, days
//!   ascending: independent of file boundaries and compression (T114);
//! - `seal.content_hash` = `SHA-256("crypto.v3.lake.seal.v1" ‖ 0x00 ‖ canonical JSON
//!   {"series":[[symbol, stream, content_root],…],"venue"})`, series in (symbol_rank, stream) order.
use crypto_domain::canonical::{encode_canonical, encode_hex, tagged_hash};
use crypto_domain::num::Dur;
use crypto_domain::symbol::{Symbol, Venue};
use serde_json::{Value, json};

use super::error::LakeError;
use super::paths::day_text;
use super::rows::LakeRow;
use super::schema::{LakeSchema, LakeStream, series_order_key, venue_name};
use crate::retention::rows::LogicalHasher;

pub const SERIES_ROOT_TAG: &str = "crypto.v3.lake.series.v1";
pub const SEAL_TAG: &str = "crypto.v3.lake.seal.v1";
/// Rows per record batch fed to the logical hasher (bounded memory per call).
const HASH_BATCH_ROWS: usize = 65_536;

/// `(YYYY-MM-DD, leaf hex)` of one UTC day.
pub type DayLeaf = (String, String);

/// Logical hash of `rows` (sorted by key) under the lake schema: a file's `content_hash`.
pub(crate) fn compute_rows_hash<R: LakeRow>(
    rows: &[R],
    schema: &LakeSchema,
) -> Result<String, LakeError> {
    let mut hasher = LogicalHasher::try_new(&schema.arrow_schema)?;
    for chunk in rows.chunks(HASH_BATCH_ROWS) {
        let batch =
            R::build_batch(chunk, &schema.arrow_schema).map_err(|e| LakeError::SeriesContract {
                series: schema.stream.name().to_string(),
                reason: format!("record batch of hashed rows: {e}"),
            })?;
        hasher.update_batch(&batch)?;
    }
    Ok(hasher.finalize().1)
}

/// Day leaves of `rows` (sorted by key, all rows of each day present), ascending by day.
pub(crate) fn compute_day_leaves<R: LakeRow>(
    rows: &[R],
    schema: &LakeSchema,
) -> Result<Vec<DayLeaf>, LakeError> {
    let day_of = |row: &R| row.open_time_us().div_euclid(Dur::DAY.0);
    let mut leaves = Vec::new();
    let mut start = 0;
    while let Some(first) = rows.get(start) {
        let day = day_of(first);
        let end = rows[start..]
            .iter()
            .position(|row| day_of(row) != day)
            .map_or(rows.len(), |offset| start + offset);
        leaves.push((
            day_text(first.open_time_us())?,
            compute_rows_hash(&rows[start..end], schema)?,
        ));
        start = end;
    }
    Ok(leaves)
}

/// Series `content_root` over its day leaves (ascending by day).
pub fn compute_content_root(
    venue: Venue,
    symbol: Symbol,
    stream: LakeStream,
    lake_schema_sha256: &str,
    days: &[DayLeaf],
) -> Result<String, LakeError> {
    let days: Vec<Value> = days.iter().map(|(day, leaf)| json!([day, leaf])).collect();
    let document = json!({
        "days": days,
        "lake_schema_sha256": lake_schema_sha256,
        "stream": stream.name(),
        "symbol": symbol.code(),
        "venue": venue_name(venue),
    });
    Ok(encode_hex(&tagged_hash(
        SERIES_ROOT_TAG,
        &encode_canonical(&document)?,
    )))
}

/// Venue `seal.content_hash` over `(symbol, stream, content_root)` of every series; the series are
/// put in (symbol_rank, stream) order here.
pub fn compute_seal_hash(
    venue: Venue,
    series: &[(Symbol, LakeStream, String)],
) -> Result<String, LakeError> {
    let mut ordered: Vec<&(Symbol, LakeStream, String)> = series.iter().collect();
    ordered.sort_by_key(|(symbol, stream, _)| series_order_key(*symbol, *stream));
    let entries: Vec<Value> = ordered
        .iter()
        .map(|(symbol, stream, root)| json!([symbol.code(), stream.name(), root]))
        .collect();
    let document = json!({"series": entries, "venue": venue_name(venue)});
    Ok(encode_hex(&tagged_hash(
        SEAL_TAG,
        &encode_canonical(&document)?,
    )))
}
