//! Existing native fill producer, delivered after cancel terminal; only synthetic inputs.
use super::*;
use crypto_campaign::reservation::{
    CampaignBudget, LegReservation, ReleaseReason, ReservationPolicy, StageStatus,
};
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields, Multipliers};
use crypto_domain::scenario::EntryStage;

fn native_receipts() -> Fallible<(WorkingOrder, ShadowFill, ShadowFill)> {
    let arms = all_arms();
    let depth = book(&[(10_000, 5), (9_999, 3)], &[(10_001, 4)]);
    let original = posted(Some(&depth), &arms)?;
    let prints = [
        trade(1, 10_000, 4, true, 1),
        trade(2, 10_000, 2, false, 2),
        trade(3, 9_999, 4, true, 3),
    ];
    let partial = evaluate_order_bar(
        &original,
        &BarFacts {
            trades: Some(&prints),
            ..facts(bar(0, [10_002, 10_003, 9_999, 10_000]), &arms)
        },
        &FEES,
    )?;
    let first = partial.booked.ok_or("native queue must fill three")?;
    let final_fill = evaluate_order_bar(
        &partial.order,
        &facts(bar(1, [10_002, 10_003, 9_990, 10_000]), &arms),
        &FEES,
    )?
    .booked
    .ok_or("native trade-through must fill remaining five")?;
    assert_eq!((first.qty, final_fill.qty), (qty(3), qty(5)));
    Ok((original, first, final_fill))
}

fn canceled_before_receipts(original: &WorkingOrder) -> Fallible<WorkingOrder> {
    let arms = all_arms();
    let clear = authority(2, KillMode::Clear)?;
    let depth = book(&[(10_000, 5)], &[(10_001, 4)]);
    // Both receipt source bars opened before the request. The receiver has not received them.
    let cancel = LimitTick {
        cancel: Some(UpstreamCancel::Ttl),
        ..tick(
            Ts(at(1).0 + MINUTE / 2),
            QuoteBasis::Book(&depth),
            &clear,
            &arms,
        )
    };
    let pending = original
        .evaluate_tick(&cancel, never_replan, &FillPolicy::INITIAL)?
        .order;
    let ended = evaluate_order_bar(
        &pending,
        &facts(bar(2, [10_005, 10_010, 10_002, 10_004]), &arms),
        &FEES,
    )?;
    assert_eq!(ended.booked, None);
    assert_eq!(ended.order.state(), OrderState::Canceled);
    Ok(ended.order)
}

fn native_budget(original: &WorkingOrder) -> Fallible<CampaignBudget> {
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        usdt_micros(100_000_000),
        &[
            EntryStage::Scout,
            EntryStage::Confirmation,
            EntryStage::Conviction,
        ],
        ReservationPolicy::INITIAL,
    )?;
    let request = CapitalRequest::try_from(CapitalRequestFields {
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
        limit_px: px(10_000),
        emergency_px: original.emergency_px(),
        intent_hash: original.intent_hash(),
        requested_at: at(0),
    })?;
    budget.reserve_stage(
        EntryStage::Scout,
        &request,
        LegReservation {
            reservation_id: RESERVATION,
            layer_id: LAYER,
            qty: qty(8),
            u_px: px(200),
            leg_cost: Money(0),
        },
    )?;
    Ok(budget)
}

