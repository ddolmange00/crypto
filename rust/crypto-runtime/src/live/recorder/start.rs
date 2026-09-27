//! Start mode of the capture-only recorder: `crypto-runtime record --run --for <d> --report <p>`
//! (PLAN I34-a C80-11; ARCHITECTURE.md §3-2 rows f · g · h, §3-7). Starting it needs 대표님
//! approval (OWN-L); it connects to the public market-data allowlist only ([`super::run`]).
//!
//! Wiring ([`execute_record_run`]):
//! - sink config from the storage policy ([`build_store_sink_config`]): lake root = row f's part
//!   location prefix (its `_staging/` under row g), Tape root = row h's segment location prefix,
//!   zone caps of rows g (Z7) and h (Z2), `[preflight]`, one UTC-hour staging window, capture id =
//!   the run's boot id (`rec-<started_at µs>-<pid>`);
//! - watermark guard: the `maintain --once` census ([`read_watermark_sample`]: bytes per zone,
//!   free bytes, §3-7 step) at start and every `[census] zone_bytes_interval`; each step reaches
//!   the sink before its next staging write ([`WatermarkGatedSink`]); W4 or worse at start refuses
//!   the run, during the run stops it (§3-7 W4 "나머지 중지"). A census that fails = W1 (§4-2);
//! - stop: the duration elapses, the stop file appears (polled every [`STOP_FILE_POLL`]), Ctrl-C,
//!   a watermark stop, or the recorder loop ending on its own; then `StoreRollupSink::close`;
//! - bytes: the files under the Tape root (row h) and the lake staging area (row g) are listed
//!   before and after; created bytes = the growth of every file (new files count whole), so only
//!   what this run wrote counts unless another writer grows files there at the same time.
//!
//! Row f (lake parts) is not written by the recorder: `crypto-runtime lake ingest` applies the
//! staged jobs (not automatic, reported). The staged jobs are ephemeral (row g), so the lake bytes
//! of the captured rows are only known after ingest.
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use crypto_domain::num::{Dur, Ts};
use crypto_domain::symbol::Symbol;
use crypto_store::lake::{BarRow, MarkRow, OpenInterestRow, PremiumRow, STAGING_DIR, ZoneCap};
use crypto_store::ledger::{LockOwner, Watermark};
use crypto_store::retention::{
    FreeSpaceProbe, StoragePolicy, SystemFreeSpaceProbe, load_storage_policy,
};
use crypto_store::tape::{TAPE_WRITER_LOCK, TapeOptions, TapePolicy, TapeRecord};
use tokio::sync::watch;

use super::RecorderPolicy;
use super::core::RollupSink;
use super::run::{RecorderRunEnd, execute_recorder};
use super::sink::{SinkCounters, StoreRollupSink, StoreSinkConfig};
use crate::archive::{find_policy_store, validate_source_locations};
use crate::lake::{LAKE_STAGING_ROW, find_lake_zone_cap};
use crate::live::clock::{SystemWallClock, WallClock};
use crate::live::error::LiveError;
use crate::live::policy::LivePolicy;
use crate::live::rollup::TradeMinute;
use crate::live::transport::to_std_duration;
use crate::maintain::build_policy_plan;
use crate::maintain::disk_usage::{
    LOCATION_SEPARATOR, LocationPrefix, build_prefix_path, compute_location_prefix,
};
use crate::maintain::once::{compute_census, locate_lake_root};

/// Storage contract row of the Tape (ARCHITECTURE.md §3-2 row h).
pub const TAPE_STORE_ROW: &str = "h";
/// Producer name in every staging job of the recorder.
pub const RECORDER_PRODUCER: &str = "crypto-runtime record";
/// Stop-file poll period: 5 s = the upper bound the C80-11 run brief (2026-09-27) sets for noticing
/// `<report>.stop`.
pub const STOP_FILE_POLL: Dur = Dur(5 * Dur::SECOND.0);
/// Step a failed census counts as (ARCHITECTURE.md §4-2 "census 실패 = W1 취급").
const CENSUS_FAILED_STEP: Watermark = Watermark::W1;

/// Inputs of `record --run`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RecordRunCommand {
    pub policy_path: PathBuf,
    pub arch_path: PathBuf,
    /// Repository root the policy locations are relative to.
    pub repo_root: PathBuf,
    pub duration: Dur,
    /// The run stops once this file exists (`<report>.stop`).
    pub stop_file: PathBuf,
}

