//! Card creation and TOUCH binding (STRATEGY §5 SC-CORE 생성 조건 ①~⑧ · 수명표 first rows ·
//! 「재진입과 TTL」 T60; §4 STATE-03 rank · STATE-04 alignment). See the book module doc.
use crypto_domain::ids::{CardId, LevelTrackId, Revision};
use crypto_domain::level::{LevelEvent, LevelEventKind, LsmState};
use crypto_domain::scenario::{Branch, CardVariant, ScenarioCard, ScenarioRevisionKind};
use crypto_domain::scenario::{CardKind, RevisionCause, ScenarioRevision, ScenarioRevisionFields};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Rank, TrendContext};
use crypto_map::alignment::is_btc_scout_exception;
use crypto_map::alignment::{MapFrame, apply_btc_context, evaluate_alignment};
use crypto_map::lsm::geometry::evaluate_tested_role;
use crypto_map::targets::{
    AnchorRule, TargetError, TargetGeometry, TargetRule, select_active_levels, select_targets,
};

use super::evidence::{CardEvidenceKey, build_card_evidence};
use super::input::{FunnelRecord, RevisionRecord, StfStep, SymbolStep, WhyNot};
use super::package_create::{PackageFrame, select_card_package};
use super::pricing::{
    Pricing, Reprice, compute_pricing, frozen_anchor, read_package_room_floor, read_sweep,
    view_anchor,
};
use super::{BookCard, BookError, ScenarioBook, StepContext, input_error};
use crate::arbitrate::is_campaign_live;
use crate::arbitrate::{Absorber, DedupeKey, dedupe_key, evaluate_confirm_evidence};
use crate::bundle::stages::PackageStageRequest;
use crate::cards::{CardBuild, CardSeed, GateRejection, StagePlanEntry, build_card};
use crate::cards::{build_target_plan, is_scout_planned};
use crate::pairing::{ConsumeKey, compute_card_id, pair_kinds, select_creation_variant};
use crate::rank::{RankInput, evaluate_rank_with};
use crate::risk_geometry::GateReading;
use crate::room_gate::{AnchorGeometry, CardGate};
use crate::tags::{
    NotReadyCause, TagInputs, build_tags, evaluate_capability_tags, evaluate_readiness,
    is_in_event_window, is_tf_conflict,
};

/// Per-event facts shared by both kinds of the pair.
struct Candidate<'a> {
    event: &'a LevelEvent,
    state: &'a LsmState,
    trend: TrendContext,
    consume: ConsumeKey,
    scout_triggers: bool,
}

/// Alignment, TF_CONFLICT and rank of one kind.
#[derive(Debug, Clone, Copy)]
struct Assessed {
    alignment: Alignment,
    tf_conflict: bool,
    rank: Rank,
}

/// Per-kind inputs of a seed.
struct SeedParts<'t> {
    kind: CardKind,
    variant: CardVariant,
    targets: &'t TargetGeometry,
    pricing: Pricing,
    assessed: Assessed,
}

struct CreatedCard {
    card: ScenarioCard,
    gate: CardGate,
    anchor: AnchorGeometry,
    assessed: Assessed,
    stage_plan: Vec<StagePlanEntry>,
}

/// ⑤ readiness, the sTF gap (T94) and ⑦'s trend input: `(SCOUT triggers available, trend)`.
fn evaluate_candidate_readiness(
    symbol: &SymbolStep<'_>,
    stf: &StfStep<'_>,
) -> Result<(bool, TrendContext), NotReadyCause> {
    let readiness = evaluate_readiness(&symbol.capabilities)?;
    if stf.gapped {
        return Err(NotReadyCause::Bars(stf.views.stf));
    }
    let trend = stf.trend.ok_or(NotReadyCause::TrendContext)?;
    Ok((readiness.scout_triggers, trend))
}

/// ② T1 / T2, or the funnel reason.
pub(super) fn select_card_targets(
    stf: &StfStep<'_>,
    anchor: crypto_domain::ids::ViewId,
    kind: CardKind,
    rule: AnchorRule,
    target: TargetRule,
) -> Result<Result<TargetGeometry, WhyNot>, BookError> {
    let origin = stf
        .origins
        .iter()
        .find(|origin| origin.anchor == anchor && origin.origin.kind == kind)
        .map(|origin| &origin.origin);
    match select_targets(stf.views, anchor, kind, origin, stf.leg, rule, target) {
        Ok(targets) => Ok(Ok(targets)),
        Err(TargetError::Anchor { .. }) => Ok(Err(WhyNot::NotActive)),
        Err(TargetError::NoFirstTarget) => Ok(Err(WhyNot::NoTarget)),
        Err(TargetError::MissingLeg) => Ok(Err(WhyNot::IncompleteProfile)),
        Err(error) => Err(error.into()),
    }
}

