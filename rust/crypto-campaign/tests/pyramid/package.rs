//! Package limits use the pyramid target's actual pricing and durable budget fixtures.
use super::*;
use crypto_campaign::pyramid::package::{
    PackagePyramidPlan, PackagePyramidRefusal, evaluate_package_pyramid_event,
};
use crypto_scenario::recipe::decimal::DecimalText;
use crypto_scenario::recipe::package::{BuildZone, BuildZoneBase, BuildZoneUse, RecipePackage};

fn owner(width: &str, max_adds: Option<u32>) -> Fallible<RecipePackage> {
    let mut package = crypto_scenario::recipe::compile_package(include_str!(
        "../../../../strategies/packages/A/1.0.0/strategy.toml"
    ))?
    .package;
    let retest = crypto_scenario::recipe::compile_package(include_str!(
        "../../../../strategies/packages/B/1.0.0/strategy.toml"
    ))?
    .package;
    for proof in retest.conditions.iter().filter(|condition| {
        ["proof_t_accept", "proof_retest_hold", "proof_retest_reject"]
            .contains(&condition.id.as_str())
    }) {
        package
            .management
            .continuation_proofs
            .push(proof.id.clone());
        package.conditions.push(proof.clone());
    }
    package.version = "1.0.1".into();
    package
        .pyramid
        .events
        .insert(PyramidEvent::RetestAfterTAccept);
    package.management.build_zones.push(BuildZone {
        id: "fixture_pyramid_retest".into(),
        serves: BuildZoneUse::PyramidRetest,
        base: BuildZoneBase::FlippedTargetBoundary,
        width_a: DecimalText::parse(width)?,
    });
    for zone in &mut package.management.build_zones {
        if matches!(
            zone.serves,
            BuildZoneUse::PyramidRetest | BuildZoneUse::PyramidPullback
        ) {
            zone.width_a = DecimalText::parse(width)?;
        }
    }
    package.policy_delta.max_pyramid_adds = max_adds;
    crypto_scenario::recipe::validate_package(
        &package,
        &crypto_scenario::recipe::CampaignCommonBounds::INITIAL,
    )?;
    Ok(package)
}

fn package_plan(
    budget: &CampaignBudget,
    owner: &RecipePackage,
    trigger: &PyramidTrigger,
    market: &PyramidMarket<'_>,
    proof: u8,
) -> Fallible<PackagePyramidPlan> {
    Ok(evaluate_package_pyramid_event(
        budget,
        owner,
        &winner_facts(proof),
        trigger,
        market,
        &PyramidPolicy::INITIAL,
    )?)
}

fn package_order(plan: PackagePyramidPlan) -> Fallible<PyramidOrder> {
    match plan {
        PackagePyramidPlan::Common(plan) => Ok(planned(plan)?),
        other => Err(format!("expected common plan, got {other:?}").into()),
    }
}

#[test]
fn owner_width_changes_common_prices_and_sized_layers_for_both_sides_and_events() -> Fallible<()> {
    let budget = built_budget()?;
    let spec = spec()?;
    for side in [Side::Long, Side::Short] {
        let legs = [PositionLeg {
            px: c(10000),
            qty: units(10),
        }];
        let mut market = market(&legs, &spec, c(11200));
        market.side = side;
        market.best_quote = None;
        if side == Side::Short {
            market.e_rt = c(10025);
            market.t_near = c(8800);
        }
        for resume in [false, true] {
            let trigger = if resume {
                PyramidTrigger::PullbackResume {
                    pullback_swing: swing(if side == Side::Long { 10400 } else { 9600 }, hours(8)),
                    internal_swing: swing(if side == Side::Long { 10500 } else { 9500 }, hours(9)),
                    close: c(if side == Side::Long { 10520 } else { 9480 }),
                }
            } else {
                PyramidTrigger::RetestAfterAccept {
                    flipped_zone: if side == Side::Long {
                        FLIPPED
                    } else {
                        ZoneBand {
                            lo: c(9500),
                            hi: c(9600),
                        }
                    },
                }
            };
            let broad = package_order(package_plan(
                &budget,
                &owner("0.10", None)?,
                &trigger,
                &market,
                70,
            )?)?;
            let narrow = package_order(package_plan(
                &budget,
                &owner("0.025", None)?,
                &trigger,
                &market,
                70,
            )?)?;
            assert_eq!(
                broad.price.post_px,
                c(if side == Side::Long { 10520 } else { 9480 })
            );
            assert_eq!(
                narrow.price.post_px,
                c(if side == Side::Long { 10505 } else { 9495 })
            );
            assert_eq!(narrow.price.cap_px, narrow.price.post_px);
            assert!(narrow.size.qty > broad.size.qty);
            assert_eq!(narrow.layer_cap, broad.layer_cap);
            assert!(narrow.size.layer_risk <= narrow.layer_cap);
            assert!(narrow.size.campaign_loss_after <= budget.r0_plan());
            assert_eq!(narrow.expires_at, broad.expires_at);
        }
    }
    Ok(())
}

