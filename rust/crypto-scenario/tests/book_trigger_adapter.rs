//! Book → trigger → intent without hand-mapping, and one cap definition for the book gate and the
//! stage intent (PLAN I26 → I27; SC-CORE 지정가 정책 "cap = 경계 + 0.15·A_s").
mod trigger_fixture;

use std::collections::BTreeSet;

use crypto_domain::ids::{CardId, Digest32, LevelId, RecipeId, Revision, ViewId};
use crypto_domain::level::StructuralRole;
use crypto_domain::level::{ApproachSide, EpisodeGeom, EpisodeGeomFields, LsmPhase, LsmState};
use crypto_domain::level::{LevelEventKey, LevelEventKind};
use crypto_domain::num::{Px, Rate};
use crypto_domain::scenario::{
    CardPin, CardVariant, EntryStage, FirstTargetRef, ScenarioCard, ScenarioCardFields,
    ScenarioLifecycle, SecondTarget, Targets, ZoneBand,
};
use crypto_domain::symbol::Side;
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, MapBiasSource, Rank};
use crypto_scenario::book::CardContext as BookCardContext;
use crypto_scenario::cards::{ScenarioPolicy, build_stage_plan, build_target_plan};
use crypto_scenario::intent::{
    IntentRequest, StageDecision, build_entry_intent, compute_stage_cap,
};
use crypto_scenario::pairing::ConsumeKey;
use crypto_scenario::risk_geometry::{GateReading, PriceE16, RoomVerdict};
use crypto_scenario::room_gate::{AnchorGeometry, CardGate, compute_entry_cap};
use crypto_scenario::trigger::{CardContext, TrackFacts, TriggerLedger};
use trigger_fixture::*;

fn scenario_card(geometry: EpisodeGeom) -> Fallible<ScenarioCard> {
    Ok(ScenarioCard::try_from(ScenarioCardFields {
        card_id: CardId(21),
        revision: Revision(1),
        symbol: crypto_domain::symbol::Symbol::ETH,
        scenario_tf: Tf::H1,
        view_id: ViewId {
            level_id: LevelId(1),
            sub_index: 0,
        },
        track_id: TRACK,
        episode_id: EPISODE,
        touch_id: Some(TOUCH),
        structural_role: StructuralRole::Support,
        side: Side::Long,
        kind: CardVariant::SbR.kind(),
        variant: CardVariant::SbR,
        lifecycle: ScenarioLifecycle::Armed,
        alignment: Alignment::With,
        map_bias_source: MapBiasSource::D1,
        rank: Rank::Primary,
        approach_character: None,
        evidence_score_f64: 0.0,
        calibrated_probability: None,
        anchor_zone: ZoneBand {
            lo: p("100"),
            hi: p("101"),
        },
        pinned_geometry: Some(geometry),
        anchor_strength: None,
        anchor_line: None,
        stages: vec![
            EntryStage::Scout,
            EntryStage::Confirmation,
            EntryStage::Conviction,
        ],
        thesis_px: p("99.5"),
        emergency_px: p("99"),
        targets: Targets {
            t1: FirstTargetRef::View {
                view_id: ViewId {
                    level_id: LevelId(2),
                    sub_index: 0,
                },
            },
            t1_near: p("106"),
            t2: SecondTarget::BlueSky {
                virtual_px: p("110"),
            },
        },
        net_room_r: Rate(100_000_000),
        allowed_recipes: vec![RecipeId("PB04".to_string())],
        supporting_evidence: Vec::new(),
        conflicting_evidence: Vec::new(),
        tags: BTreeSet::new(),
        ttl_bars: 24,
        pin: CardPin {
            package: None,
            map_revision: Revision(1),
            recipe_versions: Vec::new(),
            config_hash: Digest32([3; 32]),
            emergency_px: p("99"),
            calibration_artifact_id: None,
        },
        created_at: at(60),
        revised_at: at(60),
    })?)
}

fn lsm_state(geometry: EpisodeGeom) -> LsmState {
    LsmState {
        track_id: TRACK,
        view_id: ViewId {
            level_id: LevelId(1),
            sub_index: 0,
        },
        stf: Tf::H1,
        phase: LsmPhase::Testing,
        a: ApproachSide::Above,
        episode_id: EPISODE,
        geom: Some(geometry),
        break_id: None,
        accept_count: 0,
        dwell: 0,
        retest_count: 0,
        fail_count: 0,
        departure_ok: false,
        pending_expire: false,
        role_uncertain: false,
        role_history: Vec::new(),
        touch_id: Some(TOUCH),
    }
}

