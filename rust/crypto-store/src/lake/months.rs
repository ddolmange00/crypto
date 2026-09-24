//! One pass over a staging job's files (`lake ingest`): every row rule, and per UTC month the merge
//! with the listed rows of that partition — same key and values = already present, same key and
//! other values = the whole job refused, new rows → one part file per month in the in-flight
//! directory, day leaves of every touched month.
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use super::error::LakeError;
use super::generation::to_i64;
use super::manifest::{FileEntry, SeriesEntry};
use super::part::{WrittenPart, write_part_file};
use super::paths::{MAX_SEQUENCE, MonthPartition, PartPath};
use super::publish::NewPart;
use super::rows::LakeRow;
use super::seal::{DayLeaf, compute_day_leaves};
use super::series::{find_revision_order_break, merge_sorted, read_merged_rows};
use super::staged_rows::{StagedFileReader, StagedRowCheck};
use super::staging::{StagedJob, StagingFile};

/// What the write of one job needs.
pub(crate) struct WriteContext<'a> {
    pub(crate) lake_root: &'a Path,
    pub(crate) staged: &'a StagedJob,
    pub(crate) series: Option<&'a SeriesEntry>,
    pub(crate) generation: i64,
    pub(crate) inflight: &'a Path,
}

/// New parts in the in-flight directory, day leaves of every touched month, row counts.
#[derive(Debug, Default)]
pub(crate) struct InflightPlan {
    pub(crate) parts: Vec<NewPart>,
    pub(crate) month_leaves: BTreeMap<String, Vec<DayLeaf>>,
    pub(crate) rows_added: u64,
    pub(crate) rows_already_present: u64,
}

pub(crate) fn series_error(staged: &StagedJob, reason: String) -> LakeError {
    LakeError::SeriesContract {
        series: format!("{}/{}", staged.job.symbol, staged.stream.name()),
        reason,
    }
}

/// Row count and open_time range of one staged file as read.
#[derive(Debug, Default)]
struct FileStats {
    rows: u64,
    min: Option<i64>,
    max: Option<i64>,
}

pub(crate) fn build_inflight_plan<R: LakeRow>(
    context: &WriteContext<'_>,
) -> Result<InflightPlan, LakeError> {
    let staged = context.staged;
    let mut check = StagedRowCheck::new(&staged.job, &staged.schema);
    let mut months = MonthWriter::<R>::new(context);
    for file in &staged.job.files {
        let path = staged.file_path(file);
        let mut reader = StagedFileReader::<R>::open(&path, &staged.schema)?;
        let mut stats = FileStats::default();
        while let Some((first, rows)) = reader.read_next()? {
            for (offset, row) in rows.into_iter().enumerate() {
                check.validate(&path, first + offset as u64, &row)?;
                stats.rows += 1;
                stats.min = Some(
                    stats
                        .min
                        .map_or(row.open_time_us(), |m| m.min(row.open_time_us())),
                );
                stats.max = Some(
                    stats
                        .max
                        .map_or(row.open_time_us(), |m| m.max(row.open_time_us())),
                );
                months.push(row)?;
            }
        }
        let (sha256, bytes) = reader.finish()?;
        validate_staged_file(&path, file, &stats, &sha256, bytes)?;
    }
    months.finish()
}

/// The file as read equals its `job.json` record (sha256, bytes, rows, open_time range).
fn validate_staged_file(
    path: &Path,
    file: &StagingFile,
    stats: &FileStats,
    sha256: &str,
    bytes: u64,
) -> Result<(), LakeError> {
    let text = |value: Option<i64>| value.map_or_else(|| "none".to_string(), |v| v.to_string());
    let checks = [
        ("sha256", file.sha256.clone(), sha256.to_string()),
        ("bytes", file.bytes.to_string(), bytes.to_string()),
        ("rows", file.rows.to_string(), stats.rows.to_string()),
        (
            "min_open_time_us",
            file.min_open_time_us.to_string(),
            text(stats.min),
        ),
        (
            "max_open_time_us",
            file.max_open_time_us.to_string(),
            text(stats.max),
        ),
    ];
    match checks
        .into_iter()
        .find(|(_, expected, actual)| expected != actual)
    {
        Some((field, expected, actual)) => Err(LakeError::StagedFileMismatch {
            path: path.to_path_buf(),
            field: field.to_string(),
            expected,
            actual,
        }),
        None => Ok(()),
    }
}

/// Collects the staged rows of one UTC month (rows arrive in key order, so a month is contiguous)
/// and, when the month changes, merges them with the listed rows of that partition.
struct MonthWriter<'a, R> {
    context: &'a WriteContext<'a>,
    plan: InflightPlan,
    month: Option<MonthPartition>,
    buffer: Vec<R>,
}

