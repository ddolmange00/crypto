//! Typed held staging rows. Authentication and fresh-writer adoption belong to the joint artifact.
use super::*;
use std::path::{Component, Path};

use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::CORE_SYMBOLS;
use crypto_domain::time::{EpochUnit, MARKET_DATA_EPOCH_WINDOW, parse_epoch};
use crypto_store::lake::{LakeStream, load_lake_schema};
use crypto_store::tape::TapePrefix;
use serde::{Deserialize, Serialize};

const SCHEMA: &str = "crypto.v3.StoreSink.v2";
mod reconciliation;
pub(in crate::live::recorder) use reconciliation::StoreReconciliationSnapshot;

#[cfg(test)]
mod tests;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StoreWindowSnapshot<R> {
    pub(crate) schema: String,
    pub(crate) venue: Venue,
    pub(crate) symbol: Symbol,
    pub(crate) window: StagingWindow,
    pub(crate) rows: Vec<R>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StoreSinkSnapshot {
    pub(crate) schema: String,
    pub(crate) captured_at: Ts,
    pub(crate) lake_root: PathBuf,
    pub(crate) tape_root: PathBuf,
    pub(crate) window: Dur,
    pub(crate) settle: Dur,
    pub(crate) producer: String,
    pub(crate) capture_id: String,
    pub(crate) tape_prefix: TapePrefix,
    pub(crate) next_tape_seq: u64,
    pub(crate) counters: SinkCounters,
    pub(crate) bars: Vec<StoreWindowSnapshot<BarRow>>,
    pub(crate) marks: Vec<StoreWindowSnapshot<MarkRow>>,
    pub(crate) trades: Vec<StoreWindowSnapshot<TradeRow>>,
    pub(crate) open_interest: Vec<StoreWindowSnapshot<OpenInterestRow>>,
    pub(crate) premium: Vec<StoreWindowSnapshot<PremiumRow>>,
    pub(crate) oi_hist: Vec<StoreWindowSnapshot<OpenInterestHistRow>>,
    pub(crate) positioning: Vec<StoreWindowSnapshot<PositioningRow>>,
    pub(crate) funding: Vec<StoreWindowSnapshot<FundingRow>>,
    pub(crate) hl_asset_ctx: Vec<StoreWindowSnapshot<HlAssetCtxRow>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(in crate::live::recorder) reconciliation: Option<StoreReconciliationSnapshot>,
}

/// Only the authenticated recorder artifact loader may mint this adoption handle.
#[derive(Clone)]
pub struct PreparedStoreBuffers {
    snapshot: StoreSinkSnapshot,
}

impl PreparedStoreBuffers {
    /// Only guarded cold/WAL recovery calls this after authenticating a complete original
    /// page and matching native cut. Keep exact selected rows as storage obligations: a cut
    /// proves original selection, not that the pre-crash buffer reached the lake.
    pub(in crate::live::recorder) fn prepare_recorded_marks(
        &self,
        rows: &[(Symbol, MarkRow)],
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<Self, LiveError> {
        let mut prepared = self.clone();
        let saved = &mut prepared.snapshot;
        for (symbol, row) in rows {
            let start = row.open_time_us.div_euclid(saved.window.0) * saved.window.0;
            let index = match saved
                .marks
                .binary_search_by_key(&(*symbol, start), |w| (w.symbol, w.window.t0_us))
            {
                Ok(index) => index,
                Err(index) => {
                    saved.marks.insert(
                        index,
                        StoreWindowSnapshot {
                            schema: MarkRow::STREAM.schema_id().into(),
                            venue: Venue::BinanceUm,
                            symbol: *symbol,
                            window: StagingWindow {
                                t0_us: start,
                                t1_us: start
                                    .checked_add(saved.window.0)
                                    .ok_or_else(|| sink_error("recorded mark window overflow"))?,
                            },
                            rows: Vec::new(),
                        },
                    );
                    index
                }
            };
            let held = &mut saved.marks[index].rows;
            match held.binary_search_by_key(&row.key(), LakeRow::key) {
                Ok(index) if held[index] == *row => {}
                Ok(_) => return Err(sink_error("recorded mark differs from checkpoint buffer")),
                Err(index) => held.insert(index, row.clone()),
            }
        }
        if let Some(recovery) = saved
            .reconciliation
            .as_mut()
            .and_then(|r| r.recovery.as_mut())
        {
            recovery.acknowledge_recorded_marks(rows);
        }
        validate_windows(&saved.marks, saved.window, at)?;
        validate_budget(saved.budget_usage()?, limits)?;
        Ok(prepared)
    }

    pub(in crate::live::recorder) fn take_reconciliation(
        &mut self,
    ) -> Option<StoreReconciliationSnapshot> {
        self.snapshot.reconciliation.take()
    }

    pub(in crate::live::recorder) fn has_reconciliation(&self) -> bool {
        self.snapshot.reconciliation.is_some()
    }

    pub(in crate::live::recorder) fn required_publication_start(&self) -> Option<Ts> {
        let s = &self.snapshot;
        let mut start = s.reconciliation.as_ref().map(|r| r.history.window().t0_us);
        macro_rules! include {
            ($field:ident) => {
                for held in &s.$field {
                    for row in &held.rows {
                        start =
                            Some(start.map_or(row.open_time_us, |old| old.min(row.open_time_us)));
                    }
                }
            };
        }
        include!(bars);
        include!(marks);
        include!(trades);
        include!(open_interest);
        include!(premium);
        include!(oi_hist);
        include!(positioning);
        include!(funding);
        include!(hl_asset_ctx);
        start.map(Ts)
    }

    pub(in crate::live::recorder) fn into_snapshot(self) -> StoreSinkSnapshot {
        self.snapshot
    }
}

impl StoreRollupSink {
    pub fn capture_snapshot_checked(
        &self,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<StoreSinkSnapshot, LiveError> {
        let lake_root = canonical_store_root(&self.config.lake_root)?;
        let tape_root = canonical_store_root(&self.config.tape_root)?;
        let mut usage = metadata_usage(
            &lake_root,
            &tape_root,
            &self.config.producer,
            &self.config.capture_id,
        )?;
        add_native_usage(&mut usage, &self.bars)?;
        add_native_usage(&mut usage, &self.marks)?;
        add_native_usage(&mut usage, &self.trades)?;
        add_native_usage(&mut usage, &self.open_interest)?;
        add_native_usage(&mut usage, &self.premium)?;
        add_native_usage(&mut usage, &self.oi_hist)?;
        add_native_usage(&mut usage, &self.positioning)?;
        add_native_usage(&mut usage, &self.funding)?;
        add_native_usage(&mut usage, &self.hl_asset_ctx)?;
        let reconciliation = self.capture_reconciliation(at, limits)?;
        if let Some(saved) = &reconciliation {
            let used = saved.budget_usage()?;
            add_entries(&mut usage, used.max_entries)?;
            add_strings(&mut usage, used.max_string_bytes)?;
        }
        validate_budget(usage, limits)?;
        let dto = StoreSinkSnapshot {
            schema: SCHEMA.into(),
            captured_at: at,
            lake_root,
            tape_root,
            window: self.config.window,
            settle: self.settle,
            producer: self.config.producer.clone(),
            capture_id: self.config.capture_id.clone(),
            tape_prefix: self.tape.prefix().map_err(sink_error)?,
            next_tape_seq: self.tape.next_seq(),
            counters: self.counters.clone(),
            bars: capture_windows(&self.bars, self.config.window)?,
            marks: capture_windows(&self.marks, self.config.window)?,
            trades: capture_windows(&self.trades, self.config.window)?,
            open_interest: capture_windows(&self.open_interest, self.config.window)?,
            premium: capture_windows(&self.premium, self.config.window)?,
            oi_hist: capture_windows(&self.oi_hist, self.config.window)?,
            positioning: capture_windows(&self.positioning, self.config.window)?,
            funding: capture_windows(&self.funding, self.config.window)?,
            hl_asset_ctx: capture_windows(&self.hl_asset_ctx, self.config.window)?,
            reconciliation,
        };
        dto.validate_state(at, limits)?;
        Ok(dto)
    }
}

impl StoreSinkSnapshot {
    pub fn budget_usage(&self) -> Result<SnapshotLimits, LiveError> {
        let mut usage = metadata_usage(
            &self.lake_root,
            &self.tape_root,
            &self.producer,
            &self.capture_id,
        )?;
        // The actual outer schema is counted, including a malformed longer declaration.
        usage.max_string_bytes -= SCHEMA.len();
        add_strings(&mut usage, self.schema.len())?;
        add_snapshot_usage(&mut usage, &self.bars)?;
        add_snapshot_usage(&mut usage, &self.marks)?;
        add_snapshot_usage(&mut usage, &self.trades)?;
        add_snapshot_usage(&mut usage, &self.open_interest)?;
        add_snapshot_usage(&mut usage, &self.premium)?;
        add_snapshot_usage(&mut usage, &self.oi_hist)?;
        add_snapshot_usage(&mut usage, &self.positioning)?;
        add_snapshot_usage(&mut usage, &self.funding)?;
        add_snapshot_usage(&mut usage, &self.hl_asset_ctx)?;
        if let Some(saved) = &self.reconciliation {
            let used = saved.budget_usage()?;
            add_entries(&mut usage, used.max_entries)?;
            add_strings(&mut usage, used.max_string_bytes)?;
        }
        Ok(usage)
    }

