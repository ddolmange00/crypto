//! I47 A5 daily stablecoin artifact reader. USD e8 is parsed directly as i128, never f64.
use super::axis_artifact::{LoadedAxis, load_axis};
use crate::replay::ReplayError;
use crypto_domain::num::Ts;
use crypto_scenario::data_axes::AxisReading;
use crypto_scenario::liquidity_ctx::{LiquidityPolicy, SupplyRow, evaluate_liquidity};
use std::path::Path;

pub const FILE: &str = "liquidity/stablecoin_supply.v1.json";
pub const SCHEMA: &str = "crypto.v3.stablecoin_supply.v1";
pub type LiquidityContext = LoadedAxis<SupplyRow>;
impl LiquidityContext {
    pub fn load(root: &Path, window_end: i64) -> Result<Self, ReplayError> {
        load_axis(
            &root.join(FILE),
            SCHEMA,
            None,
            window_end,
            |r: &SupplyRow| r.total_circulating_usd_e8.0 > 0,
        )
    }
    pub fn read(&self, at: Ts) -> Option<AxisReading> {
        evaluate_liquidity(&self.rows, at, &LiquidityPolicy::INITIAL)
    }
}
