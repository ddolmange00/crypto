//! Bounded, sequenced public observations awaiting the existing CORE5 minute barrier.
//! Receipt is preserved; a cut closes at the caller's actual dequeue clock observation.
mod catchup;
mod control;
mod current_quotes;
mod funding;
mod liquidation;
mod marks;
mod positioning;
pub(crate) mod reconcile;
mod recorded_admission;
mod recorded_sources;
mod selected_minutes;
mod snapshot;
mod trades;
pub use snapshot::{DecisionInputsSnapshot, InputPolicySnapshot, PendingInputSnapshot};

use std::collections::BTreeMap;

use crypto_data::barrier::{BarrierPolicy, BarrierState, ClassifiedEvent, build_step_batch};
use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::envelope::Provenance;
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::step::{BarrierClosed, BarrierClosedFields};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, Venue};
use crypto_domain::time::Tf;

use crate::kernel::event::{
    EnvelopeFacts, EventPayload, FundingFact, LiquidationFact, PositioningFact, StepPayloads,
    TradeMinuteFact, build_envelope,
};
use crate::live::census::CensusSource;
use crate::live::endpoint::RestEndpoint;
use crate::live::error::LiveError;
use crate::live::normalize::{KlineBar, MarketPayload, SequencedFrame};
use crate::replay::kernel_run::TapeStep;
use marks::LiveMarks;

/// Observation happens after the single dequeue sequencer has assigned the original sequence.
pub trait FrameObserver {
    fn observe_closed_minute_page(
        &mut self,
        _: RestEndpoint,
        _: Symbol,
        _: crate::live::ingest::ClosedMinutePlan,
        _: Ts,
    ) -> Result<(), LiveError> {
        Ok(())
    }
    fn observe_frame(&mut self, frame: &SequencedFrame) -> Result<(), LiveError>;
    fn observe_trade_minute(
        &mut self,
        _: Symbol,
        _: &crate::live::rollup::TradeMinute,
        _: u64,
    ) -> Result<(), LiveError> {
        Ok(())
    }
    fn observe_context_row(
        &mut self,
        _: &super::context::ContextRow,
        _: Ts,
        _: u64,
    ) -> Result<(), LiveError> {
        Ok(())
    }
    fn observe_liquidation_fact(
        &mut self,
        _: Symbol,
        _: LiquidationFact,
        _: u64,
    ) -> Result<(), LiveError> {
        Ok(())
    }
}

impl FrameObserver for () {
    fn observe_frame(&mut self, _: &SequencedFrame) -> Result<(), LiveError> {
        Ok(())
    }
}

/// Caller-owned resource budget. No production performance budget is inferred from fixtures.
#[derive(Debug, Clone, Copy)]
pub struct DecisionInputPolicy {
    pub barrier: BarrierPolicy,
    pub max_pending_events: usize,
    pub max_pending_bytes: usize,
    pub retained_minutes: usize,
    pub official_mark_window: Dur,
    pub mark_close_grace: Dur,
}

struct Pending {
    facts: EnvelopeFacts,
    body: EventPayload,
    close: Ts,
    bytes: usize,
}

/// The digest remains the single raw source identity. Ownership is derived from `pending`
/// and is deliberately absent from the persisted triples.
struct BarIdentity {
    digest: Digest32,
    pending: bool,
}

impl Pending {
    /// Receipt ownership can precede economic availability for admitted settlement/R12 rows.
    /// Completed R13 rows become observations only at their original publication time.
    fn observed_at(&self) -> Ts {
        match self.body {
            EventPayload::Funding(fact) => fact.received_at,
            EventPayload::Positioning(fact) => fact.received_at,
            EventPayload::Liquidation(LiquidationFact::OpenInterest { received_at, .. }) => {
                received_at
            }
            _ => self.facts.available_at,
        }
    }

    fn body_at(
        &self,
        boundary: Ts,
        recovery_late_through: Option<Ts>,
    ) -> Result<EventPayload, LiveError> {
        match self.body.clone() {
            EventPayload::Bar(bar) => {
                let mut fields = bar.into_fields();
                fields.late = fields.late
                    || self.close < boundary
                    || recovery_late_through.is_some_and(|fence| self.close <= fence);
                Ok(EventPayload::Bar(Bar::try_from(fields)?))
            }
            other => Ok(other),
        }
    }
}

