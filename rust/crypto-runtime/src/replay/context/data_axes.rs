//! I47 slow inputs share the existing run-level macro transport; OI shares cross-venue.
//! This keeps one KernelConfig path and never changes calendar/risk/management inputs.
use super::{
    ContextSwitches, cot_ctx::CotContext, liquidity_ctx::LiquidityContext,
    sentiment_ctx::SentimentContext,
};
use crate::replay::ReplayError;
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_scenario::cot_ctx::CotPolicy;
use crypto_scenario::data_axes::DataAxisReadings;
use crypto_scenario::liquidity_ctx::LiquidityPolicy;
use crypto_scenario::sentiment_ctx::SentimentPolicy;
use serde::Serialize;
use std::path::Path;

/// Explicit replay selection; no environment switches, all default OFF.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct DataAxisSwitches {
    pub sentiment: bool,
    pub liquidity: bool,
    pub cot: bool,
    pub oi_aggregate: bool,
}
impl DataAxisSwitches {
    pub fn from_providers(
        providers: impl IntoIterator<Item = crypto_scenario::evidence::EvidenceProvider>,
    ) -> Self {
        let mut switches = Self::default();
        for provider in providers {
            use crypto_scenario::evidence::EvidenceProvider as P;
            match provider {
                P::FearGreed => switches.sentiment = true,
                P::StablecoinLiquidity => switches.liquidity = true,
                P::CotPositioning => switches.cot = true,
                P::OiAggregateFunding => switches.oi_aggregate = true,
                _ => {}
            }
        }
        switches
    }
    pub fn apply(self, context: &mut ContextSwitches) {
        context.sentiment = self.sentiment;
        context.liquidity = self.liquidity;
        context.cot = self.cot;
        context.oi_aggregate = self.oi_aggregate;
    }
    pub fn is_any_on(self) -> bool {
        self.sentiment || self.liquidity || self.cot || self.oi_aggregate
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct SlowDataContext {
    pub sentiment: Option<SentimentContext>,
    pub liquidity: Option<LiquidityContext>,
    pub cot: Option<CotContext>,
}
#[derive(Debug, Clone, Serialize)]
pub struct SlowDataIdentity {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sentiment: Option<(String, SentimentPolicy)>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub liquidity: Option<(String, LiquidityPolicy)>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cot: Option<(Vec<String>, CotPolicy)>,
}
impl SlowDataContext {
    pub const EMPTY: Self = Self {
        sentiment: None,
        liquidity: None,
        cot: None,
    };
    pub fn load(root: &Path, switches: ContextSwitches, end: i64) -> Result<Self, ReplayError> {
        Self::load_for_symbols(root, switches, end, &crypto_domain::symbol::CORE_SYMBOLS)
    }
    pub fn load_for_symbols(
        root: &Path,
        switches: ContextSwitches,
        end: i64,
        symbols: &[Symbol],
    ) -> Result<Self, ReplayError> {
        Ok(Self {
            sentiment: switches
                .sentiment
                .then(|| SentimentContext::load(root, end))
                .transpose()?,
            liquidity: switches
                .liquidity
                .then(|| LiquidityContext::load(root, end))
                .transpose()?,
            cot: switches
                .cot
                .then(|| CotContext::load_for_symbols(root, end, symbols))
                .transpose()?,
        })
    }
    /// Diagnostic/test accessor of what was loaded. Decision code must consume the axes through
    /// `read_data_axes`, which re-applies the run's switches (an OFF axis is never loaded, so this
    /// returns `None` for it, but only the switch-gated path is the contract).
    pub fn read(&self, symbol: Symbol, at: Ts) -> DataAxisReadings {
        DataAxisReadings {
            sentiment: self.sentiment.as_ref().and_then(|c| c.read(at)),
            liquidity: self.liquidity.as_ref().and_then(|c| c.read(at)),
            cot: self.cot.as_ref().and_then(|c| c.read(symbol, at)),
            oi_aggregate: None,
            package_evidence: None,
        }
    }
    pub fn identity(&self) -> Option<SlowDataIdentity> {
        if self == &Self::EMPTY {
            return None;
        }
        Some(SlowDataIdentity {
            sentiment: self
                .sentiment
                .as_ref()
                .map(|c| (c.digest.to_hex(), SentimentPolicy::INITIAL)),
            liquidity: self
                .liquidity
                .as_ref()
                .map(|c| (c.digest.to_hex(), LiquidityPolicy::INITIAL)),
            cot: self.cot.as_ref().map(|c| (c.digests(), CotPolicy::INITIAL)),
        })
    }
}

/// Actual book-step consumer: disabled axes never read even an already loaded transport.
pub fn read_data_axes(
    slow: &SlowDataContext,
    oi: Option<&super::oi_aggregate_ctx::OiAggregateContext>,
    switches: ContextSwitches,
    symbol: Symbol,
    at: Ts,
) -> DataAxisReadings {
    use crypto_scenario::data_axes::{AxisAssessment as A, AxisUnknownReason as U};
    use crypto_scenario::evidence::context::PackageEvidenceFrame;
    if !switches.sentiment && !switches.liquidity && !switches.cot && !switches.oi_aggregate {
        return DataAxisReadings::default();
    }
    let selected = |on: bool, loaded: Option<A>| {
        if !on {
            A::unavailable(U::Disabled)
        } else {
            loaded.unwrap_or_else(|| A::unavailable(U::Missing))
        }
    };
    let frame = PackageEvidenceFrame {
        assessed_at: at,
        sentiment: selected(
            switches.sentiment,
            switches
                .sentiment
                .then(|| {
                    slow.sentiment.as_ref().map(|c| {
                        crypto_scenario::sentiment_ctx::assess_sentiment(
                            &c.rows,
                            at,
                            &SentimentPolicy::INITIAL,
                        )
                    })
                })
                .flatten(),
        ),
        liquidity: selected(
            switches.liquidity,
            switches
                .liquidity
                .then(|| {
                    slow.liquidity.as_ref().map(|c| {
                        crypto_scenario::liquidity_ctx::assess_liquidity(
                            &c.rows,
                            at,
                            &LiquidityPolicy::INITIAL,
                        )
                    })
                })
                .flatten(),
        ),
        cot: if switches.cot && !matches!(symbol, Symbol::BTC | Symbol::ETH) {
            A::unavailable(U::StructuralMissing)
        } else {
            selected(
                switches.cot,
                switches
                    .cot
                    .then(|| {
                        slow.cot
                            .as_ref()
                            .and_then(|c| c.series.get(&symbol))
                            .map(|s| {
                                crypto_scenario::cot_ctx::assess_cot(
                                    &s.rows,
                                    at,
                                    &CotPolicy::INITIAL,
                                )
                            })
                    })
                    .flatten(),
            )
        },
        oi_aggregate: selected(
            switches.oi_aggregate,
            switches
                .oi_aggregate
                .then(|| {
                    oi.and_then(|c| c.series.get(&symbol)).map(|s| {
                        crypto_scenario::oi_aggregate_ctx::assess_oi_aggregate(
                            &s.rows,
                            at,
                            &crypto_scenario::oi_aggregate_ctx::OiAggregatePolicy::INITIAL,
                        )
                    })
                })
                .flatten(),
        ),
    };
    DataAxisReadings {
        sentiment: frame.sentiment.reading,
        liquidity: frame.liquidity.reading,
        cot: frame.cot.reading,
        oi_aggregate: frame.oi_aggregate.reading,
        package_evidence: Some(frame),
    }
}
