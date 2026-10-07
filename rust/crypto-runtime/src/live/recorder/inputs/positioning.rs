//! Completed R12 rows from the single recorder join; no second ratio assembler.
use super::super::context::ContextRow;
use super::*;

pub(super) fn validate_repeat(
    old: &PositioningFact,
    new: &PositioningFact,
) -> Result<(), LiveError> {
    if old.snapshot_at != new.snapshot_at
        || old.crowd != new.crowd
        || old.top != new.top
        || new.received_at < old.received_at
    {
        return Err(LiveError::frame("confirmed positioning identity changed"));
    }
    Ok(())
}

impl DecisionInputs {
    pub(super) fn observe_positioning(
        &mut self,
        row: &ContextRow,
        receipt: Ts,
        sequence: u64,
    ) -> Result<(), LiveError> {
        let ContextRow::Positioning(symbol, row) = row else {
            return Ok(());
        };
        let fact = PositioningFact {
            snapshot_at: Ts(row.open_time_us),
            crowd: crypto_domain::num::Rate(row.global_long_short_ratio_e8),
            top: crypto_domain::num::Rate(row.top_position_long_short_ratio_e8),
            received_at: receipt,
        };
        let available_at = fact.availability().map_err(LiveError::frame)?;
        let facts = EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(*symbol),
            source_event_time: Some(fact.snapshot_at),
            available_at,
            ingest_seq: Some(sequence),
            provenance: Provenance::ADirect,
        };
        let body = EventPayload::Positioning(fact);
        fact.validate(&build_envelope(facts, &body)?, available_at)
            .map_err(LiveError::frame)?;
        if row.revision != 0 || row.available_at_us != available_at.0 {
            return Err(LiveError::frame(
                "joined positioning row availability differs",
            ));
        }
        let key = (*symbol, fact.snapshot_at);
        if let Some(old) = self.positioning.get(&key) {
            return validate_repeat(old, &fact);
        }
        if self.positioning.len() >= self.policy.max_pending_events {
            return Err(LiveError::frame("positioning identity capacity reached"));
        }
        self.append_pending(
            facts,
            body,
            fact.economic_close().map_err(LiveError::frame)?,
        )?;
        self.positioning.insert(key, fact);
        Ok(())
    }

    pub(super) fn retain_positioning(&mut self, keep: Ts) {
        self.positioning.retain(|key, fact| fact.received_at >= keep || self.pending.iter().any(|p| {
            matches!(&p.body, EventPayload::Positioning(f) if p.facts.symbol == Some(key.0) && f.snapshot_at == key.1)
        }));
    }
}