/// One watermark census.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WatermarkSample {
    pub at: Ts,
    pub watermark: Watermark,
    /// Why the step holds (`census_failed: …` for a failed census).
    pub reasons: Vec<String>,
    pub free_bytes: Option<u64>,
    pub budget_used: u64,
    pub budget_total: u64,
}

/// Why the run stopped.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StopReason {
    DurationElapsed,
    StopFile,
    Interrupted,
    /// The census reached a step that stops every write but ledger P0/P1, protection and Tape.
    Watermark(Watermark),
    /// The recorder loop returned on its own (every receive task ended, or an error).
    RecorderEnded,
}

/// Bytes of one store row this run created.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RowBytes {
    pub row: &'static str,
    pub root: PathBuf,
    pub before_bytes: u64,
    pub after_bytes: u64,
    pub created_bytes: u64,
    /// Files that are new or grew.
    pub files_written: u64,
}

/// Everything the report shows.
#[derive(Debug, Clone)]
pub struct RecordRunReport {
    pub capture_id: String,
    pub started_at: Ts,
    /// The instant the recorder loop returned (before the sink closed).
    pub ended_at: Ts,
    pub stop_reason: StopReason,
    /// `None` when the loop failed (`recorder_error`).
    pub end: Option<RecorderRunEnd>,
    pub recorder_error: Option<String>,
    pub sink: SinkCounters,
    pub close_error: Option<String>,
    pub watermarks: Vec<WatermarkSample>,
    pub rows: Vec<RowBytes>,
}

/// Census closure: one watermark sample at the given instant (blocking; runs off the runtime).
pub type CensusFn = Arc<dyn Fn(Ts) -> WatermarkSample + Send + Sync>;

/// When [`watch_stop_conditions`] ends the run.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StopConditions {
    pub duration: Dur,
    pub stop_file: PathBuf,
    pub census_every: Dur,
    pub stop_file_poll: Dur,
}

fn policy_error(error: impl std::fmt::Display) -> LiveError {
    LiveError::Policy {
        detail: error.to_string(),
    }
}

fn sink_error(error: impl std::fmt::Display) -> LiveError {
    LiveError::Sink {
        detail: error.to_string(),
    }
}

/// Sink config of `record --run` from the storage policy (module docs); `repo_root` absolute.
pub fn build_store_sink_config(
    policy: &StoragePolicy,
    repo_root: &Path,
    capture_id: &str,
) -> Result<StoreSinkConfig, LiveError> {
    let lake_root = locate_lake_root(policy, repo_root).map_err(policy_error)?;
    let staging_row = find_policy_store(policy, LAKE_STAGING_ROW).map_err(policy_error)?;
    let tape_row = find_policy_store(policy, TAPE_STORE_ROW).map_err(policy_error)?;
    let tape_root = locate_tape_root(&tape_row.path, repo_root)?;
    validate_source_locations(tape_row, &[tape_root.join(TAPE_WRITER_LOCK)], repo_root)
        .map_err(policy_error)?;
    let staging_zone: ZoneCap = find_lake_zone_cap(policy, staging_row).map_err(policy_error)?;
    let tape_zone = find_lake_zone_cap(policy, tape_row).map_err(policy_error)?;
    Ok(StoreSinkConfig {
        lake_root,
        tape_root,
        producer: RECORDER_PRODUCER.to_string(),
        capture_id: capture_id.to_string(),
        preflight: policy.preflight.clone(),
        staging_zone,
        tape: TapeOptions {
            owner: LockOwner::current(capture_id),
            policy: TapePolicy::default(),
            zone: tape_zone,
            // No Tape seal job exists yet (§4-2, not wired): every segment is present.
            sealed_through: 0,
        },
        window: Dur::HOUR,
    })
}

/// The Tape root = the fixed prefix of row h's only templated location
/// (`data/runtime_v3/tape/<yyyymmdd>/…`).
fn locate_tape_root(path: &str, repo_root: &Path) -> Result<PathBuf, LiveError> {
    let roots: Vec<PathBuf> = path
        .split(LOCATION_SEPARATOR)
        .filter_map(|location| match compute_location_prefix(location) {
            LocationPrefix::Relative(prefix) if prefix != location.trim() => {
                Some(build_prefix_path(repo_root, &prefix))
            }
            LocationPrefix::Relative(_) | LocationPrefix::Unmeasured(_) => None,
        })
        .collect();
    match roots.as_slice() {
        [root] => Ok(root.clone()),
        _ => Err(policy_error(format!(
            "row {TAPE_STORE_ROW} declares {} templated segment locations; record needs exactly one",
            roots.len()
        ))),
    }
}

