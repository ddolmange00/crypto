//! Lake layout under the lake root (production `data/lake`, ARCHITECTURE.md §3-2 rows f·g):
//!
//! - `<venue>/<symbol>/<stream>/year=<yyyy>/month=<mm>/part-<gen:06>-<seq:04>.parquet` — part files;
//! - `_manifests/<venue>.json` — the venue manifest, the truth of which part files exist;
//! - `_staging/<job_id>/` — a Python staging job (`job.json` + `part-NNNNNN.arrows`), plus this
//!   writer's in-flight directory `_staging/<job_id>/.inflight/`; `_staging/.compact/` holds the
//!   in-flight file of a compaction; `_staging/_download/<venue>/…` holds Python's
//!   CHECKSUM-verified source downloads (abandoned staging: `super::staging_gc`);
//! - `.writer.lock` — the single-writer lock (DP-1).
use std::path::{Component, Path, PathBuf};

use crypto_domain::num::Dur;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::{civil_from_days, days_from_civil};

use super::error::LakeError;
use super::schema::{LakeStream, venue_name};

pub const MANIFESTS_DIR: &str = "_manifests";
pub const STAGING_DIR: &str = "_staging";
pub const JOB_FILE: &str = "job.json";
/// Name prefix of the DuckDB catalog files at the lake root (ARCHITECTURE.md §3-2 row r
/// `data/lake/_catalog.duckdb`), counted in the lake's zone.
pub const CATALOG_PREFIX: &str = "_catalog";
/// In-flight directory of a write (inside the job's staging directory for an ingest).
pub const INFLIGHT_DIR: &str = ".inflight";
/// Staging entry of a compaction's in-flight file (a name no job_id can take).
pub const COMPACT_STAGING: &str = ".compact";
/// Staging entry of Python's source downloads (`crypto_etl.sources.binance_vision.DOWNLOAD_DIR`;
/// a name no job_id can take).
pub const DOWNLOAD_STAGING: &str = "_download";
const PART_PREFIX: &str = "part-";
const PART_SUFFIX: &str = ".parquet";
/// Width of `<gen>` and `<seq>` in part file names (`part-<gen:06>-<seq:04>.parquet`).
const GENERATION_DIGITS: usize = 6;
const SEQUENCE_DIGITS: usize = 4;
pub const MAX_GENERATION: i64 = 999_999;
pub const MAX_SEQUENCE: u32 = 9_999;

/// `_manifests/<venue>.json` under `lake_root`.
pub fn lake_manifest_path(lake_root: &Path, venue: Venue) -> PathBuf {
    lake_root
        .join(MANIFESTS_DIR)
        .join(format!("{}.json", venue_name(venue)))
}

/// `_staging/<job_id>` under `lake_root`.
pub fn staging_job_dir(lake_root: &Path, job_id: &str) -> PathBuf {
    lake_root.join(STAGING_DIR).join(job_id)
}

/// `lake_root` joined with a `/`-separated manifest path.
pub fn resolve_lake_path(lake_root: &Path, relative: &str) -> PathBuf {
    relative
        .split('/')
        .fold(lake_root.to_path_buf(), |path, segment| path.join(segment))
}

/// A UTC calendar month partition (`year=<yyyy>/month=<mm>`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct MonthPartition {
    pub year: i64,
    pub month: u32,
}

impl MonthPartition {
    /// Month of the UTC calendar day holding `at_us`.
    pub fn of(at_us: i64) -> Result<MonthPartition, LakeError> {
        let (year, month, _) = civil_from_days(at_us.div_euclid(Dur::DAY.0))
            .map_err(|e| invalid_time(at_us, &e.to_string()))?;
        Ok(MonthPartition { year, month })
    }

    /// Inclusive start of the month, µs.
    pub fn start_us(self) -> Result<i64, LakeError> {
        let days = days_from_civil(self.year, self.month, 1)
            .map_err(|e| invalid_time(self.year, &e.to_string()))?;
        days.checked_mul(Dur::DAY.0)
            .ok_or_else(|| invalid_time(self.year, "overflow"))
    }

    /// Exclusive end of the month (start of the next one), µs.
    pub fn end_us(self) -> Result<i64, LakeError> {
        let next = if self.month == 12 {
            MonthPartition {
                year: self.year + 1,
                month: 1,
            }
        } else {
            MonthPartition {
                year: self.year,
                month: self.month + 1,
            }
        };
        next.start_us()
    }

    /// `year=<yyyy>/month=<mm>`.
    pub fn text(self) -> String {
        format!("year={:04}/month={:02}", self.year, self.month)
    }

