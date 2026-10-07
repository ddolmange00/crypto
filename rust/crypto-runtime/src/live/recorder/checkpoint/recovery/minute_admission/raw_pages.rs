//! Original normalized capture pages, bounded by the authenticated Range. No HTTP synthesis.
use super::*;
use crate::kernel::event::{
    EnvelopeFacts, EventPayload, LiquidationFact, MarkOhlc, build_envelope,
};
use crate::live::census::CensusSource;
use crate::live::endpoint::RestEndpoint;
use crate::live::normalize::{KlineBar, MarkKline, MarketPayload, SequencedFrame};
use crypto_data::barrier::ClassifiedEvent;
use crypto_domain::envelope::{EventClass, Provenance};
use crypto_domain::num::{Px, Vol};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};
use serde::Deserialize;
use std::collections::BTreeMap;

#[derive(Deserialize)]
#[serde(tag = "kind", deny_unknown_fields)]
enum RawMinute {
    #[serde(rename = "KLINE_1M")]
    Bar {
        open_time: Ts,
        open_e8: Px,
        high_e8: Px,
        low_e8: Px,
        close_e8: Px,
        volume_e8: Vol,
        quote_volume_e8: Vol,
        trade_count: i64,
        taker_buy_volume_e8: Vol,
        taker_buy_quote_volume_e8: Vol,
        closed: bool,
    },
    #[serde(rename = "MARK_KLINE_1M")]
    Mark {
        open_time: Ts,
        open_e8: Px,
        high_e8: Px,
        low_e8: Px,
        close_e8: Px,
    },
}

pub(super) fn read_original_minute(
    row: &crypto_store::tape::StoredTapeRecord,
) -> Result<Option<SequencedFrame>, RecoveryError> {
    if !matches!(
        row.record.payload.get("kind").and_then(|v| v.as_str()),
        Some("KLINE_1M" | "MARK_KLINE_1M")
    ) {
        return Ok(None);
    }
    let typed = RawMinute::deserialize(&row.record.payload).map_err(lineage)?;
    let (endpoint, class, tf, open, payload) = match typed {
        RawMinute::Bar {
            open_time,
            open_e8,
            high_e8,
            low_e8,
            close_e8,
            volume_e8,
            quote_volume_e8,
            trade_count,
            taker_buy_volume_e8,
            taker_buy_quote_volume_e8,
            closed,
        } => (
            RestEndpoint::Klines1m,
            EventClass::Bar,
            Some(Tf::M1),
            open_time,
            MarketPayload::Kline(KlineBar {
                open_time,
                open: open_e8,
                high: high_e8,
                low: low_e8,
                close: close_e8,
                volume: volume_e8,
                quote_volume: quote_volume_e8,
                trade_count,
                taker_buy_volume: taker_buy_volume_e8,
                taker_buy_quote_volume: taker_buy_quote_volume_e8,
                closed,
            }),
        ),
        RawMinute::Mark {
            open_time,
            open_e8,
            high_e8,
            low_e8,
            close_e8,
        } => (
            RestEndpoint::MarkPriceKlines1m,
            EventClass::Mark,
            None,
            open_time,
            MarketPayload::MarkKline(MarkKline {
                open_time,
                open: open_e8,
                high: high_e8,
                low: low_e8,
                close: close_e8,
            }),
        ),
    };
    let envelope = &row.record.envelope;
    if envelope.venue != crypto_domain::symbol::Venue::BinanceUm
        || envelope.symbol.is_none()
        || envelope.ingest_seq.is_none()
        || envelope.provenance != Provenance::ADirect
        || envelope.source_event_time != Some(open)
        || envelope.venue_seq.is_some()
        || envelope.source_revision != 0
        || envelope.received_at != envelope.available_at
    {
        return Err(lineage("original minute capture identity differs"));
    }
    let frame = SequencedFrame {
        event: ClassifiedEvent {
            envelope: envelope.clone(),
            class,
            tf,
        },
        source: CensusSource::Rest(endpoint),
        payload,
    };
    if crate::live::recorder::tape::build_tape_record(&frame).as_ref() != Some(&row.record) {
        return Err(lineage(
            "original minute capture normalized fields or canonical shape differ",
        ));
    }
    Ok(Some(frame))
}

