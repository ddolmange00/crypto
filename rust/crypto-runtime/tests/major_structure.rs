//! Authored CORE5 packages through real trigger and management evaluators.
//! Isolated behavior contracts; no operational activation or economic performance claim.
#[path = "major_structure/management.rs"]
mod management;
#[path = "../../crypto-scenario/tests/trigger_fixture/mod.rs"]
mod trigger_fixture;

use crypto_domain::bar::{Bar, BarRef, BarRefFields};
use crypto_domain::campaign::CampaignPin;
use crypto_domain::ids::{CardId, Digest32, EpisodeId, RecipeId, RecipeVersion, Revision};
use crypto_domain::level::{LevelEvent, LevelEventKind, LsmRow};
use crypto_domain::num::Ts;
use crypto_domain::scenario::{CardVariant, EntryStage};
use crypto_domain::strategy::AvailablePrimitives;
use crypto_domain::symbol::{CORE_SYMBOLS, Side, Symbol};
use crypto_domain::time::Tf;
use crypto_runtime::replay::kernel_run::KERNEL_ENGINE_VERSION;
use crypto_scenario::bundle::candidates::{CandidateRequest, evaluate_candidates};
use crypto_scenario::bundle::facts::FactSnapshot;
use crypto_scenario::bundle::support::validate_program_support;
use crypto_scenario::bundle::{CompiledBundle, compile_bundle, load_frozen_bundle};
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::recipe::{CampaignCommonBounds, RecipeCatalog, compile_package};
use crypto_scenario::trigger::{StageInputs, TriggerBar, TriggerLedger};
use trigger_fixture::{at, p};

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;

fn bundle(id: &str) -> Fallible<CompiledBundle> {
    let mut recipes = RecipeCatalog::default();
    recipes.insert(compile_package(include_str!(
        "../../../strategies/packages/MJR_REJECTION/1.0.2/strategy.toml"
    ))?)?;
    recipes.insert(compile_package(include_str!(
        "../../../strategies/packages/B/1.0.0/strategy.toml"
    ))?)?;
    let source = match id {
        "MAJOR_REJECTION" => {
            include_str!("../../../strategies/packages/MAJOR_REJECTION/1.0.16/bundle.toml")
        }
        "MAJOR_ACCEPTANCE" => {
            include_str!("../../../strategies/packages/MAJOR_ACCEPTANCE/1.0.16/bundle.toml")
        }
        _ => return Err("unknown authored bundle".into()),
    };
    Ok(compile_bundle(
        source,
        &recipes,
        &AvailablePrimitives::v3_initial(KERNEL_ENGINE_VERSION),
        &CampaignCommonBounds::INITIAL,
        &ScenarioPolicy::v3_initial(),
    )?)
}

fn pin(owner: &str) -> CampaignPin {
    let recipe = RecipeVersion {
        recipe_id: RecipeId(owner.into()),
        version: "1.0.0".into(),
    };
    CampaignPin {
        package: None,
        entry_recipe: Some(recipe.clone()),
        card_id: CardId(21),
        card_revision: Revision(1),
        map_revision: Revision(1),
        recipe_versions: vec![recipe],
        policy_version: "v3_initial".into(),
        config_hash: Digest32([0; 32]),
        release_bundle_id: Digest32([0; 32]),
    }
}

fn map_bars(bars: &mut [TriggerBar], symbol: Symbol, side: Side) -> Fallible<()> {
    for item in bars {
        let mut fields = item.bar.clone().into_fields();
        fields.series_id.symbol = symbol;
        if side == Side::Short {
            let reflect = |price| p("201").checked_sub(price);
            let high = reflect(fields.low)?;
            fields.low = reflect(fields.high)?;
            fields.high = high;
            fields.open = reflect(fields.open)?;
            fields.close = reflect(fields.close)?;
        }
        item.bar = Bar::try_from(fields)?;
    }
    Ok(())
}

fn history(symbol: Symbol) -> Fallible<[LevelEvent; 2]> {
    let mut touch = trigger_fixture::level_event(LevelEventKind::LevelHeld, 0)?.into_fields();
    touch.kind = LevelEventKind::Touch;
    touch.lsm_row = LsmRow::L02;
    touch.held_shape = None;
    touch.bar_ref = BarRef::try_from(BarRefFields {
        symbol,
        tf: Tf::M1,
        open_time: at(60),
        close_time: at(61),
    })?;
    touch.available_at = at(61);
    let mut approach = touch;
    approach.kind = LevelEventKind::LevelApproach;
    approach.lsm_row = LsmRow::L01;
    approach.episode_id = EpisodeId(0);
    approach.touch_id = None;
    approach.bar_ref = BarRef::try_from(BarRefFields {
        symbol,
        tf: Tf::M1,
        open_time: at(59),
        close_time: at(60),
    })?;
    approach.available_at = at(60);
    Ok([
        LevelEvent::try_from(approach)?,
        LevelEvent::try_from(touch)?,
    ])
}

