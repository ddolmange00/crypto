//! Temporal quantities, selective historical protection, ordinary pro-rata and memory compaction.
#[path = "accounting_inventory/funding.rs"]
mod funding;
use crypto_campaign::accounting::{
    CampaignLedger, FillTarget, FundingSettlement, LedgerFill, Liquidity, ReduceCause, ReduceScope,
};
use crypto_domain::campaign::LayerKind;
use crypto_domain::ids::{CampaignId, Digest32, LayerId};
use crypto_domain::num::{CashFlow, E8, Money, Px, Qty, Rate, Ts, settle_cash_flow};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{FillArm, ShadowFill, ShadowFillFields};
use crypto_domain::symbol::Side;
use crypto_scenario::cards::ScenarioPolicy;

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;

fn post(ledger: &mut CampaignLedger, qty: Qty, px: Px, at: Ts, target: FillTarget) -> Fallible<()> {
    let liquidity = if matches!(target, FillTarget::Increase { .. }) {
        Liquidity::Maker
    } else {
        Liquidity::Taker
    };
    let fees = ScenarioPolicy::v3_initial().fees;
    let rate = if liquidity == Liquidity::Maker {
        fees.maker
    } else {
        fees.taker
    };
    let fill = ShadowFill::try_from(ShadowFillFields {
        intent_hash: Digest32([1; 32]),
        qty,
        px,
        fee: settle_cash_flow(Money::notional(px, qty), rate, CashFlow::Pay)?,
        arm: FillArm::TradeThrough,
        filled_at: at,
        late: false,
    })?;
    ledger.record_fill(LedgerFill {
        fill: &fill,
        target,
        liquidity,
        decision_mid: None,
    })?;
    Ok(())
}

fn increase(layer: u64) -> FillTarget {
    FillTarget::Increase {
        layer_id: LayerId(layer),
        kind: LayerKind::Build(EntryStage::Confirmation),
        u_px: Px(E8),
    }
}

fn reduce(scope: ReduceScope) -> FillTarget {
    FillTarget::Reduce {
        scope,
        cause: if matches!(scope, ReduceScope::Through(_)) {
            ReduceCause::ProtectionStop
        } else {
            ReduceCause::Voluntary
        },
    }
}

fn two_layers() -> Fallible<CampaignLedger> {
    let mut ledger =
        CampaignLedger::open(CampaignId(7), Side::Long, ScenarioPolicy::v3_initial().fees);
    post(&mut ledger, Qty(3 * E8), Px(100 * E8), Ts(1), increase(1))?;
    post(&mut ledger, Qty(5 * E8), Px(110 * E8), Ts(3), increase(2))?;
    Ok(ledger)
}

#[test]
fn historical_stop_takes_three_old_units_and_never_five_future_units() -> Fallible<()> {
    let mut ledger = two_layers()?;
    assert_eq!(ledger.inventory_before(Ts(1))?, Qty(0));
    assert_eq!(ledger.inventory_before(Ts(2))?, Qty(3 * E8));
    assert_eq!(ledger.inventory_before(Ts(3))?, Qty(3 * E8));
    assert_eq!(ledger.inventory_before(Ts(4))?, Qty(8 * E8));
    post(
        &mut ledger,
        Qty(3 * E8),
        Px(97 * E8),
        Ts(2),
        reduce(ReduceScope::Through(Ts(2))),
    )?;
    assert_eq!(ledger.open_qty(), Qty(5 * E8));
    assert_eq!(
        ledger.layer(LayerId(1)).ok_or("old layer")?.open_qty,
        Qty(0)
    );
    assert_eq!(
        ledger.layer(LayerId(2)).ok_or("new layer")?.open_qty,
        Qty(5 * E8)
    );
    assert_eq!(ledger.realized()?, Money(-9 * i128::from(E8).pow(2)));
    ledger.validate_at_mark(Px(110 * E8))?;
    Ok(())
}

#[test]
fn voluntary_reduction_consumes_cohorts_pro_rata_and_old_stop_cannot_resell_them() -> Fallible<()> {
    let mut ledger = two_layers()?;
    post(
        &mut ledger,
        Qty(4 * E8),
        Px(105 * E8),
        Ts(4),
        reduce(ReduceScope::Campaign),
    )?;
    assert_eq!(ledger.protection_quantities()[&Ts(1)], Qty(3 * E8 / 2));
    assert_eq!(ledger.protection_quantities()[&Ts(3)], Qty(4 * E8));
    let before = ledger.clone();
    assert!(
        post(
            &mut ledger,
            Qty(3 * E8),
            Px(97 * E8),
            Ts(2),
            reduce(ReduceScope::Through(Ts(2)))
        )
        .is_err()
    );
    assert_eq!(ledger, before);
    post(
        &mut ledger,
        Qty(3 * E8 / 2),
        Px(97 * E8),
        Ts(2),
        reduce(ReduceScope::Through(Ts(2))),
    )?;
    assert_eq!(ledger.open_qty(), Qty(5 * E8 / 2));
    assert_eq!(
        ledger.layer(LayerId(1)).ok_or("old layer")?.open_qty,
        Qty(0)
    );
    ledger.validate_at_mark(Px(110 * E8))?;
    Ok(())
}

