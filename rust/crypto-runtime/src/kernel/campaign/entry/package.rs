//! Pinned recipe/stage evaluation before intent consumption; management readiness stays separate.
use crypto_domain::num::{Dur, Ts};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_map::alignment::{MapFrame, apply_btc_context, evaluate_alignment};
use crypto_scenario::bundle::candidates::{CandidateRequest, evaluate_candidates_from_creation};
use crypto_scenario::bundle::entry::{
    EntryProgramEvaluation, PackageCandidateRejection, PackageEntryRecord,
};
use crypto_scenario::bundle::facts::{FactSnapshot, Observation};
use crypto_scenario::bundle::program::Truth;
use crypto_scenario::bundle::readiness::Judgment;
use crypto_scenario::trigger::{
    EntryRules, FeedSlice, FeedStatus, StageInputs, TriggerFeed, TriggerHit,
};

use super::campaign_error;
use super::trigger::{MINUTE_MARGIN_BARS, StageCandidate, slice_series};
use crate::kernel::campaign::StepCampaign;
use crate::kernel::state::DecisionState;
use crate::kernel::symbol::SymbolLane;
use crate::kernel::{KernelError, StepWork};

/// What the package evaluation of one stage candidate gave.
pub(super) enum PackageVerdict {
    /// The qualified hit and its program evaluation.
    Selected(TriggerHit, Box<EntryProgramEvaluation>),
    /// The entry score refused the qualified hit (D-54); the caller consumes it (S-2).
    ScoreRefused(TriggerHit),
}

