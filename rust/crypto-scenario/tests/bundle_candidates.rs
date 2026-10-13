//! Real compiled multi-recipe declarations through the production candidate evaluator/intent.
mod trigger_fixture;
use crypto_domain::bar::{BarRef, BarRefFields};
use crypto_domain::ids::{RecipeId, RecipeVersion, canonical_digest};
use crypto_domain::level::{Grade, LevelEvent, LevelEventKind, LsmRow};
use crypto_domain::scenario::{CardVariant, EntryStage, ScenarioLifecycle};
use crypto_domain::strategy::{AvailablePrimitives, PackageKey, PackageRef};
use crypto_domain::time::Tf;
use crypto_scenario::bundle::candidates::{CandidateRequest, evaluate_candidates};
use crypto_scenario::bundle::expression::{Expression, Fact};
use crypto_scenario::bundle::program::{AtomReading, FactIssue, Truth};
use crypto_scenario::bundle::source::BundleDeclaration;
use crypto_scenario::bundle::{CompiledBundle, compile_bundle};
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::intent::{IntentRequest, StageDecision, build_entry_intent};
use crypto_scenario::recipe::package::BuildZoneUse;
use crypto_scenario::recipe::{CampaignCommonBounds, PACKAGE_TAG, RecipeCatalog, compile_package};
use crypto_scenario::trigger::{Consumption, EntryRules, StageInputs, TriggerLedger};
use trigger_fixture::*;

fn body(first: Fact, narrow: bool) -> Fallible<CompiledBundle> {
    let original = compile_package(include_str!(
        "../../../strategies/packages/A/1.0.0/strategy.toml"
    ))?
    .package;
    let table: toml::Table =
        include_str!("../../../strategies/packages/REFERENCE_A/0.7.0/bundle.toml").parse()?;
    let mut declaration: BundleDeclaration = serde_json::from_value(serde_json::to_value(table)?)?;
    let entries = declaration.entry.stages.clone();
    let management = declaration.management.bindings[0].clone();
    declaration.recipes.clear();
    declaration.entry.stages.clear();
    declaration.management.bindings.clear();
    let mut catalog = RecipeCatalog::default();
    // This declaration order deliberately differs from sorted recipe ids.
    for (index, id) in ["Z_FIRST", "B_NEXT", "A_LAST"].into_iter().enumerate() {
        let mut recipe = original.clone();
        recipe.id = id.into();
        for zone in &mut recipe.management.build_zones {
            if zone.serves == BuildZoneUse::Conviction {
                zone.width_a.e8 = if narrow && index == 0 {
                    25_000_000
                } else {
                    40_000_000
                };
            }
        }
        catalog.insert(compile_package(&toml::to_string(&recipe)?)?)?;
        declaration.recipes.push(PackageRef {
            key: PackageKey {
                id: id.into(),
                version: recipe.version.clone(),
            },
            content_hash: canonical_digest(PACKAGE_TAG, &recipe)?,
        });
        for mut entry in entries.clone() {
            entry.recipe_id = id.into();
            entry.when = Expression::Fact(if index == 0 {
                first.clone()
            } else {
                Fact::Always(true)
            });
            declaration.entry.stages.push(entry);
        }
        let mut binding = management.clone();
        binding.recipe_id = id.into();
        binding.build_when = Expression::Fact(Fact::Always(true));
        binding.pyramid_when = Expression::Fact(Fact::Always(false));
        binding.promote_when = Expression::Fact(Fact::Always(false));
        binding.replan_when = Expression::Fact(Fact::Always(false));
        declaration.management.bindings.push(binding);
    }
    Ok(compile_bundle(
        &toml::to_string(&declaration)?,
        &catalog,
        &AvailablePrimitives::v3_initial("crypto-runtime.kernel.v15"),
        &CampaignCommonBounds::INITIAL,
        &ScenarioPolicy::v3_initial(),
    )?)
}

fn versions(body: &CompiledBundle) -> Vec<RecipeVersion> {
    body.ir()
        .recipes
        .values()
        .map(|recipe| RecipeVersion {
            recipe_id: RecipeId(recipe.package.id.clone()),
            version: recipe.package.version.clone(),
        })
        .collect()
}

fn history() -> Fallible<Vec<LevelEvent>> {
    let mut fields = level_event(LevelEventKind::LevelHeld, 0)?.into_fields();
    fields.kind = LevelEventKind::Touch;
    fields.lsm_row = LsmRow::L02;
    fields.held_shape = None;
    fields.bar_ref = BarRef::try_from(BarRefFields {
        symbol: fields.bar_ref.symbol,
        tf: Tf::M1,
        open_time: at(60),
        close_time: at(61),
    })?;
    fields.available_at = at(61);
    let mut approach = fields;
    approach.kind = LevelEventKind::LevelApproach;
    Ok(vec![
        LevelEvent::try_from(approach)?,
        LevelEvent::try_from(fields)?,
    ])
}

