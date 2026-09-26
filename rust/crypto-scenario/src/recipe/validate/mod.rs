//! Package validation (STRATEGY §5 PB-CORE · SC-CORE · §6 MGMT-00/03). Pure; the first violated
//! rule is reported.
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::scenario::{CardVariant, EntryStage};
use crypto_domain::trigger::{PriceBasis, TriggerEventKind};

use super::bounds::CampaignCommonBounds;
use super::error::RecipeError;
use super::grammar::stage_qualifiers;
use super::package::{
    AvailableAt, Condition, ConditionAnchor, ConditionTf, Confirmation, Disposition,
    EventDirection, PACKAGE_SCHEMA, Predicate, RecipePackage, UNCONFIRMED,
};

mod management;

use management::{validate_build_zones, validate_management, validate_pyramid};

type Conditions<'a> = BTreeMap<&'a str, &'a Condition>;

/// Every PB-CORE / SC-CORE rule of a parsed package against `bounds`.
pub fn validate_package(
    package: &RecipePackage,
    bounds: &CampaignCommonBounds,
) -> Result<(), RecipeError> {
    validate_identity(package)?;
    validate_scope(package)?;
    let conditions = index_conditions(&package.conditions)?;
    for condition in &package.conditions {
        validate_condition_shape(condition)?;
    }
    validate_stages(package, &conditions)?;
    validate_management(package, &conditions)?;
    validate_build_zones(package, bounds)?;
    validate_pyramid(package, &conditions, bounds)?;
    validate_all_referenced(package)
}

fn require_text(field: &'static str, text: &str) -> Result<(), RecipeError> {
    if text.trim().is_empty() {
        return Err(RecipeError::rule(
            "pb_core.no_blank",
            format!("`{field}` is blank"),
        ));
    }
    Ok(())
}

fn require_items<T>(field: &'static str, items: &[T]) -> Result<(), RecipeError> {
    if items.is_empty() {
        return Err(RecipeError::rule(
            "pb_core.no_blank",
            format!("`{field}` is empty"),
        ));
    }
    Ok(())
}

fn is_digits(text: &str) -> bool {
    !text.is_empty() && text.bytes().all(|byte| byte.is_ascii_digit())
}

fn validate_identity(package: &RecipePackage) -> Result<(), RecipeError> {
    if package.schema != PACKAGE_SCHEMA {
        return Err(RecipeError::rule(
            "schema",
            format!("`{}` is not `{PACKAGE_SCHEMA}`", package.schema),
        ));
    }
    let id_ok = !package.id.is_empty()
        && package
            .id
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_');
    if !id_ok {
        return Err(RecipeError::rule(
            "id",
            "id is [A-Za-z0-9_]+ (package directory name)",
        ));
    }
    let parts: Vec<&str> = package.version.split('.').collect();
    if parts.len() != 3 || !parts.iter().all(|part| is_digits(part)) {
        return Err(RecipeError::rule(
            "version",
            "version is MAJOR.MINOR.PATCH digits",
        ));
    }
    require_text("title", &package.title)?;
    require_text("hypothesis.economic", &package.hypothesis.economic)?;
    require_items("hypothesis.refuted_by", &package.hypothesis.refuted_by)?;
    require_text("setup.note", &package.setup.note)?;
    require_text("reentry.note", &package.reentry.note)?;
    require_items(
        "verification.counterexamples",
        &package.verification.counterexamples,
    )?;
    require_items("verification.comparison", &package.verification.comparison)?;
    require_items(
        "verification.stop_conditions",
        &package.verification.stop_conditions,
    )?;
    validate_lineage(package)?;
    validate_records(package)
}

fn validate_lineage(package: &RecipePackage) -> Result<(), RecipeError> {
    if package.families.is_empty() {
        return Err(RecipeError::rule("pb_core.no_blank", "`families` is empty"));
    }
    let lineage = &package.lineage;
    require_items("lineage.canon", &lineage.canon)?;
    match lineage.disposition {
        Disposition::Recipe if lineage.weapons.is_empty() || lineage.legacy_paths.is_empty() => {
            Err(RecipeError::rule(
                "lineage",
                "a D-19 recipe names its weapons and legacy paths",
            ))
        }
        Disposition::New if !lineage.weapons.is_empty() => Err(RecipeError::rule(
            "lineage",
            "a new package names no legacy weapon",
        )),
        _ => Ok(()),
    }
}

