//! Series-level helpers shared by ingest, compaction and verify: rows of a partition merged
//! across its files in key order, the revision order rule, and the series day leaves over every
//! partition.
//!
//! Cost note: a new generation recomputes the day leaves of every partition of the written series
//! (the manifest keeps only `content_root`, not the leaves), so an ingest reads — and re-verifies —
//! all part files of its series once, one month partition in memory at a time.
use std::collections::BTreeMap;
use std::path::Path;

use super::error::LakeError;
use super::manifest::FileEntry;
use super::part::verify_part_file;
use super::paths::resolve_lake_path;
use super::rows::LakeRow;
use super::schema::LakeSchema;
use super::seal::{DayLeaf, compute_day_leaves};

/// Rows of `files` (one partition) in key order. Each file is first re-verified against its
/// manifest record (regular file, bytes, sha256, schema, rows, key order, ranges, content_hash): a
/// listed file that changed is never merged into a new generation. A difference, or a key held by
/// two listed files, is [`LakeError::IntegrityMismatch`].
pub(crate) fn read_merged_rows<R: LakeRow>(
    lake_root: &Path,
    schema: &LakeSchema,
    files: &[&FileEntry],
) -> Result<Vec<R>, LakeError> {
    let mut rows = Vec::new();
    for file in files {
        match verify_part_file::<R>(lake_root, schema, file) {
            (failures, Some(file_rows)) if failures.is_empty() => rows.extend(file_rows),
            (failures, _) => {
                return Err(LakeError::IntegrityMismatch {
                    path: resolve_lake_path(lake_root, &file.path),
                    reason: failures
                        .iter()
                        .map(ToString::to_string)
                        .collect::<Vec<_>>()
                        .join("; "),
                });
            }
        }
    }
    rows.sort_by_key(|row| row.key());
    if let Some(pair) = rows.windows(2).find(|pair| pair[0].key() == pair[1].key()) {
        return Err(LakeError::IntegrityMismatch {
            path: lake_root.to_path_buf(),
            reason: format!("key {:?} is held by two listed files", pair[0].key()),
        });
    }
    Ok(rows)
}

/// First `(open_time_us, revision)` of key-sorted `rows` whose `available_at` is not after the
/// revision before it of the same `open_time` (T115: a correction becomes available strictly
/// later than the revision it corrects).
pub(crate) fn find_revision_order_break<R: LakeRow>(rows: &[R]) -> Option<(i64, i32)> {
    rows.windows(2)
        .find(|pair| {
            pair[0].open_time_us() == pair[1].open_time_us()
                && pair[0].available_at_us() >= pair[1].available_at_us()
        })
        .map(|pair| pair[1].key())
}

/// Merges two key-sorted row sets without common keys.
pub(crate) fn merge_sorted<R: LakeRow>(left: Vec<R>, right: Vec<R>) -> Vec<R> {
    let mut merged = Vec::with_capacity(left.len() + right.len());
    let mut right = right.into_iter().peekable();
    for row in left {
        while let Some(next) = right.next_if(|next| next.key() < row.key()) {
            merged.push(next);
        }
        merged.push(row);
    }
    merged.extend(right);
    merged
}

/// Day leaves of the whole series `files`, ascending: a partition in `known` (merged rows the
/// caller already hashed) is taken from it, every other partition is read from its files.
pub(crate) fn compute_series_days<R: LakeRow>(
    lake_root: &Path,
    schema: &LakeSchema,
    files: &[FileEntry],
    known: &BTreeMap<String, Vec<DayLeaf>>,
) -> Result<Vec<DayLeaf>, LakeError> {
    let mut partitions: Vec<&str> = files.iter().map(|f| f.partition.as_str()).collect();
    partitions.sort();
    partitions.dedup();
    let mut days = Vec::new();
    for partition in partitions {
        match known.get(partition) {
            Some(leaves) => days.extend(leaves.iter().cloned()),
            None => {
                let listed: Vec<&FileEntry> =
                    files.iter().filter(|f| f.partition == partition).collect();
                let rows = read_merged_rows::<R>(lake_root, schema, &listed)?;
                days.extend(compute_day_leaves(&rows, schema)?);
            }
        }
    }
    Ok(days)
}

/// `(rows, min open_time, max open_time)` of a series file list.
pub(crate) fn compute_series_totals(files: &[FileEntry]) -> (i64, Option<i64>, Option<i64>) {
    (
        files.iter().map(|f| f.rows).sum(),
        files.iter().map(|f| f.min_open_time_us).min(),
        files.iter().map(|f| f.max_open_time_us).max(),
    )
}