fn anchor(geometry: &EpisodeGeom) -> AnchorGeometry {
    AnchorGeometry {
        lo: geometry.lo,
        hi: geometry.hi,
        eps: geometry.eps,
        a: geometry.a_f64,
    }
}

fn gate(reference_px: Px) -> CardGate {
    CardGate {
        reference_px,
        thesis_px: p("99.5"),
        emergency_px: p("99"),
        t1_near: p("106"),
        reading: GateReading {
            entry: reference_px,
            emergency: p("99"),
            t1_near: p("106"),
            u: PriceE16(0),
            target: PriceE16(0),
            cost: PriceE16(0),
            net_room_r: None,
            verdict: RoomVerdict::Pass,
        },
        order_limit: reference_px,
    }
}

/// The book's card view plus the LSM facts become a trigger context that qualifies the SB SCOUT
/// and posts an intent whose cap is the book gate's reference price.
#[test]
fn book_view_feeds_trigger_and_intent() -> TestResult {
    let geometry = geometry()?;
    let book_policy = ScenarioPolicy::v3_initial();
    let tick = p("0.01");
    let reference = compute_entry_cap(Side::Long, &anchor(&geometry), book_policy.peg_cap_k, tick)?;
    let card = scenario_card(geometry)?;
    let gate = gate(reference);
    let stage_plan = build_stage_plan(
        &card.stages,
        Side::Long,
        &anchor(&geometry),
        reference,
        &book_policy,
    )?;
    let filled = BTreeSet::new();
    let view = BookCardContext {
        card: &card,
        package_review: None,
        created_by: LevelEventKey {
            track_id: TRACK,
            stf: Tf::H1,
            episode_id: EPISODE,
            kind: LevelEventKind::Touch,
            bar_close_time: at(60),
        },
        pair: None,
        consume: ConsumeKey::Touch(TOUCH),
        anchor: anchor(&geometry),
        gate: &gate,
        stage_plan: &stage_plan,
        target_plan: build_target_plan(Alignment::With, Rank::Primary, &book_policy)?,
        filled: &filled,
        triggered_by: None,
        ttl_deadline: at(24 * 60),
    };
    let facts = TrackFacts {
        phase_since: at(61),
        episode_start: at(60),
        gapped_episode: false,
    };
    let recipe = RecipeId("PB04".to_string());
    let ctx = CardContext::from_book(&view, &lsm_state(geometry), facts, &recipe, tick)?;
    let hit = sb_scout_hit(&ctx)?;
    let req = IntentRequest {
        ctx: &ctx,
        hit: &hit,
        decision_at: at(70),
        quote: None,
        room_limit_px: p("105"),
        reference_px: None,
        open_orders: &[],
        btc_support_held: None,
    };
    let decision = build_entry_intent(&req, &mut TriggerLedger::default(), |_| true, &policy())?;
    let StageDecision::Post { intent, limit_px } = decision else {
        return Err(format!("expected a post, got {decision:?}").into());
    };
    assert_eq!(limit_px, gate.reference_px);
    assert_eq!(intent.body.limit_policy.cap_px, gate.reference_px);

    let unknown = RecipeId("NOT_ALLOWED".to_string());
    assert!(CardContext::from_book(&view, &lsm_state(geometry), facts, &unknown, tick).is_err());
    Ok(())
}

/// SCOUT / CONFIRMATION cap of the intent = the book gate's `compute_entry_cap`, long and short,
/// with an A whose `0.15·A` buffer is off the tick grid (A = 2.0333: buffer 0.30499500).
#[test]
fn stage_cap_equals_the_book_entry_cap() -> TestResult {
    let geometry = EpisodeGeom::try_from(EpisodeGeomFields {
        a_f64: 2.0333,
        ..geometry()?.into_fields()
    })?;
    let book_policy = ScenarioPolicy::v3_initial();
    for variant in [CardVariant::SbR, CardVariant::RfR] {
        let mut ctx = card(variant)?;
        ctx.geometry = geometry;
        let book = compute_entry_cap(
            ctx.side(),
            &anchor(&geometry),
            book_policy.peg_cap_k,
            ctx.tick,
        )?;
        for stage in [EntryStage::Scout, EntryStage::Confirmation] {
            assert_eq!(
                compute_stage_cap(&ctx, stage, &policy())?,
                book,
                "{variant:?} {stage:?}"
            );
        }
    }
    Ok(())
}