pub struct DecisionInputs {
    current_quotes: current_quotes::CurrentQuoteInputs,
    selected_minutes: selected_minutes::SelectedMinutes,
    policy: DecisionInputPolicy,
    seed_at: Ts,
    boundary: Ts,
    last_decision: Option<Ts>,
    recovery_late_through: Option<Ts>,
    pending: Vec<Pending>,
    bytes: usize,
    bars: BTreeMap<(Symbol, Ts), BarIdentity>,
    funding: BTreeMap<(Symbol, Ts), FundingFact>,
    positioning: BTreeMap<(Symbol, Ts), PositioningFact>,
    liquidation: BTreeMap<(Symbol, u8, Ts), LiquidationFact>,
    trade_minutes: BTreeMap<(Symbol, Ts), TradeMinuteFact>,
    marks: LiveMarks,
    catchup: Option<crate::live::ingest::MinuteBackfillProof>,
    failed: Option<String>,
}

pub(in crate::live::recorder) struct PreparedInputRestart {
    boundary: Ts,
    marks: marks::PreparedMarkInterruption,
}

impl DecisionInputs {
    pub fn new(seed_at: Ts, policy: DecisionInputPolicy) -> Result<Self, LiveError> {
        if !Tf::M1.is_bar_open(seed_at)?
            || policy.barrier.barrier_timeout.0 < 0
            || policy.max_pending_events == 0
            || policy.max_pending_bytes == 0
            || policy.retained_minutes == 0
            || policy.official_mark_window.0 < 0
            || policy.mark_close_grace.0 < 0
        {
            return Err(LiveError::frame(
                "invalid decision input policy or seed grid",
            ));
        }
        let inputs = Self {
            current_quotes: Default::default(),
            selected_minutes: Default::default(),
            policy,
            seed_at,
            boundary: seed_at.checked_add(Dur::MINUTE)?,
            last_decision: None,
            recovery_late_through: None,
            pending: Vec::new(),
            bytes: 0,
            bars: BTreeMap::new(),
            funding: BTreeMap::new(),
            positioning: BTreeMap::new(),
            liquidation: BTreeMap::new(),
            trade_minutes: BTreeMap::new(),
            marks: LiveMarks::new(
                policy
                    .retained_minutes
                    .checked_add(policy.max_pending_events)
                    .ok_or_else(|| LiveError::frame("mark owner budget overflow"))?,
                policy.official_mark_window,
            ),
            failed: None,
            catchup: None,
        };
        inputs.retained_from()?;
        inputs.bar_identity_limit()?;
        Ok(inputs)
    }

    pub fn pending_count(&self) -> usize {
        self.pending.len()
    }

    /// Diagnostic only: the pending native minute bar count and the first 20 as
    /// (symbol, open, close, available_at); catch-up can hold hundreds.
    pub(in crate::live::recorder) fn describe_pending_bars(
        &self,
    ) -> (usize, Vec<(String, i64, i64, i64)>) {
        let bars = || {
            self.pending
                .iter()
                .filter(|p| matches!(&p.body, EventPayload::Bar(_)))
        };
        let shown = bars()
            .take(20)
            .filter_map(|p| match &p.body {
                EventPayload::Bar(bar) => Some((
                    format!("{:?}", p.facts.symbol),
                    bar.open_time.0,
                    p.close.0,
                    p.facts.available_at.0,
                )),
                _ => None,
            })
            .collect();
        (bars().count(), shown)
    }

    pub(in crate::live::recorder) fn read_recovered_cursor(
        &self,
    ) -> Result<(Ts, Ts, Option<Ts>), LiveError> {
        self.check_failure()?;
        Ok((self.seed_at, self.boundary, self.last_decision))
    }

