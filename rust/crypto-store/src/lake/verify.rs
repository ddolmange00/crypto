//! `crypto-runtime lake verify --manifest <file>` (C20-02 `integrity=PASS`, T114 seal stability).
//!
//! Integrity only: re-reads every listed part file (regular file, bytes, sha256, schema, rows, key
//! order, open_time and revision ranges, month partition, content_hash), recomputes the day leaves
//! of every partition (a key held by two files is a difference), each series `rows`/`day_count`/
//! `content_root` and the venue seal, and compares them with the manifest. Files under
//! `<lake>/<venue>/` that the manifest does not list are reported as orphans (not lake data; report
//! only, nothing is deleted). No row ever leaves this module; the report carries counts and hashes.
use std::fs;
use std::path::{Path, PathBuf};

use crypto_domain::symbol::Venue;

use super::context_rows::{FundingRow, OpenInterestHistRow, PositioningRow};
use super::error::LakeError;
use super::hl_rows::HlAssetCtxRow;
use super::manifest::{FileEntry, LakeManifest, SeriesEntry, load_lake_manifest};
use super::part::{VerifyFailure, verify_part_file};
use super::paths::MANIFESTS_DIR;
use super::rows::{BarRow, LakeRow, MarkRow};
use super::sample_rows::{OpenInterestRow, PremiumRow, TradeRow};
use super::schema::{
    LakeSchema, LakeStream, load_lake_schema, parse_venue, validate_lake_schemas, venue_name,
};
use super::seal::{DayLeaf, compute_content_root, compute_day_leaves, compute_seal_hash};
use super::series::find_revision_order_break;

/// Result of one verify run.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LakeVerifyReport {
    pub venue: Venue,
    pub generation: i64,
    /// sha256 of the manifest bytes verified.
    pub manifest_sha256: String,
    pub series: usize,
    pub files: usize,
    /// Rows recorded by the manifest.
    pub rows: u64,
    /// `/`-separated paths under `<lake>/<venue>/` that the manifest does not list, sorted.
    pub orphans: Vec<String>,
    pub failures: Vec<VerifyFailure>,
    pub recorded_seal: String,
    /// Seal recomputed from the files; `None` when a part file could not be decoded.
    pub computed_seal: Option<String>,
}

impl LakeVerifyReport {
    /// `integrity=PASS`: every listed file, series and the seal equal their records.
    pub fn is_pass(&self) -> bool {
        self.failures.is_empty()
    }
}

