use crate::kernel::campaign::StepCampaign;
use crate::kernel::state::DecisionState;
use crate::kernel::{KernelError, StepWork};
use crypto_domain::ids::CardId;
use crypto_domain::scenario::ScenarioCard;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_scenario::bundle::readiness::{Judgment, PackageReadiness};

#[derive(Debug, serde::Serialize)]
pub(crate) struct ReadinessRecord {
    schema: &'static str,
    at: crypto_domain::num::Ts,
    card_id: CardId,
    package: Option<Box<crypto_domain::strategy_activation::PackagePin>>,
    pub(super) readiness: PackageReadiness,
    /// Written even when the inputs judgment is idle (scenario-TF close, or the v59 arm).
    #[serde(skip)]
    heartbeat: bool,
}

/// D-55: a trigger-input refusal that only says "nothing happened this minute".
pub(crate) fn is_idle_refusal(reason: &str) -> bool {
    let reason = reason
        .strip_prefix("PACKAGE_TRIGGER_INPUTS:")
        .unwrap_or(reason);
    matches!(
        reason,
        "NO_GEOMETRY" | "NOT_QUALIFIED:NotTriggered" | "NOT_QUALIFIED:NoQualifyingEvent"
    )
}

impl StepCampaign<'_> {
    pub(crate) fn assess_card_readiness(
        &mut self,
        state: &DecisionState,
        card: &ScenarioCard,
    ) -> Option<String> {
        let mut readiness =
            card.pin
                .package
                .as_ref()
                .map_or_else(PackageReadiness::missing_pin, |pin| {
                    let mut result = state.package_registry.assess_readiness(pin);
                    result.inputs = state.package_registry.assess_increase_inputs(
                        pin,
                        card.symbol,
                        card.scenario_tf,
                        &state.capabilities,
                    );
                    result
                });
        let reason = readiness.refusal().map(str::to_owned);
        let heartbeat = self.is_evidence_heartbeat(card);
        if reason.is_none() {
            readiness.inputs = Judgment::pending("PACKAGE_TRIGGER_INPUTS_REQUIRED");
        }
        self.readiness.insert(
            card.card_id,
            ReadinessRecord {
                schema: "crypto.v3.package_readiness.v1",
                at: self.at,
                card_id: card.card_id,
                package: card.pin.package.clone(),
                readiness,
                heartbeat,
            },
        );
        reason
    }

    /// D-55: idle package rows of `card` are written at this step (v59 arm: every step).
    pub(crate) fn is_evidence_heartbeat(&self, card: &ScenarioCard) -> bool {
        !self.config.policies.entry.quiet_idle_evidence
            || card
                .scenario_tf
                .bar_open(self.at)
                .is_ok_and(|open| open == self.at)
    }

    pub(crate) fn record_input_judgment(&mut self, card: CardId, judgment: Judgment) {
        if let Some(record) = self.readiness.get_mut(&card) {
            record.readiness.inputs = judgment;
        }
    }
    pub(crate) fn record_approval_judgment(&mut self, card: CardId, judgment: Judgment) {
        if let Some(record) = self.readiness.get_mut(&card) {
            record.readiness.approval = judgment;
        }
    }
    pub(super) fn validate_candidate_binding(
        &self,
        state: &DecisionState,
        candidate: &super::EntryCandidate,
    ) -> Result<(), String> {
        let pin = candidate
            .card
            .pin
            .package
            .as_ref()
            .ok_or("PACKAGE_COMPATIBILITY:NO_PACKAGE_PIN")?;
        let bundle = state
            .package_registry
            .fetch_pinned(pin)
            .map_err(|e| format!("PACKAGE_COMPATIBILITY:{e}"))?;
        let recipe = crypto_scenario::bundle::binding::bind_entry_recipe(
            bundle.ir(),
            &candidate.card.pin.recipe_versions,
            &candidate.recipe.recipe_id,
        )
        .map_err(|e| format!("PACKAGE_RECIPE_BINDING:{e}"))?;
        if recipe != candidate.recipe {
            return Err("PACKAGE_RECIPE_BINDING:entry candidate version differs".into());
        }
        if let Some(campaign) = state.campaigns.get(&candidate.request.campaign_id) {
            if campaign.pin.package.as_ref() != Some(pin) {
                return Err("PACKAGE_CAMPAIGN_PIN_DIFFERS".into());
            }
            crypto_scenario::bundle::binding::validate_increase_recipe(
                bundle.ir(),
                &campaign.pin,
                &candidate.recipe,
                candidate.kind,
            )
            .map_err(|e| format!("PACKAGE_RECIPE_BINDING:{e}"))?;
        }
        Ok(())
    }

    pub(crate) fn flush_readiness(&mut self, work: &mut StepWork) -> Result<(), KernelError> {
        for (_, record) in std::mem::take(&mut self.readiness) {
            let idle = record.readiness.inputs.reason().is_some_and(is_idle_refusal);
            if idle && !record.heartbeat {
                continue;
            }
            work.push(K::PackageEvaluated, self.at, &record)?;
        }
        Ok(())
    }
}
