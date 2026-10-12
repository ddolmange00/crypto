//! HOLD_CHECKPOINT (R12), funding accumulation, event window / kill gating and the fingerprint grade
//! (PLAN I30 C70-05; STRATEGY §6 MGMT-07 HOLD_CHECKPOINT · 이벤트·펀딩 · MGMT-01 kill 표 · 특수 사건
//! fingerprint; §4 STATE-05; §8 RISK-00 5 · RISK-06; §12 PARAM-00 `mgmt.horizon_bars` ·
//! `mgmt.checkpoint_ext` · `campaign.cost_budget_r` · `cost.funding_fallback` · `event.window` and
//! the "변경 등급 2개" paragraph; ARCHITECTURE §5-10 포지션 pin; T85 T86 T87 T88 T89). Pure.
//!
//! API for the decision list:
//! - [`evaluate_checkpoint`] (R12, `checkpoint_decide`) → [`CheckpointDecision`]; the caller keeps
//!   the returned [`CheckpointState`].
//! - [`compute_funding_charge`]: one settlement's paid funding (missing rate → the fallback
//!   assumption), recorded with `CampaignBudget::record_cost` — that budget's `cost_spent` is the
//!   "누적 펀딩+수수료" the checkpoint reads.
//! - [`gate`]: event window, kill duty and the risk-increase gate (R1 · R10).
//! - [`fingerprint`]: pinned vs current fingerprint → keep managing / PROTECT_ONLY.
//!
//! ```text
//! fire ⇔ (elapsed ≥ due ∨ cost ≥ κ·R0_plan ∨ BREAK_VOID ∨ EVENT CRITICAL)
//!        ∧ T not reached ∧ no CONTINUATION_PROOF in the last horizon/2 bars
//! room_now = (target − (f_t·T_near + slip + fund_rate·mark)) / (|mark − E_rt| + slip)
//! room_now ≥ room_min_r ∧ cost < κ·R0_plan ∧ extensions < max → HOLD (ext + 1, due += horizon/2)
//! else R_E PnL > 0 ∧ REDUCE unused ∧ ¬AGAINST ∧ ¬R7 latch → REDUCE to runner_fraction (runner 0 → EXIT)
//! else EXIT
//! ```
//!
//! Decisions (canon silent):
//! - `elapsed` counts sTF bars since the campaign's first fill; the first due is `horizon`.
//! - After a REDUCE the next due is `elapsed + horizon/2` (the same spacing as HOLD); a cost-budget
//!   fire keeps firing every bar because costs only grow, so a REDUCE there is followed by EXIT at the
//!   next fire (T87 "REDUCE 1회 뒤 EXIT").
//! - "비용 예산 미초과" uses the firing predicate: exceeded ⇔ `cost_spent ≥ κ·R0_plan`.
//! - "최근 horizon/2 봉 안" = a proof `b` bars ago with `b < horizon/2` (0 = this bar).
//! - `target` is signed (long `T_near − mark`), as in the room gate — the conservative reading of the
//!   canon's `|T_near − mark|` once mark is beyond T (room turns negative instead of growing);
//!   `u = |mark − E_rt| + slip`; the comparison is the exact integer form `S·(target − cost) ≥ r·u`.
//!   `u ≤ 0` cannot HOLD.
//! - AGAINST and R7-latched campaigns never REDUCE: the checkpoint EXITs them whatever
//!   `runner_fraction` the caller passes (MGMT-07 "AGAINST → EXIT"; MGMT-01 R7 runner 0).
//! - The REDUCE keeps `floor_step(inventory × runner_fraction)`; a kept quantity of 0 or below the
//!   venue minimum is an EXIT (no dust runner, SC-CORE "최소수량 미달 → 폐기").
//! - Received funding is not credited against the cost budget (the budget records paid amounts
//!   only); a missing rate is paid in either direction (`ESTIMATED`).
pub mod fingerprint;
pub mod gate;

use std::collections::BTreeSet;

use crypto_domain::campaign::{CheckpointOutcome, ExitReason};
use crypto_domain::instrument::InstrumentSpec;
use crypto_domain::num::{
    CashFlow, Dur, E8, Money, NumError, Px, Qty, Rate, floor_to_step, settle_cash_flow,
};
use crypto_domain::symbol::Side;
use crypto_domain::time::Tf;
use crypto_domain::trend::Alignment;
use crypto_scenario::cards::policy::StfTable;
use crypto_scenario::risk_geometry::estimate_fund_rate;

