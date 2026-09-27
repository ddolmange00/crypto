//! The recorder's dequeue-side state: census, `ingest_seq`, rollups. Synchronous and
//! deterministic for a given input sequence (instants come from the inputs, never a clock), so
//! the whole capture path is testable without a network.
//!
//! Per input: WS frames are decoded here and counted by the census per frame; a REST poll counts
//! once per successful poll (a poll that returns no new row still proves the source works). Every
//! decoded frame then gets its `ingest_seq` and census quality ([`IngestSequencer::assign`]) and
//! feeds the rollups of its source:
//! - REST klines → R1 bar rows; REST aggTrades → R9 trade minutes; WS markPrice (S1) and REST
//!   premiumIndex (S2) samples → sampled R3 rows; REST markPriceKlines (S3) → official R3 rows.
//! - WS kline / aggTrade frames count for the census only (REST is the R1 · R9 source); bookTicker
//!   and depth are never persisted (§3-4 N7) — depth only checks `pu` continuity (a break = GAPPED);
//!   REST openInterest → R5 minute samples; every mark sample (S1 · S2) also → R6 premium minute
//!   samples ([`super::samples`]).
//! - `/futures/data` 5m snapshots, settled fundingRate and Hyperliquid asset contexts → the context
//!   rows `open_interest_hist_1m` · `positioning_1m` · `funding_1m` · `hl_asset_ctx_1m`
//!   ([`super::context`], PLAN I38-b) through [`RollupSink::record_context`]. They are not written
//!   ahead to the Tape: the kernel reads context from the lake (`replay::context`).
//!
//! Write-ahead (§5-5): a frame the kernel would consume ([`super::tape::build_tape_record`]) goes to
//! [`RollupSink::write_ahead`] after sequencing and before its rollups. A write-ahead error is
//! counted (`tape_failures`, the runtime's `CapabilityDegraded(TAPE)`) and the frame still applies:
//! the recorder decides nothing, and dropping the frame would only lose its rollup as well.
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::num::{Px, Ts};
use crypto_domain::shadow::MarkSource;
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};
use crypto_store::lake::{BarRow, MarkRow, OpenInterestRow, PremiumRow};
use crypto_store::tape::TapeRecord;

use crate::live::census::{CapabilityCensus, CensusKey, CensusSource, CensusTransition};
use crate::live::endpoint::{PublicWsSubscription, RestEndpoint, WsStreamKind};
use crate::live::error::LiveError;
use crate::live::ingest::IngestInput;
use crate::live::normalize::ws::decode_ws_text;
use crate::live::normalize::{
    AggTrade, DecodedFrame, IngestSequencer, MarkSample, MarketPayload, SequencedFrame,
};
use crate::live::policy::LivePolicy;
use crate::live::rollup::{
    BarDeduper, MarkMinuteBuilder, MarkRowSelector, TradeMinute, TradeMinuteBuilder,
};
use crate::live::sources::plan_ws_subscription;

use super::RecorderPolicy;
use super::context::{ContextRollups, ContextRow};
use super::samples::{LastSampleBuilder, build_open_interest_row, build_premium_row};
use super::tape::build_tape_record;
use crate::live::hyperliquid::HlInfoType;

/// Where the recorder's durable output goes: the Tape write-ahead and the rollup rows. The store
/// sink is [`super::sink::StoreRollupSink`]; tests use an in-memory sink.
pub trait RollupSink {
    /// Durable write-ahead of one consumed frame, before its rollups apply (§5-5).
    fn write_ahead(&mut self, record: &TapeRecord) -> Result<(), LiveError>;
    fn record_bar(&mut self, symbol: Symbol, row: BarRow) -> Result<(), LiveError>;
    fn record_mark(&mut self, symbol: Symbol, row: MarkRow) -> Result<(), LiveError>;
    fn record_trade_minute(&mut self, symbol: Symbol, minute: TradeMinute)
    -> Result<(), LiveError>;
    fn record_open_interest(
        &mut self,
        symbol: Symbol,
        row: OpenInterestRow,
    ) -> Result<(), LiveError>;
    fn record_premium(&mut self, symbol: Symbol, row: PremiumRow) -> Result<(), LiveError>;
    /// One context row (`super::context`, PLAN I38-b).
    fn record_context(&mut self, row: ContextRow) -> Result<(), LiveError>;
    /// Time-driven work of the sink at `now` (e.g. staging the rows of a completed window).
    fn release_due(&mut self, now: Ts) -> Result<(), LiveError>;
}

