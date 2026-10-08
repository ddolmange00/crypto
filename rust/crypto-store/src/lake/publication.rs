//! Positive original publication evidence for bounded recorder recovery, never absence proof.
mod snapshot;
mod staging;
pub use snapshot::PublicationHistorySnapshot;
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use crate::checkpoint::CheckpointReadControl;
use crypto_domain::num::Dur;
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, Venue};

use super::manifest::{LakeManifest, load_venue_manifest};
use super::part::publication::read_publication_rows;
use super::paths::lake_manifest_path;
use super::{
    BarRow, FundingRow, HlAssetCtxRow, LakeError, LakeReadGuard, LakeRow, MarkRow,
    OpenInterestHistRow, OpenInterestRow, PositioningRow, PremiumRow, StagingWindow, TradeRow,
};

#[derive(Debug, Clone, Copy)]
pub struct PublicationBudget {
    pub max_rows: usize,
    pub max_files: usize,
    pub max_jobs: usize,
    pub max_bytes: u64,
}

pub struct PublicationRequest<'a> {
    pub lake_root: &'a Path,
    pub window: StagingWindow,
    /// Original row availability cutoff. Files are authenticated as they exist now; this is
    /// not a claim that their later staging/manifest publication already existed at this time.
    pub cutoff_us: i64,
    pub budget: PublicationBudget,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PublicationDisposition {
    New,
    AlreadyPublished,
}

type OriginalRows<R> = BTreeMap<(Symbol, i64), R>;

/// Constructed only by authenticating actual lake/staging files. No public synthetic proof API.
pub struct PublicationHistory {
    root: PathBuf,
    window: StagingWindow,
    cutoff: i64,
    bars: OriginalRows<BarRow>,
    marks: OriginalRows<MarkRow>,
    trades: OriginalRows<TradeRow>,
    open_interest: OriginalRows<OpenInterestRow>,
    premium: OriginalRows<PremiumRow>,
    oi_hist: OriginalRows<OpenInterestHistRow>,
    positioning: OriginalRows<PositioningRow>,
    funding: OriginalRows<FundingRow>,
    hl_asset_ctx: OriginalRows<HlAssetCtxRow>,
}

struct ReadBudget {
    limits: PublicationBudget,
    rows: usize,
    files: usize,
    jobs: usize,
    bytes: u64,
    control: CheckpointReadControl,
}

impl ReadBudget {
    fn check(&self, path: &Path) -> Result<(), LakeError> {
        self.control.check().map_err(LakeError::io(path))
    }

    fn file(&mut self, path: &Path, expected: Option<i64>) -> Result<(), LakeError> {
        self.check(path)?;
        let metadata = fs::symlink_metadata(path).map_err(LakeError::io(path))?;
        if !metadata.file_type().is_file()
            || expected.is_some_and(|n| u64::try_from(n).ok() != Some(metadata.len()))
        {
            return Err(refuse(
                path,
                "publication file type/recorded length differs",
            ));
        }
        self.files = self
            .files
            .checked_add(1)
            .ok_or_else(|| refuse(path, "file count overflow"))?;
        self.bytes = self
            .bytes
            .checked_add(metadata.len())
            .ok_or_else(|| refuse(path, "byte count overflow"))?;
        if self.files > self.limits.max_files || self.bytes > self.limits.max_bytes {
            return Err(refuse(path, "publication read budget exceeded"));
        }
        Ok(())
    }

    fn remaining_rows(&self) -> usize {
        self.limits.max_rows.saturating_sub(self.rows)
    }
}

impl PublicationHistory {
    pub fn load(
        request: &PublicationRequest<'_>,
        guard: &dyn LakeReadGuard,
    ) -> Result<Self, LakeError> {
        Self::load_inner(request, guard, None, &Default::default())
    }

