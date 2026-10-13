//! Actual recipe stage declarations, structural bands, common qualification and intent caps.
mod trigger_fixture;
use crypto_domain::ids::{RecipeId, RecipeVersion, canonical_digest};
use crypto_domain::num::Rate;
use crypto_domain::scenario::{CardVariant, EntryStage, ScenarioLifecycle};
use crypto_domain::strategy::AvailablePrimitives;
use crypto_domain::symbol::Side;
use crypto_scenario::bundle::source::BundleDeclaration;
use crypto_scenario::bundle::stages::{
    PackageStageRequest, build_package_stage_plan, tighten_entry_policy,
};
use crypto_scenario::bundle::{CompiledBundle, compile_bundle};
use crypto_scenario::cards::{ScenarioPolicy, StageAnchor};
use crypto_scenario::recipe::package::BuildZoneUse;
use crypto_scenario::recipe::{CampaignCommonBounds, PACKAGE_TAG, RecipeCatalog, compile_package};
use crypto_scenario::room_gate::AnchorGeometry;
use crypto_scenario::trigger::{EntryRules, Qualification, qualify_stage};
use std::collections::BTreeSet;
use trigger_fixture::*;

fn body(width: &str, skipped: &[EntryStage]) -> Fallible<CompiledBundle> {
    let mut recipe = compile_package(include_str!(
        "../../../strategies/packages/A/1.0.0/strategy.toml"
    ))?
    .package;
    recipe.version = "1.0.1".into();
    let width = crypto_scenario::recipe::decimal::DecimalText::parse(width)?;
    recipe
        .stages
        .feeds
        .retain(|feed| !skipped.contains(&feed.stage));
    recipe.stages.skipped = BTreeSet::from_iter(skipped.iter().copied());
    recipe
        .management
        .build_zones
        .iter_mut()
        .filter(|z| z.serves == BuildZoneUse::Conviction)
        .for_each(|zone| zone.width_a = width);
    if skipped.contains(&EntryStage::Conviction) {
        recipe
            .management
            .build_zones
            .retain(|zone| zone.serves != BuildZoneUse::Conviction);
    }
    let used: BTreeSet<_> = recipe
        .stages
        .feeds
        .iter()
        .flat_map(|feed| feed.any_of.iter())
        .chain(recipe.management.hard_invalidations.iter())
        .chain(recipe.management.emergency_invalidations.iter())
        .chain(recipe.management.soft_disqualifiers.iter())
        .chain(recipe.management.add_blockers.iter())
        .chain(recipe.management.continuation_proofs.iter())
        .cloned()
        .collect();
    recipe
        .conditions
        .retain(|condition| used.contains(&condition.id));
    let mut catalog = RecipeCatalog::default();
    catalog.insert(compile_package(&toml::to_string(&recipe)?)?)?;
    let table: toml::Table =
        include_str!("../../../strategies/packages/REFERENCE_A/0.31.0/bundle.toml").parse()?;
    let mut declaration: BundleDeclaration = serde_json::from_value(serde_json::to_value(table)?)?;
    declaration.recipes[0].key.version = recipe.version.clone();
    declaration.recipes[0].content_hash = canonical_digest(PACKAGE_TAG, &recipe)?;
    declaration
        .entry
        .stages
        .retain(|entry| !skipped.contains(&entry.stage));
    Ok(compile_bundle(
        &toml::to_string(&declaration)?,
        &catalog,
        &AvailablePrimitives::v3_initial("crypto-runtime.kernel.v39"),
        &CampaignCommonBounds::INITIAL,
        &ScenarioPolicy::v3_initial(),
    )?)
}

