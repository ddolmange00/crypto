//! Shadow execution costs: fill fees, adverse slippage, expected funding (PLAN I31 C80-04;
//! STRATEGY §9 EXEC-00 1 수수료 · 3 체결 · 4 체결가 "비관 slip" · ACCOUNT-01 · §12 PARAM-00 `fees` ·
//! `exec.slip` · `cost.funding_fallback`; ARCHITECTURE §5-2 "수수료·펀딩: 지불 ceil, 수취 floor.
//! 슬리피지는 불리한 방향"; T24). Pure, integer only. No IO.
//!
//! - A fill fee is `notional × rate(liquidity)` paid and ceiled — the same formula the campaign
//!   ledger recomputes and compares (`crypto_campaign::accounting::CampaignLedger::record_fill`),
//!   so a shadow fill is accepted there without a second fee.
//! - Slippage lives inside the fill price only (ACCOUNT-01 "이미 그 가격에 반영된 spread/slippage를
//!   현금 비용으로 다시 빼지 않는다"): [`apply_adverse_slip`] moves the price against the account and
//!   [`FillCost::slippage`] reports the difference to the reference price as a diagnostic that no
//!   cash total contains (T24).
//! - Funding settlement on inventory is booked by the campaign ledger
//!   (`CampaignLedger::record_funding`); this module only prices the expected funding term
//!   `fund_rate·P` of the EXEC-00 1 cost formula for counterfactual paths
//!   ([`estimate_funding_cost`]).
//!
//! Decisions (canon silent):
//! - A slipped price is aligned to the tick against the account (buy ceil, sell floor): §5-2
//!   aligns every price at the order boundary and the slip direction is adverse.
//! - A non-positive slipped price is an error, never clamped (no laundered price).
use crypto_domain::num::{
    CashFlow, Money, NumError, Px, Qty, Rate, ceil_to_tick, floor_to_tick, settle_cash_flow,
};
use crypto_domain::symbol::Side;

/// Maker (post-only resting order) or taker (stop, reduce-only exit, taker-style path).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Liquidity {
    Maker,
    Taker,
}

/// Fee rates (STRATEGY §12 PARAM-00 `fees`: maker 0.0002 · taker 0.0005, `app/fees.py:57-58`,
/// Binance USDⓈ-M VIP 0 schedule; `# unverified initial`, stress axis).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ShadowFeeSchedule {
    pub maker: Rate,
    pub taker: Rate,
}

impl ShadowFeeSchedule {
    /// PARAM-00 `fees` initial values (`# unverified initial`).
    pub const INITIAL: ShadowFeeSchedule = ShadowFeeSchedule {
        maker: Rate(20_000),
        taker: Rate(50_000),
    };

    pub fn rate(&self, liquidity: Liquidity) -> Rate {
        match liquidity {
            Liquidity::Maker => self.maker,
            Liquidity::Taker => self.taker,
        }
    }
}

/// Which way a fill trades.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum TradeDirection {
    Buy,
    Sell,
}

impl TradeDirection {
    /// Long entry and short exit buy; short entry and long exit sell.
    pub fn of(position_side: Side, reduces: bool) -> TradeDirection {
        match (position_side, reduces) {
            (Side::Long, false) | (Side::Short, true) => TradeDirection::Buy,
            (Side::Long, true) | (Side::Short, false) => TradeDirection::Sell,
        }
    }
}

/// Why a cost could not be formed.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum CostError {
    #[error(transparent)]
    Num(#[from] NumError),
    #[error("slip must not be negative")]
    NegativeSlip,
    #[error("slipped price {0:?} is not positive")]
    NonPositivePrice(Px),
    #[error("funding rate {0:?} must not be negative (a paid estimate)")]
    NegativeFundingRate(Rate),
}

/// Fee of a fill: `px × qty × rate`, paid, ceiled (§5-2).
pub fn compute_fill_fee(
    px: Px,
    qty: Qty,
    liquidity: Liquidity,
    fees: &ShadowFeeSchedule,
) -> Result<Money, NumError> {
    settle_cash_flow(
        Money::notional(px, qty),
        fees.rate(liquidity),
        CashFlow::Pay,
    )
}

/// `px` moved `slip` against the account and aligned to the tick against the account (module
/// decisions): a buy pays more (ceil), a sell receives less (floor).
pub fn apply_adverse_slip(
    px: Px,
    slip: Px,
    direction: TradeDirection,
    tick: Px,
) -> Result<Px, CostError> {
    if slip.0 < 0 {
        return Err(CostError::NegativeSlip);
    }
    let slipped = match direction {
        TradeDirection::Buy => ceil_to_tick(px.checked_add(slip)?, tick)?,
        TradeDirection::Sell => floor_to_tick(px.checked_sub(slip)?, tick)?,
    };
    if slipped.0 <= 0 {
        return Err(CostError::NonPositivePrice(slipped));
    }
    Ok(slipped)
}

/// Expected funding cost `fund_rate × notional`, paid, ceiled. `fund_rate` is the SC-CORE /
/// EXEC-00 1 hold-scaled paid rate `max(0, f_pay_est) × H_exp / 8h` (fallback 0.01 %/8h,
/// `cost.funding_fallback`), computed upstream (`crypto_scenario::risk_geometry`).
pub fn estimate_funding_cost(notional: Money, fund_rate: Rate) -> Result<Money, CostError> {
    if fund_rate.0 < 0 {
        return Err(CostError::NegativeFundingRate(fund_rate));
    }
    Ok(settle_cash_flow(notional, fund_rate, CashFlow::Pay)?)
}

/// Cost breakdown of one fill against its reference price.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FillCost {
    /// Cash fee (the only cash cost of a fill).
    pub fee: Money,
    /// `|px − reference| × qty` in the adverse direction (0 if favourable): a diagnostic inside
    /// the fill price, never a cash cost (ACCOUNT-01, T24).
    pub slippage: Money,
}

/// Fee and slippage diagnostic of a fill at `px` against `reference` (e.g. the unslipped stop
/// price or the decision mid, EXEC-01).
pub fn compute_fill_cost(
    px: Px,
    reference: Px,
    qty: Qty,
    direction: TradeDirection,
    liquidity: Liquidity,
    fees: &ShadowFeeSchedule,
) -> Result<FillCost, NumError> {
    let adverse = match direction {
        TradeDirection::Buy => px.checked_sub(reference)?,
        TradeDirection::Sell => reference.checked_sub(px)?,
    };
    Ok(FillCost {
        fee: compute_fill_fee(px, qty, liquidity, fees)?,
        slippage: Money::notional(adverse.max(Px(0)), qty),
    })
}
