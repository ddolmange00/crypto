//! Net breakeven line `평단 + c_rt` (STRATEGY §6 MGMT-02 REJECT(HELD) 규칙 C "`S_cand ≥ 평단 + c_rt`
//! 이면 러너 유지", ablation ⑦ B "`S := max(S, 평단 + c_rt)`"; §9 EXEC-00 1 fees; golden
//! `net_breakeven_line`, verdict ADAPT). Pure.
//!
//! The exit price at which a position opened at `entry` nets zero after the entry fee `f_m`, the
//! exit fee `f_t` and the exit slip:
//! - long: `X·(1 − f_t) − slip = P·(1 + f_m)` → `X = (P·(1 + f_m) + slip) / (1 − f_t)`, **ceil**;
//! - short: `X·(1 + f_t) + slip = P·(1 − f_m)` → `X = (P·(1 − f_m) − slip) / (1 + f_t)`, **floor**.
//!
//! The legacy closed form (`position/payoff.py::net_breakeven_price`, symmetric one-way cost
//! `f = round_trip / 2`, no slip) is the special case `f_m = f_t = f`, `slip = 0`.
//!
//! Decisions (canon silent):
//! - Rounding toward "harder to clear" (long up, short down) so a line computed on the e8 grid never
//!   claims breakeven below the exact value; the golden tolerance (e8 ± 1) covers it.
//! - Validity = the legacy invariant "round-trip cost fraction below 1": `f_m + f_t < 1`, both
//!   non-negative, slip non-negative, entry positive. A zero cost is allowed (the legacy open interval
//!   excluded 0 only because it took one round-trip number).
use crypto_domain::num::{E8, Px, Rate};
use crypto_domain::symbol::Side;

use super::RatchetError;

const SCALE: i128 = E8 as i128;

fn overflow() -> RatchetError {
    RatchetError::Num(crypto_domain::num::NumError::Overflow {
        op: "net_breakeven_line",
    })
}

/// `평단 + c_rt` for `side` (module doc).
pub fn net_breakeven_line(
    side: Side,
    entry: Px,
    entry_fee: Rate,
    exit_fee: Rate,
    slip: Px,
) -> Result<Px, RatchetError> {
    if entry.0 <= 0 {
        return Err(RatchetError::NonPositivePrice);
    }
    let (f_m, f_t) = (i128::from(entry_fee.0), i128::from(exit_fee.0));
    if f_m < 0 || f_t < 0 || slip.0 < 0 || f_m + f_t >= SCALE {
        return Err(RatchetError::InvalidCost);
    }
    let (p, s) = (i128::from(entry.0), i128::from(slip.0));
    let slip_term = s.checked_mul(SCALE).ok_or_else(overflow)?;
    let line = match side {
        Side::Long => {
            let numerator = p
                .checked_mul(SCALE + f_m)
                .and_then(|value| value.checked_add(slip_term))
                .ok_or_else(overflow)?;
            let denominator = SCALE - f_t;
            let floor = numerator.div_euclid(denominator);
            if numerator.rem_euclid(denominator) == 0 {
                floor
            } else {
                floor + 1
            }
        }
        Side::Short => {
            let numerator = p
                .checked_mul(SCALE - f_m)
                .and_then(|value| value.checked_sub(slip_term))
                .ok_or_else(overflow)?;
            numerator.div_euclid(SCALE + f_t)
        }
    };
    if line <= 0 {
        return Err(RatchetError::InvalidCost);
    }
    i64::try_from(line).map(Px).map_err(|_| overflow())
}
