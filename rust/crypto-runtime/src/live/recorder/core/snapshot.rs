//! Complete dequeue owner state. This DTO must share an authenticated artifact/cut with
//! the session and kernel. Exact restoration is separate from actual transport reconnection.
mod counters;
use super::*;
use crate::decision_tape::DecisionTapePosition;
use crate::live::books::LiveBooksSnapshot;
use crate::live::census::CapabilityCensusSnapshot;
use crate::live::normalize::IngestSequencerSnapshot;
use crate::live::recorder::context::ContextRollupsSnapshot;
use crate::live::recorder::samples::LastSampleBuilderSnapshot;
use crate::live::rollup::{
    BarDeduperSnapshot, MarkMinuteBuilderSnapshot, MarkRowSelectorSnapshot,
    TradeMinuteBuilderSnapshot,
};
pub use counters::RecorderCountersSnapshot;
use crypto_data::orderbook::BookPolicy;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

const LEGACY_SCHEMA: &str = "crypto.v3.RecorderCore.v2";
const SCHEMA: &str = "crypto.v3.RecorderCore.v3";

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecorderCoreSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub observed_through: Ts,
    pub policy: RecorderPolicy,
    pub last_decision_position: Option<DecisionTapePosition>,
    pub books: LiveBooksSnapshot,
    pub route_epochs: Vec<(WsRoute, u64)>,
    pub census: CapabilityCensusSnapshot,
    pub sequencer: IngestSequencerSnapshot,
    pub bars: BarDeduperSnapshot,
    pub samples: Vec<(Symbol, MarkSource, MarkMinuteBuilderSnapshot)>,
    pub selectors: Vec<(Symbol, MarkRowSelectorSnapshot)>,
    pub trades: Vec<(Symbol, TradeMinuteBuilderSnapshot)>,
    pub open_interest: Vec<(Symbol, LastSampleBuilderSnapshot<i64>)>,
    pub premium: Vec<(Symbol, LastSampleBuilderSnapshot<(MarkSample, MarkSource)>)>,
    pub depth_last: Vec<(Symbol, u64)>,
    pub dropped_ws: Vec<WsStreamKind>,
    pub context: ContextRollupsSnapshot,
    pub counters: RecorderCountersSnapshot,
    // Omitted for v2: original canonical bytes and snapshot hashes remain unchanged.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub worker_health: Option<WorkerHealthBook>,
}

fn refuse(detail: impl std::fmt::Display) -> LiveError {
    LiveError::frame(format!("recorder core snapshot: {detail}"))
}

fn add_usage(total: &mut SnapshotLimits, part: SnapshotLimits) -> Result<(), LiveError> {
    total.max_entries = total
        .max_entries
        .checked_add(part.max_entries)
        .ok_or_else(|| refuse("entry count overflow"))?;
    total.max_string_bytes = total
        .max_string_bytes
        .checked_add(part.max_string_bytes)
        .ok_or_else(|| refuse("string count overflow"))?;
    Ok(())
}

impl RecorderCoreSnapshot {
    pub fn budget_usage(&self) -> Result<SnapshotLimits, LiveError> {
        let mut sum = SnapshotLimits {
            max_entries: 1,
            max_string_bytes: self.schema.len(),
        };
        for n in [
            self.route_epochs.len(),
            self.samples.len(),
            self.selectors.len(),
            self.trades.len(),
            self.open_interest.len(),
            self.premium.len(),
            self.depth_last.len(),
            self.dropped_ws.len(),
        ] {
            add_usage(
                &mut sum,
                SnapshotLimits {
                    max_entries: n,
                    max_string_bytes: 0,
                },
            )?;
        }
        for part in [
            self.books.budget_usage()?,
            self.bars.budget_usage()?,
            self.context.budget_usage()?,
            self.counters.budget_usage()?,
            SnapshotLimits {
                max_entries: self.census.entries.len(),
                max_string_bytes: self.census.schema.len(),
            },
            SnapshotLimits {
                max_entries: 1,
                max_string_bytes: self.sequencer.schema.len(),
            },
        ] {
            add_usage(&mut sum, part)?;
        }
        if let Some(book) = &self.worker_health {
            add_usage(&mut sum, book.budget_usage()?)?;
        }
        for (_, _, s) in &self.samples {
            add_usage(
                &mut sum,
                SnapshotLimits {
                    max_entries: usize::from(s.open.is_some())
                        + usize::from(s.last_emitted.is_some())
                        + usize::from(s.interrupted_through.is_some()),
                    max_string_bytes: s.schema.len(),
                },
            )?;
        }
        for (_, s) in &self.selectors {
            add_usage(&mut sum, s.budget_usage()?)?;
        }
        for (_, s) in &self.trades {
            add_usage(&mut sum, s.budget_usage()?)?;
        }
        for (_, s) in &self.open_interest {
            add_usage(&mut sum, s.budget_usage()?)?;
        }
        for (_, s) in &self.premium {
            add_usage(&mut sum, s.budget_usage()?)?;
        }
        Ok(sum)
    }
}

