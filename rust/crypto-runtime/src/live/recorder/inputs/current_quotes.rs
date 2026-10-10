//! Ephemeral CORE5 quote candidates. Only selected, fresh inputs enter the durable native cut.
//! After restart these caches are empty; persisted decisions are recovered from Tape.
use super::*;
use crate::kernel::{
    Kernel,
    position_resume::{CurrentMark, CurrentTrade, QuoteExecution, QuoteExecutionKind},
};
use crate::live::recorder::{core::RecorderCore, decision_sink::DecisionCutSink};
use crate::replay::market_input::TradeFact;
use crypto_shadow::protection::JudgeBasis;

#[derive(Default)]
pub(super) struct CurrentQuoteInputs {
    marks: BTreeMap<Symbol, (CurrentMark, Ts)>,
    trades: BTreeMap<Symbol, TradeFact>,
}

impl CurrentQuoteInputs {
    pub(super) fn observe(&mut self, frame: &SequencedFrame) {
        let envelope = &frame.event.envelope;
        let Some(symbol) = envelope
            .symbol
            .filter(|symbol| CORE_SYMBOLS.contains(symbol))
        else {
            return;
        };
        match &frame.payload {
            MarketPayload::MarkSample(sample) => {
                let source_at = envelope.source_event_time.unwrap_or(envelope.received_at);
                if source_at > envelope.received_at
                    || self
                        .marks
                        .get(&symbol)
                        .is_some_and(|(old, _)| old.source_at > source_at)
                {
                    return;
                }
                let basis = if matches!(
                    frame.source,
                    CensusSource::Ws(crate::live::endpoint::WsStreamKind::MarkPrice1s)
                ) {
                    JudgeBasis::MarkWs
                } else {
                    JudgeBasis::MarkSampled
                };
                self.marks.insert(
                    symbol,
                    (
                        CurrentMark {
                            symbol,
                            price: sample.mark,
                            source_at,
                            basis,
                        },
                        envelope.received_at,
                    ),
                );
            }
            MarketPayload::AggTrade(trade) => {
                let source_event_time = envelope.source_event_time.unwrap_or(trade.trade_time);
                if trade.trade_time > source_event_time
                    || source_event_time > envelope.received_at
                    || self
                        .trades
                        .get(&symbol)
                        .is_some_and(|old| old.trade_time > trade.trade_time)
                {
                    return;
                }
                self.trades.insert(
                    symbol,
                    TradeFact {
                        agg_trade_id: trade.id,
                        price: trade.px,
                        qty: trade.qty,
                        buyer_is_maker: trade.buyer_is_maker,
                        trade_time: trade.trade_time,
                        source_event_time,
                        received_at: envelope.received_at,
                        baseline: false,
                        sync: envelope.quality,
                    },
                );
            }
            _ => {}
        }
    }
}

impl DecisionInputs {
    pub(in crate::live::recorder) fn take_current_quotes(
        &mut self,
        at: Ts,
        age: Dur,
    ) -> (Vec<CurrentMark>, Vec<(Symbol, TradeFact)>) {
        let fresh = |source: Ts, receipt: Ts| {
            source <= receipt
                && receipt <= at
                && at.0.saturating_sub(source.0) <= age.0
                && at.0.saturating_sub(receipt.0) <= age.0
        };
        let marks = std::mem::take(&mut self.current_quotes.marks)
            .into_values()
            .filter_map(|(mark, receipt)| fresh(mark.source_at, receipt).then_some(mark))
            .collect();
        let trades = std::mem::take(&mut self.current_quotes.trades)
            .into_iter()
            .filter(|(_, trade)| fresh(trade.trade_time, trade.received_at))
            .collect();
        (marks, trades)
    }

