//! Map and scenario contract invariants: level events and their idempotency key, episode
//! geometry, scenario cards and revisions, entry intents (ARCHITECTURE.md §2 · §5-2; STRATEGY
//! OBS-05 · SC-CORE).
use std::collections::BTreeSet;

use crypto_domain::bar::{BarRef, BarRefFields};
use crypto_domain::error::ContractError;
use crypto_domain::ids::ViewId;
use crypto_domain::ids::{CardId, Digest32, EpisodeId, LevelId, LevelTrackId, Revision, TouchId};
use crypto_domain::level::{
    EpisodeGeom, EpisodeGeomFields, Grade, HeldShape, LevelEvent, LevelEventFields, LevelEventKind,
    LevelProducer, LevelZone, LevelZoneFields, LsmRow, RoleChange, Strength, StructuralRole,
};
use crypto_domain::num::{Px, Rate, Ts};
use crypto_domain::scenario::{
    Branch, CardKind, CardPin, CardVariant, EntryStage, FirstTargetRef, RevisionCause,
    ScenarioCard, ScenarioCardFields, ScenarioLifecycle, ScenarioRevision, ScenarioRevisionFields,
    ScenarioRevisionKind, SecondTarget, Targets, ZoneBand,
};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, MapBiasSource, Rank};
use crypto_domain::trigger::{EntryIntent, EntryIntentBody, LimitPolicy};
use serde_json::json;

/// 2026-09-18T08:00:00Z.
const H1_OPEN: Ts = Ts(1_789_718_400_000_000);
const HOUR: i64 = 3_600_000_000;
const VIEW: ViewId = ViewId {
    level_id: LevelId(42),
    sub_index: 1,
};

fn event_fields(kind: LevelEventKind, lsm_row: LsmRow) -> Result<LevelEventFields, ContractError> {
    let bar_ref = BarRef::try_from(BarRefFields {
        symbol: Symbol::BTC,
        tf: Tf::H1,
        open_time: H1_OPEN,
        close_time: Ts(H1_OPEN.0 + HOUR),
    })?;
    Ok(LevelEventFields {
        track_id: LevelTrackId(7),
        view_id: VIEW,
        stf: Tf::H1,
        kind,
        lsm_row,
        held_shape: None,
        gapped: false,
        retest_hold: false,
        retest: false,
        episode_id: EpisodeId(3),
        touch_id: None,
        bar_ref,
        available_at: Ts(H1_OPEN.0 + HOUR),
    })
}

#[test]
fn level_event_kind_must_come_from_its_lsm_row() {
    let mut held = event_fields(LevelEventKind::LevelHeld, LsmRow::L06).unwrap();
    held.held_shape = Some(HeldShape::Reject);
    assert!(LevelEvent::try_from(held).is_ok());
    let mut wrong_row = held;
    wrong_row.lsm_row = LsmRow::L05;
    assert!(
        LevelEvent::try_from(wrong_row).is_err(),
        "L05 emits CLOSE_BREAK only"
    );
    let mut no_shape = held;
    no_shape.held_shape = None;
    assert!(LevelEvent::try_from(no_shape).is_err());
    let mut stray_shape = event_fields(LevelEventKind::CloseBreak, LsmRow::L05).unwrap();
    stray_shape.held_shape = Some(HeldShape::Sweep);
    assert!(LevelEvent::try_from(stray_shape).is_err());
    for row in [LsmRow::L07, LsmRow::L08, LsmRow::L19] {
        assert!(row.emitted_kinds().is_empty());
    }
    let mut gapped = event_fields(LevelEventKind::CloseBreak, LsmRow::L03).unwrap();
    gapped.gapped = true;
    assert!(LevelEvent::try_from(gapped).is_ok());
    let mut gapped_l05 = gapped;
    gapped_l05.lsm_row = LsmRow::L05;
    assert!(
        LevelEvent::try_from(gapped_l05).is_err(),
        "GAPPED only on L03"
    );
    let mut touch = event_fields(LevelEventKind::Touch, LsmRow::L02).unwrap();
    assert!(
        LevelEvent::try_from(touch).is_err(),
        "a TOUCH carries its touch_id"
    );
    touch.touch_id = Some(TouchId(9));
    assert!(LevelEvent::try_from(touch).is_ok());
    let mut retest_hold = event_fields(LevelEventKind::Accept, LsmRow::L11).unwrap();
    retest_hold.retest_hold = true;
    assert!(LevelEvent::try_from(retest_hold).is_ok());
    retest_hold.lsm_row = LsmRow::L10;
    assert!(
        LevelEvent::try_from(retest_hold).is_err(),
        "RETEST_HOLD only on L11"
    );
}

