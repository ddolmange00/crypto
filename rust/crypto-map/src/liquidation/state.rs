//! One accumulator of the liquidation map: price buckets of estimated liquidation notional, long
//! side (below entry) and short side (above entry), advanced one 5m interval at a time
//! ([`LiqAccumulator::apply_interval`]). Integer arithmetic only (Money e8 in `i128`, rates in ppm /
//! ppb); no transcendental (ARCHITECTURE §5-4).
//!
//! Per interval, in this order:
//! 1. **Decay** every bucket by `decay_per_step_ppb` (R1 §1.6 `H·exp(-Δ/τ)` as a per-step factor).
//! 2. Per minute, in time order: **consume** the buckets the minute's range reached (a long-side
//!    bucket whose midpoint is ≥ the minute low, a short-side bucket whose midpoint is ≤ its high —
//!    R1 §1.6 `crossed_fraction` taken at bucket granularity with the midpoint rule, so a repeat of
//!    the same range is a no-op), then **add** the minute's share of each venue's positive OI step
//!    at the minute's VWAP (cells created in a minute are not consumed by that same minute: the
//!    order inside a minute is unknown).
//! 3. **Reduce** every bucket by the combined OI decrease share net of the mass consumed in the
//!    interval (Arm A `liquidation_estimate.py` "open_interest_reduction proportional to the share of
//!    open interest that closed"; netting is a decision here — a drop the interval's liquidations
//!    already explain is not taken twice).
use std::collections::BTreeMap;

use crypto_domain::num::{Money, Px, Ts};

use super::LiqMapError;
use super::interval::{IntervalPlan, VenueStep};
use super::policy::LiqMapPolicy;

const PPM: i128 = 1_000_000;
const PPB: i128 = 1_000_000_000;
const E8: i128 = 100_000_000;
fn arithmetic_overflow() -> LiqMapError {
    LiqMapError::Order {
        detail: "liquidation input arithmetic overflow",
    }
}

/// Per-bucket mass of one side.
type Side = BTreeMap<i64, i128>;

/// One accumulator (canonical epoch start `epoch`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LiqAccumulator {
    pub(crate) epoch: Ts,
    /// Bucket width (Px e8), fixed by the first entry price the accumulator sees.
    pub(crate) width: Option<i64>,
    pub(crate) long: Side,
    pub(crate) short: Side,
    /// End of the last applied interval.
    pub(crate) processed_end: Ts,
    /// Admission instant of the last applied interval.
    pub(crate) processed_admitted: Ts,
    pub(crate) intervals: u32,
    pub(crate) intervals_with_oi: u32,
    pub(crate) intervals_with_venue: u32,
}

/// Mass removed by a minute's range.
fn consume_side(side: &mut Side, keys: Vec<i64>) -> i128 {
    keys.into_iter().filter_map(|key| side.remove(&key)).sum()
}

impl LiqAccumulator {
    pub(crate) fn new(epoch: Ts) -> LiqAccumulator {
        LiqAccumulator {
            epoch,
            width: None,
            long: BTreeMap::new(),
            short: BTreeMap::new(),
            processed_end: epoch,
            processed_admitted: epoch,
            intervals: 0,
            intervals_with_oi: 0,
            intervals_with_venue: 0,
        }
    }

    /// Removes the buckets a minute ranging `[low, high]` reached (module docs); returns the mass.
    pub(crate) fn consume_range(&mut self, low: Px, high: Px) -> i128 {
        let Some(width) = self.width else {
            return 0;
        };
        let half = width / 2;
        // Long side: midpoint `k·w + w/2 ≥ low` ⇔ `k ≥ ceil((low − w/2) / w)`.
        let first = (low.0 - half + width - 1).div_euclid(width);
        let long_keys: Vec<i64> = self.long.range(first..).map(|(k, _)| *k).collect();
        // Short side: midpoint ≤ high ⇔ `k ≤ floor((high − w/2) / w)`.
        let last = (high.0 - half).div_euclid(width);
        let short_keys: Vec<i64> = self.short.range(..=last).map(|(k, _)| *k).collect();
        consume_side(&mut self.long, long_keys) + consume_side(&mut self.short, short_keys)
    }

    fn scale(&mut self, keep_num: i128, keep_den: i128, floor: Money) -> Result<(), LiqMapError> {
        for side in [&mut self.long, &mut self.short] {
            for mass in side.values_mut() {
                *mass = mass.checked_mul(keep_num).ok_or_else(arithmetic_overflow)? / keep_den;
            }
            side.retain(|_, mass| *mass >= floor.0 && *mass > 0);
        }
        Ok(())
    }

    fn ensure_width(&mut self, entry: Px, bucket_bp: i64) -> Result<(), LiqMapError> {
        if self.width.is_none() {
            self.width = Some(
                i64::try_from(i128::from(entry.0) * i128::from(bucket_bp) / 10_000)
                    .map_err(|_| arithmetic_overflow())?
                    .max(1),
            );
        }
        Ok(())
    }

    fn add_mass(&mut self, is_long: bool, price: i64, mass: i128) -> Result<(), LiqMapError> {
        let Some(width) = self.width else {
            return Ok(());
        };
        if price <= 0 || mass <= 0 {
            return Ok(());
        }
        let side = if is_long {
            &mut self.long
        } else {
            &mut self.short
        };
        let total = side.entry(price.div_euclid(width)).or_default();
        *total = total.checked_add(mass).ok_or_else(arithmetic_overflow)?;
        Ok(())
    }