#[test]
fn same_layer_partials_keep_the_pooled_basis_contract_and_temporal_quantity() -> Fallible<()> {
    let mut ledger =
        CampaignLedger::open(CampaignId(7), Side::Long, ScenarioPolicy::v3_initial().fees);
    post(&mut ledger, Qty(3 * E8), Px(100 * E8), Ts(1), increase(1))?;
    post(&mut ledger, Qty(5 * E8), Px(120 * E8), Ts(3), increase(1))?;
    let average = ledger.open_average()?;
    post(
        &mut ledger,
        Qty(3 * E8),
        Px(97 * E8),
        Ts(2),
        reduce(ReduceScope::Through(Ts(2))),
    )?;
    assert_eq!(ledger.open_qty(), Qty(5 * E8));
    assert_eq!(ledger.open_average()?, average);
    assert_eq!(
        ledger
            .realized()?
            .checked_add(ledger.unrealized(Px(120 * E8))?)?,
        Money(-9 * i128::from(E8).pow(2))
    );
    ledger.validate_at_mark(Px(120 * E8))?;
    Ok(())
}

#[test]
fn delayed_funding_uses_pre_instant_inventory_even_after_the_position_has_closed() -> Fallible<()> {
    let mut ledger = two_layers()?;
    post(
        &mut ledger,
        Qty(8 * E8),
        Px(105 * E8),
        Ts(4),
        reduce(ReduceScope::Campaign),
    )?;
    assert_eq!(ledger.open_qty(), Qty(0));
    let source = FundingSettlement {
        at: Ts(2),
        mark: Px(100 * E8),
        rate: Some(Rate(10_000)),
    };
    let entry = ledger
        .record_funding(source, ScenarioPolicy::v3_initial().funding_fallback)?
        .ok_or("past exposure")?;
    assert_eq!(entry.notional, Money::notional(Px(100 * E8), Qty(3 * E8)));
    assert_eq!(entry.amount, Money(300_000_000_000_000));
    ledger.validate_at_mark(Px(110 * E8))?;
    Ok(())
}

#[test]
fn folding_the_settled_prefix_preserves_boundary_exposure_and_refuses_expired_evidence()
-> Fallible<()> {
    let mut ledger = two_layers()?;
    post(
        &mut ledger,
        Qty(4 * E8),
        Px(105 * E8),
        Ts(4),
        reduce(ReduceScope::Campaign),
    )?;
    ledger.retain_inventory_from(Ts(3))?;
    assert_eq!(ledger.inventory_before(Ts(3))?, Qty(3 * E8));
    assert_eq!(ledger.inventory_before(Ts(4))?, Qty(8 * E8));
    assert_eq!(ledger.inventory_before(Ts(5))?, Qty(4 * E8));
    assert_eq!(ledger.protection_quantities().len(), 1);
    assert_eq!(ledger.protection_quantities()[&Ts(3)], Qty(4 * E8));
    let before = ledger.clone();
    assert!(post(&mut ledger, Qty(E8), Px(100 * E8), Ts(2), increase(3)).is_err());
    assert_eq!(ledger, before);
    assert!(ledger.inventory_before(Ts(2)).is_err());
    ledger.validate_at_mark(Px(110 * E8))?;
    Ok(())
}

#[test]
fn folding_entry_cohorts_preserves_future_reductions_and_protection_quantities() -> Fallible<()> {
    for unit in [1, E8 + 1] {
        for floor in [4, 5, 6] {
            for scope in [
                ReduceScope::Campaign,
                ReduceScope::Layer(LayerId(1)),
                ReduceScope::Through(Ts(6)),
            ] {
                let mut reference = CampaignLedger::open(
                    CampaignId(7),
                    Side::Long,
                    ScenarioPolicy::v3_initial().fees,
                );
                for at in [1, 2, 3, 5, 6, 7] {
                    post(&mut reference, Qty(unit), Px(100 * E8), Ts(at), increase(1))?;
                }
                let mut folded = reference.clone();
                folded.retain_inventory_from(Ts(floor))?;
                for ledger in [&mut reference, &mut folded] {
                    post(ledger, Qty(3 * unit), Px(110 * E8), Ts(8), reduce(scope))?;
                }
                assert_temporal_equivalence(&reference, &folded, floor)?;
                folded.retain_inventory_from(Ts(7))?;
                for ledger in [&mut reference, &mut folded] {
                    post(
                        ledger,
                        Qty(unit),
                        Px(115 * E8),
                        Ts(9),
                        reduce(ReduceScope::Campaign),
                    )?;
                    post(ledger, Qty(unit), Px(120 * E8), Ts(10), increase(1))?;
                    post(
                        ledger,
                        Qty(unit),
                        Px(125 * E8),
                        Ts(11),
                        reduce(ReduceScope::Campaign),
                    )?;
                }
                assert_temporal_equivalence(&reference, &folded, 7)?;
                assert!(
                    folded.protection_quantities().len() <= 2,
                    "old entry identities stay compacted"
                );
            }
        }
    }
    Ok(())
}

fn assert_temporal_equivalence(
    reference: &CampaignLedger,
    folded: &CampaignLedger,
    floor: i64,
) -> Fallible<()> {
    let eligible = |ledger: &CampaignLedger, through: Ts| {
        ledger
            .protection_quantities()
            .range(..=through)
            .next_back()
            .map_or(Qty(0), |(_, qty)| *qty)
    };
    for through in floor..=12 {
        assert_eq!(
            eligible(folded, Ts(through)),
            eligible(reference, Ts(through)),
            "retention must not change protection exposure through {through}"
        );
        assert_eq!(
            folded.inventory_before(Ts(through))?,
            reference.inventory_before(Ts(through))?
        );
    }
    assert_eq!(folded.open_qty(), reference.open_qty());
    assert_eq!(folded.realized()?, reference.realized()?);
    assert_eq!(folded.fees_paid(), reference.fees_paid());
    reference.validate_at_mark(Px(100 * E8))?;
    folded.validate_at_mark(Px(100 * E8))?;
    Ok(())
}