#[test]
fn skipped_stages_and_narrower_structural_zones_define_the_actual_plan_for_both_sides() -> TestResult
{
    let body = body("0.25", &[EntryStage::Scout])?;
    let versions = [RecipeVersion {
        recipe_id: RecipeId("A".into()),
        version: "1.0.1".into(),
    }];
    let common = ScenarioPolicy::v3_initial();
    let anchor = AnchorGeometry {
        lo: p("100"),
        hi: p("101"),
        eps: p("0.5"),
        a: 2.0,
    };
    for (side, t1, lo, hi) in [
        (Side::Long, p("101.75"), p("101"), p("101.5")),
        (Side::Short, p("99.25"), p("99.5"), p("100")),
    ] {
        let request = PackageStageRequest {
            recipes: &versions,
            side,
            anchor: &anchor,
            scout_allowed: true,
            t1_near: t1,
            reference_px: p("101.25"),
            common: &common,
        };
        let plan = build_package_stage_plan(body.ir(), &request)?;
        assert_eq!(
            plan.iter().map(|e| e.stage).collect::<Vec<_>>(),
            [EntryStage::Confirmation, EntryStage::Conviction]
        );
        assert_eq!(
            plan[1].anchor,
            StageAnchor::BuildZone {
                band: crypto_domain::scenario::ZoneBand { lo, hi }
            }
        );
        let touching = PackageStageRequest {
            t1_near: if side == Side::Long { hi } else { lo },
            ..request
        };
        assert_eq!(build_package_stage_plan(body.ir(), &touching)?.len(), 1);
    }
    let wrong = [RecipeVersion {
        version: "1.0.0".into(),
        ..versions[0].clone()
    }];
    assert!(
        build_package_stage_plan(
            body.ir(),
            &PackageStageRequest {
                recipes: &wrong,
                side: Side::Long,
                anchor: &anchor,
                scout_allowed: true,
                t1_near: p("110"),
                reference_px: p("101.25"),
                common: &common
            }
        )
        .is_err()
    );
    Ok(())
}

#[test]
fn conviction_uses_the_same_narrow_bound_in_common_qualification_and_real_intent_pricing()
-> TestResult {
    use crypto_scenario::intent::{
        IntentRequest, StageDecision, build_entry_intent, compute_stage_cap,
    };
    use crypto_scenario::trigger::TriggerLedger;
    let mut ctx = card(CardVariant::SbR)?;
    ctx.lifecycle = ScenarioLifecycle::Triggered;
    ctx.triggered_at = Some(at(360));
    let bars = conviction_stf_bars()?;
    let mut trigger_feed = feed(ready(&[]), ready(&[]), ready(&[]));
    trigger_feed.stf = ready(&bars);
    let input = inputs(at(480), trigger_feed);
    let common_hit = expect_hit(Ok(qualify_stage(
        &ctx,
        EntryStage::Conviction,
        &input,
        &policy(),
    )?))?;
    for (width, qualifies, cap) in [("0.4", true, p("101.8")), ("0.25", false, p("101.5"))] {
        let body = body(width, &[])?;
        let narrowed =
            tighten_entry_policy(&body.ir().recipes["A"], &ScenarioPolicy::v3_initial())?;
        let rules = EntryRules {
            card: &narrowed,
            ..zone_policy()
        };
        assert_eq!(
            narrowed.build_zone_k,
            Rate(if qualifies { 40_000_000 } else { 25_000_000 })
        );
        assert_eq!(
            matches!(
                qualify_stage(&ctx, EntryStage::Conviction, &input, &rules)?,
                Qualification::Qualified(_)
            ),
            qualifies
        );
        assert_eq!(
            compute_stage_cap(&ctx, EntryStage::Conviction, &rules)?,
            cap
        );
        if qualifies {
            let hit = expect_hit(Ok(qualify_stage(
                &ctx,
                EntryStage::Conviction,
                &input,
                &rules,
            )?))?;
            let mut ledger = TriggerLedger::default();
            let decision = build_entry_intent(
                &IntentRequest {
                    ctx: &ctx,
                    hit: &hit,
                    decision_at: at(480),
                    quote: None,
                    room_limit_px: p("110"),
                    reference_px: None,
                    open_orders: &[],
                    btc_support_held: None,
                },
                &mut ledger,
                |_| true,
                &rules,
            )?;
            let StageDecision::Post { intent, limit_px } = decision else {
                return Err("not posted".into());
            };
            assert_eq!(limit_px, cap);
            assert_eq!(intent.body.limit_policy.cap_px, cap);
            assert!(ledger.is_consumed(&common_hit.event.consume_key));
        }
    }
    Ok(())
}

#[test]
fn explicit_skips_leave_no_phantom_stage_when_scout_input_is_unavailable() -> TestResult {
    let body = body("0.5", &[EntryStage::Confirmation, EntryStage::Conviction])?;
    let versions = [RecipeVersion {
        recipe_id: RecipeId("A".into()),
        version: "1.0.1".into(),
    }];
    let common = ScenarioPolicy::v3_initial();
    let anchor = AnchorGeometry {
        lo: p("100"),
        hi: p("101"),
        eps: p("0.5"),
        a: 2.0,
    };
    let request = PackageStageRequest {
        recipes: &versions,
        side: Side::Long,
        anchor: &anchor,
        scout_allowed: true,
        t1_near: p("110"),
        reference_px: p("101.25"),
        common: &common,
    };
    assert_eq!(
        build_package_stage_plan(body.ir(), &request)?
            .iter()
            .map(|e| e.stage)
            .collect::<Vec<_>>(),
        [EntryStage::Scout]
    );
    assert!(
        build_package_stage_plan(
            body.ir(),
            &PackageStageRequest {
                scout_allowed: false,
                ..request
            }
        )?
        .is_empty()
    );
    Ok(())
}

