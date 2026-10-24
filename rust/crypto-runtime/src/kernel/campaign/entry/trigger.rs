//! Entry: stage selection, trigger qualification and the entry intent (`super` module docs).
use crypto_campaign::reservation::LadderSlot;
use crypto_domain::campaign::LayerKind;
use crypto_domain::ids::CardId;
use crypto_domain::num::{Px, Ts};
use crypto_domain::scenario::{EntryStage, ScenarioCard, ScenarioLifecycle};
use crypto_domain::time::Tf;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_map::atr::compute_wilder_atr;
use crypto_scenario::book::CardContext as BookCardContext;
use crypto_scenario::bundle::BundleIr;
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::intent::{
    BtcSupportHeld, IntentRequest, OpenStageOrder, StageDecision, build_entry_intent,
    build_scout_ladder,
};
use crypto_scenario::risk_geometry::{
    CostTerms, GateThresholds, RoomVerdict, SlipInputs, entry_price_limit, estimate_fund_rate,
    estimate_slip, room_gate,
};
use crypto_scenario::trigger::{CardContext, EntryRules, FeedSlice, TriggerBar, TriggerHit};

use super::{PostedStage, campaign_error, campaign_id_of};
use crate::kernel::campaign::StepCampaign;
use crate::kernel::feed::Series;
use crate::kernel::payload::EntryPayload;
use crate::kernel::state::DecisionState;
use crate::kernel::symbol::SymbolLane;
use crate::kernel::{KernelError, StepWork};

/// ATR period of `A_trig` (§3 척도: Wilder ATR14 of the confirmed 15m bars).
const TRIGGER_ATR_PERIOD: u32 = 14;
/// sTF bars handed to the trigger grammar before the episode (two `k_trail` pivots need
/// `2·k_trail + 1` bars each side; 64 covers every PARAM-00 `k_trail` ≤ 8 with room).
const STF_FEED_BARS: i64 = 64;
/// 1m bars before the episode start kept in a trigger slice (one bar gives the pre-state).
pub(super) const MINUTE_MARGIN_BARS: i64 = 16;

pub(super) fn slice_series(series: &Series, from: Ts) -> FeedSlice<'_> {
    FeedSlice {
        status: series.status,
        bars: series.read_from(from),
    }
}

/// A card ready for qualification: its book view, snapshot, next stage and trigger context.
pub(super) struct StageCandidate<'l> {
    pub(super) book: BookCardContext<'l>,
    pub(super) card: ScenarioCard,
    pub(super) stage: EntryStage,
    pub(super) ctx: CardContext,
    pub(super) scenario_policy: ScenarioPolicy,
    /// D-54 size tier of the qualified stage (`None` until scored; sizing reads it).
    pub(super) score_tier: Option<crypto_scenario::score::SizeTier>,
    /// D-74 the stage's score reading (`None` until scored or with the score off), recorded on
    /// its `TriggerObserved`.
    pub(super) score: Option<crypto_scenario::score::ScoreReading>,
    /// D-73: the stage is a counter-trend CONFIRMATION whose SCOUT was withheld; the planned SCOUT
    /// budget joins it when it opens the campaign.
    pub(super) confirm_only_carry: bool,
}

/// What a stage decision records in `TriggerObserved`.
struct TriggerRecord<'r> {
    card: &'r ScenarioCard,
    stage: EntryStage,
    hit: &'r TriggerHit,
    decision: String,
    limit: Option<Px>,
    score: Option<crypto_scenario::score::ScoreReading>,
}