impl ScenarioBook {
    fn push_funnel(
        ctx: &mut StepContext<'_, '_>,
        event: &LevelEvent,
        symbol: &SymbolStep<'_>,
        kind: CardKind,
        reason: WhyNot,
        gate: Option<GateReading>,
    ) {
        ctx.out.funnel.push(FunnelRecord {
            at: ctx.input.decision_at,
            symbol: symbol.symbol,
            stf: event.stf,
            track_id: event.track_id,
            view_id: event.view_id,
            kind,
            cause: event.idempotency_key(),
            reason,
            gate,
        });
    }

    /// ⑥ across sTFs: an open card holding the key or on the same track with the same side and
    /// branch, or a live campaign holding the key.
    fn find_duplicate(
        &self,
        ctx: &StepContext<'_, '_>,
        key: DedupeKey,
        track: LevelTrackId,
        stf: Tf,
    ) -> Option<WhyNot> {
        let same_track = |card: &ScenarioCard| {
            card.track_id == track && card.side == key.side && card.branch() == key.branch
        };
        let card = self
            .cards
            .values()
            .filter(|entry| entry.is_open())
            .find(|entry| dedupe_key(&entry.card) == key || same_track(&entry.card));
        if let Some(entry) = card {
            let into = Absorber::Card(entry.card.card_id);
            let evidence = evaluate_confirm_evidence(stf, entry.card.scenario_tf);
            return Some(WhyNot::Duplicate { into, evidence });
        }
        let campaign = ctx.input.campaigns.iter().find(|view| {
            let entry = self.cards.get(&view.entry_card_pin.card_id);
            is_campaign_live(view.lifecycle)
                && view.symbol == key.symbol
                && view.side == key.side
                && view.entry_view.level_id == key.level_id
                && entry.is_none_or(|entry| entry.card.branch() == key.branch)
        })?;
        let entry_stf = self.cards.get(&campaign.entry_card_pin.card_id);
        let evidence =
            entry_stf.and_then(|entry| evaluate_confirm_evidence(stf, entry.card.scenario_tf));
        let into = Absorber::Campaign(campaign.campaign_id);
        Some(WhyNot::Duplicate { into, evidence })
    }

    /// Creation candidates of one event (module doc "Creation candidates").
    pub(crate) fn apply_creation(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        symbol: &SymbolStep<'_>,
        stf: &StfStep<'_>,
        event: &LevelEvent,
    ) -> Result<(), BookError> {
        let state = stf
            .lsm_states
            .iter()
            .find(|state| state.track_id == event.track_id)
            .ok_or(input_error("an LSM state for every track with events"))?;
        let consume = match (event.kind, event.touch_id) {
            (LevelEventKind::Touch, Some(touch)) => ConsumeKey::Touch(touch),
            _ => ConsumeKey::Approach {
                episode_id: event.episode_id,
                bar_close: event.bar_ref.close_time,
            },
        };
        let consumed = self.consumed.entry(event.track_id).or_default();
        if consumed.insert(consume, ctx.input.decision_at).is_some() {
            return Ok(());
        }
        let open_kinds: Vec<CardKind> = self
            .read_track_cards(event.track_id)
            .iter()
            .filter_map(|id| self.cards.get(id).map(|entry| entry.card.kind))
            .collect();
        let kinds = pair_kinds(state.a).into_iter();
        let kinds: Vec<CardKind> = kinds.filter(|kind| !open_kinds.contains(kind)).collect();
        let (scout_triggers, trend) = match evaluate_candidate_readiness(symbol, stf) {
            Ok(ready) => ready,
            Err(cause) => {
                for kind in kinds {
                    Self::push_funnel(ctx, event, symbol, kind, WhyNot::NotReady(cause), None);
                }
                return Ok(());
            }
        };
        let candidate = Candidate {
            event,
            state,
            trend,
            consume,
            scout_triggers,
        };
        // Intrabar events carry the view id of the previous close; the track's state is re-keyed
        // to this close's view set (`lsm::continuity`), the same set `active` reads. D-47: the
        // touched view anchors (`AnchorRule`); N1 arm: only the nearest blocking view per side.
        let is_active = match ctx.policy.anchor_rule {
            AnchorRule::TouchedView => stf.views.read_view(state.view_id).is_some(),
            AnchorRule::NearestBlocking => {
                let active = select_active_levels(stf.views, stf.last_px);
                [active.below, active.above].contains(&Some(state.view_id))
            }
        };
        let mut created = Vec::new();
        for kind in kinds {
            if !is_active {
                Self::push_funnel(ctx, event, symbol, kind, WhyNot::NotActive, None);
            } else if let Some(card_id) = self.create_card(ctx, symbol, stf, &candidate, kind)? {
                created.push(card_id);
            }
        }
        if let [first, second] = created[..] {
            for (card, pair) in [(first, second), (second, first)] {
                if let Some(entry) = self.cards.get_mut(&card) {
                    entry.pair = Some(pair);
                }
            }
        }
        Ok(())
    }