fn validate_records(package: &RecipePackage) -> Result<(), RecipeError> {
    let mut names = BTreeSet::new();
    for parameter in &package.legacy_parameters {
        require_text("legacy_parameters.name", &parameter.name)?;
        require_text("legacy_parameters.unit", &parameter.unit)?;
        require_text("legacy_parameters.source", &parameter.source)?;
        if !names.insert(parameter.name.as_str()) {
            return Err(RecipeError::rule(
                "legacy_parameters.unique",
                format!("`{}` is listed twice", parameter.name),
            ));
        }
    }
    for item in &package.unconfirmed {
        require_text("unconfirmed.topic", &item.topic)?;
        require_text("unconfirmed.note", &item.note)?;
    }
    Ok(())
}

fn is_iso_date(text: &str) -> bool {
    let bytes = text.as_bytes();
    bytes.len() == 10
        && bytes[4] == b'-'
        && bytes[7] == b'-'
        && [&text[0..4], &text[5..7], &text[8..10]]
            .iter()
            .all(|part| is_digits(part))
}

fn validate_scope(package: &RecipePackage) -> Result<(), RecipeError> {
    let scope = &package.scope;
    if scope.card_kinds.is_empty() || scope.variants.is_empty() {
        return Err(RecipeError::rule(
            "scope",
            "card_kinds and variants are non-empty",
        ));
    }
    for variant in &scope.variants {
        if matches!(variant, CardVariant::SxC | CardVariant::RbC) {
            return Err(RecipeError::Loosening {
                detail: format!("{variant:?} is disabled by default (D-31)"),
            });
        }
        if !scope.card_kinds.contains(&variant.kind()) {
            return Err(RecipeError::rule(
                "scope.variants",
                format!("{variant:?} does not belong to a listed card kind"),
            ));
        }
    }
    for kind in &scope.card_kinds {
        if !scope.variants.iter().any(|variant| variant.kind() == *kind) {
            return Err(RecipeError::rule(
                "scope.card_kinds",
                format!("{kind:?} has no listed variant"),
            ));
        }
    }
    if scope.scenario_tfs.is_empty() || scope.alignments.is_empty() {
        return Err(RecipeError::rule(
            "scope",
            "scenario_tfs and alignments are non-empty",
        ));
    }
    let capabilities = &scope.capabilities;
    if capabilities.required.is_empty()
        || !capabilities.required.is_disjoint(&capabilities.optional)
    {
        return Err(RecipeError::rule(
            "scope.capabilities",
            "required is non-empty and disjoint from optional",
        ));
    }
    if capabilities.effective_from != UNCONFIRMED && !is_iso_date(&capabilities.effective_from) {
        return Err(RecipeError::rule(
            "scope.capabilities.effective_from",
            "YYYY-MM-DD or 미확인",
        ));
    }
    Ok(())
}

fn index_conditions(conditions: &[Condition]) -> Result<Conditions<'_>, RecipeError> {
    let mut index = BTreeMap::new();
    for condition in conditions {
        require_text("conditions.id", &condition.id)?;
        if index.insert(condition.id.as_str(), condition).is_some() {
            return Err(RecipeError::rule(
                "conditions.unique",
                format!("condition `{}` is declared twice", condition.id),
            ));
        }
    }
    Ok(index)
}

/// The only `available_at` rule that is not a lookahead for the predicate kind (§5-3).
fn expected_available_at(predicate: Predicate) -> AvailableAt {
    match predicate {
        Predicate::Trigger(_) => AvailableAt::BarClose,
        Predicate::LevelEvent(_) | Predicate::LevelPhase(_) => AvailableAt::LevelEvent,
        Predicate::Protection(_) => AvailableAt::Mark1m,
        Predicate::EvidenceConflict(_) => AvailableAt::EvidenceReading,
    }
}

/// Range-decided predicates (L01/L02 range transitions, E_rt breach); every other one is
/// close-decided (PB-CORE: "LSM은 종가 기반").
fn expected_confirmation(predicate: Predicate) -> Confirmation {
    match predicate {
        Predicate::Protection(_)
        | Predicate::Trigger(TriggerEventKind::Touch | TriggerEventKind::LevelApproach) => {
            Confirmation::IntrabarRange
        }
        _ => Confirmation::ClosedBar,
    }
}

fn validate_condition_shape(condition: &Condition) -> Result<(), RecipeError> {
    let predicate = condition.predicate;
    let detail = |what: &str| format!("condition `{}`: {what}", condition.id);
    if condition.available_at != expected_available_at(predicate) {
        return Err(RecipeError::rule(
            "condition.available_at",
            detail("available_at does not match the predicate kind (§5-3)"),
        ));
    }
    if condition.confirmation != expected_confirmation(predicate) {
        return Err(RecipeError::rule(
            "condition.confirmation",
            detail("confirmation does not match the predicate kind"),
        ));
    }
    let is_protection = matches!(predicate, Predicate::Protection(_));
    if is_protection != (condition.price_basis == PriceBasis::Mark) {
        return Err(RecipeError::rule(
            "condition.price_basis",
            detail("MARK is the basis of protection events only (EXEC-01)"),
        ));
    }
    if is_protection && condition.timeframe != ConditionTf::M1 {
        return Err(RecipeError::rule(
            "condition.timeframe",
            detail("E_rt breach is judged on 1m mark (MGMT-05)"),
        ));
    }
    Ok(())
}