    pub(in crate::live::recorder) fn validate_checked(
        self,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<PreparedStoreBuffers, LiveError> {
        self.validate_state(at, limits)?;
        Ok(PreparedStoreBuffers { snapshot: self })
    }

    pub(in crate::live::recorder) fn validate_checked_with_cold_replica(
        self,
        at: Ts,
        limits: SnapshotLimits,
        replica: &crypto_store::retention::CheckedColdReplica,
    ) -> Result<PreparedStoreBuffers, LiveError> {
        self.validate_state_with_locations(at, limits, Some(replica))?;
        Ok(PreparedStoreBuffers { snapshot: self })
    }

    fn validate_state(&self, at: Ts, limits: SnapshotLimits) -> Result<(), LiveError> {
        self.validate_state_with_locations(at, limits, None)
    }

    fn validate_state_with_locations(
        &self,
        at: Ts,
        limits: SnapshotLimits,
        replica: Option<&crypto_store::retention::CheckedColdReplica>,
    ) -> Result<(), LiveError> {
        validate_budget(self.budget_usage()?, limits)?;
        let legacy = self.schema == "crypto.v3.StoreSink.v1" && self.reconciliation.is_none();
        if (self.schema != SCHEMA && !legacy)
            || self.captured_at != at
            || at.0 < 0
            || self.window.0 <= 0
            || self.settle.0 < 0
            || self.producer.trim().is_empty()
            || self.capture_id.trim().is_empty()
            || !self.validate_roots(replica)?
            || self.tape_prefix.first_seq == 0
            || self.next_tape_seq < self.tape_prefix.first_seq
            || self.counters.tape_records > self.next_tape_seq - self.tape_prefix.first_seq
        {
            return Err(sink_error("invalid store buffer checkpoint identity"));
        }
        if let Some(saved) = &self.reconciliation {
            saved.validate_checked(at, limits)?;
            if let Some(recovery) = &saved.recovery {
                recovery.validate_buffer_disjointness(self)?;
            }
            if saved.history.lake_root() != self.lake_root {
                return Err(sink_error(
                    "checkpoint publication history belongs to another lake",
                ));
            }
        }
        if self.next_tape_seq == self.tape_prefix.first_seq
            && self.tape_prefix
                != TapePrefix::new(self.tape_prefix.first_seq).map_err(sink_error)?
        {
            return Err(sink_error("invalid empty store Tape prefix"));
        }
        validate_windows(&self.bars, self.window, at)?;
        validate_windows(&self.marks, self.window, at)?;
        validate_windows(&self.trades, self.window, at)?;
        validate_windows(&self.open_interest, self.window, at)?;
        validate_windows(&self.premium, self.window, at)?;
        validate_windows(&self.oi_hist, self.window, at)?;
        validate_windows(&self.positioning, self.window, at)?;
        validate_windows(&self.funding, self.window, at)?;
        validate_windows(&self.hl_asset_ctx, self.window, at)
    }

    fn validate_roots(
        &self,
        replica: Option<&crypto_store::retention::CheckedColdReplica>,
    ) -> Result<bool, LiveError> {
        match replica {
            Some(replica) => {
                // The native DTO and its publication-history identity keep original roots.
                // Only the checked replica's physical directories are probed.
                replica.read_root(&self.lake_root).map_err(sink_error)?;
                replica.read_root(&self.tape_root).map_err(sink_error)?;
                Ok(true)
            }
            None => Ok(canonical_store_root(&self.lake_root)? == self.lake_root
                && canonical_store_root(&self.tape_root)? == self.tape_root),
        }
    }
}

fn validate_windows<R: LakeRow>(
    windows: &[StoreWindowSnapshot<R>],
    width: Dur,
    at: Ts,
) -> Result<(), LiveError> {
    if windows.is_empty() {
        return Ok(());
    }
    let schema = load_lake_schema(R::STREAM).map_err(sink_error)?;
    let venue = StoreRollupSink::venue_of::<R>();
    let mut previous_window = None;
    for held in windows {
        let start = held.window.t0_us;
        let key = (held.symbol, start);
        if held.schema != R::STREAM.schema_id()
            || held.venue != venue
            || !schema.empty_interval.contains_key(&venue)
            || !CORE_SYMBOLS.contains(&held.symbol)
            || start.rem_euclid(width.0) != 0
            || start.checked_add(width.0) != Some(held.window.t1_us)
            || held.rows.is_empty()
            || previous_window.is_some_and(|previous| previous >= key)
        {
            return Err(sink_error("invalid store buffer window"));
        }
        previous_window = Some(key);
        let mut previous_row = None;
        for row in &held.rows {
            let open = row.open_time_us();
            let received = row.available_at_us();
            // R12 snapshots and funding settlements are known on receipt, but the lake labels
            // them with a conservative minute-close availability (context::available). A held
            // row can therefore be known now and become usable at the next close. This is not
            // a future receipt: only these instantaneous streams, an already observed minute,
            // and exactly its close may be deferred. Closed OHLC/sample rows retain the strict
            // cutoff. Consumers still gate on available_at; restoring never makes a row usable.
            let deferred_context = matches!(
                R::STREAM,
                LakeStream::OpenInterestHist1m | LakeStream::Positioning1m | LakeStream::Funding1m
            ) && open <= at.0
                && open.checked_add(Dur::MINUTE.0) == Some(received);
            if row.revision() != 0
                || open.rem_euclid(Dur::MINUTE.0) != 0
                || open < start
                || open >= held.window.t1_us
                || open
                    .checked_add(Dur::MINUTE.0)
                    .is_none_or(|close| close > received)
                || received > at.0 && !deferred_context
                || previous_row.is_some_and(|previous| previous >= row.key())
            {
                return Err(sink_error(format!(
                    "invalid store buffer row time/key: stream={} symbol={} window=[{},{}) open={open}                      revision={} received={received} at={} previous={previous_row:?} key={:?}",
                    R::STREAM.name(),
                    held.symbol,
                    start,
                    held.window.t1_us,
                    row.revision(),
                    at.0,
                    row.key(),
                )));
            }
            parse_epoch(open, EpochUnit::Micros, MARKET_DATA_EPOCH_WINDOW)?;
            row.validate_values()
                .map_err(|(rule, detail)| sink_error(format!("{rule:?}: {detail}")))?;
            previous_row = Some(row.key());
        }
    }
    Ok(())
}

fn capture_windows<R: LakeRow>(
    windows: &Windows<R>,
    width: Dur,
) -> Result<Vec<StoreWindowSnapshot<R>>, LiveError> {
    windows
        .iter()
        .map(|(&(symbol, start), rows)| {
            Ok(StoreWindowSnapshot {
                schema: R::STREAM.schema_id().into(),
                venue: StoreRollupSink::venue_of::<R>(),
                symbol,
                window: StagingWindow {
                    t0_us: start,
                    t1_us: start
                        .checked_add(width.0)
                        .ok_or_else(|| sink_error("store window overflow"))?,
                },
                rows: rows.clone(),
            })
        })
        .collect()
}

fn metadata_usage(
    lake: &Path,
    tape: &Path,
    producer: &str,
    capture: &str,
) -> Result<SnapshotLimits, LiveError> {
    let mut usage = SnapshotLimits {
        max_entries: 0,
        max_string_bytes: SCHEMA.len(),
    };
    for bytes in [
        path_text(lake)?.len(),
        path_text(tape)?.len(),
        producer.len(),
        capture.len(),
    ] {
        add_strings(&mut usage, bytes)?;
    }
    Ok(usage)
}

fn add_native_usage<R: LakeRow>(
    usage: &mut SnapshotLimits,
    windows: &Windows<R>,
) -> Result<(), LiveError> {
    for rows in windows.values() {
        add_entries(
            usage,
            rows.len()
                .checked_add(1)
                .ok_or_else(|| sink_error("store budget overflow"))?,
        )?;
        add_strings(usage, R::STREAM.schema_id().len())?;
    }
    Ok(())
}

fn add_snapshot_usage<R>(
    usage: &mut SnapshotLimits,
    windows: &[StoreWindowSnapshot<R>],
) -> Result<(), LiveError> {
    for held in windows {
        add_entries(
            usage,
            held.rows
                .len()
                .checked_add(1)
                .ok_or_else(|| sink_error("store budget overflow"))?,
        )?;
        add_strings(usage, held.schema.len())?;
    }
    Ok(())
}

fn add_entries(usage: &mut SnapshotLimits, entries: usize) -> Result<(), LiveError> {
    usage.max_entries = usage
        .max_entries
        .checked_add(entries)
        .ok_or_else(|| sink_error("store budget overflow"))?;
    Ok(())
}

fn add_strings(usage: &mut SnapshotLimits, bytes: usize) -> Result<(), LiveError> {
    usage.max_string_bytes = usage
        .max_string_bytes
        .checked_add(bytes)
        .ok_or_else(|| sink_error("store budget overflow"))?;
    Ok(())
}

fn validate_budget(usage: SnapshotLimits, limits: SnapshotLimits) -> Result<(), LiveError> {
    if usage.max_entries > limits.max_entries || usage.max_string_bytes > limits.max_string_bytes {
        return Err(sink_error("store buffer checkpoint budget exceeded"));
    }
    Ok(())
}

fn path_text(path: &Path) -> Result<&str, LiveError> {
    path.to_str()
        .ok_or_else(|| sink_error("store checkpoint path is not UTF-8"))
}

/// Resolves existing ancestors without creating a previously unused lake directory.
pub(in crate::live::recorder) fn canonical_store_root(path: &Path) -> Result<PathBuf, LiveError> {
    if !path.is_absolute()
        || path
            .components()
            .any(|part| matches!(part, Component::ParentDir | Component::CurDir))
    {
        return Err(sink_error(
            "store checkpoint root must be absolute and normalized",
        ));
    }
    let mut ancestor = path.to_path_buf();
    let mut missing = Vec::new();
    loop {
        match std::fs::canonicalize(&ancestor) {
            Ok(mut canonical) => {
                if !canonical.is_dir() {
                    return Err(sink_error("store checkpoint ancestor is not a directory"));
                }
                for component in missing.into_iter().rev() {
                    canonical.push(component);
                }
                return Ok(canonical);
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                missing.push(
                    ancestor
                        .file_name()
                        .ok_or_else(|| {
                            sink_error("store checkpoint root has no existing ancestor")
                        })?
                        .to_os_string(),
                );
                if !ancestor.pop() {
                    return Err(sink_error("store checkpoint root has no existing ancestor"));
                }
            }
            Err(error) => return Err(sink_error(error)),
        }
    }
}
