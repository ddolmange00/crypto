use super::*;
use crypto_domain::campaign::CampaignPin;
use crypto_domain::shadow::ProtectionState;
use crypto_domain::symbol::{Side, Symbol};

/// Durable residual ownership under an opposite-inventory hold. I44 rebuilds the books
/// from the original FillAccountingSource allocations, then compares these quantities
/// and cash totals. No virtual fill, transfer, funding reassignment or new capital grant.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HeldInventory {
    pub campaign_id: CampaignId,
    pub symbol: Symbol,
    pub side: Side,
    pub pin: CampaignPin,
    pub inventory_e8: i64,
    pub open_basis_e16: String,
    pub realized_e16: String,
    pub fees_e16: String,
    pub funding_e16: String,
    pub cost_spent_e16: String,
    pub r0_plan_e16: String,
    pub protection: Option<ProtectionState>,
}

pub(super) fn capture_opposite_inventory(
    state: &DecisionState,
) -> Result<Vec<HeldInventory>, KernelError> {
    state
        .campaigns
        .values()
        .filter(|c| state.opposite_holds.contains(&c.symbol))
        .map(|c| {
            Ok(HeldInventory {
                campaign_id: c.campaign_id,
                symbol: c.symbol,
                side: c.side,
                pin: c.pin.clone(),
                inventory_e8: c.inventory().0,
                open_basis_e16: c.ledger.open_basis().map_err(boundary_error)?.0.to_string(),
                realized_e16: c.ledger.realized().map_err(boundary_error)?.0.to_string(),
                fees_e16: c.ledger.fees_paid().0.to_string(),
                funding_e16: c
                    .ledger
                    .funding_paid()
                    .map_err(boundary_error)?
                    .0
                    .to_string(),
                cost_spent_e16: c.budget.cost_spent().0.to_string(),
                r0_plan_e16: c.r0_plan.0.to_string(),
                protection: c.protection,
            })
        })
        .collect()
}
