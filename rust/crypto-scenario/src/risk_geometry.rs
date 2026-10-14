//! Risk geometry: thesis line I, emergency line E, `u(P)`, `cost(P)`, the room gate and the
//! room-limit price p* (STRATEGY §5 SC-CORE 「논지선 I와 비상선 E」 · 「사이징」 · 「여지 게이트와
//! room-limit 가격 p*」; §9 EXEC-00 1; ARCHITECTURE §1-3 row `emergency_line`·`u_cost`·
//! `entry_cost`·`room_gate`·`room_limit_price`; PLAN I26 C50-02, T40c · T98). Pure, no Equity.
//!
//! Exactness: every money-per-unit quantity is a [`PriceE16`] = e8 price × 1e8, so `f·P` with an
//! e8 fee rate is the exact integer `f.0 · P.0` and the gate
//! `net_room_r ≥ r ∧ target ≥ k·cost` is decided by integer comparisons without rounding
//! (`S·(target − cost) ≥ r.0·u` and `S·target ≥ k.0·cost`, `S = 1e8`). p* and the cost bound are the
//! same inequalities solved for `P.0` (`P.0·D ≤ N`), so the tick-aligned limit passes and one tick
//! beyond fails (T98).
//!
//! Rounding (ARCHITECTURE §5-2): E outward (`stop_outward`), buffers and `m·A` ceil, slip ceil
//! (unfavourable), funding paid ceil, long entry limits floor / short ceil. `net_room_r` as a
//! [`Rate`] is floored and only reported; the verdict never reads it.
//!
//! Decisions (canon silent):
//! - `target` is signed (`T1_near − P` long, `P − T1_near` short): a target at or behind the entry
//!   fails (FX-0918-A "Ztop RF" row, net −0.131).
//! - Fail class: target ≤ 0 → ROOM_FAIL; target < k·cost → COST_FAIL; else net < r → ROOM_FAIL (the
//!   FX-0918-A table labels "T78315 RB" (both fail, target > 0) COST_FAIL and "Ztop RF" (target < 0)
//!   ROOM_FAIL).
//! - Slip with BOOK MISSING (H1 tier): the `spread_p95` term is absent, slip = `0.5·ATR_1m`; with
//!   1m MISSING the ATR term is `0.2·ATR_5m` and still `max`-ed with a present spread term (the
//!   canon replaces the 1m term only). Neither ATR → no slip (the caller records
//!   INCOMPLETE_PROFILE).
//! - `f_pay_est` is side-signed from the funding estimate (positive = longs pay): long pays
//!   `+f`, short pays `−f`; `max(0, ·)` as written. The rate over the hold is
//!   `f_pay · H_exp / 8h`, ceil (paid).
use crypto_domain::num::stop_outward;
use crypto_domain::num::{Dur, NumError, Px, Rate, Rounding, ceil_to_tick, floor_to_tick};
use crypto_domain::symbol::Side;

/// `S` = 1e8: e8 rate scale and the e8 → e16 price multiplier.
const SCALE: i128 = 100_000_000;

/// Money per unit of base in e16 (e8 price × 1e8).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord)]
pub struct PriceE16(pub i128);

impl PriceE16 {
    fn from_px(px: Px) -> Result<PriceE16, NumError> {
        mul(i128::from(px.0), SCALE).map(PriceE16)
    }

    /// Floor to the e8 grid (reporting only).
    pub fn to_px_floor(self) -> Result<Px, NumError> {
        let value = self.0.div_euclid(SCALE);
        i64::try_from(value)
            .map(Px)
            .map_err(|_| NumError::OutOfRange { target: "Px" })
    }
}

fn overflow() -> NumError {
    NumError::Overflow {
        op: "risk_geometry",
    }
}

fn mul(a: i128, b: i128) -> Result<i128, NumError> {
    a.checked_mul(b).ok_or_else(overflow)
}

fn add(a: i128, b: i128) -> Result<i128, NumError> {
    a.checked_add(b).ok_or_else(overflow)
}

fn sub(a: i128, b: i128) -> Result<i128, NumError> {
    a.checked_sub(b).ok_or_else(overflow)
}

