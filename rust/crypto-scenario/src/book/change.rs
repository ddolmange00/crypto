//! Step ⑧: campaign requests are validated and answered by the existing single revision writer.
//! The original entry geometry/pin remains intact; management targets and runner policy move.
use std::collections::BTreeSet;

use crypto_domain::campaign::{Campaign, CampaignLifecycle};
use crypto_domain::level::{LevelEvent, LevelEventKind};
use crypto_domain::num::stop_outward;
use crypto_domain::scenario::{
    ChangeAction, FirstTargetRef, RevisionCause, ScenarioChangeRequest, ScenarioRevisionKind,
    Targets,
};
use crypto_domain::symbol::Side;
use crypto_domain::trend::Alignment;
use crypto_map::policy::LsmPolicy;
use crypto_map::targets::select_targets;

use super::pricing::{compute_pricing, read_package_thresholds, view_anchor};
use super::{
    BookCard, BookError, RevisionRecord, ScenarioBook, StepContext, StepInput, StepOutput, StfStep,
    SymbolStep, input_error, validate_step,
};
use crate::cards::{build_card_targets, build_target_plan, policy::ScenarioPolicy};
use crate::risk_geometry::{entry_price_limit, room_gate};

impl ScenarioBook {
    /// One approved management proposal, after step ⑦ at the same closed barrier. A stale or
    /// duplicate request is refused without modifying the book; there is no inferred entry pin.
    pub fn apply_change_request(
        &mut self,
        input: &StepInput<'_>,
        campaign: &Campaign,
        request: &ScenarioChangeRequest,
        policy: &ScenarioPolicy,
        lsm: &LsmPolicy,
    ) -> Result<RevisionRecord, BookError> {
        policy.validate()?;
        validate_step(input)?;
        let id = request.entry_card_pin.card_id;
        let entry = self
            .cards
            .get(&id)
            .ok_or(input_error("management card is in the book"))?;
        validate_identity(self, entry, input, campaign, request)?;
        let symbol = input
            .symbols
            .iter()
            .find(|s| s.symbol == campaign.symbol)
            .ok_or(input_error("management symbol input is present"))?;
        let stf = symbol
            .stfs
            .iter()
            .find(|s| s.views.stf == entry.card.scenario_tf)
            .ok_or(input_error("management sTF input is present"))?;
        if stf.gapped || stf.late || stf.views.decision_at != input.decision_at {
            return Err(input_error(
                "management revision uses this confirmed, non-gapped sTF close",
            ));
        }
        if stf.views.views.iter().any(|view| {
            view.members
                .iter()
                .chain(std::iter::once(&view.anchor_member))
                .any(|member| member.available_at > input.decision_at)
        }) {
            return Err(input_error(
                "management map members are available by this decision",
            ));
        }
        let event = read_cause_event(entry, stf, input, request)?;
        validate_delta(entry, symbol, stf, campaign, request, event, lsm)?;
        let targets =
            select_management_targets(entry, symbol, stf, request, event, policy.anchor_rule)?;
        let alignment = request
            .requested_policy_delta
            .runner_alignment
            .unwrap_or(entry.card.alignment);
        let plan = build_target_plan(alignment, entry.card.rank, policy)?;
        let mut ctx = StepContext {
            input,
            policy,
            lsm,
            out: StepOutput::default(),
            evidence: &[],
            touched: BTreeSet::new(),
        };
        let gate = build_management_gate(entry, symbol, targets, alignment, &ctx)?;
        let kind = match request.action {
            ChangeAction::Promote => ScenarioRevisionKind::Promoted,
            ChangeAction::Replan => ScenarioRevisionKind::Revised,
        };
        let cause = RevisionCause::ChangeRequest {
            campaign_id: request.campaign_id,
            current_revision: request.current_revision,
        };
        self.record_revision(&mut ctx, id, kind, cause, |f| {
            f.targets = targets;
            f.alignment = alignment;
            f.net_room_r = gate.reading.net_room_r.unwrap_or_default();
        })?;
        let entry = self
            .cards
            .get_mut(&id)
            .ok_or(input_error("management writer retained this card"))?;
        entry.gate = gate;
        entry.target_plan = plan;
        entry.management_changed_at = Some(input.decision_at);
        ctx.out
            .revisions
            .pop()
            .ok_or(input_error("management answer contains its revision"))
    }
}

