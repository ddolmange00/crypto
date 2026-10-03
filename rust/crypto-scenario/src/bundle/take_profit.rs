//! Owner-bound MGMT-02/04 TP contract. Mandatory reductions are not package permissions.
use super::binding::read_management_recipe;
use super::compile::BundleIr;
use crate::recipe::RecipeError;
use crate::recipe::package::TakeProfitEvent;
use crypto_domain::campaign::CampaignPin;
use crypto_domain::ids::RecipeVersion;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

/// STRATEGY MGMT-02/04: TOUCH books tactical, near-reject reprices it, REJECT and BREAK_FAIL
/// manage the runner. ACCEPT holds/replans; it is not a profit-realization event. The common
/// reducer owns quantities, alignment, prices and protection; this binding cannot veto it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct TakeProfitContract {
    pub owner: RecipeVersion,
    pub events: BTreeSet<TakeProfitEvent>,
}

/// Used by management and reusable by execution readiness. No guessed owner or safe-looking
/// replacement declaration: unsupported contracts are explicitly refused.
pub fn bind_take_profit_contract(
    ir: &BundleIr,
    pin: &CampaignPin,
) -> Result<TakeProfitContract, RecipeError> {
    use TakeProfitEvent::{BreakFail, Reject, T1NearReject, Touch};
    let recipe = read_management_recipe(ir, pin)?;
    let required = BTreeSet::from([Touch, T1NearReject, Reject, BreakFail]);
    let events = &recipe.package.management.take_profit_events;
    let missing: BTreeSet<_> = required.difference(events).copied().collect();
    let unsupported: BTreeSet<_> = events.difference(&required).copied().collect();
    if !missing.is_empty() || !unsupported.is_empty() {
        let labels = |set: &BTreeSet<TakeProfitEvent>| {
            serde_json::to_string(set).map_err(|error| RecipeError::Shape {
                detail: error.to_string(),
            })
        };
        return Err(RecipeError::rule(
            "bundle.take_profit_contract",
            format!(
                "entry owner {}/{}: missing mandatory TP events {}; unsupported TP events {} (ACCEPT is hold/replan)",
                recipe.package.id,
                recipe.package.version,
                labels(&missing)?,
                labels(&unsupported)?,
            ),
        ));
    }
    Ok(TakeProfitContract {
        owner: RecipeVersion {
            recipe_id: crypto_domain::ids::RecipeId(recipe.package.id.clone()),
            version: recipe.package.version.clone(),
        },
        events: events.clone(),
    })
}
