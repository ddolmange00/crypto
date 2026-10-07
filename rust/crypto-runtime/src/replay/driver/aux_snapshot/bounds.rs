//! Aggregate post-decode owner bounds; the enclosing codec independently bounds encoded bytes.
//! Traversal borrows the DTO and performs no serialization or allocation on the success path.
use super::{DriverAuxSnapshot, DumpError, refuse};

fn add_count(total: &mut usize, count: usize) -> Result<(), DumpError> {
    *total = total
        .checked_add(count)
        .ok_or_else(|| refuse("nested allocation count overflow"))?;
    Ok(())
}

impl DriverAuxSnapshot {
    pub(crate) fn allocation_size(&self) -> Result<(usize, usize), DumpError> {
        let mut entries = 0usize;
        let mut strings = 0usize;
        let funding = self.live_funding.budget_usage().map_err(refuse)?;
        add_count(&mut entries, funding.max_entries)?;
        add_count(&mut strings, funding.max_string_bytes)?;
        let positioning = self.live_positioning.budget_usage().map_err(refuse)?;
        add_count(&mut entries, positioning.max_entries)?;
        add_count(&mut strings, positioning.max_string_bytes)?;
        let native_map = self.live_liquidation.budget_usage().map_err(refuse)?;
        add_count(&mut entries, native_map.max_entries)?;
        add_count(&mut strings, native_map.max_string_bytes)?;
        let trade = self.live_trades.budget_usage().map_err(refuse)?;
        add_count(&mut entries, trade.max_entries)?;
        add_count(&mut strings, trade.max_string_bytes)?;
        let aggregator = &self.five.aggregator;
        for count in [
            self.stfs.len(),
            self.recent.len(),
            self.sweeps.sweeps.len(),
            self.five.bars.len(),
            aggregator.derived_tfs.len(),
            aggregator.minutes.len(),
            aggregator.pending.len(),
            aggregator.materialized.len(),
            aggregator.sealed.len(),
            self.outcomes.cards.len(),
            self.outcomes.pending.len(),
            self.btc_out.len(),
            self.fresh.len(),
            self.management_providers.len(),
        ] {
            add_count(&mut entries, count)?;
        }
        for bytes in [
            self.schema.len(),
            self.counts.symbol.len(),
            self.sweeps.schema.len(),
            self.five.schema.len(),
            self.outcomes.schema.len(),
        ] {
            add_count(&mut strings, bytes)?;
        }
        for card in &self.outcomes.cards {
            add_count(&mut strings, card.line.schema.len())?;
            add_count(&mut strings, card.line.card_id.len())?;
        }
        for provider in &self.management_providers {
            add_count(&mut entries, provider.records.len())?;
            for record in &provider.records {
                add_count(&mut entries, record.inputs.len())?;
                add_count(&mut strings, record.legacy_source.len())?;
            }
        }
        if let Some(liquidation) = &self.liquidation {
            add_count(&mut entries, liquidation.accumulators.len())?;
            add_count(&mut strings, liquidation.schema.len())?;
            for accumulator in &liquidation.accumulators {
                add_count(&mut entries, accumulator.long.len())?;
                add_count(&mut entries, accumulator.short.len())?;
            }
        }
        if let Some(context) = &self.evaluated_context {
            add_count(&mut entries, 1)?;
            for present in [
                context.macro_regime.is_some(),
                context.macro_surprise.is_some(),
                context.vol_regime.is_some(),
                context.gamma.is_some(),
                context.cross_venue.is_some(),
                context.text.is_some(),
                context.data_axes.sentiment.is_some(),
                context.data_axes.liquidity.is_some(),
                context.data_axes.cot.is_some(),
                context.data_axes.oi_aggregate.is_some(),
            ] {
                add_count(&mut entries, usize::from(present))?;
            }
            if let Some(liquidation) = &context.liquidation {
                add_count(&mut entries, 1)?;
                add_count(&mut entries, liquidation.buckets.len())?;
            }
        }
        Ok((entries, strings))
    }
}