    /// History of one capture lineage: lake parts (shared, ingested) plus only the staging jobs this
    /// lineage published — same `source_revision` (capture id) and created at or after the lineage's
    /// first Tape record. A deterministic run key repeats across fresh geneses of the same config, so
    /// the capture id alone cannot tell them apart. Another run's or an earlier genesis's pending job
    /// can hold a different original for the same minute (2026-10-07: BNB official marks fetched at
    /// +68 s and again by a later genesis differ), which refused every resume.
    pub fn load_for_capture(
        request: &PublicationRequest<'_>,
        guard: &dyn LakeReadGuard,
        capture_id: &str,
        lineage_started_us: i64,
    ) -> Result<Self, LakeError> {
        Self::load_for_capture_controlled(
            request,
            guard,
            capture_id,
            lineage_started_us,
            &Default::default(),
        )
    }

    /// Cooperative recovery stop discards the entire candidate. The returned positive history
    /// never retains the probe, and cancellation cannot skip source authentication or guards.
    pub fn load_for_capture_controlled(
        request: &PublicationRequest<'_>,
        guard: &dyn LakeReadGuard,
        capture_id: &str,
        lineage_started_us: i64,
        control: &CheckpointReadControl,
    ) -> Result<Self, LakeError> {
        Self::load_inner(
            request,
            guard,
            Some((capture_id, lineage_started_us)),
            control,
        )
    }

    fn load_inner(
        request: &PublicationRequest<'_>,
        guard: &dyn LakeReadGuard,
        lineage: Option<(&str, i64)>,
        control: &CheckpointReadControl,
    ) -> Result<Self, LakeError> {
        control.check().map_err(LakeError::io(request.lake_root))?;
        let w = request.window;
        if w.t0_us > w.t1_us
            || w.t0_us.rem_euclid(Dur::MINUTE.0) != 0
            || w.t1_us.rem_euclid(Dur::MINUTE.0) != 0
            || w.t1_us > request.cutoff_us
        {
            return Err(refuse(
                request.lake_root,
                "invalid publication recovery window",
            ));
        }
        // An initial boot may have no completed minute. This authenticates source metadata
        // below but reads no row interval and grants no positive publication/coverage fact.
        if w.t0_us < w.t1_us {
            for symbol in CORE_SYMBOLS {
                validate_guard(guard, symbol, w.t0_us, w.t1_us)?;
            }
        }
        let root = fs::canonicalize(request.lake_root).map_err(LakeError::io(request.lake_root))?;
        let mut budget = ReadBudget {
            limits: request.budget,
            rows: 0,
            files: 0,
            jobs: 0,
            bytes: 0,
            control: control.clone(),
        };
        let mut history = Self {
            root,
            window: w,
            cutoff: request.cutoff_us,
            bars: BTreeMap::new(),
            marks: BTreeMap::new(),
            trades: BTreeMap::new(),
            open_interest: BTreeMap::new(),
            premium: BTreeMap::new(),
            oi_hist: BTreeMap::new(),
            positioning: BTreeMap::new(),
            funding: BTreeMap::new(),
            hl_asset_ctx: BTreeMap::new(),
        };
        let manifest_path = lake_manifest_path(&history.root, Venue::BinanceUm);
        match fs::symlink_metadata(&manifest_path) {
            Ok(_) => budget.file(&manifest_path, None)?,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(LakeError::io(&manifest_path)(e)),
        }
        if let Some(loaded) = load_venue_manifest(&history.root, Venue::BinanceUm)? {
            budget.check(&manifest_path)?;
            history.bars = history.read_lake::<BarRow>(&loaded.manifest, guard, &mut budget)?;
            history.marks = history.read_lake::<MarkRow>(&loaded.manifest, guard, &mut budget)?;
            history.trades = history.read_lake::<TradeRow>(&loaded.manifest, guard, &mut budget)?;
            history.open_interest =
                history.read_lake::<OpenInterestRow>(&loaded.manifest, guard, &mut budget)?;
            history.premium =
                history.read_lake::<PremiumRow>(&loaded.manifest, guard, &mut budget)?;
            history.oi_hist =
                history.read_lake::<OpenInterestHistRow>(&loaded.manifest, guard, &mut budget)?;
            history.positioning =
                history.read_lake::<PositioningRow>(&loaded.manifest, guard, &mut budget)?;
            history.funding =
                history.read_lake::<FundingRow>(&loaded.manifest, guard, &mut budget)?;
        }
        let manifest_path = lake_manifest_path(&history.root, Venue::Hyperliquid);
        match fs::symlink_metadata(&manifest_path) {
            Ok(_) => budget.file(&manifest_path, None)?,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(LakeError::io(&manifest_path)(e)),
        }
        if let Some(loaded) = load_venue_manifest(&history.root, Venue::Hyperliquid)? {
            budget.check(&manifest_path)?;
            history.hl_asset_ctx =
                history.read_lake::<HlAssetCtxRow>(&loaded.manifest, guard, &mut budget)?;
        }
        history.read_staging(guard, &mut budget, lineage)?;
        budget.check(&history.root)?;
        Ok(history)
    }

