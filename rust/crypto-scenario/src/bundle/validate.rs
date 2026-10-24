//! Bundle compatibility, coverage and tighten-only checks; missing sections never inherit silently.
use super::expression::{Expression, Fact};
use super::recipe_ir::RecipeIr;
use super::source::{BundleDeclaration, EconomicStatus};
use crate::cards::policy::ScenarioPolicy;
use crate::recipe::RecipeError;
use crate::recipe::package::{Lifecycle, ScenarioTf};
use crypto_domain::strategy::{AvailablePrimitives, BUNDLE_PRIMITIVES, BUNDLE_SCHEMA};
use crypto_domain::time::Tf;
use std::collections::{BTreeMap, BTreeSet};

pub(super) fn validate_declaration(
    source: &BundleDeclaration,
    available: &AvailablePrimitives,
) -> Result<(), RecipeError> {
    if source.schema != BUNDLE_SCHEMA {
        return Err(RecipeError::rule("bundle.schema", &source.schema));
    }
    if source.id.is_empty()
        || !source
            .id
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
    {
        return Err(RecipeError::rule("bundle.id", "id is [A-Za-z0-9_]+"));
    }
    let version: Vec<_> = source.version.split('.').collect();
    if version.len() != 3
        || version
            .iter()
            .any(|part| part.is_empty() || !part.bytes().all(|b| b.is_ascii_digit()))
    {
        return Err(RecipeError::rule(
            "bundle.version",
            "version is MAJOR.MINOR.PATCH",
        ));
    }
    require_text("title", &source.title)?;
    let compatibility = &source.compatibility;
    if !compatibility
        .engine_versions
        .contains(&available.engine_version)
        || compatibility.primitives.len() != BUNDLE_PRIMITIVES.len()
    {
        return Err(RecipeError::rule(
            "bundle.compatibility",
            "engine or primitive coverage is incompatible",
        ));
    }
    for primitive in BUNDLE_PRIMITIVES {
        if compatibility.primitives.get(&primitive) != available.versions.get(&primitive)
            || !compatibility.primitives.contains_key(&primitive)
        {
            return Err(RecipeError::rule(
                "bundle.primitive",
                format!("unsupported {primitive:?} version"),
            ));
        }
    }
    let scope = &source.scope;
    if scope.symbols.is_empty()
        || scope.scenario_tfs.is_empty()
        || scope.variants.is_empty()
        || scope.required_capabilities.is_empty()
        || !scope
            .required_capabilities
            .is_disjoint(&scope.optional_capabilities)
    {
        return Err(RecipeError::rule(
            "bundle.scope",
            "empty or conflicting scope/capabilities",
        ));
    }
    if source.recipes.is_empty() {
        return Err(RecipeError::rule("bundle.recipes", "no recipe references"));
    }
    validate_expression_capabilities(source)?;
    let mut ids = BTreeSet::new();
    for reference in &source.recipes {
        if !ids.insert(&reference.key.id) {
            return Err(RecipeError::rule(
                "bundle.recipes.unique",
                "a recipe id has more than one binding",
            ));
        }
    }
    let verification = &source.verification;
    require_refs("fixtures", &verification.fixtures)?;
    require_refs("counterexamples", &verification.counterexamples)?;
    for (name, refs) in [
        ("evidence_refs", &verification.evidence_refs),
        ("experiment_refs", &verification.experiment_refs),
        ("input_manifest_refs", &verification.input_manifest_refs),
        (
            "policy_fingerprint_refs",
            &verification.policy_fingerprint_refs,
        ),
    ] {
        for item in refs {
            require_text(name, item)?;
        }
    }
    if verification.economic_status == EconomicStatus::Pass {
        for (name, refs) in [
            ("evidence_refs", &verification.evidence_refs),
            ("experiment_refs", &verification.experiment_refs),
            ("input_manifest_refs", &verification.input_manifest_refs),
            (
                "policy_fingerprint_refs",
                &verification.policy_fingerprint_refs,
            ),
        ] {
            require_refs(name, refs)?;
        }
    }
    if matches!(
        source.lifecycle,
        Lifecycle::PaperCandidate | Lifecycle::Accepted
    ) && verification.economic_status != EconomicStatus::Pass
    {
        return Err(RecipeError::rule(
            "bundle.promotion",
            "paper/accepted requires explicit economic PASS evidence; labels alone do not promote",
        ));
    }
    Ok(())
}

fn validate_expression_capabilities(source: &BundleDeclaration) -> Result<(), RecipeError> {
    let mut work = vec![
        &source.regime.eligible_when,
        &source.scenario.create_when,
        &source.scenario.invalidate_when,
    ];
    work.extend(source.entry.stages.iter().map(|binding| &binding.when));
    for binding in &source.management.bindings {
        work.extend([
            &binding.build_when,
            &binding.pyramid_when,
            &binding.promote_when,
            &binding.replan_when,
        ]);
    }
    while let Some(expression) = work.pop() {
        match expression {
            Expression::Fact(Fact::Capability(fact))
                if !source
                    .scope
                    .required_capabilities
                    .contains(&fact.capability)
                    && !source
                        .scope
                        .optional_capabilities
                        .contains(&fact.capability) =>
            {
                return Err(RecipeError::rule(
                    "bundle.capability_scope",
                    format!("undeclared capability {:?}", fact.capability),
                ));
            }
            Expression::All(items) | Expression::Any(items) => work.extend(items),
            Expression::Not(inner) => work.push(inner),
            _ => {}
        }
    }
    Ok(())
}