/// Counts for the 24 h report.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct RecorderCounters {
    pub frames: BTreeMap<CensusSource, u64>,
    pub decode_errors: u64,
    pub rest_failures: BTreeMap<RestEndpoint, u64>,
    pub ws_connects: u64,
    pub ws_ends: u64,
    pub ws_connect_failures: u64,
    pub bars: u64,
    pub marks: u64,
    pub trade_minutes: u64,
    pub open_interest_rows: u64,
    pub premium_rows: u64,
    pub tape_records: u64,
    pub tape_failures: u64,
    pub trade_gaps: u64,
    pub depth_gaps: u64,
    pub durable_transitions: u64,
    /// Context rows per lake stream (PLAN I38-b).
    pub context_rows: BTreeMap<&'static str, u64>,
    pub hl_failures: u64,
    /// Ratio halves dropped without a partner (`super::context`).
    pub positioning_unpaired: u64,
}

/// One evaluation tick's result.
#[derive(Debug, Clone)]
pub struct RecorderTick {
    pub transitions: Vec<CensusTransition>,
    /// Next WS subscription (`None` = every kind dropped).
    pub subscription: Option<PublicWsSubscription>,
}

/// Dequeue-side recorder state.
#[derive(Debug, Clone)]
pub struct RecorderCore {
    census: CapabilityCensus,
    sequencer: IngestSequencer,
    policy: RecorderPolicy,
    bars: BarDeduper,
    samples: BTreeMap<(Symbol, MarkSource), MarkMinuteBuilder>,
    selectors: BTreeMap<Symbol, MarkRowSelector>,
    trades: BTreeMap<Symbol, TradeMinuteBuilder>,
    open_interest: BTreeMap<Symbol, LastSampleBuilder<i64>>,
    premium: BTreeMap<Symbol, LastSampleBuilder<(MarkSample, MarkSource)>>,
    depth_last: BTreeMap<Symbol, u64>,
    dropped_ws: BTreeSet<WsStreamKind>,
    context: ContextRollups,
    counters: RecorderCounters,
}

impl RecorderCore {
    /// Starts every REST poller's census watch at `started_at`.
    pub fn new(live: LivePolicy, policy: RecorderPolicy, started_at: Ts) -> RecorderCore {
        let mut census = CapabilityCensus::new(live);
        for symbol in CORE_SYMBOLS {
            for endpoint in RestEndpoint::ALL {
                let source = CensusSource::Rest(endpoint);
                census.record_watch_started(CensusKey { symbol, source }, started_at);
            }
            for kind in HlInfoType::ALL {
                let source = CensusSource::Hyperliquid(kind);
                census.record_watch_started(CensusKey { symbol, source }, started_at);
            }
        }
        RecorderCore {
            census,
            sequencer: IngestSequencer::new(),
            policy,
            bars: BarDeduper::default(),
            samples: BTreeMap::new(),
            selectors: BTreeMap::new(),
            trades: BTreeMap::new(),
            open_interest: BTreeMap::new(),
            premium: BTreeMap::new(),
            depth_last: BTreeMap::new(),
            dropped_ws: BTreeSet::new(),
            context: ContextRollups::default(),
            counters: RecorderCounters::default(),
        }
    }

    pub fn census(&self) -> &CapabilityCensus {
        &self.census
    }

    pub fn counters(&self) -> &RecorderCounters {
        &self.counters
    }

    pub fn dropped_ws_kinds(&self) -> &BTreeSet<WsStreamKind> {
        &self.dropped_ws
    }

    fn note(&mut self, transitions: &[CensusTransition]) {
        let durable = transitions.iter().filter(|t| t.is_durable()).count();
        self.counters.durable_transitions += u64::try_from(durable).unwrap_or(u64::MAX);
    }

    /// Applies one input from the receive tasks.
    pub fn apply_input(
        &mut self,
        input: IngestInput,
        sink: &mut dyn RollupSink,
    ) -> Result<Vec<CensusTransition>, LiveError> {
        let mut transitions = Vec::new();
        match input {
            IngestInput::WsConnected { pairs, at } => {
                self.counters.ws_connects += 1;
                self.depth_last.clear();
                for (symbol, kind) in pairs {
                    let source = CensusSource::Ws(kind);
                    self.census
                        .record_watch_started(CensusKey { symbol, source }, at);
                }
            }
            IngestInput::WsFrame(delivery) => {
                match decode_ws_text(&delivery.text, delivery.received_at) {
                    Ok(frame) => {
                        transitions = self
                            .census
                            .record_frame(frame.census_key(), frame.received_at);
                        transitions.extend(self.apply_frame(frame, sink)?);
                    }
                    Err(_) => self.counters.decode_errors += 1,
                }
            }
            IngestInput::WsEnded { .. } => self.counters.ws_ends += 1,
            IngestInput::WsConnectFailed { .. } => self.counters.ws_connect_failures += 1,
            IngestInput::RestPolled {
                endpoint,
                symbol,
                frames,
                at,
            } => {
                let source = CensusSource::Rest(endpoint);
                transitions = self.census.record_frame(CensusKey { symbol, source }, at);
                for frame in frames {
                    transitions.extend(self.apply_frame(frame, sink)?);
                }
            }
            IngestInput::RestFailed { endpoint, .. } => {
                *self.counters.rest_failures.entry(endpoint).or_default() += 1;
            }
            IngestInput::HlPolled { kind, frames, at } => {
                let source = CensusSource::Hyperliquid(kind);
                for frame in frames {
                    let key = CensusKey {
                        symbol: frame.symbol,
                        source,
                    };
                    transitions.extend(self.census.record_frame(key, at));
                    transitions.extend(self.apply_frame(frame, sink)?);
                }
            }
            IngestInput::HlFailed { .. } => self.counters.hl_failures += 1,
        }
        self.note(&transitions);
        Ok(transitions)
    }

