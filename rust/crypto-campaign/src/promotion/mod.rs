//! PROMOTE / REPLAN requests, the explicit management revision, the entry pin and the LLM fallback
//! hold (PLAN I30 C70-06; STRATEGY §6 MGMT-01 R14 · R17 ·
//! MGMT-06; ARCHITECTURE §1-3 "승격 요청" · §2 `Campaign` · `ScenarioChangeRequest` ·
//! `ScenarioRevision` rows; T07 T35 T90 T91 T106). No IO.
//!
//! The campaign never writes a scenario revision. It asks with a [`ScenarioChangeRequest`]
//! (campaign → runtime → scenario reducer); the reducer, the single writer, answers with a
//! [`ScenarioRevision`] whose cause names the request, and only then does
//! [`apply_scenario_revision`] move `current_management_scenario_revision`. `entry_card_pin`,
//! `R0_plan`, realized PnL and `campaign_id` are never touched here (MGMT-06).
//!
//! PROMOTE ⇔ current T episode ACCEPT ∧ entry alignment NEUTRAL (RANGE-sourced cards are NEUTRAL,
//! STATE-04) ∧ alignment at this sTF close = WITH ∧ runner > 0 ∧ ¬R7 latch ([`evaluate_promotion`]).
//! AGAINST never promotes (T90): its T is fully resting and the rule lists NEUTRAL only.
//!
//! Decisions (canon silent):
//! - A campaign promotes once: after the first PROMOTED revision the runner policy is already WITH
//!   and PYRAMID allowed, so a later ACCEPT is REPLAN only ([`PromoteBlock::AlreadyPromoted`]).
//! - At a T ACCEPT the MGMT-02 NEUTRAL cell is "같음 + PROMOTE 검사": the REPLAN target move and the
//!   PROMOTE policy change go in one request (`next_target`), so the evaluation stays one decision
//!   and the reducer writes one PROMOTED revision.
//! - The answer revises the entry card (lead decision 2026-09-26, the same card identity as
//!   `pin::assess_management_basis`): `revision.card_id` must be `entry_card_pin.card_id`, besides
//!   the cause (campaign id + requested revision) and the revision CAS (`from` = current
//!   management revision).
//! - `S := max(S, T.lo − ε)` (long; short `min(S, T.hi + ε)`) is applied on the accepted revision
//!   with the `S_close` no-retreat CAS; a floor that would not raise S leaves it unchanged.
mod llm_fallback;
mod pin;

use std::collections::BTreeSet;

use crypto_domain::campaign::{Campaign, PromotionRecord, TEvent};
use crypto_domain::error::ContractError;
use crypto_domain::ids::ViewId;
use crypto_domain::level::{LevelEventKey, LevelEventKind};
use crypto_domain::num::{NumError, Px, Qty, Ts, stop_outward};
use crypto_domain::scenario::{
    ChangeAction, PolicyDelta, RevisionCause, ScenarioChangeRequest, ScenarioRevision,
    ScenarioRevisionKind, ZoneBand,
};
use crypto_domain::shadow::NoRetreatError;
use crypto_domain::symbol::Side;
use crypto_domain::trend::Alignment;

pub use llm_fallback::{
    FallbackHold, FallbackOutcome, LlmFallbackPolicy, evaluate_llm_fallback, is_new_risk_held,
    read_core_symbol,
};
pub use pin::{CurrentCardRef, ManagementBasis, PinAxis, assess_management_basis};

/// Inputs of the PROMOTE rule at one evaluation.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PromotionFacts {
    /// T event of this evaluation (MGMT-00 T 사건).
    pub t_event: TEvent,
    /// Alignment of the entry card (pinned at entry).
    pub entry_alignment: Alignment,
    /// Alignment at this sTF close, D1 close included (STATE-04).
    pub current_alignment: Alignment,
    /// Runner quantity still held (MGMT-02 러너 잔존분).
    pub runner_qty: Qty,
}