const SCALE: i128 = E8 as i128;

/// HOLD_CHECKPOINT parameters (STRATEGY §12 PARAM-00; all `# unverified initial`). κ is
/// `reservation::ReservationPolicy::cost_budget_r` (read through `CampaignBudget::cost_budget`),
/// `room_min_r` and `runner_fraction` are `crypto_scenario::cards::ScenarioPolicy` values.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CheckpointPolicy {
    /// `mgmt.horizon_bars` 1H 72 · 4H 60 sTF bars (MGMT-09 finding; 격자 {48, 72, 120}) · 15m 72
    /// bars = 18 h (D-50 `# unverified initial`: the 1H count, six times the 15m expected hold of
    /// 12 bars as 1H 72 is six times its 12).
    pub horizon_bars: StfTable<u32>,
    /// `mgmt.checkpoint_ext` 2 extensions (REDUCE once) (v3.1 통합; 격자 {1, 2}).
    pub max_extensions: u8,
    /// `mgmt.time_horizon` off (D-52, engine v60; 정민님 2026-10-13 "시간손절은 빼자"): elapsed
    /// sTF bars alone never fire the checkpoint. Exits come from the invalidation / stop, targets
    /// and structure events; the cost-budget, BREAK_VOID and CRITICAL-event fires stay. `true` =
    /// the v59 horizon arm (`horizon_bars` then also paces the extensions).
    pub time_horizon: bool,
}

impl CheckpointPolicy {
    pub const INITIAL: CheckpointPolicy = CheckpointPolicy {
        horizon_bars: StfTable {
            m15: 72,
            h1: 72,
            h4: 60,
        },
        max_extensions: 2,
        time_horizon: false,
    };

    /// Every scenario horizon admits a checkpoint (≥ 2 sTF bars, the `horizon` rule) and at least
    /// one extension exists (REDUCE needs one).
    pub fn validate(&self) -> Result<(), CheckpointError> {
        for stf in [Tf::M15, Tf::H1, Tf::H4] {
            self.horizon(stf)?;
        }
        if self.max_extensions == 0 {
            return Err(CheckpointError::InvalidInput("checkpoint_ext >= 1"));
        }
        Ok(())
    }

    fn horizon(&self, stf: Tf) -> Result<u32, CheckpointError> {
        match self.horizon_bars.read(stf) {
            Some(bars) if bars >= 2 => Ok(bars),
            Some(_) => Err(CheckpointError::InvalidInput("horizon >= 2 bars")),
            None => Err(CheckpointError::NotScenarioTf(stf)),
        }
    }
}

/// Per-campaign checkpoint state (append-only across evaluations; the caller stores it).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CheckpointState {
    pub extensions: u8,
    pub reduce_used: bool,
    /// sTF bars since the first fill at which the time condition fires.
    pub due_bars: u32,
}

impl CheckpointState {
    /// State at the campaign's first fill.
    pub fn open(policy: &CheckpointPolicy, stf: Tf) -> Result<CheckpointState, CheckpointError> {
        Ok(CheckpointState {
            extensions: 0,
            reduce_used: false,
            due_bars: policy.horizon(stf)?,
        })
    }
}

/// Facts of this sTF close.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CheckpointFacts {
    pub stf: Tf,
    /// sTF bars since the first fill.
    pub bars_elapsed: u32,
    /// `CampaignBudget::cost_spent` (fees + paid funding).
    pub cost_spent: Money,
    /// `CampaignBudget::cost_budget` = κ·R0_plan.
    pub cost_budget: Money,
    pub break_void: bool,
    /// §19 EVENT risk = CRITICAL.
    pub event_critical: bool,
    pub target_reached: bool,
    /// sTF bars since the last CONTINUATION_PROOF (`None` = never).
    pub bars_since_continuation_proof: Option<u32>,
}

