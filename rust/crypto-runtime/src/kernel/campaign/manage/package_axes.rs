//! Actual pinned-thesis and common protection references. No parallel order or price model.
use crypto_campaign::manage::ManageInput;
use crypto_domain::bar::{BarRef, BarRefFields};
use crypto_domain::num::{Dur, Ts};
use crypto_domain::time::Tf;
use crypto_scenario::bundle::management_axis_conditions::{
    ManagementAxisFrame, ManagementMarkProof, PinnedAxisProof,
};
use crypto_scenario::bundle::management_conditions::ManagementConditionFrame;
use crypto_shadow::protection::{
    JudgeBasis, MinuteReadiness, ProtectionPolicy, assess_minute, evaluate_basis_breach,
};

use super::StepCampaign;
use crate::kernel::state::CampaignState;
use crate::kernel::symbol::SymbolLane;

pub(super) fn read_management_mark(
    lane: &SymbolLane<'_>,
    c: &CampaignState,
    open: Ts,
    at: Ts,
    policy: &ProtectionPolicy,
    selected: Option<JudgeBasis>,
) -> Option<ManagementMarkProof> {
    let minute = lane.marks.get(&open)?;
    if minute.open_time != open || !minute.is_well_formed() {
        return None;
    }
    let MinuteReadiness::Judgeable(basis) = assess_minute(Some(minute), open, at, policy).ok()?
    else {
        return None;
    };
    let basis = selected.unwrap_or(basis);
    let close = open.checked_add(Dur::MINUTE).ok()?;
    let line = c
        .protection_book
        .as_ref()?
        .lines()
        .entries()
        .iter()
        .rev()
        .find(|entry| entry.effective_from <= close)?;
    let available_at = match basis {
        JudgeBasis::MarkOfficial => minute.official?.received_at.max(close),
        _ => close,
    };
    if available_at > at {
        return None;
    }
    Some(ManagementMarkProof {
        minute: BarRef::try_from(BarRefFields {
            symbol: c.symbol,
            tf: Tf::M1,
            open_time: open,
            close_time: close,
        })
        .ok()?,
        source: basis.mark_source(),
        union_last: basis == JudgeBasis::ProtUnion,
        line: line.line,
        effective_from: line.effective_from,
        available_at,
        breached: evaluate_basis_breach(c.side, line.line.px, minute, basis).is_some(),
    })
}

/// A diagnostic of the common stop that already fired. Invalid package output cannot veto it.
pub(crate) fn record_package_emergency(
    state: &crate::kernel::state::DecisionState,
    lane: &SymbolLane<'_>,
    fill: &crypto_shadow::protection::ProtectionFill,
    at: Ts,
    policy: &ProtectionPolicy,
    work: &mut crate::kernel::StepWork,
) -> Result<(), crate::kernel::KernelError> {
    use crypto_scenario::bundle::management_axes::evaluate_emergency_axis;
    use crypto_scenario::bundle::management_axis_conditions::read_management_mark_condition;
    let c = state
        .campaigns
        .get(&fill.campaign_id)
        .ok_or_else(|| super::manage_error("emergency campaign"))?;
    let proof = read_management_mark(lane, c, fill.minute_open, at, policy, Some(fill.basis))
        .filter(|proof| proof.line == fill.stop && proof.breached);
    let result = (|| {
        let pin = c
            .pin
            .package
            .as_ref()
            .ok_or_else(|| super::manage_error("NO_PACKAGE_PIN"))?;
        if c.card.pin.package.as_ref() != Some(pin) {
            return Err(super::manage_error("emergency card package differs"));
        }
        let body = state
            .package_registry
            .fetch_pinned(pin)
            .map_err(super::manage_error)?;
        evaluate_emergency_axis(body.ir(), &c.pin, at, |_, condition| {
            read_management_mark_condition(proof, c.symbol, at, &condition.condition)
        })
        .map_err(super::manage_error)
    })();
    let (evaluation, refusal) = match result {
        Ok(evaluation) => (Some(evaluation), None),
        Err(error) => (None, Some(error.to_string())),
    };
    // Primitive/old records have no package. Their existing protection effect needs no extra trace.
    if c.pin.package.is_some() {
        work.push(
            crypto_domain::transition::DurableTransitionKind::PackageEvaluated,
            at,
            &serde_json::json!({"schema":"crypto.v3.package_emergency.v1", "at":at,
                "campaign_id":c.campaign_id, "package":c.pin.package, "recipe":c.pin.entry_recipe,
                "common_fill":fill.fill.intent_hash, "proof":proof,
                "evaluation":evaluation, "refusal":refusal}),
        )?;
    }
    Ok(())
}

