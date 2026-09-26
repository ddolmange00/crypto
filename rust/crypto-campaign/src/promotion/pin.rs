//! Entry pin vs the current scenario revision (STRATEGY §6 MGMT-06 "캠페인은 `entry_card_pin`(진입
//! 당시 영구 불변)과 `current_management_scenario_revision`(명시적 revision만 변경)을 분리 저장";
//! ARCHITECTURE §5-10 포지션 pin; §15 D15 "카드 pin{map_revision, recipe versions, config_hash} ≠
//! current = 미체결 단계 취소, 보유 캠페인은 원 규칙 보존 + 재평가"; T07). No IO.
//!
//! The campaign's rules (thesis line, emergency line, pair geometry, recipe versions, config) are
//! the entry pin's, always. When the card has moved on — a revision the campaign did not ask for,
//! or a new map revision / recipe set / config under the card — the campaign keeps those rules,
//! cancels the entry card's unfilled stages and re-evaluates current validity against the current
//! revision (thesis health: room re-check → THESIS_DEGRADE, MGMT-00). Fingerprint grades
//! (config-only vs engine/schema/campaign_policy, T89) are `checkpoint`'s, not repeated here.
//!
//! Decision (canon silent): the revision axis compares the card's current revision with the
//! campaign's `current_management_scenario_revision`, not with the pinned entry revision — a
//! revision the campaign itself obtained (PROMOTE, REPLAN) is not drift.
use std::collections::BTreeSet;

use crypto_domain::campaign::{Campaign, CampaignPin};
use crypto_domain::ids::{CardId, Revision};
use crypto_domain::scenario::{CardPin, ScenarioCard};

use super::PromotionError;

/// The current card as the book holds it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CurrentCardRef<'a> {
    pub card_id: CardId,
    pub revision: Revision,
    pub pin: &'a CardPin,
}

impl<'a> From<&'a ScenarioCard> for CurrentCardRef<'a> {
    fn from(card: &'a ScenarioCard) -> Self {
        CurrentCardRef {
            card_id: card.card_id,
            revision: card.revision,
            pin: &card.pin,
        }
    }
}

/// What differs between the campaign's view and the current card.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum PinAxis {
    /// Card revision ≠ `current_management_scenario_revision`.
    ManagementRevision,
    MapRevision,
    RecipeVersions,
    ConfigHash,
}

/// How the campaign is managed against the current card (T07).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ManagementBasis<'a> {
    /// The rules: the entry pin, never the current card (원 규칙 보존).
    pub rules: &'a CampaignPin,
    pub drift: BTreeSet<PinAxis>,
    /// Current revision to re-evaluate validity against (현재 유효성 재평가); `None` without drift.
    pub revalidate_against: Option<Revision>,
    /// The entry card's unfilled stages are cancelled (D15).
    pub cancel_unfilled_stages: bool,
}

/// T07: rules from the entry pin; drift → re-evaluate and cancel unfilled stages.
pub fn assess_management_basis<'a>(
    campaign: &'a Campaign,
    current: CurrentCardRef<'_>,
) -> Result<ManagementBasis<'a>, PromotionError> {
    let pin = &campaign.entry_card_pin;
    if current.card_id != pin.card_id {
        return Err(PromotionError::ForeignCard(current.card_id));
    }
    let mut drift = BTreeSet::new();
    let mut mark = |differs: bool, axis| {
        if differs {
            drift.insert(axis);
        }
    };
    mark(
        current.revision != campaign.current_management_scenario_revision,
        PinAxis::ManagementRevision,
    );
    mark(
        current.pin.map_revision != pin.map_revision,
        PinAxis::MapRevision,
    );
    mark(
        current.pin.recipe_versions != pin.recipe_versions,
        PinAxis::RecipeVersions,
    );
    mark(
        current.pin.config_hash != pin.config_hash,
        PinAxis::ConfigHash,
    );
    let drifted = !drift.is_empty();
    Ok(ManagementBasis {
        rules: pin,
        drift,
        revalidate_against: drifted.then_some(current.revision),
        cancel_unfilled_stages: drifted,
    })
}
