//! I47 B1/B2 cross-venue aggregate reader. Availability is not assumed monotonic:
//! historical Bybit receipt times can be much later than closed-hour event times.
use super::axis_artifact::{LoadedAxis, load_axis};
use crate::replay::ReplayError;
use crypto_domain::num::Ts;
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};
use crypto_scenario::data_axes::AxisReading;
use crypto_scenario::oi_aggregate_ctx::{OiAggregatePolicy, OiAggregateRow, evaluate_oi_aggregate};
use std::collections::BTreeMap;
use std::path::Path;

pub const SCHEMA: &str = "crypto.v3.cross_venue_oi_aggregate.v1";
#[derive(Debug, Clone, Default)]
pub struct OiAggregateContext {
    pub(super) series: BTreeMap<Symbol, LoadedAxis<OiAggregateRow>>,
}
impl OiAggregateContext {
    pub fn capture_snapshot_identity(
        &self,
    ) -> Result<crypto_domain::ids::Digest32, crypto_domain::error::ContractError> {
        let mut hash = super::immutable_identity::SemanticHasher::new(
            "crypto.v3.OiAggregateContextSemantic.v1",
        );
        hash.value(&OiAggregatePolicy::INITIAL)?;
        hash.value(&self.series.len())?;
        for (symbol, series) in &self.series {
            hash.value(symbol)?;
            hash.value(&series.digest)?;
            // Venue membership vectors are part of each physical row, not cached digests.
            hash.rows("oi", &series.rows)?;
        }
        Ok(hash.finish())
    }

    pub const EMPTY: Self = Self {
        series: BTreeMap::new(),
    };
    pub fn load(root: &Path, window_end: i64) -> Result<Self, ReplayError> {
        Self::load_for_symbols(root, window_end, &CORE_SYMBOLS)
    }
    pub fn load_for_symbols(
        root: &Path,
        window_end: i64,
        symbols: &[Symbol],
    ) -> Result<Self, ReplayError> {
        let mut series = BTreeMap::new();
        for symbol in CORE_SYMBOLS {
            if !symbols.contains(&symbol) {
                continue;
            }
            let code = format!("{symbol:?}");
            let path = root.join(format!(
                "cross_venue/oi_aggregate_{}.v1.json",
                code.to_lowercase()
            ));
            let loaded = load_axis(
                &path,
                SCHEMA,
                Some(&code),
                window_end,
                |r: &OiAggregateRow| r.aggregate_single_base_e8.is_none_or(|oi| oi >= 0),
            )?;
            series.insert(symbol, loaded);
        }
        Ok(Self { series })
    }
    pub fn read(&self, symbol: Symbol, at: Ts) -> Option<AxisReading> {
        evaluate_oi_aggregate(
            &self.series.get(&symbol)?.rows,
            at,
            &OiAggregatePolicy::INITIAL,
        )
    }
    pub fn digests(&self) -> Vec<String> {
        self.series.values().map(|s| s.digest.to_hex()).collect()
    }
    pub fn rows(&self, symbol: Symbol) -> &[OiAggregateRow] {
        self.series
            .get(&symbol)
            .map_or(&[], |series| series.rows.as_slice())
    }
}