#[test]
fn owner_one_add_counts_partial_fills_once_and_common_pending_and_kill_gates_remain() -> Fallible<()>
{
    let mut budget = built_budget()?;
    let spec = spec()?;
    let legs = [PositionLeg {
        px: c(10000),
        qty: units(10),
    }];
    let market = market(&legs, &spec, c(11200));
    let trigger = PyramidTrigger::RetestAfterAccept {
        flipped_zone: FLIPPED,
    };
    let owner = owner("0.025", Some(1))?;
    let first = package_order(package_plan(&budget, &owner, &trigger, &market, 71)?)?;
    budget.reserve_pyramid(
        &request(20, Rate(50_000_000), first.price.post_px, market.e_rt)?,
        &first.facts,
        first.into_leg(ReservationId(20), LayerId(20)),
    )?;
    assert_eq!(budget.adds_filled(), 0);
    assert!(
        matches!(package_plan(&budget, &owner, &trigger, &market, 72)?,
        PackagePyramidPlan::Common(PyramidPlan::Blocked(blocks)) if blocks.contains(&PyramidBlock::PyramidOutstanding))
    );
    for _ in 0..2 {
        budget.record_fill(ReservationId(20), spec.step, first.size.u_px)?;
        assert_eq!(budget.adds_filled(), 1);
    }
    budget.release(ReservationId(20), ReleaseReason::Cancelled)?;
    assert_eq!(
        package_plan(&budget, &owner, &trigger, &market, 72)?,
        PackagePyramidPlan::Refused(PackagePyramidRefusal::MaxAdds {
            maximum: 1,
            filled: 1
        })
    );
    assert!(matches!(
        package_plan(
            &budget,
            &self::owner("0.025", Some(2))?,
            &trigger,
            &market,
            72
        )?,
        PackagePyramidPlan::Common(PyramidPlan::Planned(_))
    ));
    let killed = PyramidFacts {
        authority: KillMode::Entries,
        ..winner_facts(73)
    };
    assert!(
        matches!(evaluate_package_pyramid_event(&built_budget()?, &owner, &killed, &trigger, &market, &PyramidPolicy::INITIAL)?,
        PackagePyramidPlan::Common(PyramidPlan::Blocked(blocks)) if blocks.contains(&PyramidBlock::Kill))
    );
    assert_eq!(budget.r_filled(), usdt(75));
    assert_eq!(budget.r0_plan(), usdt(100));
    Ok(())
}

#[test]
fn package_cannot_loosen_common_prices_or_mask_invalid_zone_identity() -> Fallible<()> {
    let budget = built_budget()?;
    let spec = spec()?;
    let legs = [PositionLeg {
        px: c(10000),
        qty: units(10),
    }];
    let market = market(&legs, &spec, c(11200));
    let trigger = PyramidTrigger::RetestAfterAccept {
        flipped_zone: FLIPPED,
    };
    let broad = owner("0.10", None)?;
    let common = PyramidPolicy {
        retest_offset_k: Rate(1_000_000),
        ..PyramidPolicy::INITIAL
    };
    let order = package_order(evaluate_package_pyramid_event(
        &budget,
        &broad,
        &winner_facts(75),
        &trigger,
        &market,
        &common,
    )?)?;
    assert_eq!(order.price.post_px, c(10502));
    let mut malformed = broad.clone();
    let duplicate = malformed
        .management
        .build_zones
        .iter()
        .find(|z| z.serves == BuildZoneUse::PyramidRetest)
        .ok_or("retest zone")?
        .clone();
    malformed.management.build_zones.push(duplicate);
    assert!(package_plan(&budget, &malformed, &trigger, &market, 75).is_err());
    let mut wrong_base = broad.clone();
    wrong_base
        .management
        .build_zones
        .iter_mut()
        .filter(|zone| zone.serves == BuildZoneUse::PyramidRetest)
        .for_each(|zone| zone.base = BuildZoneBase::PullbackSwing);
    assert!(package_plan(&budget, &wrong_base, &trigger, &market, 75).is_err());
    for width in [0, -1, i128::MAX] {
        let mut malformed = broad.clone();
        malformed
            .management
            .build_zones
            .iter_mut()
            .filter(|z| z.serves == BuildZoneUse::PyramidRetest)
            .for_each(|z| z.width_a.e8 = width);
        assert!(package_plan(&budget, &malformed, &trigger, &market, 75).is_err());
    }
    let mut disabled = broad.clone();
    disabled.policy_delta.pyramid_allowed = Some(true);
    assert!(package_plan(&budget, &disabled, &trigger, &market, 75).is_err());
    disabled.policy_delta.pyramid_allowed = Some(false);
    assert_eq!(
        package_plan(&budget, &disabled, &trigger, &market, 75)?,
        PackagePyramidPlan::Refused(PackagePyramidRefusal::Disabled)
    );
    let mut zero = owner("0.025", None)?;
    zero.policy_delta.max_pyramid_adds = Some(0);
    assert_eq!(
        package_plan(&budget, &zero, &trigger, &market, 75)?,
        PackagePyramidPlan::Refused(PackagePyramidRefusal::MaxAdds {
            maximum: 0,
            filled: 0
        })
    );
    let mut undeclared = broad;
    undeclared.pyramid.events.clear();
    assert_eq!(
        package_plan(&budget, &undeclared, &trigger, &market, 75)?,
        PackagePyramidPlan::Refused(PackagePyramidRefusal::UndeclaredEvent)
    );
    Ok(())
}
