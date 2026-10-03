//! Management axes, build zones and pyramid plan (STRATEGY §5 PB-CORE 관리 필수축 · 불타기; §6
//! MGMT-00 · MGMT-03; §14-8 D37).
use std::collections::BTreeSet;

use crypto_domain::scenario::EntryStage;
use crypto_domain::trigger::TriggerEventKind;

use super::{Conditions, require_text, resolve_all};
use crate::recipe::bounds::CampaignCommonBounds;
use crate::recipe::error::RecipeError;
use crate::recipe::grammar::{CONTINUATION_PROOFS, pair_fire_predicates};
use crate::recipe::package::{
    AnswerStatus, BuildZone, BuildZoneBase, BuildZoneUse, Condition, ConditionAnchor, ConditionTf,
    EventDirection, Predicate, ProtectionEvent, PyramidEvent, RecipePackage, UNCONFIRMED,
};

pub(super) fn validate_management(
    package: &RecipePackage,
    conditions: &Conditions<'_>,
) -> Result<(), RecipeError> {
    let management = &package.management;
    require_text("management.thesis.statement", &management.thesis.statement)?;
    require_text("management.risk_vs_death", &management.risk_vs_death)?;
    if management.take_profit_events.is_empty() {
        return Err(RecipeError::rule(
            "pb_core.no_blank",
            "`take_profit_events` is empty",
        ));
    }
    let hard = resolve_all(
        conditions,
        "hard_invalidations",
        &management.hard_invalidations,
    )?;
    validate_hard_invalidations(package, &hard)?;
    let emergency = resolve_all(
        conditions,
        "emergency_invalidations",
        &management.emergency_invalidations,
    )?;
    validate_emergency(&emergency)?;
    let soft = resolve_all(
        conditions,
        "soft_disqualifiers",
        &management.soft_disqualifiers,
    )?;
    let blockers = resolve_all(conditions, "add_blockers", &management.add_blockers)?;
    for condition in soft.iter().chain(blockers.iter()) {
        validate_degrade_condition(package, condition)?;
    }
    let proofs = resolve_all(
        conditions,
        "continuation_proofs",
        &management.continuation_proofs,
    )?;
    for condition in &proofs {
        let ok = CONTINUATION_PROOFS.contains(&condition.predicate)
            && condition.direction == EventDirection::WithCard
            && condition.timeframe == ConditionTf::Stf;
        if !ok {
            return Err(RecipeError::Loosening {
                detail: format!(
                    "condition `{}` is not a MGMT-00 CONTINUATION_PROOF event",
                    condition.id
                ),
            });
        }
    }
    Ok(())
}

/// MGMT-00 EMERGENCY_FAIL: mark 1m through E_rt, nothing else.
fn validate_emergency(emergency: &[&Condition]) -> Result<(), RecipeError> {
    let ok = !emergency.is_empty()
        && emergency.iter().all(|condition| {
            condition.predicate == Predicate::Protection(ProtectionEvent::ERtBreach)
                && condition.timeframe == ConditionTf::M1
        });
    if !ok {
        return Err(RecipeError::rule(
            "mgmt.emergency",
            "emergency_invalidations = E_rt breach on 1m mark only (MGMT-00 EMERGENCY_FAIL)",
        ));
    }
    Ok(())
}

/// Soft disqualifiers and add blockers only hold or block adds (THESIS_DEGRADE, R9/R10): sTF
/// events (D-14), never the protection line; evidence read must be declared in scope.
fn validate_degrade_condition(
    package: &RecipePackage,
    condition: &Condition,
) -> Result<(), RecipeError> {
    if let Predicate::EvidenceConflict(provider) = condition.predicate
        && !package.scope.optional_evidence.contains(&provider)
    {
        return Err(RecipeError::rule(
            "scope.optional_evidence",
            format!(
                "condition `{}` reads {provider:?}, not listed in scope",
                condition.id
            ),
        ));
    }
    if matches!(condition.predicate, Predicate::Protection(_))
        || condition.timeframe != ConditionTf::Stf
    {
        return Err(RecipeError::rule(
            "mgmt.degrade",
            format!(
                "condition `{}`: soft disqualifiers and add blockers are sTF events (D-14), \
                 never an exit",
                condition.id
            ),
        ));
    }
    Ok(())
}

/// HARD_INVALIDATION = 짝 발화 only (MGMT-00, §14-8 D37): each condition is a pair-fire event on
/// the pinned geometry, and no part of a supported kind's pair-fire rule is dropped.
fn validate_hard_invalidations(
    package: &RecipePackage,
    hard: &[&Condition],
) -> Result<(), RecipeError> {
    let kinds = &package.scope.card_kinds;
    let allowed: BTreeSet<Predicate> = kinds
        .iter()
        .flat_map(|kind| pair_fire_predicates(*kind).iter().copied())
        .collect();
    for condition in hard {
        let ok = allowed.contains(&condition.predicate)
            && condition.anchor == ConditionAnchor::PinnedZone
            && condition.direction == EventDirection::AgainstCard
            && condition.timeframe == ConditionTf::Stf;
        if !ok {
            return Err(RecipeError::rule(
                "mgmt.hard_invalidation",
                format!(
                    "condition `{}`: HARD_INVALIDATION is a pair-fire event against the card on \
                     the pinned zone (SC-CORE 논지 = 짝 발화)",
                    condition.id
                ),
            ));
        }
    }
    let declared: BTreeSet<Predicate> = hard.iter().map(|condition| condition.predicate).collect();
    for kind in kinds {
        if let Some(missing) = pair_fire_predicates(*kind)
            .iter()
            .find(|predicate| !declared.contains(predicate))
        {
            return Err(RecipeError::Loosening {
                detail: format!("{kind:?} thesis death {missing:?} is not declared"),
            });
        }
    }
    Ok(())
}