#[test]
fn conflicting_bands_for_one_use_are_rejected_at_compile_and_defensive_read() -> TestResult {
    let mut recipe = compile_package(include_str!(
        "../../../strategies/packages/A/1.0.0/strategy.toml"
    ))?
    .package;
    let mut duplicate = recipe
        .management
        .build_zones
        .iter()
        .find(|z| z.serves == BuildZoneUse::Conviction)
        .ok_or("zone")?
        .clone();
    duplicate.id = "other_conviction_band".into();
    duplicate.width_a = crypto_scenario::recipe::decimal::DecimalText::parse("0.25")?;
    recipe.management.build_zones.push(duplicate.clone());
    assert!(compile_package(&toml::to_string(&recipe)?).is_err());
    let mut retained = body("0.5", &[])?.ir().recipes["A"].clone();
    retained.package.management.build_zones.push(duplicate);
    assert!(tighten_entry_policy(&retained, &ScenarioPolicy::v3_initial()).is_err());
    Ok(())
}

#[test]
fn a_wider_candidate_cannot_hide_a_narrow_recipe_that_has_structural_room() -> TestResult {
    use crypto_domain::strategy::{PackageKey, PackageRef};
    use crypto_scenario::bundle::expression::{Expression, Fact};
    let original = body("0.4", &[])?;
    let mut narrow = original.ir().recipes["A"].package.clone();
    narrow.id = "A_NARROW".into();
    for zone in &mut narrow.management.build_zones {
        if zone.serves == BuildZoneUse::Conviction {
            zone.width_a.e8 = 10_000_000;
        }
    }
    let mut recipes = RecipeCatalog::default();
    recipes.insert(compile_package(&toml::to_string(
        &original.ir().recipes["A"].package,
    )?)?)?;
    recipes.insert(compile_package(&toml::to_string(&narrow)?)?)?;
    let mut declaration = original.ir().declaration.clone();
    declaration.recipes.push(PackageRef {
        key: PackageKey {
            id: narrow.id.clone(),
            version: narrow.version.clone(),
        },
        content_hash: canonical_digest(PACKAGE_TAG, &narrow)?,
    });
    let extra: Vec<_> = declaration
        .entry
        .stages
        .iter()
        .cloned()
        .map(|mut entry| {
            entry.recipe_id = narrow.id.clone();
            entry.when = Expression::Fact(Fact::Always(true));
            entry
        })
        .collect();
    declaration.entry.stages.extend(extra);
    let mut management = declaration.management.bindings[0].clone();
    management.recipe_id = narrow.id.clone();
    management.build_when = Expression::Fact(Fact::Always(true));
    management.pyramid_when = Expression::Fact(Fact::Always(false));
    management.promote_when = Expression::Fact(Fact::Always(false));
    management.replan_when = Expression::Fact(Fact::Always(false));
    declaration.management.bindings.push(management);
    let common = ScenarioPolicy::v3_initial();
    let compiled = compile_bundle(
        &toml::to_string(&declaration)?,
        &recipes,
        &AvailablePrimitives::v3_initial("crypto-runtime.kernel.v39"),
        &CampaignCommonBounds::INITIAL,
        &common,
    )?;
    let versions = [
        RecipeVersion {
            recipe_id: RecipeId("A".into()),
            version: "1.0.1".into(),
        },
        RecipeVersion {
            recipe_id: RecipeId(narrow.id),
            version: narrow.version,
        },
    ];
    let anchor = AnchorGeometry {
        lo: p("100"),
        hi: p("101"),
        eps: p("0.5"),
        a: 2.0,
    };
    let plan = build_package_stage_plan(
        compiled.ir(),
        &PackageStageRequest {
            recipes: &versions,
            side: Side::Long,
            anchor: &anchor,
            scout_allowed: true,
            t1_near: p("101.5"),
            reference_px: p("101.25"),
            common: &common,
        },
    )?;
    assert_eq!(plan.last().ok_or("last")?.stage, EntryStage::Conviction);
    assert_eq!(
        plan.last().ok_or("last")?.anchor,
        StageAnchor::BuildZone {
            band: crypto_domain::scenario::ZoneBand {
                lo: p("101"),
                hi: p("101.2")
            }
        }
    );
    Ok(())
}
