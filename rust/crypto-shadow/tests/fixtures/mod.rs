//! Shared synthetic fixtures of the crypto-shadow behaviour tests (prices in USDT e8, tick 0.01).
//! The approval world mirrors `crypto-campaign/tests/approval.rs` (R0_plan 100, SCOUT reserved:
//! qty 8, u(P) 5, limit 100, E 95).
use std::collections::BTreeSet;

use crypto_campaign::approval::{
    ApprovedOrderIntent, IncreaseContext, SpentIntents, approve_risk_increase,
};
use crypto_campaign::protection_debt::ProtectionDebtBook;
use crypto_campaign::reservation::{CampaignBudget, LegReservation, ReservationPolicy};
use crypto_domain::authority::{AuthorityState, AuthorityStateFields, KillMode};
use crypto_domain::capital::{
    CapitalGrant, CapitalGrantFields, CapitalRequest, CapitalRequestFields, FeasibilityChecks,
    Multipliers,
};
use crypto_domain::ids::{ApprovalId, CampaignId, Digest32, LayerId, ReservationId, Revision};
use crypto_domain::num::{E8, Money, Px, Qty, Rate, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{
    FillArm, MarkSource, OrderIntent, OrderIntentBody, ProtectionState, ProtectionStateFields,
    ProtectionStatus, StopLine,
};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::trigger::LimitPolicy;
use crypto_shadow::arms::{BookLevel, BookSnapshot};

pub type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
pub type TestResult = Fallible<()>;

pub const CAMPAIGN: CampaignId = CampaignId(1);
pub const LAYER: LayerId = LayerId(1);
pub const RESERVATION: ReservationId = ReservationId(1);
pub const INTENT: Digest32 = Digest32([7; 32]);
pub const TICK: Px = Px(E8 / 100);
/// A 1m grid instant (28_333_334 minutes after the epoch).
pub const T0: Ts = Ts(1_700_000_040_000_000);
pub const MINUTE: i64 = 60_000_000;

/// `cents` hundredths of a USDT as a price (`px(10_000)` = 100.00).
pub const fn px(cents: i64) -> Px {
    Px(cents * (E8 / 100))
}

pub const fn qty(units: i64) -> Qty {
    Qty(units * E8)
}

/// `n` minutes after [`T0`].
pub const fn at(n: i64) -> Ts {
    Ts(T0.0 + n * MINUTE)
}

/// Money of `micros` millionths of a USDT (e16 scale).
pub const fn usdt_micros(micros: i128) -> Money {
    Money(micros * 10_000_000_000)
}

pub fn authority(kill_epoch: u64, mode: KillMode) -> Fallible<AuthorityState> {
    Ok(AuthorityState::try_from(AuthorityStateFields {
        kill_epoch,
        mode,
        reason: "operator".to_string(),
        tripped_at: Ts(0),
        available_at: Ts(0),
    })?)
}

pub fn all_arms() -> BTreeSet<FillArm> {
    BTreeSet::from([FillArm::Tob, FillArm::TradeThrough, FillArm::Queue])
}

pub fn book_arms() -> BTreeSet<FillArm> {
    BTreeSet::from([FillArm::Tob, FillArm::TradeThrough])
}

pub fn book(bids: &[(i64, i64)], asks: &[(i64, i64)]) -> BookSnapshot {
    let level = |(cents, units): &(i64, i64)| BookLevel {
        px: px(*cents),
        qty: qty(*units),
    };
    BookSnapshot {
        bids: bids.iter().map(level).collect(),
        asks: asks.iter().map(level).collect(),
    }
}

/// Post-only limit policy.
pub fn limit_policy(side: Side, cap_px: Px, room_limit_px: Px, time_box_end: Ts) -> LimitPolicy {
    LimitPolicy {
        side,
        post_only: true,
        peg_to_best: true,
        cap_px,
        room_limit_px,
        time_box_end,
        touch_peg: false,
    }
}

/// A risk-increasing BTC order intent of `campaign`.
pub fn increase_intent(
    campaign_id: CampaignId,
    side: Side,
    units: i64,
    policy: Option<LimitPolicy>,
    approval_id: ApprovalId,
    created_at: Ts,
) -> Fallible<OrderIntent> {
    Ok(OrderIntent::seal(OrderIntentBody {
        recipe: None,
        package: None,
        campaign_id,
        layer_id: LAYER,
        symbol: Symbol::BTC,
        side,
        qty: qty(units),
        reduce_only: false,
        approval_id: Some(approval_id),
        limit_policy: policy,
        created_at,
    })?)
}

/// A reduce-only BTC exit of `campaign` (side = inventory side).
pub fn reduce_intent(
    campaign_id: CampaignId,
    side: Side,
    units: i64,
    created_at: Ts,
) -> Fallible<OrderIntent> {
    Ok(OrderIntent::seal(OrderIntentBody {
        recipe: None,
        package: None,
        campaign_id,
        layer_id: LAYER,
        symbol: Symbol::BTC,
        side,
        qty: qty(units),
        reduce_only: true,
        approval_id: None,
        limit_policy: None,
        created_at,
    })?)
}

pub fn protection_state(side: Side, stop: Px) -> Fallible<ProtectionState> {
    Ok(ProtectionState::try_from(ProtectionStateFields {
        campaign_id: CAMPAIGN,
        side,
        close_stop: None,
        realtime_stop: StopLine {
            px: stop,
            version: 1,
        },
        reduce_only: true,
        status: ProtectionStatus::Protected,
        mark_source: MarkSource::MarkWs,
    })?)
}

fn scout_request() -> Fallible<CapitalRequest> {
    Ok(CapitalRequest::try_from(CapitalRequestFields {
        campaign_id: CAMPAIGN,
        layer_id: LAYER,
        symbol: Symbol::BTC,
        side: Side::Long,
        risk_fraction: Rate(1_000_000),
        multipliers: Multipliers {
            alignment: Rate(E8),
            rank: Rate(E8),
        },
        stage_fraction: Rate(40_000_000),
        limit_px: Px(100 * E8),
        emergency_px: Px(95 * E8),
        intent_hash: INTENT,
        requested_at: Ts(0),
    })?)
}

fn grant(kill_epoch: u64, expiry: Ts) -> Fallible<CapitalGrant> {
    Ok(CapitalGrant::try_from(CapitalGrantFields {
        campaign_id: CAMPAIGN,
        layer_id: LAYER,
        qty: qty(8),
        feasibility: FeasibilityChecks {
            margin: true,
            liquidation: true,
            liquidity: true,
            min_qty: true,
            min_notional: true,
            protection: true,
            cost_budget: true,
        },
        reservation_id: RESERVATION,
        kill_epoch,
        intent_hash: INTENT,
        expiry,
    })?)
}

/// Campaign 1 budget with the SCOUT stage reserved.
pub fn reserved_budget() -> Fallible<CampaignBudget> {
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        Money(100 * i128::from(E8) * i128::from(E8)),
        &[
            EntryStage::Scout,
            EntryStage::Confirmation,
            EntryStage::Conviction,
        ],
        ReservationPolicy::INITIAL,
    )?;
    let leg = LegReservation {
        reservation_id: RESERVATION,
        layer_id: LAYER,
        qty: qty(8),
        u_px: Px(5 * E8),
        leg_cost: Money(0),
    };
    budget.reserve_stage(EntryStage::Scout, &scout_request()?, leg)?;
    Ok(budget)
}

/// A certificate for the SCOUT of campaign 1 minted under CLEAR `kill_epoch`, valid until
/// `expiry`, with the post-only order intent it approves.
pub fn approved_scout(
    kill_epoch: u64,
    now: Ts,
    expiry: Ts,
    policy: LimitPolicy,
) -> Fallible<(OrderIntent, ApprovedOrderIntent)> {
    let clear = authority(kill_epoch, KillMode::Clear)?;
    let protection = ProtectionDebtBook::new();
    let budget = reserved_budget()?;
    let spent = SpentIntents::new();
    let ctx = IncreaseContext {
        authority: &clear,
        protection: &protection,
        budget: &budget,
        spent: &spent,
        reconciled: true,
        sized_revision: Revision(3),
        current_revision: Revision(3),
        now,
    };
    let approval = approve_risk_increase(&scout_request()?, &grant(kill_epoch, expiry)?, &ctx)?;
    let order = increase_intent(
        CAMPAIGN,
        Side::Long,
        8,
        Some(policy),
        approval.approval_id(),
        now,
    )?;
    Ok((order, approval.into_order_intent()))
}
