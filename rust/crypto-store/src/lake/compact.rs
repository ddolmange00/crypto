//! Minimal compaction of one month partition into one part file at a chosen ZSTD level
//! (ARCHITECTURE.md §3-2 row f "일 파티션 → 월·연 compaction(ZSTD 3 → 9)", T114). Library only: the
//! `lake compact` command, the closed-partition rule and the 24h-grace removal of replaced files
//! are not implemented. Replaced files stay on disk as orphans (reported by `lake verify`, never
//! deleted here). The new generation is published only if the series `content_root` it produces
//! equals the recorded one, so compaction can never change lake content.
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use crypto_domain::symbol::{Symbol, Venue};

use super::context_rows::{FundingRow, OpenInterestHistRow, PositioningRow};
use super::error::LakeError;
use super::generation::{build_seal, order_series};
use super::hl_rows::HlAssetCtxRow;
use super::manifest::{
    FileEntry, LakeManifest, LoadedManifest, SeriesEntry, load_venue_manifest, write_lake_manifest,
};
use super::months::build_file_entry;
use super::part::write_part_file;
use super::paths::{COMPACT_STAGING, MAX_GENERATION, MonthPartition, PartPath, STAGING_DIR};
use super::publish::{NewPart, discard_inflight, publish_new_parts};
use super::rows::{BarRow, LakeRow, MarkRow};
use super::sample_rows::{OpenInterestRow, PremiumRow, TradeRow};
use super::schema::{LakeSchema, LakeStream, load_lake_schema, validate_lake_schemas, venue_name};
use super::seal::{DayLeaf, compute_content_root, compute_day_leaves};
use super::series::{compute_series_days, compute_series_totals, read_merged_rows};
use crate::retention::budget::{FreeSpaceProbe, validate_storage_budget};
use crate::retention::durable::{create_dir_all, remove_dir_inside};
use crate::retention::policy::Preflight;
use crate::retention::writer_lock::create_writer_lock;

