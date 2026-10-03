//! Pinned recipe/stage evaluation before intent consumption; management readiness stays separate.
use crypto_domain::num::{Dur, Ts};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_map::alignment::{MapFrame, apply_btc_context, evaluate_alignment};
use crypto_scenario::bundle::candidates::{CandidateRequest, evaluate_candidates};
use crypto_scenario::bundle::entry::{
    EntryProgramEvaluation, PackageCandidateRejection, PackageEntryRecord,
};
use crypto_scenario::bundle::facts::{FactSnapshot, Observation};
use crypto_scenario::bundle::program::Truth;
use crypto_scenario::trigger::{
    EntryRules, FeedSlice, FeedStatus, StageInputs, TriggerFeed, TriggerHit,
};

use super::campaign_error;
use super::trigger::{MINUTE_MARGIN_BARS, StageCandidate, slice_series};
use crate::kernel::campaign::StepCampaign;
use crate::kernel::state::DecisionState;
use crate::kernel::symbol::SymbolLane;
use crate::kernel::{KernelError, StepWork};

impl StepCampaign<'_> {
    pub(super) fn evaluate_package_candidates(
        &mut self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        candidate: &mut StageCandidate<'_>,
        work: &mut StepWork,
    ) -> Result<Option<(TriggerHit, EntryProgramEvaluation)>, KernelError> {
        let card = &candidate.card;
        let pin = card
            .pin
            .package
            .as_ref()
            .ok_or_else(|| campaign_error("NO_PACKAGE_PIN"))?;
        let bundle = state
            .package_registry
            .fetch_pinned(pin)
            .map_err(campaign_error)?;
        let lanes = lane.lanes();
        let trends: Vec<_> = lanes.iter().filter_map(|l| l.trend).collect();
        let (_, caps) = lane.step_costs(self.at)?;
        let current = lanes.iter().find(|l| l.stf == card.scenario_tf);
        let alignment = current.and_then(|lane| lane.trend).and_then(|observed| {
            let trend = observed.value.filter(|trend| trend.tf == observed.tf)?;
            let frame = MapFrame {
                map_bias: trend.map_bias,
                map_bias_source: trend.map_bias_source,
                flow: trend.flow,
            };
            Some(Observation {
                value: apply_btc_context(
                    evaluate_alignment(card.side, &frame),
                    card.side,
                    card.symbol,
                    card.scenario_tf,
                    self.at,
                    self.btc,
                ),
                available_at: observed.available_at,
                valid_until: Some(observed.valid_until),
            })
        });
        let grade = current.and_then(|l| l.views).and_then(|v| {
            v.read_view(card.view_id).map(|view| Observation {
                value: view.view.grade,
                available_at: v.decision_at,
                valid_until: None,
            })
        });
        let events = lane.read_track_events(card.track_id);
        let latest = events
            .iter()
            .filter(|e| e.available_at <= self.at)
            .max_by_key(|e| e.available_at);
        let triggered = candidate
            .book
            .triggered_by
            .and_then(|key| lane.find_event(&key));
        let empty_ledger = crypto_scenario::trigger::TriggerLedger::default();
        let ledger = state
            .trigger_ledgers
            .get(&lane.symbol())
            .unwrap_or(&empty_ledger);
        let facts = FactSnapshot {
            trends: &trends,
            capabilities: Some(&caps),
            grade,
            alignment,
            phase: Some(Observation {
                value: candidate.ctx.phase,
                available_at: self.at,
                valid_until: None,
            }),
            event: latest.map(|e| Observation {
                value: e.kind,
                available_at: e.available_at,
                valid_until: None,
            }),
            variant: Some(Observation {
                value: card.variant,
                available_at: card.revised_at,
                valid_until: None,
            }),
        };
        let (stf_bars, atr_15m) =
            self.build_feed_parts(lane, card.scenario_tf, candidate.ctx.episode_start)?;
        let from = Ts(candidate.ctx.episode_start.0 - MINUTE_MARGIN_BARS * Dur::MINUTE.0);
        let inputs = StageInputs {
            decision_at: self.at,
            feed: TriggerFeed {
                m1: slice_series(&lane.feed.m1, from),
                m5: slice_series(&lane.feed.m5, from),
                m15: slice_series(&lane.feed.m15, from),
                stf: FeedSlice {
                    status: if stf_bars.is_empty() {
                        FeedStatus::Missing
                    } else {
                        FeedStatus::Ready
                    },
                    bars: &stf_bars,
                },
                atr_15m_f64: atr_15m,
            },
            level_events: &events,
            triggered_by: triggered.as_ref(),
        };
        let rules = EntryRules {
            entry: &self.config.policies.entry,
            lsm: &self.config.policies.lsm,
            card: &self.config.policies.scenario,
        };
        let assessments = evaluate_candidates(
            bundle.ir(),
            &CandidateRequest {
                context: &candidate.ctx,
                recipes: &card.pin.recipe_versions,
                stage: candidate.stage,
                card_created_at: card.created_at,
                t1_near: candidate.book.gate.t1_near,
                inputs: &inputs,
                ledger,
                rules: &rules,
            },
            |fact| facts.read(fact, self.at),
        )
        .map_err(campaign_error)?;
        let ready = state.package_registry.require_entry_programs(pin).is_ok();
        for assessment in assessments {
            let (hit, evaluation) = match (assessment.hit, assessment.evaluation) {
                (Some(hit), Some(evaluation)) => (hit, evaluation),
                (hit, _) => {
                    let reason = assessment
                        .reason
                        .ok_or_else(|| campaign_error("candidate refusal lacks reason"))?;
                    self.bump_drop("trigger", &reason);
                    work.push(
                        K::PackageEvaluated,
                        self.at,
                        &PackageCandidateRejection {
                            schema: "crypto.v3.package_candidate_rejection.v1".into(),
                            at: self.at,
                            card_id: card.card_id,
                            card_revision: card.revision,
                            package: pin.clone(),
                            recipe: assessment.recipe,
                            stage: candidate.stage,
                            trigger: hit.map(|hit| hit.event),
                            reason,
                        },
                    )?;
                    continue;
                }
            };
            let record = PackageEntryRecord {
                schema: "crypto.v3.package_entry.v1".into(),
                at: self.at,
                card_id: card.card_id,
                card_revision: card.revision,
                package: pin.clone(),
                recipe: assessment.recipe.clone(),
                stage: candidate.stage,
                trigger: hit.event.clone(),
                evaluation,
                execution_ready: ready,
            };
            work.push(K::PackageEvaluated, self.at, &record)?;
            let evaluation = record.evaluation;
            if !evaluation.eligible {
                let reason = if evaluation.setup.reading.truth == Truth::Unknown
                    || evaluation.recipe_truth == Truth::Unknown
                    || evaluation.program.truth == Truth::Unknown
                {
                    "PACKAGE_ENTRY_UNKNOWN"
                } else {
                    "PACKAGE_ENTRY_FALSE"
                };
                self.bump_drop("trigger", reason);
                continue;
            }
            if !ready {
                self.bump_drop("trigger", "PACKAGE_PROGRAMS_UNBOUND");
                return Ok(None);
            }
            candidate.ctx.recipe_id = assessment.recipe;
            candidate.scenario_policy = assessment.policy;
            return Ok(Some((hit, evaluation)));
        }
        Ok(None)
    }
}
