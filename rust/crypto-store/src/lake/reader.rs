//! Lake reader (C20-09 · C20-04: T04 · T05; PIT revisions ARCHITECTURE.md §5-3).
//!
//! A reader exists only with a [`LakeReadGuard`] (the holdout ledger in production): every read
//! passes the guard before any part file is opened. A reader holds one manifest generation
//! (snapshot, ARCHITECTURE.md §3-8) and opens only files that generation lists. Each series is read
//! on its own: a missing or broken series of one stream never changes a read of another (T04).
//! What a series has collected is the union of its applied job windows (`jobs[].window`): inside
//! it a missing minute is a GAP/NO_TRADE of the venue, outside it nothing was collected. A window
//! that starts before the collected coverage is [`LakeError::InsufficientHistory`] (T05), a window
//! that meets any other uncollected span is [`LakeError::NotCollected`] -- never a silent partial
//! read; every read returns the collected interval it lies in.
use std::path::{Path, PathBuf};

use crypto_domain::symbol::{Symbol, Venue};

use super::error::LakeError;
use super::manifest::{LakeManifest, SeriesEntry, load_lake_manifest};
use super::part::read_part_rows;
use super::paths::{lake_manifest_path, resolve_lake_path};
use super::rows::{BarRow, LakeRow, MarkRow};
use super::schema::{LakeSchema, LakeStream, load_lake_schema, validate_lake_schemas, venue_name};
use crate::holdout::HoldoutLedger;

/// Read permission of a `(symbol, [t0_us, t1_us))` window, checked before any lake data is read
/// (production: the holdout ledger — a window that meets an unopened FINAL_LOCK window refuses,
/// T27′ · T134; BURNED windows stay readable).
pub trait LakeReadGuard {
    /// `Err(reason)` refuses the read.
    fn validate_read(&self, symbol: Symbol, t0_us: i64, t1_us: i64) -> Result<(), String>;
}

/// The production guard (ARCHITECTURE.md §3-2 row d "crypto-store::holdout(로더 거부)").
impl LakeReadGuard for HoldoutLedger {
    fn validate_read(&self, symbol: Symbol, t0_us: i64, t1_us: i64) -> Result<(), String> {
        HoldoutLedger::validate_read(self, symbol, t0_us, t1_us).map_err(|error| error.to_string())
    }
}

/// Rows of one read and the coverage of the series they come from.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LakeRead<R> {
    /// PIT rows in `open_time` order, one revision per `open_time`.
    pub rows: Vec<R>,
    /// Start of the collected interval (union of applied job windows) holding the read window.
    pub coverage_start_us: i64,
    /// Exclusive end of that collected interval.
    pub coverage_end_us: i64,
    /// Manifest generation read.
    pub generation: i64,
}

/// Reader of one venue's lake at one manifest generation.
pub struct LakeReader<'g> {
    lake_root: PathBuf,
    manifest: LakeManifest,
    guard: &'g dyn LakeReadGuard,
}

impl<'g> LakeReader<'g> {
    /// Loads the venue manifest (the snapshot this reader serves). No reader without a guard.
    pub fn open(
        lake_root: &Path,
        venue: Venue,
        guard: &'g dyn LakeReadGuard,
    ) -> Result<Self, LakeError> {
        validate_lake_schemas()?;
        let loaded = load_lake_manifest(&lake_manifest_path(lake_root, venue), venue)?;
        Ok(Self {
            lake_root: lake_root.to_path_buf(),
            manifest: loaded.manifest,
            guard,
        })
    }

    /// The lake root this reader serves (macro artifacts live beside the venue trees, PLAN I38-c).
    pub fn lake_root(&self) -> &Path {
        &self.lake_root
    }

    pub fn generation(&self) -> i64 {
        self.manifest.generation
    }

