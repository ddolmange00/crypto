//! Owned campaign state round-trips preserve the next real reducer result, not just a summary.
#[path = "state_snapshots/fixture.rs"]
mod fixture;

use crypto_campaign::accounting::{
    CampaignLedger, CampaignLedgerSnapshot, FillTarget, ReduceCause, ReduceScope,
};
use crypto_campaign::approval::{SpentIntents, SpentIntentsSnapshot};
use crypto_campaign::protection_debt::ProtectionDebtBook;
use crypto_campaign::reservation::{
    CampaignBudget, CampaignBudgetSnapshot, PyramidBlock, ReleaseReason, ReservationPolicy,
    StageStatusSnapshot,
};
use crypto_campaign::snapshot::SnapshotLimits;
use crypto_domain::campaign::LayerKind;
use crypto_domain::ids::{Digest32, LayerId, ReservationId, canonical_digest};
use crypto_domain::num::{E8, Money, Qty, Rate};
use crypto_domain::scenario::EntryStage;
use crypto_domain::symbol::Side;
use crypto_scenario::cards::ScenarioPolicy;
use fixture::*;

const LIMITS: SnapshotLimits = SnapshotLimits { max_entries: 256 };
fn increase(layer: u64) -> FillTarget {
    FillTarget::Increase {
        layer_id: LayerId(layer),
        kind: LayerKind::Build(EntryStage::Confirmation),
        u_px: px(1),
    }
}
fn reduce(scope: ReduceScope) -> FillTarget {
    FillTarget::Reduce {
        scope,
        cause: ReduceCause::ProtectionStop,
    }
}

fn historical_ledger(side: Side) -> Fallible<CampaignLedger> {
    let mut ledger = CampaignLedger::open(CAMPAIGN, side, ScenarioPolicy::v3_initial().fees);
    post(&mut ledger, 3, 100, 1, increase(1))?;
    post(&mut ledger, 5, 110, 3, increase(2))?;
    let source = source()?;
    ledger
        .record_funding_source(&source)?
        .ok_or("original funding")?;
    post(&mut ledger, 2, 105, 4, increase(1))?;
    ledger
        .correct_funding_source(&source)?
        .ok_or("increase correction")?;
    post(&mut ledger, 1, 108, 5, reduce(ReduceScope::Campaign))?;
    ledger
        .correct_funding_source(&source)?
        .ok_or("reduce correction")?;
    ledger.retain_inventory_from(at(6))?;
    Ok(ledger)
}

#[test]
fn ledger_roundtrip_preserves_compacted_cohorts_next_historical_stop_and_funding() -> Fallible<()> {
    for side in [Side::Long, Side::Short] {
        let mut original = historical_ledger(side)?;
        let snapshot = original.capture_snapshot();
        canonical_digest("crypto.v3.CampaignSnapshotTest.v1", &snapshot)?;
        let mut restored = CampaignLedger::restore_snapshot_checked(snapshot, LIMITS)?;
        assert_eq!(restored, original);
        assert_eq!(restored.inventory_history_floor(), Some(at(6)));
        assert!(restored.inventory_before(at(5)).is_err());
        assert_eq!(restored.protection_quantities()[&at(6)], qty(9));
        assert_eq!(
            post(&mut original, 2, 97, 8, reduce(ReduceScope::Through(at(6))))?,
            post(&mut restored, 2, 97, 8, reduce(ReduceScope::Through(at(6))))?
        );
        assert_eq!(
            original.correct_funding_source(&source()?)?,
            restored.correct_funding_source(&source()?)?
        );
        assert_eq!(
            post(&mut original, 1, 109, 9, increase(1))?,
            post(&mut restored, 1, 109, 9, increase(1))?
        );
        assert_eq!(
            original.correct_funding_source(&source()?)?,
            restored.correct_funding_source(&source()?)?
        );
        assert_eq!(restored, original);
        assert_eq!(
            original.validate_at_mark(px(111))?,
            restored.validate_at_mark(px(111))?
        );
        assert_eq!(original.correct_funding_source(&source()?)?, None);
        assert_eq!(restored.correct_funding_source(&source()?)?, None);
    }
    Ok(())
}