    /// Alignment (STATE-04 + BTC context), TF_CONFLICT and rank (STATE-03) of a kind.
    fn assess_card_rank(
        &self,
        ctx: &StepContext<'_, '_>,
        symbol: &SymbolStep<'_>,
        candidate: &Candidate<'_>,
        kind: CardKind,
    ) -> Result<Assessed, BookError> {
        let trend = candidate.trend;
        let (stf, at) = (candidate.event.stf, ctx.input.decision_at);
        let frame = MapFrame {
            map_bias: trend.map_bias,
            map_bias_source: trend.map_bias_source,
            flow: trend.flow,
        };
        let side = kind.side();
        let alignment = evaluate_alignment(side, &frame);
        let alignment = apply_btc_context(alignment, side, symbol.symbol, stf, at, ctx.input.btc);
        let interval = stf
            .fixed_interval()
            .ok_or(input_error("sTF has a fixed interval"))?;
        let window = interval.checked_mul(i64::from(ctx.policy.tf_conflict_bars))?;
        let level = candidate.state.view_id.level_id;
        let card = (symbol.symbol, level, stf, kind.branch());
        let tf_conflict = is_tf_conflict(&self.firings, card, at, window);
        let rank_input = RankInput {
            map_bias: trend.map_bias,
            map_bias_source: trend.map_bias_source,
            health: trend.health,
            maturity: trend.maturity,
            near_major: trend.location.near_major,
            hazard: trend.hazard,
            tf_conflict,
        };
        Ok(Assessed {
            alignment,
            tf_conflict,
            rank: evaluate_rank_with(rank_input, kind, ctx.policy.range_rejection_rank),
        })
    }