fn validate_identity(
    book: &ScenarioBook,
    entry: &BookCard,
    input: &StepInput<'_>,
    campaign: &Campaign,
    request: &ScenarioChangeRequest,
) -> Result<(), BookError> {
    let pin = &campaign.entry_card_pin;
    let card = &entry.card;
    if book.last_step != Some(input.decision_at) {
        return Err(input_error(
            "management follows the book step at this barrier",
        ));
    }
    if entry.management_changed_at == Some(input.decision_at) {
        return Err(input_error(
            "ORDER_AMBIGUOUS: one management revision per card and barrier",
        ));
    }
    if request.campaign_id != campaign.campaign_id
        || request.entry_card_pin != *pin
        || card.card_id != pin.card_id
        || card.symbol != campaign.symbol
        || card.side != campaign.side
    {
        return Err(input_error(
            "management request matches the exact campaign and entry pin",
        ));
    }
    if request.current_revision != campaign.current_management_scenario_revision
        || card.revision != request.current_revision
    {
        return Err(input_error(
            "management revision CAS matches the current book and campaign",
        ));
    }
    if card.pin.package != pin.package
        || card.pin.recipe_versions != pin.recipe_versions
        || card.pin.config_hash != pin.config_hash
    {
        return Err(input_error(
            "management card retains the entry package, recipes and config",
        ));
    }
    if !entry.is_open()
        || entry.filled.is_empty()
        || !matches!(
            campaign.lifecycle,
            CampaignLifecycle::Open | CampaignLifecycle::Reducing
        )
        || campaign.layers.is_empty()
    {
        return Err(input_error(
            "management revision belongs to a filled, open campaign/card",
        ));
    }
    Ok(())
}

fn read_cause_event<'a>(
    entry: &BookCard,
    stf: &'a StfStep<'_>,
    input: &StepInput<'_>,
    request: &ScenarioChangeRequest,
) -> Result<Option<&'a LevelEvent>, BookError> {
    match request.cause {
        RevisionCause::LevelEvent(key) => {
            let event = stf
                .events
                .iter()
                .find(|event| event.idempotency_key() == key)
                .ok_or(input_error(
                    "management cause is an actual event of this step",
                ))?;
            let matches_target = match entry.card.targets.t1 {
                FirstTargetRef::View { view_id } => event.view_id == view_id,
                FirstTargetRef::ApproachOrigin { .. } => false,
            };
            if !matches_target
                || event.available_at > input.decision_at
                || event.gapped
                || !matches!(
                    event.kind,
                    LevelEventKind::Accept | LevelEventKind::LevelExpire
                )
            {
                return Err(input_error(
                    "management event belongs to the current T and is available",
                ));
            }
            Ok(Some(event))
        }
        RevisionCause::MapRevision { map_revision }
            if request.action == ChangeAction::Replan && map_revision == input.map_revision =>
        {
            Ok(None)
        }
        _ => Err(input_error(
            "management cause is T ACCEPT/EXPIRE or this map revision",
        )),
    }
}

fn validate_delta(
    entry: &BookCard,
    symbol: &SymbolStep<'_>,
    stf: &StfStep<'_>,
    campaign: &Campaign,
    request: &ScenarioChangeRequest,
    event: Option<&LevelEvent>,
    lsm: &LsmPolicy,
) -> Result<(), BookError> {
    let delta = request.requested_policy_delta;
    match request.action {
        ChangeAction::Replan => {
            if delta.runner_alignment.is_some()
                || delta.pyramid_allowed.is_some()
                || delta.close_stop_floor.is_some()
                || delta.target_view.is_none()
            {
                return Err(input_error("REPLAN changes only its target"));
            }
        }
        ChangeAction::Promote => {
            let accept = event
                .filter(|e| e.kind == LevelEventKind::Accept)
                .ok_or(input_error("PROMOTE is caused by T ACCEPT"))?;
            if entry.card.alignment != Alignment::Neutral
                || campaign.htf_reversal_latch
                || !campaign.promotion_history.is_empty()
                || delta.runner_alignment != Some(Alignment::With)
                || delta.pyramid_allowed != Some(true)
            {
                return Err(input_error(
                    "PROMOTE preserves the eligible NEUTRAL runner policy contract",
                ));
            }
            let view = stf
                .views
                .read_view(accept.view_id)
                .ok_or(input_error("accepted target is in the current map"))?;
            let anchor = view_anchor(view, symbol.tick, lsm)?;
            let raw = match campaign.side {
                Side::Long => anchor.lo.checked_sub(anchor.eps)?,
                Side::Short => anchor.hi.checked_add(anchor.eps)?,
            };
            if delta.close_stop_floor != Some(stop_outward(raw, symbol.tick, campaign.side)?) {
                return Err(input_error(
                    "PROMOTE floor is the accepted target boundary minus/plus epsilon",
                ));
            }
        }
    }
    Ok(())
}