    /// Root identity prevents attaching proof from another project's lake to a recorder sink.
    pub fn lake_root(&self) -> &Path {
        &self.root
    }

    pub fn window(&self) -> StagingWindow {
        self.window
    }

    pub fn availability_cutoff_us(&self) -> i64 {
        self.cutoff
    }

    pub fn read_bar(&self, symbol: Symbol, open_time_us: i64) -> Option<&BarRow> {
        self.bars.get(&(symbol, open_time_us))
    }

    pub fn has_original(
        &self,
        stream: super::LakeStream,
        symbol: Symbol,
        open_time_us: i64,
    ) -> bool {
        let key = (symbol, open_time_us);
        match stream {
            super::LakeStream::Bars1m => self.bars.contains_key(&key),
            super::LakeStream::Mark1m => self.marks.contains_key(&key),
            super::LakeStream::Trades1m => self.trades.contains_key(&key),
            super::LakeStream::OpenInterest1m => self.open_interest.contains_key(&key),
            super::LakeStream::Premium1m => self.premium.contains_key(&key),
            super::LakeStream::OpenInterestHist1m => self.oi_hist.contains_key(&key),
            super::LakeStream::Positioning1m => self.positioning.contains_key(&key),
            super::LakeStream::Funding1m => self.funding.contains_key(&key),
            super::LakeStream::HlAssetCtx1m => self.hl_asset_ctx.contains_key(&key),
        }
    }

    /// Original selected source/receipt, not a newly synthesized sample or publication time.
    pub fn read_mark(&self, symbol: Symbol, open_time_us: i64) -> Option<&MarkRow> {
        self.marks.get(&(symbol, open_time_us))
    }

    pub fn read_trade(&self, symbol: Symbol, open_time_us: i64) -> Option<&TradeRow> {
        self.trades.get(&(symbol, open_time_us))
    }

    pub fn trade_rows(&self, symbol: Symbol) -> impl Iterator<Item = &TradeRow> {
        self.trades
            .range((symbol, i64::MIN)..=(symbol, i64::MAX))
            .map(|(_, row)| row)
    }

    pub fn assess_bar(
        &self,
        symbol: Symbol,
        row: &BarRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess(&self.bars, symbol, row, |r, at| r.available_at_us = at)
    }
    pub fn assess_mark(
        &self,
        symbol: Symbol,
        row: &MarkRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess(&self.marks, symbol, row, |r, at| r.available_at_us = at)
    }
    pub fn assess_trade(
        &self,
        symbol: Symbol,
        row: &TradeRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess(&self.trades, symbol, row, |r, at| r.available_at_us = at)
    }

    /// Positive row identity only: matching output does not attest coverage of missing intervals.
    pub fn assess_open_interest(
        &self,
        symbol: Symbol,
        row: &OpenInterestRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess(&self.open_interest, symbol, row, |r, at| {
            r.available_at_us = at
        })
    }

    pub fn assess_premium(
        &self,
        symbol: Symbol,
        row: &PremiumRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess(&self.premium, symbol, row, |r, at| r.available_at_us = at)
    }

    pub fn assess_oi_hist(
        &self,
        symbol: Symbol,
        row: &OpenInterestHistRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess(&self.oi_hist, symbol, row, |r, at| r.available_at_us = at)
    }

