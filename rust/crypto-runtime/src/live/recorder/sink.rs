//! Store sink of the recorder (ARCHITECTURE.md §3-2 rows f · g · h · §3-7): Tape write-ahead
//! through `crypto_store::tape::TapeWriter`, rollup and context rows (PLAN I38-b: the Hyperliquid
//! rows under venue `hyperliquid`, the others under `binance_um`) staged per (symbol, stream, UTC window)
//! through `crypto_store::lake::write_live_staging_job` (row g; `crypto-runtime lake ingest` then
//! moves a job into the lake, row f). No Arrow and no file layout here.
//!
//! Window release: rows of one (symbol, stream) arrive in increasing `open_time`, so a row in a
//! later window completes every earlier window of that pair; otherwise a window is staged once
//! `now ≥ window end + settle`, where `settle = rollup_close_grace + mark_official_window` (the
//! latest a minute's row can be emitted, [`super::RecorderPolicy`]). `created_at_us` of a job =
//! the instant that released it (a row's `available_at` or the evaluation instant), never before
//! the newest `available_at` of its rows.
//!
//! Refusals are counted, never retried into an unbounded buffer: at W4/W5 (or when the
//! StorageBudget preflight / staging zone cap refuse) the window's rows are dropped and counted
//! (§3-7 W4 "나머지 중지"); a Tape append error is returned to the core, which counts it.
//! Watermark: the recorder has no disk census of its own; [`StoreRollupSink::set_watermark`] takes
//! the runtime census step (default W0), and the StorageBudget preflight (`min_free` 10GB = the W4
//! free-space axis) is checked by every staging write regardless.
mod maintenance;
mod publication;
pub(in crate::live::recorder) mod recovery_guard;
mod restore;
mod snapshot;
pub use snapshot::{PreparedStoreBuffers, StoreSinkSnapshot, StoreWindowSnapshot};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use crypto_domain::num::{Dur, Ts};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_store::lake::{
    BarRow, FundingRow, HlAssetCtxRow, LakeError, LakeRow, LiveStagingOutcome, LiveStagingRequest,
    MarkRow, OpenInterestHistRow, OpenInterestRow, PositioningRow, PremiumRow,
    PublicationDisposition, PublicationHistory, StagingWindow, TradeRow, ZoneCap,
    write_live_staging_job,
};
use crypto_store::ledger::Watermark;
use crypto_store::retention::{FreeSpaceProbe, Preflight};
use crypto_store::tape::{SealedTapeLimits, TapeOptions, TapeRecord, TapeWriter};

use super::RecorderPolicy;
use super::context::ContextRow;
use super::core::RollupSink;
use super::decision_sink::{DecisionCutSink, IngestSequenceSink};
use super::samples::build_trade_row;
use crate::live::error::LiveError;
use crate::live::rollup::TradeMinute;

/// Paths and limits of the store sink.
pub struct StoreSinkConfig {
    /// `data/lake` (absolute).
    pub lake_root: PathBuf,
    /// `data/runtime_v3/tape` (absolute).
    pub tape_root: PathBuf,
    pub producer: String,
    /// Recorder boot id (lock owner and the staging source revision).
    pub capture_id: String,
    pub preflight: Preflight,
    /// Storage policy row g zone (Z7).
    pub staging_zone: ZoneCap,
    pub tape: TapeOptions,
    /// Staging window length (one UTC hour = the Tape segment hour).
    pub window: Dur,
}

/// What the sink staged and dropped.
#[derive(Debug, Clone, Default, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SinkCounters {
    pub tape_records: u64,
    pub jobs_staged: u64,
    pub jobs_already_staged: u64,
    pub rows_staged: u64,
    /// Identical historical output suppressed using authenticated original stored rows.
    pub rows_reconciled: u64,
    /// Rows dropped because the watermark stopped staging (W4/W5).
    pub rows_dropped_watermark: u64,
    /// Rows dropped because a staging write failed otherwise (budget, zone cap, IO).
    pub rows_dropped_error: u64,
}

type Windows<R> = BTreeMap<(Symbol, i64), Vec<R>>;