#[test]
fn zero_exposure_original_and_late_correction_roundtrip_preserve_full_amount() -> Fallible<()> {
    let mut original =
        CampaignLedger::open(CAMPAIGN, Side::Long, ScenarioPolicy::v3_initial().fees);
    let source = source()?;
    assert_eq!(original.record_funding_source(&source)?, None);
    post(&mut original, 2, 100, 4, increase(1))?;
    original
        .correct_funding_source(&source)?
        .ok_or("zero original correction")?;
    let mut restored =
        CampaignLedger::restore_snapshot_checked(original.capture_snapshot(), LIMITS)?;
    assert!(restored.funding_entries().is_empty());
    post(&mut original, 2, 97, 8, reduce(ReduceScope::Through(at(8))))?;
    post(&mut restored, 2, 97, 8, reduce(ReduceScope::Through(at(8))))?;
    assert_eq!(
        original.correct_funding_source(&source)?,
        restored.correct_funding_source(&source)?
    );
    assert_eq!(restored.funding_paid()?, Money(0));
    assert_eq!(restored, original);
    Ok(())
}

#[test]
fn malformed_ledger_quantities_cursors_and_funding_are_refused() -> Fallible<()> {
    let valid = historical_ledger(Side::Long)?.capture_snapshot();
    let corruptions: &[fn(&mut CampaignLedgerSnapshot)] = &[
        |state| state.schema.push('x'),
        |state| state.open_qty = Qty(state.open_qty.0 + 1),
        |state| state.layers.push(state.layers[0].clone()),
        |state| state.layers[0].filled_risk = Money(state.layers[0].filled_risk.0 + 1),
        |state| state.inventory_history.surviving[0].1 = Qty(1),
        |state| state.inventory_history.cohorts[0].0 = LayerId(999),
        |state| state.inventory_history.before_floor = Qty(-1),
        |state| state.inventory_history.floor = Some(at(7)),
        |state| state.funding_current[0].1.amount = Money(1),
        |state| state.funding_corrections[0].paid_cost_delta = Money(1),
        |state| state.funding_corrections[0].previous_inventory = Qty(0),
        |state| state.funding_corrections[0].original_amount = Money(0),
        |state| state.maker_fee = Rate(-1),
    ];
    for corrupt in corruptions {
        let mut candidate = valid.clone();
        corrupt(&mut candidate);
        assert!(CampaignLedger::restore_snapshot_checked(candidate, LIMITS).is_err());
    }
    assert!(
        CampaignLedger::restore_snapshot_checked(valid.clone(), SnapshotLimits { max_entries: 1 })
            .is_err()
    );
    let mut reordered = valid;
    reordered.layers.reverse();
    assert!(CampaignLedger::restore_snapshot_checked(reordered, LIMITS).is_err());
    Ok(())
}

#[test]
fn entry_cohort_cannot_move_before_its_economic_inventory() -> Fallible<()> {
    let mut ledger = CampaignLedger::open(CAMPAIGN, Side::Long, ScenarioPolicy::v3_initial().fees);
    post(&mut ledger, 2, 100, 10, increase(1))?;
    let valid = ledger.capture_snapshot();
    assert_eq!(ledger.inventory_before(at(5))?, Qty(0));
    let mut forged = valid.clone();
    forged.inventory_history.cohorts[0].1[0].0 = at(0);
    forged.inventory_history.surviving[0].0 = at(0);
    assert!(CampaignLedger::restore_snapshot_checked(forged, LIMITS).is_err());
    let mut restored = CampaignLedger::restore_snapshot_checked(valid, LIMITS)?;
    assert!(post(&mut restored, 2, 97, 5, reduce(ReduceScope::Through(at(5)))).is_err());
    // Folding the old entry to the floor is a valid retained convention, not an early entry.
    ledger.retain_inventory_from(at(12))?;
    assert_eq!(
        CampaignLedger::restore_snapshot_checked(ledger.capture_snapshot(), LIMITS)?,
        ledger
    );
    Ok(())
}