    /// Preflight only; the recorder commits this after its transport restart validation.
    pub(in crate::live::recorder) fn prepare_restart(
        &self,
        at: Ts,
    ) -> Result<PreparedInputRestart, LiveError> {
        self.check_failure()?;
        if at < self.seed_at
            || self
                .recovery_late_through
                .is_some_and(|previous| at < previous)
            || self.last_decision.is_some_and(|last| at < last)
            || self
                .pending
                .iter()
                .any(|pending| pending.observed_at() > at)
        {
            return Err(LiveError::frame(
                "restart precedes observed decision inputs",
            ));
        }
        let boundary = Tf::M1.bar_open(at)?;
        Ok(PreparedInputRestart {
            boundary: self
                .recovery_late_through
                .map_or(boundary, |previous| previous.max(boundary)),
            marks: self.marks.prepare_interruption(at)?,
        })
    }

    pub(in crate::live::recorder) fn apply_restart(&mut self, prepared: PreparedInputRestart) {
        self.current_quotes = Default::default();
        self.selected_minutes = Default::default();
        self.recovery_late_through = Some(prepared.boundary);
        self.marks.apply_interruption(prepared.marks);
    }

    pub(super) fn read_policy(&self) -> DecisionInputPolicy {
        self.policy
    }

    pub(super) fn maximum_pending_sequence(&self) -> Option<u64> {
        self.pending.iter().filter_map(|p| p.facts.ingest_seq).max()
    }

    fn check_failure(&self) -> Result<(), LiveError> {
        match &self.failed {
            Some(error) => Err(LiveError::frame(format!(
                "decision inputs refused earlier: {error}"
            ))),
            None => Ok(()),
        }
    }

    fn retained_from(&self) -> Result<Ts, LiveError> {
        let minutes = i64::try_from(self.policy.retained_minutes)
            .map_err(|_| LiveError::frame("decision retention overflow"))?;
        Ok(self
            .boundary
            .checked_sub(Dur::MINUTE.checked_mul(minutes)?)?)
    }

    fn bar_identity_limit(&self) -> Result<usize, LiveError> {
        self.policy
            .retained_minutes
            .checked_mul(CORE_SYMBOLS.len())
            .and_then(|completed| completed.checked_add(self.policy.max_pending_events))
            .ok_or_else(|| LiveError::frame("decision bar identity budget overflow"))
    }

    fn observe(&mut self, frame: &SequencedFrame) -> Result<(), LiveError> {
        let envelope = &frame.event.envelope;
        // The recorder's accepted completed sample, rather than its open raw frame, feeds R13.
        if matches!(
            (&frame.payload, frame.source),
            (MarketPayload::HlAssetCtx(_), CensusSource::Hyperliquid(_))
        ) {
            return Ok(());
        }
        if envelope.received_at != envelope.available_at
            || envelope.venue != Venue::BinanceUm
            || envelope
                .source_event_time
                .is_some_and(|at| at > envelope.received_at)
            || envelope.ingest_seq.is_none()
        {
            return Err(LiveError::frame(
                "decision source receipt/sequence is invalid",
            ));
        }
        if let (
            MarketPayload::FundingSettlement {
                funding_time,
                rate,
                interval_hours,
            },
            CensusSource::Rest(RestEndpoint::FundingRate),
        ) = (&frame.payload, frame.source)
        {
            if let Some(hours) = interval_hours {
                self.observe_funding(
                    frame,
                    FundingFact {
                        funding_time: *funding_time,
                        rate: *rate,
                        interval: Dur::HOUR.checked_mul(i64::from(*hours))?,
                        received_at: envelope.received_at,
                    },
                )?;
            }
            return Ok(());
        }
        let observed = match (&frame.payload, frame.source) {
            (MarketPayload::Kline(bar), CensusSource::Rest(RestEndpoint::Klines1m)) => self
                .build_bar(frame, bar)?
                .map(|body| (body, envelope.received_at)),
            _ => self
                .marks
                .observe(frame)?
                .map(|(mark, at)| (EventPayload::Mark(mark), at)),
        };
        let Some((body, received_at)) = observed else {
            return Ok(());
        };
        let close = match &body {
            EventPayload::Bar(bar) => bar.close_time()?,
            EventPayload::Mark(mark) => mark.open_time.checked_add(Dur::MINUTE)?,
            _ => return Err(LiveError::frame("unsupported native decision observation")),
        };
        if close <= self.seed_at && !self.can_admit_seed_tail(close, received_at) {
            return Ok(());
        }
        if close > received_at || close < self.retained_from()? {
            return Err(LiveError::frame(
                "decision observation is future or outside retained history",
            ));
        }
        let facts = EnvelopeFacts {
            venue: envelope.venue,
            symbol: envelope.symbol,
            source_event_time: envelope.source_event_time,
            available_at: received_at,
            ingest_seq: envelope.ingest_seq,
            provenance: envelope.provenance,
        };
        self.append_pending(facts, body, close)
    }