fn wide(px: Px) -> i128 {
    i128::from(px.0)
}

fn wide_rate(rate: Rate) -> i128 {
    i128::from(rate.0)
}

/// `fees` maker / taker (STRATEGY §12 PARAM-00 `fees`, `app/fees.py:57-58`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FeeSchedule {
    /// Entry fee (post-only maker), 0.0002 `# unverified initial`.
    pub maker: Rate,
    /// Target and emergency exit fee (taker), 0.0005 `# unverified initial`.
    pub taker: Rate,
}

/// Inputs of `exec.slip` (SC-CORE 사이징 `slip`).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SlipInputs {
    /// `spread_p95`; `None` = BOOK MISSING (the H1 tier has no book).
    pub spread_p95: Option<Px>,
    /// Wilder ATR of confirmed 1m bars; `None` = 1m MISSING.
    pub atr_1m: Option<f64>,
    /// Wilder ATR of confirmed 5m bars (the 1m-missing fallback).
    pub atr_5m: Option<f64>,
}

/// `exec.slip` coefficients (STRATEGY §12 PARAM-00 `exec.slip`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SlipPolicy {
    /// `0.5·ATR_1m` `# unverified initial` (v3.1 설계 contract안).
    pub atr_1m_k: Rate,
    /// `0.2·ATR_5m` when 1m is missing `# unverified initial` (v3.1 설계 contract안).
    pub atr_5m_k: Rate,
}

/// Slip and the capability gaps it went through (card tags `BOOK_MISSING` · `M1_MISSING`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SlipEstimate {
    pub slip: Px,
    pub book_missing: bool,
    pub m1_missing: bool,
}

/// `k · A` (an ATR-scaled buffer or slip), ceil (ARCHITECTURE §5-2); `A` finite and > 0.
pub fn compute_a_buffer(k: Rate, a: f64) -> Result<Px, NumError> {
    if !a.is_finite() || a <= 0.0 {
        return Err(NumError::NonFinite);
    }
    Px::from_stat(k.to_f64() * a, Rounding::Ceil)
}

/// `slip = max(spread_p95, 0.5·ATR_1m)`; 1m missing → ATR term `0.2·ATR_5m`; BOOK missing → no
/// spread term (module decisions). `None` when no ATR is available.
pub fn estimate_slip(
    inputs: SlipInputs,
    policy: SlipPolicy,
) -> Result<Option<SlipEstimate>, NumError> {
    let (atr_term, m1_missing) = match (inputs.atr_1m, inputs.atr_5m) {
        (Some(atr_1m), _) => (compute_a_buffer(policy.atr_1m_k, atr_1m)?, false),
        (None, Some(atr_5m)) => (compute_a_buffer(policy.atr_5m_k, atr_5m)?, true),
        (None, None) => return Ok(None),
    };
    let slip = inputs
        .spread_p95
        .map_or(atr_term, |spread| spread.max(atr_term));
    Ok(Some(SlipEstimate {
        slip,
        book_missing: inputs.spread_p95.is_none(),
        m1_missing,
    }))
}

/// Funding over the expected hold (SC-CORE `fund_rate`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FundingEstimate {
    pub fund_rate: Rate,
    /// FUNDING MISSING → the fallback was used (`ESTIMATED`).
    pub estimated: bool,
}

/// `fund_rate = max(0, f_pay_est) × H_exp / interval`, ceil (paid). `funding_per_interval = None`
/// = FUNDING MISSING → `fallback` paid in either direction.
pub fn estimate_fund_rate(
    side: Side,
    funding_per_interval: Option<Rate>,
    hold: Dur,
    fallback: Rate,
    interval: Dur,
) -> Result<FundingEstimate, NumError> {
    if interval.0 <= 0 {
        return Err(NumError::NotPositive {
            what: "funding interval",
        });
    }
    if hold.0 < 0 {
        return Err(NumError::Negative {
            what: "expected hold",
        });
    }
    let (per_interval, estimated) = match funding_per_interval {
        Some(funding) => {
            let paid = match side {
                Side::Long => wide_rate(funding),
                Side::Short => -wide_rate(funding),
            };
            (paid.max(0), false)
        }
        None => (wide_rate(fallback).max(0), true),
    };
    let numerator = mul(per_interval, i128::from(hold.0))?;
    let denominator = i128::from(interval.0);
    let quotient = numerator.div_euclid(denominator);
    let rate = if numerator.rem_euclid(denominator) == 0 {
        quotient
    } else {
        add(quotient, 1)?
    };
    let fund_rate = i64::try_from(rate)
        .map(Rate)
        .map_err(|_| NumError::OutOfRange { target: "Rate" })?;
    Ok(FundingEstimate {
        fund_rate,
        estimated,
    })
}

