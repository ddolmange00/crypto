//! BUILD reservation, PYRAMID limits and no carry-over (PLAN I29 C60-06; STRATEGY §6 MGMT-03 ·
//! §8 RISK-00 1 · 4; T08 T16 T37 T40 T83). Amounts in USDT; `u(P)` values are synthetic.
use std::collections::BTreeSet;
#[path = "reservation/settlement.rs"]
mod settlement;

use crypto_campaign::reservation::{
    CampaignBudget, LegReservation, PyramidBlock, PyramidFacts, PyramidLeg, ReleaseReason,
    ReservationError, ReservationPolicy, StageStatus,
};
use crypto_domain::authority::KillMode;
use crypto_domain::campaign::LayerKind;
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields, Multipliers};
use crypto_domain::ids::{CampaignId, Digest32, LayerId, ReservationId};
use crypto_domain::num::{E8, Money, Px, Qty, Rate, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::ProtectionStatus;
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::trend::{Alignment, Maturity};

const CAMPAIGN: CampaignId = CampaignId(1);
const SCOUT: Rate = Rate(40_000_000);
const CONFIRMATION: Rate = Rate(35_000_000);
const CONVICTION: Rate = Rate(25_000_000);

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
type TestResult = Fallible<()>;

fn usdt(amount: i128) -> Money {
    Money(amount * i128::from(E8) * i128::from(E8))
}

/// `R0_plan` = 100 USDT.
fn budget(planned: &[EntryStage]) -> Fallible<CampaignBudget> {
    Ok(CampaignBudget::open(
        CAMPAIGN,
        usdt(100),
        planned,
        ReservationPolicy::INITIAL,
    )?)
}

fn all_stages() -> Fallible<CampaignBudget> {
    budget(&[
        EntryStage::Scout,
        EntryStage::Confirmation,
        EntryStage::Conviction,
    ])
}

fn request(layer: u64, stage_fraction: Rate) -> Fallible<CapitalRequest> {
    Ok(CapitalRequest::try_from(CapitalRequestFields {
        campaign_id: CAMPAIGN,
        layer_id: LayerId(layer),
        symbol: Symbol::BTC,
        side: Side::Long,
        risk_fraction: Rate(1_000_000),
        multipliers: Multipliers {
            alignment: Rate(E8),
            rank: Rate(E8),
        },
        stage_fraction,
        limit_px: Px(100 * E8),
        emergency_px: Px(95 * E8),
        intent_hash: Digest32([u8::try_from(layer)?; 32]),
        requested_at: Ts(0),
    })?)
}

/// Leg of `units` units at `u(P)` = 1 USDT/unit, so its risk is `units` USDT.
fn leg(layer: u64, units: i64) -> LegReservation {
    LegReservation {
        reservation_id: ReservationId(layer),
        layer_id: LayerId(layer),
        qty: Qty(units * E8),
        u_px: Px(E8),
        leg_cost: Money(0),
    }
}

fn fill(budget: &mut CampaignBudget, layer: u64, units: i64) -> TestResult {
    budget.record_fill(ReservationId(layer), Qty(units * E8), Px(E8))?;
    Ok(())
}

/// Reserves and fully fills a stage of `units` risk, then completes it.
fn build(
    budget: &mut CampaignBudget,
    stage: EntryStage,
    layer: u64,
    share: Rate,
    units: i64,
) -> TestResult {
    budget.reserve_stage(stage, &request(layer, share)?, leg(layer, units))?;
    fill(budget, layer, units)?;
    budget.release(ReservationId(layer), ReleaseReason::Completed)?;
    Ok(())
}

fn winner_facts(continuation: u8) -> PyramidFacts {
    PyramidFacts {
        alignment: Alignment::With,
        promoted: false,
        r_e_pnl: usdt(30),
        maturity: Maturity::Mid,
        target_provisional: false,
        room_passes: true,
        in_event_window: false,
        protection: ProtectionStatus::Protected,
        authority: KillMode::Clear,
        htf_reversal_latch: false,
        continuation: Digest32([continuation; 32]),
    }
}

/// PYRAMID leg whose risk is `risk` (u = 1 USDT/unit, no funding) with a safe campaign line.
fn add(layer: u64, risk: Money) -> Fallible<PyramidLeg> {
    Ok(PyramidLeg {
        leg: LegReservation {
            reservation_id: ReservationId(layer),
            layer_id: LayerId(layer),
            qty: Qty(i64::try_from(risk.0 / i128::from(E8))?),
            u_px: Px(E8),
            leg_cost: Money(0),
        },
        funding: Money(0),
        campaign_loss_after: usdt(60),
    })
}

/// SCOUT 40 + CONFIRMATION 35 filled, CONVICTION never requested: BUILD R_filled = 75 USDT.
fn built_winner() -> Fallible<CampaignBudget> {
    built_winner_with(ReservationPolicy::INITIAL)
}

fn built_winner_with(policy: ReservationPolicy) -> Fallible<CampaignBudget> {
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        usdt(100),
        &[
            EntryStage::Scout,
            EntryStage::Confirmation,
            EntryStage::Conviction,
        ],
        policy,
    )?;
    build(&mut budget, EntryStage::Scout, 1, SCOUT, 40)?;
    build(&mut budget, EntryStage::Confirmation, 2, CONFIRMATION, 35)?;
    Ok(budget)
}

