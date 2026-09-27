//! Zone pressure: map producer 7 as a strength modifier of an existing zone (STRATEGY OBS-03 #7 —
//! it never creates a level). The band read for a zone `[lo, hi]` of width `w` is the zone plus
//! `zone_beyond_widths · w` past its far edge — below a support, above a resistance ([`ZoneSide`]):
//! liquidations of positions opened at a level rest just past it, which is where price arriving at
//! the zone would trigger them. The band is a liquidation cluster when its mean bucket mass is in
//! the top quintile of the bucket masses around it (±`zone_view_span_bp`, the "bright band" reading
//! of a vendor heat map — CoinGlass liquidation heatmap, Hyblock liquidation levels) and it holds a
//! material share of that mass. A statistic of `D_ESTIMATED` inputs: never a probability, size or
//! score (STRATEGY §10 EVID-04, I14).
use crypto_domain::num::{Money, Px};

use super::LiqMapError;
use super::policy::LiqMapPolicy;
use super::runner::LiqMapSnapshot;

const PPM: i128 = 1_000_000;

/// Where the zone sits for the card reading it: a support (price above it, band extends down) or a
/// resistance (price below it, band extends up).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ZoneSide {
    Support,
    Resistance,
}

/// The pressure reading of one band.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ZonePressure {
    pub band_long: Money,
    pub band_short: Money,
    /// The band's mean bucket mass over the view's cluster-percentile bucket mass (ppm); `None`
    /// when that percentile is 0 (a view mostly empty).
    pub percentile_ratio_ppm: Option<i128>,
    /// Band mass over the mass within the view span (ppm).
    pub share_ppm: i128,
    pub is_cluster: bool,
}

fn mass_between(snapshot: &LiqMapSnapshot, lo: i64, hi: i64) -> (i128, i128) {
    snapshot
        .buckets
        .iter()
        .filter(|b| (lo..=hi).contains(&b.mid()))
        .fold((0, 0), |(l, s), b| (l + b.long_liq.0, s + b.short_liq.0))
}

/// The `percentile_ppm` bucket mass of the view `[lo, hi]`, empty bucket slots counted as 0.
fn view_percentile(snapshot: &LiqMapSnapshot, lo: i64, hi: i64, percentile_ppm: i64) -> i128 {
    let width = snapshot.bucket_width.0.max(1);
    let slots = usize::try_from((hi - lo) / width + 1).unwrap_or(0);
    let mut masses: Vec<i128> = snapshot
        .buckets
        .iter()
        .filter(|b| (lo..=hi).contains(&b.mid()))
        .map(|b| b.total())
        .collect();
    masses.resize(slots.max(masses.len()), 0);
    masses.sort();
    let rank = i128::try_from(masses.len().saturating_sub(1)).unwrap_or(0)
        * i128::from(percentile_ppm)
        / PPM;
    masses
        .get(usize::try_from(rank).unwrap_or(0))
        .copied()
        .unwrap_or(0)
}

/// The pressure of the band read for zone `[lo, hi]` on `side` (module docs); `None` when the
/// snapshot's OI coverage is below the policy floor or the band holds no mass.
pub fn evaluate_zone_pressure(
    snapshot: &LiqMapSnapshot,
    (lo, hi): (Px, Px),
    side: ZoneSide,
    policy: &LiqMapPolicy,
) -> Result<Option<ZonePressure>, LiqMapError> {
    if hi < lo {
        return Err(LiqMapError::Order {
            detail: "zone band lo <= hi",
        });
    }
    if snapshot.oi_coverage_ppm() < policy.min_oi_coverage_ppm {
        return Ok(None);
    }
    let bucket = snapshot.bucket_width.0.max(1);
    let width = (hi.0 - lo.0).max(bucket);
    let beyond = width * policy.zone_beyond_widths;
    let (band_lo, band_hi) = match side {
        ZoneSide::Support => (lo.0 - beyond, hi.0.max(lo.0 + bucket)),
        ZoneSide::Resistance => (lo.0.min(hi.0 - bucket), hi.0 + beyond),
    };
    let (band_long, band_short) = mass_between(snapshot, band_lo, band_hi);
    let band = band_long + band_short;
    if band <= 0 {
        return Ok(None);
    }
    let mid = lo.0 + (hi.0 - lo.0) / 2;
    let span = i64::try_from(i128::from(mid) * i128::from(policy.zone_view_span_bp) / 10_000)
        .unwrap_or(i64::MAX);
    let (view_l, view_s) = mass_between(snapshot, mid - span, mid + span);
    let view = (view_l + view_s).max(band);
    let share = band * PPM / view;
    let band_buckets = i128::from(((band_hi - band_lo) / bucket).max(1));
    let percentile = view_percentile(
        snapshot,
        mid - span,
        mid + span,
        policy.zone_cluster_percentile_ppm,
    );
    let ratio = (percentile > 0).then(|| band * PPM / (band_buckets * percentile));
    let bright = ratio.is_none_or(|r| r >= PPM);
    Ok(Some(ZonePressure {
        band_long: Money(band_long),
        band_short: Money(band_short),
        percentile_ratio_ppm: ratio,
        share_ppm: share,
        is_cluster: bright && share >= i128::from(policy.zone_min_share_ppm),
    }))
}