fn require_text(name: &str, value: &str) -> Result<(), RecipeError> {
    if value.trim().is_empty() {
        Err(RecipeError::rule("bundle.blank", format!("blank {name}")))
    } else {
        Ok(())
    }
}

fn require_refs(name: &str, refs: &[String]) -> Result<(), RecipeError> {
    if refs.is_empty() {
        return Err(RecipeError::rule(
            "bundle.verification",
            format!("missing {name}"),
        ));
    }
    for item in refs {
        require_text(name, item)?;
    }
    Ok(())
}

pub(super) fn validate_recipe_coverage(
    source: &BundleDeclaration,
    recipes: &BTreeMap<String, RecipeIr>,
    common: &ScenarioPolicy,
) -> Result<(), RecipeError> {
    let scope = &source.scope;
    let mut covered = BTreeSet::new();
    let mut required_stages = BTreeSet::new();
    let mut room_floor = 0i128;
    for (id, recipe) in recipes {
        let child = &recipe.package.scope;
        if child.variants.is_disjoint(&scope.variants)
            || !scope.scenario_tfs.is_subset(&child.scenario_tfs)
            || !child
                .capabilities
                .required
                .is_subset(&scope.required_capabilities)
            || !child.capabilities.optional.is_subset(
                &scope
                    .required_capabilities
                    .union(&scope.optional_capabilities)
                    .copied()
                    .collect(),
            )
        {
            return Err(RecipeError::rule(
                "bundle.recipe_scope",
                format!("{id} is incompatible with bundle scope"),
            ));
        }
        covered.extend(child.variants.intersection(&scope.variants).copied());
        for alignment in &child.alignments {
            room_floor = room_floor.max(i128::from(common.room_min_r.read(*alignment).0));
        }
        required_stages.extend(recipe.stages.keys().map(|stage| (id.as_str(), *stage)));
    }
    if covered != scope.variants {
        return Err(RecipeError::rule(
            "bundle.variant_coverage",
            "some variants have no recipe",
        ));
    }
    let limits = &source.scenario.limits;
    let scope_tfs: Vec<Tf> = scope
        .scenario_tfs
        .iter()
        .map(|tf| match tf {
            ScenarioTf::M15 => Tf::M15,
            ScenarioTf::H1 => Tf::H1,
            ScenarioTf::H4 => Tf::H4,
        })
        .collect();
    let ttl_ceiling = scope_tfs
        .iter()
        .filter_map(|tf| common.ttl_bars.read(*tf))
        .min()
        .ok_or_else(|| RecipeError::rule("bundle.scenario_limits", "no scenario TF"))?;
    // D-89: exactly one TTL unit. A bars cap is the same count on every TF, so it may not exceed
    // the smallest common TTL; an hours cap is clamped per TF by the common TTL at card creation
    // (`min`) and only has to leave every scope TF at least one bar.
    let ttl_loosens = match (limits.max_ttl_bars, limits.max_ttl_hours) {
        (Some(bars), None) => bars == 0 || bars > ttl_ceiling,
        (None, Some(hours)) => {
            if hours == 0
                || scope_tfs
                    .iter()
                    .any(|tf| limits.compute_ttl_cap_bars(*tf).is_none_or(|bars| bars == 0))
            {
                return Err(RecipeError::rule(
                    "bundle.scenario_limits",
                    "max_ttl_hours leaves a scope TF without a whole bar",
                ));
            }
            false
        }
        _ => {
            return Err(RecipeError::rule(
                "bundle.scenario_limits",
                "exactly one of max_ttl_bars and max_ttl_hours",
            ));
        }
    };
    if limits.min_room_r.e8 < room_floor
        || i64::try_from(limits.min_room_r.e8).is_err()
        || ttl_loosens
    {
        return Err(RecipeError::Loosening {
            detail: "bundle scenario bounds loosen common room/TTL policy".to_string(),
        });
    }
    let mut entries = BTreeSet::new();
    for binding in &source.entry.stages {
        if !entries.insert((binding.recipe_id.as_str(), binding.stage)) {
            return Err(RecipeError::rule(
                "bundle.entry.unique",
                "duplicate recipe/stage",
            ));
        }
    }
    if entries != required_stages {
        return Err(RecipeError::rule(
            "bundle.entry.coverage",
            "every fed recipe stage must have exactly one explicit binding",
        ));
    }
    let mut management = BTreeSet::new();
    for binding in &source.management.bindings {
        if !management.insert(binding.recipe_id.as_str()) {
            return Err(RecipeError::rule(
                "bundle.management.unique",
                "duplicate management binding",
            ));
        }
    }
    if management != recipes.keys().map(String::as_str).collect() {
        return Err(RecipeError::rule(
            "bundle.management.coverage",
            "every recipe must have exactly one full management binding",
        ));
    }
    Ok(())
}
