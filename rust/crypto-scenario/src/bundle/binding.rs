//! Exact recipe ownership carried from a selected entry into the campaign's immutable pin.
use super::compile::BundleIr;
use super::recipe_ir::RecipeIr;
use crate::recipe::RecipeError;
use crypto_domain::campaign::{CampaignPin, LayerKind};
use crypto_domain::ids::{RecipeId, RecipeVersion};

/// Never choose the first member of the allowed set as the selected entry's owner.
pub fn bind_entry_recipe(
    ir: &BundleIr,
    versions: &[RecipeVersion],
    selected: &RecipeId,
) -> Result<RecipeVersion, RecipeError> {
    let error = |detail| RecipeError::rule("bundle.recipe_binding", detail);
    for version in versions {
        ir.recipes
            .get(&version.recipe_id.0)
            .filter(|recipe| recipe.package.version == version.version)
            .ok_or_else(|| error("allowed recipe version differs from the pinned body"))?;
    }
    let mut matches = versions
        .iter()
        .filter(|version| &version.recipe_id == selected);
    let version = matches
        .next()
        .ok_or_else(|| error("selected recipe is not allowed"))?;
    if matches.next().is_some() {
        return Err(error("selected recipe has ambiguous allowed versions"));
    }
    Ok(version.clone())
}

/// The first approved entry owns management until an explicit migration exists. Historical
/// pins without this binding are readable but cannot supply a guessed management recipe.
pub fn read_management_recipe<'a>(
    ir: &'a BundleIr,
    pin: &CampaignPin,
) -> Result<&'a RecipeIr, RecipeError> {
    let owner = pin.entry_recipe.as_ref().ok_or_else(|| {
        RecipeError::rule(
            "bundle.recipe_binding",
            "campaign has no selected entry recipe",
        )
    })?;
    let selected = bind_entry_recipe(ir, &pin.recipe_versions, &owner.recipe_id)?;
    if &selected != owner {
        return Err(RecipeError::rule(
            "bundle.recipe_binding",
            "campaign entry recipe version differs",
        ));
    }
    ir.recipes
        .get(&owner.recipe_id.0)
        .ok_or_else(|| RecipeError::rule("bundle.recipe_binding", "campaign recipe body missing"))
}

/// Binding validation precedes reservation and is repeated at the effect boundary. It grants
/// no risk approval and cannot replace kill, capital, data, dedupe or management eligibility.
pub fn validate_increase_recipe(
    ir: &BundleIr,
    pin: &CampaignPin,
    selected: &RecipeVersion,
    kind: LayerKind,
) -> Result<(), RecipeError> {
    read_management_recipe(ir, pin)?;
    let exact = bind_entry_recipe(ir, &pin.recipe_versions, &selected.recipe_id)?;
    if &exact != selected {
        return Err(RecipeError::rule(
            "bundle.recipe_binding",
            "increase recipe version differs",
        ));
    }
    let valid = match kind {
        LayerKind::Build(stage) => {
            let recipe = &ir.recipes[&selected.recipe_id.0];
            recipe.stages.contains_key(&stage)
                && !recipe.package.stages.skipped.contains(&stage)
                && ir
                    .entry
                    .iter()
                    .any(|entry| entry.recipe_id == selected.recipe_id.0 && entry.stage == stage)
        }
        LayerKind::Pyramid(_) => pin.entry_recipe.as_ref() == Some(selected),
    };
    if !valid {
        return Err(RecipeError::rule(
            "bundle.recipe_binding",
            "increase stage/owner differs",
        ));
    }
    Ok(())
}
