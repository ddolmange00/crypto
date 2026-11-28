//! Breakout rule constants (session_20261026_entry_design_reset.md §29~§37, 정민님 2026-10-26).

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct BreakoutPolicy {
    /// Box = the last `box_n` closed 4H bars (§32 38차).
    pub box_n: usize,
    /// Trigger / cancel offset beyond the box, × ATR4H.
    pub trig_atr: f64,
    /// Order life in received minutes (3 days).
    pub arm_minutes: u32,
    /// Add size (× the first leg) and count (§33 40차 P1).
    pub add_w: f64,
    pub max_add: u8,
    /// Hold limit in minutes counted from the fill minute (30 days, §31 X1).
    pub hold_minutes: u32,
    /// Trail = confirmed 4H swing low − `trail_atr` × ATR4H.
    pub trail_atr: f64,
    pub swing_k: usize,
    pub atr_n: u32,
    /// 1R as a fraction of equity; `risk_btc_down` when BTC T1 is down at the box close (§37 · §36).
    pub risk: f64,
    pub risk_btc_down: f64,
    /// Research cost constants — parity reference only; the kernel books its own fees and slip.
    pub cost_loss: f64,
    pub cost_win: f64,
    pub cost_add: f64,
    /// No box before this 4H close (evaluation start 2026-05-15, after the VAL-V3-01 lock).
    pub anchor_us: i64,
}

impl BreakoutPolicy {
    pub const INITIAL: BreakoutPolicy = BreakoutPolicy {
        box_n: 12,
        trig_atr: 0.1,
        arm_minutes: 3 * 1_440,
        add_w: 0.5,
        max_add: 2,
        hold_minutes: 30 * 1_440,
        trail_atr: 0.1,
        swing_k: 4,
        atr_n: 14,
        risk: 0.02,
        risk_btc_down: 0.01,
        cost_loss: 0.002,
        cost_win: 0.0012,
        cost_add: 0.002,
        // 2026-05-15T00:00:00Z
        anchor_us: 1_778_803_200_000_000,
    };
}
