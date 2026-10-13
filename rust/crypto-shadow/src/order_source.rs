//! Checked native producer provenance, not a receipt ingress or an execution adapter.
//! Preserves the entire pure WorkingOrder, including private fill/queue/bar cursors.
use crypto_domain::error::ContractError;
use crypto_domain::num::{Dur, Px, Qty, Ts};
use crypto_domain::shadow::{FillArm, OrderIntent, OrderState, ShadowFill};
use crypto_domain::trigger::LimitPolicy;
use serde::{Deserialize, Deserializer, Serialize};

use crate::arms::ArmCumulative;
use crate::limit_policy::{ArmFill, Closing, WorkingOrder};

pub const ORDER_SOURCE_SCHEMA: &str = "crypto.v3.WorkingOrderSource.v1";

fn ensure(holds: bool, object: &'static str, rule: &'static str) -> Result<(), ContractError> {
    if holds {
        Ok(())
    } else {
        Err(ContractError::Invariant { object, rule })
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WorkingOrderSourceFields {
    pub schema: String,
    pub captured_at: Ts,
    pub intent: OrderIntent,
    pub kill_epoch: u64,
    pub policy: LimitPolicy,
    pub emergency_px: Px,
    pub sweep_basis: Px,
    pub target: Qty,
    pub state: OrderState,
    pub resting_px: Option<Px>,
    pub resting_since: Ts,
    pub through_at_rest: bool,
    pub closing: Option<Closing>,
    pub next_bar_open: Ts,
    pub arms: ArmCumulative,
    pub booked: Qty,
    pub fills: Vec<ShadowFill>,
    pub arm_fills: Vec<ArmFill>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(transparent)]
pub struct WorkingOrderSource(WorkingOrderSourceFields);

impl<'de> Deserialize<'de> for WorkingOrderSource {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        Self::try_from(WorkingOrderSourceFields::deserialize(deserializer)?)
            .map_err(serde::de::Error::custom)
    }
}

impl TryFrom<WorkingOrderSourceFields> for WorkingOrderSource {
    type Error = ContractError;

    fn try_from(fields: WorkingOrderSourceFields) -> Result<Self, Self::Error> {
        validate_source(&fields)?;
        Ok(Self(fields))
    }
}

impl WorkingOrder {
    pub fn capture_source(&self, captured_at: Ts) -> Result<WorkingOrderSource, ContractError> {
        WorkingOrderSource::try_from(WorkingOrderSourceFields {
            schema: ORDER_SOURCE_SCHEMA.into(),
            captured_at,
            intent: self.intent.clone(),
            kill_epoch: self.kill_epoch,
            policy: self.policy,
            emergency_px: self.emergency_px,
            sweep_basis: self.sweep_basis,
            target: self.target,
            state: self.state,
            resting_px: self.resting_px,
            resting_since: self.resting_since,
            through_at_rest: self.through_at_rest,
            closing: self.closing,
            next_bar_open: self.next_bar_open,
            arms: self.arms,
            booked: self.booked,
            fills: self.fills.clone(),
            arm_fills: self.arm_fills.clone(),
        })
    }
}

impl WorkingOrderSource {
    pub fn fields(&self) -> &WorkingOrderSourceFields {
        &self.0
    }

    /// Restores the original pure producer. Caller still needs original ownership, admission,
    /// ledger reconciliation and protection; this never grants risk or posts an order.
    pub fn restore_order(&self) -> WorkingOrder {
        let f = &self.0;
        WorkingOrder {
            intent: f.intent.clone(),
            kill_epoch: f.kill_epoch,
            policy: f.policy,
            emergency_px: f.emergency_px,
            sweep_basis: f.sweep_basis,
            target: f.target,
            state: f.state,
            resting_px: f.resting_px,
            resting_since: f.resting_since,
            through_at_rest: f.through_at_rest,
            closing: f.closing,
            next_bar_open: f.next_bar_open,
            arms: f.arms,
            booked: f.booked,
            fills: f.fills.clone(),
            arm_fills: f.arm_fills.clone(),
        }
    }
}

fn validate_source(f: &WorkingOrderSourceFields) -> Result<(), ContractError> {
    const OBJECT: &str = "WorkingOrderSource";
    let body = &f.intent.body;
    ensure(f.schema == ORDER_SOURCE_SCHEMA, OBJECT, "known schema")?;
    ensure(
        !body.reduce_only
            && body.approval_id.is_some()
            && body.limit_policy.is_some_and(|p| p.post_only)
            && f.policy.post_only
            && f.policy.side == body.side
            && f.policy.cap_px == body.limit_policy.map_or(Px(0), |p| p.cap_px)
            && f.policy.peg_to_best == body.limit_policy.is_some_and(|p| p.peg_to_best)
            && f.policy.touch_peg == body.limit_policy.is_some_and(|p| p.touch_peg)
            && f.policy.time_box_end == body.limit_policy.map_or(Ts(0), |p| p.time_box_end),
        OBJECT,
        "original approved post-only increase and unchanged policy identity",
    )?;
    ensure(
        f.target.0 > 0
            && f.target <= body.qty
            && f.booked.0 >= 0
            && f.booked <= f.target
            && f.emergency_px.0 > 0
            && f.sweep_basis.0 > 0
            && f.policy.cap_px.0 > 0
            && f.policy.room_limit_px.0 > 0
            && f.resting_px.is_none_or(|px| px.0 > 0),
        OBJECT,
        "positive geometry and cumulative quantity within original grant",
    )?;
    ensure(
        body.created_at <= f.captured_at
            && f.resting_since >= body.created_at
            && f.resting_since <= f.captured_at
            && f.next_bar_open >= body.created_at
            && f.next_bar_open <= f.captured_at
            && f.closing.is_none_or(|c| {
                c.requested_at >= body.created_at
                    && c.requested_at <= f.captured_at
                    && matches!(c.outcome, OrderState::Canceled | OrderState::Expired)
            }),
        OBJECT,
        "producer clocks are no later than capture",
    )?;
    let mut qty = Qty(0);
    let mut previous = None;
    for fill in &f.fills {
        ensure(
            fill.intent_hash == f.intent.intent_hash
                && fill.arm != FillArm::Tob
                && fill.filled_at >= body.created_at
                && fill.filled_at <= f.captured_at
                && previous.is_none_or(|at| fill.filled_at > at),
            OBJECT,
            "original ordered native prefix without foreign or future receipts",
        )?;
        if let Some(closing) = f.closing {
            ensure(
                fill.filled_at.checked_sub(Dur::MINUTE)? < closing.requested_at,
                OBJECT,
                "native fill bar opened before the original cancel/expiry request",
            )?;
        }
        qty = qty.checked_add(fill.qty)?;
        previous = Some(fill.filled_at);
    }
    ensure(
        qty == f.booked,
        OBJECT,
        "booked quantity equals native prefix",
    )?;
    ensure(
        matches!(
            f.state,
            OrderState::Approved
                | OrderState::SubmitPending
                | OrderState::Working
                | OrderState::Partial
                | OrderState::CancelPending
                | OrderState::Filled
                | OrderState::Canceled
                | OrderState::Expired
        ),
        OBJECT,
        "state belongs to the native producer",
    )?;
    ensure(
        f.state != OrderState::Filled || f.booked == f.target,
        OBJECT,
        "filled state has no remainder",
    )?;
    ensure(
        f.arms.tob.0 >= 0
            && f.arms.trade_through.0 >= 0
            && f.arms.queue.is_none_or(|q| {
                q.ahead.0 >= 0
                    && q.filled.0 >= 0
                    && q.last_event_time.is_none_or(|at| at <= f.captured_at)
            }),
        OBJECT,
        "nonnegative arm state and nonfuture queue cursor",
    )?;
    for fill in &f.arm_fills {
        ensure(
            fill.qty.0 > 0
                && fill.px.0 > 0
                && fill.bar_open >= body.created_at
                && fill.bar_open.checked_add(Dur::MINUTE)? <= f.captured_at,
            OBJECT,
            "counterfactual fills are positive closed historical bars",
        )?;
    }
    Ok(())
}