impl StepCampaign<'_> {
    pub(super) fn build_management_axis_frame(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        input: &ManageInput,
        frame: ManagementConditionFrame,
        new_stf_trail_swing: Option<crypto_domain::num::Px>,
    ) -> ManagementAxisFrame {
        let close = c.stf.bar_open(self.at).ok();
        let closed_bar = close.and_then(|close| {
            let open = c.stf.bar_open(Ts(close.0.checked_sub(1)?)).ok()?;
            let bar = lane.bar_book().read_closed(c.stf, open, self.at)?.last()?;
            (bar.close_time().ok()? == close).then_some(())?;
            BarRef::try_from(BarRefFields {
                symbol: c.symbol,
                tf: c.stf,
                open_time: open,
                close_time: close,
            })
            .ok()
        });
        let thesis = c
            .thesis
            .as_ref()
            .filter(|thesis| {
                // Ownership only. The thesis is pinned to the live track at first fill
                // (`thesis::pin_thesis`); a card re-bound to a new TOUCH between posting and that
                // fill pins a band other than the sized geometry. Comparing the two bit for bit
                // left every required axis Unknown for the rest of the campaign (2026-10-14
                // pre-shadow review M-2). The thesis band is checked against its own track at
                // every snapshot (`pinned thesis geometry drift`).
                thesis.campaign_id == c.campaign_id
                    && thesis.card_kind == c.card.kind
                    && thesis.track.state.track_id == c.card.track_id
                    && thesis.pinned_episode.stf == c.stf
            })
            .map(|thesis| {
                let mut emissions = input.thesis.signals.clone();
                if let Some(death) = c.mgmt.package_thesis_death
                    && !emissions.contains(&death)
                {
                    emissions.push(death);
                }
                PinnedAxisProof {
                    campaign_id: c.campaign_id,
                    card_kind: c.card.kind,
                    track_id: thesis.track.state.track_id,
                    pinned_episode: thesis.pinned_episode,
                    current_episode: thesis.track.state.episode_id,
                    observed_at: thesis.track.progress.last_stf_close,
                    risk_active: thesis.risk_active,
                    touch: c.mgmt.package_pinned_touch,
                    close_break: c.mgmt.package_close_break,
                    break_void: c.mgmt.package_break_void,
                    emissions,
                }
            });
        let providers = lane.management_providers(c.stf);
        ManagementAxisFrame {
            context_evidence: lane.read_package_evidence(),
            frame,
            closed_bar,
            thesis,
            target: c.mgmt.package_target,
            mark: self.at.0.checked_sub(Dur::MINUTE.0).and_then(|open| {
                read_management_mark(
                    lane,
                    c,
                    Ts(open),
                    self.at,
                    &self.config.policies.protection,
                    None,
                )
            }),
            new_trail_swing: new_stf_trail_swing,
            stf_swing_observed: c
                .mgmt
                .package_stf_proof
                .as_ref()
                .is_some_and(|proof| proof.swing_observed),
            providers_at: providers.map(|(at, _)| at),
            providers: providers.map_or_else(Vec::new, |(_, records)| {
                records
                    .iter()
                    .filter(|record| record.card_side == c.side)
                    .cloned()
                    .collect()
            }),
        }
    }
}