pub struct StoreRollupSink {
    config: StoreSinkConfig,
    settle: Dur,
    tape: TapeWriter,
    archive_policy: Option<String>,
    last_decision_receipt: Option<crypto_store::tape::TapeReceipt>,
    /// Scoped to this exclusive writer and the exact authenticated physical EOF.
    checkpoint_cut: std::cell::RefCell<Option<restore::ValidatedCheckpointCut>>,
    free_space: Box<dyn FreeSpaceProbe + Send>,
    watermark: Watermark,
    bars: Windows<BarRow>,
    marks: Windows<MarkRow>,
    trades: Windows<TradeRow>,
    open_interest: Windows<OpenInterestRow>,
    premium: Windows<PremiumRow>,
    oi_hist: Windows<OpenInterestHistRow>,
    positioning: Windows<PositioningRow>,
    funding: Windows<FundingRow>,
    hl_asset_ctx: Windows<HlAssetCtxRow>,
    counters: SinkCounters,
    publication: Option<crypto_store::lake::PublicationHistory>,
    trade_publications: Option<super::core::publication::TradePublicationReplay>,
    pub(in crate::live::recorder) recovery: Option<recovery_guard::RecoveryPublications>,
}

impl StoreRollupSink {
    /// Existing exclusive source lease for authenticated WAL adoption; no append handle exposed.
    pub fn tape_writer(&self) -> &TapeWriter {
        &self.tape
    }
    /// Opens the Tape writer (lockfile, continuity scan); nothing else is touched until data comes.
    pub fn open(
        config: StoreSinkConfig,
        policy: &RecorderPolicy,
        free_space: Box<dyn FreeSpaceProbe + Send>,
    ) -> Result<StoreRollupSink, LiveError> {
        Self::open_composed(config, policy, free_space, None, None, &Default::default())
    }

    /// Resident composition of row h+i. The sealed owner is fixed below the same lake root
    /// already authenticated by StoreSinkSnapshot; no second Store/Tape effect path is created.
    pub fn open_with_sealed(
        config: StoreSinkConfig,
        policy: &RecorderPolicy,
        free_space: Box<dyn FreeSpaceProbe + Send>,
        sealed_root: &Path,
        limits: SealedTapeLimits,
    ) -> Result<StoreRollupSink, LiveError> {
        if sealed_root != config.lake_root.join("tape") {
            return Err(sink_error(
                "sealed Tape root must be the fixed lake_root/tape owner",
            ));
        }
        Self::open_composed(
            config,
            policy,
            free_space,
            Some((sealed_root, limits)),
            None,
            &Default::default(),
        )
    }

    /// The original production Tape owner, same locked reader, and same P3 seal worker.
    /// No archive copy is performed during this constructor; cold open builds bounded metadata.
    pub fn open_with_archive(
        config: StoreSinkConfig,
        policy: &RecorderPolicy,
        free_space: Box<dyn FreeSpaceProbe + Send>,
        owner: super::start::ResidentTapeArchive,
    ) -> Result<StoreRollupSink, LiveError> {
        Self::open_with_archive_controlled(config, policy, free_space, owner, &Default::default())
    }

    pub fn open_with_archive_controlled(
        config: StoreSinkConfig,
        policy: &RecorderPolicy,
        free_space: Box<dyn FreeSpaceProbe + Send>,
        owner: super::start::ResidentTapeArchive,
        control: &crypto_store::checkpoint::CheckpointReadControl,
    ) -> Result<StoreRollupSink, LiveError> {
        control.check().map_err(sink_error)?;
        if owner.sealed_root != config.lake_root.join("tape") || owner.policy_id.trim().is_empty() {
            return Err(sink_error(
                "archive Tape assembly differs from its original sealed/policy owner",
            ));
        }
        let sealed = Some((owner.sealed_root.as_path(), owner.limits));
        Self::open_composed(
            config,
            policy,
            free_space,
            sealed,
            Some((owner.archive, owner.admission, owner.policy_id)),
            control,
        )
    }

