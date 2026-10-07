//! Original settled rates: economic close controls admission, receipt controls identity retention.
use super::*;
use crypto_domain::symbol::CORE_SYMBOLS;

pub(super) fn validate_repeat(old: &FundingFact, new: &FundingFact) -> Result<(), LiveError> {
    if old.funding_time != new.funding_time || old.rate != new.rate || old.interval != new.interval
    {
        return Err(LiveError::frame("confirmed funding identity changed"));
    }
    if new.received_at < old.received_at {
        return Err(LiveError::frame("confirmed funding receipt regressed"));
    }
    Ok(())
}

impl DecisionInputs {
    pub(super) fn observe_funding(
        &mut self,
        frame: &SequencedFrame,
        fact: FundingFact,
    ) -> Result<(), LiveError> {
        let original = &frame.event.envelope;
        let symbol = original
            .symbol
            .ok_or_else(|| LiveError::frame("funding symbol missing"))?;
        if !CORE_SYMBOLS.contains(&symbol)
            || original.source_event_time != Some(fact.funding_time)
            || original.stream.as_str() != "R4"
            || frame.event.class != crypto_domain::envelope::EventClass::Deriv
            || frame.event.tf.is_some()
            || original.venue_seq.is_some()
            || original.source_revision != 0
            || original.schema_version != crate::live::normalize::LIVE_ENVELOPE_SCHEMA_VERSION
        {
            return Err(LiveError::frame("funding source differs"));
        }
        let close = fact.economic_close().map_err(LiveError::frame)?;
        let available_at = fact.availability().map_err(LiveError::frame)?;
        let facts = EnvelopeFacts {
            venue: original.venue,
            symbol: Some(symbol),
            source_event_time: original.source_event_time,
            available_at,
            ingest_seq: original.ingest_seq,
            provenance: original.provenance,
        };
        let body = EventPayload::Funding(fact);
        fact.validate(&build_envelope(facts, &body)?, available_at)
            .map_err(LiveError::frame)?;
        let key = (symbol, fact.funding_time);
        if let Some(old) = self.funding.get(&key) {
            return validate_repeat(old, &fact);
        }
        if self.funding.len() >= self.policy.max_pending_events {
            return Err(LiveError::frame("funding identity capacity reached"));
        }
        // Delayed settlements can be older than the bar retention floor or seed. Their actual
        // receipt still admits them only in a future cut; the economic owner prevents rebooking.
        self.append_pending(facts, body, close)?;
        self.funding.insert(key, fact);
        Ok(())
    }

    pub(super) fn retain_funding(&mut self, keep: Ts) {
        let pending: std::collections::BTreeSet<_> = self
            .pending
            .iter()
            .filter_map(|p| {
                if let EventPayload::Funding(fact) = &p.body {
                    p.facts.symbol.map(|symbol| (symbol, fact.funding_time))
                } else {
                    None
                }
            })
            .collect();
        self.funding
            .retain(|key, fact| fact.received_at >= keep || pending.contains(key));
    }
}