    /// Collected spans `[t0_us, t1_us)` of a series: the union of its applied job windows,
    /// ascending; empty when the series is missing.
    pub fn coverage(&self, symbol: Symbol, stream: LakeStream) -> Vec<(i64, i64)> {
        self.manifest
            .find_series(symbol, stream)
            .map_or_else(Vec::new, build_collected_union)
    }

    pub fn read_bars(
        &self,
        symbol: Symbol,
        t0_us: i64,
        t1_us: i64,
        decision_at_us: i64,
    ) -> Result<LakeRead<BarRow>, LakeError> {
        self.read_rows(symbol, t0_us, t1_us, decision_at_us)
    }

    pub fn read_marks(
        &self,
        symbol: Symbol,
        t0_us: i64,
        t1_us: i64,
        decision_at_us: i64,
    ) -> Result<LakeRead<MarkRow>, LakeError> {
        self.read_rows(symbol, t0_us, t1_us, decision_at_us)
    }

    /// Rows of `(symbol, R::STREAM)` with `open_time` in `[t0_us, t1_us)` as known at
    /// `decision_at_us`: only revisions with `available_at <= decision_at`, the highest such
    /// revision per `open_time` ([`select_visible_revisions`]).
    pub fn read_rows<R: LakeRow>(
        &self,
        symbol: Symbol,
        t0_us: i64,
        t1_us: i64,
        decision_at_us: i64,
    ) -> Result<LakeRead<R>, LakeError> {
        if t0_us >= t1_us {
            return Err(LakeError::InvalidReadWindow { t0_us, t1_us });
        }
        self.guard
            .validate_read(symbol, t0_us, t1_us)
            .map_err(|reason| LakeError::ReadRefused {
                symbol,
                t0_us,
                t1_us,
                reason,
            })?;
        let schema = load_lake_schema(R::STREAM)?;
        let series = self.find_series(symbol, R::STREAM)?;
        let (start, end) = self.validate_coverage(series, &schema, symbol, (t0_us, t1_us))?;
        let rows = self.read_window_rows::<R>(series, &schema, t0_us, t1_us)?;
        Ok(LakeRead {
            rows: select_visible_revisions(rows, decision_at_us),
            coverage_start_us: start,
            coverage_end_us: end,
            generation: self.manifest.generation,
        })
    }

    /// The collected interval holding `window` in a series written with this build's lake
    /// schema: a window starting before the first collected instant is
    /// [`LakeError::InsufficientHistory`] (T05), one meeting any other uncollected span is
    /// [`LakeError::NotCollected`] with the first such span.
    fn validate_coverage(
        &self,
        series: &SeriesEntry,
        schema: &LakeSchema,
        symbol: Symbol,
        (t0_us, t1_us): (i64, i64),
    ) -> Result<(i64, i64), LakeError> {
        let stream = schema.stream;
        if series.lake_schema_sha256 != schema.sha256 {
            return Err(LakeError::SeriesContract {
                series: format!("{symbol}/{}", stream.name()),
                reason: format!(
                    "was written with lake schema sha256 {}, this reader validates {}",
                    series.lake_schema_sha256, schema.sha256
                ),
            });
        }
        let union = build_collected_union(series);
        let Some(&(start, _)) = union.first() else {
            return Err(self.missing(symbol, stream));
        };
        if t0_us < start {
            return Err(LakeError::InsufficientHistory {
                symbol,
                stream: stream.name().to_string(),
                t0_us,
                coverage_start_us: start,
            });
        }
        find_collected_interval(&union, t0_us, t1_us).map_err(|(missing_t0_us, missing_t1_us)| {
            LakeError::NotCollected {
                symbol,
                stream: stream.name().to_string(),
                missing_t0_us,
                missing_t1_us,
            }
        })
    }