    fn open_composed(
        config: StoreSinkConfig,
        policy: &RecorderPolicy,
        free_space: Box<dyn FreeSpaceProbe + Send>,
        sealed: Option<(&Path, SealedTapeLimits)>,
        archive: Option<(
            crypto_store::tape::sealed::TapeArchiveOwner,
            crypto_store::tape::sealed::TapeArchiveAdmission,
            String,
        )>,
        control: &crypto_store::checkpoint::CheckpointReadControl,
    ) -> Result<StoreRollupSink, LiveError> {
        control.check().map_err(sink_error)?;
        if config.window.0 <= 0 {
            return Err(LiveError::Policy {
                detail: "staging window must be positive".to_string(),
            });
        }
        let settle = policy
            .rollup_close_grace
            .checked_add(policy.mark_official_window)?;
        let options = TapeOptions {
            owner: config.tape.owner.clone(),
            policy: config.tape.policy,
            zone: config.tape.zone.clone(),
            sealed_through: config.tape.sealed_through,
        };
        let archive_policy = archive.as_ref().map(|(_, _, id)| id.clone());
        let tape = match (sealed, archive) {
            (Some((root, limits)), Some((owner, admission, _))) => {
                TapeWriter::open_with_archive_admission_controlled(
                    &config.tape_root,
                    root,
                    options,
                    limits,
                    owner,
                    admission,
                    control,
                )
            }
            (Some((root, limits)), None) => {
                TapeWriter::open_with_sealed(&config.tape_root, root, options, limits)
            }
            (None, None) => TapeWriter::open(&config.tape_root, options),
            (None, Some(_)) => {
                return Err(sink_error("archive requires the original sealed owner"));
            }
        }
        .map_err(sink_error)?;
        control.check().map_err(sink_error)?;
        tape.validate_ingest_origin().map_err(sink_error)?;
        Ok(StoreRollupSink {
            config,
            settle,
            tape,
            archive_policy,
            last_decision_receipt: None,
            checkpoint_cut: std::cell::RefCell::new(None),
            free_space,
            watermark: Watermark::W0,
            bars: BTreeMap::new(),
            marks: BTreeMap::new(),
            trades: BTreeMap::new(),
            open_interest: BTreeMap::new(),
            premium: BTreeMap::new(),
            oi_hist: BTreeMap::new(),
            positioning: BTreeMap::new(),
            funding: BTreeMap::new(),
            hl_asset_ctx: BTreeMap::new(),
            counters: SinkCounters::default(),
            publication: None,
            recovery: None,
            trade_publications: None,
        })
    }

    /// The runtime census step (module docs).
    pub fn set_watermark(&mut self, watermark: Watermark) {
        self.watermark = watermark;
    }

    pub fn counters(&self) -> &SinkCounters {
        &self.counters
    }

    /// Stages every buffered window at `now` and closes the Tape segment (normal stop).
    pub fn close(mut self, now: Ts) -> Result<SinkCounters, LiveError> {
        self.release_before(i64::MAX, now);
        self.tape.close().map_err(sink_error)?;
        Ok(self.counters)
    }

    /// Seal the original durable input stream without releasing uncheckpointed output windows.
    /// Cold recovery authenticates the original checkpoint, economic suffix and source stream;
    /// provisional market recurrence is reconciled again before decision ownership is resumed.
    pub(in crate::live::recorder) fn seal_for_restart(self) -> Result<SinkCounters, LiveError> {
        self.tape.close().map_err(sink_error)?;
        Ok(self.counters)
    }

    fn window_start(&self, open_time_us: i64) -> i64 {
        open_time_us.div_euclid(self.config.window.0) * self.config.window.0
    }

    /// Stages every window starting before `limit` (per pair) at `now`.
    fn release_before(&mut self, limit: i64, now: Ts) {
        let bars = take_before(&mut self.bars, |_, start| start < limit);
        let marks = take_before(&mut self.marks, |_, start| start < limit);
        let trades = take_before(&mut self.trades, |_, start| start < limit);
        let oi = take_before(&mut self.open_interest, |_, start| start < limit);
        let premium = take_before(&mut self.premium, |_, start| start < limit);
        let oi_hist = take_before(&mut self.oi_hist, |_, start| start < limit);
        let positioning = take_before(&mut self.positioning, |_, start| start < limit);
        let funding = take_before(&mut self.funding, |_, start| start < limit);
        let hl = take_before(&mut self.hl_asset_ctx, |_, start| start < limit);
        self.stage_all(bars, now);
        self.stage_all(marks, now);
        self.stage_all(trades, now);
        self.stage_all(oi, now);
        self.stage_all(premium, now);
        self.stage_all(oi_hist, now);
        self.stage_all(positioning, now);
        self.stage_all(funding, now);
        self.stage_all(hl, now);
    }

    fn stage_all<R: LakeRow>(&mut self, windows: Windows<R>, now: Ts) {
        for ((symbol, start), rows) in windows {
            self.stage_window(symbol, start, &rows, now);
        }
    }

    /// Venue a row family is staged under: Hyperliquid asset contexts on `hyperliquid` (R13), every
    /// other stream on `binance_um`.
    fn venue_of<R: LakeRow>() -> Venue {
        if R::STREAM == crypto_store::lake::LakeStream::HlAssetCtx1m {
            Venue::Hyperliquid
        } else {
            Venue::BinanceUm
        }
    }