    fn apply_frame(
        &mut self,
        frame: DecodedFrame,
        sink: &mut dyn RollupSink,
    ) -> Result<Vec<CensusTransition>, LiveError> {
        let quality = self.census.state(frame.census_key());
        let sequenced = self.sequencer.assign(frame, quality);
        *self.counters.frames.entry(sequenced.source).or_default() += 1;
        if let Some(record) = build_tape_record(&sequenced) {
            match sink.write_ahead(&record) {
                Ok(()) => self.counters.tape_records += 1,
                Err(_) => self.counters.tape_failures += 1,
            }
        }
        self.apply_rollups(&sequenced, sink)
    }

    fn apply_rollups(
        &mut self,
        frame: &SequencedFrame,
        sink: &mut dyn RollupSink,
    ) -> Result<Vec<CensusTransition>, LiveError> {
        let envelope = &frame.event.envelope;
        let Some(symbol) = envelope.symbol else {
            return Ok(Vec::new());
        };
        let received_at = envelope.received_at;
        let key = CensusKey {
            symbol,
            source: frame.source,
        };
        match (&frame.payload, frame.source) {
            (MarketPayload::Kline(bar), CensusSource::Rest(RestEndpoint::Klines1m)) => {
                if let Some(row) = self.bars.build_bar_row(symbol, bar, received_at)? {
                    self.counters.bars += 1;
                    sink.record_bar(symbol, row)?;
                }
            }
            (MarketPayload::MarkSample(sample), source) => {
                let event_time = envelope.source_event_time.unwrap_or(received_at);
                self.apply_mark_sample(symbol, source, event_time, sample.mark, received_at)?;
                self.apply_premium_sample(symbol, source, event_time, sample, received_at, sink)?;
            }
            (MarketPayload::OpenInterest { open_interest }, _) => {
                let event_time = envelope.source_event_time.unwrap_or(received_at);
                let builder = self.open_interest.entry(symbol).or_default();
                if let Some(closed) =
                    builder.record_sample(event_time, open_interest.0, received_at)?
                {
                    self.counters.open_interest_rows += 1;
                    sink.record_open_interest(symbol, build_open_interest_row(&closed)?)?;
                }
            }
            (MarketPayload::MarkKline(bar), _) => {
                for row in self.selector(symbol).record_official(bar, received_at)? {
                    self.counters.marks += 1;
                    sink.record_mark(symbol, row)?;
                }
            }
            (MarketPayload::AggTrade(trade), CensusSource::Rest(_)) => {
                return self.apply_agg_trade(key, trade, received_at, sink);
            }
            (
                MarketPayload::OpenInterestHist { .. }
                | MarketPayload::LongShortRatio { .. }
                | MarketPayload::FundingSettlement { .. }
                | MarketPayload::HlAssetCtx(_),
                source,
            ) => {
                let rows = self
                    .context
                    .apply(symbol, source, &frame.payload, received_at)?;
                self.record_context_rows(rows, sink)?;
            }
            (MarketPayload::DepthDiff(diff), _) => {
                let previous = self.depth_last.insert(symbol, diff.final_update_id);
                if previous.is_some_and(|last| last != diff.prev_final_update_id) {
                    self.counters.depth_gaps += 1;
                    return Ok(self.census.record_gap(key, received_at));
                }
            }
            _ => {}
        }
        Ok(Vec::new())
    }

    /// S1 (WS) and S2 (REST) samples fold into their own minute builder; closed minutes wait in
    /// the selector for an official S3 row.
    fn apply_mark_sample(
        &mut self,
        symbol: Symbol,
        source: CensusSource,
        event_time: Ts,
        mark: Px,
        received_at: Ts,
    ) -> Result<(), LiveError> {
        let tag = match source {
            CensusSource::Ws(_) => MarkSource::MarkWs,
            // Hyperliquid carries no mark sample (R13 asset contexts only).
            CensusSource::Rest(_) | CensusSource::Hyperliquid(_) => MarkSource::MarkSampled,
        };
        let builder = self
            .samples
            .entry((symbol, tag))
            .or_insert_with(|| MarkMinuteBuilder::new(tag));
        if let Some(row) = builder.record_sample(event_time, mark, received_at)? {
            self.selector(symbol).record_sampled(row);
        }
        Ok(())
    }

