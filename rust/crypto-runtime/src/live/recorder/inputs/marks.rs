//! Bounded received mark minutes; no IO, clock reads, or synthesized future samples.
use std::collections::BTreeMap;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::num::{Dur, Px, Ts, Vol};
use crypto_domain::shadow::MarkSource;
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, Venue};
use crypto_domain::time::Tf;

use crate::kernel::event::{MarkFact, MarkOhlc};
use crate::live::census::CensusSource;
use crate::live::endpoint::{RestEndpoint, WsStreamKind};
use crate::live::error::LiveError;
use crate::live::normalize::{MarketPayload, SequencedFrame};
use crate::live::rollup::MarkMinuteBuilder;
mod backfill;
mod recorded;
pub(super) mod snapshot;
pub(super) use recorded::PreparedRecordedMarks;
pub(super) use snapshot::LiveMarksSnapshot;

#[derive(Debug, Clone)]
struct SampleState {
    builder: MarkMinuteBuilder,
    last: Option<(Ts, Px)>,
    /// Latest receipt contributing to the currently open sample minute.
    latest_receipt: Option<Ts>,
    /// Includes the discarded first partial minute; late samples cannot reopen it.
    finalized_through: Option<Ts>,
}

#[derive(Debug, Clone)]
pub(super) struct LiveMarks {
    max_minutes: usize,
    official_window: Dur,
    samples: BTreeMap<(Symbol, MarkSource), SampleState>,
    minutes: BTreeMap<(Symbol, Ts), (MarkFact, Ts)>,
    trimmed_before: Option<Ts>,
    /// Closed facts authenticated by recovery, without claiming an exact raw sample cursor.
    reconciled_closed: BTreeMap<(Symbol, MarkSource), Ts>,
    pub(in crate::live::recorder) backfill:
        BTreeMap<Symbol, crate::live::ingest::MinuteBackfillProof>,
}

/// Only the small mutable recurrence map is prepared; closed facts retain their owner.
pub(super) struct PreparedMarkInterruption {
    samples: BTreeMap<(Symbol, MarkSource), SampleState>,
}

impl LiveMarks {
    pub(super) fn prepare_interruption(
        &self,
        at: Ts,
    ) -> Result<PreparedMarkInterruption, LiveError> {
        let mut samples = self.samples.clone();
        for symbol in CORE_SYMBOLS {
            for source in [MarkSource::MarkWs, MarkSource::MarkSampled] {
                samples
                    .entry((symbol, source))
                    .or_insert_with(|| SampleState {
                        builder: MarkMinuteBuilder::new(source),
                        last: None,
                        latest_receipt: None,
                        finalized_through: None,
                    });
            }
        }
        for sample in samples.values_mut() {
            if sample.last.is_some_and(|(last, _)| last > at)
                || sample.latest_receipt.is_some_and(|receipt| receipt > at)
            {
                return Err(LiveError::frame("mark restart precedes observed sample"));
            }
            sample.builder.interrupt_open(at)?;
            sample.latest_receipt = None;
            sample.finalized_through = sample.builder.read_finalized_through();
        }
        Ok(PreparedMarkInterruption { samples })
    }

    pub(super) fn apply_interruption(&mut self, prepared: PreparedMarkInterruption) {
        self.samples = prepared.samples;
    }

    pub(super) fn new(max_minutes: usize, official_window: Dur) -> Self {
        Self {
            max_minutes,
            official_window,
            samples: BTreeMap::new(),
            minutes: BTreeMap::new(),
            trimmed_before: None,
            reconciled_closed: BTreeMap::new(),
            backfill: BTreeMap::new(),
        }
    }