#[test]
fn t08_a_stage_without_a_real_anchor_has_no_budget_and_nothing_is_redistributed() -> TestResult {
    let mut budget = budget(&[EntryStage::Scout, EntryStage::Conviction])?;
    assert_eq!(budget.stage_budget(EntryStage::Confirmation).unwrap(), None);
    assert_eq!(
        budget.reserve_stage(
            EntryStage::Confirmation,
            &request(2, CONFIRMATION)?,
            leg(2, 35)
        ),
        Err(ReservationError::StageNotPlanned(EntryStage::Confirmation))
    );
    // CONVICTION keeps its own 25, not the 60 the missing layer would leave.
    assert_eq!(
        budget.stage_budget(EntryStage::Conviction).unwrap(),
        Some(usdt(25))
    );
    assert!(matches!(
        budget.reserve_stage(EntryStage::Conviction, &request(3, CONVICTION)?, leg(3, 60)),
        Err(ReservationError::OverStageBudget { budget, .. }) if budget == usdt(25)
    ));
    Ok(())
}

#[test]
fn t83_unfilled_build_budget_is_dropped_not_carried_over() -> TestResult {
    let mut budget = all_stages()?;
    budget
        .reserve_stage(EntryStage::Scout, &request(1, SCOUT)?, leg(1, 40))
        .unwrap();
    fill(&mut budget, 1, 20)?;
    let released = budget
        .release(ReservationId(1), ReleaseReason::Expired)
        .unwrap();
    assert_eq!(released.unfilled_risk, usdt(20));
    assert_eq!(budget.r_filled(), usdt(20));
    assert_eq!(budget.outstanding_risk().unwrap(), Money(0));

    // The expired SCOUT cannot be re-armed, and its unfilled 20 does not move to CONFIRMATION.
    assert_eq!(
        budget.reserve_stage(EntryStage::Scout, &request(4, SCOUT)?, leg(4, 20)),
        Err(ReservationError::StageAlreadyUsed(EntryStage::Scout))
    );
    let carried_share = Rate(CONFIRMATION.0 + 20_000_000);
    assert!(matches!(
        budget.reserve_stage(
            EntryStage::Confirmation,
            &request(2, carried_share)?,
            leg(2, 55)
        ),
        Err(ReservationError::StageFractionMismatch { .. })
    ));
    assert!(matches!(
        budget.reserve_stage(
            EntryStage::Confirmation,
            &request(2, CONFIRMATION)?,
            leg(2, 55)
        ),
        Err(ReservationError::OverStageBudget { .. })
    ));
    budget
        .reserve_stage(
            EntryStage::Confirmation,
            &request(2, CONFIRMATION)?,
            leg(2, 35),
        )
        .unwrap();
    Ok(())
}