fn resolve<'a>(
    conditions: &Conditions<'a>,
    field: &'static str,
    id: &str,
) -> Result<&'a Condition, RecipeError> {
    conditions.get(id).copied().ok_or_else(|| {
        RecipeError::rule(
            "conditions.reference",
            format!("`{field}` names unknown `{id}`"),
        )
    })
}

fn validate_stages(
    package: &RecipePackage,
    conditions: &Conditions<'_>,
) -> Result<(), RecipeError> {
    let plan = &package.stages;
    let mut fed = BTreeSet::new();
    for feed in &plan.feeds {
        if !fed.insert(feed.stage) || plan.skipped.contains(&feed.stage) {
            return Err(RecipeError::rule(
                "stages.partition",
                format!("{:?} is fed twice or both fed and skipped", feed.stage),
            ));
        }
        require_items("stages.feeds.any_of", &feed.any_of)?;
        let fed_conditions = feed
            .any_of
            .iter()
            .map(|id| resolve(conditions, "stages.feeds.any_of", id))
            .collect::<Result<Vec<_>, _>>()?;
        validate_feed(package, feed.stage, &fed_conditions)?;
    }
    for stage in [
        EntryStage::Scout,
        EntryStage::Confirmation,
        EntryStage::Conviction,
    ] {
        if !fed.contains(&stage) && !plan.skipped.contains(&stage) {
            return Err(RecipeError::rule(
                "pb_core.no_blank",
                format!("stage {stage:?} is neither fed nor skipped"),
            ));
        }
    }
    Ok(())
}

/// A fed stage: every condition qualifies the stage for at least one supported variant (SC-CORE
/// 단계표 — a recipe cannot add a qualification), and every supported variant has one.
fn validate_feed(
    package: &RecipePackage,
    stage: EntryStage,
    fed: &[&Condition],
) -> Result<(), RecipeError> {
    let qualifies = |variant: CardVariant, condition: &Condition| {
        stage_qualifiers(variant, stage).contains(&(condition.predicate, condition.timeframe))
    };
    let anchor_ok = |condition: &Condition| match stage {
        EntryStage::Conviction => matches!(
            condition.anchor,
            ConditionAnchor::EntryZone | ConditionAnchor::BuildZone
        ),
        _ => condition.anchor == ConditionAnchor::EntryZone,
    };
    for condition in fed {
        let any_variant = package
            .scope
            .variants
            .iter()
            .any(|variant| qualifies(*variant, condition));
        if !any_variant || condition.direction != EventDirection::WithCard || !anchor_ok(condition)
        {
            return Err(RecipeError::rule(
                "sc_core.stage_table",
                format!(
                    "condition `{}` does not qualify {stage:?} for any supported variant",
                    condition.id
                ),
            ));
        }
    }
    for variant in &package.scope.variants {
        if !fed.iter().any(|condition| qualifies(*variant, condition)) {
            return Err(RecipeError::rule(
                "sc_core.stage_table",
                format!("{variant:?} has no qualifying condition for {stage:?}"),
            ));
        }
    }
    Ok(())
}

fn resolve_all<'a>(
    conditions: &Conditions<'a>,
    field: &'static str,
    ids: &[String],
) -> Result<Vec<&'a Condition>, RecipeError> {
    ids.iter()
        .map(|id| resolve(conditions, field, id))
        .collect()
}

/// No dead condition: each declared condition is used by a stage or a management axis.
fn validate_all_referenced(package: &RecipePackage) -> Result<(), RecipeError> {
    let management = &package.management;
    let referenced: BTreeSet<&str> = package
        .stages
        .feeds
        .iter()
        .flat_map(|feed| feed.any_of.iter())
        .chain(management.hard_invalidations.iter())
        .chain(management.emergency_invalidations.iter())
        .chain(management.soft_disqualifiers.iter())
        .chain(management.add_blockers.iter())
        .chain(management.continuation_proofs.iter())
        .map(String::as_str)
        .collect();
    if let Some(dead) = package
        .conditions
        .iter()
        .find(|condition| !referenced.contains(condition.id.as_str()))
    {
        return Err(RecipeError::rule(
            "conditions.referenced",
            format!("condition `{}` is not used by any stage or axis", dead.id),
        ));
    }
    Ok(())
}