    pub(super) fn observe(
        &mut self,
        frame: &SequencedFrame,
    ) -> Result<Option<(MarkFact, Ts)>, LiveError> {
        let source = match (&frame.payload, frame.source) {
            (MarketPayload::MarkSample(_), CensusSource::Ws(WsStreamKind::MarkPrice1s)) => {
                MarkSource::MarkWs
            }
            (MarketPayload::MarkSample(_), CensusSource::Rest(RestEndpoint::PremiumIndex)) => {
                MarkSource::MarkSampled
            }
            (MarketPayload::MarkKline(_), CensusSource::Rest(RestEndpoint::MarkPriceKlines1m)) => {
                MarkSource::MarkOfficial
            }
            _ => return Ok(None),
        };
        let envelope = &frame.event.envelope;
        let symbol = envelope
            .symbol
            .ok_or_else(|| LiveError::frame("mark input has no symbol"))?;
        if envelope.venue != Venue::BinanceUm || envelope.available_at != envelope.received_at {
            return Err(LiveError::frame("mark venue/receipt identity mismatch"));
        }
        let source_at = envelope
            .source_event_time
            .ok_or_else(|| LiveError::frame("mark input has no source event time"))?;
        if source_at > envelope.received_at {
            return Err(LiveError::frame("mark source event time is after receipt"));
        }
        match &frame.payload {
            MarketPayload::MarkSample(sample) => {
                self.observe_sample(symbol, source, source_at, sample.mark, envelope.received_at)
            }
            MarketPayload::MarkKline(bar) => {
                if source_at != bar.open_time {
                    return Err(LiveError::frame(
                        "official mark source time differs from open",
                    ));
                }
                let ohlc = MarkOhlc {
                    open: bar.open,
                    high: bar.high,
                    low: bar.low,
                    close: bar.close,
                };
                validate_ohlc(symbol, bar.open_time, ohlc)?;
                if self.official_window.0 < 0 {
                    return Err(LiveError::frame("negative official mark window"));
                }
                let close = Tf::M1.bar_close(bar.open_time)?;
                if self.backfill.get(&symbol).is_some_and(|proof| {
                    !proof.finished
                        && bar.open_time >= proof.intake_start
                        && close <= proof.preserved_mark_through
                }) {
                    let (original, _) =
                        self.minutes.get(&(symbol, bar.open_time)).ok_or_else(|| {
                            LiveError::frame("protected selected R3 prefix lost its original slot")
                        })?;
                    if original.official.is_some_and(|(old, _)| old != ohlc) {
                        return Err(LiveError::frame(
                            "protected original official mark correction requires reconstruction",
                        ));
                    }
                    return Ok(None);
                }
                let backfill = self
                    .backfill
                    .get(&symbol)
                    .is_some_and(|proof| proof.can_admit(bar.open_time, envelope.received_at));
                if envelope.received_at < close
                    || envelope.received_at > close.checked_add(self.official_window)? && !backfill
                {
                    return Ok(None);
                }
                if self
                    .backfill
                    .get(&symbol)
                    .is_some_and(|proof| !proof.finished)
                    && !backfill
                    && !self
                        .minutes
                        .get(&(symbol, bar.open_time))
                        .is_some_and(|(fact, _)| fact.official.is_some())
                {
                    return Err(LiveError::frame(
                        "mark input lies outside bounded startup window",
                    ));
                }
                let merged =
                    self.merge(symbol, bar.open_time, source, ohlc, envelope.received_at)?;
                if backfill && merged.is_some() {
                    self.backfill
                        .get_mut(&symbol)
                        .ok_or_else(|| {
                            LiveError::frame("mark input lies outside bounded startup window")
                        })?
                        .record(bar.open_time, envelope.received_at)?;
                }
                Ok(merged)
            }
            _ => Ok(None),
        }
    }

    fn observe_sample(
        &mut self,
        symbol: Symbol,
        source: MarkSource,
        at: Ts,
        mark: Px,
        receipt: Ts,
    ) -> Result<Option<(MarkFact, Ts)>, LiveError> {
        let open = Tf::M1.bar_open(at)?;
        let ohlc = MarkOhlc {
            open: mark,
            high: mark,
            low: mark,
            close: mark,
        };
        validate_ohlc(symbol, open, ohlc)?;
        let key = (symbol, source);
        if self
            .reconciled_closed
            .get(&key)
            .is_some_and(|closed| open <= *closed)
        {
            return Ok(None);
        }
        let mut next = self
            .samples
            .get(&key)
            .cloned()
            .unwrap_or_else(|| SampleState {
                builder: MarkMinuteBuilder::new(source),
                last: None,
                latest_receipt: None,
                finalized_through: None,
            });
        if next
            .builder
            .read_interrupted_through()
            .is_some_and(|fence| at <= fence)
        {
            return Ok(None);
        }
        if let Some((last_at, last_mark)) = next.last {
            if at < last_at || at == last_at && mark != last_mark {
                return Err(LiveError::frame(
                    "mark sample correction/out-of-order source time",
                ));
            }
            if at == last_at {
                return Ok(None);
            }
        }
        if next.finalized_through.is_some_and(|done| open <= done) {
            // The original capture builder drops samples of an already closed minute. A
            // later dequeue cannot revise its fact or freshen this decision-side recurrence;
            // the raw Tape record and capture-side late counter already retain the observation.
            // Keep the source-time correction checks above, and the checked snapshot unchanged.
            return Ok(None);
        }
        let previous_open = next.last.map(|(at, _)| Tf::M1.bar_open(at)).transpose()?;
        let dependency_receipt = next.latest_receipt.map_or(receipt, |at| at.max(receipt));
        let row = next.builder.record_sample(at, mark, receipt)?;
        let output = match row {
            Some(row) => {
                if row.available_at_us > receipt.0 {
                    return Err(LiveError::frame(
                        "completed mark minute is after current receipt",
                    ));
                }
                self.merge(
                    symbol,
                    Ts(row.open_time_us),
                    source,
                    MarkOhlc {
                        open: Px(row.open_e8),
                        high: Px(row.high_e8),
                        low: Px(row.low_e8),
                        close: Px(row.close_e8),
                    },
                    dependency_receipt,
                )?
            }
            None => None,
        };
        next.finalized_through = next.builder.read_finalized_through();
        if previous_open.is_some_and(|previous| previous < open) || next.latest_receipt.is_none() {
            next.latest_receipt = Some(receipt);
        } else {
            next.latest_receipt = Some(dependency_receipt);
        }
        next.last = Some((at, mark));
        self.samples.insert(key, next);
        Ok(output)
    }

