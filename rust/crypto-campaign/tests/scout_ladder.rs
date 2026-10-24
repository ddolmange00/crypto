//! D-53 SCOUT ladder (정민님 2026-10-13 "분할 진입 제대로, 불타기도 물타기도 정해진 시나리오대로"):
//! per-leg sizing against E (`sizing::size_stage_leg`) and per-leg reservation of the SCOUT budget
//! (`CampaignBudget::reserve_stage_leg`) — the loss at E of all legs stays the SCOUT budget, a
//! deeper leg gets a larger quantity for the same risk, unfilled shares are not carried (T83), and
//! the ladder survives the checkpoint snapshot.
use crypto_campaign::reservation::{
    CampaignBudget, LadderSlot, LegReservation, ReleaseReason, ReservationError, ReservationPolicy,
    StageStatus,
};
use crypto_campaign::sizing::{
    StageSizing, StageSizingInput, StageSkip, TouchRepeg, TouchRepegInput, size_stage,
    size_stage_leg, size_touch_repeg,
};
use crypto_campaign::snapshot::SnapshotLimits;
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields, Multipliers};
use crypto_domain::envelope::Provenance;
use crypto_domain::ids::{CampaignId, Digest32, LayerId, ReservationId};
use crypto_domain::instrument::{InstrumentSpec, InstrumentSpecFields};
use crypto_domain::num::{E8, Money, Px, Qty, Rate, Rounding, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::symbol::{Side, Symbol, Venue};
use crypto_scenario::cards::ScoutLadder;
use crypto_scenario::risk_geometry::{CostTerms, FeeSchedule, GateThresholds};

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
type TestResult = Fallible<()>;

const CAMPAIGN: CampaignId = CampaignId(1);
const SCOUT: Rate = Rate(40_000_000);
const LIMITS: SnapshotLimits = SnapshotLimits { max_entries: 256 };

/// Price in cents (e8 = cents × 1e6).
const fn cents(value: i64) -> Px {
    Px(value * 1_000_000)
}

const fn usdt(value: i64) -> Money {
    Money(value as i128 * 10_000_000_000_000_000)
}

fn slot(index: u8, percent: i64) -> LadderSlot {
    LadderSlot {
        index,
        weight: Rate(percent * 1_000_000),
    }
}

// ---- sizing -------------------------------------------------------------------------------

/// BTC with a 1e-8 quantity step (rounding at the e8 grid only) or the venue's 0.001 step.
fn btc_spec(step: Qty, min_notional: Money) -> Fallible<InstrumentSpec> {
    Ok(InstrumentSpec::try_from(InstrumentSpecFields {
        venue: Venue::BinanceUm,
        symbol: Symbol::BTC,
        effective_from: Ts(0),
        tick: Px(10_000_000),
        step,
        min_qty: step,
        min_notional,
        mmr: Rate(400_000),
        mmr_cum: Money(0),
        mmr_table_version: "mmr_table.v1".to_string(),
        provenance: Provenance::CModelled,
    })?)
}

/// Long SCOUT leg at `limit`, E 58,000, T1 70,000, R0_plan 100 USDT, s_SCOUT 0.40.
fn leg_input(limit: Px, spec: &InstrumentSpec) -> StageSizingInput<'_> {
    StageSizingInput {
        side: Side::Long,
        limit_px: limit,
        emergency_px: cents(5_800_000),
        t1_near: cents(7_000_000),
        terms: CostTerms {
            fees: FeeSchedule {
                maker: Rate(20_000),
                taker: Rate(50_000),
            },
            slip: cents(500),
            fund_rate: Rate(0),
        },
        thresholds: GateThresholds {
            room_min_r: Rate(E8),
            cost_multiple: Rate(3 * E8),
        },
        r0_plan: usdt(100),
        stage_fraction: SCOUT,
        carry: Money(0),
        spec,
    }
}

