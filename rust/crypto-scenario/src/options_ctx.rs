//! Deribit options context (PLAN I38-e C90-22; STRATEGY §21-2 컨텍스트 축, D-19 "옵션은 컨텍스트 증거로만") →
//! two card evidence items: `VOL_REGIME` (DVOL implied-vol regime) and `OPTIONS_GAMMA` (a dealer-gamma wall
//! inside the card's anchor zone). Pure. Record only (I14): never a size, score, gate or rank. BTC/ETH only —
//! Deribit lists no other core-symbol option chain (structurally MISSING elsewhere, never a laundered NEUTRAL,
//! I13).
//!
//! **`VOL_REGIME`** mirrors `crate::macro_ctx::regime`'s VIX bands, but reads Deribit's own crypto implied-vol
//! index (DVOL is Deribit's published analogue of the VIX) through a trailing IV-percentile rank rather than a
//! fixed absolute cut-off — crypto DVOL's historical range (roughly 40-150) has no equivalent of the VIX's
//! well-known 20/30 folklore bands, so a rank against the series' own trailing window is the defensible read
//! (percentile/rank-based IV regime classification: Sinclair, *Volatility Trading* 2nd ed. 2013, ch. 8). A high
//! trailing percentile (elevated IV vs its own recent history) reads RISK_OFF for BTC's broad-market beta
//! (§21-2 P1), a low percentile RISK_ON; every constant `# unverified initial`.
//!
//! **`OPTIONS_GAMMA`** mirrors `LIQ_PRESSURE` (`crate::book::evidence` "LIQ_PRESSURE"): a call or put wall
//! (the venue's highest-OI strike at/above or at/below spot, `crypto_etl.options_gamma`) landing inside a card's
//! anchor zone is a strength modifier of that zone, never a level of its own. Positive `gex_total` (dealers net
//! long gamma, SqueezeMetrics "Gamma Exposure" convention already cited by `crypto_etl.options_gamma`) means
//! dealer hedging dampens moves near the wall — a pin — so it SUPPORTS the hold cards (SC-SB, SC-RF) and
//! CONFLICTS with the break cards (SC-SX, SC-RB) at that wall; negative `gex_total` (dealers net short gamma)
//! means hedging amplifies moves, the mirror image. Hypothesis `# unverified initial` (crypto dealer positioning
//! under this sign convention is unverified, STRATEGY D-19); I33 keeps or drops the item by ablation.
use crypto_domain::num::{Dur, Px, Ts};

/// One DVOL OHLC observation (`crypto_etl.options` `dvol_<currency>.v1.json`, close read as the regime input).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DvolObservation {
    pub at: Ts,
    /// Annualized IV percent × 1e8 (Deribit's own DVOL units).
    pub close_e8: i64,
    pub available_at: Ts,
}

/// Vol regime label (module doc "VOL_REGIME").
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum VolRegime {
    RiskOn,
    Neutral,
    RiskOff,
}

/// The regime at a decision, with the reading it came from.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DvolRegime {
    pub risk: VolRegime,
    /// Trailing percentile rank × 1e8 (0 = lowest of the window, 1e8 = highest).
    pub percentile_e8: i64,
    pub value_e8: i64,
    pub available_at: Ts,
}

/// Regime constants (module doc; every value `# unverified initial`).
#[derive(Debug, Clone, Copy)]
pub struct VolRegimePolicy {
    /// Trailing observations the percentile reads, including the current one.
    pub window: usize,
    /// Minimum trailing observations before a reading (else UNKNOWN, never a laundered NEUTRAL, I13).
    pub min_samples: usize,
    /// Percentile rank ≥ this fraction of the window (×1e8) ⇒ RiskOff (elevated IV = fear).
    pub high_pct_e8: i64,
    /// Percentile rank ≤ this fraction ⇒ RiskOn (subdued IV = calm).
    pub low_pct_e8: i64,
    /// Newest readable observation at most this old (DVOL is hourly; a stale series is UNKNOWN).
    pub max_age: Dur,
}

impl VolRegimePolicy {
    pub const INITIAL: VolRegimePolicy = VolRegimePolicy {
        window: 90 * 24,
        min_samples: 30 * 24,
        high_pct_e8: 75 * crypto_domain::num::E8 / 100,
        low_pct_e8: 25 * crypto_domain::num::E8 / 100,
        max_age: Dur(6 * Dur::HOUR.0),
    };
}

/// Index of the first observation breaking `at` order or `available_at` monotonicity.
pub fn validate_dvol_series(series: &[DvolObservation]) -> Result<(), usize> {
    for index in 1..series.len() {
        let (a, b) = (&series[index - 1], &series[index]);
        if b.at <= a.at || b.available_at < a.available_at {
            return Err(index);
        }
    }
    Ok(())
}

/// The vol regime at `at` from `series` (ascending, [`validate_dvol_series`]); `None` = too few readable
/// observations or the newest one is stale (UNKNOWN, module doc).
pub fn evaluate_vol_regime(
    series: &[DvolObservation],
    at: Ts,
    policy: &VolRegimePolicy,
) -> Option<DvolRegime> {
    let end = series.partition_point(|o| o.available_at <= at);
    let readable = &series[..end];
    let last = readable.last()?;
    if at.0 - last.at.0 > policy.max_age.0 {
        return None;
    }
    if readable.len() < policy.min_samples {
        return None;
    }
    let start = readable.len().saturating_sub(policy.window);
    let window = &readable[start..];
    let current = last.close_e8;
    let at_or_below = window.iter().filter(|o| o.close_e8 <= current).count();
    let percentile_e8 = (at_or_below as i64) * crypto_domain::num::E8 / (window.len() as i64);
    let risk = if percentile_e8 >= policy.high_pct_e8 {
        VolRegime::RiskOff
    } else if percentile_e8 <= policy.low_pct_e8 {
        VolRegime::RiskOn
    } else {
        VolRegime::Neutral
    };
    Some(DvolRegime {
        risk,
        percentile_e8,
        value_e8: current,
        available_at: last.available_at,
    })
}

