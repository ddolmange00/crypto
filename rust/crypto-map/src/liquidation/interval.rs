//! The inputs of the liquidation map and one 5m interval's plan built from them, point-in-time.
//!
//! An interval `[s, s + 5m)` is admitted at `admitted_at = max(s + 5m, the admission of the Binance
//! OI snapshot at s + 5m (or, when that snapshot is missing, of the first later one), the latest
//! admission of the interval's 1m bars)`: every input the plan reads was admitted by then, and a
//! cross-venue sample or top-trader snapshot admitted later is left out, so the plan depends on the
//! rows only, never on when a caller asks (PIT, I1).
//!
//! Direction prior per minute (R1 §1.2 form, linearised — no sigmoid in the kernel): `p_long` = the
//! taker-buy share of the minute's quote volume (a minute with no volume carries no mass) plus
//! `top_tilt_gain × Δ(top-trader position long share over the interval)`, bounded to
//! `[1 − bound, bound]`. OI is symmetric (every contract is one long and one short); the prior splits
//! the *leveraged directional* side of the new exposure, the passive counterparty being taken as
//! hedged (Arm A `liquidation_estimate.py` module docs; R1 §1.2). Funding is not a direction input
//! (R1 §1.2 "Funding sign은 … 방향 증거가 아님").
use super::input_view::LiqInputView;
use crypto_domain::num::{Px, Rate, Ts, Vol};
use crypto_domain::symbol::Symbol;
use serde::Serialize;

use super::policy::{
    LeverageTier, LiqMapPolicy, binance_mmr_ppm, hyperliquid_mmr_ppm, leverage_tiers,
};

const PPM: i64 = 1_000_000;
const E8: i128 = 100_000_000;
/// µs of one map step.
pub const STEP_US: i64 = 5 * 60_000_000;

/// One confirmed 1m bar (R1 `bars_1m`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct LiqMinute {
    pub open_time: Ts,
    pub admitted_at: Ts,
    pub high: Px,
    pub low: Px,
    /// Base volume × 1e8.
    pub volume: Vol,
    pub quote_volume: Vol,
    pub taker_buy_quote: Vol,
}

/// One Binance 5m OI snapshot (R12 `open_interest_hist_1m`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct LiqOiPoint {
    pub at: Ts,
    pub admitted_at: Ts,
    /// Base-asset open interest × 1e8.
    pub open_interest: Vol,
}

/// One top-trader position long/short ratio snapshot (R12 `positioning_1m`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct LiqTopPoint {
    pub at: Ts,
    pub admitted_at: Ts,
    pub ratio: Rate,
}

/// One Hyperliquid asset context sample (R13 `hl_asset_ctx_1m`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct LiqVenuePoint {
    pub sample_time: Ts,
    pub admitted_at: Ts,
    /// Open interest in coins × 1e8.
    pub open_interest: Vol,
    pub max_leverage: u32,
}

/// Every input of one symbol, each sorted by its time field.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct LiqInputs {
    pub minutes: Vec<LiqMinute>,
    pub oi: Vec<LiqOiPoint>,
    pub top: Vec<LiqTopPoint>,
    pub hyperliquid: Vec<LiqVenuePoint>,
}

/// One minute of a plan.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PlanSlice {
    pub open_time: Ts,
    pub low: Px,
    pub high: Px,
    pub vwap: Px,
    /// The minute's base volume (the numerator of its share of the interval's OI step).
    pub volume_share_num: i128,
    pub p_long_ppm: i64,
}

/// One venue's OI step over the interval.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct VenueStep {
    /// OI change in base units × 1e8.
    pub delta: i128,
    pub oi_start: i128,
    pub tiers: Vec<LeverageTier>,
    pub mmr_ppm: i64,
}

/// One 5m interval ready to apply.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct IntervalPlan {
    pub start: Ts,
    pub end: Ts,
    pub admitted_at: Ts,
    pub slices: Vec<PlanSlice>,
    pub volume_total: i128,
    /// Binance first (when its OI step exists), then Hyperliquid.
    pub venues: Vec<VenueStep>,
    pub has_primary_oi: bool,
    pub has_venue_oi: bool,
    pub bucket_bp: i64,
}