    fn stage_window<R: LakeRow>(&mut self, symbol: Symbol, start: i64, rows: &[R], now: Ts) {
        // A job is never written "before" a row it holds became available (staging rule
        // available_at <= created_at_us).
        let newest = rows
            .iter()
            .map(LakeRow::available_at_us)
            .max()
            .unwrap_or(now.0);
        let now = Ts(now.0.max(newest));
        let request = LiveStagingRequest {
            lake_root: &self.config.lake_root,
            venue: Self::venue_of::<R>(),
            symbol,
            window: StagingWindow {
                t0_us: start,
                t1_us: start.saturating_add(self.config.window.0),
            },
            producer: &self.config.producer,
            capture_id: &self.config.capture_id,
            created_at_us: now.0,
            watermark: self.watermark,
            preflight: &self.config.preflight,
            staging_zone: &self.config.staging_zone,
        };
        let count = rows.len() as u64;
        match write_live_staging_job(&request, rows, &*self.free_space) {
            Ok(LiveStagingOutcome::Staged { .. }) => {
                self.counters.jobs_staged += 1;
                self.counters.rows_staged += count;
            }
            Ok(LiveStagingOutcome::AlreadyStaged { .. }) => self.counters.jobs_already_staged += 1,
            Err(LakeError::WatermarkStop { .. }) => self.counters.rows_dropped_watermark += count,
            Err(_) => self.counters.rows_dropped_error += count,
        }
    }

    /// Buffers `row` of `symbol`; earlier windows of the same pair are complete and staged.
    fn buffer<R: LakeRow>(
        &mut self,
        select: fn(&mut StoreRollupSink) -> &mut Windows<R>,
        symbol: Symbol,
        row: R,
    ) {
        let start = self.window_start(row.open_time_us());
        let released_at = Ts(row.available_at_us());
        let done = take_before(select(self), |pair, s| pair == symbol && s < start);
        self.stage_all(done, released_at);
        select(self).entry((symbol, start)).or_default().push(row);
    }

    /// Compares actual native context output with original publication identity before buffering.
    /// Suppression proves this row only, never complete context coverage or decision readiness.
    fn record_context_row<R: LakeRow>(
        &mut self,
        symbol: Symbol,
        row: R,
        assess: fn(&PublicationHistory, Symbol, &R) -> Result<PublicationDisposition, LakeError>,
        select: fn(&mut StoreRollupSink) -> &mut Windows<R>,
    ) -> Result<(), LiveError> {
        let previous = self
            .publication
            .as_ref()
            .map(|history| assess(history, symbol, &row))
            .transpose()
            .map_err(sink_error)?;
        if self.record_reconciled(previous)? {
            return Ok(());
        }
        self.buffer(select, symbol, row);
        Ok(())
    }
}

/// Removes and returns the windows matching `due`.
fn take_before<R>(windows: &mut Windows<R>, due: impl Fn(Symbol, i64) -> bool) -> Windows<R> {
    let keys: Vec<(Symbol, i64)> = windows
        .keys()
        .filter(|(symbol, start)| due(*symbol, *start))
        .copied()
        .collect();
    keys.into_iter()
        .filter_map(|key| windows.remove(&key).map(|rows| (key, rows)))
        .collect()
}

fn sink_error(error: impl std::fmt::Display) -> LiveError {
    LiveError::Sink {
        detail: error.to_string(),
    }
}

impl IngestSequenceSink for StoreRollupSink {
    fn allocate_ingest_sequence(&mut self, minimum: u64, at: Ts) -> Result<u64, LiveError> {
        let before = self.tape.next_seq();
        let sequence = self
            .tape
            .allocate_ingest_sequence(minimum, at)
            .map_err(sink_error)?;
        self.counters.tape_records = self
            .counters
            .tape_records
            .checked_add(self.tape.next_seq() - before)
            .ok_or_else(|| sink_error("Tape record counter exhausted"))?;
        Ok(sequence)
    }
}

impl StoreRollupSink {
    /// Raw frames and typed nondecision metadata share the same durable append owner.
    pub(in crate::live::recorder) fn write_metadata(
        &mut self,
        record: &TapeRecord,
    ) -> Result<crypto_store::tape::TapeReceipt, LiveError> {
        let total = self
            .counters
            .tape_records
            .checked_add(1)
            .ok_or_else(|| sink_error("Tape metadata counter exhausted"))?;
        let receipt = self
            .tape
            .append(std::slice::from_ref(record))
            .map_err(sink_error)?;
        self.counters.tape_records = total;
        Ok(receipt)
    }
}

