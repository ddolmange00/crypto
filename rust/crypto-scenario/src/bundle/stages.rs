//! Pinned recipe stage availability and structural bands; skipped risk is never redistributed.
use super::compile::BundleIr;
use super::recipe_ir::RecipeIr;
use crate::cards::{
    ScenarioPolicy, StageAnchor, StagePlanEntry, compute_build_zone, is_build_zone_short_of_target,
};
use crate::recipe::RecipeError;
use crate::recipe::package::{BuildZoneBase, BuildZoneUse};
use crate::room_gate::AnchorGeometry;
use crypto_domain::ids::RecipeVersion;
use crypto_domain::num::{Px, Rate};
use crypto_domain::scenario::EntryStage;
use crypto_domain::symbol::Side;
use std::collections::BTreeMap;

#[derive(Debug, Clone, Copy)]
pub struct PackageStageRequest<'a> {
    pub recipes: &'a [RecipeVersion],
    pub side: Side,
    pub anchor: &'a AnchorGeometry,
    pub scout_allowed: bool,
    pub t1_near: Px,
    pub reference_px: Px,
    pub common: &'a ScenarioPolicy,
}

/// The validated recipe's own CONVICTION band applies to qualification and intent pricing alike.
pub fn tighten_entry_policy(
    recipe: &RecipeIr,
    common: &ScenarioPolicy,
) -> Result<ScenarioPolicy, RecipeError> {
    let mut policy = *common;
    if recipe.stages.contains_key(&EntryStage::Conviction) {
        let mut zones = recipe
            .package
            .management
            .build_zones
            .iter()
            .filter(|zone| zone.serves == BuildZoneUse::Conviction);
        let zone = zones
            .next()
            .ok_or_else(|| stage_error("missing conviction zone"))?;
        if zones.next().is_some() || zone.base != BuildZoneBase::EntryZoneBoundary {
            return Err(stage_error("ambiguous conviction zone or invalid base"));
        }
        let width = i64::try_from(zone.width_a.e8)
            .map_err(|_| stage_error("conviction width exceeds numeric contract"))?;
        if width <= 0 {
            return Err(stage_error("conviction width must be positive"));
        }
        policy.build_zone_k = common.build_zone_k.min(Rate(width));
    }
    Ok(policy)
}

/// Union of structurally eligible stages from the card's exact recipe versions. A union band
/// describes the widest eligible candidate; each actual candidate still uses its own bound.
pub fn build_package_stage_plan(
    ir: &BundleIr,
    request: &PackageStageRequest<'_>,
) -> Result<Vec<StagePlanEntry>, RecipeError> {
    let mut plan = BTreeMap::new();
    for version in request.recipes {
        let recipe = ir
            .recipes
            .get(&version.recipe_id.0)
            .filter(|recipe| recipe.package.version == version.version)
            .ok_or_else(|| stage_error("pinned recipe version differs"))?;
        let policy = tighten_entry_policy(recipe, request.common)?;
        for &stage in recipe.stages.keys() {
            if recipe.package.stages.skipped.contains(&stage)
                || !ir
                    .entry
                    .iter()
                    .any(|entry| entry.recipe_id == recipe.package.id && entry.stage == stage)
            {
                return Err(stage_error(
                    "fed stage lacks its exact program or is skipped",
                ));
            }
            let anchor = match stage {
                EntryStage::Scout if !request.scout_allowed => continue,
                EntryStage::Scout | EntryStage::Confirmation => StageAnchor::EntryBand {
                    cap: request.reference_px,
                },
                EntryStage::Conviction => {
                    let band =
                        compute_build_zone(request.side, request.anchor, policy.build_zone_k)
                            .map_err(|error| {
                                RecipeError::rule("bundle.stage_plan", error.to_string())
                            })?;
                    if !is_build_zone_short_of_target(request.side, band, request.t1_near) {
                        continue;
                    }
                    StageAnchor::BuildZone { band }
                }
            };
            plan.entry(stage)
                .and_modify(|stored| {
                    if let (StageAnchor::BuildZone { band: old }, StageAnchor::BuildZone { band }) =
                        (stored, anchor)
                    {
                        old.lo = old.lo.min(band.lo);
                        old.hi = old.hi.max(band.hi);
                    }
                })
                .or_insert(anchor);
        }
    }
    Ok(plan
        .into_iter()
        .map(|(stage, anchor)| StagePlanEntry { stage, anchor })
        .collect())
}

fn stage_error(detail: &str) -> RecipeError {
    RecipeError::rule("bundle.stage_plan", detail)
}