    /// One kind of the pair: ⑦ rank, ⑥ dedupe, ② targets, cost inputs, ③ ④ gate and the card;
    /// `Some(card_id)` when created.
    fn create_card(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        symbol: &SymbolStep<'_>,
        stf: &StfStep<'_>,
        candidate: &Candidate<'_>,
        kind: CardKind,
    ) -> Result<Option<CardId>, BookError> {
        let event = candidate.event;
        let assessed = self.assess_card_rank(ctx, symbol, candidate, kind)?;
        let key = DedupeKey {
            symbol: symbol.symbol,
            level_id: candidate.state.view_id.level_id,
            side: kind.side(),
            branch: kind.branch(),
        };
        let variant = self.select_variant(candidate, kind);
        let binding = select_card_package(
            ctx,
            symbol,
            stf,
            &PackageFrame {
                event,
                phase: candidate.state.phase,
                kind,
                variant,
                alignment: assessed.alignment,
            },
        )?;
        let Some(binding) = binding else {
            if matches!(variant, CardVariant::SbF | CardVariant::RfF) {
                // The first card after a ROLE_FLIP found no package that trades the flip retest.
                // That first creation is spent: later cards of the track are R. Before, nothing was
                // recorded, every later event was again "first since flip" and the track never
                // had a card of the kind until it ended (2026-10-14 pre-shadow review E-3).
                self.last_created
                    .insert((event.track_id, kind), ctx.input.decision_at);
            }
            return Self::reject(ctx, event, symbol, kind, WhyNot::PackageIneligible, None);
        };
        if binding.pin.config_hash != ctx.input.config_hash {
            return Err(input_error("package pin and card configuration differ"));
        }
        let suppressed = self.find_flip_suppression(ctx, key, variant, event.stf);
        let duplicate = || self.find_duplicate(ctx, key, event.track_id, event.stf);
        let targets = match suppressed.or_else(duplicate) {
            Some(reason) => Err(reason),
            None => select_card_targets(
                stf,
                candidate.state.view_id,
                kind,
                ctx.policy.anchor_rule,
                binding.limits.target,
            )?,
        };
        let pricing = compute_pricing(symbol, kind.side(), event.stf, ctx.policy)?;
        let (targets, pricing) = match (targets, pricing) {
            (Err(reason), _) => return Self::reject(ctx, event, symbol, kind, reason, None),
            (Ok(_), None) => {
                let reason = WhyNot::IncompleteProfile;
                return Self::reject(ctx, event, symbol, kind, reason, None);
            }
            (Ok(targets), Some(pricing)) => (targets, pricing),
        };
        let parts = SeedParts {
            kind,
            variant,
            targets: &targets,
            pricing,
            assessed,
        };
        let mut seed = self.build_seed(ctx, symbol, stf, candidate, parts)?;
        seed.package = Some(Box::new(binding.pin));
        seed.recipes = binding.recipes;
        match build_card(&seed, ctx.policy)? {
            CardBuild::Rejected { reason, gate } => {
                let reason = match reason {
                    GateRejection::RoomFail => WhyNot::RoomFail,
                    GateRejection::CostFail => WhyNot::CostFail,
                    GateRejection::IncompleteProfile => WhyNot::IncompleteProfile,
                };
                Self::reject(ctx, event, symbol, kind, reason, Some(gate.reading))
            }
            CardBuild::Created { card, gate } => {
                // D-60 ② · D-88: the package floor joins the alignment row by the one rule the
                // kernel's intent and stage re-gates use (`package_gate_thresholds`).
                let package_room = ctx
                    .policy
                    .package_gate_thresholds(
                        card.alignment,
                        Some(read_package_room_floor(&binding.limits)?),
                    )
                    .room_min_r;
                if card.net_room_r < package_room {
                    return Self::reject(
                        ctx,
                        event,
                        symbol,
                        kind,
                        WhyNot::PackageRoomFail,
                        Some(gate.reading),
                    );
                }
                let mut fields = card.into_fields();
                let plan = ctx.input.packages.read_stage_plan(
                    fields
                        .pin
                        .package
                        .as_deref()
                        .ok_or(input_error("created card has its package pin"))?,
                    &PackageStageRequest {
                        recipes: &fields.pin.recipe_versions,
                        side: fields.side,
                        anchor: &seed.anchor,
                        scout_allowed: seed.scout,
                        t1_near: gate.t1_near,
                        reference_px: gate.reference_px,
                        common: ctx.policy,
                    },
                )?;
                if plan.is_empty() {
                    return Self::reject(
                        ctx,
                        event,
                        symbol,
                        kind,
                        WhyNot::PackageIneligible,
                        Some(gate.reading),
                    );
                }
                fields.stages = plan.iter().map(|entry| entry.stage).collect();
                // D-89: a bars cap is the same count on every TF; an hours cap converts per TF.
                let ttl_cap = binding
                    .limits
                    .compute_ttl_cap_bars(fields.scenario_tf)
                    .ok_or(input_error("package TTL limit is unreadable"))?;
                fields.ttl_bars = fields.ttl_bars.min(ttl_cap);
                let card = ScenarioCard::try_from(fields)?;
                let anchor = seed.anchor;
                let created = self.insert_created(
                    ctx,
                    candidate,
                    CreatedCard {
                        card,
                        gate,
                        anchor,
                        assessed,
                        stage_plan: plan,
                    },
                )?;
                Ok(Some(created))
            }
        }
    }

    /// SB-R / SB-F / RF-R / RF-F at creation (`pairing::select_creation_variant`).
    fn select_variant(&self, candidate: &Candidate<'_>, kind: CardKind) -> CardVariant {
        let flip = candidate.state.role_history.last();
        let first_since_flip = flip.is_some_and(|flip| {
            let last = self.last_created.get(&(candidate.event.track_id, kind));
            last.is_none_or(|created| *created < flip.at)
        });
        select_creation_variant(kind, flip.map(|f| f.to), first_since_flip)
    }