/// `I_long = lo − ε`, `I_short = hi + ε` (SC-CORE 논지선 I; e8, not an order price).
pub fn compute_thesis_line(side: Side, lo: Px, hi: Px, eps: Px) -> Result<Px, NumError> {
    match side {
        Side::Long => lo.checked_sub(eps),
        Side::Short => hi.checked_add(eps),
    }
}

/// `E_long = min(I, sweep_low_since_TOUCH) − max(m·A_pin, tick)`, short mirrored, aligned
/// outward (SC-CORE 비상선 E; `emergency_line`). `sweep = None` before a TOUCH.
pub fn emergency_line(
    side: Side,
    thesis: Px,
    sweep: Option<Px>,
    a_pin: f64,
    emergency_m: Rate,
    tick: Px,
) -> Result<Px, NumError> {
    let buffer = compute_a_buffer(emergency_m, a_pin)?.max(tick);
    let raw = match side {
        Side::Long => sweep
            .map_or(thesis, |low| thesis.min(low))
            .checked_sub(buffer)?,
        Side::Short => sweep
            .map_or(thesis, |high| thesis.max(high))
            .checked_add(buffer)?,
    };
    stop_outward(raw, tick, side)
}

/// SC-CORE ④ / I5: `|entry − E| > |entry − I| + tick`.
pub fn is_profile_complete(entry: Px, thesis: Px, emergency: Px, tick: Px) -> bool {
    let to_e = (wide(entry) - wide(emergency)).abs();
    let to_i = (wide(entry) - wide(thesis)).abs();
    to_e > to_i + wide(tick)
}

/// Cost inputs shared by `u(P)`, `cost(P)` and p*.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CostTerms {
    pub fees: FeeSchedule,
    pub slip: Px,
    pub fund_rate: Rate,
}

/// `u(P) = |P − E| + slip + f_m·P + f_t·E` (SC-CORE 사이징; `u_cost`).
pub fn u_cost(entry: Px, emergency: Px, terms: &CostTerms) -> Result<PriceE16, NumError> {
    let distance = mul((wide(entry) - wide(emergency)).abs(), SCALE)?;
    let slip = mul(wide(terms.slip), SCALE)?;
    let entry_fee = mul(wide_rate(terms.fees.maker), wide(entry))?;
    let exit_fee = mul(wide_rate(terms.fees.taker), wide(emergency))?;
    add(add(distance, slip)?, add(entry_fee, exit_fee)?).map(PriceE16)
}

/// `cost(P) = f_m·P + f_t·T1_near + slip + fund_rate·P` (SC-CORE 여지 게이트; `entry_cost`).
pub fn entry_cost(entry: Px, t1_near: Px, terms: &CostTerms) -> Result<PriceE16, NumError> {
    let entry_fee = mul(wide_rate(terms.fees.maker), wide(entry))?;
    let target_fee = mul(wide_rate(terms.fees.taker), wide(t1_near))?;
    let slip = mul(wide(terms.slip), SCALE)?;
    let funding = mul(wide_rate(terms.fund_rate), wide(entry))?;
    add(add(entry_fee, target_fee)?, add(slip, funding)?).map(PriceE16)
}

/// Signed `target(P)`: `T1_near − P` long, `P − T1_near` short (module decision).
pub fn target_value(side: Side, entry: Px, t1_near: Px) -> Result<PriceE16, NumError> {
    let distance = match side {
        Side::Long => t1_near.checked_sub(entry)?,
        Side::Short => entry.checked_sub(t1_near)?,
    };
    PriceE16::from_px(distance)
}