    fn append_pending(
        &mut self,
        facts: EnvelopeFacts,
        body: EventPayload,
        close: Ts,
    ) -> Result<(), LiveError> {
        let typed = build_envelope(facts, &body)?;
        let bytes = serde_json::to_vec(&(typed, &body))
            .map_err(|e| LiveError::frame(e.to_string()))?
            .len();
        if self.pending.len() >= self.policy.max_pending_events
            || bytes > self.policy.max_pending_bytes.saturating_sub(self.bytes)
        {
            return Err(LiveError::frame(
                "decision input capacity reached; reconstruction required",
            ));
        }
        if let EventPayload::Bar(bar) = &body {
            let identity = self
                .bars
                .get_mut(&(bar.series_id.symbol, bar.open_time))
                .ok_or_else(|| LiveError::frame("pending bar source identity missing"))?;
            if identity.digest != body.digest()? {
                return Err(LiveError::frame("pending bar source identity differs"));
            }
            identity.pending = true;
        }
        self.bytes += bytes;
        self.pending.push(Pending {
            facts,
            body,
            close,
            bytes,
        });
        Ok(())
    }

    /// Finish actually observed sampled minutes when the stream falls silent. The timer
    /// receives its own dequeue sequence; no future sample or price is synthesized.
    pub fn close_due_marks(
        &mut self,
        now: Ts,
        next_sequence: impl FnMut() -> Result<u64, LiveError>,
    ) -> Result<(), LiveError> {
        self.close_due_marks_with_ceiling(now, None, next_sequence)
    }
    pub fn close_due_marks_before(
        &mut self,
        now: Ts,
        ceiling: Ts,
        next_sequence: impl FnMut() -> Result<u64, LiveError>,
    ) -> Result<(), LiveError> {
        if !Tf::M1.is_bar_open(ceiling)? || ceiling > Tf::M1.bar_open(now)? {
            return Err(LiveError::frame(
                "mark publication ceiling is not a received closed minute",
            ));
        }
        self.close_due_marks_with_ceiling(now, Some(ceiling), next_sequence)
    }
    fn close_due_marks_with_ceiling(
        &mut self,
        now: Ts,
        ceiling: Option<Ts>,
        mut next_sequence: impl FnMut() -> Result<u64, LiveError>,
    ) -> Result<(), LiveError> {
        self.check_failure()?;
        let result = (|| {
            let marks = if let Some(ceiling) = ceiling {
                self.marks.close_due_with_ceiling(
                    now,
                    self.policy.mark_close_grace,
                    Some(ceiling),
                )?
            } else {
                self.marks.close_due(now, self.policy.mark_close_grace)?
            };
            for (symbol, mark, available_at) in marks {
                let close = mark.open_time.checked_add(Dur::MINUTE)?;
                if close <= self.seed_at {
                    continue;
                }
                if close > available_at || close < self.retained_from()? {
                    return Err(LiveError::frame(
                        "timer mark outside retained decision history",
                    ));
                }
                self.append_pending(
                    EnvelopeFacts {
                        venue: Venue::BinanceUm,
                        symbol: Some(symbol),
                        source_event_time: None,
                        available_at,
                        ingest_seq: Some(next_sequence()?),
                        provenance: Provenance::ADirect,
                    },
                    EventPayload::Mark(mark),
                    close,
                )?;
            }
            Ok(())
        })();
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
        }
        result
    }

    fn build_bar(
        &mut self,
        frame: &SequencedFrame,
        row: &KlineBar,
    ) -> Result<Option<EventPayload>, LiveError> {
        if !row.closed {
            return Ok(None);
        }
        let symbol = frame
            .event
            .envelope
            .symbol
            .ok_or_else(|| LiveError::frame("bar symbol missing"))?;
        let bar = Bar::try_from(BarFields {
            series_id: SeriesId {
                venue: Venue::BinanceUm,
                symbol,
                origin: SeriesOrigin::Native,
            },
            tf: Tf::M1,
            open_time: row.open_time,
            open: row.open,
            high: row.high,
            low: row.low,
            close: row.close,
            volume: row.volume,
            finalized: true,
            bar_source_revision: 0,
            late: false,
        })?;
        if bar.close_time()? <= self.seed_at
            && !self.can_admit_seed_tail(bar.close_time()?, frame.event.envelope.received_at)
        {
            return Ok(None);
        }
        let body = EventPayload::Bar(bar);
        let digest = body.digest()?;
        let key = (symbol, row.open_time);
        if let Some(old) = self.bars.get(&key) {
            return if old.digest == digest {
                Ok(None)
            } else {
                Err(LiveError::frame(
                    "confirmed bar correction requires reconstruction",
                ))
            };
        }
        // A complete authenticated REST page is pending input, not completed history.
        // Its identities share the existing global pending allowance until native commit.
        if self
            .bars
            .iter()
            .filter(|((s, _), identity)| *s == symbol && !identity.pending)
            .count()
            > self.policy.retained_minutes
            || self.bars.len() >= self.bar_identity_limit()?
        {
            return Err(LiveError::frame("decision bar identity capacity reached"));
        }
        self.bars.insert(
            key,
            BarIdentity {
                digest,
                pending: true,
            },
        );
        Ok(Some(body))
    }

    /// Prepare without advancing input ownership. Commit only after durable Tape and Kernel.
    pub fn prepare(&self, now: Ts) -> Result<Option<TapeStep>, LiveError> {
        self.check_failure()?;
        if now < self.boundary || self.last_decision.is_some_and(|last| now <= last) {
            return Ok(None);
        }
        if !self.is_catchup_boundary_ready(now) {
            return Ok(None);
        }
        let mut barrier = BarrierState::open(self.boundary);
        for pending in &self.pending {
            if let EventPayload::Bar(bar) = &pending.body
                && pending.close == self.boundary
                && pending.facts.available_at <= now
            {
                barrier
                    .admit(
                        pending.close,
                        bar.series_id.symbol,
                        pending.facts.available_at,
                    )
                    .map_err(|e| LiveError::frame(e.to_string()))?;
            }
        }
        if barrier
            .try_close(now, &self.policy.barrier)
            .map_err(|e| LiveError::frame(e.to_string()))?
            .is_none()
        {
            return Ok(None);
        }
        // Every fallible cursor calculation precedes Tape/Kernel effects. Commit reuses this
        // immutable boundary and policy under the session's exclusive borrow.
        self.commit_cursor()?;
        // Read/dequeue latency is real: never backdate the decision to a receipt observed earlier.
        let closed = BarrierClosed::try_from(BarrierClosedFields {
            boundary: self.boundary,
            present_mask: barrier.present_mask(),
            closed_at: now,
        })?;
        let mut events = Vec::new();
        let mut payloads = StepPayloads::new();
        let late_fence = if self.is_catchup_active() {
            let current = Tf::M1.bar_open(now)?;
            Some(
                self.recovery_late_through
                    .map_or(current, |old| old.max(current)),
            )
        } else {
            self.recovery_late_through
        };
        for pending in self
            .pending
            .iter()
            .filter(|p| p.close <= self.boundary && p.facts.available_at <= now)
        {
            let body = pending.body_at(self.boundary, late_fence)?;
            let envelope = build_envelope(pending.facts, &body)?;
            events.push(ClassifiedEvent {
                envelope: envelope.clone(),
                class: body.class(),
                tf: body.tf(),
            });
            if payloads.insert(envelope.event_id, body).is_some() {
                return Err(LiveError::frame("duplicate typed decision input"));
            }
        }
        let batch =
            build_step_batch(closed, events).map_err(|e| LiveError::frame(e.to_string()))?;
        Ok(Some(TapeStep {
            batch,
            payloads,
            execution: None,
        }))
    }

    pub(super) fn commit(&mut self, step: &TapeStep) -> Result<(), LiveError> {
        if step.batch.boundary != self.boundary {
            return Err(LiveError::frame("decision commit boundary changed"));
        }
        let (next, keep) = self.commit_cursor()?;
        self.pending.retain(|p| {
            !(p.close <= self.boundary && p.facts.available_at <= step.batch.decision_at)
        });
        self.bytes = self.pending.iter().map(|p| p.bytes).sum();
        self.last_decision = Some(step.batch.decision_at);
        if let Some(proof) = &mut self.catchup
            && !proof.finished
        {
            proof.through = self.boundary;
            self.recovery_late_through = Some(Tf::M1.bar_open(step.batch.decision_at)?);
        }
        self.boundary = next;
        self.retain_native_sources(keep);
        Ok(())
    }

    fn commit_cursor(&self) -> Result<(Ts, Ts), LiveError> {
        let next = self.boundary.checked_add(Dur::MINUTE)?;
        let keep = self.retained_from()?.checked_add(Dur::MINUTE)?;
        Ok((next, keep))
    }

    /// Pending original source owners survive any number of closed cuts. Resource caps remain.
    fn retain_native_sources(&mut self, keep: Ts) {
        let pending_bars: std::collections::BTreeSet<_> = self
            .pending
            .iter()
            .filter_map(|p| match &p.body {
                EventPayload::Bar(bar) => Some((bar.series_id.symbol, bar.open_time)),
                _ => None,
            })
            .collect();
        for (key, identity) in &mut self.bars {
            identity.pending = pending_bars.contains(key);
        }
        self.retain_source_identities(keep);
    }

    /// Recorded cuts may consume an original checkpoint row before EOF pending adoption.
    /// Preserve that authenticated completed ownership instead of rearming its old CP copy.
    fn retain_source_identities(&mut self, keep: Ts) {
        self.bars
            .retain(|key, identity| key.1 >= keep || identity.pending);
        let mark_floor = self
            .pending
            .iter()
            .filter_map(|p| match p.body {
                EventPayload::Mark(m) => Some(m.open_time),
                _ => None,
            })
            .min()
            .map_or(keep, |old| old.min(keep));
        self.marks.trim_before(mark_floor);
        self.retain_funding(keep);
        self.retain_positioning(keep);
        self.retain_liquidation(keep);
        self.retain_trade_minutes(keep);
    }
}

