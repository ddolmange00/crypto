//! Counterfactual paths per decision and per fill arm (PLAN I31 C80-04; STRATEGY §9 EXEC-00 3
//! 역사실 "결정마다 maker 경로 / taker형 섀도우 경로 / 무거래 경로를 기록해 집행 알파와 전략 알파를
//! 분리한다" · EXEC-02 경로를 총비용으로 비교 · EXEC-03 3-arm 스트레스 보고). Pure, integer only.
//! No IO.
//!
//! Every path is marked at the same horizon mark with the same cost terms, counted once
//! (EXEC-02 "중복 없이"): price PnL of the filled legs − entry fee − taker exit fee at the
//! horizon − expected funding `fund_rate × entry notional`. Slippage is inside the entry prices
//! (ACCOUNT-01).
//! - `MAKER`: the booked fills of the order (partial fills count only what filled).
//! - `TAKER`: the whole decided quantity at the decision's taker price (long best ask, short best
//!   bid) moved `slip` against the account, taker fee.
//! - `NO_TRADE`: 0.
//!
//! Per arm ([`ArmCounterfactual`]): the same PnL over that arm's own fills (TOB, trade-through,
//! queue), so the fill-model assumption behind the MAKER path is visible (EXEC-03).
//!
//! Decisions (canon silent):
//! - The horizon and its mark are the caller's (card TTL end, campaign end, fixed study window —
//!   EXEC-02 "같은 평가 지평"); this module adds no horizon rule.
//! - Without a book the taker price is the decision mid (EXEC-01 designated mid) — the caller's
//!   choice, recorded with the decision.
use crypto_domain::num::{Money, NumError, Px, Qty, Rate};
use crypto_domain::shadow::{Counterfactual, CounterfactualPath, FillArm, ShadowFill};
use crypto_domain::symbol::Side;

use crate::costs::{
    CostError, Liquidity, ShadowFeeSchedule, TradeDirection, apply_adverse_slip, compute_fill_fee,
    estimate_funding_cost,
};
use crate::limit_policy::ArmFill;

/// Inputs of one decision's counterfactuals.
#[derive(Debug, Clone, Copy)]
pub struct CounterfactualInput<'a> {
    pub side: Side,
    /// Decided quantity (the TAKER path fills all of it).
    pub qty: Qty,
    /// Taker reference at the decision before slip (module doc).
    pub taker_px: Px,
    pub slip: Px,
    pub tick: Px,
    /// Booked fills of the order (MAKER path).
    pub maker_fills: &'a [ShadowFill],
    /// Every arm's fills (per-arm attribution).
    pub arm_fills: &'a [ArmFill],
    /// Mark at the evaluation horizon.
    pub horizon_mark: Px,
    /// Hold-scaled paid funding rate (SC-CORE `fund_rate`).
    pub fund_rate: Rate,
    pub fees: &'a ShadowFeeSchedule,
}

/// Counterfactual of one fill arm.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ArmCounterfactual {
    pub arm: FillArm,
    pub filled: Qty,
    pub pnl: Money,
}

/// Paths (MAKER · TAKER · NO_TRADE) and per-arm outcomes of one decision.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CounterfactualSet {
    pub paths: Vec<Counterfactual>,
    pub arms: Vec<ArmCounterfactual>,
}

impl CounterfactualSet {
    fn pnl_of(&self, path: CounterfactualPath) -> Money {
        self.paths
            .iter()
            .find(|counterfactual| counterfactual.path == path)
            .map_or(Money(0), |counterfactual| counterfactual.pnl)
    }

    /// Execution alpha: MAKER − TAKER.
    pub fn execution_alpha(&self) -> Result<Money, NumError> {
        self.pnl_of(CounterfactualPath::Maker)
            .checked_sub(self.pnl_of(CounterfactualPath::Taker))
    }

    /// Strategy alpha: TAKER − NO_TRADE.
    pub fn strategy_alpha(&self) -> Result<Money, NumError> {
        self.pnl_of(CounterfactualPath::Taker)
            .checked_sub(self.pnl_of(CounterfactualPath::NoTrade))
    }
}

/// One entry leg: quantity, price and the entry fee paid.
#[derive(Debug, Clone, Copy)]
struct Leg {
    qty: Qty,
    px: Px,
    fee: Money,
}

fn compute_path_pnl(legs: &[Leg], input: &CounterfactualInput<'_>) -> Result<Money, CostError> {
    let mut pnl = Money(0);
    for leg in legs {
        let move_px = match input.side {
            Side::Long => input.horizon_mark.checked_sub(leg.px)?,
            Side::Short => leg.px.checked_sub(input.horizon_mark)?,
        };
        let gross = Money::notional(move_px, leg.qty);
        let exit_fee = compute_fill_fee(input.horizon_mark, leg.qty, Liquidity::Taker, input.fees)?;
        let funding = estimate_funding_cost(Money::notional(leg.px, leg.qty), input.fund_rate)?;
        pnl = pnl
            .checked_add(gross)?
            .checked_sub(leg.fee)?
            .checked_sub(exit_fee)?
            .checked_sub(funding)?;
    }
    Ok(pnl)
}

fn build_arm_counterfactual(
    arm: FillArm,
    input: &CounterfactualInput<'_>,
) -> Result<ArmCounterfactual, CostError> {
    let mut legs = Vec::new();
    let mut filled = Qty(0);
    for fill in input.arm_fills.iter().filter(|fill| fill.arm == arm) {
        let fee = compute_fill_fee(fill.px, fill.qty, Liquidity::Maker, input.fees)?;
        legs.push(Leg {
            qty: fill.qty,
            px: fill.px,
            fee,
        });
        filled = filled.checked_add(fill.qty)?;
    }
    Ok(ArmCounterfactual {
        arm,
        filled,
        pnl: compute_path_pnl(&legs, input)?,
    })
}

/// MAKER · TAKER · NO_TRADE paths and the per-arm outcomes (module doc).
pub fn evaluate_counterfactuals(
    input: &CounterfactualInput<'_>,
) -> Result<CounterfactualSet, CostError> {
    let maker_legs: Vec<Leg> = input
        .maker_fills
        .iter()
        .map(|fill| Leg {
            qty: fill.qty,
            px: fill.px,
            fee: fill.fee,
        })
        .collect();
    let direction = TradeDirection::of(input.side, false);
    let taker_entry = apply_adverse_slip(input.taker_px, input.slip, direction, input.tick)?;
    let taker_leg = Leg {
        qty: input.qty,
        px: taker_entry,
        fee: compute_fill_fee(taker_entry, input.qty, Liquidity::Taker, input.fees)?,
    };
    let paths = vec![
        Counterfactual {
            path: CounterfactualPath::Maker,
            pnl: compute_path_pnl(&maker_legs, input)?,
        },
        Counterfactual {
            path: CounterfactualPath::Taker,
            pnl: compute_path_pnl(&[taker_leg], input)?,
        },
        Counterfactual {
            path: CounterfactualPath::NoTrade,
            pnl: Money(0),
        },
    ];
    let mut arms = Vec::new();
    for arm in [FillArm::Tob, FillArm::TradeThrough, FillArm::Queue] {
        arms.push(build_arm_counterfactual(arm, input)?);
    }
    Ok(CounterfactualSet { paths, arms })
}