/// Gate thresholds: `room_min_r[align]` and `card.cost_multiple`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct GateThresholds {
    pub room_min_r: Rate,
    pub cost_multiple: Rate,
}

/// Room gate verdict (SC-CORE ③ and module decision "Fail class").
#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, serde::Serialize, serde::Deserialize,
)]
pub enum RoomVerdict {
    Pass,
    RoomFail,
    CostFail,
}

/// Gate values at one price (the FX-0918-A card table columns).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct GateReading {
    pub entry: Px,
    pub emergency: Px,
    pub t1_near: Px,
    pub u: PriceE16,
    pub target: PriceE16,
    pub cost: PriceE16,
    /// `(target − cost) / u`, floored; `None` when `u ≤ 0`.
    pub net_room_r: Option<Rate>,
    pub verdict: RoomVerdict,
}

impl GateReading {
    /// D-3 ⓐ (engine v63): the gross distance ratio to `T1_near`, `target / |entry − E|` before
    /// any cost, e8 floored — the entry score's base odds; `None` when a distance is not positive.
    pub fn compute_gross_room_r(&self) -> Option<Rate> {
        let distance = self.entry.0.checked_sub(self.emergency.0)?.checked_abs()?;
        let risk = PriceE16::from_px(Px(distance)).ok()?;
        if self.target.0 <= 0 || risk.0 <= 0 {
            return None;
        }
        let value = mul(self.target.0, SCALE).ok()?.div_euclid(risk.0);
        i64::try_from(value).ok().map(Rate)
    }
}

/// SC-CORE ③ at `entry` (`room_gate`).
pub fn room_gate(
    side: Side,
    entry: Px,
    emergency: Px,
    t1_near: Px,
    terms: &CostTerms,
    thresholds: GateThresholds,
) -> Result<GateReading, NumError> {
    let u = u_cost(entry, emergency, terms)?;
    let target = target_value(side, entry, t1_near)?;
    let cost = entry_cost(entry, t1_near, terms)?;
    let room = sub(target.0, cost.0)?;
    let net_room_r = if u.0 > 0 {
        let value = mul(room, SCALE)?.div_euclid(u.0);
        Some(Rate(i64::try_from(value).map_err(|_| overflow())?))
    } else {
        None
    };
    let cost_ok = mul(target.0, SCALE)? >= mul(wide_rate(thresholds.cost_multiple), cost.0)?;
    let room_ok = u.0 > 0 && mul(room, SCALE)? >= mul(wide_rate(thresholds.room_min_r), u.0)?;
    let verdict = if target.0 <= 0 {
        RoomVerdict::RoomFail
    } else if !cost_ok {
        RoomVerdict::CostFail
    } else if !room_ok {
        RoomVerdict::RoomFail
    } else {
        RoomVerdict::Pass
    };
    Ok(GateReading {
        entry,
        emergency,
        t1_near,
        u,
        target,
        cost,
        net_room_r,
        verdict,
    })
}

fn px_from_wide(value: i128) -> Result<Px, NumError> {
    i64::try_from(value)
        .map(Px)
        .map_err(|_| NumError::OutOfRange { target: "Px" })
}

/// `floor(n / d)` long, `ceil(n / d)` short, then aligned to the post-only side.
fn solve_limit(side: Side, numerator: i128, denominator: i128, tick: Px) -> Result<Px, NumError> {
    if denominator <= 0 {
        return Err(NumError::NotPositive {
            what: "limit denominator",
        });
    }
    let floor = numerator.div_euclid(denominator);
    match side {
        Side::Long => floor_to_tick(px_from_wide(floor)?, tick),
        Side::Short => {
            let exact = numerator.rem_euclid(denominator) == 0;
            let ceil = if exact { floor } else { add(floor, 1)? };
            ceil_to_tick(px_from_wide(ceil)?, tick)
        }
    }
}