impl DecisionCutSink for StoreRollupSink {
    fn write_decision_cut(
        &mut self,
        records: &[TapeRecord],
    ) -> Result<crypto_store::tape::TapeReceipt, LiveError> {
        let count = u64::try_from(records.len()).map_err(sink_error)?;
        let total = self
            .counters
            .tape_records
            .checked_add(count)
            .ok_or_else(|| LiveError::Sink {
                detail: "decision Tape record counter exhausted".to_string(),
            })?;
        let receipt = self.tape.append(records).map_err(sink_error)?;
        self.counters.tape_records = total;
        self.last_decision_receipt = Some(receipt);
        Ok(receipt)
    }
}

impl RollupSink for StoreRollupSink {
    fn write_ahead(&mut self, record: &TapeRecord) -> Result<(), LiveError> {
        self.write_metadata(record).map(|_| ())
    }

    fn record_bar(&mut self, symbol: Symbol, row: BarRow) -> Result<(), LiveError> {
        let previous = self
            .publication
            .as_ref()
            .map(|history| history.assess_bar(symbol, &row))
            .transpose()
            .map_err(sink_error)?;
        if self.record_reconciled(previous)? {
            return Ok(());
        }
        self.buffer(|sink| &mut sink.bars, symbol, row);
        Ok(())
    }

    fn record_mark(&mut self, symbol: Symbol, row: MarkRow) -> Result<(), LiveError> {
        if self.accept_recovered_mark(symbol, &row)? {
            self.buffer(|sink| &mut sink.marks, symbol, row);
            return Ok(());
        }
        let previous = self
            .publication
            .as_ref()
            .map(|history| history.assess_mark(symbol, &row))
            .transpose()
            .map_err(sink_error)?;
        if self.record_reconciled(previous)? {
            return Ok(());
        }
        self.buffer(|sink| &mut sink.marks, symbol, row);
        Ok(())
    }

    fn record_trade_minute(
        &mut self,
        symbol: Symbol,
        minute: TradeMinute,
    ) -> Result<(), LiveError> {
        let row = build_trade_row(&minute)?;
        if self.quarantine_recovered_trade(symbol, &row)? {
            return Ok(());
        }
        let previous = self
            .publication
            .as_ref()
            .map(|history| history.assess_trade(symbol, &row))
            .transpose()
            .map_err(sink_error)?;
        if self.record_reconciled(previous)? {
            if let Some(replay) = &mut self.trade_publications {
                replay.acknowledge(symbol, minute.open_time);
            }
            return Ok(());
        }
        self.buffer(|sink| &mut sink.trades, symbol, row);
        Ok(())
    }

    fn record_open_interest(
        &mut self,
        symbol: Symbol,
        row: OpenInterestRow,
    ) -> Result<(), LiveError> {
        self.record_context_row(
            symbol,
            row,
            PublicationHistory::assess_open_interest,
            |sink| &mut sink.open_interest,
        )
    }

    fn record_premium(&mut self, symbol: Symbol, row: PremiumRow) -> Result<(), LiveError> {
        self.record_context_row(symbol, row, PublicationHistory::assess_premium, |sink| {
            &mut sink.premium
        })
    }

    fn record_context(&mut self, row: ContextRow) -> Result<(), LiveError> {
        match row {
            ContextRow::OpenInterestHist(symbol, row) => {
                self.record_context_row(symbol, row, PublicationHistory::assess_oi_hist, |sink| {
                    &mut sink.oi_hist
                })
            }
            ContextRow::Positioning(symbol, row) => self.record_context_row(
                symbol,
                row,
                PublicationHistory::assess_positioning,
                |sink| &mut sink.positioning,
            ),
            ContextRow::Funding(symbol, row) => {
                self.record_context_row(symbol, row, PublicationHistory::assess_funding, |sink| {
                    &mut sink.funding
                })
            }
            ContextRow::HlAssetCtx(symbol, row) => self.record_context_row(
                symbol,
                row,
                PublicationHistory::assess_hl_asset_ctx,
                |sink| &mut sink.hl_asset_ctx,
            ),
        }
    }

    /// Stages the windows whose end + settle has passed.
    fn release_due(&mut self, now: Ts) -> Result<(), LiveError> {
        let horizon = now.0.saturating_sub(self.settle.0);
        // A window [start, start + w) is due when start + w <= horizon.
        let limit = horizon
            .saturating_sub(self.config.window.0)
            .saturating_add(1);
        self.release_before(limit, now);
        Ok(())
    }
}