/// Which wall a card's zone side reads (module doc "OPTIONS_GAMMA").
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WallSide {
    Call,
    Put,
}

/// One GEX snapshot as the book reads it (`crypto_etl.options` `gamma_<currency>.v1.json`; forward-only, no
/// history — module doc). `None` walls = the venue named no strike with positive OI on that side.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct GammaSnapshot {
    pub snapshot_at: Ts,
    pub available_at: Ts,
    /// Signed dealer gamma exposure, USD per 1% move (`SIGN_CONVENTION dealer_long_call_short_put`) × 1e8.
    pub gex_total_e8: i64,
    pub call_wall: Option<Px>,
    pub put_wall: Option<Px>,
}

/// `side`'s wall lies inside `[lo, hi]` (module doc); `false` without that wall.
pub fn evaluate_wall_in_zone(snapshot: &GammaSnapshot, zone: (Px, Px), side: WallSide) -> bool {
    let wall = match side {
        WallSide::Call => snapshot.call_wall,
        WallSide::Put => snapshot.put_wall,
    };
    let (lo, hi) = zone;
    wall.is_some_and(|w| lo <= w && w <= hi)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn obs(at_hour: i64, close: i64) -> DvolObservation {
        DvolObservation {
            at: Ts(at_hour * Dur::HOUR.0),
            close_e8: close * crypto_domain::num::E8,
            available_at: Ts(at_hour * Dur::HOUR.0),
        }
    }

    fn ramp(hours: i64, from: i64, to: i64) -> Vec<DvolObservation> {
        (0..hours)
            .map(|h| obs(h, from + (to - from) * h / (hours - 1).max(1)))
            .collect()
    }

    #[test]
    fn too_few_observations_is_unknown() {
        let series = ramp(10, 40, 40);
        let policy = VolRegimePolicy::INITIAL;
        assert_eq!(
            evaluate_vol_regime(&series, Ts(9 * Dur::HOUR.0), &policy),
            None
        );
    }

    #[test]
    fn a_stale_series_is_unknown() {
        let series = ramp(800, 40, 60);
        let policy = VolRegimePolicy::INITIAL;
        let far_future = Ts(series.last().unwrap().at.0 + policy.max_age.0 + 1);
        assert_eq!(evaluate_vol_regime(&series, far_future, &policy), None);
    }

    #[test]
    fn a_low_tail_value_reads_risk_on_and_a_high_tail_value_reads_risk_off() {
        let policy = VolRegimePolicy::INITIAL;
        let mut series = ramp(800, 60, 60);
        // The window's lowest and highest values are the last one in each variant (a monotone ramp up front,
        // then a single extreme point), so its own percentile rank sits at the tail.
        let low_series: Vec<DvolObservation> = (0..800)
            .map(|h| obs(h, if h == 799 { 10 } else { 60 }))
            .collect();
        let high_series: Vec<DvolObservation> = (0..800)
            .map(|h| obs(h, if h == 799 { 200 } else { 60 }))
            .collect();
        let at = Ts(799 * Dur::HOUR.0);
        assert_eq!(
            evaluate_vol_regime(&low_series, at, &policy).map(|r| r.risk),
            Some(VolRegime::RiskOn)
        );
        assert_eq!(
            evaluate_vol_regime(&high_series, at, &policy).map(|r| r.risk),
            Some(VolRegime::RiskOff)
        );
        // A flat series' every point ties for the top rank (module doc "at_or_below" counts ties as at/below):
        // a measured 100th percentile, RiskOff by the module's rule — not UNKNOWN.
        assert_eq!(
            evaluate_vol_regime(&series, Ts(799 * Dur::HOUR.0), &policy).map(|r| r.risk),
            Some(VolRegime::RiskOff)
        );
        series.clear();
    }

    #[test]
    fn unordered_series_is_refused() {
        let series = vec![obs(1, 40), obs(0, 40)];
        assert_eq!(validate_dvol_series(&series), Err(1));
    }

    fn snapshot(gex_total_e8: i64, call_wall: Option<i64>, put_wall: Option<i64>) -> GammaSnapshot {
        GammaSnapshot {
            snapshot_at: Ts(0),
            available_at: Ts(0),
            gex_total_e8,
            call_wall: call_wall.map(|p| Px(p * crypto_domain::num::E8)),
            put_wall: put_wall.map(|p| Px(p * crypto_domain::num::E8)),
        }
    }

    #[test]
    fn a_wall_in_the_zone_is_detected_per_side() {
        let e8 = crypto_domain::num::E8;
        let snap = snapshot(1, Some(90_000), Some(60_000));
        let zone = (Px(89_900 * e8), Px(90_100 * e8));
        assert!(evaluate_wall_in_zone(&snap, zone, WallSide::Call));
        assert!(!evaluate_wall_in_zone(&snap, zone, WallSide::Put));
        let empty = snapshot(1, None, None);
        assert!(!evaluate_wall_in_zone(&empty, zone, WallSide::Call));
    }
}