impl StepCampaign<'_> {
    /// sTF bars of the trigger feed and `A_trig` for a card of `stf` whose episode started at
    /// `from`.
    pub(super) fn build_feed_parts(
        &self,
        lane: &SymbolLane<'_>,
        stf: Tf,
        from: Ts,
    ) -> Result<(Vec<TriggerBar>, Option<f64>), KernelError> {
        let interval = stf
            .fixed_interval()
            .ok_or_else(|| campaign_error("sTF interval"))?;
        let stf_from = Ts(from.0 - STF_FEED_BARS * interval.0);
        let stf_bars: Vec<TriggerBar> = lane
            .bar_book()
            .read_closed(stf, stf_from, self.at)
            .unwrap_or(&[])
            .iter()
            .map(|bar| {
                Ok(TriggerBar {
                    bar: bar.clone(),
                    available_at: bar.close_time()?,
                })
            })
            .collect::<Result<_, KernelError>>()?;
        let m15: Vec<_> = lane.feed.m15.bars.iter().map(|b| b.bar.clone()).collect();
        let atr = compute_wilder_atr(&m15, TRIGGER_ATR_PERIOD).ok().flatten();
        Ok((stf_bars, atr))
    }

    /// The trigger context of a book card, or the reason it has none.
    fn build_trigger_context(
        &self,
        lane: &SymbolLane<'_>,
        book: &BookCardContext<'_>,
        recipe: &crypto_domain::ids::RecipeId,
    ) -> Result<CardContext, &'static str> {
        let card = book.card;
        let lanes = lane.lanes();
        let track = lanes
            .iter()
            .find(|l| l.stf == card.scenario_tf)
            .and_then(|l| l.lsm.read_track(card.view_id))
            .ok_or("NO_TRACK")?;
        let facts = lane.track_facts(card.track_id).ok_or("NO_TRACK_FACTS")?;
        let tick = self
            .config
            .specs
            .get(&lane.symbol())
            .ok_or("NO_INSTRUMENT_SPEC")?
            .tick;
        // `from_book`'s refusals named apart (2026-10-21: all four read "NO_GEOMETRY", the largest
        // trigger bucket, so its cause could not be measured). Same order as `from_book`.
        if track.state.track_id != card.track_id || track.state.stf != card.scenario_tf {
            return Err("CONTEXT_TRACK_MISMATCH");
        }
        if !card.allowed_recipes.contains(recipe) {
            return Err("CONTEXT_RECIPE_NOT_ALLOWED");
        }
        if card.pinned_geometry.or(track.state.geom).is_none() {
            return Err("NO_GEOMETRY");
        }
        CardContext::from_book(book, &track.state, facts, recipe, tick)
            .map_err(|_| "CONTEXT_INVALID")
    }

    /// Cost terms of a card side at this barrier (the C60-10 probe's rule; the inputs the step's
    /// capability mask admits, as the book prices its cards: `book::pricing::compute_pricing`).
    pub(crate) fn compute_terms(
        &self,
        lane: &SymbolLane<'_>,
        card: &ScenarioCard,
    ) -> Result<Option<CostTerms>, KernelError> {
        let policy = &self.config.policies.scenario;
        let (costs, caps) = lane.step_costs(self.at)?;
        let inputs = SlipInputs {
            spread_p95: costs.spread_p95.filter(|_| caps.is_book_ready()),
            atr_1m: costs.atr_1m.filter(|_| caps.is_bar_ready(Tf::M1)),
            atr_5m: costs.atr_5m.filter(|_| caps.is_bar_ready(Tf::M5)),
        };
        let Some(slip) = estimate_slip(inputs, policy.slip).map_err(campaign_error)? else {
            return Ok(None);
        };
        let stf = card.scenario_tf;
        let interval = stf
            .fixed_interval()
            .ok_or_else(|| campaign_error("sTF interval"))?;
        let bars = policy
            .expected_hold_bars
            .read(stf)
            .ok_or_else(|| campaign_error("sTF hold"))?;
        let hold = interval
            .checked_mul(i64::from(bars))
            .map_err(campaign_error)?;
        let funding = costs
            .funding_per_interval
            .filter(|_| caps.is_funding_ready());
        let fund = estimate_fund_rate(
            card.side,
            funding,
            hold,
            policy.funding_fallback,
            policy.funding_interval,
        )
        .map_err(campaign_error)?;
        Ok(Some(CostTerms {
            fees: policy.fees,
            slip: slip.slip,
            fund_rate: fund.fund_rate,
        }))
    }

    /// The next stage of `card` to qualify: planned, unfilled, not working, open in the budget.
    fn find_next_stage(
        &self,
        state: &DecisionState,
        book: &BookCardContext<'_>,
        bundle: &BundleIr,
    ) -> Option<EntryStage> {
        let card = book.card;
        let campaign_id = campaign_id_of(card.card_id);
        let campaign = state.campaigns.get(&campaign_id);
        let working = |stage: EntryStage| {
            state
                .orders
                .values()
                .any(|o| o.campaign_id == campaign_id && o.kind == LayerKind::Build(stage))
        };
        // TRIGGERED retires an unfilled SCOUT (T68 cancels it), so CONFIRMATION becomes the next
        // stage instead of SCOUT holding the slot forever (STRATEGY.md:654, :703).
        let scout_retired = card.lifecycle == ScenarioLifecycle::Triggered;
        // CONFIRMATION's time box is `stage_time_box_stf_bars` from the TRIGGERED event; once it
        // has surely lapsed (one extra bar covers an `available_at` after the close), CONVICTION
        // is evaluated on its own qualifying event instead of an expired CONFIRMATION holding the
        // slot (STRATEGY.md SC-CORE 「진입 단계 × 카드」: each stage has its own event and box).
        let confirmation_retired = scout_retired
            && self.has_confirmation_box_lapsed(card.scenario_tf, book.triggered_by.as_ref());
        let retired = |stage: EntryStage| {
            !book.filled.contains(&stage)
                && match stage {
                    EntryStage::Scout => scout_retired,
                    EntryStage::Confirmation => confirmation_retired,
                    EntryStage::Conviction => false,
                }
        };
        card.stages.iter().copied().find(|stage| {
            !retired(*stage)
                && bundle.entry.iter().any(|entry| {
                    entry.stage == *stage
                        && card.pin.recipe_versions.iter().any(|version| {
                            version.recipe_id.0 == entry.recipe_id
                                && bundle.recipes.get(&entry.recipe_id).is_some_and(|recipe| {
                                    recipe.package.version == version.version
                                        && recipe.stages.contains_key(stage)
                                        && !recipe.package.stages.skipped.contains(stage)
                                })
                        })
                })
                && !book.filled.contains(stage)
                && !working(*stage)
                && self.config.policies.reservation.stage_share(*stage).0 > 0
                && campaign.is_none_or(|c| {
                    c.is_open()
                        && matches!(
                            c.budget.stage_status(*stage),
                            Some(crypto_campaign::reservation::StageStatus::Open)
                        )
                })
        })
    }

    fn has_confirmation_box_lapsed(
        &self,
        stf: Tf,
        triggered_by: Option<&crypto_domain::level::LevelEventKey>,
    ) -> bool {
        let bars = i64::from(self.config.policies.entry.stage_time_box_stf_bars) + 1;
        triggered_by.is_some_and(|key| {
            stf.fixed_interval()
                .and_then(|interval| interval.checked_mul(bars).ok())
                .and_then(|span| key.bar_close_time.checked_add(span).ok())
                .is_some_and(|end| self.at >= end)
        })
    }

    /// An open card with a next stage and a trigger context, or `None` (drop counted).
    fn select_stage<'l>(
        &mut self,
        state: &DecisionState,
        lane: &'l SymbolLane<'_>,
        card_id: CardId,
    ) -> Result<Option<StageCandidate<'l>>, KernelError> {
        let Some(book) = lane.book().read_card(card_id).map_err(campaign_error)? else {
            return Ok(None);
        };
        let card = book.card.clone();
        if !matches!(
            card.lifecycle,
            ScenarioLifecycle::Armed | ScenarioLifecycle::Triggered
        ) {
            return Ok(None);
        }
        if let Some(reason) = self.assess_card_readiness(state, &card) {
            self.bump_drop("trigger", &reason);
            return Ok(None);
        }
        // D-95: once the TP1 filled and E_rt is locked at break-even or above, the campaign posts
        // no further BUILD stage (a CONFIRMATION after TP1 filled next to the lock and was stopped
        // the next minute, 2026-10-21 replay SOL short 08-25).
        if state
            .campaigns
            .get(&campaign_id_of(card.card_id))
            .is_some_and(|c| c.mgmt.profit_lock.is_some())
        {
            self.bump_drop("trigger", "PROFIT_LOCKED");
            return Ok(None);
        }
        let Some(pin) = &card.pin.package else {
            self.bump_drop("trigger", "PACKAGE_COMPATIBILITY:NO_PACKAGE_PIN");
            return Ok(None);
        };
        if !book
            .package_review
            .is_some_and(|r| r.allows_entry(&card, self.at))
        {
            self.bump_drop("trigger", "PACKAGE_REVIEW_BLOCKED");
            self.record_input_judgment(
                card_id,
                crypto_scenario::bundle::readiness::Judgment::refused("PACKAGE_REVIEW_BLOCKED"),
            );
            return Ok(None);
        }
        let bundle = state
            .package_registry
            .fetch_pinned(pin)
            .map_err(campaign_error)?;
        let Some(stage) = self.find_next_stage(state, &book, bundle.ir()) else {
            return Ok(None);
        };
        let mut selected = None;
        for entry in &bundle.ir().entry {
            let recipe = &bundle.ir().recipes[&entry.recipe_id].package;
            if entry.stage != stage
                || !card.pin.recipe_versions.iter().any(|version| {
                    version.recipe_id.0 == recipe.id && version.version == recipe.version
                })
            {
                continue;
            }
            selected = Some(crypto_domain::ids::RecipeId(recipe.id.clone()));
            break;
        }
        let Some(recipe) = selected else {
            self.bump_drop("trigger", "NO_PACKAGE_STAGE");
            self.record_input_judgment(
                card_id,
                crypto_scenario::bundle::readiness::Judgment::refused("PACKAGE_STAGE_MISSING"),
            );
            return Ok(None);
        };
        match self.build_trigger_context(lane, &book, &recipe) {
            Ok(ctx) => Ok(Some(StageCandidate {
                book,
                card,
                stage,
                ctx,
                scenario_policy: self.config.policies.scenario,
                score_tier: None,
                score: None,
                confirm_only_carry: false,
            })),
            Err(reason) => {
                self.bump_drop("trigger", reason);
                self.record_input_judgment(
                    card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(format!(
                        "PACKAGE_TRIGGER_INPUTS:{reason}"
                    )),
                );
                Ok(None)
            }
        }
    }

    fn record_trigger(
        &self,
        lane: &SymbolLane<'_>,
        record: TriggerRecord<'_>,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        work.push(
            K::TriggerObserved,
            self.at,
            &EntryPayload {
                symbol: lane.symbol(),
                card_id: record.card.card_id,
                stage: record.stage,
                decision: record.decision,
                trigger_close_us: record.hit.event.available_at.0,
                limit_e8: record.limit.map(|px| px.0),
                emergency_e8: Some(record.card.emergency_px.0),
                qty_e8: None,
                score: record.score,
            },
        )
    }

    /// Qualifies and posts the next stage of one card (module docs): its legs (one, or the D-53
    /// SCOUT ladder, leg 1 first); empty when nothing posts.
    pub(crate) fn evaluate_card_entry(
        &mut self,
        state: &mut DecisionState,
        lane: &SymbolLane<'_>,
        card_id: CardId,
        work: &mut StepWork,
    ) -> Result<Vec<PostedStage>, KernelError> {
        let Some(mut candidate) = self.select_stage(state, lane, card_id)? else {
            return Ok(Vec::new());
        };
        if self.is_in_event_window() {
            // D-30: no stage posts inside a macro window; the trigger is not qualified, so it is not
            // consumed and is evaluated again after the window (SC-CORE 「창·결손에서의 진입」).
            self.bump_drop("trigger", "EVENT_WINDOW");
            self.record_input_judgment(
                card_id,
                crypto_scenario::bundle::readiness::Judgment::refused("EVENT_WINDOW"),
            );
            return Ok(Vec::new());
        }
        let (hit, evaluation) =
            match self.evaluate_package_candidates(state, lane, &mut candidate, work)? {
                Some(super::package::PackageVerdict::Selected(hit, evaluation)) => {
                    (hit, *evaluation)
                }
                Some(super::package::PackageVerdict::ScoreRefused(hit)) => {
                    // S-2 (2026-10-14 pre-shadow review): the qualified trigger the score refused
                    // is consumed. Re-scoring it every minute while it stays valid until a drifting
                    // feature flips is repeated testing; the next trigger is scored afresh.
                    let _ = state
                        .trigger_ledgers
                        .entry(lane.symbol())
                        .or_default()
                        .record_consumption(&hit, self.at);
                    return Ok(Vec::new());
                }
                None => return Ok(Vec::new()),
            };
        let Some(terms) = self.compute_terms(lane, &candidate.card)? else {
            self.bump_drop("economics", "NO_SLIP");
            self.record_input_judgment(
                card_id,
                crypto_scenario::bundle::readiness::Judgment::refused("PACKAGE_INPUTS:NO_SLIP"),
            );
            return Ok(Vec::new());
        };
        let posted = self.post_stage(state, lane, candidate, hit.clone(), terms, work)?;
        if state
            .trigger_ledgers
            .get(&lane.symbol())
            .is_some_and(|ledger| ledger.is_consumed(&hit.event.consume_key))
        {
            let ledger = state.trigger_ledgers.entry(lane.symbol()).or_default();
            for condition in evaluation.conditions {
                if condition.reading.truth == crypto_scenario::bundle::program::Truth::True
                    && let Some(key) = condition.consume_key
                {
                    ledger.record_condition_consumption(key);
                }
            }
        }
        Ok(posted)
    }

    /// `build_entry_intent` at the stage's room limit (module docs) and its `TriggerObserved`; a
    /// posted SCOUT is split into its D-53 ladder legs (`post_scout_ladder`).
    fn post_stage(
        &mut self,
        state: &mut DecisionState,
        lane: &SymbolLane<'_>,
        candidate: StageCandidate<'_>,
        hit: TriggerHit,
        terms: CostTerms,
        work: &mut StepWork,
    ) -> Result<Vec<PostedStage>, KernelError> {
        let policies = &self.config.policies;
        let card = &candidate.card;
        let thresholds = self.compute_stage_thresholds(state, card)?;
        let pin = card
            .pin
            .package
            .as_ref()
            .ok_or_else(|| campaign_error("NO_PACKAGE_PIN"))?;
        let bundle = state
            .package_registry
            .fetch_pinned(pin)
            .map_err(campaign_error)?;
        let recipe = crypto_scenario::bundle::binding::bind_entry_recipe(
            bundle.ir(),
            &card.pin.recipe_versions,
            &candidate.ctx.recipe_id,
        )
        .map_err(campaign_error)?;
        let (side, t1, e) = (card.side, candidate.book.gate.t1_near, card.emergency_px);
        let room_limit = entry_price_limit(side, t1, e, &terms, thresholds, candidate.ctx.tick)
            .map_err(campaign_error)?;
        let open_orders = self.build_open_orders(state, card.card_id);
        let request = IntentRequest {
            ctx: &candidate.ctx,
            hit: &hit,
            decision_at: self.at,
            quote: lane.read_best_quote(self.at),
            room_limit_px: room_limit,
            reference_px: lane.read_mark_close_at(self.at),
            open_orders: &open_orders,
            // ⚠-3 (T69 · STATE-04): BTC's same-sTF MAJOR support HELD, PIT; the intent checks the
            // card kind, rank, symbol and episode recency.
            btc_support_held: crypto_map::alignment::read_btc_support_held(
                card.scenario_tf,
                self.at,
                self.btc,
            )
            .map(|held| BtcSupportHeld {
                stf: held.stf,
                available_at: held.available_at,
            }),
        };
        let gate = |px: Px| {
            room_gate(side, px, e, t1, &terms, thresholds)
                .is_ok_and(|reading| reading.verdict == RoomVerdict::Pass)
        };
        let rules = EntryRules {
            entry: &policies.entry,
            lsm: &policies.lsm,
            card: &candidate.scenario_policy,
        };
        let ledger = state.trigger_ledgers.entry(lane.symbol()).or_default();
        let record = |decision: String, limit: Option<Px>| TriggerRecord {
            card,
            stage: candidate.stage,
            hit: &hit,
            decision,
            limit,
            score: candidate.score,
        };
        let decision = match build_entry_intent(&request, ledger, gate, &rules) {
            Ok(decision) => decision,
            Err(error) => {
                // The trigger qualified and the intent builder refused it (a contract
                // refusal, reported): a durable fact.
                self.bump_drop("trigger", &format!("INTENT_ERROR:{error}"));
                self.record_input_judgment(
                    card.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(format!(
                        "INTENT_ERROR:{error}"
                    )),
                );
                self.record_trigger(lane, record(format!("INTENT_ERROR:{error}"), None), work)?;
                return Ok(Vec::new());
            }
        };
        match decision {
            StageDecision::Post { intent, limit_px } => {
                self.record_trigger(lane, record("POST".to_string(), Some(limit_px)), work)?;
                let leg1 = PostedStage {
                    recipe,
                    intent,
                    stage: candidate.stage,
                    card: candidate.card.clone(),
                    terms,
                    limit_px,
                    geometry: candidate.ctx.geometry,
                    ladder: LadderSlot::SINGLE,
                    score_tier: candidate
                        .score_tier
                        .unwrap_or(crypto_scenario::score::SizeTier::Base),
                    confirm_only_carry: candidate.confirm_only_carry,
                    expected_r_e8: candidate.score.map(|score| score.expected_r_e8),
                };
                post_scout_ladder(&candidate, leg1)
            }
            StageDecision::Skipped {
                limit_px, reason, ..
            } => {
                self.bump_drop("economics", &format!("STAGE_SKIPPED:{reason:?}"));
                self.record_input_judgment(
                    card.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(format!(
                        "STAGE_SKIPPED:{reason:?}"
                    )),
                );
                let name = format!("SKIPPED:{reason:?}");
                self.record_trigger(lane, record(name, Some(limit_px)), work)?;
                Ok(Vec::new())
            }
            StageDecision::Refused(refusal) => {
                self.bump_drop("trigger", &format!("STAGE_REFUSED:{refusal:?}"));
                self.record_input_judgment(
                    card.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(format!(
                        "STAGE_REFUSED:{refusal:?}"
                    )),
                );
                Ok(Vec::new())
            }
        }
    }

    /// The room-gate thresholds of a card's stage: the alignment row joined with the pinned
    /// package's `min_room_r` floor by `ScenarioPolicy::package_gate_thresholds` (v61..v63 max,
    /// v64 floor × alignment ratio, D-88) — the one rule of the card's creation, the intent, every
    /// stage re-gate (D-60 ②) and the D-57 ② touch re-peg.
    pub(crate) fn compute_stage_thresholds(
        &self,
        state: &DecisionState,
        card: &ScenarioCard,
    ) -> Result<GateThresholds, KernelError> {
        let pin = card
            .pin
            .package
            .as_ref()
            .ok_or_else(|| campaign_error("NO_PACKAGE_PIN"))?;
        let bundle = state
            .package_registry
            .fetch_pinned(pin)
            .map_err(campaign_error)?;
        let floor = i64::try_from(bundle.ir().declaration.scenario.limits.min_room_r.e8)
            .map_err(campaign_error)?;
        Ok(self.config.policies.scenario.package_gate_thresholds(
            card.alignment,
            Some(crypto_domain::num::Rate(floor)),
        ))
    }

    fn build_open_orders(&self, state: &DecisionState, card_id: CardId) -> Vec<OpenStageOrder> {
        state
            .orders
            .values()
            .filter(|o| o.campaign_id == campaign_id_of(card_id))
            .filter_map(|o| match o.kind {
                LayerKind::Build(stage) => Some(OpenStageOrder {
                    intent_hash: o.order.intent_hash(),
                    stage,
                    unfilled: o.order.booked() < o.order.target(),
                    posted_at: o.order.intent().body.created_at,
                    emergency_px: o.order.emergency_px(),
                    sweep_extreme: o.sweep_extreme,
                }),
                LayerKind::Pyramid(_) => None,
            })
            .collect()
    }
}

