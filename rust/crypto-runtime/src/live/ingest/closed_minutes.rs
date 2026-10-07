//! Checked bounded public R1/R3 reads. HTTP receipt and consumer confirmation stay separate.
use super::*;
use crypto_domain::ids::Digest32;
use crypto_store::holdout::HoldoutLedger;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ClosedMinutePollCommand {
    Waiting,
    Range(ClosedMinutePlan),
    Ordinary,
}

/// Opaque acknowledgement of the typed authorization marker, never a synthetic source receipt.
/// The Tape owner authenticates the marker binding before constructing this bounded value.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MinuteAdmissionReceipt {
    pub tape_sequence: u64,
    pub prefix_digest: Digest32,
    pub admission_digest: Digest32,
}

impl MinuteAdmissionReceipt {
    pub fn validate(&self) -> Result<(), LiveError> {
        if self.tape_sequence == 0
            || self.tape_sequence == u64::MAX
            || self.prefix_digest.0 == [0; 32]
            || self.admission_digest.0 == [0; 32]
        {
            return Err(LiveError::frame("invalid closed minute admission receipt"));
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ClosedMinutePlan {
    pub start: Ts,
    pub end: Ts,
    pub limit: u16,
    pub authorized_at: Ts,
}

impl ClosedMinutePlan {
    /// Every CORE5 read is guarded before any HTTP request or owner mutation.
    pub fn authorize(
        guard: &HoldoutLedger,
        start: Ts,
        end: Ts,
        limit: u16,
        at: Ts,
    ) -> Result<Self, LiveError> {
        let plan = Self {
            start,
            end,
            limit,
            authorized_at: at,
        };
        plan.validate(at)?;
        for symbol in CORE_SYMBOLS {
            guard
                .validate_read(symbol, start.0, end.0)
                .map_err(|error| LiveError::frame(error.to_string()))?;
        }
        Ok(plan)
    }

    pub fn validate(&self, at: Ts) -> Result<(), LiveError> {
        let span = self
            .end
            .0
            .checked_sub(self.start.0)
            .ok_or_else(|| LiveError::frame("closed minute range overflow"))?;
        if self.start.0 < 0
            || !Tf::M1.is_bar_open(self.start)?
            || !Tf::M1.is_bar_open(self.end)?
            || span <= 0
            || !(1..=super::super::endpoint::KLINES_MAX_LIMIT).contains(&self.limit)
            || span / Dur::MINUTE.0 > i64::from(self.limit)
            || self.authorized_at > at
            || self.end > Tf::M1.bar_open(self.authorized_at)?
        {
            return Err(LiveError::frame("invalid closed minute range"));
        }
        Ok(())
    }

    pub fn contains(&self, open: Ts) -> bool {
        self.start <= open && open < self.end
    }

    pub(crate) fn validate_page(
        &self,
        endpoint: RestEndpoint,
        symbol: Symbol,
        reply: &RestReply,
        frames: &[DecodedFrame],
    ) -> Result<(), LiveError> {
        self.validate(reply.received_at)?;
        if reply.requested_at < self.authorized_at || reply.requested_at > reply.received_at {
            return Err(LiveError::frame(
                "closed minute request precedes authorization or receipt",
            ));
        }
        self.validate_frames(endpoint, symbol, reply.received_at, frames)
    }

    pub(crate) fn validate_frames(
        &self,
        endpoint: RestEndpoint,
        symbol: Symbol,
        received_at: Ts,
        frames: &[DecodedFrame],
    ) -> Result<(), LiveError> {
        self.validate(received_at)?;
        if frames.len()
            != usize::try_from((self.end.0 - self.start.0) / Dur::MINUTE.0)
                .map_err(|_| LiveError::frame("closed minute row count overflow"))?
        {
            return Err(LiveError::frame(
                "closed minute page incomplete or clock differs",
            ));
        }
        let mut expected = self.start;
        for frame in frames {
            let open = match (&frame.payload, endpoint) {
                (super::super::normalize::MarketPayload::Kline(bar), RestEndpoint::Klines1m)
                    if bar.closed =>
                {
                    bar.open_time
                }
                (
                    super::super::normalize::MarketPayload::MarkKline(bar),
                    RestEndpoint::MarkPriceKlines1m,
                ) => bar.open_time,
                _ => return Err(LiveError::frame("closed minute page payload differs")),
            };
            if open != expected
                || frame.symbol != symbol
                || frame.source != super::super::census::CensusSource::Rest(endpoint)
                || frame.source_event_time != Some(open)
                || frame.received_at != received_at
                || open.checked_add(Dur::MINUTE)? > frame.received_at
            {
                return Err(LiveError::frame(format!(
                    "closed minute page hole, order or receipt differs: {endpoint:?} {symbol} \
                     open={} expected={} frame_symbol={} source={:?} source_event_time={:?} \
                     frame_received_at={} page_received_at={} window=({},{})",
                    open.0,
                    expected.0,
                    frame.symbol,
                    frame.source,
                    frame.source_event_time.map(|t| t.0),
                    frame.received_at.0,
                    received_at.0,
                    self.start.0,
                    self.end.0,
                )));
            }
            expected = expected.checked_add(Dur::MINUTE)?;
        }
        Ok(())
    }

    pub(crate) fn validate_sequenced_page(
        &self,
        endpoint: RestEndpoint,
        symbol: Symbol,
        frames: &[super::super::normalize::SequencedFrame],
        at: Ts,
    ) -> Result<(), LiveError> {
        self.validate(at)?;
        if frames.len()
            != usize::try_from((self.end.0 - self.start.0) / Dur::MINUTE.0)
                .map_err(|_| LiveError::frame("recorded minute count overflow"))?
        {
            return Err(LiveError::frame(
                "original recorded minute page is incomplete",
            ));
        }
        let receipt = frames
            .first()
            .ok_or_else(|| LiveError::frame("empty recorded minute page"))?
            .event
            .envelope
            .received_at;
        let mut expected = self.start;
        let mut previous = None;
        for frame in frames {
            let e = &frame.event.envelope;
            let open = match (&frame.payload, endpoint) {
                (super::super::normalize::MarketPayload::Kline(bar), RestEndpoint::Klines1m)
                    if bar.closed =>
                {
                    bar.open_time
                }
                (
                    super::super::normalize::MarketPayload::MarkKline(bar),
                    RestEndpoint::MarkPriceKlines1m,
                ) => bar.open_time,
                _ => return Err(LiveError::frame("recorded minute page payload differs")),
            };
            let sequence = e
                .ingest_seq
                .ok_or_else(|| LiveError::frame("recorded minute page lacks original sequence"))?;
            if open != expected
                || e.symbol != Some(symbol)
                || frame.source != super::super::census::CensusSource::Rest(endpoint)
                || e.source_event_time != Some(open)
                || e.received_at != receipt
                || e.available_at != receipt
                || receipt > at
                || receipt < self.authorized_at
                || open.checked_add(Dur::MINUTE)? > receipt
                || previous.is_some_and(|old| old >= sequence)
            {
                return Err(LiveError::frame(
                    "recorded minute page hole, receipt or ordering differs",
                ));
            }
            expected = expected.checked_add(Dur::MINUTE)?;
            previous = Some(sequence);
        }
        Ok(())
    }
}

/// Authenticated startup lineage, compressed because admission is strictly contiguous.
/// An active flag alone never authorizes a row: an explicit bounded window is required.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MinuteBackfillProof {
    pub start: Ts,
    pub through: Ts,
    pub armed_at: Ts,
    pub intake_armed_at: Ts,
    pub intake_start: Ts,
    pub preserved_mark_through: Ts,
    pub preserved_bar_through: Ts,
    pub page_bar_received: bool,
    pub page_mark_received: bool,
    pub seed_tail_reconstruction: bool,
    pub finished: bool,
    pub window: Option<ClosedMinutePlan>,
    pub admission: Option<MinuteAdmissionReceipt>,
    pub previous_admission: Option<MinuteAdmissionReceipt>,
}

impl MinuteBackfillProof {
    pub fn arm(start: Ts, at: Ts) -> Result<Self, LiveError> {
        if start.0 < 0 || !Tf::M1.is_bar_open(start)? || start > Tf::M1.bar_open(at)? {
            return Err(LiveError::frame("invalid minute backfill origin"));
        }
        Ok(Self {
            start,
            through: start,
            armed_at: at,
            intake_armed_at: at,
            intake_start: start,
            preserved_mark_through: start,
            preserved_bar_through: start,
            page_bar_received: false,
            page_mark_received: false,
            seed_tail_reconstruction: false,
            finished: false,
            window: None,
            admission: None,
            previous_admission: None,
        })
    }

    pub fn validate(&self, at: Ts) -> Result<(), LiveError> {
        if self.armed_at > self.intake_armed_at
            || self.intake_armed_at > at
            || self.start.0 < 0
            || !Tf::M1.is_bar_open(self.start)?
            || self.start > Tf::M1.bar_open(self.armed_at)?
            || !Tf::M1.is_bar_open(self.through)?
            || self.through < self.start
            || self.through > Tf::M1.bar_open(at)?
            || !Tf::M1.is_bar_open(self.intake_start)?
            || self.intake_start < self.start
            || self.intake_start > self.through
            || !Tf::M1.is_bar_open(self.preserved_mark_through)?
            || self.preserved_mark_through < self.intake_start
            || self.preserved_mark_through > self.through
            || !Tf::M1.is_bar_open(self.preserved_bar_through)?
            || self.preserved_bar_through < self.intake_start
            || self.preserved_bar_through > Tf::M1.bar_open(at)?
        {
            return Err(LiveError::frame("invalid minute backfill proof"));
        }
        if let Some(window) = self.window {
            window.validate(at)?;
            if self.finished
                || window.start < self.start
                || self.through < window.start
                || self.through > window.end.max(self.preserved_mark_through)
                || window.authorized_at < self.intake_armed_at
            {
                return Err(LiveError::frame(
                    "minute backfill window differs from proof",
                ));
            }
        }
        if let Some(receipt) = self.previous_admission {
            receipt.validate()?;
        }
        if let Some(receipt) = self.admission {
            receipt.validate()?;
            if self
                .previous_admission
                .is_some_and(|old| old.tape_sequence >= receipt.tape_sequence)
            {
                return Err(LiveError::frame(
                    "closed minute admission sequence does not follow prior seal",
                ));
            }
            if self.window.is_none() && !self.finished {
                return Err(LiveError::frame(
                    "initial armed proof carries unrelated admission",
                ));
            }
        }
        Ok(())
    }

    pub fn validate_sealed(&self, at: Ts) -> Result<(), LiveError> {
        self.validate(at)?;
        if (self.window.is_some() || self.finished) && self.admission.is_none() {
            return Err(LiveError::frame(
                "closed minute proof precedes Tape admission acknowledgement",
            ));
        }
        Ok(())
    }

    pub fn read_command(&self) -> Option<ClosedMinutePollCommand> {
        self.window
            .map(ClosedMinutePollCommand::Range)
            .or(self.finished.then_some(ClosedMinutePollCommand::Ordinary))
    }

    pub fn acknowledge(
        &self,
        command: ClosedMinutePollCommand,
        receipt: MinuteAdmissionReceipt,
    ) -> Result<Self, LiveError> {
        receipt.validate()?;
        if self.read_command() != Some(command)
            || self.admission.is_some_and(|old| old != receipt)
            || self.admission.is_none()
                && self
                    .previous_admission
                    .is_some_and(|old| old.tape_sequence >= receipt.tape_sequence)
        {
            return Err(LiveError::frame(
                "closed minute acknowledgement differs from prepared authorization",
            ));
        }
        let mut proof = self.clone();
        proof.admission = Some(receipt);
        Ok(proof)
    }

    pub fn prepare_window(&self, plan: ClosedMinutePlan, at: Ts) -> Result<Self, LiveError> {
        self.validate(at)?;
        plan.validate(at)?;
        let original_prefix_ahead = self.through == self.preserved_mark_through
            && plan.start <= self.through
            && plan.start >= self.intake_start;
        if self.finished
            || (plan.start != self.through && !original_prefix_ahead)
            || plan.authorized_at < self.intake_armed_at
            || self.window.is_some_and(|old| old.end != plan.start)
        {
            return Err(LiveError::frame(
                "minute backfill window skips confirmed source",
            ));
        }
        let mut next = self.clone();
        next.window = Some(plan);
        next.previous_admission = self.admission.or(self.previous_admission);
        next.admission = None;
        next.page_bar_received = false;
        next.page_mark_received = false;
        Ok(next)
    }

    pub fn can_admit(&self, open: Ts, receipt: Ts) -> bool {
        !self.finished
            && self.admission.is_some()
            && open == self.through
            && receipt >= self.intake_armed_at
            && self.window.is_some_and(|window| {
                window.contains(open) && receipt >= window.authorized_at && window.end <= receipt
            })
    }
    pub fn record_page(
        &mut self,
        endpoint: RestEndpoint,
        plan: ClosedMinutePlan,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.validate_sealed(at)?;
        if self.finished || self.window != Some(plan) {
            return Err(LiveError::frame(
                "whole minute page differs from acknowledged current Range",
            ));
        }
        match endpoint {
            RestEndpoint::Klines1m => self.page_bar_received = true,
            RestEndpoint::MarkPriceKlines1m => self.page_mark_received = true,
            _ => {
                return Err(LiveError::frame(
                    "unrelated endpoint cannot complete a minute page",
                ));
            }
        }
        Ok(())
    }

    pub fn record(&mut self, open: Ts, receipt: Ts) -> Result<(), LiveError> {
        if !self.can_admit(open, receipt) {
            // The failing condition is named by its values (resume diagnosis, 2026-10-07).
            return Err(LiveError::frame(format!(
                "minute backfill has no bounded contiguous admission proof: open={} through={} receipt={} \
                 intake_armed_at={} finished={} admission={} window={:?}",
                open.0,
                self.through.0,
                receipt.0,
                self.intake_armed_at.0,
                self.finished,
                self.admission.is_some(),
                self.window.map(|w| (w.start.0, w.end.0, w.authorized_at.0)),
            )));
        }
        self.through = open.checked_add(Dur::MINUTE)?;
        Ok(())
    }

    pub fn contains_recorded(&self, open: Ts, receipt: Ts) -> bool {
        if self.intake_start <= open
            && open
                .checked_add(Dur::MINUTE)
                .is_ok_and(|close| close <= self.preserved_mark_through)
            && receipt <= self.intake_armed_at
        {
            return true;
        }
        (self.admission.is_some() || self.previous_admission.is_some())
            && self.start <= open
            && open < self.through
            && receipt >= self.armed_at
            && open
                .checked_add(Dur::MINUTE)
                .is_ok_and(|close| close <= receipt)
    }

    pub fn finish(&self, through: Ts, at: Ts) -> Result<Self, LiveError> {
        self.validate(at)?;
        if through != self.through || self.window.is_some_and(|window| window.end != through) {
            return Err(LiveError::frame(
                "minute backfill source tail is incomplete",
            ));
        }
        let mut proof = self.clone();
        proof.finished = true;
        proof.window = None;
        proof.previous_admission = self.admission.or(self.previous_admission);
        proof.admission = None;
        Ok(proof)
    }

    /// The joint owner must first authenticate this exact native consumed tail and old evidence.
    /// Historical source identities remain owned; this grants no admission until a new marker.
    pub fn rearm(&self, confirmed: Ts, at: Ts) -> Result<Self, LiveError> {
        self.validate_sealed(at)?;
        if !self.finished
            || confirmed < self.through
            || !Tf::M1.is_bar_open(confirmed)?
            || confirmed > Tf::M1.bar_open(at)?
        {
            return Err(LiveError::frame(
                "finished startup proof lacks authenticated confirmed rearm tail",
            ));
        }
        let mut proof = self.clone();
        proof.previous_admission = proof.admission;
        proof.admission = None;
        proof.intake_armed_at = at;
        proof.intake_start = confirmed;
        proof.preserved_mark_through = confirmed;
        proof.preserved_bar_through = confirmed;
        proof.through = confirmed;
        proof.finished = false;
        proof.window = None;
        proof.page_bar_received = false;
        proof.page_mark_received = false;
        Ok(proof)
    }
}
