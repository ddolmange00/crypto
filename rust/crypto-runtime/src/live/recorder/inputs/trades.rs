//! The accepted original TradeMinuteBuilder owner; never assemble another minute here.
use super::*;
use crate::kernel::event::{TradeMinuteIds, TradeMinuteStatsFact};
use crate::live::rollup::TradeMinute;

pub(super) fn validate_repeat(
    old: &TradeMinuteFact,
    new: &TradeMinuteFact,
) -> Result<(), LiveError> {
    if !old.same_value(*new) || new.available_at < old.available_at {
        return Err(LiveError::frame("confirmed sealed trade minute changed"));
    }
    Ok(())
}
impl DecisionInputs {
    fn trade_facts(symbol: Symbol, fact: TradeMinuteFact, sequence: u64) -> EnvelopeFacts {
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(symbol),
            source_event_time: Some(fact.open_time),
            available_at: fact.available_at,
            ingest_seq: Some(sequence),
            provenance: Provenance::ADirect,
        }
    }
    pub(super) fn observe_sealed_trade_minute(
        &mut self,
        symbol: Symbol,
        minute: &TradeMinute,
        sequence: u64,
    ) -> Result<(), LiveError> {
        // Reuse the Store row validator for count/CVD/id/volume identity before native adoption.
        super::super::samples::build_trade_row(minute)?;
        let fact = TradeMinuteFact {
            open_time: minute.open_time,
            available_at: minute.available_at,
            stats: Some(TradeMinuteStatsFact {
                taker_buy: minute.taker_buy_volume,
                taker_sell: minute.taker_sell_volume,
                agg_ids: (minute.agg_trade_count != 0).then_some(TradeMinuteIds {
                    first: minute.first_id,
                    last: minute.last_id,
                }),
            }),
        };
        let facts = Self::trade_facts(symbol, fact, sequence);
        let body = EventPayload::TradeMinute(fact);
        fact.validate(&build_envelope(facts, &body)?, fact.available_at)
            .map_err(LiveError::frame)?;
        let key = (symbol, fact.open_time);
        if let Some(old) = self.trade_minutes.get(&key) {
            return validate_repeat(old, &fact);
        }
        if self.trade_minutes.len() >= self.policy.max_pending_events {
            return Err(LiveError::frame("trade minute source capacity reached"));
        }
        self.append_pending(
            facts,
            body,
            fact.economic_close().map_err(LiveError::frame)?,
        )?;
        self.trade_minutes.insert(key, fact);
        Ok(())
    }
    pub(super) fn retain_trade_minutes(&mut self, keep: Ts) {
        self.trade_minutes.retain(|key,fact|fact.available_at >= keep || self.pending.iter().any(|p|matches!(p.body,EventPayload::TradeMinute(f) if p.facts.symbol == Some(key.0) && f.open_time == key.1)));
    }
    pub(super) fn capture_trade_sources(&self) -> Vec<(Symbol, TradeMinuteFact)> {
        self.trade_minutes
            .iter()
            .map(|(&(symbol, _), &fact)| (symbol, fact))
            .collect()
    }
    pub(super) fn restore_trade_sources(
        &mut self,
        rows: Vec<(Symbol, TradeMinuteFact)>,
        pending: &[PendingInputSnapshot],
        at: Ts,
        keep: Ts,
    ) -> Result<(), LiveError> {
        if rows.len() > self.policy.max_pending_events {
            return Err(LiveError::frame("trade source snapshot capacity exceeded"));
        }
        let mut previous = None;
        for (symbol, fact) in rows {
            let key = (symbol, fact.open_time);
            if previous.is_some_and(|old| key <= old)
                || fact.available_at < keep
                    && !pending.iter().any(|p| {
                        p.envelope.symbol == Some(symbol)
                            && p.body == EventPayload::TradeMinute(fact)
                    })
            {
                return Err(LiveError::frame(
                    "trade source snapshot order/retention differs",
                ));
            }
            let facts = Self::trade_facts(symbol, fact, 0);
            fact.validate(
                &build_envelope(facts, &EventPayload::TradeMinute(fact))?,
                at,
            )
            .map_err(LiveError::frame)?;
            self.trade_minutes.insert(key, fact);
            previous = Some(key);
        }
        Ok(())
    }
    pub(super) fn validate_pending_trade(
        &self,
        pending: &PendingInputSnapshot,
        fact: TradeMinuteFact,
        at: Ts,
    ) -> Result<(), LiveError> {
        fact.validate(&pending.envelope, at)
            .map_err(LiveError::frame)?;
        let symbol = pending
            .envelope
            .symbol
            .ok_or_else(|| LiveError::frame("trade pending symbol absent"))?;
        if pending.close != fact.economic_close().map_err(LiveError::frame)?
            || self.trade_minutes.get(&(symbol, fact.open_time)) != Some(&fact)
        {
            return Err(LiveError::frame("trade pending source owner differs"));
        }
        Ok(())
    }
}
