//! Immutable inputs bound from actual loaded semantic state, not declared artifact hashes.
//! Rows remain borrowed; at most 1024 lightweight row references/projections are encoded per
//! chunk. Future rows and physical order participate because later steps may read them.
use super::{
    ContextPolicy, ContextSeries, CrossVenueContext, MacroContext, OptionsContext, TextContext,
};
use crypto_domain::canonical::TaggedHasher;
use crypto_domain::error::ContractError;
use crypto_domain::ids::{Digest32, canonical_digest, encode_u64_id};
use crypto_scenario::micro::TapeMinute;
use serde::{Deserialize, Serialize};

const CHUNK_ROWS: usize = 1024;

pub(crate) struct SemanticHasher(TaggedHasher);
impl SemanticHasher {
    pub(crate) fn new(tag: &'static str) -> Self {
        Self(TaggedHasher::new(tag))
    }

    pub(crate) fn value<T: Serialize>(&mut self, value: &T) -> Result<(), ContractError> {
        let digest = canonical_digest("crypto.v3.ContextSemanticChunk.v1", value)?;
        self.0.update(&digest.0);
        Ok(())
    }

    pub(crate) fn rows<T: Serialize>(
        &mut self,
        label: &str,
        rows: impl IntoIterator<Item = T>,
    ) -> Result<(), ContractError> {
        self.value(&("begin", label))?;
        let mut rows = rows.into_iter();
        let mut count = 0usize;
        loop {
            let chunk: Vec<T> = rows.by_ref().take(CHUNK_ROWS).collect();
            if chunk.is_empty() {
                break;
            }
            count = count
                .checked_add(chunk.len())
                .ok_or(ContractError::Invariant {
                    object: "ContextSnapshotIdentity",
                    rule: "row count overflow",
                })?;
            self.value(&chunk)?;
        }
        self.value(&("end", label, count))
    }

    pub(crate) fn finish(self) -> Digest32 {
        Digest32(self.0.finalize())
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AuxContextSnapshotIdentity {
    pub schema: String,
    pub macro_context: Digest32,
    pub text_context: Digest32,
    pub options_context: Digest32,
    pub cross_venue_context: Digest32,
}
impl AuxContextSnapshotIdentity {
    pub fn capture(
        macro_context: &MacroContext,
        text_context: &TextContext,
        options_context: &OptionsContext,
        cross_venue_context: &CrossVenueContext,
    ) -> Result<Self, ContractError> {
        Ok(Self {
            schema: "crypto.v3.AuxContextSnapshotIdentity.v1".into(),
            macro_context: macro_context.capture_snapshot_identity()?,
            text_context: text_context.capture_snapshot_identity()?,
            options_context: options_context.capture_snapshot_identity()?,
            cross_venue_context: cross_venue_context.capture_snapshot_identity()?,
        })
    }
}

impl ContextSeries {
    pub fn capture_snapshot_identity(&self) -> Result<Digest32, ContractError> {
        let mut hash = SemanticHasher::new("crypto.v3.ContextSeriesSemantic.v1");
        let policy = ContextPolicy::INITIAL;
        hash.value(&(
            policy.warmup,
            policy.funding_grace,
            policy.positioning_max_age,
            policy.crowd_window,
            policy.flow_bars,
            policy.z_min_samples,
            crypto_data::barrier::BarrierPolicy::INITIAL.barrier_timeout,
        ))?;
        let evidence = crypto_scenario::evidence::EvidencePolicy::INITIAL;
        hash.value(&(
            encode_u64_id(evidence.rf3_z_threshold_f64.to_bits()),
            encode_u64_id(evidence.rf3_flow_flip_z_f64.to_bits()),
            evidence.rf4_funding_extreme,
            evidence.rf6_funding_flat,
            evidence.rf6_lsr_long_extreme,
            evidence.rf6_lsr_short_extreme,
        ))?;
        let micro = crypto_scenario::micro::MicroPolicy::v3_initial();
        hash.value(&(
            micro.flow_window_1m,
            micro.recent_window_1m,
            micro.taker_dominance,
            micro.absorption_ratio,
            micro.reload_consumed_ratio,
            micro.reload_refill_ratio,
        ))?;
        hash.rows(
            "trades",
            self.trades.iter().map(|row| {
                let stats = match row.tape {
                    TapeMinute::Gapped => None,
                    TapeMinute::Complete(stats) => Some((
                        stats.taker_buy,
                        stats.taker_sell,
                        stats
                            .agg_ids
                            .map(|ids| (encode_u64_id(ids.first), encode_u64_id(ids.last))),
                    )),
                };
                (row.open_time, row.available_at, stats)
            }),
        )?;
        hash.rows("trade_coverage", &self.trade_coverage)?;
        hash.rows(
            "funding",
            self.funding
                .iter()
                .map(|row| (row.funding_time, row.admitted_at, row.interval, row.rate)),
        )?;
        hash.rows("funding_coverage", &self.funding_coverage)?;
        hash.rows(
            "positioning",
            self.positioning
                .iter()
                .map(|row| (row.snapshot_at, row.admitted_at, row.crowd, row.top)),
        )?;
        hash.rows("positioning_coverage", &self.positioning_coverage)?;
        hash.value(&self.liquidation.is_some())?;
        if let Some(liquidation) = &self.liquidation {
            hash.value(&(
                liquidation.data_start,
                crypto_map::liquidation::LiqMapPolicy::INITIAL,
            ))?;
            for symbol in crypto_domain::symbol::CORE_SYMBOLS {
                hash.value(&(
                    symbol,
                    crypto_map::liquidation::policy::binance_mmr_ppm(symbol),
                ))?;
                hash.rows(
                    "leverage_tiers",
                    crypto_map::liquidation::policy::leverage_tiers(symbol)
                        .iter()
                        .map(|tier| (tier.leverage, tier.weight_ppm)),
                )?;
            }
            hash.rows("liq_minutes", &liquidation.inputs.minutes)?;
            hash.rows("liq_oi", &liquidation.inputs.oi)?;
            hash.rows("liq_top", &liquidation.inputs.top)?;
            hash.rows("liq_hyperliquid", &liquidation.inputs.hyperliquid)?;
        }
        Ok(hash.finish())
    }
}
