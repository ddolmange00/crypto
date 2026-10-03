//! Explicit v1 recipe adapter. Preserves the complete validated package and resolves every axis.
use super::expression::ConditionRef;
use crate::recipe::package::{Condition, RecipePackage};
use crate::recipe::{
    CampaignCommonBounds, PACKAGE_TAG, RecipeCatalog, RecipeError, validate_package,
};
use crypto_domain::ids::canonical_digest;
use crypto_domain::scenario::EntryStage;
use crypto_domain::strategy::{PackageKey, PackageRef};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ResolvedCondition {
    pub recipe_id: String,
    pub condition: Condition,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ManagementAxes {
    pub hard_invalidations: Vec<u32>,
    pub emergency_invalidations: Vec<u32>,
    pub soft_disqualifiers: Vec<u32>,
    pub add_blockers: Vec<u32>,
    pub continuation_proofs: Vec<u32>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecipeIr {
    pub reference: PackageRef,
    pub package: RecipePackage,
    pub stages: BTreeMap<EntryStage, Vec<u32>>,
    pub axes: ManagementAxes,
}

pub(super) fn load_referenced_recipe<'a>(
    reference: &PackageRef,
    catalog: &'a RecipeCatalog,
    bounds: &CampaignCommonBounds,
) -> Result<&'a RecipePackage, RecipeError> {
    let PackageKey { id, version } = &reference.key;
    let compiled = catalog.fetch(id, version).ok_or_else(|| {
        RecipeError::rule("bundle.recipe", format!("missing recipe {id}/{version}"))
    })?;
    let package = &compiled.package;
    validate_package(package, bounds)?;
    if package.id != *id
        || package.version != *version
        || canonical_digest(PACKAGE_TAG, package)? != reference.content_hash
    {
        return Err(RecipeError::rule(
            "bundle.recipe_hash",
            format!("changed recipe {id}/{version}"),
        ));
    }
    Ok(package)
}

pub(super) fn build_recipe_ir(
    reference: &PackageRef,
    package: &RecipePackage,
    table: &mut Vec<ResolvedCondition>,
    index: &mut BTreeMap<ConditionRef, u32>,
) -> Result<RecipeIr, RecipeError> {
    let mut ordered: Vec<_> = package.conditions.iter().collect();
    ordered.sort_by_key(|condition| &condition.id);
    for condition in ordered {
        let ordinal = u32::try_from(table.len())
            .map_err(|_| RecipeError::rule("bundle.conditions", "too many conditions"))?;
        index.insert(
            ConditionRef {
                recipe_id: package.id.clone(),
                condition_id: condition.id.clone(),
            },
            ordinal,
        );
        table.push(ResolvedCondition {
            recipe_id: package.id.clone(),
            condition: condition.clone(),
        });
    }
    let resolve = |ids: &[String]| -> Result<Vec<u32>, RecipeError> {
        ids.iter()
            .map(|id| {
                index
                    .get(&ConditionRef {
                        recipe_id: package.id.clone(),
                        condition_id: id.clone(),
                    })
                    .copied()
                    .ok_or_else(|| {
                        RecipeError::rule("bundle.condition", format!("unresolved {id}"))
                    })
            })
            .collect()
    };
    let stages = package
        .stages
        .feeds
        .iter()
        .map(|feed| Ok((feed.stage, resolve(&feed.any_of)?)))
        .collect::<Result<_, RecipeError>>()?;
    let management = &package.management;
    Ok(RecipeIr {
        reference: reference.clone(),
        package: package.clone(),
        stages,
        axes: ManagementAxes {
            hard_invalidations: resolve(&management.hard_invalidations)?,
            emergency_invalidations: resolve(&management.emergency_invalidations)?,
            soft_disqualifiers: resolve(&management.soft_disqualifiers)?,
            add_blockers: resolve(&management.add_blockers)?,
            continuation_proofs: resolve(&management.continuation_proofs)?,
        },
    })
}