impl IntervalPlan {
    pub(crate) fn checked_reduction_share_ppm(&self) -> Result<Option<i128>, super::LiqMapError> {
        let refuse = || super::LiqMapError::Order {
            detail: "liquidation OI arithmetic overflow",
        };
        let delta = self
            .venues
            .iter()
            .try_fold(0i128, |n, v| n.checked_add(v.delta))
            .ok_or_else(refuse)?;
        let start = self
            .venues
            .iter()
            .try_fold(0i128, |n, v| n.checked_add(v.oi_start))
            .ok_or_else(refuse)?;
        if delta < 0 && start > 0 {
            Ok(Some(
                delta
                    .checked_neg()
                    .and_then(|d| d.checked_mul(i128::from(PPM)))
                    .ok_or_else(refuse)?
                    / start,
            ))
        } else {
            Ok(None)
        }
    }
    /// Combined OI decrease share (ppm) of the venues with a step, `None` when OI did not fall.
    pub fn reduction_share_ppm(&self) -> Option<i128> {
        let delta: i128 = self.venues.iter().map(|v| v.delta).sum();
        let start: i128 = self.venues.iter().map(|v| v.oi_start).sum();
        (delta < 0 && start > 0).then(|| (-delta) * i128::from(PPM) / start)
    }
}

/// Admission of the interval's OI end: the snapshot at `end`, else the first later one (a proven
/// gap); `None` while no such snapshot exists.
fn oi_end_admission(inputs: LiqInputView<'_>, end: Ts) -> Option<Ts> {
    inputs.first_oi_at_or_after(end).map(|p| p.admitted_at)
}

/// Top-trader position long share (ppm) of a ratio `r` = `r / (1 + r)`.
fn long_share_ppm(ratio: Rate) -> Option<i64> {
    let r = i128::from(ratio.0);
    (r > 0).then(|| i64::try_from(r * i128::from(PPM) / (r + E8)).unwrap_or(0))
}

fn top_tilt_ppm(inputs: LiqInputView<'_>, start: Ts, end: Ts, admitted: Ts, gain: i64) -> i64 {
    let read = |at: Ts| {
        inputs
            .top_at(at)
            .filter(|p| p.admitted_at <= admitted)
            .and_then(|p| long_share_ppm(p.ratio))
    };
    match (read(start), read(end)) {
        (Some(a), Some(b)) => (b - a) * gain / PPM,
        _ => 0,
    }
}

fn build_slice(minute: &LiqMinute, tilt: i64, bound: i64) -> Option<PlanSlice> {
    let (volume, quote) = (minute.volume.0, minute.quote_volume.0);
    if volume <= 0 || quote <= 0 {
        return None;
    }
    let vwap = i64::try_from(quote.checked_mul(E8)? / volume).ok()?;
    let buy = i64::try_from(minute.taker_buy_quote.0.checked_mul(i128::from(PPM))? / quote).ok()?;
    Some(PlanSlice {
        open_time: minute.open_time,
        low: minute.low,
        high: minute.high,
        vwap: Px(vwap),
        volume_share_num: volume,
        p_long_ppm: (buy + tilt).clamp(PPM - bound, bound),
    })
}

/// Hyperliquid tiers: the symbol's prior with every grid point above the venue's max leverage
/// folded into it (a position cannot exceed the venue cap).
fn capped_tiers(symbol: Symbol, max_leverage: u32) -> Vec<LeverageTier> {
    let mut out: Vec<LeverageTier> = Vec::new();
    for tier in leverage_tiers(symbol) {
        let leverage = tier.leverage.min(max_leverage);
        match out.iter_mut().find(|t| t.leverage == leverage) {
            Some(existing) => existing.weight_ppm += tier.weight_ppm,
            None => out.push(LeverageTier {
                leverage,
                weight_ppm: tier.weight_ppm,
            }),
        }
    }
    out
}

