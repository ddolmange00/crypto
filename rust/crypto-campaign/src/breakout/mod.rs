//! TERDIEN V3 breakout lane (정민님 2026-10-26): per symbol, a stop-buy above the last 12 closed
//! 4H bars (+0.1 ATR4H, 3 days, withdrawn when the box low −0.1 ATR4H breaks first), stop at the
//! box mid, breakeven at +1R, then the confirmed 4H swing low −0.1 ATR4H (up only), two 0.5× adds
//! when the swing low rises after breakeven, 30 days max. 1R = 2 % of equity, 1 % when BTC T1 is
//! down at the box close.
//!
//! Pure: f64 prices in the research operation order (parity with `crypto_breakout_v3.py` on the
//! same 1m rows), no IO. The kernel lane owns authority, fills, fees and the ledger.
pub mod bars;
pub mod engine;
pub mod policy;

pub use bars::{Bar1m, BtcT1};
pub use engine::{BreakoutEvent, ClosedTrade, ExitWhy, Phase, SymbolBreakout};
pub use policy::BreakoutPolicy;