    pub fn assess_positioning(
        &self,
        symbol: Symbol,
        row: &PositioningRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess(&self.positioning, symbol, row, |r, at| {
            r.available_at_us = at
        })
    }

    pub fn assess_funding(
        &self,
        symbol: Symbol,
        row: &FundingRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess(&self.funding, symbol, row, |r, at| r.available_at_us = at)
    }

    pub fn assess_hl_asset_ctx(
        &self,
        symbol: Symbol,
        row: &HlAssetCtxRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess(&self.hl_asset_ctx, symbol, row, |r, at| {
            r.available_at_us = at
        })
    }

    pub fn assess_buffered_bar(
        &self,
        symbol: Symbol,
        row: &BarRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess_buffered(&self.bars, symbol, row)
    }
    pub fn assess_buffered_mark(
        &self,
        symbol: Symbol,
        row: &MarkRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess_buffered(&self.marks, symbol, row)
    }
    pub fn assess_buffered_trade(
        &self,
        symbol: Symbol,
        row: &TradeRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess_buffered(&self.trades, symbol, row)
    }
    pub fn assess_buffered_open_interest(
        &self,
        symbol: Symbol,
        row: &OpenInterestRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess_buffered(&self.open_interest, symbol, row)
    }
    pub fn assess_buffered_premium(
        &self,
        symbol: Symbol,
        row: &PremiumRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess_buffered(&self.premium, symbol, row)
    }
    pub fn assess_buffered_oi_hist(
        &self,
        symbol: Symbol,
        row: &OpenInterestHistRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess_buffered(&self.oi_hist, symbol, row)
    }
    pub fn assess_buffered_positioning(
        &self,
        symbol: Symbol,
        row: &PositioningRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess_buffered(&self.positioning, symbol, row)
    }
    pub fn assess_buffered_funding(
        &self,
        symbol: Symbol,
        row: &FundingRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess_buffered(&self.funding, symbol, row)
    }
    pub fn assess_buffered_hl_asset_ctx(
        &self,
        symbol: Symbol,
        row: &HlAssetCtxRow,
    ) -> Result<PublicationDisposition, LakeError> {
        self.assess_buffered(&self.hl_asset_ctx, symbol, row)
    }

    fn assess_buffered<R: LakeRow>(
        &self,
        known: &OriginalRows<R>,
        symbol: Symbol,
        row: &R,
    ) -> Result<PublicationDisposition, LakeError> {
        let open = row.open_time_us();
        if !CORE_SYMBOLS.contains(&symbol)
            || row.revision() != 0
            || open < self.window.t0_us
            || open >= self.window.t1_us
            || open.rem_euclid(Dur::MINUTE.0) != 0
            || row.available_at_us() > self.cutoff
            || open
                .checked_add(Dur::MINUTE.0)
                .is_none_or(|close| close > row.available_at_us())
            || row.validate_values().is_err()
        {
            return Err(refuse(&self.root, "invalid buffered publication candidate"));
        }
        match known.get(&(symbol, open)) {
            None => Ok(PublicationDisposition::New),
            Some(original) if original == row => Ok(PublicationDisposition::AlreadyPublished),
            Some(_) => Err(refuse(&self.root, "buffered publication identity changed")),
        }
    }