struct Page {
    current: Vec<SequencedFrame>,
    completed: Vec<Vec<SequencedFrame>>,
    receipt: Ts,
}

pub(super) struct OriginalMinutePages {
    plan: crate::live::ingest::ClosedMinutePlan,
    rows: usize,
    pages: BTreeMap<(u8, Symbol), Page>,
    sequences: BTreeMap<u64, ((u8, Symbol), usize, usize)>,
    max_entries: usize,
}

impl OriginalMinutePages {
    pub(super) fn new(
        plan: crate::live::ingest::ClosedMinutePlan,
        limits: SnapshotLimits,
    ) -> Result<Self, RecoveryError> {
        plan.validate(plan.authorized_at).map_err(lineage)?;
        let rows = usize::try_from((plan.end.0 - plan.start.0) / Dur::MINUTE.0).map_err(lineage)?;
        if rows
            .checked_mul(CORE_SYMBOLS.len() * 2)
            .is_none_or(|count| count > limits.max_entries)
        {
            return Err(lineage(
                "original minute pages exceed declared live entry budget",
            ));
        }
        Ok(Self {
            plan,
            rows,
            pages: BTreeMap::new(),
            sequences: BTreeMap::new(),
            max_entries: limits.max_entries,
        })
    }

    /// Yield one authentic whole first page, never an invented singleton. Repeated polling
    /// pages must retain every normalized source identity; their new receipts remain original.
    pub(super) fn record(
        &mut self,
        frame: SequencedFrame,
    ) -> Result<Option<&[SequencedFrame]>, RecoveryError> {
        let (kind, open) = match (&frame.payload, frame.source) {
            (MarketPayload::Kline(bar), CensusSource::Rest(RestEndpoint::Klines1m))
                if bar.closed =>
            {
                (0, bar.open_time)
            }
            (
                MarketPayload::MarkKline(bar),
                CensusSource::Rest(RestEndpoint::MarkPriceKlines1m),
            ) => (1, bar.open_time),
            _ => return Err(lineage("original page endpoint or closed payload differs")),
        };
        let envelope = &frame.event.envelope;
        let symbol = envelope
            .symbol
            .ok_or_else(|| lineage("original page symbol missing"))?;
        let receipt = envelope.received_at;
        self.plan.validate(receipt).map_err(lineage)?;
        if !CORE_SYMBOLS.contains(&symbol)
            || receipt < self.plan.authorized_at
            || !self.plan.contains(open)
            || open.checked_add(Dur::MINUTE).map_err(lineage)? > receipt
        {
            return Err(lineage(
                "original page precedes permission or has a hole/future minute",
            ));
        }
        let sequence = envelope
            .ingest_seq
            .ok_or_else(|| lineage("original page dequeue missing"))?;
        // One typed row plus one sequence index; all retries share the same declared live budget.
        if self
            .sequences
            .len()
            .checked_add(1)
            .and_then(|n| n.checked_mul(2))
            .and_then(|n| n.checked_add(CORE_SYMBOLS.len() * 2))
            .is_none_or(|n| n > self.max_entries)
            || self.sequences.contains_key(&sequence)
        {
            return Err(lineage(
                "original page sequence repeats or exceeds live proof entry budget",
            ));
        }
        let page = self.pages.entry((kind, symbol)).or_insert_with(|| Page {
            current: Vec::with_capacity(self.rows),
            completed: Vec::new(),
            receipt,
        });
        let offset = page.current.len();
        if offset == 0 {
            if receipt < page.receipt {
                return Err(lineage("repeated page receipt precedes original source"));
            }
            page.receipt = receipt;
        }
        let offset_time = i64::try_from(offset).map_err(lineage)?;
        if receipt != page.receipt
            || open
                != self
                    .plan
                    .start
                    .checked_add(Dur::MINUTE.checked_mul(offset_time).map_err(lineage)?)
                    .map_err(lineage)?
        {
            return Err(lineage(
                "original full page receipt, order or open continuity differs",
            ));
        }
        if page.current.last().is_some_and(|row| {
            row.event
                .envelope
                .ingest_seq
                .is_none_or(|old| old >= sequence)
        }) {
            return Err(lineage("original full page dequeue order changed"));
        }
        if let Some(original) = page.completed.first().and_then(|rows| rows.get(offset))
            && (frame.payload != original.payload
                || frame.source != original.source
                || envelope.payload_hash != original.event.envelope.payload_hash)
        {
            return Err(lineage(
                "repeated original page values or source digest differ",
            ));
        }
        self.sequences
            .insert(sequence, ((kind, symbol), page.completed.len(), offset));
        page.current.push(frame);
        if page.current.len() == self.rows {
            page.completed.push(std::mem::take(&mut page.current));
            return Ok(page.completed.last().map(Vec::as_slice));
        }
        Ok(None)
    }