#[test]
fn level_event_is_not_available_before_its_bar_closes() {
    let mut early = event_fields(LevelEventKind::CloseBreak, LsmRow::L05).unwrap();
    early.available_at = Ts(H1_OPEN.0 + HOUR - 1);
    assert!(LevelEvent::try_from(early).is_err());
    let mut four_hour_bar = event_fields(LevelEventKind::CloseBreak, LsmRow::L05).unwrap();
    four_hour_bar.bar_ref = BarRef::try_from(BarRefFields {
        symbol: Symbol::BTC,
        tf: Tf::H4,
        open_time: H1_OPEN,
        close_time: Ts(H1_OPEN.0 + 4 * HOUR),
    })
    .unwrap();
    four_hour_bar.available_at = Ts(H1_OPEN.0 + 4 * HOUR);
    assert!(
        LevelEvent::try_from(four_hour_bar).is_err(),
        "1H view events are priced on 1m, 5m or 1H bars"
    );
    assert!(
        BarRef::try_from(BarRefFields {
            symbol: Symbol::BTC,
            tf: Tf::H1,
            open_time: H1_OPEN,
            close_time: Ts(H1_OPEN.0 + HOUR - 1_000),
        })
        .is_err(),
        "Binance closeTime is not a bar close"
    );
}

#[test]
fn level_event_idempotency_key_separates_events_of_one_row() {
    let accept =
        LevelEvent::try_from(event_fields(LevelEventKind::Accept, LsmRow::L10).unwrap()).unwrap();
    let flip =
        LevelEvent::try_from(event_fields(LevelEventKind::RoleFlip, LsmRow::L10).unwrap()).unwrap();
    let again =
        LevelEvent::try_from(event_fields(LevelEventKind::Accept, LsmRow::L10).unwrap()).unwrap();
    assert_eq!(
        accept.idempotency_key(),
        again.idempotency_key(),
        "T06 re-poll = same key"
    );
    assert_ne!(accept.idempotency_key(), flip.idempotency_key());
    assert_eq!(
        accept.idempotency_key().bar_close_time,
        Ts(H1_OPEN.0 + HOUR)
    );
}

#[test]
fn episode_geometry_is_an_ordered_band() {
    let geom = |lo, mid, hi, eps, a| {
        EpisodeGeom::try_from(EpisodeGeomFields {
            lo: Px(lo),
            hi: Px(hi),
            mid: Px(mid),
            eps: Px(eps),
            a_f64: a,
        })
    };
    assert!(geom(100, 150, 200, 1, 366.3).is_ok());
    assert!(geom(100, 250, 200, 1, 366.3).is_err());
    assert!(geom(100, 150, 200, 0, 366.3).is_err());
    assert!(geom(100, 150, 200, 1, f64::NAN).is_err());
    let json = serde_json::to_value(geom(100, 150, 200, 1, 366.3).unwrap()).unwrap();
    assert_eq!(
        json["a_f64"],
        json!(36_630_000_000_i64),
        "stat serializes as its §5-2 e8 hash input"
    );
}

fn zone_fields(role: StructuralRole, role_history: Vec<RoleChange>) -> LevelZoneFields {
    LevelZoneFields {
        level_id: LevelId(42),
        revision: Revision(3),
        symbol: Symbol::BTC,
        producer: LevelProducer::SwingPivot,
        tf: Tf::H4,
        lo: Px(7_729_120_000_000),
        hi: Px(7_747_740_000_000),
        mid: Px(7_738_430_000_000),
        formed_at: H1_OPEN,
        confirmed_at: Ts(H1_OPEN.0 + 4 * HOUR),
        available_at: Ts(H1_OPEN.0 + 4 * HOUR),
        touches: vec![],
        reactions: vec![],
        structural_role: role,
        role_history,
        strength: Strength {
            tf_grade: Tf::H4,
            reaction_x_hold_f64: 1.25,
            touch_fatigue: 1,
            recency: H1_OPEN,
        },
        blocking: true,
        grade: Grade::Major,
    }
}