/// One failed PROMOTE condition.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum PromoteBlock {
    /// T event is not ACCEPT.
    NotAccept,
    /// AGAINST entry: never a PROMOTE (T90).
    AgainstEntry,
    /// WITH entry: already on the WITH runner policy.
    EntryAlreadyWith,
    /// Alignment at this close is not WITH.
    NotWithNow,
    /// No runner left (TACTICAL only).
    NoRunner,
    /// MGMT-01 R7 latch.
    HtfReversalLatch,
    /// The campaign was promoted before (module decision).
    AlreadyPromoted,
}

/// Misuse or refusal of a request or revision.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum PromotionError {
    #[error("PROMOTE not eligible: {0:?}")]
    NotEligible(BTreeSet<PromoteBlock>),
    #[error("the cause must be the T ACCEPT LevelEvent")]
    CauseNotAccept,
    #[error("request or revision belongs to another campaign")]
    CampaignMismatch,
    #[error("request pin differs from the campaign's entry_card_pin (the pin is immutable)")]
    PinMismatch,
    #[error("revision cause does not name this request")]
    NotRequested,
    #[error("revision from {from:?} is not the current management revision {current:?}")]
    StaleRevision {
        from: crypto_domain::ids::Revision,
        current: crypto_domain::ids::Revision,
    },
    #[error("revision kind {kind:?} does not answer {action:?}")]
    KindMismatch {
        kind: ScenarioRevisionKind,
        action: ChangeAction,
    },
    #[error("card {0:?} is not this campaign's entry card")]
    ForeignCard(crypto_domain::ids::CardId),
    #[error(transparent)]
    NoRetreat(#[from] NoRetreatError),
    #[error(transparent)]
    Contract(#[from] ContractError),
    #[error(transparent)]
    Num(#[from] NumError),
}

/// Every failed PROMOTE condition of `campaign` (empty = eligible).
pub fn evaluate_promotion(campaign: &Campaign, facts: &PromotionFacts) -> BTreeSet<PromoteBlock> {
    let mut blocks = BTreeSet::new();
    let mut block = |failed: bool, reason| {
        if failed {
            blocks.insert(reason);
        }
    };
    block(facts.t_event != TEvent::Accept, PromoteBlock::NotAccept);
    block(
        facts.entry_alignment == Alignment::Against,
        PromoteBlock::AgainstEntry,
    );
    block(
        facts.entry_alignment == Alignment::With,
        PromoteBlock::EntryAlreadyWith,
    );
    block(
        facts.current_alignment != Alignment::With,
        PromoteBlock::NotWithNow,
    );
    block(facts.runner_qty.0 <= 0, PromoteBlock::NoRunner);
    block(campaign.htf_reversal_latch, PromoteBlock::HtfReversalLatch);
    block(
        !campaign.promotion_history.is_empty(),
        PromoteBlock::AlreadyPromoted,
    );
    blocks
}

/// `T.lo − ε` (long) / `T.hi + ε` (short), aligned outward to the tick (MGMT-05 ACCEPT · PROMOTE).
pub fn compute_accept_stop_floor(
    side: Side,
    target: ZoneBand,
    eps: Px,
    tick: Px,
) -> Result<Px, NumError> {
    let raw = match side {
        Side::Long => target.lo.checked_sub(eps)?,
        Side::Short => target.hi.checked_add(eps)?,
    };
    stop_outward(raw, tick, side)
}

fn build_request(
    campaign: &Campaign,
    action: ChangeAction,
    cause: RevisionCause,
    delta: PolicyDelta,
) -> ScenarioChangeRequest {
    ScenarioChangeRequest {
        campaign_id: campaign.campaign_id,
        entry_card_pin: campaign.entry_card_pin.clone(),
        current_revision: campaign.current_management_scenario_revision,
        action,
        cause,
        requested_policy_delta: delta,
    }
}

/// R14 `ScenarioChangeRequest(PROMOTE)`: runner policy WITH, PYRAMID allowed, `S` floor
/// `T.lo − ε`; `next_target` folds the same ACCEPT's REPLAN in (module decision).
pub fn build_promote_request(
    campaign: &Campaign,
    facts: &PromotionFacts,
    accept: LevelEventKey,
    close_stop_floor: Px,
    next_target: Option<ViewId>,
) -> Result<ScenarioChangeRequest, PromotionError> {
    let blocks = evaluate_promotion(campaign, facts);
    if !blocks.is_empty() {
        return Err(PromotionError::NotEligible(blocks));
    }
    if accept.kind != LevelEventKind::Accept {
        return Err(PromotionError::CauseNotAccept);
    }
    Ok(build_request(
        campaign,
        ChangeAction::Promote,
        RevisionCause::LevelEvent(accept),
        PolicyDelta {
            runner_alignment: Some(Alignment::With),
            pyramid_allowed: Some(true),
            target_view: next_target,
            close_stop_floor: Some(close_stop_floor),
        },
    ))
}

/// R17 `ScenarioChangeRequest(REPLAN)`: T := next blocking view, protection unchanged. Whether R17
/// fires (T EXPIRE ∨ new blocking between the entry band and T) is `manage_decide`'s row.
pub fn build_replan_request(
    campaign: &Campaign,
    cause: RevisionCause,
    next_target: ViewId,
) -> ScenarioChangeRequest {
    build_request(
        campaign,
        ChangeAction::Replan,
        cause,
        PolicyDelta {
            runner_alignment: None,
            pyramid_allowed: None,
            target_view: Some(next_target),
            close_stop_floor: None,
        },
    )
}

fn validate_answer(
    campaign: &Campaign,
    request: &ScenarioChangeRequest,
    revision: &ScenarioRevision,
) -> Result<(), PromotionError> {
    if request.campaign_id != campaign.campaign_id {
        return Err(PromotionError::CampaignMismatch);
    }
    if request.entry_card_pin != campaign.entry_card_pin {
        return Err(PromotionError::PinMismatch);
    }
    if revision.card_id != campaign.entry_card_pin.card_id {
        return Err(PromotionError::ForeignCard(revision.card_id));
    }
    let named = RevisionCause::ChangeRequest {
        campaign_id: request.campaign_id,
        current_revision: request.current_revision,
    };
    if revision.cause != named {
        return Err(PromotionError::NotRequested);
    }
    let current = campaign.current_management_scenario_revision;
    if revision.from != current || request.current_revision != current {
        return Err(PromotionError::StaleRevision {
            from: revision.from,
            current,
        });
    }
    let answers = match request.action {
        ChangeAction::Promote => revision.kind == ScenarioRevisionKind::Promoted,
        ChangeAction::Replan => matches!(
            revision.kind,
            ScenarioRevisionKind::Revised | ScenarioRevisionKind::Replaced
        ),
    };
    if !answers {
        return Err(PromotionError::KindMismatch {
            kind: revision.kind,
            action: request.action,
        });
    }
    Ok(())
}

/// Moves `current_management_scenario_revision` to the reducer's answer (the only way it moves),
/// records a PROMOTED revision in the history and applies the requested `S` floor (no retreat).
pub fn apply_scenario_revision(
    campaign: &Campaign,
    request: &ScenarioChangeRequest,
    revision: &ScenarioRevision,
    at: Ts,
) -> Result<Campaign, PromotionError> {
    validate_answer(campaign, request, revision)?;
    let mut fields = campaign.clone().into_fields();
    fields.current_management_scenario_revision = revision.to;
    if revision.kind == ScenarioRevisionKind::Promoted {
        fields.promotion_history.push(PromotionRecord {
            at,
            from_revision: revision.from,
            to_revision: revision.to,
        });
    }
    if let Some(floor) = request.requested_policy_delta.close_stop_floor {
        let protection = fields.protection;
        let raises = match protection.close_stop {
            None => true,
            Some(line) => match protection.side {
                Side::Long => floor > line.px,
                Side::Short => floor < line.px,
            },
        };
        if raises {
            let version = protection.close_stop.map_or(0, |line| line.version);
            fields.protection = protection.ratchet_close_stop(floor, version)?;
        }
    }
    Ok(Campaign::try_from(fields)?)
}
