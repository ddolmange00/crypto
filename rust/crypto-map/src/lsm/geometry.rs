//! Close bands, shapes and `A`-scaled distances (STRATEGY §3 OBS-05 "종가 대역" · "형태"; OBS-04
//! 척도 ε · n_arm / n_leave · 리테스트 띠). Prices stay integer `Px`; an `A` multiple converts once
//! with ceil (ARCHITECTURE.md §5-2 "ε·버퍼 ceil"); comparisons run in `i128` so `hi + ε` and the
//! range ratios never overflow and never round.
use crypto_domain::level::{ApproachSide, EpisodeGeom, HeldShape, StructuralRole};
use crypto_domain::num::{E8, NumError, Px, Rate, Rounding};
use serde::{Deserialize, Serialize};

use crate::policy::LsmPolicy;

/// Close band on the frozen geometry (OBS-05 "종가 대역"; `a = BELOW` rows, `a = ABOVE` mirrored).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum CloseBand {
    /// BELOW `c < lo` · ABOVE `c > hi`: outside on the approach side.
    NearOut,
    /// BELOW `lo ≤ c ≤ mid` · ABOVE `mid ≤ c ≤ hi`.
    NearHalf,
    /// BELOW `mid < c ≤ hi` · ABOVE `lo ≤ c < mid`.
    FarHalf,
    /// BELOW `hi < c < hi + ε` · ABOVE `lo − ε < c < lo`.
    Dead,
    /// BELOW `c ≥ hi + ε` · ABOVE `c ≤ lo − ε`: the CLOSE_BREAK area.
    Beyond,
}

/// Low, high and close of the bar a row reads.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PriceRange {
    pub low: Px,
    pub high: Px,
    pub close: Px,
}

fn wide(px: Px) -> i128 {
    i128::from(px.0)
}

/// `rate · A` on the e8 grid, ceil (OBS-04 척도: every `A` multiple is a buffer).
pub fn compute_a_multiple(rate: Rate, a: f64) -> Result<Px, NumError> {
    Px::from_stat(rate.to_f64() * a, Rounding::Ceil)
}

/// ε = max(tick, `lsm.eps_k` · A), ceil (OBS-04 척도 ε) — the zone-independent form (no
/// uncertainty term; callers without a zone band, and every caller at `eps_uncertainty_c` = 0).
pub fn compute_eps(a: f64, tick: Px, policy: &LsmPolicy) -> Result<Px, NumError> {
    Ok(compute_a_multiple(policy.eps_k, a)?.max(tick))
}

/// ε of a zone band `[lo, hi]` = max(tick, `lsm.eps_k` · A + `lsm.eps_uncertainty_c` ·
/// uncertainty), uncertainty = (hi − lo) / 2, the band half-width (Arm A `Level.uncertainty`,
/// `structure/book.py:168` VP bin/2 · `:217` pivot-cluster (high − low)/2 · `:330` merged
/// (hi − lo)/2). Each term ceils; at `eps_uncertainty_c` = 0 this is [`compute_eps`] exactly
/// (ablation ⑯ only, STRATEGY PB-CORE "구역 불확실성 항을 더한 ε는 절제 ⑯으로만").
pub fn compute_zone_eps(
    a: f64,
    tick: Px,
    (lo, hi): (Px, Px),
    policy: &LsmPolicy,
) -> Result<Px, NumError> {
    let base = compute_a_multiple(policy.eps_k, a)?;
    let width = wide(hi) - wide(lo);
    let scaled = i128::from(policy.eps_uncertainty_c.0) * width;
    let divisor = 2 * i128::from(E8);
    let term = scaled.div_euclid(divisor) + i128::from(scaled.rem_euclid(divisor) != 0);
    let term = i64::try_from(term).map_err(|_| NumError::Overflow {
        op: "eps uncertainty",
    })?;
    Ok(base.checked_add(Px(term))?.max(tick))
}

/// OBS-05 "종가 대역" of `close` for approach side `a`.
pub fn evaluate_close_band(close: Px, geom: &EpisodeGeom, a: ApproachSide) -> CloseBand {
    let (c, lo, hi, mid, eps) = (
        wide(close),
        wide(geom.lo),
        wide(geom.hi),
        wide(geom.mid),
        wide(geom.eps),
    );
    match a {
        ApproachSide::Below if c < lo => CloseBand::NearOut,
        ApproachSide::Below if c <= mid => CloseBand::NearHalf,
        ApproachSide::Below if c <= hi => CloseBand::FarHalf,
        ApproachSide::Below if c < hi + eps => CloseBand::Dead,
        ApproachSide::Below => CloseBand::Beyond,
        ApproachSide::Above if c > hi => CloseBand::NearOut,
        ApproachSide::Above if c >= mid => CloseBand::NearHalf,
        ApproachSide::Above if c >= lo => CloseBand::FarHalf,
        ApproachSide::Above if c > lo - eps => CloseBand::Dead,
        ApproachSide::Above => CloseBand::Beyond,
    }
}

/// Distance from `price` to the band `[lo, hi]` (0 inside).
pub fn compute_band_distance(price: Px, lo: Px, hi: Px) -> i128 {
    if price < lo {
        wide(lo) - wide(price)
    } else if price > hi {
        wide(price) - wide(hi)
    } else {
        0
    }
}