#[test]
fn level_zone_role_changes_only_by_recorded_flips() {
    let flip = |at, from, to| RoleChange {
        at: Ts(at),
        from,
        to,
    };
    let (support, resistance) = (StructuralRole::Support, StructuralRole::Resistance);
    let t1 = H1_OPEN.0 + 8 * HOUR;
    let t2 = H1_OPEN.0 + 16 * HOUR;
    assert!(LevelZone::try_from(zone_fields(resistance, vec![])).is_ok());
    let flipped = vec![flip(t1, resistance, support)];
    assert!(LevelZone::try_from(zone_fields(support, flipped.clone())).is_ok());
    assert!(
        LevelZone::try_from(zone_fields(resistance, flipped)).is_err(),
        "current role must be the last flip's target (no relabel by price position)"
    );
    let chain = vec![flip(t1, resistance, support), flip(t2, support, resistance)];
    assert!(LevelZone::try_from(zone_fields(resistance, chain)).is_ok());
    let broken_chain = vec![flip(t1, resistance, support), flip(t2, resistance, support)];
    assert!(LevelZone::try_from(zone_fields(support, broken_chain)).is_err());
    let backwards = vec![flip(t2, resistance, support), flip(t1, support, resistance)];
    assert!(LevelZone::try_from(zone_fields(resistance, backwards)).is_err());
    assert!(LevelZone::try_from(zone_fields(support, vec![flip(t1, support, support)])).is_err());
}

fn card_fields(kind: CardKind, variant: CardVariant, side: Side) -> ScenarioCardFields {
    let (thesis, emergency) = match side {
        Side::Long => (Px(7_720_000_000_000), Px(7_700_000_000_000)),
        Side::Short => (Px(8_220_000_000_000), Px(8_240_000_000_000)),
    };
    ScenarioCardFields {
        card_id: CardId(9),
        revision: Revision(1),
        symbol: Symbol::BTC,
        scenario_tf: Tf::H1,
        view_id: VIEW,
        track_id: LevelTrackId(7),
        episode_id: EpisodeId(3),
        touch_id: None,
        structural_role: StructuralRole::Support,
        side,
        kind,
        variant,
        lifecycle: ScenarioLifecycle::Armed,
        alignment: Alignment::Neutral,
        map_bias_source: MapBiasSource::Range,
        rank: Rank::Primary,
        approach_character: None,
        evidence_score_f64: 0.5,
        calibrated_probability: None,
        anchor_zone: ZoneBand {
            lo: Px(7_729_120_000_000),
            hi: Px(7_747_740_000_000),
        },
        pinned_geometry: None,
        anchor_strength: None,
        anchor_line: None,
        stages: vec![
            EntryStage::Scout,
            EntryStage::Confirmation,
            EntryStage::Conviction,
        ],
        thesis_px: thesis,
        emergency_px: emergency,
        targets: Targets {
            t1: FirstTargetRef::View {
                view_id: ViewId {
                    level_id: LevelId(43),
                    sub_index: 0,
                },
            },
            t1_near: Px(7_813_170_000_000),
            t2: SecondTarget::BlueSky {
                virtual_px: Px(7_900_000_000_000),
            },
        },
        net_room_r: Rate(80_000_000),
        allowed_recipes: vec![],
        supporting_evidence: vec![],
        conflicting_evidence: vec![],
        tags: BTreeSet::new(),
        ttl_bars: 24,
        pin: CardPin {
            package: None,
            map_revision: Revision(7),
            recipe_versions: vec![],
            config_hash: Digest32([7; 32]),
            emergency_px: emergency,
            calibration_artifact_id: None,
        },
        created_at: H1_OPEN,
        revised_at: H1_OPEN,
    }
}

#[test]
fn card_kind_fixes_side_branch_and_approach() {
    assert_eq!(
        [CardKind::SB, CardKind::SX, CardKind::RB, CardKind::RF].map(CardKind::pair),
        [CardKind::SX, CardKind::SB, CardKind::RF, CardKind::RB]
    );
    assert_eq!(CardKind::RF.branch(), Branch::Rejection);
    assert_eq!(CardKind::RB.side(), Side::Long);
    let card =
        ScenarioCard::try_from(card_fields(CardKind::SB, CardVariant::SbS, Side::Long)).unwrap();
    assert_eq!(card.branch(), Branch::Rejection);
    assert_eq!(serde_json::to_value(card.kind).unwrap(), "SC-SB");
    assert_eq!(serde_json::to_value(card.variant).unwrap(), "SB-S");
    assert!(
        ScenarioCard::try_from(card_fields(CardKind::RF, CardVariant::RfU, Side::Short)).is_ok()
    );
    assert!(
        ScenarioCard::try_from(card_fields(CardKind::SB, CardVariant::RbR, Side::Long)).is_err(),
        "variant of another kind"
    );
    assert!(
        ScenarioCard::try_from(card_fields(CardKind::SX, CardVariant::SxA, Side::Long)).is_err(),
        "SX is short"
    );
}