/// The `maintain --once` census at `at`; any failure = [`CENSUS_FAILED_STEP`] with the reason.
pub fn read_watermark_sample(
    policy: &StoragePolicy,
    arch_path: &Path,
    repo_root: &Path,
    free_space: &dyn FreeSpaceProbe,
    at: Ts,
) -> WatermarkSample {
    let plan = match build_policy_plan(policy, arch_path, repo_root) {
        Ok(plan) => plan,
        Err(error) => return build_census_failure(at, error.to_string()),
    };
    let census = compute_census(policy, &plan, free_space, repo_root);
    let Some(level) = census.watermark else {
        return build_census_failure(at, "the policy declares no watermark".to_string());
    };
    let Some(watermark) = Watermark::from_id(&level.id) else {
        return build_census_failure(at, format!("unknown watermark id {}", level.id));
    };
    WatermarkSample {
        at,
        watermark,
        reasons: level.reasons,
        free_bytes: census.free_bytes,
        budget_used: census.budget_used,
        budget_total: census.budget_total,
    }
}

fn build_census_failure(at: Ts, detail: String) -> WatermarkSample {
    WatermarkSample {
        at,
        watermark: CENSUS_FAILED_STEP,
        reasons: vec![format!("census_failed: {detail}")],
        free_bytes: None,
        budget_used: 0,
        budget_total: 0,
    }
}

/// One census off the runtime threads (the zone walk is blocking IO).
async fn run_census(census: &CensusFn, clock: &Arc<dyn WallClock>) -> WatermarkSample {
    let census = Arc::clone(census);
    let at = clock.read_now();
    match tokio::task::spawn_blocking(move || census(at)).await {
        Ok(sample) => sample,
        Err(error) => build_census_failure(at, format!("census task: {error}")),
    }
}

/// Waits for the first stop condition; every census is pushed to `history` and published on
/// `watermark_tx`. The start census is the caller's (the first periodic one runs one period later).
pub async fn watch_stop_conditions(
    conditions: &StopConditions,
    census: CensusFn,
    clock: Arc<dyn WallClock>,
    watermark_tx: &watch::Sender<Watermark>,
    history: &mut Vec<WatermarkSample>,
) -> StopReason {
    let deadline = tokio::time::sleep(to_std_duration(conditions.duration));
    tokio::pin!(deadline);
    let mut poll = tokio::time::interval(to_std_duration(conditions.stop_file_poll));
    let mut census_tick = tokio::time::interval(to_std_duration(conditions.census_every));
    census_tick.tick().await;
    let interrupt = tokio::signal::ctrl_c();
    tokio::pin!(interrupt);
    let mut interrupt_armed = true;
    loop {
        tokio::select! {
            () = &mut deadline => return StopReason::DurationElapsed,
            _ = poll.tick() => {
                if conditions.stop_file.try_exists().unwrap_or(false) {
                    return StopReason::StopFile;
                }
            }
            _ = census_tick.tick() => {
                let sample = run_census(&census, &clock).await;
                let step = sample.watermark;
                watermark_tx.send_replace(step);
                history.push(sample);
                if step.is_ledger_p0_p1_only() {
                    return StopReason::Watermark(step);
                }
            }
            result = &mut interrupt, if interrupt_armed => match result {
                Ok(()) => return StopReason::Interrupted,
                // No console handler on this host: the other conditions still stop the run.
                Err(_) => interrupt_armed = false,
            },
        }
    }
}

/// Store sink behind the census step: every call first hands the latest step to the sink, so a
/// staging write never uses a step older than the last census.
pub struct WatermarkGatedSink<'a> {
    pub inner: &'a mut StoreRollupSink,
    pub watermark: watch::Receiver<Watermark>,
}

impl WatermarkGatedSink<'_> {
    fn apply_step(&mut self) -> &mut StoreRollupSink {
        let step = *self.watermark.borrow();
        self.inner.set_watermark(step);
        self.inner
    }
}