/// p* (SC-CORE / EXEC-00 1, exact linear solution; `room_limit_price`), tick-aligned: the most
/// aggressive entry price with `net_room_r ≥ r` (long floor, short ceil). Valid for entries on
/// the target side of E.
pub fn room_limit_price(
    side: Side,
    t1_near: Px,
    emergency: Px,
    terms: &CostTerms,
    room_min_r: Rate,
    tick: Px,
) -> Result<Px, NumError> {
    let (t, e, slip) = (wide(t1_near), wide(emergency), wide(terms.slip));
    let (f_m, f_t, fund) = (
        wide_rate(terms.fees.maker),
        wide_rate(terms.fees.taker),
        wide_rate(terms.fund_rate),
    );
    let r = wide_rate(room_min_r);
    let s2 = SCALE * SCALE;
    let (numerator, denominator) = match side {
        Side::Long => {
            // N = T(S − f_t)S − slip·S² + r·E(S − f_t) − r·slip·S
            let n = sub(mul(mul(t, SCALE - f_t)?, SCALE)?, mul(slip, s2)?)?;
            let n = add(n, mul(mul(r, e)?, SCALE - f_t)?)?;
            let n = sub(n, mul(mul(r, slip)?, SCALE)?)?;
            // D = S² + f_m·S + fund·S + r(S + f_m)
            let d = add(add(s2, mul(f_m + fund, SCALE)?)?, mul(r, SCALE + f_m)?)?;
            (n, d)
        }
        Side::Short => {
            // N = T(S + f_t)S + slip·S² + r·E(S + f_t) + r·slip·S
            let n = add(mul(mul(t, SCALE + f_t)?, SCALE)?, mul(slip, s2)?)?;
            let n = add(n, mul(mul(r, e)?, SCALE + f_t)?)?;
            let n = add(n, mul(mul(r, slip)?, SCALE)?)?;
            // D = S² − f_m·S − fund·S + r(S − f_m)
            let d = add(sub(s2, mul(f_m + fund, SCALE)?)?, mul(r, SCALE - f_m)?)?;
            (n, d)
        }
    };
    solve_limit(side, numerator, denominator, tick)
}

/// `target ≥ k·cost` solved for the entry (SC-CORE "3·cost 하한"), tick-aligned.
pub fn cost_limit_price(
    side: Side,
    t1_near: Px,
    terms: &CostTerms,
    cost_multiple: Rate,
    tick: Px,
) -> Result<Px, NumError> {
    let (t, slip) = (wide(t1_near), wide(terms.slip));
    let (f_m, f_t, fund) = (
        wide_rate(terms.fees.maker),
        wide_rate(terms.fees.taker),
        wide_rate(terms.fund_rate),
    );
    let k = wide_rate(cost_multiple);
    let s2 = SCALE * SCALE;
    let (numerator, denominator) = match side {
        // P(S² + k(f_m + fund)) ≤ T(S² − k·f_t) − k·slip·S
        Side::Long => (
            sub(mul(t, sub(s2, mul(k, f_t)?)?)?, mul(mul(k, slip)?, SCALE)?)?,
            add(s2, mul(k, f_m + fund)?)?,
        ),
        // P(S² − k(f_m + fund)) ≥ T(S² + k·f_t) + k·slip·S
        Side::Short => (
            add(mul(t, add(s2, mul(k, f_t)?)?)?, mul(mul(k, slip)?, SCALE)?)?,
            sub(s2, mul(k, f_m + fund)?)?,
        ),
    };
    solve_limit(side, numerator, denominator, tick)
}

/// The entry price bound of the gate: `min(p*, cost bound)` long, `max` short (I17 without the
/// peg cap; the caller applies `min(cap, ·)`).
pub fn entry_price_limit(
    side: Side,
    t1_near: Px,
    emergency: Px,
    terms: &CostTerms,
    thresholds: GateThresholds,
    tick: Px,
) -> Result<Px, NumError> {
    let room = room_limit_price(side, t1_near, emergency, terms, thresholds.room_min_r, tick)?;
    let cost = cost_limit_price(side, t1_near, terms, thresholds.cost_multiple, tick)?;
    Ok(match side {
        Side::Long => room.min(cost),
        Side::Short => room.max(cost),
    })
}
