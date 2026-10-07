//! HOLD_CHECKPOINT (R12) at a card-sTF close: the facts and market `checkpoint_decide` reads
//! (STRATEGY §6 MGMT-07; §12 PARAM-00 `mgmt.horizon_bars` · `mgmt.checkpoint_ext` ·
//! `campaign.cost_budget_r`; `crypto_campaign::checkpoint::evaluate_checkpoint`).
//!
//! Decisions (canon silent):
//! - `bars_elapsed` = card-sTF closes since the bar holding the first fill; the state opens at the
//!   first evaluation after the fill (`CheckpointState::open`) and is written back only when R12
//!   was the row that decided (an earlier row leaves the checkpoint to re-fire at the next close).
//! - `cost_spent` = `CampaignBudget::cost_spent` = fees of every fill + paid funding
//!   (`booking` · `kernel::funding`); `cost_budget` = κ·R0_plan.
//! - `event_critical` = the TEXT context's active classification for the symbol carries
//!   `risk = CRITICAL` (§19); MISSING text = never critical.
//! - `target_reached` = a T event at TOUCH or beyond since T was set (`ManagementMemory`);
//!   `bars_since_continuation_proof` counts card-sTF bars from the last proof close.
//! - `fund_rate` = the settled funding per interval when FUNDING is READY, else the canon fallback,
//!   over `cost.expected_hold_bars` (the cost-gate rule); `r_e_pnl` = realized + unrealized at mark
//!   − fees − funding (the sign is all the rule reads).
use crypto_campaign::checkpoint::{
    CheckpointDecision, CheckpointFacts, CheckpointMarket, CheckpointState, evaluate_checkpoint,
};
use crypto_domain::num::{Money, Px};
use crypto_domain::semantic::TextRisk;
use crypto_scenario::risk_geometry::estimate_fund_rate;

use super::facts::{management_alignment, target_near};
use super::manage_error;
use crate::kernel::KernelError;
use crate::kernel::campaign::StepCampaign;
use crate::kernel::state::CampaignState;
use crate::kernel::symbol::SymbolLane;

/// The R12 verdict and the state it was evaluated from (`None` = not evaluated this step).
pub(super) struct CheckpointRead {
    pub decision: CheckpointDecision,
    pub state: Option<CheckpointState>,
}

impl StepCampaign<'_> {
    /// R12 at this barrier (module docs): evaluated at the card-sTF close of a filled campaign.
    pub(super) fn build_checkpoint(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        stf_close: bool,
        mark: Option<Px>,
    ) -> Result<CheckpointRead, KernelError> {
        let not_fired = CheckpointRead {
            decision: CheckpointDecision::NotFired,
            state: None,
        };
        let (true, Some(mark), Some(opened), Some(protection), Some(spec)) = (
            stf_close,
            mark,
            c.opened_at,
            c.protection,
            self.config.specs.get(&c.symbol),
        ) else {
            return Ok(not_fired);
        };
        let policies = &self.config.policies;
        let state = match c.mgmt.checkpoint {
            Some(state) => state,
            None => CheckpointState::open(&policies.checkpoint, c.stf).map_err(manage_error)?,
        };
        let interval = c
            .stf
            .fixed_interval()
            .ok_or_else(|| manage_error("sTF interval"))?;
        let first_open = c.stf.bar_open(opened)?;
        let bars_since = |from: crypto_domain::num::Ts| {
            u32::try_from((self.at.0 - from.0).max(0) / interval.0).unwrap_or(u32::MAX)
        };
        let facts = CheckpointFacts {
            stf: c.stf,
            bars_elapsed: bars_since(first_open),
            cost_spent: c.budget.cost_spent(),
            cost_budget: c.budget.cost_budget().map_err(manage_error)?,
            break_void: c.step_facts.break_void,
            event_critical: self
                .config
                .text_ctx
                .read_active(c.symbol, self.at)
                .is_some_and(|feed| feed.classification.risk == TextRisk::Critical),
            target_reached: c.mgmt.target_reached,
            bars_since_continuation_proof: c.mgmt.last_proof_at.map(bars_since),
        };
        let alignment = management_alignment(c);
        let (costs, caps) = lane.step_costs(self.at)?;
        let hold_bars = policies
            .scenario
            .expected_hold_bars
            .read(c.stf)
            .ok_or_else(|| manage_error("sTF hold"))?;
        let hold = interval
            .checked_mul(i64::from(hold_bars))
            .map_err(manage_error)?;
        let fund = estimate_fund_rate(
            c.side,
            costs
                .funding_per_interval
                .filter(|_| caps.is_funding_ready()),
            hold,
            policies.scenario.funding_fallback,
            policies.scenario.funding_interval,
        )
        .map_err(manage_error)?;
        let pnl = compute_net_pnl(c, mark)?;
        let market = CheckpointMarket {
            side: c.side,
            mark,
            t_near: target_near(c),
            e_rt: protection.realtime_stop.px,
            slip: crate::kernel::protection::compute_exit_slip(lane, self.config, self.at)?,
            taker: policies.fees.taker,
            fund_rate: fund.fund_rate,
            room_min_r: policies.scenario.room_min_r.read(alignment),
            runner_fraction: c.runner_fraction.read(alignment),
            alignment,
            htf_reversal_latch: c.htf_latch,
            r_e_pnl: pnl,
            inventory: c.inventory(),
            spec,
        };
        let decision = evaluate_checkpoint(&state, &policies.checkpoint, &facts, &market)
            .map_err(manage_error)?;
        Ok(CheckpointRead {
            decision,
            state: Some(state),
        })
    }
}

/// `realized + unrealized(mark) − fees − funding` of the campaign (ACCOUNT-01 equity delta).
pub(super) fn compute_net_pnl(c: &CampaignState, mark: Px) -> Result<Money, KernelError> {
    let ledger = &c.ledger;
    ledger
        .realized()
        .map_err(manage_error)?
        .checked_add(ledger.unrealized(mark).map_err(manage_error)?)
        .and_then(|m| m.checked_sub(ledger.fees_paid()))
        .and_then(|m| m.checked_sub(ledger.funding_paid()?))
        .map_err(manage_error)
}