    pub(super) fn validate_cut(
        &self,
        cut: &crate::decision_tape::PositionedTapeStep,
    ) -> Result<(), RecoveryError> {
        if self.pages.len() != CORE_SYMBOLS.len() * 2
            || self
                .pages
                .values()
                .any(|page| page.completed.is_empty() || !page.current.is_empty())
        {
            return Err(lineage(
                "native startup cut precedes a complete original CORE5 R1/R3 page",
            ));
        }
        for event in &cut.step.batch.events {
            let body = cut
                .step
                .payloads
                .get(&event.event_id)
                .ok_or_else(|| lineage("native cut body missing"))?;
            match body {
                EventPayload::Bar(bar) if self.plan.contains(bar.open_time) => {
                    self.validate_bar(event, bar)?
                }
                EventPayload::Mark(mark)
                    if self.plan.contains(mark.open_time) && mark.official.is_some() =>
                {
                    let symbol = event
                        .symbol
                        .ok_or_else(|| lineage("native official mark symbol missing"))?;
                    let Some((ohlc, receipt)) = mark.official else {
                        return Err(lineage("native official mark receipt missing"));
                    };
                    let original = self.find_original(1, symbol, mark.open_time, receipt)?;
                    let MarketPayload::MarkKline(source) = &original.payload else {
                        return Err(lineage("original R3 payload differs"));
                    };
                    if ohlc
                        != (MarkOhlc {
                            open: source.open,
                            high: source.high,
                            low: source.low,
                            close: source.close,
                        })
                    {
                        return Err(lineage(
                            "native official mark value differs from original whole R3 page",
                        ));
                    }
                    // Merged S1/S2/S3 facts retain the authentic cut's actual allocation;
                    // their envelope is not necessarily the original S3 raw envelope.
                }
                EventPayload::Liquidation(LiquidationFact::Minute { open_time, .. })
                    if self.plan.contains(*open_time) =>
                {
                    self.validate_derived_minute(cut, event, body)?
                }
                _ => {}
            }
        }
        Ok(())
    }

    fn original_by_sequence(
        &self,
        sequence: u64,
        kind: u8,
        symbol: Symbol,
    ) -> Result<&SequencedFrame, RecoveryError> {
        let (key, page, offset) = self
            .sequences
            .get(&sequence)
            .ok_or_else(|| lineage("native minute has no original physical row"))?;
        if *key != (kind, symbol) {
            return Err(lineage(
                "native minute source/symbol differs from original page",
            ));
        }
        self.pages
            .get(key)
            .and_then(|p| p.completed.get(*page))
            .and_then(|p| p.get(*offset))
            .ok_or_else(|| lineage("native minute precedes its complete original page"))
    }