#[test]
fn card_emergency_line_lies_beyond_the_thesis_line() {
    let mut inside = card_fields(CardKind::SB, CardVariant::SbR, Side::Long);
    inside.emergency_px = inside.thesis_px;
    assert!(
        ScenarioCard::try_from(inside).is_err(),
        "|entry − E| > |entry − I| + tick"
    );
    let mut unordered = card_fields(CardKind::SB, CardVariant::SbR, Side::Long);
    unordered.stages = vec![EntryStage::Confirmation, EntryStage::Scout];
    assert!(ScenarioCard::try_from(unordered).is_err());
    let mut four_hour_card = card_fields(CardKind::SB, CardVariant::SbR, Side::Long);
    four_hour_card.scenario_tf = Tf::D1;
    assert!(
        ScenarioCard::try_from(four_hour_card).is_err(),
        "cards are 1H or 4H"
    );
    let mut probability = card_fields(CardKind::SB, CardVariant::SbR, Side::Long);
    probability.calibrated_probability = Some(Rate(100_000_001));
    assert!(ScenarioCard::try_from(probability).is_err());
    let mut unpinned_touch = card_fields(CardKind::SB, CardVariant::SbR, Side::Long);
    unpinned_touch.touch_id = Some(TouchId(9));
    assert!(
        ScenarioCard::try_from(unpinned_touch).is_err(),
        "a touch-bound card pins the episode geometry"
    );
}

#[test]
fn scenario_revision_is_append_only() {
    let revision = |from, to| {
        ScenarioRevision::try_from(ScenarioRevisionFields {
            card_id: CardId(9),
            from: Revision(from),
            to: Revision(to),
            kind: ScenarioRevisionKind::Revised,
            cause: RevisionCause::MapRevision {
                map_revision: Revision(8),
            },
        })
    };
    assert!(revision(1, 2).is_ok());
    assert!(revision(2, 2).is_err());
    assert!(revision(3, 2).is_err());
    assert!(revision(u64::MAX, 0).is_err());
}

fn limit_policy(side: Side) -> LimitPolicy {
    LimitPolicy {
        side,
        post_only: true,
        peg_to_best: true,
        cap_px: Px(8_199_500_000_000),
        room_limit_px: Px(8_199_000_000_000),
        time_box_end: Ts(H1_OPEN.0 + HOUR),
        touch_peg: false,
    }
}

#[test]
fn entry_intent_hash_is_its_content_digest() {
    let body = EntryIntentBody {
        package: None,
        card_id: CardId(9),
        symbol: Symbol::ETH,
        stage: EntryStage::Confirmation,
        side: Side::Short,
        zone_band: ZoneBand {
            lo: Px(8_200_000_000_000),
            hi: Px(8_220_000_000_000),
        },
        limit_policy: limit_policy(Side::Short),
        expiry: Ts(H1_OPEN.0 + HOUR),
    };
    let intent = EntryIntent::seal(body.clone()).unwrap();
    assert_eq!(
        EntryIntent::seal(body.clone()).unwrap(),
        intent,
        "same content, same key"
    );
    assert_eq!(
        limit_policy(Side::Short).price_bound(),
        Px(8_199_500_000_000),
        "short: max(floor, p*)"
    );
    assert_eq!(
        limit_policy(Side::Long).price_bound(),
        Px(8_199_000_000_000),
        "long: min(cap, p*)"
    );
    let mut tampered = serde_json::to_value(&intent).unwrap();
    tampered["body"]["expiry"] = json!(H1_OPEN.0 + 2 * HOUR);
    assert!(serde_json::from_value::<EntryIntent>(tampered).is_err());
    let mut crossed = body;
    crossed.limit_policy = limit_policy(Side::Long);
    assert!(EntryIntent::seal(crossed).is_err());
}
