//! Exact accepted R1/R12/R13 source facts for the existing pure liquidation map.
use super::super::context::ContextRow;
use super::*;

pub(super) fn validate_repeat(
    old: &LiquidationFact,
    new: &LiquidationFact,
) -> Result<(), LiveError> {
    if !old.same_value(*new)
        || new.received_at() < old.received_at()
        || new.availability().map_err(LiveError::frame)?
            < old.availability().map_err(LiveError::frame)?
    {
        return Err(LiveError::frame(
            "confirmed liquidation source identity changed",
        ));
    }
    Ok(())
}

impl DecisionInputs {
    pub(super) fn observe_liquidation_context(
        &mut self,
        row: &ContextRow,
        receipt: Ts,
        sequence: u64,
    ) -> Result<(), LiveError> {
        let (symbol, fact) = match row {
            ContextRow::OpenInterestHist(symbol, row) => (
                *symbol,
                LiquidationFact::OpenInterest {
                    snapshot_at: Ts(row.open_time_us),
                    open_interest: crypto_domain::num::Vol(row.sum_open_interest_e8),
                    received_at: receipt,
                },
            ),
            ContextRow::HlAssetCtx(symbol, row) => (
                *symbol,
                LiquidationFact::Hyperliquid {
                    open_time: Ts(row.open_time_us),
                    sample_time: Ts(row.sample_time_us),
                    open_interest: crypto_domain::num::Vol(row.open_interest_e8),
                    max_leverage: u32::try_from(row.max_leverage)
                        .map_err(|_| LiveError::frame("negative venue leverage"))?,
                    available_at: Ts(row.available_at_us),
                },
            ),
            _ => return Ok(()),
        };
        self.observe_liquidation(symbol, fact, sequence)
    }

    pub(super) fn observe_liquidation(
        &mut self,
        symbol: Symbol,
        fact: LiquidationFact,
        sequence: u64,
    ) -> Result<(), LiveError> {
        let available_at = fact.availability().map_err(LiveError::frame)?;
        let facts = EnvelopeFacts {
            venue: fact.venue(),
            symbol: Some(symbol),
            source_event_time: Some(fact.source_time()),
            available_at,
            ingest_seq: Some(sequence),
            provenance: Provenance::ADirect,
        };
        let body = EventPayload::Liquidation(fact);
        fact.validate(&build_envelope(facts, &body)?, available_at)
            .map_err(LiveError::frame)?;
        let (kind, time) = fact.key();
        let key = (symbol, kind, time);
        if let Some(old) = self.liquidation.get(&key) {
            return validate_repeat(old, &fact);
        }
        if self.liquidation.len() >= self.policy.max_pending_events {
            return Err(LiveError::frame("liquidation source capacity reached"));
        }
        self.append_pending(
            facts,
            body,
            fact.economic_close().map_err(LiveError::frame)?,
        )?;
        self.liquidation.insert(key, fact);
        Ok(())
    }

    pub(super) fn retain_liquidation(&mut self, keep: Ts) {
        self.liquidation.retain(|key,fact| fact.received_at() >= keep || self.pending.iter().any(|p| {
            matches!(p.body,EventPayload::Liquidation(f) if p.facts.symbol==Some(key.0) && f.key()==(key.1,key.2))
        }));
    }
}