/// The three legs of `ScoutLadder::INITIAL` at 60,500 · 60,300 · 60,100 (deeper = nearer E).
fn size_ladder(spec: &InstrumentSpec) -> Fallible<Vec<crypto_campaign::sizing::SizedStage>> {
    let prices = [cents(6_050_000), cents(6_030_000), cents(6_010_000)];
    let mut sized = Vec::new();
    for (limit, weight) in prices.into_iter().zip(ScoutLadder::INITIAL.weights()) {
        match size_stage_leg(&leg_input(limit, spec), *weight)? {
            StageSizing::Sized(leg) => sized.push(leg),
            StageSizing::Skipped(skip) => return Err(format!("leg skipped: {skip:?}").into()),
        }
    }
    Ok(sized)
}

/// Each leg's loss at E is its share of the SCOUT budget: the legs together equal the SCOUT
/// budget up to rounding (budget floors + one quantity unit per leg) and never exceed it.
#[test]
fn ladder_leg_risks_at_e_sum_to_the_scout_budget() -> TestResult {
    let spec = btc_spec(Qty(1), usdt(5))?;
    let legs = size_ladder(&spec)?;
    let budget = usdt(100).mul_rate(SCOUT, Rounding::Floor)?;
    assert_eq!(budget, usdt(40));
    let mut total = Money(0);
    let mut slack = Money(0);
    for (leg, weight) in legs.iter().zip(ScoutLadder::INITIAL.weights()) {
        assert_eq!(leg.stage_budget, budget);
        assert_eq!(leg.leg_budget, budget.mul_rate(*weight, Rounding::Floor)?);
        assert_eq!(leg.stage_risk, Money::notional(leg.u_px, leg.qty));
        assert!(leg.stage_risk <= leg.leg_budget);
        total = total.checked_add(leg.stage_risk)?;
        // One e8 quantity unit at u(P) plus the floor of the leg budget.
        slack = slack
            .checked_add(Money::notional(leg.u_px, Qty(1)))?
            .checked_add(Money(1))?;
    }
    assert!(total <= budget, "legs {total:?} above the SCOUT budget");
    assert!(
        budget.checked_sub(total)? <= slack,
        "legs {total:?} short of the SCOUT budget beyond rounding"
    );
    Ok(())
}

/// A deeper leg (shorter distance to E) carries a larger quantity for the same risk share.
#[test]
fn deeper_leg_has_larger_quantity() -> TestResult {
    for spec in [
        btc_spec(Qty(1), usdt(5))?,
        btc_spec(Qty(100_000), usdt(50))?,
    ] {
        let legs = size_ladder(&spec)?;
        assert!(legs[0].u_px > legs[1].u_px && legs[1].u_px > legs[2].u_px);
        assert!(legs[0].qty < legs[1].qty, "{legs:?}");
        assert!(legs[1].qty < legs[2].qty, "{legs:?}");
    }
    Ok(())
}

/// The one-leg arm (`w = 1`) is `size_stage` exactly; a 30 % leg below the venue minimum is
/// dropped, never raised (T96) — the kernel then falls back to the one-leg SCOUT.
#[test]
fn whole_share_is_size_stage_and_small_leg_is_dropped() -> TestResult {
    let spec = btc_spec(Qty(100_000), usdt(50))?;
    let input = leg_input(cents(6_050_000), &spec);
    assert_eq!(size_stage_leg(&input, Rate(E8))?, size_stage(&input)?);
    let StageSizing::Sized(whole) = size_stage(&input)? else {
        return Err("the whole SCOUT must size".into());
    };
    assert_eq!(whole.leg_budget, whole.stage_budget);

    let mut small = leg_input(cents(6_050_000), &spec);
    small.r0_plan = usdt(1);
    assert!(matches!(
        size_stage_leg(&small, ScoutLadder::INITIAL.weights()[0])?,
        StageSizing::Skipped(StageSkip::BelowMinQty { .. } | StageSkip::BelowMinNotional { .. })
    ));
    assert!(size_stage_leg(&input, Rate(0)).is_err());
    assert!(size_stage_leg(&input, Rate(E8 + 1)).is_err());
    Ok(())
}

// ---- reservation --------------------------------------------------------------------------