fn partial_budget() -> Fallible<CampaignBudget> {
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        money(100),
        &[
            EntryStage::Scout,
            EntryStage::Confirmation,
            EntryStage::Conviction,
        ],
        ReservationPolicy::INITIAL,
    )?;
    budget.reserve_stage(
        EntryStage::Scout,
        &request(1, Rate(40_000_000))?,
        leg(1, 40),
    )?;
    fill_budget(&mut budget, 1, 20)?;
    budget.release(ReservationId(1), ReleaseReason::Killed)?;
    budget.reserve_stage(
        EntryStage::Confirmation,
        &request(2, Rate(35_000_000))?,
        leg(2, 35),
    )?;
    fill_budget(&mut budget, 2, 10)?;
    budget.record_cost(money(1))?;
    budget.reconcile_funding_cost(Digest32([90; 32]), money(2))?;
    Ok(budget)
}

#[test]
fn budget_roundtrip_preserves_open_and_released_grants_before_next_settlement() -> Fallible<()> {
    let mut original = partial_budget()?;
    let snapshot = original.capture_snapshot();
    canonical_digest("crypto.v3.CampaignSnapshotTest.v1", &snapshot)?;
    let mut restored = CampaignBudget::restore_snapshot_checked(snapshot, LIMITS)?;
    assert_eq!(original, restored);
    assert_eq!(
        original.record_fill(ReservationId(2), qty(3), px(1))?,
        restored.record_fill(ReservationId(2), qty(3), px(1))?
    );
    let intent = request(1, Rate(40_000_000))?.intent_hash;
    assert_eq!(
        original.reconcile_released_fill(ReservationId(1), intent, qty(30), money(30))?,
        restored.reconcile_released_fill(ReservationId(1), intent, qty(30), money(30))?
    );
    for owner in [&mut original, &mut restored] {
        assert!(
            owner
                .reserve_stage(EntryStage::Scout, &request(8, Rate(40_000_000))?, leg(8, 1))
                .is_err()
        );
        owner.reserve_stage(
            EntryStage::Conviction,
            &request(3, Rate(25_000_000))?,
            leg(3, 10),
        )?;
    }
    assert_eq!(
        original.reconcile_funding_cost(Digest32([90; 32]), Money(0))?,
        restored.reconcile_funding_cost(Digest32([90; 32]), Money(0))?
    );
    assert_eq!(
        original.release(ReservationId(2), ReleaseReason::Cancelled)?,
        restored.release(ReservationId(2), ReleaseReason::Cancelled)?
    );
    assert_eq!(original, restored);
    assert_eq!(
        restored
            .released_reservation(ReservationId(1))
            .ok_or("original release")?
            .reservation
            .filled_qty,
        qty(20)
    );
    let second_restore =
        CampaignBudget::restore_snapshot_checked(restored.capture_snapshot(), LIMITS)?;
    assert_eq!(second_restore, original);
    Ok(())
}

#[test]
fn pyramid_roundtrip_keeps_forgone_stages_continuations_and_late_add_count() -> Fallible<()> {
    let mut original = CampaignBudget::open(
        CAMPAIGN,
        money(100),
        &[EntryStage::Scout, EntryStage::Confirmation],
        ReservationPolicy::INITIAL,
    )?;
    original.reserve_stage(
        EntryStage::Scout,
        &request(1, Rate(40_000_000))?,
        leg(1, 40),
    )?;
    fill_budget(&mut original, 1, 40)?;
    original.release(ReservationId(1), ReleaseReason::Completed)?;
    original.reserve_pyramid(&request(10, Rate(E8))?, &winner(1), add(10, 10))?;
    fill_budget(&mut original, 10, 4)?;
    original.release(ReservationId(10), ReleaseReason::Expired)?;
    let mut restored =
        CampaignBudget::restore_snapshot_checked(original.capture_snapshot(), LIMITS)?;
    assert_eq!(
        original.evaluate_pyramid_eligibility(&winner(1)),
        restored.evaluate_pyramid_eligibility(&winner(1))
    );
    assert!(!restored.evaluate_pyramid_eligibility(&winner(1)).is_empty());
    let intent = request(10, Rate(E8))?.intent_hash;
    assert_eq!(
        original.reconcile_released_fill(ReservationId(10), intent, qty(8), money(8))?,
        restored.reconcile_released_fill(ReservationId(10), intent, qty(8), money(8))?
    );
    assert_eq!(restored.adds_filled(), 1);
    assert_eq!(
        original.reserve_pyramid(&request(11, Rate(E8))?, &winner(2), add(11, 8))?,
        restored.reserve_pyramid(&request(11, Rate(E8))?, &winner(2), add(11, 8))?
    );
    assert_eq!(original, restored);
    assert_eq!(
        CampaignBudget::restore_snapshot_checked(restored.capture_snapshot(), LIMITS)?,
        original
    );
    Ok(())
}