fn build_venues(
    inputs: LiqInputView<'_>,
    symbol: Symbol,
    (start, end, admitted): (Ts, Ts, Ts),
    policy: &LiqMapPolicy,
) -> (Vec<VenueStep>, bool, bool) {
    let mut venues = Vec::with_capacity(2);
    let first = inputs.oi_at(start).filter(|p| p.admitted_at <= admitted);
    let last = inputs.oi_at(end).filter(|p| p.admitted_at <= admitted);
    let primary = matches!((first, last), (Some(_), Some(_)));
    if let (Some(a), Some(b)) = (first, last) {
        venues.push(VenueStep {
            delta: b.open_interest.0 - a.open_interest.0,
            oi_start: a.open_interest.0,
            tiers: leverage_tiers(symbol).to_vec(),
            mmr_ppm: binance_mmr_ppm(symbol),
        });
    }
    let age = policy.venue_sample_max_age.0;
    let a = inputs.venue_before(start, admitted, age);
    let b = inputs.venue_before(end, admitted, age);
    let venue = matches!((a, b), (Some(_), Some(_)));
    if let (Some(a), Some(b)) = (a, b) {
        venues.push(VenueStep {
            delta: b.open_interest.0 - a.open_interest.0,
            oi_start: a.open_interest.0,
            tiers: capped_tiers(symbol, b.max_leverage),
            mmr_ppm: hyperliquid_mmr_ppm(b.max_leverage),
        });
    }
    (venues, primary, venue)
}

/// The plan of the interval starting at `start` (module docs); `None` while its admission instant
/// is unknown (no Binance OI snapshot at or after its end yet).
pub fn build_interval_plan(
    inputs: &LiqInputs,
    symbol: Symbol,
    start: Ts,
    policy: &LiqMapPolicy,
) -> Option<IntervalPlan> {
    build_interval_plan_view(LiqInputView::seed(inputs), symbol, start, policy)
}

pub fn build_interval_plan_view(
    inputs: LiqInputView<'_>,
    symbol: Symbol,
    start: Ts,
    policy: &LiqMapPolicy,
) -> Option<IntervalPlan> {
    let end = Ts(start.0 + STEP_US);
    let minute_admitted = inputs
        .minutes(start, end)
        .map(|m| m.admitted_at)
        .max()
        .unwrap_or(end);
    let admitted_at = oi_end_admission(inputs, end)?.max(minute_admitted).max(end);
    let tilt = top_tilt_ppm(inputs, start, end, admitted_at, policy.top_tilt_gain_ppm);
    let slices: Vec<PlanSlice> = inputs
        .minutes(start, end)
        .filter_map(|m| build_slice(m, tilt, policy.p_long_bound_ppm))
        .collect();
    let volume_total = slices.iter().map(|s| s.volume_share_num).sum();
    let (venues, has_primary_oi, has_venue_oi) =
        build_venues(inputs, symbol, (start, end, admitted_at), policy);
    Some(IntervalPlan {
        start,
        end,
        admitted_at,
        slices,
        volume_total,
        venues,
        has_primary_oi,
        has_venue_oi,
        bucket_bp: policy.bucket_bp(symbol),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn late_start_oi_cannot_change_an_already_admitted_interval() -> Result<(), String> {
        let policy = LiqMapPolicy::INITIAL;
        let mut inputs = LiqInputs {
            oi: vec![
                LiqOiPoint {
                    at: Ts(0),
                    admitted_at: Ts(STEP_US + 1),
                    open_interest: Vol(100),
                },
                LiqOiPoint {
                    at: Ts(STEP_US),
                    admitted_at: Ts(STEP_US),
                    open_interest: Vol(200),
                },
            ],
            ..LiqInputs::default()
        };
        let original = build_interval_plan(&inputs, Symbol::BTC, Ts(0), &policy)
            .ok_or("interval admission")?;
        assert!(!original.has_primary_oi);
        assert!(original.venues.is_empty());
        inputs.oi[0].open_interest = Vol(10_000);
        assert_eq!(
            build_interval_plan(&inputs, Symbol::BTC, Ts(0), &policy),
            Some(original)
        );
        inputs.oi[0].admitted_at = Ts(STEP_US);
        let admitted = build_interval_plan(&inputs, Symbol::BTC, Ts(0), &policy)
            .ok_or("interval admission")?;
        assert!(admitted.has_primary_oi);
        assert_eq!(admitted.venues[0].delta, -9_800);
        Ok(())
    }

    #[test]
    fn capped_tiers_fold_mass_into_the_venue_cap() {
        let tiers = capped_tiers(Symbol::BTC, 40);
        assert_eq!(tiers.iter().map(|t| t.weight_ppm).sum::<i64>(), 1_000_000);
        assert_eq!(
            tiers.last().map(|t| (t.leverage, t.weight_ppm)),
            Some((40, 200_000))
        );
        assert_eq!(long_share_ppm(Rate(100_000_000)), Some(500_000));
    }
}