fn select_management_targets(
    entry: &BookCard,
    symbol: &SymbolStep<'_>,
    stf: &StfStep<'_>,
    request: &ScenarioChangeRequest,
    event: Option<&LevelEvent>,
    rule: crypto_map::targets::AnchorRule,
) -> Result<Targets, BookError> {
    let Some(wanted) = request.requested_policy_delta.target_view else {
        return Ok(entry.card.targets);
    };
    let accept = event.filter(|e| e.kind == LevelEventKind::Accept);
    let mut anchor = accept.map_or(entry.card.view_id, |e| e.view_id);
    // A blocking view the step's close has already left is passed, not skipped: the target walks
    // past it (T ACCEPT and R17 alike; the kernel's `walk_passed_views`). 2026-10-14 independent
    // review S2 — a multi-level breakout left the target on a level price had left, and R17
    // regressed to one. Bounded by the view count.
    for _ in 0..=stf.views.views.len() {
        // Management promotes the runner toward the strong structure: the next blocking view (D-51
        // keeps the scalp T1 at creation and repricing only).
        let selected = select_targets(
            stf.views,
            anchor,
            entry.card.kind,
            None,
            stf.leg,
            rule,
            crypto_map::targets::TargetRule::NextBlocking,
        )?;
        let near = stop_outward(selected.t1_near, symbol.tick, entry.card.side)?;
        let targets = build_card_targets(&selected, near);
        let FirstTargetRef::View { view_id } = targets.t1 else {
            break;
        };
        if view_id == wanted {
            return Ok(targets);
        }
        let passed = stf
            .views
            .read_view(view_id)
            .is_some_and(|entry_view| match entry.card.side {
                Side::Long => stf.last_px > entry_view.view.hi,
                Side::Short => stf.last_px < entry_view.view.lo,
            });
        if !passed {
            break;
        }
        anchor = view_id;
    }
    Err(input_error(
        "management target is the nearest blocking view, never a skipped level",
    ))
}

fn build_management_gate(
    entry: &BookCard,
    symbol: &SymbolStep<'_>,
    targets: Targets,
    alignment: Alignment,
    ctx: &StepContext<'_, '_>,
) -> Result<crate::room_gate::CardGate, BookError> {
    let mut card = entry.card.clone().into_fields();
    card.alignment = alignment;
    let card = crypto_domain::scenario::ScenarioCard::try_from(card)?;
    let pricing = compute_pricing(symbol, card.side, card.scenario_tf, ctx.policy)?.ok_or(
        input_error("management target repricing has eligible cost inputs"),
    )?;
    let thresholds = read_package_thresholds(ctx, &card)?;
    let mut gate = entry.gate;
    gate.t1_near = targets.t1_near;
    gate.reading = room_gate(
        card.side,
        gate.reference_px,
        card.emergency_px,
        targets.t1_near,
        &pricing.terms,
        thresholds,
    )?;
    let limit = entry_price_limit(
        card.side,
        targets.t1_near,
        card.emergency_px,
        &pricing.terms,
        thresholds,
        symbol.tick,
    )?;
    gate.order_limit = match card.side {
        Side::Long => gate.reference_px.min(limit),
        Side::Short => gate.reference_px.max(limit),
    };
    Ok(gate)
}
