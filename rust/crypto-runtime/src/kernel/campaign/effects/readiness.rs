//! Recheck the admitted owner's binding before posting; refusal releases the common reservation.
use super::ApprovedEntryMeta;
use crate::kernel::campaign::StepCampaign;
use crate::kernel::state::DecisionState;
use crate::kernel::symbol::SymbolLane;
use crypto_domain::campaign::LayerKind;
use crypto_domain::shadow::OrderIntent;

impl StepCampaign<'_> {
    pub(super) fn validate_increase_binding(
        &self,
        state: &DecisionState,
        lanes: &[SymbolLane<'_>],
        order: &OrderIntent,
        meta: &ApprovedEntryMeta,
    ) -> Result<(), String> {
        let pin = order
            .body
            .package
            .as_ref()
            .ok_or("PACKAGE_COMPATIBILITY:NO_PACKAGE_PIN")?;
        let mut readiness = state.package_registry.assess_readiness(pin);
        let c = state
            .campaigns
            .get(&meta.campaign_id)
            .ok_or("PACKAGE_CAMPAIGN_MISSING")?;
        readiness.inputs = state.package_registry.assess_increase_inputs(
            pin,
            c.symbol,
            c.stf,
            &state.capabilities,
        );
        if let Some(reason) = readiness.refusal() {
            return Err(reason.into());
        }
        if c.pin.package.as_ref() != Some(pin) {
            return Err("PACKAGE_CAMPAIGN_PIN_DIFFERS".into());
        }
        let recipe = order.body.recipe.as_ref().ok_or("PACKAGE_RECIPE_MISSING")?;
        let bundle = state
            .package_registry
            .fetch_pinned(pin)
            .map_err(|e| e.to_string())?;
        crypto_scenario::bundle::binding::validate_increase_recipe(
            bundle.ir(),
            &c.pin,
            recipe,
            meta.kind,
        )
        .map_err(|e| format!("PACKAGE_RECIPE_BINDING:{e}"))?;
        if matches!(meta.kind, LayerKind::Build(_)) {
            let lane = lanes
                .iter()
                .find(|lane| lane.symbol() == meta.symbol)
                .ok_or("PACKAGE_LANE_MISSING")?;
            let book = lane
                .book()
                .read_card(c.card_id)
                .map_err(|e| e.to_string())?
                .ok_or("PACKAGE_CARD_MISSING")?;
            if !book
                .package_review
                .is_some_and(|r| r.allows_entry(book.card, self.at))
                || book.card.pin.package.as_ref() != Some(pin)
            {
                return Err("PACKAGE_REVIEW_BLOCKED".into());
            }
        }
        Ok(())
    }
}