    /// Adds the new leveraged exposure `notional` opened at `entry` (module docs, step 2).
    fn add_exposure(
        &mut self,
        entry: Px,
        notional: i128,
        p_long_ppm: i128,
        step: &VenueStep,
    ) -> Result<(), LiqMapError> {
        for tier in step.tiers.iter() {
            let base = notional
                .checked_mul(i128::from(tier.weight_ppm))
                .ok_or_else(arithmetic_overflow)?
                / PPM;
            let long_mass = base
                .checked_mul(p_long_ppm)
                .ok_or_else(arithmetic_overflow)?
                / PPM;
            let short_mass = base - long_mass;
            if let Some(price) = compute_liq_price(entry, tier.leverage, step.mmr_ppm, true) {
                self.add_mass(true, price, long_mass)?;
            }
            if let Some(price) = compute_liq_price(entry, tier.leverage, step.mmr_ppm, false) {
                self.add_mass(false, price, short_mass)?;
            }
        }
        Ok(())
    }

    /// Applies one 5m interval (module docs).
    pub(crate) fn apply_interval(
        &mut self,
        plan: &IntervalPlan,
        policy: &LiqMapPolicy,
    ) -> Result<(), LiqMapError> {
        if plan.start < self.processed_end {
            return Err(LiqMapError::Order {
                detail: "interval before the accumulator's processed end",
            });
        }
        let mass_before = self
            .long
            .values()
            .chain(self.short.values())
            .try_fold(0i128, |n, m| n.checked_add(*m))
            .ok_or_else(arithmetic_overflow)?;
        self.scale(
            i128::from(policy.decay_per_step_ppb),
            PPB,
            policy.prune_floor,
        )?;
        let mut consumed = 0i128;
        for slice in &plan.slices {
            consumed += self.consume_range(slice.low, slice.high);
            self.ensure_width(slice.vwap, plan.bucket_bp)?;
            for step in plan.venues.iter().filter(|v| v.delta > 0) {
                let coins = step
                    .delta
                    .checked_mul(slice.volume_share_num)
                    .ok_or_else(arithmetic_overflow)?
                    / plan.volume_total.max(1);
                let notional = coins
                    .checked_mul(i128::from(slice.vwap.0))
                    .ok_or_else(arithmetic_overflow)?
                    / E8;
                self.add_exposure(slice.vwap, notional, i128::from(slice.p_long_ppm), step)?;
            }
        }
        if let Some(share_ppm) = plan.checked_reduction_share_ppm()? {
            let consumed_ppm = if mass_before > 0 {
                consumed.checked_mul(PPM).ok_or_else(arithmetic_overflow)? / mass_before
            } else {
                0
            };
            let net = (share_ppm - consumed_ppm).clamp(0, PPM);
            self.scale(PPM - net, PPM, policy.prune_floor)?;
        }
        self.long
            .values()
            .chain(self.short.values())
            .try_fold(0i128, |n, m| n.checked_add(*m))
            .and_then(|total| total.checked_mul(PPB))
            .ok_or_else(arithmetic_overflow)?;
        self.intervals += 1;
        self.intervals_with_oi += u32::from(plan.has_primary_oi);
        self.intervals_with_venue += u32::from(plan.has_venue_oi);
        self.processed_end = plan.end;
        self.processed_admitted = plan.admitted_at;
        Ok(())
    }
}

/// Isolated-equivalent liquidation price of a position opened at `entry` with leverage `leverage`
/// and maintenance rate `mmr_ppm`, maintenance amount 0 (R1 §1.4; Binance FAQ "How to Calculate
/// Liquidation Price of USDⓈ-M Futures Contracts": long `E·(1 − 1/L) / (1 − m)`, short
/// `E·(1 + 1/L) / (1 + m)`; the same form as Hyperliquid's `liq_price = price − side ·
/// margin_available / position_size / (1 − l · side)`). `None` when the position would be
/// liquidated at entry (maintenance ≥ initial margin) or the price is not positive.
pub fn compute_liq_price(entry: Px, leverage: u32, mmr_ppm: i64, is_long: bool) -> Option<i64> {
    let lev = i128::from(leverage);
    let m = i128::from(mmr_ppm);
    if lev <= 1 || m * lev >= PPM {
        return None;
    }
    let e = i128::from(entry.0);
    let price = if is_long {
        e * (lev - 1) * PPM / (lev * (PPM - m))
    } else {
        e * (lev + 1) * PPM / (lev * (PPM + m))
    };
    i64::try_from(price).ok().filter(|p| *p > 0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn liquidation_price_matches_the_isolated_formula() {
        let entry = Px(100_000 * 100_000_000);
        // 10x long, mmr 0.4 %: 100000 · 0.9 / 0.996 = 90361.44…
        assert_eq!(
            compute_liq_price(entry, 10, 4_000, true),
            Some(9_036_144_578_313)
        );
        // 10x short: 100000 · 1.1 / 1.004 = 109561.75…
        assert_eq!(
            compute_liq_price(entry, 10, 4_000, false),
            Some(10_956_175_298_804)
        );
        // 100x with a 1 % maintenance rate is liquidated at entry: no level.
        assert_eq!(compute_liq_price(entry, 100, 10_000, true), None);
    }
}