/// Verifies `<lake>/_manifests/<venue>.json`. Refused before a result (unreadable or invalid
/// manifest, a series written with another lake schema) = `Err`; any difference = a report whose
/// [`LakeVerifyReport::is_pass`] is false.
pub fn verify_lake_manifest(manifest_path: &Path) -> Result<LakeVerifyReport, LakeError> {
    validate_lake_schemas()?;
    let (lake_root, venue) = locate_manifest(manifest_path)?;
    let loaded = load_lake_manifest(manifest_path, venue)?;
    let manifest = &loaded.manifest;
    let mut failures = Vec::new();
    let mut roots = Vec::new();
    let mut complete = true;
    for series in &manifest.series {
        let stream = series.lake_stream()?;
        let schema = load_lake_schema(stream)?;
        if series.lake_schema_sha256 != schema.sha256 {
            return Err(LakeError::SeriesContract {
                series: format!("{}/{}", series.symbol, series.stream),
                reason: format!(
                    "was written with lake schema sha256 {}, this build validates {} (migrate before verifying)",
                    series.lake_schema_sha256, schema.sha256
                ),
            });
        }
        let checked = match stream {
            LakeStream::Bars1m => verify_series::<BarRow>(&lake_root, venue, &schema, series)?,
            LakeStream::Mark1m => verify_series::<MarkRow>(&lake_root, venue, &schema, series)?,
            LakeStream::Trades1m => verify_series::<TradeRow>(&lake_root, venue, &schema, series)?,
            LakeStream::OpenInterest1m => {
                verify_series::<OpenInterestRow>(&lake_root, venue, &schema, series)?
            }
            LakeStream::Premium1m => {
                verify_series::<PremiumRow>(&lake_root, venue, &schema, series)?
            }
            LakeStream::Funding1m => {
                verify_series::<FundingRow>(&lake_root, venue, &schema, series)?
            }
            LakeStream::Positioning1m => {
                verify_series::<PositioningRow>(&lake_root, venue, &schema, series)?
            }
            LakeStream::OpenInterestHist1m => {
                verify_series::<OpenInterestHistRow>(&lake_root, venue, &schema, series)?
            }
            LakeStream::HlAssetCtx1m => {
                verify_series::<HlAssetCtxRow>(&lake_root, venue, &schema, series)?
            }
        };
        failures.extend(checked.failures);
        match checked.content_root {
            Some(root) => roots.push((series.symbol, stream, root)),
            None => complete = false,
        }
    }
    let computed_seal = if complete {
        Some(compute_seal_hash(venue, &roots)?)
    } else {
        None
    };
    if computed_seal.as_deref() != Some(manifest.seal.content_hash.as_str()) {
        failures.push(VerifyFailure {
            subject: format!("{} seal", venue_name(venue)),
            check: "seal content_hash",
            expected: manifest.seal.content_hash.clone(),
            actual: computed_seal
                .clone()
                .unwrap_or_else(|| "unavailable".to_string()),
        });
    }
    Ok(LakeVerifyReport {
        venue,
        generation: manifest.generation,
        manifest_sha256: loaded.sha256.clone(),
        series: manifest.series.len(),
        files: manifest.series.iter().map(|s| s.files.len()).sum(),
        rows: manifest.series.iter().map(|s| s.rows.unsigned_abs()).sum(),
        orphans: find_orphans(&lake_root, manifest)?,
        failures,
        recorded_seal: manifest.seal.content_hash.clone(),
        computed_seal,
    })
}

/// `(<lake root>, venue)` of `<lake root>/_manifests/<venue>.json`.
fn locate_manifest(manifest_path: &Path) -> Result<(PathBuf, Venue), LakeError> {
    let invalid = || LakeError::ManifestInvalid {
        path: manifest_path.to_path_buf(),
        reason: format!("not <lake root>/{MANIFESTS_DIR}/<venue>.json"),
    };
    let directory = manifest_path.parent().ok_or_else(invalid)?;
    if directory.file_name().and_then(|n| n.to_str()) != Some(MANIFESTS_DIR)
        || manifest_path.extension().and_then(|e| e.to_str()) != Some("json")
    {
        return Err(invalid());
    }
    let venue = manifest_path
        .file_stem()
        .and_then(|stem| stem.to_str())
        .and_then(parse_venue)
        .ok_or_else(invalid)?;
    let lake_root = directory.parent().ok_or_else(invalid)?;
    Ok((lake_root.to_path_buf(), venue))
}

struct SeriesCheck {
    failures: Vec<VerifyFailure>,
    /// Recomputed root; `None` when a file of the series could not be decoded.
    content_root: Option<String>,
}

fn verify_series<R: LakeRow>(
    lake_root: &Path,
    venue: Venue,
    schema: &LakeSchema,
    series: &SeriesEntry,
) -> Result<SeriesCheck, LakeError> {
    let subject = format!("{}/{}", series.symbol, series.stream);
    let mut failures = Vec::new();
    let mut days: Vec<DayLeaf> = Vec::new();
    let mut complete = true;
    for partition in series.partitions() {
        let files: Vec<&FileEntry> = series.files_in(&partition);
        match verify_partition::<R>(lake_root, schema, &files, &mut failures) {
            Some(leaves) => days.extend(leaves),
            None => complete = false,
        }
    }
    if !complete {
        return Ok(SeriesCheck {
            failures,
            content_root: None,
        });
    }
    if i64::try_from(days.len()).ok() != Some(series.day_count) {
        failures.push(VerifyFailure {
            subject: subject.clone(),
            check: "day_count",
            expected: series.day_count.to_string(),
            actual: days.len().to_string(),
        });
    }
    let root = compute_content_root(venue, series.symbol, schema.stream, &schema.sha256, &days)?;
    if root != series.content_root {
        failures.push(VerifyFailure {
            subject,
            check: "content_root",
            expected: series.content_root.clone(),
            actual: root.clone(),
        });
    }
    Ok(SeriesCheck {
        failures,
        content_root: Some(root),
    })
}