    /// SC-CORE 하위 변형 SB-F / RF-F rows and 심볼 안 충돌 "같은 level_id, ROLE_FLIP 뒤 같은 방향
    /// 거부형": SB-F with any live long campaign on the level, RF-F with a live SX (short
    /// acceptance) campaign on the level → no card; the event is that campaign's evidence (R 0).
    /// A campaign whose entry card the book no longer holds counts (conservative).
    fn find_flip_suppression(
        &self,
        ctx: &StepContext<'_, '_>,
        key: DedupeKey,
        variant: CardVariant,
        stf: Tf,
    ) -> Option<WhyNot> {
        let needs_acceptance = match variant {
            CardVariant::SbF => false,
            CardVariant::RfF => true,
            _ => return None,
        };
        let campaign = ctx.input.campaigns.iter().find(|view| {
            let entry = self.cards.get(&view.entry_card_pin.card_id);
            let acceptance = entry.is_none_or(|e| e.card.branch() == Branch::Acceptance);
            is_campaign_live(view.lifecycle)
                && view.symbol == key.symbol
                && view.side == key.side
                && view.entry_view.level_id == key.level_id
                && (!needs_acceptance || acceptance)
        })?;
        let entry = self.cards.get(&campaign.entry_card_pin.card_id);
        let evidence = entry.and_then(|e| evaluate_confirm_evidence(stf, e.card.scenario_tf));
        let into = Absorber::Campaign(campaign.campaign_id);
        Some(WhyNot::Duplicate { into, evidence })
    }

    fn reject(
        ctx: &mut StepContext<'_, '_>,
        event: &LevelEvent,
        symbol: &SymbolStep<'_>,
        kind: CardKind,
        reason: WhyNot,
        gate: Option<GateReading>,
    ) -> Result<Option<CardId>, BookError> {
        Self::push_funnel(ctx, event, symbol, kind, reason, gate);
        Ok(None)
    }

