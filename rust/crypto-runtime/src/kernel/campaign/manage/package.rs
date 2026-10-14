//! The pinned entry owner's optional management programs consume actual cached map/bar facts.
use crypto_campaign::manage::ManageInput;
use crypto_campaign::pyramid::PyramidTrigger;
use crypto_domain::bar::{BarRef, BarRefFields};
use crypto_domain::ids::{CampaignId, RecipeVersion};
use crypto_domain::num::Ts;
use crypto_domain::strategy_activation::PackagePin;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_map::alignment::{MapFrame, apply_btc_context, evaluate_alignment};
use crypto_scenario::bundle::facts::{FactSnapshot, Observation};
use crypto_scenario::bundle::management::{
    ManagementPermissions, ManagementProgramEvaluation, evaluate_management_programs,
};
use crypto_scenario::bundle::management_axes::{
    ManagementAxesEvaluation, evaluate_management_axes,
};
use crypto_scenario::bundle::management_axis_conditions::ManagementAxisFrame;
use crypto_scenario::bundle::management_conditions::{ManagementConditionFrame, PullbackProof};
use serde::Serialize;

use super::{StepCampaign, manage_error};
use crate::kernel::state::{CampaignState, DecisionState, PackageStfProof};
use crate::kernel::symbol::SymbolLane;
use crate::kernel::{KernelError, StepWork};

#[derive(Debug, Serialize)]
struct PackageManagementRecord {
    schema: &'static str,
    at: Ts,
    campaign_id: CampaignId,
    package: Option<Box<PackagePin>>,
    recipe: Option<RecipeVersion>,
    frame: ManagementAxisFrame,
    evaluation: Option<ManagementProgramEvaluation>,
    axes: Option<ManagementAxesEvaluation>,
    permissions: ManagementPermissions,
    refusal: Option<String>,
}

fn read_bar_ref(lane: &SymbolLane<'_>, c: &CampaignState, at: Ts) -> Option<BarRef> {
    let open = c.stf.bar_open(Ts(at.0.checked_sub(1)?)).ok()?;
    let bar = lane.bar_book().read_closed(c.stf, open, at)?.last()?;
    (bar.open_time == open && bar.close_time().ok() == Some(at)).then_some(())?;
    BarRef::try_from(BarRefFields {
        symbol: c.symbol,
        tf: c.stf,
        open_time: open,
        close_time: at,
    })
    .ok()
}

