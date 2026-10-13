//! Dedupe, admission key and in-symbol arbitration (STRATEGY §5 SC-CORE 생성 조건 ⑥ · 「심볼 안
//! 충돌 해소」 · 「5심볼 동시 신호 배분」; PLAN I26 C50-04, T70 · T71 · T72).
mod book_fixture;

use std::collections::BTreeSet;

use book_fixture::*;
use crypto_domain::campaign::CampaignLifecycle;
use crypto_domain::ids::{CampaignId, CardId, Digest32, EpisodeId, LevelTrackId, Revision};
use crypto_domain::level::{ApproachSide, LevelEventKind, LsmPhase, LsmRow, StructuralRole};
use crypto_domain::num::{E8, Rate};
use crypto_domain::scenario::{
    CardKind, CardPin, CardVariant, EntryStage, FirstTargetRef, ScenarioCard, ScenarioCardFields,
    ScenarioLifecycle, SecondTarget, Targets, ZoneBand,
};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, MapBiasSource, Rank};
use crypto_scenario::arbitrate::{
    Absorber, ArbitrationDecision, CampaignContext, ConfirmEvidence, DenyReason, EntryCardFacts,
    admission_key, arbitrate_symbol,
};
use crypto_scenario::book::{ScenarioBook, WhyNot};

struct Spec {
    id: u64,
    symbol: Symbol,
    stf: Tf,
    kind: CardKind,
    rank: Rank,
    alignment: Alignment,
    net: i64,
    level: u64,
}

fn spec(id: u64, kind: CardKind, level: u64) -> Spec {
    Spec {
        id,
        symbol: Symbol::BTC,
        stf: Tf::H1,
        kind,
        rank: Rank::Primary,
        alignment: Alignment::Neutral,
        net: 100,
        level,
    }
}

fn card(spec: &Spec) -> Fallible<ScenarioCard> {
    let side = spec.kind.side();
    let variant = match spec.kind {
        CardKind::SB => CardVariant::SbR,
        CardKind::SX => CardVariant::SxA,
        CardKind::RB => CardVariant::RbR,
        CardKind::RF => CardVariant::RfR,
    };
    let (thesis, emergency) = match side {
        Side::Long => (px(975), px(925)),
        Side::Short => (px(1075), px(1125)),
    };
    Ok(ScenarioCard::try_from(ScenarioCardFields {
        card_id: CardId(spec.id),
        revision: Revision(1),
        symbol: spec.symbol,
        scenario_tf: spec.stf,
        view_id: vid(spec.level),
        track_id: LevelTrackId(spec.id),
        episode_id: EpisodeId(1),
        touch_id: None,
        structural_role: StructuralRole::Support,
        side,
        kind: spec.kind,
        variant,
        lifecycle: ScenarioLifecycle::Armed,
        alignment: spec.alignment,
        map_bias_source: MapBiasSource::Range,
        rank: spec.rank,
        approach_character: None,
        evidence_score_f64: 0.0,
        calibrated_probability: None,
        anchor_zone: ZoneBand {
            lo: px(1000),
            hi: px(1050),
        },
        pinned_geometry: None,
        anchor_strength: None,
        anchor_line: None,
        stages: vec![EntryStage::Confirmation],
        thesis_px: thesis,
        emergency_px: emergency,
        targets: Targets {
            t1: FirstTargetRef::View { view_id: vid(R) },
            t1_near: px(1400),
            t2: SecondTarget::BlueSky {
                virtual_px: px(1800),
            },
        },
        net_room_r: Rate(spec.net * E8 / 100),
        allowed_recipes: Vec::new(),
        supporting_evidence: Vec::new(),
        conflicting_evidence: Vec::new(),
        tags: BTreeSet::new(),
        ttl_bars: 24,
        pin: CardPin {
            package: None,
            map_revision: Revision(1),
            recipe_versions: Vec::new(),
            config_hash: Digest32([3; 32]),
            emergency_px: emergency,
            calibration_artifact_id: None,
        },
        created_at: hour(1),
        revised_at: hour(1),
    })?)
}