    pub(in crate::live::recorder) fn prepare_with_current_quotes(
        &mut self,
        kernel: &Kernel<'_>,
        core: &mut RecorderCore,
        sink: &mut dyn DecisionCutSink,
        at: Ts,
    ) -> Result<Option<TapeStep>, LiveError> {
        let analysis = self.prepare(at)?;
        let full = analysis.is_some();
        let (marks, trades) =
            self.take_current_quotes(at, core.census().policy().transport.rest_timeout);
        let marks: Vec<_> = marks
            .into_iter()
            .filter(|mark| {
                kernel
                    .state()
                    .campaigns
                    .values()
                    .any(|c| c.symbol == mark.symbol && c.inventory().0 > 0)
            })
            .collect();
        let mut step = match analysis {
            Some(step) => step,
            None => self.prepare_current_controls(at)?,
        };
        let flatten = kernel.state().authority.mode == crypto_domain::authority::KillMode::Flatten
            || step.payloads.values().any(|body| {
                matches!(body, EventPayload::Operator(command)
                if command.command == crypto_domain::authority::OperatorCommandKind::KillFlatten)
            });
        let mut events = step
            .batch
            .events
            .iter()
            .map(|envelope| {
                let body = &step.payloads[&envelope.event_id];
                ClassifiedEvent {
                    envelope: envelope.clone(),
                    class: body.class(),
                    tf: body.tf(),
                }
            })
            .collect::<Vec<_>>();
        let mut admitted = Vec::new();
        for (symbol, fact) in trades {
            let active = kernel
                .state()
                .exits
                .iter()
                .any(|exit| exit.symbol == symbol)
                || (flatten
                    && kernel
                        .state()
                        .campaigns
                        .values()
                        .any(|c| c.symbol == symbol && c.inventory().0 > 0));
            if !active {
                continue;
            }
            let body = EventPayload::Trade(fact);
            let envelope = build_envelope(
                EnvelopeFacts {
                    venue: Venue::BinanceUm,
                    symbol: Some(symbol),
                    source_event_time: Some(fact.source_event_time),
                    available_at: fact.received_at,
                    ingest_seq: Some(core.reserve_input_sequence(1, at, sink)?),
                    provenance: Provenance::ADirect,
                },
                &body,
            )?;
            events.push(ClassifiedEvent {
                envelope: envelope.clone(),
                class: body.class(),
                tf: None,
            });
            step.payloads.insert(envelope.event_id, body);
            admitted.push(CurrentTrade {
                symbol,
                price: fact.price,
                source_at: fact.trade_time,
            });
        }
        if !full && events.is_empty() && marks.is_empty() && admitted.is_empty() {
            return Ok(None);
        }
        step.batch = build_step_batch(step.batch.barrier.clone(), events)
            .map_err(|error| LiveError::frame(error.to_string()))?;
        // Plain minute replay keeps the exact legacy encoding and economics.
        if !full || !marks.is_empty() || !admitted.is_empty() {
            step.execution = Some(QuoteExecution {
                kind: if full {
                    QuoteExecutionKind::Analysis
                } else {
                    QuoteExecutionKind::Quotes
                },
                marks,
                trades: admitted,
            });
        }
        Ok(Some(step))
    }

    fn prepare_current_controls(&self, at: Ts) -> Result<TapeStep, LiveError> {
        let mut payloads = StepPayloads::new();
        let mut events = Vec::new();
        for pending in self.pending.iter().filter(|pending| {
            pending.facts.available_at <= at
                && matches!(
                    pending.body,
                    EventPayload::Operator(_)
                        | EventPayload::InboxAvailability(_)
                        | EventPayload::PackageActivation(_)
                        | EventPayload::RetentionAudit(_)
                        | EventPayload::Capability(_)
                )
        }) {
            let body = pending.body.clone();
            let envelope = build_envelope(pending.facts, &body)?;
            events.push(ClassifiedEvent {
                envelope: envelope.clone(),
                class: body.class(),
                tf: None,
            });
            payloads.insert(envelope.event_id, body);
        }
        let barrier = BarrierClosed::try_from(BarrierClosedFields {
            boundary: Tf::M1.bar_open(at)?,
            present_mask: Default::default(),
            closed_at: at,
        })?;
        Ok(TapeStep {
            batch: build_step_batch(barrier, events)
                .map_err(|error| LiveError::frame(error.to_string()))?,
            payloads,
            execution: None,
        })
    }

    pub(in crate::live::recorder) fn commit_current_controls(&mut self, step: &TapeStep) {
        let consumed: std::collections::BTreeSet<_> = step
            .batch
            .events
            .iter()
            .filter_map(|event| event.ingest_seq)
            .collect();
        self.pending.retain(|pending| {
            pending
                .facts
                .ingest_seq
                .is_none_or(|seq| !consumed.contains(&seq))
        });
        self.bytes = self.pending.iter().map(|pending| pending.bytes).sum();
    }
}