#[test]
fn t16_plan_risk_stays_the_original_denominator_after_fills_at_a_new_stop() -> TestResult {
    let mut budget = all_stages()?;
    build(&mut budget, EntryStage::Scout, 1, SCOUT, 40)?;
    // CONFIRMATION fills at a tightened E: u = 0.5 USDT/unit, 70 units = 35 USDT.
    budget
        .reserve_stage(
            EntryStage::Confirmation,
            &request(2, CONFIRMATION)?,
            LegReservation {
                u_px: Px(E8 / 2),
                qty: Qty(70 * E8),
                ..leg(2, 0)
            },
        )
        .unwrap();
    budget
        .record_fill(ReservationId(2), Qty(70 * E8), Px(E8 / 2))
        .unwrap();
    assert_eq!(budget.r0_plan(), usdt(100));
    // A CONVICTION sized on an R0 re-derived from the new stop (120) is refused at 0.25 × 100.
    assert!(matches!(
        budget.reserve_stage(EntryStage::Conviction, &request(3, CONVICTION)?, leg(3, 30)),
        Err(ReservationError::OverStageBudget { budget, .. }) if budget == usdt(25)
    ));
    Ok(())
}

#[test]
fn t40_a_leg_that_would_exceed_the_campaign_cost_budget_is_refused() -> TestResult {
    let mut budget = all_stages()?;
    budget.record_cost(usdt(24)).unwrap();
    let costly = LegReservation {
        leg_cost: usdt(2),
        ..leg(1, 40)
    };
    assert_eq!(
        budget.reserve_stage(EntryStage::Scout, &request(1, SCOUT)?, costly),
        Err(ReservationError::CostBudgetExceeded {
            spent: usdt(24),
            leg_cost: usdt(2),
            budget: usdt(25),
        })
    );
    let within = LegReservation {
        leg_cost: usdt(1),
        ..leg(1, 40)
    };
    budget
        .reserve_stage(EntryStage::Scout, &request(1, SCOUT)?, within)
        .unwrap();
    Ok(())
}

#[test]
fn t83_pyramid_layer_risk_is_capped_by_filled_build_risk_with_decay_and_two_adds() -> TestResult {
    // The ≤ v63 arm (D-91 off): the cap base is the BUILD `R_filled`.
    let mut budget = built_winner_with(ReservationPolicy::BEFORE_V64)?;
    let pyramid_request = request(10, Rate(E8))?;
    // Layer 1 cap = 0.5 × 75 = 37.5 USDT.
    assert!(matches!(
        budget.reserve_pyramid(&pyramid_request, &winner_facts(1), add(10, usdt(38))?),
        Err(ReservationError::LayerOverCap { layer: 1, cap, .. }) if cap == Money(usdt(375).0 / 10)
    ));
    let kind = budget
        .reserve_pyramid(
            &pyramid_request,
            &winner_facts(1),
            add(10, Money(usdt(375).0 / 10))?,
        )
        .unwrap();
    assert_eq!(kind, LayerKind::Pyramid(1));
    assert_eq!(
        budget.stage_status(EntryStage::Conviction),
        Some(StageStatus::Forgone)
    );
    budget
        .record_fill(ReservationId(10), Qty(E8), Px(E8))
        .unwrap();
    budget
        .release(ReservationId(10), ReleaseReason::Completed)
        .unwrap();

    // Layer 2 cap = 0.25 × 75 = 18.75 USDT (same BUILD base).
    let second = request(11, Rate(E8))?;
    assert!(matches!(
        budget.reserve_pyramid(&second, &winner_facts(2), add(11, usdt(19))?),
        Err(ReservationError::LayerOverCap { layer: 2, .. })
    ));
    budget
        .reserve_pyramid(
            &second,
            &winner_facts(2),
            add(11, Money(usdt(1875).0 / 100))?,
        )
        .unwrap();
    budget
        .record_fill(ReservationId(11), Qty(E8), Px(E8))
        .unwrap();
    budget
        .release(ReservationId(11), ReleaseReason::Completed)
        .unwrap();

    assert_eq!(
        budget.evaluate_pyramid_eligibility(&winner_facts(3)),
        BTreeSet::from([PyramidBlock::MaxAdds])
    );
    Ok(())
}