    /// Every mark sample is also an R6 premium sample (mark · index · funding), tagged with its
    /// source (S1 `MARK_WS`, S2 `MARK_SAMPLED`).
    fn apply_premium_sample(
        &mut self,
        symbol: Symbol,
        source: CensusSource,
        event_time: Ts,
        sample: &MarkSample,
        received_at: Ts,
        sink: &mut dyn RollupSink,
    ) -> Result<(), LiveError> {
        let tag = match source {
            CensusSource::Ws(_) => MarkSource::MarkWs,
            // Hyperliquid carries no mark sample (R13 asset contexts only).
            CensusSource::Rest(_) | CensusSource::Hyperliquid(_) => MarkSource::MarkSampled,
        };
        let builder = self.premium.entry(symbol).or_default();
        if let Some(closed) =
            builder.record_sample(event_time, (sample.clone(), tag), received_at)?
        {
            self.counters.premium_rows += 1;
            sink.record_premium(symbol, build_premium_row(&closed)?)?;
        }
        Ok(())
    }

    /// An aggTrade id hole resets the minute builder and marks the census GAPPED.
    fn apply_agg_trade(
        &mut self,
        key: CensusKey,
        trade: &AggTrade,
        received_at: Ts,
        sink: &mut dyn RollupSink,
    ) -> Result<Vec<CensusTransition>, LiveError> {
        let symbol = key.symbol;
        let builder = self
            .trades
            .entry(symbol)
            .or_insert_with(|| TradeMinuteBuilder::new(symbol));
        match builder.record_trade(trade, received_at) {
            Ok(Some(minute)) => {
                self.counters.trade_minutes += 1;
                sink.record_trade_minute(symbol, minute)?;
                Ok(Vec::new())
            }
            Ok(None) => Ok(Vec::new()),
            Err(LiveError::TradeIdGap { .. }) => {
                builder.reset_after_gap();
                self.counters.trade_gaps += 1;
                Ok(self.census.record_gap(key, received_at))
            }
            Err(error) => Err(error),
        }
    }

    fn record_context_rows(
        &mut self,
        rows: Vec<ContextRow>,
        sink: &mut dyn RollupSink,
    ) -> Result<(), LiveError> {
        for row in rows {
            *self.counters.context_rows.entry(row.label()).or_default() += 1;
            sink.record_context(row)?;
        }
        self.counters.positioning_unpaired = self.context.positioning_unpaired;
        Ok(())
    }

    fn selector(&mut self, symbol: Symbol) -> &mut MarkRowSelector {
        let window = self.policy.mark_official_window;
        self.selectors
            .entry(symbol)
            .or_insert_with(|| MarkRowSelector::new(window))
    }

    /// Time-driven work at `now`: census evaluation, rollup releases, next WS subscription.
    pub fn evaluate(
        &mut self,
        now: Ts,
        sink: &mut dyn RollupSink,
    ) -> Result<RecorderTick, LiveError> {
        let transitions = self.census.evaluate(now);
        self.note(&transitions);
        let grace = self.policy.rollup_close_grace;
        let mut sampled = Vec::new();
        for ((symbol, _), builder) in &mut self.samples {
            if let Some(row) = builder.close_due(now, grace)? {
                sampled.push((*symbol, row));
            }
        }
        for (symbol, row) in sampled {
            self.selector(symbol).record_sampled(row);
        }
        for (symbol, selector) in &mut self.selectors {
            for row in selector.release_due(now)? {
                self.counters.marks += 1;
                sink.record_mark(*symbol, row)?;
            }
        }
        for (symbol, builder) in &mut self.trades {
            if let Some(minute) = builder.close_due(now, grace)? {
                self.counters.trade_minutes += 1;
                sink.record_trade_minute(*symbol, minute)?;
            }
        }
        for (symbol, builder) in &mut self.open_interest {
            if let Some(closed) = builder.close_due(now, grace)? {
                self.counters.open_interest_rows += 1;
                sink.record_open_interest(*symbol, build_open_interest_row(&closed)?)?;
            }
        }
        for (symbol, builder) in &mut self.premium {
            if let Some(closed) = builder.close_due(now, grace)? {
                self.counters.premium_rows += 1;
                sink.record_premium(*symbol, build_premium_row(&closed)?)?;
            }
        }
        let context_rows = self.context.close_due(now, grace)?;
        self.record_context_rows(context_rows, sink)?;
        sink.release_due(now)?;
        let subscription =
            plan_ws_subscription(&self.census, &CORE_SYMBOLS, now, &mut self.dropped_ws)?;
        Ok(RecorderTick {
            transitions,
            subscription,
        })
    }
}