impl RollupSink for WatermarkGatedSink<'_> {
    fn write_ahead(&mut self, record: &TapeRecord) -> Result<(), LiveError> {
        self.apply_step().write_ahead(record)
    }

    fn record_bar(&mut self, symbol: Symbol, row: BarRow) -> Result<(), LiveError> {
        self.apply_step().record_bar(symbol, row)
    }

    fn record_mark(&mut self, symbol: Symbol, row: MarkRow) -> Result<(), LiveError> {
        self.apply_step().record_mark(symbol, row)
    }

    fn record_trade_minute(
        &mut self,
        symbol: Symbol,
        minute: TradeMinute,
    ) -> Result<(), LiveError> {
        self.apply_step().record_trade_minute(symbol, minute)
    }

    fn record_open_interest(
        &mut self,
        symbol: Symbol,
        row: OpenInterestRow,
    ) -> Result<(), LiveError> {
        self.apply_step().record_open_interest(symbol, row)
    }

    fn record_premium(&mut self, symbol: Symbol, row: PremiumRow) -> Result<(), LiveError> {
        self.apply_step().record_premium(symbol, row)
    }

    fn record_context(&mut self, row: super::context::ContextRow) -> Result<(), LiveError> {
        self.apply_step().record_context(row)
    }

    fn release_due(&mut self, now: Ts) -> Result<(), LiveError> {
        self.apply_step().release_due(now)
    }
}

/// Size of every regular file below `root` (links not followed); a missing root = empty.
pub fn read_file_sizes(root: &Path) -> std::io::Result<BTreeMap<PathBuf, u64>> {
    let mut sizes = BTreeMap::new();
    let mut pending = vec![root.to_path_buf()];
    while let Some(dir) = pending.pop() {
        let entries = match std::fs::read_dir(&dir) {
            Ok(entries) => entries,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => continue,
            Err(error) => return Err(error),
        };
        for entry in entries {
            let entry = entry?;
            let kind = entry.file_type()?;
            if kind.is_dir() {
                pending.push(entry.path());
            } else if kind.is_file() {
                sizes.insert(entry.path(), entry.metadata()?.len());
            }
        }
    }
    Ok(sizes)
}

/// Bytes `after` grew by relative to `before` (module docs).
pub fn compute_row_bytes(
    row: &'static str,
    root: &Path,
    before: &BTreeMap<PathBuf, u64>,
    after: &BTreeMap<PathBuf, u64>,
) -> RowBytes {
    let mut created = 0u64;
    let mut files = 0u64;
    for (path, size) in after {
        let grown = size.saturating_sub(before.get(path).copied().unwrap_or(0));
        if grown > 0 || !before.contains_key(path) {
            files += 1;
        }
        created = created.saturating_add(grown);
    }
    RowBytes {
        row,
        root: root.to_path_buf(),
        before_bytes: before.values().fold(0u64, |sum, v| sum.saturating_add(*v)),
        after_bytes: after.values().fold(0u64, |sum, v| sum.saturating_add(*v)),
        created_bytes: created,
        files_written: files,
    }
}

async fn read_sizes_blocking(
    roots: Vec<PathBuf>,
) -> Result<Vec<BTreeMap<PathBuf, u64>>, LiveError> {
    tokio::task::spawn_blocking(move || {
        roots
            .iter()
            .map(|root| {
                read_file_sizes(root).map_err(|e| sink_error(format!("{}: {e}", root.display())))
            })
            .collect()
    })
    .await
    .map_err(sink_error)?
}

/// Runs `record --run` on a multi-thread runtime it builds (module docs).
pub fn execute_record_command(command: &RecordRunCommand) -> Result<RecordRunReport, LiveError> {
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .build()
        .map_err(sink_error)?;
    runtime.block_on(execute_record_run(command))
}