fn facts(fact: &Fact, at: crypto_domain::num::Ts) -> AtomReading {
    match fact {
        Fact::Always(value) => AtomReading::known(*value, at),
        _ => AtomReading::unknown(FactIssue::Missing),
    }
}

#[test]
fn false_and_unknown_first_programs_allow_the_next_declared_recipe_without_consumption()
-> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let m5 = series(
        Tf::M5,
        60,
        &[
            ("101.5", "101.6", "101.2", "101.4"),
            ("101.4", "102.0", "100.5", "101.8"),
        ],
    )?;
    let m1 = flat(Tf::M1, 65, 5, "101.8")?;
    let m15 = flat(Tf::M15, 45, 1, "101.5")?;
    let events = history()?;
    let input = StageInputs {
        level_events: &events,
        ..inputs(at(70), feed(ready(&m1), ready(&m5), ready(&m15)))
    };
    let ledger = TriggerLedger::default();
    for (first, expected) in [
        (Fact::Always(false), Truth::False),
        (Fact::Grade(Grade::Major), Truth::Unknown),
        (Fact::Always(true), Truth::True),
    ] {
        let body = body(first, false)?;
        let versions = versions(&body);
        let readings = evaluate_candidates(
            body.ir(),
            &CandidateRequest {
                context: &ctx,
                recipes: &versions,
                stage: EntryStage::Scout,
                card_created_at: at(0),
                t1_near: p("110"),
                inputs: &input,
                ledger: &ledger,
                rules: &policy(),
            },
            |fact| facts(fact, at(70)),
        )?;
        assert_eq!(readings[0].recipe.0, "Z_FIRST");
        assert_eq!(
            readings[0]
                .evaluation
                .as_ref()
                .ok_or("first")?
                .program
                .truth,
            expected
        );
        // Every declared recipe of the stage is assessed (the kernel writes the later eligible
        // ones as PACKAGE_RECIPE_RANKED_OUT); the winner is the first eligible one. This
        // expectation predates v61 (known red since v57: the evaluator stopped short-circuiting).
        assert_eq!(readings.len(), 3);
        let winner = readings
            .iter()
            .find(|reading| reading.evaluation.as_ref().is_some_and(|e| e.eligible))
            .ok_or("winner")?;
        assert_eq!(
            winner.recipe.0,
            if expected == Truth::True {
                "Z_FIRST"
            } else {
                "B_NEXT"
            }
        );
        let owner = crypto_scenario::bundle::binding::bind_entry_recipe(
            body.ir(),
            &versions,
            &winner.recipe,
        )?;
        assert_eq!(owner.recipe_id, winner.recipe);
        let pin = management_pin(versions.clone(), Some(owner.clone()));
        let recipe = crypto_scenario::bundle::binding::read_management_recipe(body.ir(), &pin)?;
        assert_eq!(recipe.package.id, owner.recipe_id.0);
        assert_eq!(recipe.package.version, owner.version);
        assert!(winner.evaluation.as_ref().ok_or("evaluation")?.eligible);
        assert_eq!(ledger, TriggerLedger::default());
    }
    Ok(())
}

fn management_pin(
    recipe_versions: Vec<RecipeVersion>,
    entry_recipe: Option<RecipeVersion>,
) -> crypto_domain::campaign::CampaignPin {
    crypto_domain::campaign::CampaignPin {
        package: None,
        entry_recipe,
        card_id: crypto_domain::ids::CardId(1),
        card_revision: crypto_domain::ids::Revision(0),
        map_revision: crypto_domain::ids::Revision(0),
        recipe_versions,
        policy_version: "v3_initial".into(),
        config_hash: crypto_domain::ids::Digest32([0; 32]),
        release_bundle_id: crypto_domain::ids::Digest32([0; 32]),
    }
}

#[test]
fn recipe_binding_refuses_guessed_missing_ambiguous_and_changed_versions() -> TestResult {
    use crypto_scenario::bundle::binding::{bind_entry_recipe, read_management_recipe};
    let body = body(Fact::Always(false), false)?;
    let allowed = versions(&body);
    let winner = RecipeId("B_NEXT".into());
    let exact = bind_entry_recipe(body.ir(), &allowed, &winner)?;
    assert!(bind_entry_recipe(body.ir(), &allowed, &RecipeId("OTHER".into())).is_err());
    let mut duplicate = allowed.clone();
    duplicate.push(exact.clone());
    assert!(bind_entry_recipe(body.ir(), &duplicate, &winner).is_err());
    let mut changed = exact.clone();
    changed.version = "9.9.9".into();
    let pin = management_pin(allowed.clone(), Some(changed));
    assert!(read_management_recipe(body.ir(), &pin).is_err());
    let mut missing = allowed.clone();
    missing.retain(|v| v.recipe_id != winner);
    assert!(read_management_recipe(body.ir(), &management_pin(missing, Some(exact))).is_err());
    let legacy = management_pin(allowed, None);
    let json = serde_json::to_value(&legacy)?;
    assert!(json.get("entry_recipe").is_none());
    let decoded: crypto_domain::campaign::CampaignPin = serde_json::from_value(json)?;
    assert!(read_management_recipe(body.ir(), &decoded).is_err());
    assert_eq!(decoded, legacy);
    Ok(())
}

