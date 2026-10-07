//! The existing restored PYRAMID fixture needs a complete, immutable owner and thesis.
//! This fixture does not substitute for the separate normal-history first trade acceptance.
use super::kernel_fixture::{CAMPAIGN, Fallible};
use crypto_domain::ids::{RecipeId, RecipeVersion};
use crypto_domain::level::{LsmPhase, LsmState};
use crypto_domain::scenario::{CardKind, CardVariant, ScenarioCard};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_map::lsm::{LevelTrack, LsmProgress};
use crypto_runtime::kernel::{KernelConfig, state::DecisionState};
use std::collections::BTreeMap;

pub fn bind_reference_owner(state: &mut DecisionState, config: &KernelConfig) -> Fallible<()> {
    let pin = config
        .package_registry
        .select_pins(
            Symbol::BTC,
            Tf::H1,
            CardVariant::SbR,
            CardKind::SB,
            &BTreeMap::new(),
        )?
        .pop()
        .ok_or("A pin")?;
    config.package_registry.require_entry_programs(&pin)?;
    state.package_registry = config.package_registry.clone();
    let owner = RecipeVersion {
        recipe_id: RecipeId("A".into()),
        version: "1.0.0".into(),
    };
    let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    c.pin.package = Some(Box::new(pin.clone()));
    c.pin.recipe_versions = vec![owner.clone()];
    c.pin.entry_recipe = Some(owner.clone());
    let mut fields = c.card.clone().into_fields();
    fields.pin.package = Some(Box::new(pin));
    fields.pin.recipe_versions = vec![owner.clone()];
    fields.allowed_recipes = vec![owner.recipe_id];
    c.card = ScenarioCard::try_from(fields)?;
    c.thesis = Some(crypto_scenario::thesis::create_pinned_thesis(
        c.campaign_id,
        &c.card,
        &build_track(c),
    )?);
    Ok(())
}

fn build_track(c: &crypto_runtime::kernel::state::CampaignState) -> LevelTrack {
    LevelTrack {
        state: LsmState {
            track_id: c.card.track_id,
            view_id: c.card.view_id,
            stf: c.stf,
            phase: LsmPhase::Testing,
            a: CardKind::SB.approach_side(),
            episode_id: c.card.episode_id,
            geom: Some(c.geometry),
            break_id: None,
            accept_count: 0,
            dwell: 0,
            retest_count: 0,
            fail_count: 0,
            departure_ok: false,
            pending_expire: false,
            role_uncertain: false,
            role_history: vec![],
            touch_id: c.card.touch_id,
        },
        progress: LsmProgress {
            // This restored fixture represents an already emitted TOUCH at the first fill,
            // with the last closed STF bar establishing the previous price.
            last_stf_close: c.opened_at,
            last_intrabar_close: c.opened_at,
            prev_stf_close: Some(c.geometry.mid),
            emitted: true,
            ..LsmProgress::default()
        },
    }
}
