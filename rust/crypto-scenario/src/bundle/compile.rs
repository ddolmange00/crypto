//! TOML declaration + content-pinned recipes -> canonical, resolved full-bundle IR. Pure compiler.
use super::expression::{
    ConditionRef, EvidencePhase, Program, compile_expression_for_phase as compile_expression,
};
use super::recipe_ir::{RecipeIr, ResolvedCondition, build_recipe_ir, load_referenced_recipe};
use super::source::BundleDeclaration;
use super::validate::{validate_declaration, validate_recipe_coverage};
use crate::cards::policy::ScenarioPolicy;
use crate::recipe::compile::{MANIFEST_SCHEMA, freeze_value as freeze};
use crate::recipe::package::Lifecycle;
use crate::recipe::{
    CampaignCommonBounds, CompiledPackage, PACKAGE_TAG, PackageManifest, RecipeCatalog,
    RecipeError, compute_source_hash,
};
use crypto_domain::config::validate_config_tree;
use crypto_domain::ids::{Digest32, RecipeId, canonical_digest};
use crypto_domain::strategy::{AvailablePrimitives, BUNDLE_IR_SCHEMA, PackageKey};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

pub const BUNDLE_CONTENT_TAG: &str = "crypto.v3.StrategyBundle.v1";
pub const BUNDLE_IR_TAG: &str = "crypto.v3.StrategyBundleIr.v1";
pub const BUNDLE_MANIFEST_SCHEMA: &str = "crypto.v3.strategy_bundle_manifest.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ScenarioPrograms {
    pub create: Program,
    pub invalidate: Program,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EntryProgram {
    pub recipe_id: String,
    pub stage: crypto_domain::scenario::EntryStage,
    pub when: Program,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ManagementPrograms {
    pub build: Program,
    pub pyramid: Program,
    pub promote: Program,
    pub replan: Program,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BundleIr {
    pub schema: String,
    pub engine_version: String,
    pub common_policy_hash: Digest32,
    pub declaration: BundleDeclaration,
    pub recipes: BTreeMap<String, RecipeIr>,
    pub conditions: Vec<ResolvedCondition>,
    pub regime: Program,
    pub scenario: ScenarioPrograms,
    pub entry: Vec<EntryProgram>,
    pub management: BTreeMap<String, ManagementPrograms>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BundleManifest {
    pub schema: String,
    pub key: PackageKey,
    pub lifecycle: Lifecycle,
    pub content_hash: Digest32,
    pub ir_hash: Digest32,
    /// File integrity only. Frozen-only reconstruction has no claim about TOML source bytes.
    pub source_hash: Option<Digest32>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CompiledBundle {
    pub(super) ir: BundleIr,
    pub(super) frozen: Vec<u8>,
    pub(super) manifest: BundleManifest,
}

impl CompiledBundle {
    pub fn ir(&self) -> &BundleIr {
        &self.ir
    }
    pub fn frozen(&self) -> &[u8] {
        &self.frozen
    }
    pub fn manifest(&self) -> &BundleManifest {
        &self.manifest
    }
    pub fn manifest_bytes(&self) -> Result<Vec<u8>, RecipeError> {
        freeze(&self.manifest)
    }
}

pub fn compile_bundle(
    text: &str,
    catalog: &RecipeCatalog,
    available: &AvailablePrimitives,
    bounds: &CampaignCommonBounds,
    common: &ScenarioPolicy,
) -> Result<CompiledBundle, RecipeError> {
    let table: toml::Table =
        text.parse()
            .map_err(|error: toml::de::Error| RecipeError::TomlSyntax {
                detail: error.to_string(),
            })?;
    let tree = serde_json::to_value(&table).map_err(|error| RecipeError::Shape {
        detail: error.to_string(),
    })?;
    validate_config_tree(&tree)?;
    let declaration: BundleDeclaration =
        serde_json::from_value(tree).map_err(|error| RecipeError::Shape {
            detail: error.to_string(),
        })?;
    let mut result = compile_declaration(declaration, catalog, available, bounds, common)?;
    result.manifest.source_hash = Some(compute_source_hash(text.as_bytes()));
    Ok(result)
}

fn compile_declaration(
    source: BundleDeclaration,
    catalog: &RecipeCatalog,
    available: &AvailablePrimitives,
    bounds: &CampaignCommonBounds,
    common: &ScenarioPolicy,
) -> Result<CompiledBundle, RecipeError> {
    validate_declaration(&source, available)?;
    common
        .validate()
        .map_err(|error| RecipeError::rule("bundle.common_policy", error.to_string()))?;
    let mut recipes = BTreeMap::new();
    let mut conditions = Vec::new();
    let mut index = BTreeMap::<ConditionRef, u32>::new();
    let mut ordered: Vec<_> = source.recipes.iter().collect();
    ordered.sort_by_key(|reference| &reference.key);
    for reference in ordered {
        let package = load_referenced_recipe(reference, catalog, bounds)?;
        recipes.insert(
            package.id.clone(),
            build_recipe_ir(reference, package, &mut conditions, &mut index)?,
        );
    }
    validate_recipe_coverage(&source, &recipes, common)?;
    let regime = compile_expression(
        &source.regime.eligible_when,
        &index,
        None,
        EvidencePhase::Regime,
    )?;
    let scenario = ScenarioPrograms {
        create: compile_expression(
            &source.scenario.create_when,
            &index,
            None,
            EvidencePhase::ScenarioCreate,
        )?,
        invalidate: compile_expression(
            &source.scenario.invalidate_when,
            &index,
            None,
            EvidencePhase::ScenarioInvalidate,
        )?,
    };
    let entry = source
        .entry
        .stages
        .iter()
        .map(|binding| {
            Ok(EntryProgram {
                recipe_id: binding.recipe_id.clone(),
                stage: binding.stage,
                when: compile_expression(
                    &binding.when,
                    &index,
                    Some(&binding.recipe_id),
                    EvidencePhase::Entry,
                )?,
            })
        })
        .collect::<Result<_, RecipeError>>()?;
    let management = source
        .management
        .bindings
        .iter()
        .map(|binding| {
            Ok((
                binding.recipe_id.clone(),
                ManagementPrograms {
                    build: compile_expression(
                        &binding.build_when,
                        &index,
                        Some(&binding.recipe_id),
                        EvidencePhase::Management,
                    )?,
                    pyramid: compile_expression(
                        &binding.pyramid_when,
                        &index,
                        Some(&binding.recipe_id),
                        EvidencePhase::Management,
                    )?,
                    promote: compile_expression(
                        &binding.promote_when,
                        &index,
                        Some(&binding.recipe_id),
                        EvidencePhase::Management,
                    )?,
                    replan: compile_expression(
                        &binding.replan_when,
                        &index,
                        Some(&binding.recipe_id),
                        EvidencePhase::Management,
                    )?,
                },
            ))
        })
        .collect::<Result<_, RecipeError>>()?;
    let content_hash = canonical_digest(BUNDLE_CONTENT_TAG, &source)?;
    let key = PackageKey {
        id: source.id.clone(),
        version: source.version.clone(),
    };
    let lifecycle = source.lifecycle;
    let ir = BundleIr {
        schema: BUNDLE_IR_SCHEMA.to_string(),
        engine_version: available.engine_version.clone(),
        common_policy_hash: canonical_digest("crypto.v3.BundleCommonPolicy.v1", &(common, bounds))?,
        declaration: source,
        recipes,
        conditions,
        regime,
        scenario,
        entry,
        management,
    };
    let frozen = freeze(&ir)?;
    let manifest = BundleManifest {
        schema: BUNDLE_MANIFEST_SCHEMA.to_string(),
        key,
        lifecycle,
        content_hash,
        ir_hash: canonical_digest(BUNDLE_IR_TAG, &ir)?,
        source_hash: None,
    };
    Ok(CompiledBundle {
        ir,
        frozen,
        manifest,
    })
}

/// Recompile the embedded declarations and compare every instruction/index/body before accepting.
/// Canonical bytes alone do not prove an IR was compiled correctly.
pub fn load_frozen_bundle(
    frozen: &[u8],
    available: &AvailablePrimitives,
    bounds: &CampaignCommonBounds,
    common: &ScenarioPolicy,
) -> Result<CompiledBundle, RecipeError> {
    let ir: BundleIr =
        serde_json::from_slice(frozen).map_err(|error| RecipeError::NotCanonical {
            detail: error.to_string(),
        })?;
    let mut catalog = RecipeCatalog::default();
    for recipe in ir.recipes.values() {
        let package = recipe.package.clone();
        let manifest = PackageManifest {
            schema: MANIFEST_SCHEMA.to_string(),
            id: RecipeId(package.id.clone()),
            version: package.version.clone(),
            lifecycle: package.lifecycle,
            fingerprint: canonical_digest(PACKAGE_TAG, &package)?,
            source_hash: Digest32([0; 32]),
        };
        catalog.insert(CompiledPackage {
            frozen: freeze(&package)?,
            package,
            manifest,
        })?;
    }
    let result = compile_declaration(ir.declaration, &catalog, available, bounds, common)?;
    if result.frozen != frozen {
        return Err(RecipeError::NotCanonical {
            detail: "IR differs from recompilation of its complete declarations".to_string(),
        });
    }
    Ok(result)
}