/// Side of the band `price` lies on; `None` inside `[lo, hi]`.
pub fn evaluate_price_side(price: Px, lo: Px, hi: Px) -> Option<ApproachSide> {
    if price < lo {
        Some(ApproachSide::Below)
    } else if price > hi {
        Some(ApproachSide::Above)
    } else {
        None
    }
}

/// The bar range meets `[lo, hi]` (L02 · L16 touch).
pub fn is_range_touching(range: &PriceRange, lo: Px, hi: Px) -> bool {
    range.low <= hi && range.high >= lo
}

/// The side a bar lying wholly outside `[lo, hi]` left the band to; `None` while it touches.
pub fn read_departure_side(range: &PriceRange, lo: Px, hi: Px) -> Option<ApproachSide> {
    if range.low > hi {
        Some(ApproachSide::Above)
    } else if range.high < lo {
        Some(ApproachSide::Below)
    } else {
        None
    }
}

/// The whole bar lies outside `[lo, hi]` on the approach side (L16 separation).
pub fn is_range_outside_on_side(range: &PriceRange, lo: Px, hi: Px, a: ApproachSide) -> bool {
    match a {
        ApproachSide::Below => range.high < lo,
        ApproachSide::Above => range.low > hi,
    }
}

/// The whole bar range is BEYOND (L03 "이번 봉 범위 전체가 BEYOND").
pub fn is_range_beyond(range: &PriceRange, geom: &EpisodeGeom, a: ApproachSide) -> bool {
    let low_band = evaluate_close_band(range.low, geom, a);
    let high_band = evaluate_close_band(range.high, geom, a);
    low_band == CloseBand::Beyond && high_band == CloseBand::Beyond
}

/// The whole bar lies past the retest band `[hi, hi + retest_band_k·A]` (a = BELOW; mirror
/// `[lo − retest_band_k·A, lo]`): one bar of the `departure_ok` run (OBS-05 "형태").
pub fn is_range_past_retest_band(
    range: &PriceRange,
    geom: &EpisodeGeom,
    a: ApproachSide,
    band: Px,
) -> bool {
    match a {
        ApproachSide::Below => wide(range.low) > wide(geom.hi) + wide(band),
        ApproachSide::Above => wide(range.high) < wide(geom.lo) - wide(band),
    }
}

/// `part ≥ k · whole` exactly (`k` e8).
fn is_share_at_least(part: i128, whole: i128, k: Rate) -> bool {
    part * i128::from(E8) >= i128::from(k.0) * whole
}

/// L06 shape of a NEAR_OUT close (OBS-05 "형태"). Precedence SWEEP > REJECT > DEPART (module doc).
pub fn evaluate_held_shape(
    range: &PriceRange,
    geom: &EpisodeGeom,
    a: ApproachSide,
    policy: &LsmPolicy,
) -> Result<Option<HeldShape>, NumError> {
    let depart = wide(compute_a_multiple(policy.depart_k, geom.a_f64)?);
    let (low, high, c) = (wide(range.low), wide(range.high), wide(range.close));
    let (lo, hi) = (wide(geom.lo), wide(geom.hi));
    let span = high - low;
    let (sweep, reject, departed) = match a {
        ApproachSide::Below => (
            high > hi && c < lo,
            high >= lo && c < lo && is_share_at_least(high - c, span, policy.shape_k),
            c <= lo - depart,
        ),
        ApproachSide::Above => (
            low < lo && c > hi,
            low <= hi && c > hi && is_share_at_least(c - low, span, policy.shape_k),
            c >= hi + depart,
        ),
    };
    Ok(if sweep {
        Some(HeldShape::Sweep)
    } else if reject {
        Some(HeldShape::Reject)
    } else if departed {
        Some(HeldShape::Depart)
    } else {
        None
    })
}

/// L11 bar test: bar low within the retest band ∧ `c ≥ hi` ∧ HOLD_SHAPE (a = BELOW; mirror).
/// `departure_ok` is checked by the caller.
pub fn is_retest_hold(
    range: &PriceRange,
    geom: &EpisodeGeom,
    a: ApproachSide,
    policy: &LsmPolicy,
) -> Result<bool, NumError> {
    let band = wide(compute_a_multiple(policy.retest_band_k, geom.a_f64)?);
    let (low, high, c) = (wide(range.low), wide(range.high), wide(range.close));
    let (lo, hi) = (wide(geom.lo), wide(geom.hi));
    let span = high - low;
    Ok(match a {
        ApproachSide::Below => {
            low <= hi + band && c >= hi && is_share_at_least(c - low, span, policy.shape_k)
        }
        ApproachSide::Above => {
            high >= lo - band && c <= lo && is_share_at_least(high - c, span, policy.shape_k)
        }
    })
}

pub fn flip_side(a: ApproachSide) -> ApproachSide {
    match a {
        ApproachSide::Above => ApproachSide::Below,
        ApproachSide::Below => ApproachSide::Above,
    }
}

/// Role the zone plays for an approach from `a` (OBS-04 역할: a = BELOW tests resistance).
pub fn evaluate_tested_role(a: ApproachSide) -> StructuralRole {
    match a {
        ApproachSide::Below => StructuralRole::Resistance,
        ApproachSide::Above => StructuralRole::Support,
    }
}

pub fn flip_role(role: StructuralRole) -> StructuralRole {
    match role {
        StructuralRole::Resistance => StructuralRole::Support,
        StructuralRole::Support => StructuralRole::Resistance,
    }
}
