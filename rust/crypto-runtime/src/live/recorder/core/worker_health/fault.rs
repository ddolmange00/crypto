//! Original lease -> canonical fault Tape ACK -> the same bounded Core health owner.
use super::*;
use crate::decision_tape::{
    WORKER_FAULT_VERSION, WorkerFaultOwner, WorkerFaultRecord, encode_worker_fault,
};
use crypto_domain::ids::{Digest32, canonical_digest};

pub(in crate::live::recorder) struct PreparedWorkerFault {
    mutation: Option<FaultMutation>,
}

struct FaultMutation {
    book: WorkerHealthBook,
    trades: Option<BTreeMap<Symbol, TradeMinuteBuilder>>,
    sequencer: Option<IngestSequencer>,
    worker: TransportWorker,
    at: Ts,
}

impl TransportWorker {
    fn fault_owner(self) -> Result<WorkerFaultOwner, LiveError> {
        Ok(match self {
            Self::Ws(WsRoute::Public) => WorkerFaultOwner::WsPublic,
            Self::Ws(WsRoute::Market) => WorkerFaultOwner::WsMarket,
            Self::Rest(RestEndpoint::Klines1m) => WorkerFaultOwner::RestKlines1m,
            Self::Rest(RestEndpoint::PremiumIndex) => WorkerFaultOwner::RestPremiumIndex,
            Self::Rest(RestEndpoint::MarkPriceKlines1m) => WorkerFaultOwner::RestMarkPriceKlines1m,
            Self::Rest(RestEndpoint::AggTrades) => WorkerFaultOwner::RestAggTrades,
            Self::Rest(RestEndpoint::OpenInterest) => WorkerFaultOwner::RestOpenInterest,
            Self::Rest(RestEndpoint::OpenInterestHist5m) => {
                WorkerFaultOwner::RestOpenInterestHist5m
            }
            Self::Rest(RestEndpoint::GlobalLongShortAccountRatio5m) => {
                WorkerFaultOwner::RestGlobalLongShortAccountRatio5m
            }
            Self::Rest(RestEndpoint::TopLongShortPositionRatio5m) => {
                WorkerFaultOwner::RestTopLongShortPositionRatio5m
            }
            Self::Rest(RestEndpoint::FundingRate) => WorkerFaultOwner::RestFundingRate,
            Self::Depth => WorkerFaultOwner::Depth,
            Self::Hyperliquid => WorkerFaultOwner::Hyperliquid,
            Self::Rest(RestEndpoint::DepthSnapshot) => {
                return Err(LiveError::frame("demand snapshot is not a periodic worker"));
            }
        })
    }

    fn from_fault_owner(owner: WorkerFaultOwner) -> Self {
        match owner {
            WorkerFaultOwner::WsPublic => Self::Ws(WsRoute::Public),
            WorkerFaultOwner::WsMarket => Self::Ws(WsRoute::Market),
            WorkerFaultOwner::RestKlines1m => Self::Rest(RestEndpoint::Klines1m),
            WorkerFaultOwner::RestPremiumIndex => Self::Rest(RestEndpoint::PremiumIndex),
            WorkerFaultOwner::RestMarkPriceKlines1m => Self::Rest(RestEndpoint::MarkPriceKlines1m),
            WorkerFaultOwner::RestAggTrades => Self::Rest(RestEndpoint::AggTrades),
            WorkerFaultOwner::RestOpenInterest => Self::Rest(RestEndpoint::OpenInterest),
            WorkerFaultOwner::RestOpenInterestHist5m => {
                Self::Rest(RestEndpoint::OpenInterestHist5m)
            }
            WorkerFaultOwner::RestGlobalLongShortAccountRatio5m => {
                Self::Rest(RestEndpoint::GlobalLongShortAccountRatio5m)
            }
            WorkerFaultOwner::RestTopLongShortPositionRatio5m => {
                Self::Rest(RestEndpoint::TopLongShortPositionRatio5m)
            }
            WorkerFaultOwner::RestFundingRate => Self::Rest(RestEndpoint::FundingRate),
            WorkerFaultOwner::Depth => Self::Depth,
            WorkerFaultOwner::Hyperliquid => Self::Hyperliquid,
        }
    }
}

impl RecorderCore {
    fn worker_policy_digests(&self) -> Result<(Digest32, Digest32), LiveError> {
        // Reuse the original census policy digest; no second field list or policy owner.
        Ok((
            self.census.capture_snapshot()?.policy_digest,
            canonical_digest("crypto.v3.RecorderWorkerPolicy.v1", &self.policy)?,
        ))
    }

    /// Also check CP-covered original markers before skipping their mutation.
    pub(in crate::live::recorder) fn validate_recorded_worker_fault(
        &self,
        fault: &WorkerFaultRecord,
    ) -> Result<(), LiveError> {
        fault
            .validate()
            .map_err(|error| LiveError::frame(error.to_string()))?;
        let (census, recorder) = self.worker_policy_digests()?;
        if fault.census_policy_digest != census || fault.recorder_policy_digest != recorder {
            return Err(LiveError::frame("original worker fault policy differs"));
        }
        Ok(())
    }

