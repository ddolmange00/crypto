//! US macro context of the book and the campaign gate (PLAN I38-c C90-18 · C90-19; STRATEGY STATE-05 · D-30 ·
//! §18-0 · §21-1 · §21-2). Pure functions of the calendar and daily series the runtime loads — the same functions
//! serve replay and (later) live, so the two cannot disagree.
//!
//! - [`calendar`]: scheduled releases (CPI · NFP · PCE · FOMC) → the D-30 windows `[release − before, release +
//!   after)` active at a decision, only for events whose `available_at ≤ decision_at` (I1).
//! - [`eastern`]: US Eastern wall time → UTC by the US daylight-time rule, integer civil dates (the runtime checks
//!   every calendar instant against it at load).
//! - [`regime`]: daily S&P 500 · VIX · 10-year yield · broad dollar (first releases, PIT) → a risk regime label, a
//!   context axis (§21-2 "방향 신호 아님"): recorded as the card evidence item `MACRO_REGIME` only (never a size,
//!   score, probability, gate or rank, I14).
//! - [`surprise`]: CPI · core PCE · NFP · FOMC actual vs Kalshi `MARKET_IMPLIED` z (§18-0 2, PLAN I38-f) → the card
//!   evidence item `MACRO_SURPRISE`, record only like `MACRO_REGIME` (I14).
pub mod calendar;
pub mod eastern;
pub mod regime;
pub mod surprise;

pub use calendar::{
    EventWindowPolicy, MacroCalendarError, MacroEventKind, ScheduledMacroEvent, build_window,
    evaluate_active_windows, validate_calendar,
};
pub use eastern::{EasternError, eastern_to_utc, is_eastern_daylight};
pub use regime::{
    DailyObservation, MacroDailySet, MacroRegime, MacroSeriesKind, RegimePolicy, RiskRegime,
    evaluate_macro_regime, validate_series,
};
pub use surprise::{
    MacroSurprise, SurpriseDirection, SurprisePolicy, SurpriseRow, evaluate_active_surprise,
    validate_surprise_series,
};