/// The run: refused before anything is opened when the policy cannot be read, the stop file
/// already exists or the start census is W4 or worse.
pub async fn execute_record_run(command: &RecordRunCommand) -> Result<RecordRunReport, LiveError> {
    validate_record_start(command)?;
    let policy = load_storage_policy(&command.policy_path).map_err(policy_error)?;
    let repo_root = std::path::absolute(&command.repo_root).map_err(sink_error)?;
    let census_every = Dur(policy.census.zone_bytes_interval.0).checked_mul(Dur::MILLISECOND.0)?;
    let clock: Arc<dyn WallClock> = Arc::new(SystemWallClock);
    let started_at = clock.read_now();
    let capture_id = format!("rec-{}-{}", started_at.0, std::process::id());
    let config = build_store_sink_config(&policy, &repo_root, &capture_id)?;
    let census = build_census_fn(policy, command.arch_path.clone(), repo_root);
    let first = run_census(&census, &clock).await;
    if first.watermark.is_ledger_p0_p1_only() {
        return Err(policy_error(format!(
            "watermark {:?} at start ({}): the recorder is not started",
            first.watermark,
            first.reasons.join(",")
        )));
    }
    let roots = vec![config.tape_root.clone(), config.lake_root.join(STAGING_DIR)];
    let before = read_sizes_blocking(roots.clone()).await?;
    let recorder = RecorderPolicy::initial();
    let mut sink = StoreRollupSink::open(config, &recorder, Box::new(SystemFreeSpaceProbe))?;
    let conditions = StopConditions {
        duration: command.duration,
        stop_file: command.stop_file.clone(),
        census_every,
        stop_file_poll: STOP_FILE_POLL,
    };
    let mut watermarks = vec![first];
    let (result, stop_reason) = drive_recorder(
        &mut sink,
        recorder,
        &conditions,
        census,
        &clock,
        &mut watermarks,
    )
    .await;
    let ended_at = clock.read_now();
    let (sink_counters, close_error) = close_sink(sink, ended_at);
    let rows = measure_rows(&roots, &before).await?;
    let (end, recorder_error) = match result {
        Ok(end) => (Some(end), None),
        Err(error) => (None, Some(error.to_string())),
    };
    Ok(RecordRunReport {
        capture_id,
        started_at,
        ended_at,
        stop_reason,
        end,
        recorder_error,
        sink: sink_counters,
        close_error,
        watermarks,
        rows,
    })
}

/// A positive duration and no stop file left from an earlier run.
fn validate_record_start(command: &RecordRunCommand) -> Result<(), LiveError> {
    if command.duration.0 <= 0 {
        return Err(policy_error("record --for must be positive"));
    }
    if command.stop_file.try_exists().map_err(sink_error)? {
        return Err(policy_error(format!(
            "stop file {} exists; remove it before starting",
            command.stop_file.display()
        )));
    }
    Ok(())
}

/// Stages the buffered windows and closes the Tape; a failed close keeps the counters before it.
fn close_sink(sink: StoreRollupSink, now: Ts) -> (SinkCounters, Option<String>) {
    let pre_close = sink.counters().clone();
    match sink.close(now) {
        Ok(counters) => (counters, None),
        Err(error) => (pre_close, Some(error.to_string())),
    }
}

/// Rows h (Tape root) and g (lake staging) in `roots` order, against the `before` listing.
async fn measure_rows(
    roots: &[PathBuf],
    before: &[BTreeMap<PathBuf, u64>],
) -> Result<Vec<RowBytes>, LiveError> {
    let after = read_sizes_blocking(roots.to_vec()).await?;
    Ok([TAPE_STORE_ROW, LAKE_STAGING_ROW]
        .into_iter()
        .zip(roots.iter().zip(before.iter().zip(after.iter())))
        .map(|(row, (root, (b, a)))| compute_row_bytes(row, root, b, a))
        .collect())
}

fn build_census_fn(policy: StoragePolicy, arch_path: PathBuf, repo_root: PathBuf) -> CensusFn {
    Arc::new(move |at| {
        read_watermark_sample(&policy, &arch_path, &repo_root, &SystemFreeSpaceProbe, at)
    })
}

/// The recorder loop against the stop conditions; the first to finish decides the reason.
async fn drive_recorder(
    sink: &mut StoreRollupSink,
    recorder: RecorderPolicy,
    conditions: &StopConditions,
    census: CensusFn,
    clock: &Arc<dyn WallClock>,
    history: &mut Vec<WatermarkSample>,
) -> (Result<RecorderRunEnd, LiveError>, StopReason) {
    let first = history
        .last()
        .map_or(Watermark::W0, |sample| sample.watermark);
    sink.set_watermark(first);
    let (watermark_tx, watermark_rx) = watch::channel(first);
    let (stop_tx, stop_rx) = watch::channel(false);
    let mut gated = WatermarkGatedSink {
        inner: sink,
        watermark: watermark_rx,
    };
    let run = execute_recorder(
        LivePolicy::initial(),
        recorder,
        &mut gated,
        Arc::clone(clock),
        stop_rx,
    );
    tokio::pin!(run);
    let supervisor = watch_stop_conditions(
        conditions,
        census,
        Arc::clone(clock),
        &watermark_tx,
        history,
    );
    tokio::pin!(supervisor);
    tokio::select! {
        result = &mut run => (result, StopReason::RecorderEnded),
        reason = &mut supervisor => {
            stop_tx.send_replace(true);
            (run.await, reason)
        }
    }
}