    fn assess<R: LakeRow>(
        &self,
        known: &OriginalRows<R>,
        symbol: Symbol,
        row: &R,
        receipt: fn(&mut R, i64),
    ) -> Result<PublicationDisposition, LakeError> {
        let open = row.open_time_us();
        if !CORE_SYMBOLS.contains(&symbol)
            || row.revision() != 0
            || open.rem_euclid(Dur::MINUTE.0) != 0
            || open
                .checked_add(Dur::MINUTE.0)
                .is_none_or(|close| close > row.available_at_us())
            || row.validate_values().is_err()
        {
            return Err(refuse(&self.root, "invalid publication candidate"));
        }
        if open >= self.window.t1_us {
            return Ok(PublicationDisposition::New);
        }
        let original = known.get(&(symbol, open)).ok_or_else(|| {
            refuse(
                &self.root,
                &format!(
                    "historical publication evidence unavailable: stream={} symbol={symbol} open={open} available={} window=[{},{}) cutoff={}",
                    R::STREAM.name(), row.available_at_us(), self.window.t0_us,
                    self.window.t1_us, self.cutoff,
                ),
            )
        })?;
        if open < self.window.t0_us || row.available_at_us() < original.available_at_us() {
            return Err(refuse(&self.root, "publication window/receipt regressed"));
        }
        let mut comparison = row.clone();
        receipt(&mut comparison, original.available_at_us());
        if comparison != *original {
            return Err(refuse(&self.root, "historical publication content changed"));
        }
        Ok(PublicationDisposition::AlreadyPublished)
    }

    fn read_lake<R: LakeRow>(
        &self,
        manifest: &LakeManifest,
        guard: &dyn LakeReadGuard,
        budget: &mut ReadBudget,
    ) -> Result<OriginalRows<R>, LakeError> {
        if self.window.t0_us == self.window.t1_us {
            return Ok(BTreeMap::new());
        }
        let schema = super::load_lake_schema(R::STREAM)?;
        let mut rows = BTreeMap::new();
        for symbol in CORE_SYMBOLS {
            budget.check(&self.root)?;
            let Some(series) = manifest.find_series(symbol, R::STREAM) else {
                continue;
            };
            if series.lake_schema_sha256 != schema.sha256 {
                return Err(refuse(&self.root, "publication series schema changed"));
            }
            for entry in &series.files {
                budget.check(&self.root)?;
                if entry.min_open_time_us >= self.window.t1_us
                    || entry.max_open_time_us < self.window.t0_us
                {
                    continue;
                }
                // Authentication decodes the whole listed part, so guard that full extent too.
                validate_guard(
                    guard,
                    symbol,
                    entry.min_open_time_us,
                    entry
                        .max_open_time_us
                        .checked_add(Dur::MINUTE.0)
                        .ok_or_else(|| refuse(&self.root, "part extent overflow"))?,
                )?;
                let path = super::resolve_lake_path(&self.root, &entry.path);
                budget.file(&path, Some(entry.bytes))?;
                for row in read_publication_rows::<R>(
                    &self.root,
                    &schema,
                    entry,
                    self.window.t0_us,
                    self.window.t1_us,
                    budget.remaining_rows(),
                    &budget.control,
                )? {
                    if row.available_at_us() <= self.cutoff && row.revision() == 0 {
                        insert_original(&mut rows, symbol, row, false, budget, &path)?;
                    }
                }
            }
        }
        Ok(rows)
    }
}

fn insert_original<R: LakeRow>(
    rows: &mut OriginalRows<R>,
    symbol: Symbol,
    row: R,
    allow_existing: bool,
    budget: &mut ReadBudget,
    path: &Path,
) -> Result<(), LakeError> {
    budget.check(path)?;
    let key = (symbol, row.open_time_us());
    if let Some(old) = rows.get(&key) {
        if !allow_existing || old != &row {
            return Err(refuse(path, "duplicate publication identity differs"));
        }
        return Ok(());
    }
    if budget.rows >= budget.limits.max_rows {
        return Err(refuse(path, "publication row budget exceeded"));
    }
    rows.insert(key, row);
    budget.rows += 1;
    Ok(())
}

fn validate_guard(
    guard: &dyn LakeReadGuard,
    symbol: Symbol,
    t0_us: i64,
    t1_us: i64,
) -> Result<(), LakeError> {
    guard
        .validate_read(symbol, t0_us, t1_us)
        .map_err(|reason| LakeError::ReadRefused {
            symbol,
            t0_us,
            t1_us,
            reason,
        })
}
fn refuse(path: &Path, reason: &str) -> LakeError {
    LakeError::IntegrityMismatch {
        path: path.to_path_buf(),
        reason: reason.to_string(),
    }
}
