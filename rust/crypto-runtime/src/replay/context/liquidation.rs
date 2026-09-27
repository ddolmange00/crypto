//! Context layer ②: the inputs of map producer 7 (the liquidation map, `crypto_map::liquidation`;
//! PLAN I38-b C90-17) read from the lake — `bars_1m` (R1), `open_interest_hist_1m` and
//! `positioning_1m` (R12) and, where collected, the `hyperliquid` venue's `hl_asset_ctx_1m` (R13) —
//! and the map snapshot a book step reads.
//!
//! **PIT.** Every row is admitted at the first 1m barrier that admits its `available_at`
//! ([`super::admit_at_barrier`], the rule of every context row): a 1m bar at its close, a 5m OI
//! snapshot `T` (archive publish lag 240 s) at `T + 5m`, a live row at the barrier after its receipt.
//! The map reads nothing admitted after the step's `decision_at` (`crypto_map::liquidation::runner`).
//!
//! **Warm-up.** The map at `T` is the accumulator started at the canonical epoch
//! `floor(T / 7d) · 7d − 7d`, so the rows are read from that epoch before the window's first
//! decision (7~14 days before it). A window with less history reads no map until an epoch is
//! covered (no evidence item, never a laundered value, I13).
use crypto_domain::num::{Px, Rate, Ts, Vol};
use crypto_domain::symbol::Symbol;
use crypto_map::liquidation::{
    LiqInputs, LiqMapPolicy, LiqMapRunner, LiqMinute, LiqOiPoint, LiqTopPoint, LiqVenuePoint,
};
use crypto_store::lake::{BarRow, HlAssetCtxRow, OpenInterestHistRow, PositioningRow};

use crate::dump::{DumpError, LakeMonths};

use super::admit_at_barrier;
use crypto_data::barrier::BarrierPolicy;

/// The map inputs of one symbol for a run.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LiqSeries {
    pub inputs: LiqInputs,
    /// First 5m interval the inputs cover (the canonical epoch before the first decision).
    pub data_start: Ts,
}

impl LiqSeries {
    /// Row counts `(bars, oi, top, hyperliquid)` (run reports).
    pub fn counts(&self) -> (usize, usize, usize, usize) {
        (
            self.inputs.minutes.len(),
            self.inputs.oi.len(),
            self.inputs.top.len(),
            self.inputs.hyperliquid.len(),
        )
    }

    /// A runner over these inputs (module docs).
    pub fn build_runner(&self, symbol: Symbol) -> Result<LiqMapRunner, DumpError> {
        LiqMapRunner::new(
            symbol,
            LiqMapPolicy::INITIAL,
            self.inputs.clone(),
            self.data_start,
        )
        .map_err(|error| DumpError::Context {
            symbol,
            at_us: self.data_start.0,
            detail: error.to_string(),
        })
    }
}

fn build_minute(row: &BarRow, barrier: &BarrierPolicy) -> Result<Option<LiqMinute>, DumpError> {
    let (Some(quote), Some(taker_quote)) = (row.quote_volume_e8, row.taker_buy_quote_volume_e8)
    else {
        return Ok(None);
    };
    Ok(Some(LiqMinute {
        open_time: Ts(row.open_time_us),
        admitted_at: admit_at_barrier(Ts(row.available_at_us), barrier)?,
        high: Px(row.high_e8),
        low: Px(row.low_e8),
        volume: Vol(row.volume_e8),
        quote_volume: Vol(quote),
        taker_buy_quote: Vol(taker_quote),
    }))
}

/// The map inputs for decisions in `[first_decision, t1)` (module docs).
pub fn load_liq_series(
    lake: &LakeMonths<'_>,
    first_decision: i64,
    t1: i64,
    history_start: i64,
) -> Result<LiqSeries, DumpError> {
    let barrier = BarrierPolicy::INITIAL;
    let wanted = LiqMapRunner::required_data_start(&LiqMapPolicy::INITIAL, Ts(first_decision));
    let data_start =
        LiqMapRunner::epoch_at_or_after(&LiqMapPolicy::INITIAL, Ts(history_start)).max(wanted);
    let t0 = data_start.0;
    let mut inputs = LiqInputs::default();
    for row in &lake.read_collected_rows::<BarRow>(t0, t1)?.0 {
        if let Some(minute) = build_minute(row, &barrier)? {
            inputs.minutes.push(minute);
        }
    }
    for row in &lake.read_collected_rows::<OpenInterestHistRow>(t0, t1)?.0 {
        inputs.oi.push(LiqOiPoint {
            at: Ts(row.open_time_us),
            admitted_at: admit_at_barrier(Ts(row.available_at_us), &barrier)?,
            open_interest: Vol(row.sum_open_interest_e8),
        });
    }
    for row in &lake.read_collected_rows::<PositioningRow>(t0, t1)?.0 {
        inputs.top.push(LiqTopPoint {
            at: Ts(row.open_time_us),
            admitted_at: admit_at_barrier(Ts(row.available_at_us), &barrier)?,
            ratio: Rate(row.top_position_long_short_ratio_e8),
        });
    }
    for row in &lake.read_hyperliquid_rows::<HlAssetCtxRow>(t0, t1)?.0 {
        inputs.hyperliquid.push(LiqVenuePoint {
            sample_time: Ts(row.sample_time_us),
            admitted_at: admit_at_barrier(Ts(row.available_at_us), &barrier)?,
            open_interest: Vol(row.open_interest_e8),
            max_leverage: u32::try_from(row.max_leverage).unwrap_or(1),
        });
    }
    Ok(LiqSeries { inputs, data_start })
}