/// `admission_key` order: rank, then alignment WITH > NEUTRAL > AGAINST, then net_room_r
/// descending, then 4H > 1H, then symbol BTC … BNB, then card_id.
#[test]
fn admission_key_orders_rank_alignment_room_stf_symbol_card() -> TestResult {
    let base = |id| spec(id, CardKind::SB, S);
    let specs = [
        Spec {
            rank: Rank::Secondary,
            alignment: Alignment::With,
            net: 500,
            ..base(1)
        },
        Spec {
            alignment: Alignment::Against,
            net: 500,
            ..base(2)
        },
        Spec {
            alignment: Alignment::With,
            net: 90,
            ..base(3)
        },
        Spec {
            alignment: Alignment::With,
            net: 120,
            ..base(4)
        },
        Spec {
            alignment: Alignment::With,
            net: 90,
            stf: Tf::H4,
            ..base(5)
        },
        Spec {
            alignment: Alignment::With,
            net: 90,
            stf: Tf::H4,
            symbol: Symbol::ETH,
            ..base(6)
        },
        Spec {
            alignment: Alignment::With,
            net: 90,
            stf: Tf::H4,
            symbol: Symbol::ETH,
            ..base(7)
        },
    ];
    let cards: Vec<ScenarioCard> = specs.iter().map(card).collect::<Fallible<_>>()?;
    let mut order: Vec<&ScenarioCard> = cards.iter().collect();
    order.sort_by_key(|card| admission_key(card));
    let ids: Vec<u64> = order.iter().map(|card| card.card_id.0).collect();
    assert_eq!(ids, vec![4, 5, 6, 7, 3, 2, 1]);
    Ok(())
}

/// T70: an open long campaign denies a short card; a WORKING long (no fill yet) does not — the
/// first fill occupies the symbol.
#[test]
fn t70_open_opposite_campaign_denies_working_does_not() -> TestResult {
    let short = card(&spec(1, CardKind::SX, S))?;
    for (lifecycle, expected) in [
        (
            CampaignLifecycle::Open,
            ArbitrationDecision::Deny(DenyReason::OppositeCampaignOpen),
        ),
        (
            CampaignLifecycle::Reducing,
            ArbitrationDecision::Deny(DenyReason::OppositeCampaignOpen),
        ),
        (CampaignLifecycle::Working, ArbitrationDecision::Admit),
    ] {
        let view = campaign(3, Side::Long, lifecycle, CardId(99), vid(D), vid(40));
        let contexts = [CampaignContext {
            view: &view,
            entry: None,
        }];
        let verdicts = arbitrate_symbol(&[&short], &contexts);
        assert_eq!(verdicts[0].decision, expected, "{lifecycle:?}");
    }
    Ok(())
}

/// T71: an entry card on the open campaign's T1 zone is suppressed (PYRAMID ① only).
#[test]
fn t71_entry_card_in_the_open_campaigns_t1_zone_is_suppressed() -> TestResult {
    let breakout = card(&spec(1, CardKind::RB, R))?;
    let view = campaign(
        3,
        Side::Long,
        CampaignLifecycle::Open,
        CardId(99),
        vid(S),
        vid(R),
    );
    let contexts = [CampaignContext {
        view: &view,
        entry: None,
    }];
    let verdicts = arbitrate_symbol(&[&breakout], &contexts);
    assert_eq!(
        verdicts[0].decision,
        ArbitrationDecision::Deny(DenyReason::T1ZoneOwned)
    );
    Ok(())
}