    /// Rows with `open_time` in `[t0_us, t1_us)` of the listed files that overlap the window, in
    /// key order; a key held by two listed files is [`LakeError::IntegrityMismatch`].
    fn read_window_rows<R: LakeRow>(
        &self,
        series: &SeriesEntry,
        schema: &LakeSchema,
        t0_us: i64,
        t1_us: i64,
    ) -> Result<Vec<R>, LakeError> {
        let mut rows = Vec::new();
        for file in series
            .files
            .iter()
            .filter(|f| f.min_open_time_us < t1_us && f.max_open_time_us >= t0_us)
        {
            let path = resolve_lake_path(&self.lake_root, &file.path);
            let file_rows = read_part_rows::<R>(&path, schema)?;
            if i64::try_from(file_rows.len()).ok() != Some(file.rows) {
                return Err(LakeError::IntegrityMismatch {
                    path,
                    reason: format!("{} rows, manifest records {}", file_rows.len(), file.rows),
                });
            }
            rows.extend(
                file_rows
                    .into_iter()
                    .filter(|row| t0_us <= row.open_time_us() && row.open_time_us() < t1_us),
            );
        }
        rows.sort_by_key(|row| row.key());
        if let Some(pair) = rows.windows(2).find(|pair| pair[0].key() == pair[1].key()) {
            return Err(LakeError::IntegrityMismatch {
                path: self.lake_root.clone(),
                reason: format!("key {:?} is held by two listed files", pair[0].key()),
            });
        }
        Ok(rows)
    }

    fn find_series(&self, symbol: Symbol, stream: LakeStream) -> Result<&SeriesEntry, LakeError> {
        self.manifest
            .find_series(symbol, stream)
            .ok_or_else(|| self.missing(symbol, stream))
    }

    fn missing(&self, symbol: Symbol, stream: LakeStream) -> LakeError {
        LakeError::SeriesMissing {
            venue: venue_name(self.manifest.venue).to_string(),
            symbol,
            stream: stream.name().to_string(),
            generation: self.manifest.generation,
        }
    }
}

/// Union of the applied job windows of a series: ascending, overlapping or adjacent windows merged.
fn build_collected_union(series: &SeriesEntry) -> Vec<(i64, i64)> {
    let mut windows: Vec<(i64, i64)> = series
        .jobs
        .iter()
        .map(|job| (job.window.t0_us, job.window.t1_us))
        .collect();
    windows.sort_unstable();
    let mut union: Vec<(i64, i64)> = Vec::new();
    for (t0, t1) in windows {
        match union.last_mut() {
            Some(last) if t0 <= last.1 => last.1 = last.1.max(t1),
            _ => union.push((t0, t1)),
        }
    }
    union
}

/// `Ok` = the collected interval holding `[t0_us, t1_us)`; `Err` = the first uncollected span
/// `[missing_t0, missing_t1)` inside the window.
fn find_collected_interval(
    union: &[(i64, i64)],
    t0_us: i64,
    t1_us: i64,
) -> Result<(i64, i64), (i64, i64)> {
    let next_start = |after: i64| {
        union
            .iter()
            .map(|(start, _)| *start)
            .find(|start| *start > after)
            .map_or(t1_us, |start| start.min(t1_us))
    };
    match union
        .iter()
        .find(|(start, end)| *start <= t0_us && t0_us < *end)
    {
        Some(&(start, end)) if t1_us <= end => Ok((start, end)),
        Some(&(_, end)) => Err((end, next_start(end))),
        None => Err((t0_us, next_start(t0_us))),
    }
}

/// PIT selection over rows sorted by `(open_time, revision)`: drops every row with
/// `available_at > decision_at_us` and keeps, per `open_time`, the highest remaining revision.
pub fn select_visible_revisions<R: LakeRow>(rows: Vec<R>, decision_at_us: i64) -> Vec<R> {
    let mut visible: Vec<R> = Vec::new();
    for row in rows
        .into_iter()
        .filter(|row| row.available_at_us() <= decision_at_us)
    {
        match visible.last_mut() {
            Some(last) if last.open_time_us() == row.open_time_us() => *last = row,
            _ => visible.push(row),
        }
    }
    visible
}