#[test]
fn unfilled_pyramid_release_cannot_drop_its_consumed_continuation() -> Fallible<()> {
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        money(100),
        &[EntryStage::Scout],
        ReservationPolicy::INITIAL,
    )?;
    budget.reserve_stage(
        EntryStage::Scout,
        &request(1, Rate(40_000_000))?,
        leg(1, 40),
    )?;
    fill_budget(&mut budget, 1, 40)?;
    budget.release(ReservationId(1), ReleaseReason::Completed)?;
    budget.reserve_pyramid(&request(10, Rate(E8))?, &winner(1), add(10, 10))?;
    budget.release(ReservationId(10), ReleaseReason::Expired)?;
    let valid = budget.capture_snapshot();
    assert!(
        budget
            .evaluate_pyramid_eligibility(&winner(1))
            .contains(&PyramidBlock::ContinuationUsed)
    );
    let mut forged = valid.clone();
    forged.continuations.clear();
    assert!(CampaignBudget::restore_snapshot_checked(forged, LIMITS).is_err());
    let restored = CampaignBudget::restore_snapshot_checked(valid, LIMITS)?;
    assert_eq!(
        restored.evaluate_pyramid_eligibility(&winner(1)),
        budget.evaluate_pyramid_eligibility(&winner(1))
    );

    let source = budget
        .read_released_source(ReservationId(10))
        .ok_or("unfilled PYRAMID source")?;
    let mut orphan = CampaignBudget::restore_unfilled_release(
        CAMPAIGN,
        money(100),
        ReservationPolicy::INITIAL,
        source,
    )?;
    let mut restored_orphan =
        CampaignBudget::restore_snapshot_checked(orphan.capture_snapshot(), LIMITS)?;
    assert_eq!(restored_orphan, orphan);
    let intent = request(10, Rate(E8))?.intent_hash;
    assert_eq!(
        orphan.reconcile_released_fill(ReservationId(10), intent, qty(2), money(2))?,
        restored_orphan.reconcile_released_fill(ReservationId(10), intent, qty(2), money(2))?
    );
    assert_eq!(
        CampaignBudget::restore_snapshot_checked(restored_orphan.capture_snapshot(), LIMITS)?,
        orphan
    );
    assert!(
        restored_orphan
            .reserve_pyramid(&request(11, Rate(E8))?, &winner(2), add(11, 1))
            .is_err()
    );
    Ok(())
}

#[test]
fn closed_orphan_budget_roundtrip_preserves_original_grant_without_current_stage_share()
-> Fallible<()> {
    let mut original = CampaignBudget::open(
        CAMPAIGN,
        money(100),
        &[EntryStage::Scout],
        ReservationPolicy::INITIAL,
    )?;
    original.reserve_stage(
        EntryStage::Scout,
        &request(1, Rate(40_000_000))?,
        leg(1, 40),
    )?;
    original.release(ReservationId(1), ReleaseReason::Killed)?;
    let source = original
        .read_released_source(ReservationId(1))
        .ok_or("original unfilled release")?;
    let mut orphan = CampaignBudget::restore_unfilled_release(
        CAMPAIGN,
        money(100),
        ReservationPolicy {
            stage_split: crypto_campaign::policy::StageSplit {
                scout: Rate(0),
                confirmation: Rate(E8),
                conviction: Rate(0),
            },
            ..ReservationPolicy::INITIAL
        },
        source,
    )?;
    let mut restored = CampaignBudget::restore_snapshot_checked(orphan.capture_snapshot(), LIMITS)?;
    assert_eq!(restored, orphan);
    for owner in [&mut orphan, &mut restored] {
        assert!(
            owner
                .reserve_stage(EntryStage::Confirmation, &request(2, Rate(E8))?, leg(2, 10))
                .is_err()
        );
    }
    assert_eq!(
        orphan.reconcile_released_fill(ReservationId(1), source.intent_hash, qty(10), money(10))?,
        restored.reconcile_released_fill(
            ReservationId(1),
            source.intent_hash,
            qty(10),
            money(10)
        )?
    );
    assert_eq!(restored, orphan);
    assert_eq!(restored.outstanding_risk()?, Money(0));
    assert_eq!(
        CampaignBudget::restore_snapshot_checked(restored.capture_snapshot(), LIMITS)?,
        orphan
    );
    Ok(())
}