/// T72: same level, same side — a live campaign absorbs the late card as evidence (R 0), and
/// between candidates of one step the 4H card wins; a different level is a separate campaign.
#[test]
fn t72_same_level_same_side_is_one_campaign() -> TestResult {
    let late_4h = card(&Spec {
        stf: Tf::H4,
        ..spec(1, CardKind::SB, S)
    })?;
    let view = campaign(
        3,
        Side::Long,
        CampaignLifecycle::Open,
        CardId(99),
        vid(S),
        vid(R),
    );
    let entry = Some(EntryCardFacts {
        stf: Tf::H1,
        branch: crypto_domain::scenario::Branch::Rejection,
    });
    let contexts = [CampaignContext { view: &view, entry }];
    let verdicts = arbitrate_symbol(&[&late_4h], &contexts);
    let absorbed = ArbitrationDecision::Absorb {
        into: Absorber::Campaign(CampaignId(3)),
        evidence: Some(ConfirmEvidence::HtfConfirms),
    };
    assert_eq!(verdicts[0].decision, absorbed);

    let one_h = card(&spec(2, CardKind::SB, S))?;
    let four_h = card(&Spec {
        stf: Tf::H4,
        net: 50,
        ..spec(3, CardKind::SB, S)
    })?;
    let other_level = card(&spec(4, CardKind::SB, D))?;
    let verdicts = arbitrate_symbol(&[&one_h, &four_h, &other_level], &[]);
    let decision = |id| {
        verdicts
            .iter()
            .find(|v| v.card_id == CardId(id))
            .map(|v| v.decision)
    };
    assert_eq!(decision(3), Some(ArbitrationDecision::Admit));
    let into_4h = ArbitrationDecision::Absorb {
        into: Absorber::Card(CardId(3)),
        evidence: Some(ConfirmEvidence::LtfConfirms),
    };
    assert_eq!(decision(2), Some(into_4h));
    assert_eq!(decision(4), Some(ArbitrationDecision::Admit));
    Ok(())
}

/// T72 in the book (⑥ across sTFs): 1H and 4H approach the same level in one step — the 4H pair
/// is created, the 1H candidates are DUPLICATE evidence of the 4H cards (LTF_CONFIRMS).
#[test]
fn t72_same_bar_4h_card_wins_the_dedupe_key() -> TestResult {
    let above = ApproachSide::Above;
    let (track_1h, track_4h) = (LevelTrackId(101), LevelTrackId(401));
    let views_4h = view_set_on(
        Tf::H4,
        hour(0),
        vec![
            view_on(Tf::H4, D, 700, 750, A_S, true)?,
            view_on(Tf::H4, S, 1000, 1050, A_S, true)?,
            view_on(Tf::H4, R, 1400, 1450, A_S, true)?,
        ],
    )?;
    let four = StfData::new(
        views_4h,
        vec![state(
            track_4h,
            vid(S),
            Tf::H4,
            LsmPhase::Approaching,
            above,
            1,
            None,
        )],
        vec![event(
            LevelEventKind::LevelApproach,
            LsmRow::L01,
            on(track_4h, vid(S), Tf::H4),
            1,
            None,
            hour(0),
        )?],
    );
    let one = StfData::new(
        standard_views(hour(0))?,
        vec![state(
            track_1h,
            vid(S),
            Tf::H1,
            LsmPhase::Approaching,
            above,
            1,
            None,
        )],
        vec![event(
            LevelEventKind::LevelApproach,
            LsmRow::L01,
            on(track_1h, vid(S), Tf::H1),
            1,
            None,
            hour(0),
        )?],
    );
    let mut book = ScenarioBook::create();
    let out = run_step(
        &mut book,
        hour(0),
        &[SymbolData::btc(vec![one, four])],
        &Extras::default(),
    )?;
    assert_eq!(out.revisions.len(), 2);
    assert!(out.revisions.iter().all(|r| r.card.scenario_tf == Tf::H4));
    assert_eq!(out.funnel.len(), 2);
    for record in &out.funnel {
        let winner = out
            .revisions
            .iter()
            .find(|r| r.card.kind == record.kind)
            .ok_or("winner")?;
        let expected = WhyNot::Duplicate {
            into: Absorber::Card(winner.card.card_id),
            evidence: Some(ConfirmEvidence::LtfConfirms),
        };
        assert_eq!((record.stf, record.reason), (Tf::H1, expected));
    }
    Ok(())
}