#[test]
fn later_build_keeps_original_management_owner_and_pyramid_cannot_switch_recipes() -> TestResult {
    use crypto_domain::campaign::LayerKind;
    use crypto_scenario::bundle::binding::{
        bind_entry_recipe, read_management_recipe, validate_increase_recipe,
    };
    let body = body(Fact::Always(false), false)?;
    let versions = versions(&body);
    let owner = bind_entry_recipe(body.ir(), &versions, &RecipeId("B_NEXT".into()))?;
    let later = bind_entry_recipe(body.ir(), &versions, &RecipeId("Z_FIRST".into()))?;
    let pin = management_pin(versions.clone(), Some(owner.clone()));
    validate_increase_recipe(
        body.ir(),
        &pin,
        &later,
        LayerKind::Build(EntryStage::Conviction),
    )?;
    assert_eq!(
        read_management_recipe(body.ir(), &pin)?.package.id,
        "B_NEXT"
    );
    assert!(validate_increase_recipe(body.ir(), &pin, &later, LayerKind::Pyramid(1)).is_err());
    validate_increase_recipe(body.ir(), &pin, &owner, LayerKind::Pyramid(1))?;
    let legacy = management_pin(versions, None);
    assert!(
        validate_increase_recipe(
            body.ir(),
            &legacy,
            &later,
            LayerKind::Build(EntryStage::Scout)
        )
        .is_err()
    );
    let mut bad = pin.clone();
    bad.entry_recipe.as_mut().ok_or("owner")?.version = "9.9.9".into();
    assert!(
        validate_increase_recipe(body.ir(), &bad, &later, LayerKind::Build(EntryStage::Scout))
            .is_err()
    );
    let mut changed = body.ir().clone();
    changed
        .recipes
        .get_mut("Z_FIRST")
        .ok_or("later")?
        .stages
        .remove(&EntryStage::Conviction);
    assert!(
        validate_increase_recipe(
            &changed,
            &pin,
            &later,
            LayerKind::Build(EntryStage::Conviction)
        )
        .is_err()
    );
    Ok(())
}