#[test]
fn pyramid_risk_stays_apart_from_build_r_filled_and_campaign_loss_gates_the_add() -> TestResult {
    let mut budget = all_stages()?;
    build(&mut budget, EntryStage::Scout, 1, SCOUT, 40)?;
    build(&mut budget, EntryStage::Confirmation, 2, CONFIRMATION, 35)?;
    build(&mut budget, EntryStage::Conviction, 3, CONVICTION, 25)?;
    assert_eq!(budget.r_filled(), usdt(100));
    let with_loss = |layer, risk, loss| -> Fallible<PyramidLeg> {
        Ok(PyramidLeg {
            campaign_loss_after: usdt(loss),
            ..add(layer, usdt(risk))?
        })
    };

    // Add 1: cap 0.5 × R_filled(BUILD) = 50.
    budget.reserve_pyramid(
        &request(10, Rate(E8))?,
        &winner_facts(1),
        with_loss(10, 50, 90)?,
    )?;
    fill(&mut budget, 10, 50)?;
    budget.release(ReservationId(10), ReleaseReason::Completed)?;
    // Fill-time q × u now sums to 150, yet R_filled stays the BUILD 100 (≤ R0_plan).
    assert_eq!(budget.r_filled(), usdt(100));
    assert_eq!(budget.pyramid_risk(1), usdt(50));

    // Add 2: cap 0.25 × 100 = 25 (not 0.25 × 150), and the E_rt campaign loss must stay ≤ 100.
    let second = request(11, Rate(E8))?;
    assert!(matches!(
        budget.reserve_pyramid(&second, &winner_facts(2), with_loss(11, 30, 90)?),
        Err(ReservationError::LayerOverCap { layer: 2, cap, .. }) if cap == usdt(25)
    ));
    assert_eq!(
        budget.reserve_pyramid(&second, &winner_facts(2), with_loss(11, 25, 101)?),
        Err(ReservationError::CampaignLossOverPlan {
            loss: usdt(101),
            r0_plan: usdt(100),
        })
    );
    budget.reserve_pyramid(&second, &winner_facts(2), with_loss(11, 25, 100)?)?;
    fill(&mut budget, 11, 25)?;
    assert_eq!(budget.r_filled(), usdt(100));
    assert_eq!(budget.pyramid_risk_total()?, usdt(75));
    Ok(())
}

#[test]
fn t37_against_never_pyramids_and_neutral_only_after_promote() -> TestResult {
    let budget = built_winner()?;
    let with_alignment = |alignment, promoted| PyramidFacts {
        alignment,
        promoted,
        ..winner_facts(1)
    };
    assert_eq!(
        budget.evaluate_pyramid_eligibility(&with_alignment(Alignment::Against, true)),
        BTreeSet::from([PyramidBlock::AgainstAlignment])
    );
    assert_eq!(
        budget.evaluate_pyramid_eligibility(&with_alignment(Alignment::Neutral, false)),
        BTreeSet::from([PyramidBlock::NeutralNotPromoted])
    );
    assert!(
        budget
            .evaluate_pyramid_eligibility(&with_alignment(Alignment::Neutral, true))
            .is_empty()
    );
    assert!(
        budget
            .evaluate_pyramid_eligibility(&with_alignment(Alignment::With, false))
            .is_empty()
    );
    Ok(())
}

#[test]
fn pyramid_eligibility_lists_every_failed_condition() -> TestResult {
    let mut budget = built_winner()?;
    budget
        .reserve_stage(EntryStage::Conviction, &request(3, CONVICTION)?, leg(3, 25))
        .unwrap();
    let facts = PyramidFacts {
        r_e_pnl: Money(0),
        maturity: Maturity::Exhausted,
        target_provisional: true,
        room_passes: false,
        in_event_window: true,
        protection: ProtectionStatus::Pending,
        authority: KillMode::Entries,
        htf_reversal_latch: true,
        ..winner_facts(1)
    };
    assert_eq!(
        budget.evaluate_pyramid_eligibility(&facts),
        BTreeSet::from([
            PyramidBlock::NotInProfit,
            PyramidBlock::Exhausted,
            PyramidBlock::TargetProvisional,
            PyramidBlock::RoomFail,
            PyramidBlock::EventWindow,
            PyramidBlock::NotProtected,
            PyramidBlock::BuildOutstanding,
            PyramidBlock::Kill,
            PyramidBlock::HtfReversalLatch,
        ])
    );

    // After the BUILD reservation is recovered, a continuation event yields one add only.
    budget
        .release(ReservationId(3), ReleaseReason::Cancelled)
        .unwrap();
    budget
        .reserve_pyramid(&request(10, Rate(E8))?, &winner_facts(1), add(10, usdt(1))?)
        .unwrap();
    budget
        .release(ReservationId(10), ReleaseReason::Expired)
        .unwrap();
    assert_eq!(
        budget.evaluate_pyramid_eligibility(&winner_facts(1)),
        BTreeSet::from([PyramidBlock::ContinuationUsed])
    );
    Ok(())
}