/// `R0_plan` = 100 USDT, every stage planned: SCOUT budget 40, leg caps 12 / 12 / 16.
fn budget() -> Fallible<CampaignBudget> {
    Ok(CampaignBudget::open(
        CAMPAIGN,
        usdt(100),
        &[
            EntryStage::Scout,
            EntryStage::Confirmation,
            EntryStage::Conviction,
        ],
        ReservationPolicy::INITIAL,
    )?)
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

/// Grant `id` on layer `layer` of `units` units at u = 1 USDT/unit (risk = `units` USDT).
fn leg(id: u64, layer: u64, units: i64) -> LegReservation {
    LegReservation {
        reservation_id: ReservationId(id),
        layer_id: LayerId(layer),
        qty: Qty(units * E8),
        u_px: Px(E8),
        leg_cost: Money(0),
    }
}

/// Reserves the three INITIAL legs (12 / 12 / 16 USDT) as grants 1, 2, 3 on layers 1, 21, 22.
fn reserve_ladder(budget: &mut CampaignBudget) -> TestResult {
    for (id, layer, slot, units) in [
        (1, 1, slot(0, 30), 12),
        (2, 21, slot(1, 30), 12),
        (3, 22, slot(2, 40), 16),
    ] {
        budget.reserve_stage_leg(
            EntryStage::Scout,
            slot,
            &request(layer, SCOUT)?,
            leg(id, layer, units),
        )?;
    }
    Ok(())
}

/// The legs fill the SCOUT budget exactly, the stage stays reserved by leg 1, and the campaign
/// line still holds the other stages' budgets.
#[test]
fn ladder_legs_reserve_their_shares_of_the_scout_budget() -> TestResult {
    let mut budget = budget()?;
    reserve_ladder(&mut budget)?;
    assert_eq!(budget.outstanding_risk()?, usdt(40));
    assert_eq!(
        budget.stage_status(EntryStage::Scout),
        Some(StageStatus::Reserved(ReservationId(1)))
    );
    let legs: Vec<_> = budget.ladder_grants(EntryStage::Scout).collect();
    assert_eq!(
        legs,
        vec![
            (ReservationId(1), slot(0, 30)),
            (ReservationId(2), slot(1, 30)),
            (ReservationId(3), slot(2, 40)),
        ]
    );
    budget.reserve_stage(
        EntryStage::Confirmation,
        &request(2, Rate(35_000_000))?,
        leg(4, 2, 35),
    )?;
    assert_eq!(budget.outstanding_risk()?, usdt(75));
    Ok(())
}

/// Per-leg cap, duplicate guard, deeper leg without leg 1, slot range and share sum.
#[test]
fn ladder_leg_guards_refuse_carry_over_and_duplicates() -> TestResult {
    let scout = EntryStage::Scout;
    let mut budget = budget()?;
    // A deeper leg cannot open the stage.
    assert_eq!(
        budget.reserve_stage_leg(scout, slot(1, 30), &request(21, SCOUT)?, leg(2, 21, 12)),
        Err(ReservationError::LadderLegWithoutFirst(scout))
    );
    budget.reserve_stage_leg(scout, slot(0, 30), &request(1, SCOUT)?, leg(1, 1, 12))?;
    // Above its own share (12 USDT): refused even though the stage budget has room.
    assert!(matches!(
        budget.reserve_stage_leg(scout, slot(1, 30), &request(21, SCOUT)?, leg(2, 21, 13)),
        Err(ReservationError::OverStageBudget { budget, .. }) if budget == usdt(12)
    ));
    budget.reserve_stage_leg(scout, slot(1, 30), &request(21, SCOUT)?, leg(2, 21, 12))?;
    // Same (stage, leg) twice: duplicate guard.
    assert_eq!(
        budget.reserve_stage_leg(scout, slot(1, 30), &request(23, SCOUT)?, leg(5, 23, 1)),
        Err(ReservationError::LadderLegDuplicate {
            stage: scout,
            index: 1
        })
    );
    // Leg 1 twice: the stage is already used.
    assert_eq!(
        budget.reserve_stage_leg(scout, slot(0, 30), &request(24, SCOUT)?, leg(6, 24, 1)),
        Err(ReservationError::StageAlreadyUsed(scout))
    );
    // Shares above one stage, and an index beyond the ladder.
    assert!(matches!(
        budget.reserve_stage_leg(scout, slot(2, 50), &request(22, SCOUT)?, leg(3, 22, 1)),
        Err(ReservationError::LadderSlotInvalid { .. })
    ));
    assert!(matches!(
        budget.reserve_stage_leg(scout, slot(3, 10), &request(25, SCOUT)?, leg(7, 25, 1)),
        Err(ReservationError::LadderSlotInvalid { .. })
    ));
    // A one-leg stage has no ladder to join.
    let mut single = budget_one_leg()?;
    assert_eq!(
        single.reserve_stage_leg(scout, slot(1, 30), &request(21, SCOUT)?, leg(2, 21, 1)),
        Err(ReservationError::LadderLegWithoutFirst(scout))
    );
    Ok(())
}

fn budget_one_leg() -> Fallible<CampaignBudget> {
    let mut budget = budget()?;
    budget.reserve_stage(EntryStage::Scout, &request(1, SCOUT)?, leg(1, 1, 40))?;
    Ok(budget)
}

/// The stage closes only with its last leg (reason of that leg); the unfilled remainder of every
/// leg is dropped (T83) and the stage never reopens.
#[test]
fn stage_closes_with_its_last_leg_and_nothing_carries() -> TestResult {
    let scout = EntryStage::Scout;
    let mut budget = budget()?;
    reserve_ladder(&mut budget)?;
    budget.record_fill(ReservationId(1), Qty(12 * E8), Px(E8))?;
    budget.release(ReservationId(1), ReleaseReason::Completed)?;
    assert_eq!(
        budget.stage_status(scout),
        Some(StageStatus::Reserved(ReservationId(2)))
    );
    // TRIGGERED: the unfilled deeper legs are cancelled.
    let released = budget.release(ReservationId(2), ReleaseReason::Cancelled)?;
    assert_eq!(released.unfilled_risk, usdt(12));
    assert_eq!(
        budget.stage_status(scout),
        Some(StageStatus::Reserved(ReservationId(3)))
    );
    budget.release(ReservationId(3), ReleaseReason::Cancelled)?;
    assert_eq!(
        budget.stage_status(scout),
        Some(StageStatus::Closed(ReleaseReason::Cancelled))
    );
    assert_eq!(budget.r_filled(), usdt(12));
    assert_eq!(budget.outstanding_risk()?, Money(0));
    assert_eq!(
        budget.reserve_stage_leg(scout, slot(0, 30), &request(1, SCOUT)?, leg(8, 1, 1)),
        Err(ReservationError::StageAlreadyUsed(scout))
    );
    assert_eq!(
        budget.reserve_stage_leg(scout, slot(1, 30), &request(21, SCOUT)?, leg(9, 21, 1)),
        Err(ReservationError::StageAlreadyUsed(scout))
    );
    Ok(())
}

/// Kill releases every leg at once (risk-increasing orders cancelled, RISK-00 5).
#[test]
fn kill_releases_every_ladder_leg() -> TestResult {
    let mut budget = budget()?;
    reserve_ladder(&mut budget)?;
    let released = budget.release_all(ReleaseReason::Killed)?;
    assert_eq!(released.len(), 3);
    assert_eq!(
        budget.stage_status(EntryStage::Scout),
        Some(StageStatus::Closed(ReleaseReason::Killed))
    );
    assert_eq!(budget.outstanding_risk()?, Money(0));
    Ok(())
}

/// The ladder is part of the checkpoint: open, partly filled and released legs restore equal; a
/// snapshot that lost the ladder is refused (three SCOUT grants without legs); a one-leg budget
/// writes no ladder.
#[test]
fn ladder_survives_the_budget_snapshot() -> TestResult {
    let mut original = budget()?;
    reserve_ladder(&mut original)?;
    original.record_fill(ReservationId(1), Qty(5 * E8), Px(E8))?;
    original.release(ReservationId(1), ReleaseReason::Completed)?;
    original.record_fill(ReservationId(2), Qty(3 * E8), Px(E8))?;
    let snapshot = original.capture_snapshot();
    assert_eq!(snapshot.ladder.len(), 3);
    let restored = CampaignBudget::restore_snapshot_checked(snapshot.clone(), LIMITS)?;
    assert_eq!(restored, original);

    let mut lost = snapshot.clone();
    lost.ladder.clear();
    assert!(CampaignBudget::restore_snapshot_checked(lost, LIMITS).is_err());
    let mut no_first = snapshot;
    no_first.ladder.retain(|(id, _)| *id != ReservationId(1));
    assert!(CampaignBudget::restore_snapshot_checked(no_first, LIMITS).is_err());

    let single = budget_one_leg()?;
    let snapshot = single.capture_snapshot();
    assert!(snapshot.ladder.is_empty());
    assert_eq!(
        CampaignBudget::restore_snapshot_checked(snapshot, LIMITS)?,
        single
    );
    Ok(())
}

/// `reserve_stage` is `reserve_stage_leg` with the one-leg slot: same budget, no ladder.
#[test]
fn one_leg_slot_is_the_pre_ladder_rule() -> TestResult {
    let mut a = budget()?;
    let mut b = budget()?;
    a.reserve_stage(EntryStage::Scout, &request(1, SCOUT)?, leg(1, 1, 40))?;
    b.reserve_stage_leg(
        EntryStage::Scout,
        LadderSlot::SINGLE,
        &request(1, SCOUT)?,
        leg(1, 1, 40),
    )?;
    assert_eq!(a, b);
    assert_eq!(a.ladder_grant(ReservationId(1)), None);
    assert!(matches!(
        a.reserve_stage(EntryStage::Scout, &request(2, SCOUT)?, leg(2, 2, 1)),
        Err(ReservationError::StageAlreadyUsed(EntryStage::Scout))
    ));
    Ok(())
}

// ---- D-57 ① SCOUT carry -------------------------------------------------------------------

const CONFIRMATION: Rate = Rate(35_000_000);
const CONVICTION: Rate = Rate(25_000_000);

/// D-57 ①: TRIGGERED cancels the unfilled legs 2 and 3, so their 30 % + 40 % of the SCOUT budget
/// (12 + 16 USDT) is added once to CONFIRMATION (35 + 28 = 63 USDT); CONVICTION keeps its own 25.
/// Every stage filled in full is exactly `R0_plan` at E (12 + 63 + 25 = 100), never above, and the
/// carry survives the checkpoint.
#[test]
fn triggered_unfilled_legs_carry_to_confirmation_once() -> TestResult {
    let confirmation = EntryStage::Confirmation;
    let mut budget = budget()?;
    reserve_ladder(&mut budget)?;
    budget.record_fill(ReservationId(1), Qty(12 * E8), Px(E8))?;
    budget.release(ReservationId(1), ReleaseReason::Completed)?;
    budget.mark_scout_carry(ReservationId(2));
    budget.mark_scout_carry(ReservationId(3));
    budget.release(ReservationId(2), ReleaseReason::Cancelled)?;
    budget.release(ReservationId(3), ReleaseReason::Cancelled)?;
    assert_eq!(budget.stage_carry(confirmation), usdt(28));
    assert_eq!(budget.stage_budget(confirmation)?, Some(usdt(63)));
    assert_eq!(budget.stage_carry(EntryStage::Conviction), Money(0));
    assert!(matches!(
        budget.reserve_stage(confirmation, &request(2, CONFIRMATION)?, leg(4, 2, 64)),
        Err(ReservationError::OverStageBudget { budget, .. }) if budget == usdt(63)
    ));
    budget.reserve_stage(confirmation, &request(2, CONFIRMATION)?, leg(4, 2, 63))?;
    let snapshot = budget.capture_snapshot();
    assert_eq!(snapshot.carry, vec![(confirmation, usdt(28))]);
    assert_eq!(
        CampaignBudget::restore_snapshot_checked(snapshot, LIMITS)?,
        budget
    );
    budget.record_fill(ReservationId(4), Qty(63 * E8), Px(E8))?;
    budget.release(ReservationId(4), ReleaseReason::Completed)?;
    budget.reserve_stage(
        EntryStage::Conviction,
        &request(3, CONVICTION)?,
        leg(5, 3, 25),
    )?;
    budget.record_fill(ReservationId(5), Qty(25 * E8), Px(E8))?;
    assert_eq!(budget.r_filled(), budget.r0_plan());
    assert_eq!(budget.r_filled(), usdt(100));
    Ok(())
}

/// A partially filled leg carries its unfilled remainder (leg 2: 1 of 12 units filled → 11/12 of
/// its 12 USDT share = 11 USDT), an unfilled marked leg carries its whole share (leg 3: 16), a
/// one-leg SCOUT carries the whole SCOUT budget, a CONFIRMATION already reserved receives
/// nothing, and a snapshot carrying more than the SCOUT budget is refused.
#[test]
fn unfilled_remainders_carry_only_into_an_open_confirmation() -> TestResult {
    let confirmation = EntryStage::Confirmation;
    let mut budget = budget()?;
    reserve_ladder(&mut budget)?;
    budget.mark_scout_carry(ReservationId(2));
    budget.mark_scout_carry(ReservationId(3));
    budget.record_fill(ReservationId(2), Qty(E8), Px(E8))?;
    let marked = budget.capture_snapshot();
    assert_eq!(marked.carry_marked, vec![ReservationId(2), ReservationId(3)]);
    assert_eq!(
        CampaignBudget::restore_snapshot_checked(marked, LIMITS)?,
        budget
    );
    budget.release(ReservationId(2), ReleaseReason::Completed)?;
    assert_eq!(budget.stage_carry(confirmation), usdt(11));
    budget.release(ReservationId(3), ReleaseReason::Cancelled)?;
    assert_eq!(budget.stage_carry(confirmation), usdt(27));
    // The campaign line still holds: R_filled 1 + leg 1 open 12 + the carried CONFIRMATION
    // 35 + 27 = 62 → 75 ≤ R0_plan 100.
    budget.reserve_stage(confirmation, &request(2, CONFIRMATION)?, leg(4, 2, 62))?;
    assert!(budget.r_filled().checked_add(budget.outstanding_risk()?)? <= budget.r0_plan());
    let mut tampered = budget.capture_snapshot();
    tampered.carry = vec![(confirmation, usdt(41))];
    assert!(CampaignBudget::restore_snapshot_checked(tampered, LIMITS).is_err());

    let mut single = budget_one_leg()?;
    single.mark_scout_carry(ReservationId(1));
    single.release(ReservationId(1), ReleaseReason::Cancelled)?;
    assert_eq!(single.stage_carry(confirmation), usdt(40));

    let mut late = budget_one_leg()?;
    late.mark_scout_carry(ReservationId(1));
    late.reserve_stage(confirmation, &request(2, CONFIRMATION)?, leg(4, 2, 35))?;
    late.release(ReservationId(1), ReleaseReason::Cancelled)?;
    assert_eq!(late.stage_carry(confirmation), Money(0));
    Ok(())
}

/// The sizing side of the carry: the stage budget is `floor(R0_plan × s) + carry` and the sized
/// risk at E stays within it.
#[test]
fn carry_raises_the_sized_stage_budget() -> TestResult {
    let spec = btc_spec(Qty(1), usdt(5))?;
    let plain = leg_input(cents(6_050_000), &spec);
    let carried = StageSizingInput {
        carry: usdt(28),
        ..plain
    };
    let (StageSizing::Sized(base), StageSizing::Sized(more)) =
        (size_stage(&plain)?, size_stage(&carried)?)
    else {
        return Err("both stages must size".into());
    };
    assert_eq!(more.stage_budget, base.stage_budget.checked_add(usdt(28))?);
    assert!(more.qty > base.qty);
    assert!(more.stage_risk <= more.stage_budget);
    let negative = StageSizingInput {
        carry: Money(-1),
        ..plain
    };
    assert!(size_stage(&negative).is_err());
    Ok(())
}

/// D-57 ② touch re-peg (lead decision 2026-10-13): long, E 100.00, no costs; the bid rises from
/// 110.00 to 120.00, so u doubles (10 → 20) and q halves (10 → 5) and q·u stays the approved
/// 100 USDT. Toward E the quantity never rises above the current one; below the venue minimum the
/// stage ends.
#[test]
fn touch_repeg_halves_q_when_u_doubles_and_keeps_the_approved_risk() -> TestResult {
    let spec = btc_spec(Qty(1), usdt(5))?;
    let zero = CostTerms {
        fees: FeeSchedule {
            maker: Rate(0),
            taker: Rate(0),
        },
        slip: Px(0),
        fund_rate: Rate(0),
    };
    let approved = usdt(100);
    let units = |n: i64| Qty(n * E8);
    let input = |px: Px| TouchRepegInput {
        side: Side::Long,
        limit_px: px,
        emergency_px: cents(10_000),
        terms: zero,
        approved_risk: approved,
        cap_qty: units(10),
        spec: &spec,
    };
    assert_eq!(
        size_touch_repeg(&input(cents(11_000)))?,
        TouchRepeg::Sized {
            qty: units(10),
            u_px: cents(1_000)
        }
    );
    let TouchRepeg::Sized { qty, u_px } = size_touch_repeg(&input(cents(12_000)))? else {
        return Err("the re-peg must size".into());
    };
    assert_eq!((qty, u_px), (units(5), cents(2_000)));
    assert!(Money::notional(u_px, qty) <= approved);
    assert_eq!(
        size_touch_repeg(&input(cents(10_500)))?,
        TouchRepeg::Sized {
            qty: units(10),
            u_px: cents(500)
        },
        "toward E: 20 units by risk, capped at the approved 10"
    );
    let tiny = TouchRepegInput {
        approved_risk: Money(1_000_000_000_000_000),
        ..input(cents(12_000))
    };
    assert!(matches!(
        size_touch_repeg(&tiny)?,
        TouchRepeg::Skipped(StageSkip::BelowMinQty { .. } | StageSkip::BelowMinNotional { .. })
    ));
    Ok(())
}

/// v61 review #2: no SCOUT leg filled, so the kernel removes the never-opened campaign; its
/// carry (the whole 40 USDT SCOUT budget) is re-seeded once into the fresh budget the CONFIRMATION
/// opens at the same R0_plan: the CONFIRMATION budget is 35 + 40 = 75 USDT. A second seed, a seed
/// above the SCOUT budget or into a budget already holding a reservation is refused.
#[test]
fn removed_campaign_carry_is_seeded_into_the_reopened_confirmation_budget() -> TestResult {
    let mut removed = budget_one_leg()?;
    removed.mark_scout_carry(ReservationId(1));
    removed.release(ReservationId(1), ReleaseReason::Cancelled)?;
    let carry = removed.stage_carry(EntryStage::Confirmation);
    assert_eq!(carry, usdt(40));
    let confirmation = EntryStage::Confirmation;
    let mut reopened = budget()?;
    reopened.seed_confirmation_carry(carry)?;
    assert_eq!(reopened.stage_budget(confirmation)?, Some(usdt(75)));
    assert!(reopened.seed_confirmation_carry(carry).is_err());
    assert!(budget()?.seed_confirmation_carry(usdt(41)).is_err());
    assert!(budget_one_leg()?.seed_confirmation_carry(carry).is_err());
    reopened.reserve_stage(confirmation, &request(2, CONFIRMATION)?, leg(4, 2, 75))?;
    assert_eq!(
        CampaignBudget::restore_snapshot_checked(reopened.capture_snapshot(), LIMITS)?,
        reopened
    );
    Ok(())
}

// ---- D-90 (engine v64) ------------------------------------------------------------------------

/// D-90: the v64 default ladder is 50/25/25 (v63 arm 30/30/40), AGAINST still one leg; leg 1 =
/// R0 × s_SCOUT × 0.5 = 20 % of R0 (12 % under 30/30/40).
#[test]
fn d90_v64_ladder_is_50_25_25_and_leg1_is_twenty_percent_of_r0() -> TestResult {
    use crypto_domain::trend::Alignment;
    use crypto_scenario::cards::ScenarioPolicy;
    ScoutLadder::V64.validate()?;
    assert_eq!(
        ScoutLadder::V64.weights(),
        &[Rate(50_000_000), Rate(25_000_000), Rate(25_000_000)]
    );
    assert_eq!(ScenarioPolicy::v3_initial().scout_ladder, ScoutLadder::V64);
    assert_eq!(ScenarioPolicy::before_v64().scout_ladder, ScoutLadder::INITIAL);
    assert_eq!(
        ScoutLadder::V64.for_alignment(Alignment::Against),
        ScoutLadder::SINGLE
    );
    assert_eq!(
        ScoutLadder::V64.for_alignment(Alignment::Neutral),
        ScoutLadder::V64
    );
    let spec = btc_spec(Qty(1), usdt(5))?;
    let StageSizing::Sized(leg1) =
        size_stage_leg(&leg_input(cents(6_050_000), &spec), ScoutLadder::V64.weights()[0])?
    else {
        return Err("leg 1 must size".into());
    };
    assert_eq!(leg1.leg_budget, usdt(20));
    let StageSizing::Sized(old) =
        size_stage_leg(&leg_input(cents(6_050_000), &spec), ScoutLadder::INITIAL.weights()[0])?
    else {
        return Err("leg 1 must size".into());
    };
    assert_eq!(old.leg_budget, usdt(12));
    assert!(leg1.qty > old.qty);
    Ok(())
}

/// D-90 invariant: all three v64 legs filled lose at most R0 × s_SCOUT at E (each leg sized
/// against E on its own share), on the e8 grid and on the venue 0.001 step.
#[test]
fn d90_all_three_v64_legs_filled_lose_at_most_the_scout_budget() -> TestResult {
    let budget = usdt(100).mul_rate(SCOUT, Rounding::Floor)?;
    for spec in [
        btc_spec(Qty(1), usdt(5))?,
        btc_spec(Qty(100_000), usdt(50))?,
    ] {
        let prices = [cents(6_050_000), cents(6_030_000), cents(6_010_000)];
        let mut total = Money(0);
        for (limit, weight) in prices.into_iter().zip(ScoutLadder::V64.weights()) {
            let StageSizing::Sized(leg) = size_stage_leg(&leg_input(limit, &spec), *weight)? else {
                return Err("v64 leg skipped".into());
            };
            assert!(leg.stage_risk <= leg.leg_budget);
            assert_eq!(leg.leg_budget, budget.mul_rate(*weight, Rounding::Floor)?);
            total = total.checked_add(leg.stage_risk)?;
        }
        assert!(total <= budget, "legs {total:?} above R0 × s_SCOUT {budget:?}");
    }
    Ok(())
}

/// D-90 reservation: the v64 leg caps are 20 / 10 / 10 of the 40 USDT SCOUT budget; leg 1 above
/// 20 is refused, the three legs together reserve exactly the SCOUT budget.
#[test]
fn d90_v64_legs_reserve_20_10_10_of_the_scout_budget() -> TestResult {
    let scout = EntryStage::Scout;
    let mut budget = budget()?;
    assert!(matches!(
        budget.reserve_stage_leg(scout, slot(0, 50), &request(1, SCOUT)?, leg(1, 1, 21)),
        Err(ReservationError::OverStageBudget { budget, .. }) if budget == usdt(20)
    ));
    for (id, layer, slot, units) in [
        (1, 1, slot(0, 50), 20),
        (2, 21, slot(1, 25), 10),
        (3, 22, slot(2, 25), 10),
    ] {
        budget.reserve_stage_leg(scout, slot, &request(layer, SCOUT)?, leg(id, layer, units))?;
    }
    assert_eq!(budget.outstanding_risk()?, usdt(40));
    Ok(())
}