    fn prepare_worker_mutation(
        &self,
        worker: TransportWorker,
        cause: WorkerTermination,
        at: Ts,
        sequence: u64,
    ) -> Result<FaultMutation, LiveError> {
        worker.fault_owner()?;
        let mut book = self
            .worker_health
            .clone()
            .unwrap_or_else(|| WorkerHealthBook::arm(None, at));
        let row = book.row_mut(worker)?;
        if at < row.reset_at || sequence == u64::MAX {
            return Err(LiveError::frame("worker fault precedes its original owner"));
        }
        row.state = WorkerHealthState::Terminated;
        row.fault_pending = true;
        row.reset_at = at;
        row.observed_at = at;
        row.terminated_at = Some(at);
        row.termination = Some(cause);
        row.termination_ingest_seq = Some(sequence);
        row.source = None;
        book.pending_degraded_at = Some(book.pending_degraded_at.map_or(at, |old| old.max(at)));
        book.validate(self.observed_through.max(at))?;
        let trades = if worker == TransportWorker::Rest(RestEndpoint::AggTrades) {
            let mut trades = self.trades.clone();
            for builder in trades.values_mut() {
                builder.await_catchup(at)?;
            }
            Some(trades)
        } else {
            None
        };
        Ok(FaultMutation {
            book,
            trades,
            sequencer: None,
            worker,
            at,
        })
    }

    pub(in crate::live::recorder::core) fn record_worker_termination(
        &mut self,
        worker: TransportWorker,
        cause: WorkerTermination,
        at: Ts,
        sink: &mut dyn RollupSink,
    ) -> Result<(), LiveError> {
        if self.worker_health.is_none() {
            return Err(LiveError::frame("worker supervision is unarmed"));
        }
        let mut prepared = self.prepare_worker_mutation(worker, cause, at, 0)?;
        let (census_policy_digest, recorder_policy_digest) = self.worker_policy_digests()?;
        let sequence = self.reserve_input_sequence(0, at, sink)?;
        prepared.book.row_mut(worker)?.termination_ingest_seq = Some(sequence);
        let record = encode_worker_fault(&WorkerFaultRecord {
            version: WORKER_FAULT_VERSION.into(),
            worker: worker.fault_owner()?,
            cause,
            observed_at: at,
            ingest_seq: sequence,
            census_policy_digest,
            recorder_policy_digest,
        })
        .map_err(|error| LiveError::frame(error.to_string()))?;
        // Unlike best-effort capture rollups, missing lifecycle evidence blocks this host.
        sink.write_ahead(&record)?;
        self.apply_recorded_worker_fault(PreparedWorkerFault {
            mutation: Some(prepared),
        });
        Ok(())
    }

    pub(in crate::live::recorder) fn prepare_recorded_worker_fault(
        &self,
        fault: &WorkerFaultRecord,
    ) -> Result<crate::live::recorder::core::PreparedWorkerFault, LiveError> {
        self.validate_recorded_worker_fault(fault)?;
        let worker = TransportWorker::from_fault_owner(fault.worker);
        if let Some(row) = self
            .worker_health
            .as_ref()
            .and_then(|book| book.rows.iter().find(|row| row.worker == worker))
            && let Some(previous) = row.termination_ingest_seq
            && fault.ingest_seq <= previous
        {
            if row.terminated_at.is_none_or(|at| fault.observed_at > at)
                || (fault.ingest_seq == previous
                    && (row.terminated_at != Some(fault.observed_at)
                        || row.termination != Some(fault.cause)))
            {
                return Err(LiveError::frame(
                    "repeated original worker fault identity differs",
                ));
            }
            return Ok(PreparedWorkerFault { mutation: None });
        }
        let mut prepared =
            self.prepare_worker_mutation(worker, fault.cause, fault.observed_at, fault.ingest_seq)?;
        let mut sequencer = self.sequencer.clone();
        if fault.ingest_seq < sequencer.peek_next()
            || sequencer.allocate_sequence(fault.ingest_seq)? != fault.ingest_seq
        {
            return Err(LiveError::frame(
                "original worker fault sequence precedes checked highwater",
            ));
        }
        prepared.sequencer = Some(sequencer);
        Ok(PreparedWorkerFault {
            mutation: Some(prepared),
        })
    }

    /// Every fallible policy/identity/clock/sequence check precedes mutation.
    pub(in crate::live::recorder) fn apply_recorded_worker_fault(
        &mut self,
        prepared: crate::live::recorder::core::PreparedWorkerFault,
    ) {
        let Some(state) = prepared.mutation else {
            return;
        };
        self.worker_health = Some(state.book);
        if let Some(trades) = state.trades {
            self.trades = trades;
        }
        if let Some(sequencer) = state.sequencer {
            self.sequencer = sequencer;
        }
        self.record_worker_gap(state.worker, state.at);
        match state.worker {
            TransportWorker::Ws(WsRoute::Public) => {
                let epoch = self
                    .ws_epoch(WsRoute::Public)
                    .unwrap_or(0)
                    .max(self.books.read_connection_floor());
                self.books.disconnect(epoch, state.at);
            }
            TransportWorker::Depth => self
                .books
                .invalidate_current(self.ws_epoch(WsRoute::Public).unwrap_or(0), state.at),
            _ => {}
        }
        self.record_observation_time(state.at);
    }
}
