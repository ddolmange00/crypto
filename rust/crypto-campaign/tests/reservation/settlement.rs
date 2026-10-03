//! Original released grants remain closed while their actual cumulative fills settle.
use super::*;

#[test]
fn released_build_settlement_preserves_original_release_and_never_reopens_unused_risk() -> TestResult
{
    for prior_units in [0, 20] {
        for reason in [
            ReleaseReason::Cancelled,
            ReleaseReason::Killed,
            ReleaseReason::Expired,
        ] {
            let mut budget = all_stages()?;
            budget.reserve_stage(EntryStage::Scout, &request(1, SCOUT)?, leg(1, 40))?;
            if prior_units > 0 {
                fill(&mut budget, 1, prior_units)?;
            }
            let original = budget.release(ReservationId(1), reason)?;
            let snapshot = budget.clone();
            assert_eq!(
                budget.record_fill(ReservationId(1), Qty(E8), Px(E8)),
                Err(ReservationError::UnknownReservation(ReservationId(1)))
            );
            assert_eq!(
                budget, snapshot,
                "normal booking cannot revive a released grant"
            );
            let newly = budget.reconcile_released_fill(
                ReservationId(1),
                request(1, SCOUT)?.intent_hash,
                Qty(30 * E8),
                usdt(30),
            )?;
            assert_eq!(newly, usdt(30 - i128::from(prior_units)));
            assert_eq!(budget.r_filled(), usdt(30));
            assert_eq!(budget.r0_plan(), usdt(100));
            assert_eq!(budget.outstanding_risk()?, Money(0));
            assert_eq!(
                budget.stage_status(EntryStage::Scout),
                Some(StageStatus::Closed(reason))
            );
            assert_eq!(
                budget.released_reservation(ReservationId(1)),
                Some(&original)
            );
            let settled = budget.clone();
            assert_eq!(
                budget.reconcile_released_fill(
                    ReservationId(1),
                    request(1, SCOUT)?.intent_hash,
                    Qty(30 * E8),
                    usdt(30)
                )?,
                Money(0)
            );
            assert_eq!(budget, settled);
            assert!(matches!(
                budget.reserve_stage(EntryStage::Scout, &request(2, SCOUT)?, leg(2, 1)),
                Err(ReservationError::StageAlreadyUsed(EntryStage::Scout))
            ));
        }
    }
    Ok(())
}

#[test]
fn original_pyramid_late_settlement_counts_one_actual_add_without_changing_build_risk() -> TestResult
{
    let mut budget = all_stages()?;
    build(&mut budget, EntryStage::Scout, 1, SCOUT, 40)?;
    budget.reserve_pyramid(
        &request(10, Rate(E8))?,
        &winner_facts(1),
        add(10, usdt(10))?,
    )?;
    let original = budget.release(ReservationId(10), ReleaseReason::Expired)?;
    let hash = request(10, Rate(E8))?.intent_hash;
    for (units, delta) in [(4, 4), (4, 0), (10, 6), (10, 0)] {
        assert_eq!(
            budget.reconcile_released_fill(
                ReservationId(10),
                hash,
                Qty(units * E8),
                usdt(i128::from(units))
            )?,
            usdt(delta)
        );
        assert_eq!(budget.adds_filled(), 1);
        assert_eq!(budget.r_filled(), usdt(40));
        assert_eq!(budget.pyramid_risk(1), usdt(i128::from(units)));
        assert_eq!(budget.outstanding_risk()?, Money(0));
        assert_eq!(
            budget.released_reservation(ReservationId(10)),
            Some(&original)
        );
    }
    Ok(())
}

#[test]
fn foreign_regressed_conflicting_and_over_grant_settlement_preserve_the_entire_budget() -> TestResult
{
    let mut budget = all_stages()?;
    budget.reserve_stage(EntryStage::Scout, &request(1, SCOUT)?, leg(1, 40))?;
    let hash = request(1, SCOUT)?.intent_hash;
    assert!(
        budget
            .reconcile_released_fill(ReservationId(1), hash, Qty(E8), usdt(1))
            .is_err()
    );
    budget.release(ReservationId(1), ReleaseReason::Cancelled)?;
    budget.reconcile_released_fill(ReservationId(1), hash, Qty(20 * E8), usdt(20))?;
    for (id, owner, units, risk) in [
        (1, Digest32([99; 32]), 30, 30),
        (2, hash, 30, 30),
        (1, hash, 19, 19),
        (1, hash, 20, 21),
        (1, hash, 21, 20),
        (1, hash, 41, 39),
        (1, hash, 39, 41),
        (1, hash, -1, -1),
    ] {
        let before = budget.clone();
        assert!(
            budget
                .reconcile_released_fill(ReservationId(id), owner, Qty(units * E8), usdt(risk))
                .is_err()
        );
        assert_eq!(budget, before);
    }
    Ok(())
}