impl FrameObserver for DecisionInputs {
    fn observe_closed_minute_page(
        &mut self,
        endpoint: RestEndpoint,
        symbol: Symbol,
        plan: crate::live::ingest::ClosedMinutePlan,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.check_failure()?;
        self.marks
            .backfill
            .get_mut(&symbol)
            .ok_or_else(|| LiveError::frame("minute page lacks CORE5 input proof"))?
            .record_page(endpoint, plan, at)
    }
    fn observe_trade_minute(
        &mut self,
        symbol: Symbol,
        minute: &crate::live::rollup::TradeMinute,
        sequence: u64,
    ) -> Result<(), LiveError> {
        self.check_failure()?;
        let result = self.observe_sealed_trade_minute(symbol, minute, sequence);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
            self.pending.clear();
            self.bytes = 0;
        }
        result
    }
    fn observe_context_row(
        &mut self,
        row: &super::context::ContextRow,
        receipt: Ts,
        sequence: u64,
    ) -> Result<(), LiveError> {
        self.check_failure()?;
        let result = self
            .observe_positioning(row, receipt, sequence)
            .and_then(|_| self.observe_liquidation_context(row, receipt, sequence));
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
            self.pending.clear();
            self.bytes = 0;
        }
        result
    }

    fn observe_liquidation_fact(
        &mut self,
        symbol: Symbol,
        fact: LiquidationFact,
        sequence: u64,
    ) -> Result<(), LiveError> {
        self.check_failure()?;
        let result = self.observe_liquidation(symbol, fact, sequence);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
            self.pending.clear();
            self.bytes = 0;
        }
        result
    }

    fn observe_frame(&mut self, frame: &SequencedFrame) -> Result<(), LiveError> {
        self.check_failure()?;
        if self.selected_minutes.contains(frame)? {
            return Ok(());
        }
        let result = self.observe(frame);
        if result.is_ok() {
            self.current_quotes.observe(frame);
        }
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
            self.pending.clear();
            self.bytes = 0;
        }
        result
    }
}