impl StepCampaign<'_> {
    fn record_package_stf_proof(
        &self,
        lane: &SymbolLane<'_>,
        c: &mut CampaignState,
        memo: &super::input::EvalMemo,
    ) {
        if c.pin.package.is_none()
            || c.mgmt.package_stf_proof.as_ref().is_some_and(|proof| {
                proof.bar.symbol != c.symbol
                    || proof.bar.tf != c.stf
                    || proof.bar.close_time > self.at
                    || c.opened_at
                        .is_none_or(|opened| proof.bar.close_time <= opened)
                    || c.stf
                        .bar_close(proof.bar.close_time)
                        .map_or(true, |end| self.at >= end)
            })
        {
            c.mgmt.package_stf_proof = None;
        }
        if !memo.stf_close || c.pin.package.is_none() {
            return;
        }
        // A missing/gapped close cannot leave the prior close's proof active.
        c.mgmt.package_stf_proof = None;
        let Some(bar) = read_bar_ref(lane, c, self.at)
            .filter(|bar| c.opened_at.is_some_and(|opened| bar.close_time > opened))
        else {
            return;
        };
        let pullback = memo.pullback_trigger.as_ref().and_then(|trigger| {
            let PyramidTrigger::PullbackResume {
                pullback_swing: Some(pullback),
                internal_swing: Some(internal),
                close,
            } = trigger
            else {
                return None;
            };
            Some(PullbackProof {
                pullback: read_bar_ref(lane, c, pullback.available_at)?,
                internal: read_bar_ref(lane, c, internal.available_at)?,
                internal_px: internal.px,
                close: *close,
            })
        });
        c.mgmt.package_stf_proof = Some(PackageStfProof {
            bar,
            swing_observed: memo.stf_swing_observed,
            new_trail_swing: memo.new_stf_trail_swing,
            pullback,
        });
    }

    fn build_management_frame(&self, c: &CampaignState) -> ManagementConditionFrame {
        ManagementConditionFrame {
            symbol: c.symbol,
            side: c.side,
            stf: c.stf,
            opened_at: c.opened_at.unwrap_or(self.at),
            decision_at: self.at,
            bar: c.mgmt.package_stf_proof.as_ref().map(|proof| proof.bar),
            pullback: c
                .mgmt
                .package_stf_proof
                .as_ref()
                .and_then(|proof| proof.pullback.clone()),
        }
    }

    fn evaluate_package_management(
        &self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        frame: &ManagementAxisFrame,
    ) -> Result<(ManagementProgramEvaluation, ManagementAxesEvaluation), KernelError> {
        let pin = c
            .pin
            .package
            .as_ref()
            .ok_or_else(|| manage_error("NO_PACKAGE_PIN"))?;
        if c.card.pin.package.as_ref() != Some(pin) {
            return Err(manage_error("management card package differs"));
        }
        let body = state
            .package_registry
            .fetch_pinned(pin)
            .map_err(manage_error)?;
        let lanes = lane.lanes();
        let trends: Vec<_> = lanes.iter().filter_map(|lane| lane.trend).collect();
        let current = lanes.iter().find(|lane| lane.stf == c.stf);
        let alignment = current.and_then(|lane| lane.trend).and_then(|observed| {
            let trend = observed.value.filter(|trend| trend.tf == observed.tf)?;
            Some(Observation {
                value: apply_btc_context(
                    evaluate_alignment(
                        c.side,
                        &MapFrame {
                            map_bias: trend.map_bias,
                            map_bias_source: trend.map_bias_source,
                            flow: trend.flow,
                        },
                    ),
                    c.side,
                    c.symbol,
                    c.stf,
                    self.at,
                    self.btc,
                ),
                available_at: observed.available_at,
                valid_until: Some(observed.valid_until),
            })
        });
        let grade = current.and_then(|lane| lane.views).and_then(|views| {
            views.read_view(c.entry_view).map(|view| Observation {
                value: view.view.grade,
                available_at: views.decision_at,
                valid_until: None,
            })
        });
        let (_, caps) = lane.step_costs(self.at)?;
        let facts = FactSnapshot {
            context_evidence: frame.context_evidence.map(|e| (e, c.side)),
            trends: &trends,
            capabilities: Some(&caps),
            alignment,
            grade,
            variant: Some(Observation {
                value: c.card.variant,
                available_at: c.card.revised_at,
                valid_until: None,
            }),
            ..FactSnapshot::default()
        };
        let programs = evaluate_management_programs(
            body.ir(),
            &c.pin,
            self.at,
            |fact| facts.read(fact, self.at),
            |resolved| frame.read_program(&resolved.condition),
        )
        .map_err(manage_error)?;
        let axes = evaluate_management_axes(body.ir(), &c.pin, self.at, |axis, resolved| {
            frame.read(axis, &resolved.condition)
        })
        .map_err(manage_error)?;
        Ok((programs, axes))
    }

    pub(super) fn apply_package_management_input(
        &self,
        state: &mut DecisionState,
        lane: &SymbolLane<'_>,
        memo: &super::input::EvalMemo,
        input: &mut ManageInput,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        let c = state
            .campaigns
            .get_mut(&input.campaign_id)
            .ok_or_else(|| manage_error("campaign"))?;
        self.record_package_stf_proof(lane, c, memo);
        let c = state
            .campaigns
            .get(&input.campaign_id)
            .ok_or_else(|| manage_error("campaign"))?;
        let frame = self.build_management_frame(c);
        let frame = self.build_management_axis_frame(
            lane,
            c,
            input,
            frame,
            c.mgmt
                .package_stf_proof
                .as_ref()
                .and_then(|proof| proof.new_trail_swing),
        );
        let result = self.evaluate_package_management(state, lane, c, &frame);
        let (evaluation, axes, refusal) = match result {
            Ok((evaluation, axes)) => (Some(evaluation), Some(axes), None),
            Err(error) => (None, None, Some(error.to_string())),
        };
        input.permissions = evaluation
            .as_ref()
            .map_or(ManagementPermissions::DENIED, |v| v.permissions);
        // Corrupt/missing ownership cannot drive optional actions; preserve the common reducer,
        // including cancellation, protection and exits, rather than failing its whole step.
        let axis_gates = axes.as_ref().map(ManagementAxesEvaluation::gates);
        input.gates.package_add_blocked = axis_gates.is_some_and(|g| g.add_blocked);
        input.gates.package_unavailable =
            refusal.is_some() || axis_gates.is_some_and(|g| g.required_unknown);
        // M-3: before the first card-sTF close after the fill the required axes cannot be known
        // yet; that wait is counted apart from a real gap.
        let first_close = c.opened_at.and_then(|opened| {
            let interval = c.stf.fixed_interval()?;
            Some(crypto_domain::num::Ts(
                (opened.0.div_euclid(interval.0) + 1) * interval.0,
            ))
        });
        input.gates.package_awaiting = refusal.is_none()
            && axis_gates.is_some_and(|g| g.required_unknown)
            && first_close.is_some_and(|close| self.at < close);
        if input.gates.package_add_blocked || input.gates.package_unavailable {
            input.permissions.build = false;
            input.permissions.pyramid_accept = false;
            input.permissions.pyramid_pullback = false;
            input.permissions.promote = false;
        }
        if axis_gates.is_none_or(|g| !g.continuation) {
            input.permissions.pyramid_accept = false;
            input.permissions.pyramid_pullback = false;
        }
        let changed = c.mgmt.package_permissions != Some(input.permissions)
            || c.mgmt.package_refusal != refusal
            || c.mgmt.package_axis_gates != axis_gates;
        let record = PackageManagementRecord {
            schema: "crypto.v3.package_management.v3",
            at: self.at,
            campaign_id: c.campaign_id,
            package: c.pin.package.clone(),
            recipe: c.pin.entry_recipe.clone(),
            frame,
            evaluation,
            axes,
            permissions: input.permissions,
            refusal,
        };
        // First/changed permission or the actual sTF evaluation; no identical trace snapshot per tick.
        if changed || memo.stf_close {
            work.push(K::PackageEvaluated, self.at, &record)?;
        }
        let c = state
            .campaigns
            .get_mut(&input.campaign_id)
            .ok_or_else(|| manage_error("campaign"))?;
        c.mgmt.package_permissions = Some(input.permissions);
        c.mgmt.package_axis_gates = axis_gates;
        c.mgmt.package_refusal = record.refusal;
        Ok(())
    }
}