#[test]
fn native_receipts_settle_a_released_grant_once_and_create_exact_protection_debt() -> TestResult {
    let (original, first, last) = native_receipts()?;
    let canceled = canceled_before_receipts(&original)?;
    let mut budget = native_budget(&original)?;
    let release = budget.release(RESERVATION, ReleaseReason::Cancelled)?;
    assert_eq!(
        budget.record_fill(RESERVATION, first.qty, px(200)),
        Err(crypto_campaign::reservation::ReservationError::UnknownReservation(RESERVATION))
    );
    let partial = canceled.record_late_fill(first)?;
    let first_risk = Money::notional(px(200), partial.booked());
    assert_eq!(
        budget.reconcile_released_fill(
            RESERVATION,
            original.intent_hash(),
            partial.booked(),
            first_risk
        )?,
        first_risk
    );
    let mut debt = ProtectionDebtBook::new();
    debt.record_entry_fill(CAMPAIGN, first.qty, at(3))?;
    let owed = debt.clone();
    assert_eq!(
        budget.reconcile_released_fill(
            RESERVATION,
            original.intent_hash(),
            partial.booked(),
            first_risk
        )?,
        Money(0)
    );
    assert_eq!(debt, owed);
    let complete = partial.record_late_fill(last)?;
    let total_risk = Money::notional(px(200), complete.booked());
    assert_eq!(
        budget.reconcile_released_fill(
            RESERVATION,
            original.intent_hash(),
            complete.booked(),
            total_risk
        )?,
        Money::notional(px(200), last.qty)
    );
    debt.record_entry_fill(CAMPAIGN, last.qty, at(4))?;
    assert!(debt.evaluate_risk_increase()?.is_err());
    debt.record_protection_ack(CAMPAIGN, complete.booked(), at(4))?;
    assert!(debt.evaluate_risk_increase()?.is_ok());
    assert_eq!(budget.outstanding_risk()?, Money(0));
    assert_eq!(budget.r_filled(), total_risk);
    assert_eq!(
        budget.stage_status(EntryStage::Scout),
        Some(StageStatus::Closed(ReleaseReason::Cancelled))
    );
    assert_eq!(budget.released_reservation(RESERVATION), Some(&release));
    let book = complete.build_shadow_order(Vec::new())?;
    assert_eq!(book.fills, vec![first, last]);
    assert_eq!(book.fees, first.fee.checked_add(last.fee)?);
    assert_eq!(
        complete
            .record_late_fill(last)?
            .build_shadow_order(Vec::new())?,
        book
    );
    Ok(())
}

#[test]
fn native_partial_receipt_after_cancel_is_idempotent_including_recovery_annotation() -> TestResult {
    let (original, first, _) = native_receipts()?;
    let canceled = canceled_before_receipts(&original)?;
    let adopted = canceled.record_late_fill(first)?;
    assert_eq!(
        (adopted.booked(), adopted.state()),
        (qty(3), OrderState::Canceled)
    );
    assert_eq!(adopted.record_late_fill(first)?, adopted);
    let annotated = ShadowFill::try_from(ShadowFillFields {
        late: true,
        ..first.into_fields()
    })?;
    assert_eq!(adopted.record_late_fill(annotated)?, adopted);
    Ok(())
}

#[test]
fn native_final_receipt_replay_is_noop_after_filled_without_replaying_prior_fills() -> TestResult {
    let (original, first, last) = native_receipts()?;
    let canceled = canceled_before_receipts(&original)?;
    let filled = canceled.record_late_fill(first)?.record_late_fill(last)?;
    assert_eq!(
        (filled.booked(), filled.state()),
        (qty(8), OrderState::Filled)
    );
    assert_eq!(filled.record_late_fill(last)?, filled);
    assert_eq!(filled.record_late_fill(first)?, filled);
    Ok(())
}

#[test]
fn conflicting_native_receipt_content_is_refused_without_overwriting_the_original() -> TestResult {
    let (original, first, _) = native_receipts()?;
    let adopted = canceled_before_receipts(&original)?.record_late_fill(first)?;
    let fields = first.into_fields();
    for changed in [
        ShadowFillFields {
            qty: qty(4),
            ..fields
        },
        ShadowFillFields {
            px: px(10_001),
            ..fields
        },
        ShadowFillFields {
            fee: first.fee.checked_add(Money(1))?,
            ..fields
        },
        ShadowFillFields {
            arm: FillArm::TradeThrough,
            ..fields
        },
    ] {
        assert_eq!(
            adopted.record_late_fill(ShadowFill::try_from(changed)?),
            Err(FillError::ConflictingFill {
                filled_at: first.filled_at
            })
        );
    }
    let foreign = ShadowFill::try_from(ShadowFillFields {
        intent_hash: crypto_domain::ids::Digest32([99; 32]),
        ..fields
    })?;
    assert_eq!(
        adopted.record_late_fill(foreign),
        Err(FillError::ForeignFill)
    );
    assert_eq!(
        (adopted.booked(), adopted.state()),
        (qty(3), OrderState::Canceled)
    );
    assert_eq!(adopted.build_shadow_order(Vec::new())?.fills, vec![first]);
    Ok(())
}