/// D-91 (engine v64): the layer cap reads the fixed `R0_plan`. A campaign whose BUILD filled only
/// SCOUT leg 1 (R_filled 28 = the measured first-fill median 0.28 · R0, v60 replay) gets layer
/// caps 50 · 25 (≤ v63: 14 · 7), and the post-add campaign line `≤ R0_plan` still refuses an add
/// above it; PYRAMID risk stays apart from the BUILD `R_filled`.
#[test]
fn d91_pyramid_layer_cap_reads_r0_plan_and_campaign_loss_still_gates() -> TestResult {
    let open = |policy| -> Fallible<CampaignBudget> {
        let mut budget = CampaignBudget::open(
            CAMPAIGN,
            usdt(100),
            &[
                EntryStage::Scout,
                EntryStage::Confirmation,
                EntryStage::Conviction,
            ],
            policy,
        )?;
        build(&mut budget, EntryStage::Scout, 1, SCOUT, 28)?;
        Ok(budget)
    };
    let v63 = open(ReservationPolicy::BEFORE_V64)?;
    assert_eq!(v63.r_filled(), usdt(28));
    assert_eq!(v63.pyramid_cap_base(), usdt(28));
    assert_eq!(v63.pyramid_layer_cap(1)?, usdt(14));
    assert_eq!(v63.pyramid_layer_cap(2)?, usdt(7));

    // No BUILD fill, no add (base 0 under both arms).
    let empty = CampaignBudget::open(
        CAMPAIGN,
        usdt(100),
        &[EntryStage::Scout],
        ReservationPolicy::INITIAL,
    )?;
    assert_eq!(empty.pyramid_layer_cap(1)?, Money(0));
    let mut budget = open(ReservationPolicy::INITIAL)?;
    assert_eq!(budget.pyramid_cap_base(), usdt(100));
    assert_eq!(budget.pyramid_layer_cap(1)?, usdt(50));
    assert_eq!(budget.pyramid_layer_cap(2)?, usdt(25));
    let first = request(10, Rate(50_000_000))?;
    assert!(matches!(
        budget.reserve_pyramid(&first, &winner_facts(1), add(10, usdt(51))?),
        Err(ReservationError::LayerOverCap { layer: 1, cap, .. }) if cap == usdt(50)
    ));
    let with_loss = |layer, risk, loss| -> Fallible<PyramidLeg> {
        Ok(PyramidLeg {
            campaign_loss_after: usdt(loss),
            ..add(layer, usdt(risk))?
        })
    };
    assert_eq!(
        budget.reserve_pyramid(&first, &winner_facts(1), with_loss(10, 50, 101)?),
        Err(ReservationError::CampaignLossOverPlan {
            loss: usdt(101),
            r0_plan: usdt(100),
        })
    );
    // Reachability: a 50 USDT layer (above the v63 cap 14) is granted at a campaign loss of 100.
    budget.reserve_pyramid(&first, &winner_facts(1), with_loss(10, 50, 100)?)?;
    fill(&mut budget, 10, 50)?;
    budget.release(ReservationId(10), ReleaseReason::Completed)?;
    assert_eq!(budget.r_filled(), usdt(28));
    assert_eq!(budget.pyramid_risk(1), usdt(50));
    let second = request(11, Rate(25_000_000))?;
    assert!(matches!(
        budget.reserve_pyramid(&second, &winner_facts(2), with_loss(11, 26, 100)?),
        Err(ReservationError::LayerOverCap { layer: 2, cap, .. }) if cap == usdt(25)
    ));
    budget.reserve_pyramid(&second, &winner_facts(2), with_loss(11, 25, 100)?)?;
    Ok(())
}