    /// Inverse of [`MonthPartition::text`]; any other shape is `None`.
    pub fn parse(text: &str) -> Option<MonthPartition> {
        let (year, month) = text.split_once('/')?;
        Some(MonthPartition {
            year: parse_digits(year.strip_prefix("year=")?, 4)?,
            month: u32::try_from(parse_digits(month.strip_prefix("month=")?, 2)?)
                .ok()
                .filter(|m| (1..=12).contains(m))?,
        })
    }
}

fn invalid_time(value: i64, reason: &str) -> LakeError {
    LakeError::SeriesContract {
        series: "time".to_string(),
        reason: format!("{value} has no UTC calendar date: {reason}"),
    }
}

/// Exactly `width` ASCII digits.
fn parse_digits(text: &str, width: usize) -> Option<i64> {
    if text.len() != width || !text.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    text.parse().ok()
}

/// UTC calendar date `YYYY-MM-DD` of the day holding `at_us` (day leaf key).
pub fn day_text(at_us: i64) -> Result<String, LakeError> {
    let (year, month, day) = civil_from_days(at_us.div_euclid(Dur::DAY.0))
        .map_err(|e| invalid_time(at_us, &e.to_string()))?;
    Ok(format!("{year:04}-{month:02}-{day:02}"))
}

/// A parsed manifest part path.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PartPath {
    pub venue: Venue,
    pub symbol: Symbol,
    pub stream: LakeStream,
    pub partition: MonthPartition,
    pub generation: i64,
    pub sequence: u32,
}

impl PartPath {
    /// `<venue>/<symbol>/<stream>/year=<yyyy>/month=<mm>/part-<gen:06>-<seq:04>.parquet`.
    pub fn text(&self) -> String {
        format!(
            "{}/{}/{}/{}/{}",
            venue_name(self.venue),
            self.symbol.code(),
            self.stream.name(),
            self.partition.text(),
            self.file_name()
        )
    }

    /// `part-<gen:06>-<seq:04>.parquet`.
    pub fn file_name(&self) -> String {
        format!(
            "{PART_PREFIX}{:0gw$}-{:0sw$}{PART_SUFFIX}",
            self.generation,
            self.sequence,
            gw = GENERATION_DIGITS,
            sw = SEQUENCE_DIGITS
        )
    }

    /// Strict inverse of [`PartPath::text`]: exactly six `/`-separated segments of that shape.
    /// `..`, absolute and drive paths, backslashes, other names or digit widths are refused.
    pub fn parse(text: &str) -> Result<PartPath, String> {
        let refuse = || {
            format!(
                "path {text:?} is not <venue>/<symbol>/<stream>/year=<yyyy>/month=<mm>/part-<gen:06>-<seq:04>.parquet"
            )
        };
        let segments: Vec<&str> = text.split('/').collect();
        let [venue, symbol, stream, year, month, file] = segments.as_slice() else {
            return Err(refuse());
        };
        let venue = super::schema::parse_venue(venue).ok_or_else(refuse)?;
        let symbol = Symbol::parse(symbol).map_err(|_| refuse())?;
        let stream = LakeStream::parse(stream).map_err(|_| refuse())?;
        let partition = MonthPartition::parse(&format!("{year}/{month}")).ok_or_else(refuse)?;
        let (generation, sequence) = parse_part_file_name(file).ok_or_else(refuse)?;
        let parsed = PartPath {
            venue,
            symbol,
            stream,
            partition,
            generation,
            sequence,
        };
        if parsed.text() != text {
            return Err(refuse());
        }
        Ok(parsed)
    }
}

/// `(generation, sequence)` of `part-<gen:06>-<seq:04>.parquet`.
fn parse_part_file_name(name: &str) -> Option<(i64, u32)> {
    let body = name.strip_prefix(PART_PREFIX)?.strip_suffix(PART_SUFFIX)?;
    let (generation, sequence) = body.split_once('-')?;
    let generation = parse_digits(generation, GENERATION_DIGITS)?;
    let sequence = u32::try_from(parse_digits(sequence, SEQUENCE_DIGITS)?).ok()?;
    Some((generation, sequence))
}

/// Whether `path` lies strictly inside `root` lexically (no `..`, not `root` itself).
pub(crate) fn is_strictly_inside(root: &Path, path: &Path) -> bool {
    path != root
        && path.starts_with(root)
        && !path
            .components()
            .any(|component| matches!(component, Component::ParentDir))
}
