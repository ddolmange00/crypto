//! Bounded receive-task health, derived from the original census and coherent book facts.
//! Spawning/restarting never proves delivered data. Native sequence/authority remain elsewhere.
use super::*;
use crate::live::census::CensusSourceSnapshot;
use crate::live::ingest::{TransportWorker, WorkerTermination};
use crypto_domain::capability::CapabilityState;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};
mod fault;
pub(in crate::live::recorder) use fault::PreparedWorkerFault;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum WorkerHealthState {
    AwaitingData,
    Recovering,
    Ready,
    Terminated,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WorkerSourceObservation {
    pub symbol: Symbol,
    pub source: CensusSourceSnapshot,
    pub received_at: Ts,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WorkerHealthRow {
    pub worker: TransportWorker,
    pub state: WorkerHealthState,
    /// An actual terminal task is unresolved. Unobserved optional sources alone never set it.
    pub fault_pending: bool,
    pub reset_at: Ts,
    pub observed_at: Ts,
    pub terminated_at: Option<Ts>,
    pub termination: Option<WorkerTermination>,
    pub termination_ingest_seq: Option<u64>,
    pub source: Option<WorkerSourceObservation>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WorkerHealthBook {
    pub armed_at: Ts,
    pub rows: Vec<WorkerHealthRow>,
    pub last_published: Option<CapabilityState>,
    pub pending_degraded_at: Option<Ts>,
}

impl WorkerHealthBook {
    pub fn budget_usage(&self) -> Result<SnapshotLimits, LiveError> {
        Ok(SnapshotLimits {
            max_entries: self
                .rows
                .len()
                .checked_add(self.rows.iter().filter(|r| r.source.is_some()).count())
                .ok_or_else(|| LiveError::frame("worker health entry count overflow"))?,
            max_string_bytes: 0,
        })
    }

    pub fn validate(&self, at: Ts) -> Result<(), LiveError> {
        let keys = TransportWorker::all();
        if self.armed_at.0 < 0
            || self.armed_at > at
            || self.rows.len() != keys.len()
            || self
                .last_published
                .is_some_and(|v| !matches!(v, CapabilityState::Ready | CapabilityState::Degraded))
            || self.pending_degraded_at.is_some_and(|v| {
                v.0 < 0 || v > at || !self.rows.iter().any(|row| row.terminated_at == Some(v))
            })
        {
            return Err(LiveError::frame(
                "worker health book shape or clock differs",
            ));
        }
        for (row, worker) in self.rows.iter().zip(keys) {
            if row.worker != worker
                || row.reset_at < self.armed_at
                || row.reset_at > row.observed_at
                || row.observed_at > at
                || row.terminated_at.is_some() != row.termination.is_some()
                || row.termination_ingest_seq.is_some() != row.termination.is_some()
                || row.termination_ingest_seq == Some(u64::MAX)
                || row
                    .terminated_at
                    .is_some_and(|v| v > row.reset_at || v.0 < 0)
                || row.source.as_ref().is_some_and(|v| {
                    v.received_at <= row.reset_at
                        || v.received_at > row.observed_at
                        || !source_matches(worker, v.source.restore())
                })
                || matches!(
                    row.state,
                    WorkerHealthState::AwaitingData | WorkerHealthState::Terminated
                ) != row.source.is_none()
                || (row.state == WorkerHealthState::Terminated
                    && (!row.fault_pending || row.termination.is_none()))
                || (row.fault_pending
                    && (row.termination.is_none() || row.state == WorkerHealthState::Ready))
            {
                return Err(LiveError::frame(
                    "worker health row owner or evidence differs",
                ));
            }
        }
        Ok(())
    }

    fn arm(previous: Option<&Self>, at: Ts) -> Self {
        let rows = TransportWorker::all()
            .into_iter()
            .map(|worker| {
                let old = previous.and_then(|book| book.rows.iter().find(|r| r.worker == worker));
                WorkerHealthRow {
                    worker,
                    state: WorkerHealthState::AwaitingData,
                    fault_pending: old.is_some_and(|row| row.fault_pending),
                    reset_at: at,
                    observed_at: at,
                    terminated_at: old.and_then(|r| r.terminated_at),
                    termination: old.and_then(|r| r.termination),
                    termination_ingest_seq: old.and_then(|r| r.termination_ingest_seq),
                    source: None,
                }
            })
            .collect();
        Self {
            armed_at: at,
            rows,
            last_published: previous.and_then(|v| v.last_published),
            pending_degraded_at: previous.and_then(|book| book.pending_degraded_at),
        }
    }

    pub(super) fn validate_census_evidence(
        &self,
        census: &crate::live::census::CapabilityCensusSnapshot,
    ) -> Result<(), LiveError> {
        for row in &self.rows {
            let Some(source) = &row.source else {
                continue;
            };
            if row.worker == TransportWorker::Depth {
                continue;
            }
            if !census.entries.iter().any(|entry| {
                entry.symbol == source.symbol
                    && entry.source == source.source
                    && entry
                        .last_frame_at
                        .is_some_and(|at| at >= source.received_at)
            }) {
                return Err(LiveError::frame(
                    "worker source is not owned by restored census",
                ));
            }
        }
        Ok(())
    }

    fn row_mut(&mut self, worker: TransportWorker) -> Result<&mut WorkerHealthRow, LiveError> {
        self.rows
            .iter_mut()
            .find(|r| r.worker == worker)
            .ok_or_else(|| LiveError::frame("unknown transport worker owner"))
    }

    fn record_source(
        &mut self,
        worker: TransportWorker,
        key: CensusKey,
        at: Ts,
    ) -> Result<(), LiveError> {
        let row = self.row_mut(worker)?;
        if !source_matches(worker, key.source) {
            return Err(LiveError::frame("worker source owner differs"));
        }
        // A queued pre-failure receipt remains original data, but cannot recover this worker.
        if at <= row.reset_at {
            return Ok(());
        }
        row.observed_at = row.observed_at.max(at);
        row.source = Some(WorkerSourceObservation {
            symbol: key.symbol,
            source: CensusSourceSnapshot::capture(key.source),
            received_at: at,
        });
        if row.state != WorkerHealthState::Ready {
            row.state = WorkerHealthState::Recovering;
        }
        Ok(())
    }

    pub(in crate::live::recorder) fn refresh(
        &mut self,
        census: &CapabilityCensus,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.validate(at)?;
        for row in &mut self.rows {
            let Some(source) = &row.source else {
                continue;
            };
            if row.worker == TransportWorker::Depth || row.state == WorkerHealthState::Ready {
                continue;
            }
            let ready = match row.worker {
                TransportWorker::Rest(endpoint) => CORE_SYMBOLS.into_iter().all(|symbol| {
                    census.state(CensusKey {
                        symbol,
                        source: CensusSource::Rest(endpoint),
                    }) == CapabilityState::Ready
                }),
                _ => {
                    census.state(CensusKey {
                        symbol: source.symbol,
                        source: source.source.restore(),
                    }) == CapabilityState::Ready
                }
            };
            if ready {
                row.state = WorkerHealthState::Ready;
                row.fault_pending = false;
                row.observed_at = at;
            }
        }
        Ok(())
    }

    pub fn is_ready(&self) -> bool {
        self.rows.len() == TransportWorker::COUNT
            && self
                .rows
                .iter()
                .all(|r| r.state == WorkerHealthState::Ready)
    }

    pub(crate) fn read_cut_state(
        &self,
        at: Ts,
    ) -> Result<Option<(CapabilityState, Ts)>, LiveError> {
        self.validate(at)?;
        if let Some(failed_at) = self.pending_degraded_at {
            return Ok(Some((CapabilityState::Degraded, failed_at)));
        }
        if self.rows.iter().any(|row| row.fault_pending) {
            return Ok(Some((CapabilityState::Degraded, at)));
        }
        // Optional-source silence is not a new process-wide mandatory data requirement.
        // Publish Ready only to close an actual earlier fault; preserve original Ready elision.
        Ok((self.last_published == Some(CapabilityState::Degraded))
            .then_some((CapabilityState::Ready, at)))
    }

    pub(crate) fn commit_cut(&mut self, state: CapabilityState) {
        self.last_published = Some(state);
        self.pending_degraded_at = None;
    }

    pub(crate) fn record_coherent_depth(
        &mut self,
        symbol: Symbol,
        received_at: Ts,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.record_source(
            TransportWorker::Depth,
            CensusKey {
                symbol,
                source: CensusSource::Rest(RestEndpoint::DepthSnapshot),
            },
            received_at,
        )?;
        let row = self.row_mut(TransportWorker::Depth)?;
        if row
            .source
            .as_ref()
            .is_some_and(|s| s.received_at == received_at)
        {
            // Called only for the original checked coherent BookFact, after the census hold.
            row.state = WorkerHealthState::Ready;
            row.fault_pending = false;
            row.observed_at = at;
        }
        Ok(())
    }
}

fn source_matches(worker: TransportWorker, source: CensusSource) -> bool {
    match (worker, source) {
        (TransportWorker::Ws(route), CensusSource::Ws(kind)) => kind.route() == route,
        (TransportWorker::Rest(endpoint), CensusSource::Rest(found)) => endpoint == found,
        (TransportWorker::Hyperliquid, CensusSource::Hyperliquid(_)) => true,
        (TransportWorker::Depth, CensusSource::Rest(RestEndpoint::DepthSnapshot)) => true,
        _ => false,
    }
}

fn worker_sources(worker: TransportWorker) -> Vec<CensusSource> {
    match worker {
        TransportWorker::Ws(route) => WsStreamKind::ALL
            .into_iter()
            .filter(|k| k.route() == route)
            .map(CensusSource::Ws)
            .collect(),
        TransportWorker::Rest(endpoint) => vec![CensusSource::Rest(endpoint)],
        TransportWorker::Hyperliquid => HlInfoType::ALL
            .into_iter()
            .map(CensusSource::Hyperliquid)
            .collect(),
        // The checked depth owner shares the original WS depth recovery census.
        TransportWorker::Depth => vec![CensusSource::Ws(WsStreamKind::Depth100ms)],
    }
}

impl RecorderCore {
    pub fn read_worker_health(&self) -> Option<&WorkerHealthBook> {
        self.worker_health.as_ref()
    }

    pub fn arm_worker_supervision(&mut self, at: Ts) -> Result<(), LiveError> {
        self.last_decision_position_checked()?;
        if at < self.observed_through {
            return Err(LiveError::frame("worker arm precedes observed owner"));
        }
        let book = WorkerHealthBook::arm(self.worker_health.as_ref(), at);
        book.validate(at)?;
        let pending: Vec<_> = book
            .rows
            .iter()
            .filter(|row| row.fault_pending)
            .map(|row| row.worker)
            .collect();
        self.worker_health = Some(book);
        for worker in pending {
            self.record_worker_gap(worker, at);
        }
        // Slow recovery/checkpoint preparation precedes worker admission. Its elapsed time
        // cannot count as silence of a connection that has not been attempted yet.
        self.restart_ws_watches(at);
        self.record_observation_time(at);
        Ok(())
    }

    fn record_worker_gap(&mut self, worker: TransportWorker, at: Ts) {
        let mut transitions = Vec::new();
        for source in worker_sources(worker) {
            for symbol in CORE_SYMBOLS {
                transitions.extend(self.census.record_gap(CensusKey { symbol, source }, at));
            }
        }
        self.note(&transitions);
    }

    pub(super) fn record_worker_source(
        &mut self,
        worker: TransportWorker,
        key: CensusKey,
        at: Ts,
    ) -> Result<(), LiveError> {
        let reset = self.worker_health.as_ref().and_then(|book| {
            book.rows
                .iter()
                .find(|row| row.worker == worker)
                .map(|row| row.reset_at)
        });
        if let Some(reset) = reset
            && at <= reset
        {
            // Keep the actual input/receipt/counter. Its old census delivery cannot start
            // recovery before the already observed lifecycle fault/production arm.
            let transitions = self.census.record_gap(key, reset);
            self.note(&transitions);
            return Ok(());
        }
        if let Some(book) = &mut self.worker_health {
            book.record_source(worker, key, at)?;
        }
        Ok(())
    }

    pub(super) fn refresh_worker_health(&mut self, at: Ts) -> Result<(), LiveError> {
        if let Some(book) = &mut self.worker_health {
            book.refresh(&self.census, at)?;
        }
        Ok(())
    }
}