/// `writer` of a manifest generation written by a compaction.
pub const COMPACT_WRITER: &str = "crypto-runtime lake compact";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CompactRequest {
    /// Absolute lake root.
    pub lake_root: PathBuf,
    pub venue: Venue,
    pub symbol: Symbol,
    pub stream: LakeStream,
    /// `year=<yyyy>/month=<mm>`.
    pub partition: String,
    pub zstd_level: i32,
    pub preflight: Preflight,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CompactOutcome {
    pub generation: i64,
    /// Manifest paths of the replaced files (now orphans).
    pub replaced: Vec<String>,
    /// Manifest path of the new file.
    pub file: String,
    pub content_root: String,
    pub seal_content_hash: String,
}

/// Rewrites every listed file of one partition into one new part file (generation + 1, sequence
/// 0) under the writer lock, after the StorageBudget preflight (planned write = the partition's
/// bytes).
pub fn execute_lake_compaction(
    request: &CompactRequest,
    free_space: &dyn FreeSpaceProbe,
    now_us: i64,
) -> Result<CompactOutcome, LakeError> {
    validate_lake_schemas()?;
    let lake_root = request.lake_root.as_path();
    let refuse = |reason: String| LakeError::SeriesContract {
        series: format!("{}/{}", request.symbol, request.stream.name()),
        reason,
    };
    let partition = MonthPartition::parse(&request.partition).ok_or_else(|| {
        refuse(format!(
            "partition {:?} is not year=<yyyy>/month=<mm>",
            request.partition
        ))
    })?;
    if !lake_root.is_absolute() {
        return Err(refuse(format!(
            "lake root {} is not absolute",
            lake_root.display()
        )));
    }
    let _writer_lock = create_writer_lock(lake_root)?;
    let loaded = load_venue_manifest(lake_root, request.venue)?.ok_or_else(|| {
        refuse(format!(
            "venue {} has no manifest",
            venue_name(request.venue)
        ))
    })?;
    let series = loaded
        .manifest
        .find_series(request.symbol, request.stream)
        .ok_or_else(|| refuse("the series is not in the manifest".to_string()))?;
    let planned: u64 = series
        .files_in(&partition.text())
        .iter()
        .map(|file| file.bytes.unsigned_abs())
        .sum();
    validate_storage_budget(free_space, lake_root, &request.preflight, planned)?;
    match request.stream {
        LakeStream::Bars1m => compact_locked::<BarRow>(request, &loaded, series, partition, now_us),
        LakeStream::Trades1m => {
            compact_locked::<TradeRow>(request, &loaded, series, partition, now_us)
        }
        LakeStream::OpenInterest1m => {
            compact_locked::<OpenInterestRow>(request, &loaded, series, partition, now_us)
        }
        LakeStream::Premium1m => {
            compact_locked::<PremiumRow>(request, &loaded, series, partition, now_us)
        }
        LakeStream::Funding1m => {
            compact_locked::<FundingRow>(request, &loaded, series, partition, now_us)
        }
        LakeStream::Positioning1m => {
            compact_locked::<PositioningRow>(request, &loaded, series, partition, now_us)
        }
        LakeStream::OpenInterestHist1m => {
            compact_locked::<OpenInterestHistRow>(request, &loaded, series, partition, now_us)
        }
        LakeStream::HlAssetCtx1m => {
            compact_locked::<HlAssetCtxRow>(request, &loaded, series, partition, now_us)
        }
        LakeStream::Mark1m => {
            compact_locked::<MarkRow>(request, &loaded, series, partition, now_us)
        }
    }
}

fn compact_locked<R: LakeRow>(
    request: &CompactRequest,
    loaded: &LoadedManifest,
    series: &SeriesEntry,
    partition: MonthPartition,
    now_us: i64,
) -> Result<CompactOutcome, LakeError> {
    let lake_root = request.lake_root.as_path();
    let replaced: Vec<String> = series
        .files_in(&partition.text())
        .iter()
        .map(|file| file.path.clone())
        .collect();
    if replaced.is_empty() || loaded.manifest.generation >= MAX_GENERATION {
        return Err(LakeError::SeriesContract {
            series: format!("{}/{}", request.symbol, request.stream.name()),
            reason: format!(
                "partition {} has no listed file, or generation {} is the last one",
                partition.text(),
                loaded.manifest.generation
            ),
        });
    }
    let inflight = lake_root.join(STAGING_DIR).join(COMPACT_STAGING);
    remove_dir_inside(lake_root, &inflight)?;
    create_dir_all(&inflight)?;
    let next = build_compacted_manifest::<R>(request, loaded, series, partition, &inflight, now_us)
        .map_err(|error| discard_inflight(lake_root, &inflight, error))?;
    write_lake_manifest(lake_root, &next.0)?;
    remove_dir_inside(lake_root, &inflight)?;
    Ok(CompactOutcome {
        generation: next.0.generation,
        replaced,
        file: next.1,
        content_root: series.content_root.clone(),
        seal_content_hash: next.0.seal.content_hash,
    })
}

/// Writes and publishes the compacted file and returns the next manifest and the new file path.
fn build_compacted_manifest<R: LakeRow>(
    request: &CompactRequest,
    loaded: &LoadedManifest,
    series: &SeriesEntry,
    partition: MonthPartition,
    inflight: &Path,
    now_us: i64,
) -> Result<(LakeManifest, String), LakeError> {
    let schema = load_lake_schema(request.stream)?;
    let generation = loaded.manifest.generation + 1;
    let (part, leaves) =
        write_compacted_part::<R>(request, series, partition, generation, inflight, &schema)?;
    let compacted = build_compacted_series::<R>(request, series, &schema, &part.entry, leaves)?;
    let others: Vec<SeriesEntry> = loaded
        .manifest
        .series
        .iter()
        .filter(|s| !(s.symbol == request.symbol && s.stream == request.stream.name()))
        .cloned()
        .collect();
    let all = order_series(others, compacted)?;
    let next = LakeManifest {
        generation,
        previous_sha256: Some(loaded.sha256.clone()),
        written_at_us: now_us,
        writer: format!("{COMPACT_WRITER} {}", env!("CARGO_PKG_VERSION")),
        seal: build_seal(request.venue, &all)?,
        series: all,
        ..loaded.manifest.clone()
    };
    publish_new_parts::<R>(&request.lake_root, &schema, std::slice::from_ref(&part))?;
    Ok((next, part.entry.path))
}

/// The partition's listed rows merged and written as one in-flight part file at the requested ZSTD
/// level, with the partition's day leaves.
fn write_compacted_part<R: LakeRow>(
    request: &CompactRequest,
    series: &SeriesEntry,
    partition: MonthPartition,
    generation: i64,
    inflight: &Path,
    schema: &LakeSchema,
) -> Result<(NewPart, Vec<DayLeaf>), LakeError> {
    let listed: Vec<&FileEntry> = series.files_in(&partition.text());
    let rows = read_merged_rows::<R>(&request.lake_root, schema, &listed)?;
    let part = PartPath {
        venue: request.venue,
        symbol: request.symbol,
        stream: request.stream,
        partition,
        generation,
        sequence: 0,
    };
    let path = inflight.join(part.file_name());
    let written = write_part_file(&path, &rows, schema, request.zstd_level)?;
    let entry = build_file_entry(&part, &rows, &written)?;
    let leaves = compute_day_leaves(&rows, schema)?;
    Ok((
        NewPart {
            entry,
            inflight: path,
        },
        leaves,
    ))
}

/// The series with the partition's files replaced by `entry`; refused unless its `content_root`
/// equals the recorded one (compaction never changes lake content).
fn build_compacted_series<R: LakeRow>(
    request: &CompactRequest,
    series: &SeriesEntry,
    schema: &LakeSchema,
    entry: &FileEntry,
    leaves: Vec<DayLeaf>,
) -> Result<SeriesEntry, LakeError> {
    let mut files: Vec<FileEntry> = series
        .files
        .iter()
        .filter(|file| file.partition != entry.partition)
        .cloned()
        .collect();
    files.push(entry.clone());
    files.sort_by(|a, b| a.path.cmp(&b.path));
    let known = BTreeMap::from([(entry.partition.clone(), leaves)]);
    let days = compute_series_days::<R>(&request.lake_root, schema, &files, &known)?;
    let root = compute_content_root(
        request.venue,
        request.symbol,
        request.stream,
        &schema.sha256,
        &days,
    )?;
    if root != series.content_root {
        return Err(LakeError::CompactionChangedContent {
            partition: entry.partition.clone(),
            before: series.content_root.clone(),
            after: root,
        });
    }
    let (rows, min_open_time_us, max_open_time_us) = compute_series_totals(&files);
    Ok(SeriesEntry {
        files,
        rows,
        min_open_time_us,
        max_open_time_us,
        content_root: root,
        ..series.clone()
    })
}
