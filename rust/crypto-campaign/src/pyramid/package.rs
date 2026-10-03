//! The original entry owner's tighter PYRAMID limits, before the unchanged common plan.
use super::{PyramidError, PyramidMarket, PyramidPlan, PyramidPolicy, PyramidTrigger};
use crate::reservation::{CampaignBudget, PyramidFacts};
use crypto_domain::num::Rate;
use crypto_scenario::recipe::package::{
    AnswerStatus, BuildZoneBase, BuildZoneUse, PyramidEvent, RecipePackage,
};

/// Package permission failures do not change common protection, reservations or R0.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PackagePyramidRefusal {
    UndeclaredEvent,
    Disabled,
    MaxAdds { maximum: u32, filled: u8 },
}

#[derive(Debug, Clone, PartialEq)]
pub enum PackagePyramidPlan {
    Refused(PackagePyramidRefusal),
    Common(PyramidPlan),
}

fn read_tightened_policy(
    owner: &RecipePackage,
    event: PyramidEvent,
    common: &PyramidPolicy,
) -> Result<PyramidPolicy, PyramidError> {
    let (serves, base) = match event {
        PyramidEvent::RetestAfterTAccept => (
            BuildZoneUse::PyramidRetest,
            BuildZoneBase::FlippedTargetBoundary,
        ),
        PyramidEvent::PullbackResume => {
            (BuildZoneUse::PyramidPullback, BuildZoneBase::PullbackSwing)
        }
    };
    let mut zones = owner
        .management
        .build_zones
        .iter()
        .filter(|z| z.serves == serves);
    let zone = zones
        .next()
        .ok_or(PyramidError::InvalidInput("missing owner pyramid zone"))?;
    if zones.next().is_some() || zone.base != base {
        return Err(PyramidError::InvalidInput(
            "ambiguous owner pyramid zone or wrong base",
        ));
    }
    let width = i64::try_from(zone.width_a.e8)
        .map_err(|_| PyramidError::InvalidInput("owner pyramid width exceeds numeric contract"))?;
    if width <= 0 {
        return Err(PyramidError::InvalidInput(
            "owner pyramid width must be positive",
        ));
    }
    let mut policy = *common;
    match event {
        PyramidEvent::RetestAfterTAccept => {
            policy.retest_offset_k = common.retest_offset_k.min(Rate(width));
        }
        PyramidEvent::PullbackResume => {
            policy.resume_cap_k = common.resume_cap_k.min(Rate(width));
            policy.resume_offset_k = common.resume_offset_k.min(policy.resume_cap_k);
        }
    }
    policy.validate()?;
    Ok(policy)
}

/// Width only tightens the existing common price/cap; filled adds use the durable budget count.
/// Common trigger, room, eligibility, sizing, R0 and reservation rules remain the sole planner.
pub fn evaluate_package_pyramid_event(
    budget: &CampaignBudget,
    owner: &RecipePackage,
    facts: &PyramidFacts,
    trigger: &PyramidTrigger,
    market: &PyramidMarket<'_>,
    common: &PyramidPolicy,
) -> Result<PackagePyramidPlan, PyramidError> {
    common.validate()?;
    if owner.policy_delta.pyramid_allowed == Some(true) {
        return Err(PyramidError::InvalidInput(
            "owner cannot enable pyramid over common policy",
        ));
    }
    let refusal = if owner.pyramid.status != AnswerStatus::Declared
        || !owner.pyramid.events.contains(&trigger.event())
    {
        Some(PackagePyramidRefusal::UndeclaredEvent)
    } else if owner.policy_delta.pyramid_allowed == Some(false) {
        Some(PackagePyramidRefusal::Disabled)
    } else {
        owner
            .policy_delta
            .max_pyramid_adds
            .filter(|&maximum| u32::from(budget.adds_filled()) >= maximum)
            .map(|maximum| PackagePyramidRefusal::MaxAdds {
                maximum,
                filled: budget.adds_filled(),
            })
    };
    if let Some(refusal) = refusal {
        return Ok(PackagePyramidPlan::Refused(refusal));
    }
    let policy = read_tightened_policy(owner, trigger.event(), common)?;
    super::evaluate_pyramid_event(budget, facts, trigger, market, &policy)
        .map(PackagePyramidPlan::Common)
}