impl RecorderCore {
    pub fn capture_snapshot_checked(
        &self,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<RecorderCoreSnapshot, LiveError> {
        self.last_decision_position_checked()?;
        let snapshot = RecorderCoreSnapshot {
            schema: if self.worker_health.is_some() {
                SCHEMA
            } else {
                LEGACY_SCHEMA
            }
            .into(),
            captured_at: at,
            observed_through: self.observed_through,
            policy: self.policy.clone(),
            last_decision_position: self.last_decision_position.clone(),
            books: self.books.capture_snapshot(),
            route_epochs: self.route_epochs.iter().map(|(&k, &v)| (k, v)).collect(),
            census: self.census.capture_snapshot()?,
            sequencer: self.sequencer.capture_snapshot(),
            bars: self.bars.capture_snapshot(),
            samples: self
                .samples
                .iter()
                .map(|(&(s, t), b)| (s, t, b.capture_snapshot()))
                .collect(),
            selectors: self
                .selectors
                .iter()
                .map(|(&s, b)| (s, b.capture_snapshot()))
                .collect(),
            trades: self
                .trades
                .iter()
                .map(|(&s, b)| (s, b.capture_snapshot()))
                .collect(),
            open_interest: self
                .open_interest
                .iter()
                .map(|(&s, b)| (s, b.capture_snapshot()))
                .collect(),
            premium: self
                .premium
                .iter()
                .map(|(&s, b)| (s, b.capture_snapshot()))
                .collect(),
            depth_last: self.depth_last.iter().map(|(&s, &id)| (s, id)).collect(),
            dropped_ws: self.dropped_ws.iter().copied().collect(),
            context: self.context.capture_snapshot(),
            counters: RecorderCountersSnapshot::capture(&self.counters),
            worker_health: self.worker_health.clone(),
        };
        Self::restore_snapshot_checked(
            snapshot.clone(),
            at,
            self.census.read_policy(),
            &self.policy,
            self.last_decision_position.as_ref(),
            self.sequencer.peek_next().checked_sub(1),
            limits,
        )?;
        Ok(snapshot)
    }

    /// `observed_max` comes from the independently authenticated input/WAL lineage, not from
    /// this decoded DTO. The enclosing reader must bound allocation before deserialization.
    pub fn restore_snapshot_checked(
        snapshot: RecorderCoreSnapshot,
        at: Ts,
        live: &LivePolicy,
        policy: &RecorderPolicy,
        expected_position: Option<&DecisionTapePosition>,
        observed_max: Option<u64>,
        limits: SnapshotLimits,
    ) -> Result<Self, LiveError> {
        let usage = snapshot.budget_usage()?;
        if !matches!(
            (snapshot.schema.as_str(), snapshot.worker_health.is_some()),
            (LEGACY_SCHEMA, false) | (SCHEMA, true)
        ) || snapshot.captured_at != at
            || snapshot.observed_through > at
            || expected_position.is_some_and(|p| p.decision_at > snapshot.observed_through)
            || &snapshot.policy != policy
            || policy.mark_official_window.0 < 0
            || policy.rollup_close_grace.0 < 0
            || snapshot.last_decision_position.as_ref() != expected_position
            || usage.max_entries > limits.max_entries
            || usage.max_string_bytes > limits.max_string_bytes
            || expected_position.is_some_and(|p| {
                p.decision_at > at
                    || p.prefix_first_seq != 1
                    || p.first_seq == 0
                    || p.last_seq < p.first_seq
            })
        {
            return Err(refuse("schema/policy/cut/budget differs"));
        }
        let sequencer =
            IngestSequencer::restore_snapshot_checked(snapshot.sequencer, observed_max, limits)?;
        let counters = snapshot.counters.restore(sequencer.peek_next())?;
        let state_at = snapshot.observed_through;
        if let Some(book) = &snapshot.worker_health {
            book.validate(state_at)?;
            book.validate_census_evidence(&snapshot.census)?;
            if book.rows.iter().any(|row| {
                row.termination_ingest_seq
                    .is_some_and(|sequence| sequence >= sequencer.peek_next())
            }) {
                return Err(refuse("worker fault is outside original input highwater"));
            }
        }
        let route_epochs = restore_map(snapshot.route_epochs, |_, v| Ok(*v))?;
        let public_epoch = route_epochs.get(&WsRoute::Public).copied().unwrap_or(0);
        if snapshot
            .books
            .slots
            .iter()
            .any(|s| s.book.epoch > public_epoch)
            || counters.positioning_unpaired != snapshot.context.positioning_unpaired
        {
            return Err(refuse("book route or context counter differs"));
        }
        let books = LiveBooks::restore_snapshot_checked(
            snapshot.books,
            state_at,
            BookPolicy::INITIAL,
            limits,
        )?;
        let census =
            CapabilityCensus::restore_snapshot_checked(snapshot.census, state_at, live, limits)?;
        let samples = restore_map(
            snapshot.samples.into_iter().map(|(s, t, b)| ((s, t), b)),
            |&(_, source), dto| {
                MarkMinuteBuilder::restore_snapshot_checked(dto.clone(), state_at, source)
            },
        )?;
        let selectors = restore_map(snapshot.selectors, |_, dto| {
            MarkRowSelector::restore_snapshot_checked(
                dto.clone(),
                state_at,
                policy.mark_official_window,
                limits,
            )
        })?;
        let trades = restore_map(snapshot.trades, |&s, dto| {
            TradeMinuteBuilder::restore_snapshot_checked(dto.clone(), state_at, s, limits)
        })?;
        let open_interest = restore_map(snapshot.open_interest, |_, dto| {
            LastSampleBuilder::restore_snapshot_checked(dto.clone(), state_at, limits, |row| {
                build_open_interest_row(row).map(|_| ())
            })
        })?;
        let premium = restore_map(snapshot.premium, |_, dto| {
            LastSampleBuilder::restore_snapshot_checked(dto.clone(), state_at, limits, |row| {
                if !matches!(row.sample.1, MarkSource::MarkWs | MarkSource::MarkSampled) {
                    return Err(refuse("premium sample source"));
                }
                build_premium_row(row).map(|_| ())
            })
        })?;
        let depth_last = restore_map(snapshot.depth_last, |_, id| {
            if *id == 0 {
                Err(refuse("depth cursor zero"))
            } else {
                Ok(*id)
            }
        })?;
        let dropped = restore_map(snapshot.dropped_ws.into_iter().map(|k| (k, ())), |_, _| {
            Ok(())
        })?;
        Ok(Self {
            observed_through: snapshot.observed_through,
            worker_health: snapshot.worker_health,
            books,
            route_epochs,
            decision_failure: None,
            last_decision_position: snapshot.last_decision_position,
            census,
            sequencer,
            policy: policy.clone(),
            bars: BarDeduper::restore_snapshot_checked(snapshot.bars, state_at, limits)?,
            samples,
            selectors,
            trades,
            open_interest,
            premium,
            depth_last,
            dropped_ws: dropped.into_keys().collect(),
            context: ContextRollups::restore_snapshot_checked(snapshot.context, state_at, limits)?,
            counters,
        })
    }
}

fn restore_map<K: Ord + Clone, V, T>(
    rows: impl IntoIterator<Item = (K, V)>,
    mut validate: impl FnMut(&K, &V) -> Result<T, LiveError>,
) -> Result<BTreeMap<K, T>, LiveError> {
    let mut previous = None;
    let mut result = BTreeMap::new();
    for (key, value) in rows {
        if previous.as_ref().is_some_and(|p| p >= &key) {
            return Err(refuse("duplicate or unordered map entry"));
        }
        let value = validate(&key, &value)?;
        previous = Some(key.clone());
        result.insert(key, value);
    }
    Ok(result)
}