    fn find_original(
        &self,
        kind: u8,
        symbol: Symbol,
        open: Ts,
        receipt: Ts,
    ) -> Result<&SequencedFrame, RecoveryError> {
        if !self.plan.contains(open) {
            return Err(lineage("native minute is outside original Range"));
        }
        let offset =
            usize::try_from((open.0 - self.plan.start.0) / Dur::MINUTE.0).map_err(lineage)?;
        self.pages
            .get(&(kind, symbol))
            .and_then(|page| {
                page.completed.iter().find_map(|rows| {
                    rows.get(offset)
                        .filter(|row| row.event.envelope.received_at == receipt)
                })
            })
            .ok_or_else(|| {
                lineage("native minute lacks original whole-page source and actual receipt")
            })
    }

    fn validate_bar(
        &self,
        event: &crypto_domain::envelope::EventEnvelope,
        bar: &crypto_domain::bar::Bar,
    ) -> Result<(), RecoveryError> {
        let symbol = event
            .symbol
            .ok_or_else(|| lineage("native bar symbol missing"))?;
        let sequence = event
            .ingest_seq
            .ok_or_else(|| lineage("native bar dequeue missing"))?;
        let original = self.original_by_sequence(sequence, 0, symbol)?;
        let raw = &original.event.envelope;
        let MarketPayload::Kline(source) = &original.payload else {
            return Err(lineage("original R1 payload differs"));
        };
        if event.received_at != raw.received_at
            || event.available_at != raw.available_at
            || event.source_event_time != raw.source_event_time
            || event.venue != raw.venue
            || event.symbol != raw.symbol
            || event.provenance != raw.provenance
            || bar.open_time != source.open_time
            || bar.open != source.open
            || bar.high != source.high
            || bar.low != source.low
            || bar.close != source.close
            || bar.volume != source.volume
            || !bar.late
            || bar.tf != Tf::M1
            || bar.series_id.symbol != symbol
            || bar.series_id.venue != raw.venue
            || bar.series_id.origin != crypto_domain::bar::SeriesOrigin::Native
            || !bar.finalized
            || bar.bar_source_revision != 0
        {
            return Err(lineage(
                "native bar body/receipt/dequeue differs from original full R1 page",
            ));
        }
        Ok(())
    }

    fn validate_derived_minute(
        &self,
        cut: &crate::decision_tape::PositionedTapeStep,
        event: &crypto_domain::envelope::EventEnvelope,
        body: &EventPayload,
    ) -> Result<(), RecoveryError> {
        let EventPayload::Liquidation(LiquidationFact::Minute {
            open_time,
            high,
            low,
            volume,
            quote_volume,
            taker_buy_quote,
            received_at,
        }) = body
        else {
            return Err(lineage("native derived minute type differs"));
        };
        let symbol = event
            .symbol
            .ok_or_else(|| lineage("native derived minute symbol missing"))?;
        let original = self.find_original(0, symbol, *open_time, *received_at)?;
        let MarketPayload::Kline(source) = &original.payload else {
            return Err(lineage("derived source is not original R1"));
        };
        let paired=cut.step.batch.events.iter().any(|e|e.symbol==Some(symbol)
            && e.ingest_seq==original.event.envelope.ingest_seq
            && matches!(cut.step.payloads.get(&e.event_id),Some(EventPayload::Bar(bar)) if bar.open_time==*open_time));
        let expected = build_envelope(
            EnvelopeFacts {
                venue: original.event.envelope.venue,
                symbol: Some(symbol),
                source_event_time: Some(*open_time),
                available_at: *received_at,
                ingest_seq: event.ingest_seq,
                provenance: Provenance::ADirect,
            },
            body,
        )
        .map_err(lineage)?;
        if !paired
            || *high != source.high
            || *low != source.low
            || *volume != source.volume
            || *quote_volume != source.quote_volume
            || *taker_buy_quote != source.taker_buy_quote_volume
            || event.ingest_seq.is_none()
            || expected != *event
        {
            return Err(lineage(
                "native derived minute lacks exact original R1 value/receipt and actual typed allocation",
            ));
        }
        Ok(())
    }
}