fn zone_bound(bounds: &CampaignCommonBounds, serves: BuildZoneUse) -> i128 {
    match serves {
        BuildZoneUse::Conviction => bounds.conviction_zone_width_a.e8,
        BuildZoneUse::PyramidRetest => bounds.pyramid_retest_width_a.e8,
        BuildZoneUse::PyramidPullback => bounds.pyramid_pullback_width_a.e8,
    }
}

fn expected_base(serves: BuildZoneUse) -> BuildZoneBase {
    match serves {
        BuildZoneUse::Conviction => BuildZoneBase::EntryZoneBoundary,
        BuildZoneUse::PyramidRetest => BuildZoneBase::FlippedTargetBoundary,
        BuildZoneUse::PyramidPullback => BuildZoneBase::PullbackSwing,
    }
}

pub(super) fn validate_build_zones(
    package: &RecipePackage,
    bounds: &CampaignCommonBounds,
) -> Result<(), RecipeError> {
    let mut ids = BTreeSet::new();
    let mut uses = BTreeSet::new();
    for zone in &package.management.build_zones {
        require_text("build_zones.id", &zone.id)?;
        if !ids.insert(zone.id.as_str()) {
            return Err(RecipeError::rule(
                "build_zones.unique",
                format!("`{}` twice", zone.id),
            ));
        }
        if !uses.insert(zone.serves) {
            return Err(RecipeError::rule(
                "build_zones.use",
                "each build-zone use has one unambiguous band",
            ));
        }
        if zone.base != expected_base(zone.serves) || zone.width_a.e8 <= 0 {
            return Err(RecipeError::rule(
                "build_zones.shape",
                format!("`{}`: base follows its use and width > 0", zone.id),
            ));
        }
        if zone.width_a.e8 > zone_bound(bounds, zone.serves) {
            return Err(RecipeError::Loosening {
                detail: format!("build zone `{}` is wider than the common bound", zone.id),
            });
        }
    }
    let conviction_fed = package
        .stages
        .feeds
        .iter()
        .any(|feed| feed.stage == EntryStage::Conviction);
    if conviction_fed != has_zone(&package.management.build_zones, BuildZoneUse::Conviction) {
        return Err(RecipeError::rule(
            "build_zones.conviction",
            "a fed CONVICTION stage has exactly its pre-registered build zone",
        ));
    }
    Ok(())
}

fn has_zone(zones: &[BuildZone], serves: BuildZoneUse) -> bool {
    zones.iter().any(|zone| zone.serves == serves)
}

/// PB-CORE 불타기 + tighten-only delta (`pyramid_allowed=false` 가능, `max_adds` 상향 금지).
pub(super) fn validate_pyramid(
    package: &RecipePackage,
    conditions: &Conditions<'_>,
    bounds: &CampaignCommonBounds,
) -> Result<(), RecipeError> {
    let plan = &package.pyramid;
    let delta = &package.policy_delta;
    require_text("pyramid.note", &plan.note)?;
    if delta.pyramid_allowed == Some(true) {
        return Err(RecipeError::Loosening {
            detail: "pyramid_allowed = true (only false may be declared)".to_string(),
        });
    }
    if delta
        .max_pyramid_adds
        .is_some_and(|adds| adds > bounds.max_pyramid_adds)
    {
        return Err(RecipeError::Loosening {
            detail: format!(
                "max_pyramid_adds above the common {}",
                bounds.max_pyramid_adds
            ),
        });
    }
    let forbidden = delta.pyramid_allowed == Some(false) || delta.max_pyramid_adds == Some(0);
    let events_ok = match plan.status {
        AnswerStatus::Unconfirmed => plan.events.is_empty() && plan.note.contains(UNCONFIRMED),
        AnswerStatus::Declared => plan.events.is_empty() == forbidden,
    };
    if !events_ok {
        return Err(RecipeError::rule(
            "pyramid.status",
            "DECLARED lists events unless pyramid is forbidden; UNCONFIRMED lists none and says 미확인",
        ));
    }
    validate_pyramid_events(package, conditions)
}

/// A declared pyramid event has its build zone and the continuation proof that requests it
/// (MGMT-00 CONTINUATION_PROOF → PYRAMID 후보); an undeclared one has neither zone.
fn validate_pyramid_events(
    package: &RecipePackage,
    conditions: &Conditions<'_>,
) -> Result<(), RecipeError> {
    let proofs: BTreeSet<Predicate> = package
        .management
        .continuation_proofs
        .iter()
        .filter_map(|id| {
            conditions
                .get(id.as_str())
                .map(|condition| condition.predicate)
        })
        .collect();
    for event in [
        PyramidEvent::RetestAfterTAccept,
        PyramidEvent::PullbackResume,
    ] {
        let (zone, proof_ok) = match event {
            PyramidEvent::RetestAfterTAccept => (
                BuildZoneUse::PyramidRetest,
                proofs.contains(&Predicate::Trigger(TriggerEventKind::RetestHold))
                    || proofs.contains(&Predicate::Trigger(TriggerEventKind::RetestReject)),
            ),
            PyramidEvent::PullbackResume => (
                BuildZoneUse::PyramidPullback,
                proofs.contains(&Predicate::Trigger(TriggerEventKind::PullbackResume)),
            ),
        };
        let declared = package.pyramid.events.contains(&event);
        if declared != has_zone(&package.management.build_zones, zone) || (declared && !proof_ok) {
            return Err(RecipeError::rule(
                "pyramid.event",
                format!("{event:?}: a declared event has its build zone and continuation proof"),
            ));
        }
    }
    Ok(())
}