#[test]
fn malformed_budget_cannot_reopen_grants_or_drop_risk_and_paid_costs() -> Fallible<()> {
    let valid = partial_budget()?.capture_snapshot();
    let corruptions: &[fn(&mut CampaignBudgetSnapshot)] = &[
        |state| state.schema.push('x'),
        |state| state.stages[0].1 = StageStatusSnapshot::Open,
        |state| state.open[0].1.filled_qty = Qty(0),
        |state| state.used_reservations[0].1.filled_qty = qty(41),
        |state| state.used_reservations[0].1.released = None,
        |state| state.used_reservations.push(state.used_reservations[0]),
        |state| state.r_filled = Money(0),
        |state| state.cost_spent = Money(0),
        |state| state.adds_filled = 1,
        |state| state.policy.scout = Rate(E8),
        |state| state.continuations.push(Digest32([3; 32])),
    ];
    for corrupt in corruptions {
        let mut candidate = valid.clone();
        corrupt(&mut candidate);
        assert!(CampaignBudget::restore_snapshot_checked(candidate, LIMITS).is_err());
    }
    assert!(
        CampaignBudget::restore_snapshot_checked(valid, SnapshotLimits { max_entries: 1 }).is_err()
    );
    Ok(())
}

#[test]
fn debt_and_spent_roundtrip_preserve_global_gate_and_first_uncovered_time() -> Fallible<()> {
    let mut original = ProtectionDebtBook::new();
    original.record_entry_fill(CAMPAIGN, qty(5), at(1))?;
    original.record_protection_ack(CAMPAIGN, qty(3), at(2))?;
    let snapshot = original.capture_snapshot();
    canonical_digest("crypto.v3.CampaignSnapshotTest.v1", &snapshot)?;
    let mut restored = ProtectionDebtBook::restore_snapshot_checked(snapshot.clone(), LIMITS)?;
    assert_eq!(original, restored);
    assert!(restored.evaluate_risk_increase()?.is_err());
    assert_eq!(restored.debt(CAMPAIGN)?.ok_or("uncovered")?.since, at(1));
    for debt in [&mut original, &mut restored] {
        debt.record_reduce_fill(CAMPAIGN, qty(1), at(3))?;
        debt.record_protection_fill(CAMPAIGN, qty(1), at(4))?;
        debt.record_protection_ack(CAMPAIGN, qty(3), at(5))?;
    }
    assert_eq!(original, restored);
    assert!(restored.evaluate_risk_increase()?.is_ok());
    let mut bad = snapshot.clone();
    bad.campaigns[0].1.debt_since = None;
    assert!(ProtectionDebtBook::restore_snapshot_checked(bad, LIMITS).is_err());
    let mut bad = snapshot;
    bad.campaigns[0].1.covered = qty(6);
    assert!(ProtectionDebtBook::restore_snapshot_checked(bad, LIMITS).is_err());

    let mut spent = SpentIntents::new();
    spent.record_spent(Digest32([2; 32]));
    spent.record_spent(Digest32([1; 32]));
    let snapshot = spent.capture_snapshot();
    let mut restored = SpentIntents::restore_snapshot_checked(snapshot.clone(), LIMITS)?;
    assert!(restored.contains(&Digest32([1; 32])));
    spent.record_spent(Digest32([3; 32]));
    restored.record_spent(Digest32([3; 32]));
    assert_eq!(spent, restored);
    let mut bad = snapshot;
    bad.spent.push(bad.spent[0]);
    assert!(SpentIntents::restore_snapshot_checked(bad, LIMITS).is_err());
    assert!(
        SpentIntents::restore_snapshot_checked(
            spent.capture_snapshot(),
            SnapshotLimits { max_entries: 1 }
        )
        .is_err()
    );
    Ok(())
}

#[test]
fn snapshot_deserializer_refuses_unknown_fields_without_minting_approval() {
    use serde::Deserialize;
    let input = serde::de::value::MapDeserializer::<_, serde::de::value::Error>::new(
        [("unknown", 1_i64)].into_iter(),
    );
    assert!(SpentIntentsSnapshot::deserialize(input).is_err());
}