    /// The card inputs: geometry (frozen after TOUCH), variant, SCOUT, tags, id and pin.
    fn build_seed<'t>(
        &self,
        ctx: &StepContext<'_, '_>,
        symbol: &SymbolStep<'_>,
        stf: &StfStep<'_>,
        candidate: &Candidate<'_>,
        parts: SeedParts<'t>,
    ) -> Result<CardSeed<'t>, BookError> {
        let (event, state, at) = (candidate.event, candidate.state, ctx.input.decision_at);
        let SeedParts {
            kind,
            variant,
            targets,
            pricing,
            assessed,
        } = parts;
        let touch = match (event.kind, event.touch_id, state.geom) {
            (LevelEventKind::Touch, Some(touch), Some(geom)) => Some((touch, geom)),
            _ => None,
        };
        let anchor = match touch {
            Some((_, geom)) => frozen_anchor(&geom),
            None => {
                let view = stf.views.read_view(state.view_id);
                let view = view.ok_or(input_error("active view is in the view set"))?;
                view_anchor(view, symbol.tick, ctx.lsm)?
            }
        };
        // D-66: the anchor view's strength facts, pinned now (never re-looked up later).
        let anchor_strength = if ctx.policy.anchor_strength {
            let view = stf.views.read_view(state.view_id);
            view.and_then(|view| view.read_anchor_strength())
        } else {
            None
        };
        // D-70: the indicator line of an overlay anchor view, pinned now.
        let anchor_line = stf
            .views
            .read_view(state.view_id)
            .and_then(|view| view.line);
        let flip = state.role_history.last();
        let rank = assessed.rank;
        let btc = ctx.input.btc;
        let exception = is_btc_scout_exception(kind, rank, symbol.symbol, event.stf, at, btc);
        let tags = build_tags(&TagInputs {
            tf_conflict: assessed.tf_conflict,
            event_window: is_in_event_window(ctx.input.macro_windows, at),
            gapped: !candidate.scout_triggers || stf.gapped,
            late: stf.late,
            role_uncertain: state.role_uncertain,
            capability: evaluate_capability_tags(&symbol.capabilities),
        });
        let (supporting_evidence, conflicting_evidence) =
            match self.read_evidence_feed(ctx, symbol.symbol) {
                Some(feed) => {
                    let key = CardEvidenceKey {
                        kind,
                        lo: anchor.lo,
                        hi: anchor.hi,
                    };
                    build_card_evidence(feed, key, at)?
                }
                None => (Vec::new(), Vec::new()),
            };
        let consume = candidate.consume;
        Ok(CardSeed {
            card_id: compute_card_id(symbol.symbol, event.stf, event.track_id, kind, consume)?,
            symbol: symbol.symbol,
            stf: event.stf,
            view_id: state.view_id,
            track_id: event.track_id,
            episode_id: event.episode_id,
            touch,
            structural_role: flip.map_or_else(|| evaluate_tested_role(state.a), |f| f.to),
            kind,
            variant,
            alignment: assessed.alignment,
            map_bias_source: candidate.trend.map_bias_source,
            rank,
            anchor,
            anchor_strength,
            anchor_line,
            targets,
            sweep: touch.and_then(|_| read_sweep(stf, event.track_id, kind.side())),
            terms: pricing.terms,
            tick: symbol.tick,
            scout: is_scout_planned(rank, exception, candidate.scout_triggers),
            tags,
            supporting_evidence,
            conflicting_evidence,
            map_revision: ctx.input.map_revision,
            config_hash: ctx.input.config_hash,
            recipes: Vec::new(),
            package: None,
            created_at: at,
        })
    }

    /// CREATED revision (`0 → 1`, the snapshot already ARMED) and the book entry.
    fn insert_created(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        candidate: &Candidate<'_>,
        created: CreatedCard,
    ) -> Result<CardId, BookError> {
        let CreatedCard {
            card,
            gate,
            anchor,
            assessed,
            stage_plan,
        } = created;
        let (card_id, kind) = (card.card_id, card.kind);
        let policy = ctx.policy;
        let revision = ScenarioRevision::try_from(ScenarioRevisionFields {
            card_id,
            from: Revision(0),
            to: card.revision,
            kind: ScenarioRevisionKind::Created,
            cause: RevisionCause::LevelEvent(candidate.event.idempotency_key()),
        })?;
        ctx.out.revisions.push(RevisionRecord {
            revision,
            card: card.clone(),
        });
        let entry = BookCard {
            card,
            package_review: None,
            created_by: candidate.event.idempotency_key(),
            pair: None,
            consume: candidate.consume,
            anchor,
            gate,
            stage_plan,
            target_plan: build_target_plan(assessed.alignment, assessed.rank, policy)?,
            filled: Default::default(),
            triggered_by: None,
            scout_unconfirmed: false,
            first_fill_at: None,
            management_changed_at: None,
        };
        self.cards.insert(card_id, entry);
        let track = candidate.event.track_id;
        self.last_created
            .insert((track, kind), ctx.input.decision_at);
        ctx.touched.insert(card_id);
        Ok(card_id)
    }

    /// TOUCH: an ARMED card without fill on the track binds the touch (REVISED; module doc).
    pub(crate) fn apply_touch_binding(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        symbol: &SymbolStep<'_>,
        stf: &StfStep<'_>,
        event: &LevelEvent,
    ) -> Result<(), BookError> {
        let Some(touch) = event.touch_id else {
            return Ok(());
        };
        let state = stf.lsm_states.iter().find(|s| s.track_id == event.track_id);
        let Some(geom) = state.and_then(|state| state.geom) else {
            return Ok(());
        };
        for card_id in self.read_track_cards(event.track_id) {
            let Some(entry) = self.cards.get(&card_id) else {
                continue;
            };
            let bindable = entry.card.lifecycle
                == crypto_domain::scenario::ScenarioLifecycle::Armed
                && entry.filled.is_empty()
                && entry.card.touch_id != Some(touch);
            if !bindable {
                continue;
            }
            let side = entry.card.side;
            let Some(pricing) = compute_pricing(symbol, side, entry.card.scenario_tf, ctx.policy)?
            else {
                continue;
            };
            let anchor = frozen_anchor(&geom);
            let sweep = read_sweep(stf, event.track_id, side);
            let reprice = Reprice {
                anchor,
                t1_near: entry.card.targets.t1_near,
                sweep,
                terms: pricing.terms,
                tick: symbol.tick,
            };
            let episode_id = event.episode_id;
            let cause = RevisionCause::LevelEvent(event.idempotency_key());
            self.reprice_card(ctx, card_id, &reprice, cause, move |f| {
                f.touch_id = Some(touch);
                f.episode_id = episode_id;
                f.pinned_geometry = Some(geom);
            })?;
        }
        Ok(())
    }
}