impl<'a, R: LakeRow> MonthWriter<'a, R> {
    fn new(context: &'a WriteContext<'a>) -> Self {
        Self {
            context,
            plan: InflightPlan::default(),
            month: None,
            buffer: Vec::new(),
        }
    }

    fn push(&mut self, row: R) -> Result<(), LakeError> {
        let month = MonthPartition::of(row.open_time_us())?;
        if self.month != Some(month) {
            self.flush()?;
            self.month = Some(month);
        }
        self.buffer.push(row);
        Ok(())
    }

    fn flush(&mut self) -> Result<(), LakeError> {
        let Some(month) = self.month else {
            return Ok(());
        };
        let staged_rows = std::mem::take(&mut self.buffer);
        let partition = month.text();
        let schema = &self.context.staged.schema;
        let listed = match self.context.series {
            Some(series) => series.files_in(&partition),
            None => Vec::new(),
        };
        let existing = read_merged_rows::<R>(self.context.lake_root, schema, &listed)?;
        let (new_rows, present) = split_new_rows(staged_rows, &existing, &partition)?;
        let merged = merge_sorted(existing, new_rows.clone());
        if let Some((open_time_us, revision)) = find_revision_order_break(&merged) {
            return Err(LakeError::RevisionNotLater {
                open_time_us,
                revision,
                partition,
            });
        }
        if !new_rows.is_empty() {
            let part = self.write_part(month, &new_rows)?;
            self.plan.parts.push(part);
        }
        self.plan.rows_added += new_rows.len() as u64;
        self.plan.rows_already_present += present;
        self.plan
            .month_leaves
            .insert(partition, compute_day_leaves(&merged, schema)?);
        Ok(())
    }

    fn write_part(&self, month: MonthPartition, rows: &[R]) -> Result<NewPart, LakeError> {
        let staged = self.context.staged;
        let sequence = u32::try_from(self.plan.parts.len())
            .ok()
            .filter(|sequence| *sequence <= MAX_SEQUENCE)
            .ok_or_else(|| series_error(staged, format!("more than {MAX_SEQUENCE} part files")))?;
        let part = PartPath {
            venue: staged.job.venue,
            symbol: staged.job.symbol,
            stream: R::STREAM,
            partition: month,
            generation: self.context.generation,
            sequence,
        };
        let inflight = self.context.inflight.join(part.file_name());
        let written = write_part_file(&inflight, rows, &staged.schema, staged.schema.zstd_level)?;
        Ok(NewPart {
            entry: build_file_entry(&part, rows, &written)?,
            inflight,
        })
    }

    fn finish(mut self) -> Result<InflightPlan, LakeError> {
        self.flush()?;
        Ok(self.plan)
    }
}

/// Staged rows of one month split against the listed rows of the partition (both in key order):
/// new rows, and the count of rows already present with identical values. A listed row of the same
/// key with other values refuses the job.
fn split_new_rows<R: LakeRow>(
    staged: Vec<R>,
    existing: &[R],
    partition: &str,
) -> Result<(Vec<R>, u64), LakeError> {
    let mut new_rows = Vec::new();
    let mut present = 0;
    let mut index = 0;
    for row in staged {
        while existing
            .get(index)
            .is_some_and(|listed| listed.key() < row.key())
        {
            index += 1;
        }
        match existing.get(index) {
            Some(listed) if listed.key() == row.key() => {
                if *listed != row {
                    return Err(LakeError::KeyConflict {
                        open_time_us: row.open_time_us(),
                        revision: row.revision(),
                        existing: format!("partition {partition} of the lake series"),
                    });
                }
                present += 1;
            }
            _ => new_rows.push(row),
        }
    }
    Ok((new_rows, present))
}

/// Manifest record of a new part file (`rows` non-empty, in key order).
pub(crate) fn build_file_entry<R: LakeRow>(
    part: &PartPath,
    rows: &[R],
    written: &WrittenPart,
) -> Result<FileEntry, LakeError> {
    let (Some(first), Some(last)) = (rows.first(), rows.last()) else {
        return Err(LakeError::IntegrityMismatch {
            path: PathBuf::from(part.text()),
            reason: "a part file needs at least one row".to_string(),
        });
    };
    let first_revision = i64::from(first.revision());
    let revisions = rows.iter().map(|row| i64::from(row.revision()));
    Ok(FileEntry {
        path: part.text(),
        partition: part.partition.text(),
        rows: to_i64(rows.len() as u64)?,
        bytes: to_i64(written.bytes)?,
        sha256: written.sha256.clone(),
        content_hash: written.content_hash.clone(),
        min_open_time_us: first.open_time_us(),
        max_open_time_us: last.open_time_us(),
        min_revision: revisions.clone().fold(first_revision, i64::min),
        max_revision: revisions.fold(first_revision, i64::max),
        generation: part.generation,
    })
}