    /// Finish only received samples after their close/grace; the existing builder discards the
    /// first partial minute. The caller sequences each returned merged revision in this order.
    pub(super) fn close_due(
        &mut self,
        now: Ts,
        grace: Dur,
    ) -> Result<Vec<(Symbol, MarkFact, Ts)>, LiveError> {
        self.close_due_with_ceiling(now, grace, None)
    }
    pub(super) fn close_due_with_ceiling(
        &mut self,
        now: Ts,
        grace: Dur,
        ceiling: Option<Ts>,
    ) -> Result<Vec<(Symbol, MarkFact, Ts)>, LiveError> {
        if grace.0 < 0 {
            return Err(LiveError::frame("negative mark close grace"));
        }
        let keys: Vec<_> = self.samples.keys().copied().collect();
        let mut completed = Vec::new();
        for key @ (symbol, source) in keys {
            let mut next = self
                .samples
                .get(&key)
                .cloned()
                .ok_or_else(|| LiveError::frame("mark sample state disappeared"))?;
            let Some((last_at, _)) = next.last else {
                continue;
            };
            let open = Tf::M1.bar_open(last_at)?;
            if ceiling
                .is_some_and(|ceiling| Tf::M1.bar_close(open).is_ok_and(|close| close > ceiling))
            {
                continue;
            }
            if next.latest_receipt.is_none()
                || next.finalized_through.is_some_and(|done| open <= done)
                || now < Tf::M1.bar_close(open)?.checked_add(grace)?
            {
                continue;
            }
            let available_at = next.latest_receipt.map_or(now, |receipt| receipt.max(now));
            if let Some(row) = next.builder.close_due(now, grace)?
                && let Some((fact, at)) = self.merge(
                    symbol,
                    Ts(row.open_time_us),
                    source,
                    MarkOhlc {
                        open: Px(row.open_e8),
                        high: Px(row.high_e8),
                        low: Px(row.low_e8),
                        close: Px(row.close_e8),
                    },
                    available_at,
                )?
            {
                completed.push((symbol, fact, at));
            }
            next.finalized_through = next.builder.read_finalized_through();
            next.latest_receipt = None;
            self.samples.insert(key, next);
        }
        Ok(completed)
    }

    fn merge(
        &mut self,
        symbol: Symbol,
        open: Ts,
        source: MarkSource,
        ohlc: MarkOhlc,
        receipt: Ts,
    ) -> Result<Option<(MarkFact, Ts)>, LiveError> {
        if self.trimmed_before.is_some_and(|floor| open < floor) {
            return Err(LiveError::frame(
                "mark history predates retained identity window",
            ));
        }
        let key = (symbol, open);
        let known = self.minutes.get(&key);
        let mut fact = known.map(|(fact, _)| *fact).unwrap_or(MarkFact {
            open_time: open,
            ws: None,
            sampled: None,
            official: None,
            last: None,
        });
        let existing = match source {
            MarkSource::MarkWs => fact.ws,
            MarkSource::MarkSampled => fact.sampled,
            MarkSource::MarkOfficial => fact.official.map(|(bar, _)| bar),
            MarkSource::Last1m => {
                return Err(LiveError::frame("S4 belongs to the kernel bar fallback"));
            }
        };
        if let Some(existing) = existing {
            if existing != ohlc {
                return Err(LiveError::frame(
                    "mark source/minute OHLC correction requires reconstruction",
                ));
            }
            return Ok(None);
        }
        // Receive tasks may reach dequeue out of receipt order. The merged body becomes
        // available only at the latest dependency receipt, never at the earlier new slot.
        let available_at = known.map_or(receipt, |(_, latest)| receipt.max(*latest));
        if known.is_none()
            && self
                .minutes
                .range((symbol, Ts(i64::MIN))..=(symbol, Ts(i64::MAX)))
                .count()
                >= self.max_minutes
        {
            return Err(LiveError::frame("mark minute capacity reached"));
        }
        match source {
            MarkSource::MarkWs => fact.ws = Some(ohlc),
            MarkSource::MarkSampled => fact.sampled = Some(ohlc),
            MarkSource::MarkOfficial => fact.official = Some((ohlc, receipt)),
            MarkSource::Last1m => {}
        }
        self.minutes.insert(key, (fact, available_at));
        Ok(Some((fact, available_at)))
    }

    pub(super) fn trim_before(&mut self, open: Ts) {
        let floor = self
            .trimmed_before
            .map_or(open, |previous| previous.max(open));
        self.minutes.retain(|(_, minute), _| *minute >= floor);
        self.trimmed_before = Some(floor);
    }
}

fn validate_ohlc(symbol: Symbol, open: Ts, ohlc: MarkOhlc) -> Result<(), LiveError> {
    Bar::try_from(BarFields {
        series_id: SeriesId {
            venue: Venue::BinanceUm,
            symbol,
            origin: SeriesOrigin::Native,
        },
        tf: Tf::M1,
        open_time: open,
        open: ohlc.open,
        high: ohlc.high,
        low: ohlc.low,
        close: ohlc.close,
        volume: Vol(0),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })?;
    Ok(())
}