/// Market and campaign values of `checkpoint_decide`.
#[derive(Debug, Clone, Copy)]
pub struct CheckpointMarket<'a> {
    pub side: Side,
    pub mark: Px,
    pub t_near: Px,
    pub e_rt: Px,
    pub slip: Px,
    /// `f_t` (taker, target exit).
    pub taker: Rate,
    /// Funding over the next `H_exp` (`risk_geometry::estimate_fund_rate`).
    pub fund_rate: Rate,
    /// `card.room_min_r[align]`.
    pub room_min_r: Rate,
    /// `mgmt.runner_fraction[align]` of the management alignment.
    pub runner_fraction: Rate,
    /// Management runner alignment (entry alignment; WITH after PROMOTE). AGAINST → EXIT.
    pub alignment: Alignment,
    /// MGMT-01 R7 latch (runner 0) → EXIT instead of REDUCE.
    pub htf_reversal_latch: bool,
    /// Campaign PnL in R_E terms.
    pub r_e_pnl: Money,
    pub inventory: Qty,
    pub spec: &'a InstrumentSpec,
}

/// Why the checkpoint fired.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum CheckpointFire {
    Horizon,
    CostBudget,
    BreakVoid,
    EventCritical,
}

/// `room_now` pieces in PriceE16 (e8 price × 1e8).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RoomNow {
    pub net_target: i128,
    pub u: i128,
    /// `net_target / u`, floored (report only); `None` when `u ≤ 0`.
    pub room_now: Option<Rate>,
}

/// Result of [`evaluate_checkpoint`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CheckpointDecision {
    NotFired,
    Hold {
        fired: BTreeSet<CheckpointFire>,
        room: RoomNow,
        next: CheckpointState,
    },
    /// REDUCE `reduce_qty`, keep `keep_qty` (exit reason `CHECKPOINT{REDUCE}`).
    Reduce {
        fired: BTreeSet<CheckpointFire>,
        room: RoomNow,
        reduce_qty: Qty,
        keep_qty: Qty,
        next: CheckpointState,
    },
    /// EXIT all (exit reason `CHECKPOINT{EXIT}`).
    Exit {
        fired: BTreeSet<CheckpointFire>,
        room: RoomNow,
    },
}

