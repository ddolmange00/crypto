//! Multi-venue positioning context (PLAN I38-e C90-22; STRATEGY §21-2 컨텍스트 축, D-19 record-only) →
//! `CROSS_VENUE` card evidence: the Coinbase-vs-Binance perp premium's sign as institutional flow direction (the
//! "Coinbase Premium Index" reading widely used by on-chain analytics desks — e.g. CryptoQuant's published
//! index — as a proxy for US-based spot demand vs the rest of the market). Pure. Record only (I14): never a
//! size, score, gate or rank. BNB has no Coinbase spot listing (`crypto_etl.sources.coinbase`); structurally
//! MISSING there, never a laundered NEUTRAL (I13).
//!
//! **Scope of this slice**: Bybit/OKX aggregated open interest and funding are collected alongside the premium
//! (`crypto_etl.cross_venue` `oi_funding_<symbol>.v1.json`) but do not yet drive this item's stance — a
//! defensible cross-venue OI/funding-divergence direction rule needs more evidence than this session's budget
//! covers (`# unverified initial` would understate the gap); recorded here as a documented limitation, not a
//! silent drop (I33 can extend the rule later without changing this module's card-facing contract).
use crypto_domain::num::{Dur, Ts};

/// The premium's stance (module doc); mirrors `crate::macro_ctx::surprise::SurpriseDirection`'s two-sided shape
/// without `Mixed` (there is no regime input here to ever require it).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum CrossVenueDirection {
    SupportsLong,
    SupportsShort,
    /// `|premium| <= threshold`: a measured, immaterial reading (I13 — this is not UNKNOWN).
    Neutral,
}

/// One premium reading (`crypto_etl.cross_venue` `premium_<symbol>.v1.json`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PremiumRow {
    pub at: Ts,
    /// Coinbase vs Binance perp mark, percent × 1e8 (`crypto_etl.cross_venue.compute_premium_pct_e8`).
    pub premium_vs_perp_pct_e8: i64,
}

/// The reading the book uses at a step (module doc).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CrossVenueReading {
    pub direction: CrossVenueDirection,
    pub premium_vs_perp_pct_e8: i64,
    pub available_at: Ts,
}

/// Policy constants (module doc; `# unverified initial`).
#[derive(Debug, Clone, Copy)]
pub struct CrossVenuePolicy {
    /// `|premium_vs_perp_pct|` above this (×1e8, percent units — `5_000_000` = 0.05 %) names a side.
    pub premium_threshold_e8: i64,
    /// Newest readable row at most this old (the ETL polls at run time, not continuously; a stale reading is
    /// UNKNOWN rather than a stretched-forward stance, I1).
    pub max_age: Dur,
}

impl CrossVenuePolicy {
    pub const INITIAL: CrossVenuePolicy = CrossVenuePolicy {
        premium_threshold_e8: 5_000_000,
        max_age: Dur(2 * Dur::HOUR.0),
    };
}

/// Index of the first row breaking ascending `at` order.
pub fn validate_premium_series(rows: &[PremiumRow]) -> Result<(), usize> {
    for index in 1..rows.len() {
        if rows[index].at <= rows[index - 1].at {
            return Err(index);
        }
    }
    Ok(())
}

/// The active premium reading at `at` from `rows` (ascending, [`validate_premium_series`]); `None` = no row yet
/// or the newest readable one is stale (UNKNOWN, module doc).
pub fn evaluate_cross_venue_reading(
    rows: &[PremiumRow],
    at: Ts,
    policy: &CrossVenuePolicy,
) -> Option<CrossVenueReading> {
    let end = rows.partition_point(|row| row.at <= at);
    let last = rows[..end].last()?;
    if at.0 - last.at.0 > policy.max_age.0 {
        return None;
    }
    let premium = last.premium_vs_perp_pct_e8;
    let direction = if premium > policy.premium_threshold_e8 {
        CrossVenueDirection::SupportsLong
    } else if premium < -policy.premium_threshold_e8 {
        CrossVenueDirection::SupportsShort
    } else {
        CrossVenueDirection::Neutral
    };
    Some(CrossVenueReading {
        direction,
        premium_vs_perp_pct_e8: premium,
        available_at: last.at,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(at_us: i64, premium_e8: i64) -> PremiumRow {
        PremiumRow {
            at: Ts(at_us),
            premium_vs_perp_pct_e8: premium_e8,
        }
    }

    #[test]
    fn a_premium_above_threshold_supports_long_and_below_negative_threshold_supports_short() {
        let policy = CrossVenuePolicy::INITIAL;
        let rows = [row(0, 10_000_000)];
        assert_eq!(
            evaluate_cross_venue_reading(&rows, Ts(0), &policy).map(|r| r.direction),
            Some(CrossVenueDirection::SupportsLong)
        );
        let rows = [row(0, -10_000_000)];
        assert_eq!(
            evaluate_cross_venue_reading(&rows, Ts(0), &policy).map(|r| r.direction),
            Some(CrossVenueDirection::SupportsShort)
        );
    }

    #[test]
    fn a_premium_inside_the_threshold_is_neutral_not_unknown() {
        let policy = CrossVenuePolicy::INITIAL;
        let rows = [row(0, 1_000_000)];
        assert_eq!(
            evaluate_cross_venue_reading(&rows, Ts(0), &policy).map(|r| r.direction),
            Some(CrossVenueDirection::Neutral)
        );
    }

    #[test]
    fn no_row_yet_or_a_stale_row_is_unknown() {
        let policy = CrossVenuePolicy::INITIAL;
        assert_eq!(evaluate_cross_venue_reading(&[], Ts(0), &policy), None);
        let rows = [row(0, 10_000_000)];
        let stale = Ts(policy.max_age.0 + 1);
        assert_eq!(evaluate_cross_venue_reading(&rows, stale, &policy), None);
    }

    #[test]
    fn a_row_after_at_is_never_read() {
        let policy = CrossVenuePolicy::INITIAL;
        let rows = [row(1_000, 10_000_000)];
        assert_eq!(evaluate_cross_venue_reading(&rows, Ts(0), &policy), None);
    }

    #[test]
    fn unordered_rows_are_refused() {
        let rows = [row(1, 0), row(0, 0)];
        assert_eq!(validate_premium_series(&rows), Err(1));
    }
}
