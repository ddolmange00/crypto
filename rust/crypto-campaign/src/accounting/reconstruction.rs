//! Projections of known inventory and verified reconstruction; no new cash flow or grant.
use super::{AccountingError, CampaignLedger};
use crypto_domain::num::Px;

impl CampaignLedger {
    /// Margin projection of actual booked inventory, using the original fee schedule and
    /// leverage. This reads exposure only; it neither grants nor reserves capital.
    pub fn calculate_margin_claim(
        &self,
        leverage: u32,
        emergency: Px,
    ) -> Result<Option<crate::feasibility::MarginClaim>, crate::feasibility::FeasibilityError> {
        if self.open_qty.0 == 0 {
            return Ok(None);
        }
        let position = crate::feasibility::IsolatedPosition {
            side: self.side,
            qty: self.open_qty,
            cost: self.open_basis()?,
        };
        crate::feasibility::compute_margin_claim(&position, leverage, emergency, self.fees)
            .map(Some)
    }

    /// Replace only the derived time projection after replay of verified original receipts.
    /// Cash, layers, fees and all append-only funding postings must stay byte-for-byte equal.
    pub fn restore_inventory_interval(&mut self, original: &Self) -> Result<(), AccountingError> {
        if self.campaign_id != original.campaign_id
            || self.side != original.side
            || self.fees != original.fees
            || self.layers != original.layers
            || self.open_qty != original.open_qty
            || self.bought != original.bought
            || self.sold != original.sold
            || self.fees_paid != original.fees_paid
            || self.execution_cost_vs_mid != original.execution_cost_vs_mid
        {
            return Err(AccountingError::InventoryReconstructionMismatch);
        }
        self.inventory_history = original.inventory_history.clone();
        Ok(())
    }
}
