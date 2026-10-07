//! Map producer 7 — own liquidation map (STRATEGY §3 OBS-03 #7 "청산 압력 구역": OI · funding ·
//! leverage distribution → estimated liquidation-price density, `D_ESTIMATED`, a strength modifier
//! of existing zones only; PLAN I38-b C90-17 "유료 히트맵(CoinGlass) 대체"). Pure, deterministic,
//! integer arithmetic (ARCHITECTURE §5-1 · §5-4); no IO.
//!
//! **Method** (the shape the vendors publish, none of their coefficients):
//! 1. Every 5m interval, each venue's open-interest step `ΔOI` (Binance `openInterestHist` /
//!    `metrics.sum_open_interest` snapshots, R12; Hyperliquid `metaAndAssetCtxs.openInterest`
//!    samples, R13, when collected) is spread over the interval's 1m bars by volume, each share opened
//!    at the bar's VWAP (entry price proxy).
//! 2. The share's leveraged directional side is split long/short by the bar's taker-buy share plus
//!    the change of the top-trader position long share (`interval` module docs; R1 §1.2).
//! 3. Each side is spread over a leverage prior (R1 §1.3) and placed at its isolated-equivalent
//!    liquidation price (maintenance rate per venue, R1 §1.4) in fixed-width price buckets (R1 §1.5).
//! 4. Buckets decay with a half-life, are consumed when a bar trades through them, and shrink with
//!    OI decreases net of what the interval's liquidations explain (R1 §1.6; `state` module docs).
//! 5. The map a decision at `T` reads is PIT (`runner` module docs) and start-independent
//!    (canonical epochs).
//! 6. A card's anchor zone reads the map through [`pressure::evaluate_zone_pressure`] (cluster or
//!    not); the card evidence item `LIQ_PRESSURE` is recorded from it by the scenario book.
//!
//! **Sources** (cited per constant in [`policy`]):
//! - CoinGlass liquidation heatmap "Model 1" (<https://docs.coinglass.com/reference/liquidation-heatmap>,
//!   <https://www.coinglass.com/learn/coinglass-intro-en>): price × leverage levels → estimated
//!   liquidation levels accumulated per price bin.
//! - Hyblock liquidation levels (<https://academy.hyblockcapital.com/tools/liquidation-levels-1>):
//!   estimated levels from where positions open; positions are not tracked to their close.
//! - Binance USDⓈ-M liquidation-price FAQ
//!   (<https://www.binance.com/en/support/faq/detail/b3c689c1f50a44cabb3a84e663b81d93>):
//!   `MM = rate · notional − amount`.
//! - Hyperliquid docs "Liquidations" (<https://hyperliquid.gitbook.io/hyperliquid-docs/trading/liquidations>):
//!   maintenance margin = half the initial margin at max leverage; `liq_price` formula.
//! - Project research R1 §1.1–§1.7 (`pipeline/results/session_20260913_upgrade_bundle/research/
//!   R1_data_features_gpt_luna.md`) and its Arm A implementation (`00_auto_trade/src/auto_trade/
//!   market_data/liquidation_estimate.py`, observation-only there, reused here as knowledge).
//!
//! **Limits** (reported, not hidden): real leverage and entry prices are unobservable on public
//! data; the leverage prior and the direction prior are engineering priors; realized liquidation
//! prints (`forceOrder`) are not read (no allowlisted endpoint); Hyperliquid samples exist only from
//! the first live capture (MISSING in replay before it).
pub mod input_view;
pub mod interval;
pub mod policy;
pub mod pressure;
pub mod runner;
pub mod state;

pub use interval::{LiqInputs, LiqMinute, LiqOiPoint, LiqTopPoint, LiqVenuePoint};
pub use policy::LiqMapPolicy;
pub use pressure::{ZonePressure, ZoneSide, evaluate_zone_pressure};
pub use runner::{LiqAccumulatorSnapshot, LiqRunnerSnapshot, PreparedLiqMapSnapshot};
pub use runner::{LiqBucket, LiqMapRunner, LiqMapSnapshot};

/// Why the map refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum LiqMapError {
    #[error("liquidation map policy: {rule}")]
    Policy { rule: &'static str },
    #[error("liquidation map order: {detail}")]
    Order { detail: &'static str },
}