/// D-53: a posted SCOUT becomes the card's ladder legs (`build_scout_ladder`; AGAINST cards and
/// every other stage stay one leg). Leg 1 is the posted intent unchanged; with one leg it keeps
/// the whole stage budget ([`LadderSlot::SINGLE`]), exactly the pre-D-53 SCOUT.
fn post_scout_ladder(
    candidate: &StageCandidate<'_>,
    leg1: PostedStage,
) -> Result<Vec<PostedStage>, KernelError> {
    if leg1.stage != crypto_domain::scenario::EntryStage::Scout {
        return Ok(vec![leg1]);
    }
    let ladder = candidate
        .scenario_policy
        .scout_ladder
        .for_alignment(candidate.card.alignment);
    let legs = build_scout_ladder(
        &candidate.ctx,
        &leg1.intent,
        leg1.limit_px,
        candidate.card.emergency_px,
        &ladder,
    )
    .map_err(campaign_error)?;
    if legs.len() <= 1 {
        return Ok(vec![leg1]);
    }
    Ok(legs
        .into_iter()
        .map(|leg| PostedStage {
            intent: leg.intent,
            limit_px: leg.limit_px,
            ladder: LadderSlot {
                index: leg.index,
                weight: leg.weight,
            },
            ..leg1.clone()
        })
        .collect())
}