impl CheckpointDecision {
    /// MGMT-06 exit reason of the decision (`None` for NOT_FIRED / HOLD).
    pub fn exit_reason(&self) -> Option<ExitReason> {
        match self {
            CheckpointDecision::Reduce { .. } => {
                Some(ExitReason::Checkpoint(CheckpointOutcome::Reduce))
            }
            CheckpointDecision::Exit { .. } => {
                Some(ExitReason::Checkpoint(CheckpointOutcome::Exit))
            }
            _ => None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum CheckpointError {
    #[error(transparent)]
    Num(#[from] NumError),
    #[error("{0:?} is not a scenario timeframe (1H / 4H)")]
    NotScenarioTf(Tf),
    #[error("invalid checkpoint input: {0}")]
    InvalidInput(&'static str),
}

fn overflow() -> CheckpointError {
    CheckpointError::Num(NumError::Overflow { op: "checkpoint" })
}

fn mul(a: i128, b: i128) -> Result<i128, CheckpointError> {
    a.checked_mul(b).ok_or_else(overflow)
}

/// `room_now` of MGMT-07 `checkpoint_decide` (module decision on sign and form).
pub fn compute_room_now(market: &CheckpointMarket<'_>) -> Result<RoomNow, CheckpointError> {
    let (mark, t, e) = (
        i128::from(market.mark.0),
        i128::from(market.t_near.0),
        i128::from(market.e_rt.0),
    );
    let target = match market.side {
        Side::Long => t - mark,
        Side::Short => mark - t,
    };
    let slip = mul(i128::from(market.slip.0), SCALE)?;
    let cost =
        mul(i128::from(market.taker.0), t)? + slip + mul(i128::from(market.fund_rate.0), mark)?;
    let net_target = mul(target, SCALE)? - cost;
    let u = mul((mark - e).abs(), SCALE)? + slip;
    let room_now = if u > 0 {
        let value = mul(net_target, SCALE)?.div_euclid(u);
        Some(Rate(i64::try_from(value).map_err(|_| overflow())?))
    } else {
        None
    };
    Ok(RoomNow {
        net_target,
        u,
        room_now,
    })
}

fn evaluate_fire(
    state: &CheckpointState,
    horizon: u32,
    time_horizon: bool,
    facts: &CheckpointFacts,
) -> BTreeSet<CheckpointFire> {
    let recent_proof = facts
        .bars_since_continuation_proof
        .is_some_and(|bars| bars < horizon / 2);
    if facts.target_reached || recent_proof {
        return BTreeSet::new();
    }
    [
        (
            time_horizon && facts.bars_elapsed >= state.due_bars,
            CheckpointFire::Horizon,
        ),
        (
            facts.cost_spent >= facts.cost_budget,
            CheckpointFire::CostBudget,
        ),
        (facts.break_void, CheckpointFire::BreakVoid),
        (facts.event_critical, CheckpointFire::EventCritical),
    ]
    .into_iter()
    .filter_map(|(set, fire)| set.then_some(fire))
    .collect()
}

/// Kept runner `floor_step(inventory × runner_fraction)`; `None` = nothing tradable left.
fn compute_keep_qty(market: &CheckpointMarket<'_>) -> Result<Option<Qty>, CheckpointError> {
    let raw = mul(
        i128::from(market.inventory.0),
        i128::from(market.runner_fraction.0),
    )?
    .div_euclid(SCALE);
    let raw = Qty(i64::try_from(raw).map_err(|_| overflow())?);
    let keep = floor_to_step(raw, market.spec.step)?;
    let tradable = keep.0 > 0
        && keep >= market.spec.min_qty
        && Money::notional(market.mark, keep) >= market.spec.min_notional;
    Ok(tradable.then_some(keep))
}

/// R12 `checkpoint_decide` (module doc).
pub fn evaluate_checkpoint(
    state: &CheckpointState,
    policy: &CheckpointPolicy,
    facts: &CheckpointFacts,
    market: &CheckpointMarket<'_>,
) -> Result<CheckpointDecision, CheckpointError> {
    let horizon = policy.horizon(facts.stf)?;
    let fired = evaluate_fire(state, horizon, policy.time_horizon, facts);
    if fired.is_empty() {
        return Ok(CheckpointDecision::NotFired);
    }
    let room = compute_room_now(market)?;
    let room_ok =
        room.u > 0 && mul(room.net_target, SCALE)? >= mul(i128::from(market.room_min_r.0), room.u)?;
    let budget_ok = facts.cost_spent < facts.cost_budget;
    let step = horizon / 2;
    if room_ok && budget_ok && state.extensions < policy.max_extensions {
        let next = CheckpointState {
            extensions: state.extensions + 1,
            due_bars: state.due_bars.saturating_add(step),
            ..*state
        };
        return Ok(CheckpointDecision::Hold { fired, room, next });
    }
    let runner_allowed = market.alignment != Alignment::Against && !market.htf_reversal_latch;
    let keep = if runner_allowed && market.r_e_pnl.0 > 0 && !state.reduce_used {
        compute_keep_qty(market)?
    } else {
        None
    };
    if let Some(keep_qty) = keep {
        let reduce_qty = market.inventory.checked_sub(keep_qty)?;
        if reduce_qty.0 > 0 {
            let next = CheckpointState {
                reduce_used: true,
                due_bars: facts.bars_elapsed.saturating_add(step),
                ..*state
            };
            return Ok(CheckpointDecision::Reduce {
                fired,
                room,
                reduce_qty,
                keep_qty,
                next,
            });
        }
    }
    Ok(CheckpointDecision::Exit { fired, room })
}

/// One funding settlement charged to the campaign.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FundingCharge {
    /// Paid amount (≥ 0, ceil); received funding is 0 here (module decision).
    pub paid: Money,
    /// The rate was missing and `cost.funding_fallback` was assumed (`ESTIMATED`).
    pub estimated: bool,
}

/// Paid funding of one settlement on `notional` (at mark). `rate` is the settlement's signed rate
/// (positive = longs pay); `None` = FUNDING MISSING → `fallback` per `fallback_interval`, scaled to
/// `settlement_interval`, paid in either direction (`cost.funding_fallback`, §21-3). Settlements
/// are cost only; they never open a window or change size (STATE-05, T86).
pub fn compute_funding_charge(
    side: Side,
    notional: Money,
    rate: Option<Rate>,
    settlement_interval: Dur,
    fallback: Rate,
    fallback_interval: Dur,
) -> Result<FundingCharge, CheckpointError> {
    let interval = if rate.is_some() {
        settlement_interval
    } else {
        fallback_interval
    };
    let estimate = estimate_fund_rate(side, rate, settlement_interval, fallback, interval)?;
    Ok(FundingCharge {
        paid: settle_cash_flow(notional, estimate.fund_rate, CashFlow::Pay)?,
        estimated: estimate.estimated,
    })
}