#[test]
fn narrow_unqualified_candidate_does_not_hide_a_later_real_conviction_hit() -> TestResult {
    let body = body(Fact::Always(true), true)?;
    let versions = versions(&body);
    let mut ctx = card(CardVariant::SbR)?;
    ctx.lifecycle = ScenarioLifecycle::Triggered;
    ctx.triggered_at = Some(at(360));
    let bars = conviction_stf_bars()?;
    let mut trigger_feed = feed(ready(&[]), ready(&[]), ready(&[]));
    trigger_feed.stf = ready(&bars);
    let events = history()?;
    let input = StageInputs {
        level_events: &events,
        ..inputs(at(480), trigger_feed)
    };
    let ledger = TriggerLedger::default();
    let readings = evaluate_candidates(
        body.ir(),
        &CandidateRequest {
            context: &ctx,
            recipes: &versions,
            stage: EntryStage::Conviction,
            card_created_at: at(0),
            t1_near: p("110"),
            inputs: &input,
            ledger: &ledger,
            rules: &policy(),
        },
        |fact| facts(fact, at(480)),
    )?;
    // Every declared recipe is assessed (A_LAST too; pre-v61 expectation, see above).
    assert_eq!(readings.len(), 3);
    assert_eq!(
        readings[0].reason.as_deref(),
        Some("NOT_QUALIFIED:NoQualifyingEvent")
    );
    let winner = &readings[1];
    assert_eq!(winner.recipe.0, "B_NEXT");
    assert!(winner.evaluation.as_ref().ok_or("winner")?.eligible);
    ctx.recipe_id = winner.recipe.clone();
    let hit = winner.hit.as_ref().ok_or("hit")?;
    let rules = EntryRules {
        card: &winner.policy,
        ..zone_policy()
    };
    let mut ledger = TriggerLedger::default();
    let posted = build_entry_intent(
        &IntentRequest {
            ctx: &ctx,
            hit,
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
    let StageDecision::Post { limit_px, .. } = posted else {
        return Err("intent not posted".into());
    };
    assert_eq!(limit_px, p("101.8"));
    assert!(ledger.is_consumed(&hit.event.consume_key));
    Ok(())
}

#[test]
fn consumed_market_event_cannot_be_reproposed_by_another_recipe_after_post_or_skip() -> TestResult {
    let body = body(Fact::Always(true), false)?;
    let versions = versions(&body);
    let m5 = series(
        Tf::M5,
        60,
        &[
            ("101.5", "101.6", "101.2", "101.4"),
            ("101.4", "102.0", "100.5", "101.8"),
        ],
    )?;
    let m1 = flat(Tf::M1, 65, 5, "101.8")?;
    let m15 = flat(Tf::M15, 45, 1, "101.5")?;
    let events = history()?;
    let input = StageInputs {
        level_events: &events,
        ..inputs(at(70), feed(ready(&m1), ready(&m5), ready(&m15)))
    };
    let mut ctx = card(CardVariant::SbR)?;
    ctx.recipe_id = RecipeId("Z_FIRST".into());
    let first = sb_scout_hit(&ctx)?;
    ctx.recipe_id = RecipeId("B_NEXT".into());
    let second = sb_scout_hit(&ctx)?;
    assert_ne!(first.event.recipe_id, second.event.recipe_id);
    assert_eq!(first.event.consume_key, second.event.consume_key);
    for room in [true, false] {
        let mut ledger = TriggerLedger::default();
        ctx.recipe_id = first.event.recipe_id.clone();
        let request = IntentRequest {
            ctx: &ctx,
            hit: &first,
            decision_at: at(70),
            quote: None,
            room_limit_px: p("110"),
            reference_px: None,
            open_orders: &[],
            btc_support_held: None,
        };
        let result = build_entry_intent(&request, &mut ledger, |_| room, &policy())?;
        assert_eq!(matches!(result, StageDecision::Post { .. }), room);
        if !room {
            assert!(matches!(result, StageDecision::Skipped { .. }));
        }
        assert!(ledger.is_consumed(&second.event.consume_key));
        let before = ledger.clone();
        assert_eq!(
            ledger.record_consumption(&second, at(70)),
            Consumption::AlreadyConsumed
        );
        assert_eq!(ledger, before);
        let restored: TriggerLedger = serde_json::from_slice(&serde_json::to_vec(&ledger)?)?;
        assert_eq!(restored, before);
        assert!(restored.is_consumed(&second.event.consume_key));
        let readings = evaluate_candidates(
            body.ir(),
            &CandidateRequest {
                context: &ctx,
                recipes: &versions,
                stage: EntryStage::Scout,
                card_created_at: at(0),
                t1_near: p("110"),
                inputs: &input,
                ledger: &restored,
                rules: &policy(),
            },
            |fact| facts(fact, at(70)),
        )?;
        assert_eq!(readings.len(), 3);
        assert!(readings.iter().all(|reading| reading.reason.as_deref()
            == Some("TRIGGER_CONSUMED")
            && reading.evaluation.is_none()));
    }
    let old: TriggerLedger = serde_json::from_str("{\"consumed\":[],\"scouts\":[]}")?;
    assert_eq!(old, TriggerLedger::default());
    Ok(())
}

#[test]
fn wrong_pinned_version_or_future_feed_cannot_be_hidden_by_a_later_candidate() -> TestResult {
    let body = body(Fact::Always(true), false)?;
    let mut versions = versions(&body);
    let ctx = card(CardVariant::SbR)?;
    let ledger = TriggerLedger::default();
    let future = flat(Tf::M5, 70, 1, "101.8")?;
    let input = inputs(at(70), feed(ready(&[]), ready(&future), ready(&[])));
    versions[1].version = "9.9.9".into();
    let mut request = CandidateRequest {
        context: &ctx,
        recipes: &versions,
        stage: EntryStage::Scout,
        card_created_at: at(0),
        t1_near: p("110"),
        inputs: &input,
        ledger: &ledger,
        rules: &policy(),
    };
    assert!(evaluate_candidates(body.ir(), &request, |fact| facts(fact, at(70))).is_err());
    let correct = self::versions(&body);
    request.recipes = &correct;
    let readings = evaluate_candidates(body.ir(), &request, |fact| facts(fact, at(70)))?;
    assert_eq!(readings.len(), 3);
    assert!(readings.iter().all(|reading| {
        reading
            .reason
            .as_ref()
            .is_some_and(|reason| reason.starts_with("TRIGGER_ERROR:"))
            && reading.hit.is_none()
            && reading.evaluation.is_none()
    }));
    assert_eq!(ledger, TriggerLedger::default());
    Ok(())
}