/// Verifies the files of one partition and returns its day leaves (`None` when a file could not
/// be decoded or the leaves could not be computed).
fn verify_partition<R: LakeRow>(
    lake_root: &Path,
    schema: &LakeSchema,
    files: &[&FileEntry],
    failures: &mut Vec<VerifyFailure>,
) -> Option<Vec<DayLeaf>> {
    let mut rows: Vec<R> = Vec::new();
    let mut decoded = true;
    for file in files {
        let (file_failures, file_rows) = verify_part_file::<R>(lake_root, schema, file);
        failures.extend(file_failures);
        match file_rows {
            Some(file_rows) => rows.extend(file_rows),
            None => decoded = false,
        }
    }
    if !decoded {
        return None;
    }
    rows.sort_by_key(|row| row.key());
    let subject = files
        .iter()
        .map(|f| f.path.as_str())
        .collect::<Vec<_>>()
        .join(", ");
    if let Some(pair) = rows.windows(2).find(|pair| pair[0].key() == pair[1].key()) {
        failures.push(VerifyFailure {
            subject: subject.clone(),
            check: "unique key across files",
            expected: "each (open_time, revision) in one file".to_string(),
            actual: format!("{:?} twice", pair[0].key()),
        });
    }
    if let Some((open_time_us, revision)) = find_revision_order_break(&rows) {
        failures.push(VerifyFailure {
            subject,
            check: "revision available_at order",
            expected: "available_at strictly increasing with revision (T115)".to_string(),
            actual: format!("open_time_us {open_time_us} revision {revision}"),
        });
    }
    match compute_day_leaves(&rows, schema) {
        Ok(leaves) => Some(leaves),
        Err(e) => {
            failures.push(VerifyFailure {
                subject: files
                    .first()
                    .map_or_else(String::new, |f| f.partition.clone()),
                check: "day leaves",
                expected: "computable".to_string(),
                actual: e.to_string(),
            });
            None
        }
    }
}

/// Every file under `<lake root>/<venue>/` whose `/`-separated relative path the manifest does
/// not list (symlinks included, never followed), sorted.
fn find_orphans(lake_root: &Path, manifest: &LakeManifest) -> Result<Vec<String>, LakeError> {
    let venue = venue_name(manifest.venue);
    let listed: Vec<&str> = manifest
        .series
        .iter()
        .flat_map(|s| s.files.iter().map(|f| f.path.as_str()))
        .collect();
    let mut orphans = Vec::new();
    let mut stack = vec![(lake_root.join(venue), venue.to_string())];
    while let Some((directory, relative)) = stack.pop() {
        let entries = match fs::read_dir(&directory) {
            Ok(entries) => entries,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(e) => return Err(LakeError::io(&directory)(e)),
        };
        for entry in entries {
            let entry = entry.map_err(LakeError::io(&directory))?;
            let name = entry.file_name().to_string_lossy().into_owned();
            let path = format!("{relative}/{name}");
            let kind = entry.file_type().map_err(LakeError::io(&entry.path()))?;
            if kind.is_dir() {
                stack.push((entry.path(), path));
            } else if !listed.contains(&path.as_str()) {
                orphans.push(path);
            }
        }
    }
    orphans.sort();
    Ok(orphans)
}
