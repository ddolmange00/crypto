//! Entry: D-61 (⚠-1) in-symbol conflict resolution at entry selection (STRATEGY SC-CORE 「심볼 안
//! 충돌 해소」 S:700~716 · D-27; `crypto_scenario::arbitrate`). A card whose verdict is DENY
//! (`OPPOSITE_CAMPAIGN_OPEN`, `T1_ZONE_OWNED`) or ABSORB posts no increase stage in this step; the
//! funnel names the verdict (`ARBITRATION_<KIND>`). The trigger is not consumed, so the card is
//! evaluated again once the conflict is gone.
//!
//! Decision (canon silent): the book arbitrates only the cards created or TRIGGERED in its step,
//! against the previous step's campaign views (T137), so a card denied at creation could post a
//! later stage once nobody re-reads that verdict. Entry selection therefore re-runs the same pure
//! `arbitrate_symbol` over every open card of the symbol against the current campaign views (after
//! ⑥ protection and fills): the verdict holds at the moment the risk would increase.
use std::collections::BTreeMap;

use crypto_domain::campaign::CampaignView;
use crypto_domain::ids::CardId;
use crypto_domain::scenario::ScenarioCard;
use crypto_domain::symbol::Symbol;
use crypto_scenario::arbitrate::{
    ArbitrationDecision, CampaignContext, DenyReason, EntryCardFacts, arbitrate_symbol,
};

use super::campaign_error;
use crate::kernel::KernelError;
use crate::kernel::campaign::StepCampaign;
use crate::kernel::state::DecisionState;
use crate::kernel::symbol::SymbolLane;

impl StepCampaign<'_> {
    /// Funnel reason per open card of `lane` that arbitration refuses (module doc); admitted
    /// cards are absent.
    pub(crate) fn build_arbitration_refusals(
        &self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        views: &BTreeMap<Symbol, Vec<CampaignView>>,
    ) -> Result<BTreeMap<CardId, &'static str>, KernelError> {
        let book = lane.book();
        let mut cards = Vec::new();
        for card_id in book.read_open_card_ids() {
            if let Some(context) = book.read_card(card_id).map_err(campaign_error)? {
                cards.push(context.card);
            }
        }
        let symbol_views = views.get(&lane.symbol()).map_or(&[][..], Vec::as_slice);
        Ok(evaluate_arbitration_refusals(&cards, state, symbol_views))
    }
}

/// The pure core of [`StepCampaign::build_arbitration_refusals`]: `arbitrate_symbol` over `cards`
/// against the symbol's campaign `views` (entry facts from the state's pinned entry cards), as the
/// funnel reason per refused card.
pub fn evaluate_arbitration_refusals(
    cards: &[&ScenarioCard],
    state: &DecisionState,
    views: &[CampaignView],
) -> BTreeMap<CardId, &'static str> {
    let contexts: Vec<CampaignContext<'_>> = views
        .iter()
        .map(|view| CampaignContext {
            view,
            entry: state
                .campaigns
                .get(&view.campaign_id)
                .map(|c| EntryCardFacts {
                    stf: c.card.scenario_tf,
                    branch: c.card.branch(),
                }),
        })
        .collect();
    arbitrate_symbol(cards, &contexts)
        .into_iter()
        .filter_map(|verdict| {
            let reason = match verdict.decision {
                ArbitrationDecision::Admit => return None,
                ArbitrationDecision::Deny(DenyReason::OppositeCampaignOpen) => {
                    "ARBITRATION_OPPOSITE_CAMPAIGN_OPEN"
                }
                ArbitrationDecision::Deny(DenyReason::T1ZoneOwned) => {
                    "ARBITRATION_T1_ZONE_OWNED"
                }
                ArbitrationDecision::Absorb { .. } => "ARBITRATION_ABSORB",
            };
            Some((verdict.card_id, reason))
        })
        .collect()
}