fn rejection_bars() -> Fallible<[Vec<TriggerBar>; 3]> {
    use trigger_fixture::{flat, series};
    Ok([
        flat(Tf::M1, 65, 5, "101.8")?,
        series(
            Tf::M5,
            60,
            &[
                ("101.5", "101.6", "101.2", "101.4"),
                ("101.4", "102.0", "100.5", "101.8"),
            ],
        )?,
        flat(Tf::M15, 45, 1, "101.5")?,
    ])
}

#[test]
fn both_packages_are_supported_frozen_bodies_with_unmeasured_economics() -> Fallible<()> {
    for id in ["MAJOR_REJECTION", "MAJOR_ACCEPTANCE"] {
        let compiled = bundle(id)?;
        validate_program_support(compiled.ir()).map_err(std::io::Error::other)?;
        let loaded = load_frozen_bundle(
            compiled.frozen(),
            &AvailablePrimitives::v3_initial(KERNEL_ENGINE_VERSION),
            &CampaignCommonBounds::INITIAL,
            &ScenarioPolicy::v3_initial(),
        )?;
        assert_eq!(compiled.ir(), loaded.ir());
        let scope = &loaded.ir().declaration.scope;
        assert!(CORE_SYMBOLS.iter().all(|s| scope.symbols.contains(s)));
        assert_eq!(
            loaded.ir().declaration.verification.economic_status,
            crypto_scenario::bundle::source::EconomicStatus::Unmeasured
        );
    }
    Ok(())
}

#[test]
fn all_five_symbols_qualify_both_directions_from_real_closed_bar_triggers() -> Fallible<()> {
    for (id, owner, variants, close) in [
        (
            "MAJOR_REJECTION",
            "MJR_REJECTION",
            [CardVariant::SbR, CardVariant::RfR],
            70,
        ),
        (
            "MAJOR_ACCEPTANCE",
            "B",
            [CardVariant::RbR, CardVariant::SxA],
            79,
        ),
    ] {
        let compiled = bundle(id)?;
        for symbol in CORE_SYMBOLS {
            for variant in variants {
                verify_entry(&compiled, owner, symbol, variant, close)?;
            }
        }
    }
    Ok(())
}

fn verify_entry(
    compiled: &CompiledBundle,
    owner: &str,
    symbol: Symbol,
    variant: CardVariant,
    close: i64,
) -> Fallible<()> {
    let mut card = trigger_fixture::card(variant)?;
    card.symbol = symbol;
    card.recipe_id = RecipeId(owner.into());
    let mut bars = if owner == "B" {
        trigger_fixture::rb_feed_bars()?
    } else {
        rejection_bars()?
    };
    for stream in &mut bars {
        map_bars(stream, symbol, card.side())?;
    }
    let level_events = history(symbol)?;
    let inputs = StageInputs {
        level_events: &level_events,
        ..trigger_fixture::inputs(
            at(close),
            trigger_fixture::feed(
                trigger_fixture::ready(&bars[0]),
                trigger_fixture::ready(&bars[1]),
                trigger_fixture::ready(&bars[2]),
            ),
        )
    };
    let recipes = pin(owner).recipe_versions;
    let ledger = TriggerLedger::default();
    let rules = trigger_fixture::policy();
    let request = CandidateRequest {
        context: &card,
        recipes: &recipes,
        stage: EntryStage::Scout,
        card_created_at: at(0),
        t1_near: if card.side() == Side::Long {
            p("110")
        } else {
            p("91")
        },
        inputs: &inputs,
        ledger: &ledger,
        rules: &rules,
    };
    let evaluate = |req: &CandidateRequest<'_>| {
        evaluate_candidates(compiled.ir(), req, |fact| {
            FactSnapshot::default().read(fact, req.inputs.decision_at)
        })
    };
    let result = evaluate(&request)?;
    let selected = result
        .iter()
        .find(|r| r.evaluation.as_ref().is_some_and(|e| e.eligible))
        .ok_or_else(|| format!("{symbol:?}/{variant:?}: {result:?}"))?;
    let hit = selected.hit.as_ref().ok_or("native hit")?;
    assert_eq!(hit.event.bar_ref.symbol, symbol);
    assert!(hit.event.available_at <= at(close));
    // This same price pattern cannot authorize entry before its closed-bar evidence arrives.
    let early = StageInputs {
        decision_at: Ts(hit.event.available_at.0 - 1),
        ..inputs
    };
    let earlier = CandidateRequest {
        inputs: &early,
        ..request
    };
    assert!(
        evaluate(&earlier)?
            .iter()
            .all(|r| r.evaluation.as_ref().is_none_or(|e| !e.eligible))
    );
    // Losing the causal approach/touch history also removes recipe eligibility.
    let missing = StageInputs {
        level_events: &[],
        ..inputs
    };
    let incomplete = CandidateRequest {
        inputs: &missing,
        ..request
    };
    assert!(
        evaluate(&incomplete)?
            .iter()
            .all(|r| r.evaluation.as_ref().is_none_or(|e| !e.eligible))
    );
    Ok(())
}