impl StepCampaign<'_> {
    pub(super) fn evaluate_package_candidates(
        &mut self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        candidate: &mut StageCandidate<'_>,
        work: &mut StepWork,
    ) -> Result<Option<PackageVerdict>, KernelError> {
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
            context_evidence: lane.read_package_evidence().map(|e| (e, card.side)),
            trends: &trends,
            capabilities: Some(&caps),
            grade,
            anchor_line: Some(Observation {
                value: card
                    .anchor_line
                    .unwrap_or(crypto_domain::level::AnchorLine::Structure),
                available_at: card.created_at,
                valid_until: None,
            }),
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
        let required = crypto_scenario::bundle::readiness::assess_required_capabilities(
            bundle.ir(),
            &facts,
            self.at,
        );
        if let Some(reason) = required.reason() {
            self.bump_drop("trigger", reason);
            self.record_input_judgment(card.card_id, required);
            return Ok(None);
        }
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
        let assessments = match evaluate_candidates_from_creation(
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
            Some(candidate.book.created_by),
            |fact| facts.read(fact, self.at),
        ) {
            Ok(assessments) => assessments,
            Err(error) => {
                let reason = format!("PACKAGE_RECIPE_BINDING:{error}");
                self.bump_drop("trigger", &reason);
                self.record_input_judgment(card.card_id, Judgment::refused(reason));
                return Ok(None);
            }
        };
        // Static programs were checked by select_stage; this receipt remains pre-approval.
        let ready = true;
        let mut selected = None;
        for assessment in assessments {
            let (hit, evaluation) = match (assessment.hit, assessment.evaluation) {
                (Some(hit), Some(evaluation)) => (hit, evaluation),
                (hit, _) => {
                    let reason = assessment
                        .reason
                        .ok_or_else(|| campaign_error("candidate refusal lacks reason"))?;
                    self.bump_drop("trigger", &reason);
                    if selected.is_none() {
                        self.record_input_judgment(
                            card.card_id,
                            Judgment::refused(format!("PACKAGE_TRIGGER_INPUTS:{reason}")),
                        );
                    }
                    if !self.is_evidence_heartbeat(card) {
                        continue;
                    }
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
                if selected.is_none() {
                    self.record_input_judgment(card.card_id, Judgment::refused(reason));
                }
                continue;
            }
            if selected.is_some() {
                self.bump_drop("trigger", "PACKAGE_RECIPE_RANKED_OUT");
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
                        trigger: Some(hit.event),
                        reason: "PACKAGE_RECIPE_RANKED_OUT".into(),
                    },
                )?;
                continue;
            }
            self.record_input_judgment(card.card_id, Judgment::Passed);
            candidate.ctx.recipe_id = assessment.recipe;
            candidate.scenario_policy = assessment.policy;
            selected = Some((hit, evaluation));
        }
        // D-54 entry score (literature priors, `crypto_scenario::score`): a qualified stage whose
        // expected R is below the gate is refused here, before approval and sizing.
        if let Some((hit, _)) = &selected {
            let card = &candidate.card;
            // D-60 ① (⚠-2): the zone is the card's own pinned geometry — TOUCH-frozen, else the
            // anchor zone at creation — never a re-lookup in the current views; an unusable zone
            // refuses the stage instead of skipping the gate.
            let (zone_lo, zone_hi) = card
                .pinned_geometry
                .map_or((card.anchor_zone.lo, card.anchor_zone.hi), |geometry| {
                    (geometry.lo, geometry.hi)
                });
            if self.config.policies.entry.score.enabled && zone_lo >= zone_hi {
                self.bump_drop("trigger", "SCORE_ZONE_MISSING");
                self.record_input_judgment(card.card_id, Judgment::refused("SCORE_ZONE_MISSING"));
                return Ok(None);
            }
            {
                // D-65: the external readings, resolved PIT once per symbol and step; D-64: the
                // DVOL 24 h change of the HighVol arm (BTC / ETH).
                let external = self.read_step_external(lane);
                // D-72: the indicator readings of the card's sTF, once per (symbol, sTF) and step.
                let indicators = self.read_step_indicators(lane, card.scenario_tf);
                let dvol_change_24h = self.read_step_dvol(card.symbol);
                let trend = current
                    .and_then(|l| l.trend)
                    .and_then(|observed| observed.value);
                let map_bias = trend.map(|trend| trend.map_bias);
                let map_bias_source = trend.map(|trend| trend.map_bias_source);
                let flow = trend.map(|trend| trend.flow);
                // D-3 ⓐ: the card gate's gross distance ratio (the score's base odds).
                let card_gross_room_r = lane
                    .book()
                    .read_card(card.card_id)
                    .ok()
                    .flatten()
                    .and_then(|book| book.gate.reading.compute_gross_room_r());
                // S-7 (2026-10-14 pre-shadow review): a touch-priced stage (D-57 ②) enters at the
                // touch, usually worse than the card's reference price, so its score reads the
                // room there; the card's own reading stands in without a book or cost terms.
                let touch_priced = self.config.policies.entry.confirmation_pricing
                    == crypto_scenario::trigger::ConfirmationPricing::Touch
                    && matches!(
                        candidate.stage,
                        crypto_domain::scenario::EntryStage::Confirmation
                            | crypto_domain::scenario::EntryStage::Conviction
                    );
                let touch_reading = match (touch_priced, lane.read_best_quote(self.at)) {
                    (true, Some(quote)) => self.compute_terms(lane, card)?.and_then(|terms| {
                        let entry = match card.side {
                            crypto_domain::symbol::Side::Long => quote.bid,
                            crypto_domain::symbol::Side::Short => quote.ask,
                        };
                        crypto_scenario::risk_geometry::room_gate(
                            card.side,
                            entry,
                            card.emergency_px,
                            card.targets.t1_near,
                            &terms,
                            self.config
                                .policies
                                .scenario
                                .gate_thresholds(card.alignment),
                        )
                        .ok()
                    }),
                    _ => None,
                };
                let (net_room_r, gross_room_r) = match touch_reading {
                    Some(reading) => (
                        reading.net_room_r.unwrap_or(crypto_domain::num::Rate(0)),
                        reading.compute_gross_room_r(),
                    ),
                    None => (card.net_room_r, card_gross_room_r),
                };
                let six_days = Ts(self.at.0 - 6 * 86_400_000_000);
                let input = crypto_scenario::score::ScoreInput {
                    at: self.at,
                    symbol: card.symbol,
                    side: card.side,
                    kind: card.kind,
                    variant: card.variant,
                    alignment: facts.alignment.map(|observed| observed.value),
                    map_bias,
                    map_bias_source,
                    flow,
                    trigger: hit.event.event,
                    zone_lo,
                    zone_hi,
                    net_room_r,
                    gross_room_r,
                    atr_15m,
                    // S-3: the 15m history across gaps (six days of features survive a 1m gap).
                    m15: lane.feed.read_m15_history_from(six_days),
                    m5: inputs.feed.m5.bars,
                    episode_start: candidate.ctx.episode_start,
                    external,
                    dvol_change_24h,
                    stf: card.scenario_tf,
                    anchor_strength: card.anchor_strength,
                    indicators,
                };
                let reading = crypto_scenario::score::evaluate_score(
                    &input,
                    &self.config.policies.entry.score,
                );
                if self.config.policies.entry.score.enabled {
                    // D-74 readmodel: the card's last reading, entered or refused (projection
                    // only, `crate::kernel::campaign::CardScore`).
                    self.scores.insert(
                        card.card_id,
                        crate::kernel::campaign::CardScore {
                            reading,
                            stage: candidate.stage,
                            at: self.at,
                        },
                    );
                    // D-65 "which features fired": one funnel count per fired feature and sign
                    // (bounded by the feature set), for every scored stage; D-64 the regime.
                    self.bump_drop("score", &format!("REGIME:{:?}", reading.regime));
                    let named = reading.features.read_named();
                    let indicators = reading.features.indicators.read_named();
                    for (name, x) in named.into_iter().chain(indicators) {
                        if x != 0 {
                            let sign = if x > 0 { '+' } else { '-' };
                            self.bump_drop("score", &format!("FIRED:{name}{sign}"));
                        }
                    }
                }
                // D-73: a counter-trend card waits for its confirmation (HELD · opposite
                // BREAK_FAIL) — no SCOUT before the trigger; its CONFIRMATION carries the SCOUT
                // budget.
                let counter_trend = self.config.policies.entry.counter_trend_confirm_only
                    && self.config.policies.entry.score.enabled
                    && reading.playbook == crypto_scenario::score::Playbook::CounterTrend;
                if counter_trend && candidate.stage == crypto_domain::scenario::EntryStage::Scout {
                    let card_id = card.card_id;
                    self.bump_drop("trigger", "COUNTER_TREND_CONFIRM_ONLY");
                    self.record_input_judgment(
                        card_id,
                        Judgment::refused("COUNTER_TREND_CONFIRM_ONLY"),
                    );
                    return Ok(None);
                }
                if !reading.enter {
                    let card_id = card.card_id;
                    self.bump_drop("trigger", "SCORE_EXPECTED_R_BELOW");
                    self.record_input_judgment(
                        card_id,
                        Judgment::refused(format!(
                            "SCORE_EXPECTED_R_BELOW:{:?}:{:?}:p_e8={}:er_e8={}:f={}",
                            reading.playbook,
                            reading.regime,
                            reading.p_e8,
                            reading.expected_r_e8,
                            reading.build_feature_note()
                        )),
                    );
                    return Ok(Some(PackageVerdict::ScoreRefused(hit.clone())));
                }
                candidate.score_tier = Some(reading.tier);
                if self.config.policies.entry.score.enabled {
                    candidate.score = Some(reading);
                    // D-73 · D-74: which playbook and stage passed the gate (bounded: 4 × 3).
                    self.bump_drop(
                        "score",
                        &format!("ENTER:{:?}:{:?}", reading.playbook, candidate.stage),
                    );
                }
                candidate.confirm_only_carry = counter_trend
                    && candidate.stage == crypto_domain::scenario::EntryStage::Confirmation
                    && candidate
                        .card
                        .stages
                        .contains(&crypto_domain::scenario::EntryStage::Scout);
            }
        }
        Ok(selected.map(|(hit, evaluation)| PackageVerdict::Selected(hit, Box::new(evaluation))))
    }
}
