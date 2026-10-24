//! ScenarioBook lifecycle, gate, stages and tags (STRATEGY §5 SC-CORE 생성 조건 · 상태 3축과 카드
//! 수명 · 재진입과 TTL · 진입 단계 × 카드 · 창·결손; PLAN I26 C50-01 · C50-02 · C50-03 ·
//! C50-05; T08c T11 T29a T30 T37c T42c T59 T60 T63 T64 T66). Synthetic map: `book_fixture`.
mod book_fixture;
#[path = "scenario_book/create_retry.rs"]
mod create_retry;

use book_fixture::*;
use crypto_domain::campaign::CampaignLifecycle;
use crypto_domain::capability::CapabilityState;
use crypto_domain::ids::{LevelTrackId, TouchId};
use crypto_domain::level::{ApproachSide, LevelEventKind, LsmPhase, LsmRow};
use crypto_domain::num::{E8, Rate, Ts};
use crypto_domain::scenario::{
    CardKind, CardTag, CardVariant, EntryStage, FirstTargetRef, RevisionCause, ScenarioCard,
    ScenarioLifecycle, ScenarioRevisionKind, SecondTarget, ZoneBand,
};
use crypto_domain::symbol::Side;
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Direction, MapBias, MapBiasSource, Rank};
use crypto_map::targets::{AnchorRule, ApproachOrigin};
use crypto_scenario::arbitrate::{ArbitrationDecision, DenyReason};
use crypto_scenario::book::{CardSignal, FillFact, ProvisionalOrigin, ScenarioBook, WhyNot};
use crypto_scenario::cards::{PyramidEligibility, StageAnchor, StagePlanEntry};
use crypto_scenario::risk_geometry::RoomVerdict;
use crypto_scenario::tags::NotReadyCause;

/// T30: a support approach arms SB and SX together; HELD triggers SB and invalidates SX
/// (INVALIDATED(PAIR)), which stays recorded as the watcher of the pair.
#[test]
fn t30_support_approach_arms_a_pair_and_held_invalidates_the_partner() -> TestResult {
    let mut book = ScenarioBook::create();
    let out = run_step(
        &mut book,
        hour(1),
        &btc_1h(vec![approaching()], vec![approach(hour(1))?], hour(1))?,
        &Extras::default(),
    )?;
    assert_eq!(out.revisions.len(), 2);
    assert!(
        out.revisions
            .iter()
            .all(|r| r.revision.kind == ScenarioRevisionKind::Created)
    );
    let (sb, sx) = (card_of(&out, CardKind::SB)?, card_of(&out, CardKind::SX)?);
    for card in [&sb, &sx] {
        assert_eq!(card.lifecycle, ScenarioLifecycle::Armed);
        assert_eq!(card.touch_id, None);
        assert_eq!(card.approach_side(), ApproachSide::Above);
    }
    assert_eq!(
        (sb.rank, sx.rank),
        (Rank::Primary, Rank::Secondary),
        "NEUTRAL row 2"
    );
    assert_eq!(
        book.read_card(sb.card_id)?.ok_or("sb")?.pair,
        Some(sx.card_id)
    );
    assert_eq!((sb.thesis_px, sb.emergency_px), (px(975), px(925)));
    assert_eq!(sb.targets.t1_near, px(1400));
    assert_eq!(
        (sx.thesis_px, sx.emergency_px, sx.targets.t1_near),
        (px(1075), px(1125), px(750))
    );

    let touch = on_s(
        LevelEventKind::Touch,
        LsmRow::L02,
        1,
        Some(TOUCH_A),
        hour(2),
    )?;
    let out = run_step(
        &mut book,
        hour(2),
        &btc_1h(vec![testing(TOUCH_A, 1)?], vec![touch], hour(2))?,
        &Extras::default(),
    )?;
    assert_eq!(out.revisions.len(), 2, "both cards bind the touch");
    for record in &out.revisions {
        assert_eq!(record.revision.kind, ScenarioRevisionKind::Revised);
        assert_eq!(record.card.touch_id, Some(TOUCH_A));
        assert!(record.card.pinned_geometry.is_some());
    }

    let held = on_s(
        LevelEventKind::LevelHeld,
        LsmRow::L06,
        1,
        Some(TOUCH_A),
        hour(3),
    )?;
    let out = run_step(
        &mut book,
        hour(3),
        &btc_1h(vec![testing(TOUCH_A, 1)?], vec![held], hour(3))?,
        &Extras::default(),
    )?;
    let sb_after = card_of(&out, CardKind::SB)?;
    let sx_after = card_of(&out, CardKind::SX)?;
    assert_eq!(
        (sb_after.lifecycle, sb_after.variant),
        (ScenarioLifecycle::Triggered, CardVariant::SbR)
    );
    assert_eq!(sx_after.lifecycle, ScenarioLifecycle::Invalidated);
    let sx_revision = out
        .revisions
        .iter()
        .find(|r| r.card.kind == CardKind::SX)
        .ok_or("sx")?;
    assert_eq!(sx_revision.revision.kind, ScenarioRevisionKind::Invalidated);
    assert!(matches!(
        sx_revision.revision.cause,
        RevisionCause::LevelEvent(_)
    ));
    assert_eq!(out.verdicts.len(), 1);
    assert_eq!(out.verdicts[0].decision, ArbitrationDecision::Admit);
    assert_eq!(book.read_open_card_ids(), vec![sb.card_id]);
    Ok(())
}

/// T30 / T70: with its own fill the partner is not invalidated by the other branch; the
/// triggered short against the open long campaign is DENY `OPPOSITE_CAMPAIGN_OPEN` (recorded).
#[test]
fn t70_filled_partner_survives_and_the_opposite_trigger_is_denied() -> TestResult {
    let (mut book, sb, sx) = bound_pair()?;
    let accept = on_s(
        LevelEventKind::Accept,
        LsmRow::L10,
        1,
        Some(TOUCH_A),
        hour(2),
    )?;
    let extras = Extras {
        campaigns: vec![campaign(
            7,
            Side::Long,
            CampaignLifecycle::Open,
            sb.card_id,
            vid(S),
            vid(R),
        )],
        fills: vec![FillFact {
            card_id: sb.card_id,
            stage: EntryStage::Scout,
            at: hour(2),
        }],
        ..Extras::default()
    };
    let out = run_step(
        &mut book,
        hour(2),
        &btc_1h(vec![testing(TOUCH_A, 1)?], vec![accept], hour(2))?,
        &extras,
    )?;
    assert_eq!(
        card_of(&out, CardKind::SX)?.lifecycle,
        ScenarioLifecycle::Triggered
    );
    assert!(
        last_of(&out, CardKind::SB).is_none(),
        "SB with a fill is not invalidated"
    );
    let verdict = out
        .verdicts
        .iter()
        .find(|v| v.card_id == sx.card_id)
        .ok_or("verdict")?;
    assert_eq!(
        verdict.decision,
        ArbitrationDecision::Deny(DenyReason::OppositeCampaignOpen)
    );
    Ok(())
}

/// T59: at TTL (1H 24 closes) a card without fill EXPIRES; a filled, untriggered card is not
/// expired but signals EXIT `SCOUT_UNCONFIRMED` once.
#[test]
fn t59_ttl_expires_the_empty_card_and_signals_the_filled_one() -> TestResult {
    // D-6 ⓑ (engine v63): the filled card's TTL counts from its hour-2 fill (signal at hour 26);
    // the earlier arms count from its creation (hour 25). The empty card expires at hour 25 on both.
    for from_fill in [true, false] {
        let mut policy = policy();
        policy.scout_ttl_from_fill = from_fill;
        let (mut book, sb, sx) = bound_pair()?;
        let quiet = |at| btc_1h(vec![testing(TOUCH_A, 1)?], vec![], at);
        let fill = Extras {
            fills: vec![FillFact {
                card_id: sb.card_id,
                stage: EntryStage::Scout,
                at: hour(2),
            }],
            ..Extras::default()
        };
        let step = |book: &mut ScenarioBook,
                    at: Ts,
                    extras: &Extras|
         -> Fallible<crypto_scenario::book::StepOutput> {
            Ok(run_step_with(book, at, &quiet(at)?, extras, &policy)?)
        };
        step(&mut book, hour(2), &fill)?;
        let before = step(&mut book, hour(24), &Extras::default())?;
        assert!(
            before.revisions.is_empty() && before.signals.is_empty(),
            "23 closes"
        );
        // The entry layer reads the same origin (`read_card` → trigger `ttl_end`; 2026-10-19
        // pre-build review): the filled card's CONFIRMATION is not refused at hour 25.
        let deadline = book
            .read_card(sb.card_id)?
            .ok_or("SB open")?
            .ttl_deadline;
        assert_eq!(deadline, if from_fill { hour(26) } else { hour(25) });
        let at_ttl = step(&mut book, hour(25), &Extras::default())?;
        let sx_after = card_of(&at_ttl, CardKind::SX)?;
        assert_eq!(sx_after.lifecycle, ScenarioLifecycle::Expired);
        assert_eq!(
            at_ttl.revisions[0].revision.cause,
            RevisionCause::TtlElapsed { at: hour(25) }
        );
        assert!(last_of(&at_ttl, CardKind::SB).is_none());
        let signalled = if from_fill {
            assert!(at_ttl.signals.is_empty(), "the fill's TTL runs to hour 26");
            step(&mut book, hour(26), &Extras::default())?
        } else {
            at_ttl
        };
        let decided_at = if from_fill { hour(26) } else { hour(25) };
        let signal = CardSignal::ScoutUnconfirmed {
            card_id: sb.card_id,
            decided_at,
        };
        assert_eq!(signalled.signals, vec![signal]);
        let later = step(&mut book, hour(27), &Extras::default())?;
        assert!(later.signals.is_empty(), "signalled once");
        assert_eq!(book.read_open_card_ids(), vec![sb.card_id]);
        assert!(book.read_card(sx.card_id)?.is_none());
    }
    Ok(())
}

/// T60: after the TTL expiry a new TOUCH on the still-testing level makes a new card_id; the old
/// touch never makes another card.
#[test]
fn t60_new_touch_after_expiry_makes_a_new_card() -> TestResult {
    let (mut book, sb, _) = bound_pair()?;
    let expired = run_step(
        &mut book,
        hour(25),
        &btc_1h(vec![testing(TOUCH_A, 1)?], vec![], hour(25))?,
        &Extras::default(),
    )?;
    assert_eq!(expired.revisions.len(), 2);
    let touch = on_s(
        LevelEventKind::Touch,
        LsmRow::L02,
        2,
        Some(TOUCH_B),
        hour(26),
    )?;
    let out = run_step(
        &mut book,
        hour(26),
        &btc_1h(vec![testing(TOUCH_B, 2)?], vec![touch], hour(26))?,
        &Extras::default(),
    )?;
    let new_sb = card_of(&out, CardKind::SB)?;
    assert_ne!(new_sb.card_id, sb.card_id);
    assert_eq!((new_sb.touch_id, new_sb.revision.0), (Some(TOUCH_B), 1));
    let replay = approach_and_touch(TOUCH_A, hour(1))?;
    let again = run_step(
        &mut book,
        hour(27),
        &btc_1h(vec![testing(TOUCH_B, 2)?], replay, hour(27))?,
        &Extras::default(),
    )?;
    assert!(again.revisions.is_empty() && again.funnel.is_empty());
    Ok(())
}

/// T29a: the rebound card has no room to the near resistance (ROOM_FAIL, funnel only); the
/// resistance zone's breakout card is ARMED and the support's breakdown card too.
#[test]
fn t29a_no_rebound_card_without_room_breakout_card_armed() -> TestResult {
    let track_r = LevelTrackId(200);
    let views = view_set_on(
        Tf::H1,
        hour(1),
        vec![
            view(D, 700, 750)?,
            view(S, 1000, 1050)?,
            view(R, 1100, 1150)?,
            view(40, 1500, 1550)?,
        ],
    )?;
    let below = ApproachSide::Below;
    let states = vec![
        approaching(),
        state(
            track_r,
            vid(R),
            Tf::H1,
            LsmPhase::Approaching,
            below,
            1,
            None,
        ),
    ];
    let events = vec![
        approach(hour(1))?,
        event(
            LevelEventKind::LevelApproach,
            LsmRow::L01,
            on(track_r, vid(R), Tf::H1),
            1,
            None,
            hour(1),
        )?,
    ];
    let mut data = StfData::new(views, states, events);
    data.last_px = px(1080);
    let out = run_step(
        &mut book_new(),
        hour(1),
        &[SymbolData::btc(vec![data])],
        &Extras::default(),
    )?;
    assert_eq!(
        kinds_of(&out),
        [CardKind::SX, CardKind::RB].into_iter().collect()
    );
    let sb = out
        .funnel
        .iter()
        .find(|f| f.kind == CardKind::SB)
        .ok_or("sb funnel")?;
    assert_eq!(sb.reason, WhyNot::RoomFail);
    let reading = sb.gate.ok_or("gate numbers")?;
    assert_eq!(
        (reading.entry, reading.t1_near, reading.verdict),
        (px(1065), px(1100), RoomVerdict::RoomFail)
    );
    let rf = out
        .funnel
        .iter()
        .find(|f| f.kind == CardKind::RF)
        .ok_or("rf funnel")?;
    assert_eq!(rf.reason, WhyNot::RoomFail);
    Ok(())
}

/// T63: the nearest blocking view is T1 even when a MINOR with too little room; the far MAJOR is
/// never used instead (funnel ROOM_FAIL at T1_near = the MINOR's edge).
#[test]
fn t63_nearest_blocking_is_never_skipped() -> TestResult {
    let views = view_set_on(
        Tf::H1,
        hour(1),
        vec![
            view(D, 700, 750)?,
            view(S, 1000, 1050)?,
            view(41, 1100, 1120)?,
            view(42, 1500, 1550)?,
        ],
    )?;
    let mut data = StfData::new(views, vec![approaching()], vec![approach(hour(1))?]);
    data.last_px = px(1080);
    let out = run_step(
        &mut book_new(),
        hour(1),
        &[SymbolData::btc(vec![data])],
        &Extras::default(),
    )?;
    let sb = out
        .funnel
        .iter()
        .find(|f| f.kind == CardKind::SB)
        .ok_or("sb funnel")?;
    assert_eq!(sb.reason, WhyNot::RoomFail);
    assert_eq!(sb.gate.ok_or("gate")?.t1_near, px(1100));
    Ok(())
}

/// T64: an unconfirmed approach-origin high 24 above the entry is T1 (band `[p − w_m, p]`), so
/// the rebound card is not created.
#[test]
fn t64_unconfirmed_approach_origin_high_is_t1_and_blocks_the_card() -> TestResult {
    let mut data = StfData::new(
        standard_views(hour(1))?,
        vec![approaching()],
        vec![approach(hour(1))?],
    );
    let origin = ApproachOrigin {
        kind: CardKind::SB,
        extreme_px: px(1089),
        bar_open: hour(-3),
        available_at: hour(-2),
        lo: px(1039),
        hi: px(1089),
    };
    data.origins = vec![ProvisionalOrigin {
        anchor: vid(S),
        origin,
    }];
    let out = run_step(
        &mut book_new(),
        hour(1),
        &[SymbolData::btc(vec![data])],
        &Extras::default(),
    )?;
    assert_eq!(kinds_of(&out), [CardKind::SX].into_iter().collect());
    let sb = out
        .funnel
        .iter()
        .find(|f| f.kind == CardKind::SB)
        .ok_or("sb funnel")?;
    assert_eq!(
        (sb.reason, sb.gate.ok_or("gate")?.t1_near),
        (WhyNot::RoomFail, px(1039))
    );
    Ok(())
}

/// T66: a blocking view confirmed between the entry band and T1 → REVISED(T1 := that view, T2 :=
/// the old T1); the card stays ARMED even though the room to the new T1 is below the minimum
/// (the stage re-check at posting decides, T67).
#[test]
fn t66_new_blocking_between_entry_and_t1_revises_t1() -> TestResult {
    let (mut book, sb, _) = bound_pair()?;
    let views = view_set_on(
        Tf::H1,
        hour(2),
        vec![
            view(D, 700, 750)?,
            view(S, 1000, 1050)?,
            view(43, 1200, 1230)?,
            view(R, 1400, 1450)?,
        ],
    )?;
    let data = StfData::new(views, vec![testing(TOUCH_A, 1)?], vec![]);
    let out = run_step(
        &mut book,
        hour(2),
        &[SymbolData::btc(vec![data])],
        &Extras::default(),
    )?;
    assert_eq!(
        out.revisions.len(),
        1,
        "only the long side has the new view in its way"
    );
    let revised = card_of(&out, CardKind::SB)?;
    assert_eq!(
        out.revisions[0].revision.kind,
        ScenarioRevisionKind::Revised
    );
    assert_eq!(
        revised.targets.t1,
        FirstTargetRef::View { view_id: vid(43) }
    );
    assert_eq!(revised.targets.t1_near, px(1200));
    assert_eq!(
        revised.targets.t2,
        SecondTarget::View {
            view_id: vid(R),
            near: px(1400)
        }
    );
    assert_eq!(revised.lifecycle, ScenarioLifecycle::Armed);
    assert!(
        revised.net_room_r < Rate(E8),
        "room to the new T1 below NEUTRAL 1.0"
    );
    assert_eq!(
        (revised.thesis_px, revised.emergency_px),
        (sb.thesis_px, sb.emergency_px)
    );
    Ok(())
}

/// Lifecycle row "ARMED + 뷰 기하 변경(APPROACHING 중) → REVISED, 게이트 실패 → INVALIDATED(ROOM)".
#[test]
fn approaching_geometry_change_revises_then_invalidates_on_gate_failure() -> TestResult {
    let mut book = book_new();
    run_step(
        &mut book,
        hour(1),
        &btc_1h(vec![approaching()], vec![approach(hour(1))?], hour(1))?,
        &Extras::default(),
    )?;
    let widened = view_set_on(
        Tf::H1,
        hour(2),
        vec![
            view(D, 700, 750)?,
            view(S, 1000, 1060)?,
            view(R, 1400, 1450)?,
        ],
    )?;
    let out = run_step(
        &mut book,
        hour(2),
        &[SymbolData::btc(vec![StfData::new(
            widened,
            vec![approaching()],
            vec![],
        )])],
        &Extras::default(),
    )?;
    assert_eq!(out.revisions.len(), 2);
    let sb = card_of(&out, CardKind::SB)?;
    assert_eq!(
        (sb.anchor_zone, sb.lifecycle),
        (
            ZoneBand {
                lo: px(1000),
                hi: px(1060)
            },
            ScenarioLifecycle::Armed
        )
    );
    assert_eq!(sb.revision.0, 2);
    let crowded = view_set_on(
        Tf::H1,
        hour(3),
        vec![
            view(D, 700, 750)?,
            view(S, 1000, 1060)?,
            view(R, 1100, 1150)?,
        ],
    )?;
    let mut data = StfData::new(crowded, vec![approaching()], vec![]);
    data.last_px = px(1080);
    let out = run_step(
        &mut book,
        hour(3),
        &[SymbolData::btc(vec![data])],
        &Extras::default(),
    )?;
    assert_eq!(out.revisions.len(), 1, "SX geometry unchanged");
    let record = &out.revisions[0];
    assert_eq!(
        (record.card.kind, record.card.lifecycle),
        (CardKind::SB, ScenarioLifecycle::Invalidated)
    );
    assert!(matches!(
        record.revision.cause,
        RevisionCause::MapRevision { .. }
    ));
    Ok(())
}

/// T11: invalidation beats trigger on the same bar — LEVEL_EXPIRE with HELD in one close expires
/// the cards instead of triggering SB.
#[test]
fn t11_level_expire_beats_held_on_the_same_bar() -> TestResult {
    let (mut book, _, _) = bound_pair()?;
    let events = vec![
        on_s(
            LevelEventKind::LevelHeld,
            LsmRow::L06,
            1,
            Some(TOUCH_A),
            hour(2),
        )?,
        on_s(
            LevelEventKind::LevelExpire,
            LsmRow::L18,
            1,
            Some(TOUCH_A),
            hour(2),
        )?,
    ];
    let out = run_step(
        &mut book,
        hour(2),
        &btc_1h(vec![testing(TOUCH_A, 1)?], events, hour(2))?,
        &Extras::default(),
    )?;
    assert_eq!(out.revisions.len(), 2);
    assert!(
        out.revisions
            .iter()
            .all(|r| r.card.lifecycle == ScenarioLifecycle::Expired)
    );
    assert!(out.verdicts.is_empty());
    Ok(())
}

/// Lifecycle row "임의 → 캠페인 CLOSED → CLOSED".
#[test]
fn closed_entry_campaign_closes_the_card() -> TestResult {
    let (mut book, sb, _) = bound_pair()?;
    let extras = Extras {
        campaigns: vec![campaign(
            9,
            Side::Long,
            CampaignLifecycle::Closed,
            sb.card_id,
            vid(S),
            vid(R),
        )],
        ..Extras::default()
    };
    let out = run_step(
        &mut book,
        hour(2),
        &btc_1h(vec![testing(TOUCH_A, 1)?], vec![], hour(2))?,
        &extras,
    )?;
    let closed = card_of(&out, CardKind::SB)?;
    assert_eq!(closed.lifecycle, ScenarioLifecycle::Closed);
    assert_eq!(
        out.revisions[0].revision.cause,
        RevisionCause::CampaignClosed {
            campaign_id: crypto_domain::ids::CampaignId(9)
        }
    );
    Ok(())
}

/// T08c: every stage is priced from the anchor (entry band cap, build zone), SECONDARY has no
/// SCOUT, and a build zone that reaches T1 leaves no CONVICTION stage (no interpolated rung).
#[test]
fn t08c_stages_exist_only_on_anchored_references() -> TestResult {
    let (book, sb, sx) = bound_pair()?;
    let entry = |stage, anchor| StagePlanEntry { stage, anchor };
    let sb_plan = book.read_card(sb.card_id)?.ok_or("sb")?.stage_plan.to_vec();
    assert_eq!(
        sb_plan,
        vec![
            entry(EntryStage::Scout, StageAnchor::EntryBand { cap: px(1065) }),
            entry(
                EntryStage::Confirmation,
                StageAnchor::EntryBand { cap: px(1065) }
            ),
            entry(
                EntryStage::Conviction,
                StageAnchor::BuildZone {
                    band: ZoneBand {
                        lo: px(1050),
                        hi: px(1100)
                    }
                }
            ),
        ]
    );
    let sx_plan = book.read_card(sx.card_id)?.ok_or("sx")?.stage_plan.to_vec();
    assert_eq!(
        sx_plan,
        vec![
            entry(
                EntryStage::Confirmation,
                StageAnchor::EntryBand { cap: px(985) }
            ),
            entry(
                EntryStage::Conviction,
                StageAnchor::BuildZone {
                    band: ZoneBand {
                        lo: px(950),
                        hi: px(1000)
                    }
                }
            ),
        ]
    );
    let mut wide = policy();
    wide.build_zone_k = Rate(4 * E8);
    let mut book = book_new();
    let symbols = btc_1h(
        vec![testing(TOUCH_A, 1)?],
        approach_and_touch(TOUCH_A, hour(1))?,
        hour(1),
    )?;
    let out = run_step_with(&mut book, hour(1), &symbols, &Extras::default(), &wide)?;
    assert_eq!(
        card_of(&out, CardKind::SB)?.stages,
        vec![EntryStage::Scout, EntryStage::Confirmation]
    );
    assert_eq!(
        card_of(&out, CardKind::SX)?.stages,
        vec![EntryStage::Confirmation]
    );
    Ok(())
}

/// T37c: an AGAINST card (long against a down map) takes T1 in full, no runner, size 0.5 × 0.7,
/// no PROMOTE, no PYRAMID, and needs room 1.2; the WITH short keeps the 40/60 runner split.
#[test]
fn t37c_against_card_targets_t1_in_full_without_runner() -> TestResult {
    let mut data = StfData::new(
        standard_views(hour(1))?,
        vec![approaching()],
        vec![approach(hour(1))?],
    );
    data.trend = Some(trend(
        Tf::H1,
        MapBias::Down,
        MapBiasSource::D1,
        Direction::Down,
    ));
    let mut book = book_new();
    let out = run_step(
        &mut book,
        hour(1),
        &[SymbolData::btc(vec![data])],
        &Extras::default(),
    )?;
    let (sb, sx) = (card_of(&out, CardKind::SB)?, card_of(&out, CardKind::SX)?);
    assert_eq!(
        (sb.alignment, sb.rank),
        (Alignment::Against, Rank::Secondary)
    );
    assert_eq!((sx.alignment, sx.rank), (Alignment::With, Rank::Primary));
    let against = book.read_card(sb.card_id)?.ok_or("sb")?.target_plan;
    assert_eq!(
        (against.t1_fraction, against.runner_fraction),
        (Rate(E8), Rate(0))
    );
    assert_eq!(against.size_mult, Rate(35_000_000));
    assert!(!against.promote_allowed);
    assert_eq!(against.pyramid, PyramidEligibility::Never);
    let with = book.read_card(sx.card_id)?.ok_or("sx")?.target_plan;
    assert_eq!(
        (with.t1_fraction, with.runner_fraction, with.size_mult),
        // D-92 (engine v64): WITH runner 0.75 (v63: 0.6).
        (Rate(25_000_000), Rate(75_000_000), Rate(E8))
    );
    assert_eq!(with.pyramid, PyramidEligibility::Eligible);
    Ok(())
}

/// T42c: capability gaps become card tags — BOOK missing (slip without the spread term), 1m
/// missing (0.2·ATR_5m), FUNDING missing (ESTIMATED), 15m missing (GAPPED, no SCOUT).
#[test]
fn t42c_capability_gaps_are_card_tags() -> TestResult {
    let run = |edit: &dyn Fn(&mut SymbolData)| -> Fallible<(ScenarioBook, ScenarioCard)> {
        let mut symbols = btc_1h(vec![approaching()], vec![approach(hour(1))?], hour(1))?;
        edit(&mut symbols[0]);
        let mut book = book_new();
        let out = run_step(&mut book, hour(1), &symbols, &Extras::default())?;
        let sb = card_of(&out, CardKind::SB)?;
        Ok((book, sb))
    };
    let u_of = |book: &ScenarioBook, card: &ScenarioCard| -> Fallible<i128> {
        Ok(book
            .read_card(card.card_id)?
            .ok_or("card")?
            .gate
            .reading
            .u
            .0)
    };
    // P 1065, E 925: u = 140 + slip + 0.213 + 0.4625.
    let (book, sb) = run(&|s| s.caps.book = CapabilityState::Missing)?;
    assert!(sb.tags.contains(&CardTag::BookMissing) && !sb.tags.contains(&CardTag::M1Missing));
    assert_eq!(
        u_of(&book, &sb)?,
        1_426_755 * 1_000_000_000_000,
        "slip = 0.5·ATR_1m = 2"
    );
    let (book, sb) = run(&|s| {
        s.caps.bars.insert(Tf::M1, CapabilityState::Missing);
        s.costs.atr_5m = Some(25.0);
    })?;
    assert!(sb.tags.contains(&CardTag::M1Missing));
    assert_eq!(
        u_of(&book, &sb)?,
        1_456_755 * 1_000_000_000_000,
        "slip = max(3, 0.2·25) = 5"
    );
    let (_, sb) = run(&|s| s.caps.funding = CapabilityState::Missing)?;
    assert_eq!(sb.tags, [CardTag::FundingEstimated].into_iter().collect());
    let (_, sb) = run(&|s| {
        s.caps.bars.insert(Tf::M15, CapabilityState::Gapped);
    })?;
    assert!(sb.tags.contains(&CardTag::Gapped));
    assert_eq!(
        (sb.rank, sb.stages.clone()),
        (
            Rank::Primary,
            vec![EntryStage::Confirmation, EntryStage::Conviction]
        )
    );
    Ok(())
}

/// TF_CONFLICT: a 4H REJECTION firing on the same level within 24 1H bars tags the new 1H
/// ACCEPTANCE card and makes it SECONDARY (rank row 1); the same-branch card is untouched.
#[test]
fn tf_conflict_from_the_other_stf_makes_the_card_secondary() -> TestResult {
    let track_4h = LevelTrackId(400);
    let views_4h = view_set_on(
        Tf::H4,
        hour(0),
        vec![view_on(Tf::H4, S, 1000, 1050, A_S, true)?],
    )?;
    let held_4h = event(
        LevelEventKind::LevelHeld,
        LsmRow::L06,
        on(track_4h, vid(S), Tf::H4),
        1,
        Some(TouchId(9)),
        hour(0),
    )?;
    let four = StfData::new(views_4h, vec![], vec![held_4h]);
    let mut one = StfData::new(
        standard_views(hour(1))?,
        vec![approaching()],
        vec![approach(hour(1))?],
    );
    one.trend = Some(trend(
        Tf::H1,
        MapBias::Down,
        MapBiasSource::D1,
        Direction::Down,
    ));
    let out = run_step(
        &mut book_new(),
        hour(1),
        &[SymbolData::btc(vec![four, one])],
        &Extras::default(),
    )?;
    let (sb, sx) = (card_of(&out, CardKind::SB)?, card_of(&out, CardKind::SX)?);
    assert!(sx.tags.contains(&CardTag::TfConflict));
    assert_eq!(
        sx.rank,
        Rank::Secondary,
        "WITH short would be PRIMARY without the conflict"
    );
    assert!(!sb.tags.contains(&CardTag::TfConflict));
    Ok(())
}

/// ① N1 arm (v59) and ⑤: a view that is not the nearest anchor-eligible level makes no card; D1
/// missing makes the symbol NOT_READY. Both leave funnel records per kind. Under D-47 (default)
/// the touched view itself anchors, so the same touch is never refused as NOT_ACTIVE.
#[test]
fn inactive_level_and_missing_d1_leave_funnel_records_only() -> TestResult {
    let track_d = LevelTrackId(300);
    let a = ApproachSide::Above;
    let states = vec![state(
        track_d,
        vid(D),
        Tf::H1,
        LsmPhase::Approaching,
        a,
        1,
        None,
    )];
    let events = vec![event(
        LevelEventKind::LevelApproach,
        LsmRow::L01,
        on(track_d, vid(D), Tf::H1),
        1,
        None,
        hour(1),
    )?];
    let mut nearest = policy();
    nearest.anchor_rule = AnchorRule::NearestBlocking;
    let out = run_step_with(
        &mut book_new(),
        hour(1),
        &btc_1h(states.clone(), events.clone(), hour(1))?,
        &Extras::default(),
        &nearest,
    )?;
    assert!(out.revisions.is_empty());
    assert_eq!(out.funnel.len(), 2);
    assert!(out.funnel.iter().all(|f| f.reason == WhyNot::NotActive));
    let touched = run_step(
        &mut book_new(),
        hour(1),
        &btc_1h(states, events, hour(1))?,
        &Extras::default(),
    )?;
    assert!(
        touched.funnel.iter().all(|f| f.reason != WhyNot::NotActive),
        "D-47: the touched view anchors the card"
    );
    let mut symbols = btc_1h(vec![approaching()], vec![approach(hour(1))?], hour(1))?;
    symbols[0].caps.bars.remove(&Tf::D1);
    let out = run_step(&mut book_new(), hour(1), &symbols, &Extras::default())?;
    assert!(out.revisions.is_empty());
    assert!(
        out.funnel
            .iter()
            .all(|f| f.reason == WhyNot::NotReady(NotReadyCause::Bars(Tf::D1)))
    );
    Ok(())
}

/// Determinism and idempotency: the same steps on two books give identical outputs; re-applying
/// the last step changes nothing.
#[test]
fn steps_are_deterministic_and_reapplication_is_a_no_op() -> TestResult {
    let steps = || -> Fallible<Vec<(Ts, Vec<SymbolData>)>> {
        Ok(vec![
            (
                hour(1),
                btc_1h(vec![approaching()], vec![approach(hour(1))?], hour(1))?,
            ),
            (
                hour(2),
                btc_1h(
                    vec![testing(TOUCH_A, 1)?],
                    vec![on_s(
                        LevelEventKind::Touch,
                        LsmRow::L02,
                        1,
                        Some(TOUCH_A),
                        hour(2),
                    )?],
                    hour(2),
                )?,
            ),
            (
                hour(3),
                btc_1h(
                    vec![testing(TOUCH_A, 1)?],
                    vec![on_s(
                        LevelEventKind::BreakFail,
                        LsmRow::L14,
                        2,
                        Some(TOUCH_A),
                        hour(3),
                    )?],
                    hour(3),
                )?,
            ),
        ])
    };
    let render = |book: &mut ScenarioBook| -> Fallible<Vec<String>> {
        let mut rendered = Vec::new();
        for (at, symbols) in steps()? {
            let out = run_step(book, at, &symbols, &Extras::default())?;
            rendered.push(format!(
                "{:?}|{:?}|{:?}",
                out.revisions, out.funnel, out.verdicts
            ));
        }
        Ok(rendered)
    };
    let (mut first, mut second) = (book_new(), book_new());
    let a = render(&mut first)?;
    assert_eq!(a, render(&mut second)?);
    let last = steps()?.pop().ok_or("steps")?;
    let before = first.read_open_card_ids();
    let again = run_step(&mut first, last.0, &last.1, &Extras::default())?;
    assert!(again.revisions.is_empty() && again.funnel.is_empty() && again.verdicts.is_empty());
    assert_eq!(first.read_open_card_ids(), before);
    let sb = first.read_card(before[0])?.ok_or("sb")?;
    assert_eq!(
        (sb.card.lifecycle, sb.card.variant),
        (ScenarioLifecycle::Triggered, CardVariant::SbS),
        "BREAK_FAIL = spring"
    );
    Ok(())
}

/// ⑥ after an LSM continuity re-key: the cards follow their track to the new view id (another
/// level, REVISED), so a same-side / same-branch 4H candidate on that level is DUPLICATE evidence
/// of them instead of a second card.
#[test]
fn rekeyed_track_carries_its_cards_and_the_dedupe_key() -> TestResult {
    let (mut book, sb, sx) = bound_pair()?;
    let moved = vid(50);
    let views_1h = view_set_on(
        Tf::H1,
        hour(2),
        vec![
            view(D, 700, 750)?,
            view(50, 1000, 1050)?,
            view(R, 1400, 1450)?,
        ],
    )?;
    let touch = Some((TOUCH_A, geom(1000, 1050)?));
    let above = ApproachSide::Above;
    let rekeyed = state(TRACK_S, moved, Tf::H1, LsmPhase::Testing, above, 1, touch);
    let one = StfData::new(views_1h, vec![rekeyed], vec![]);
    let track_4h = LevelTrackId(401);
    let views_4h = view_set_on(
        Tf::H4,
        hour(0),
        vec![view_on(Tf::H4, 50, 1000, 1050, A_S, true)?],
    )?;
    let four = StfData::new(
        views_4h,
        vec![state(
            track_4h,
            moved,
            Tf::H4,
            LsmPhase::Approaching,
            above,
            1,
            None,
        )],
        vec![event(
            LevelEventKind::LevelApproach,
            LsmRow::L01,
            on(track_4h, moved, Tf::H4),
            1,
            None,
            hour(0),
        )?],
    );
    let out = run_step(
        &mut book,
        hour(2),
        &[SymbolData::btc(vec![one, four])],
        &Extras::default(),
    )?;
    assert_eq!(out.revisions.len(), 2, "two re-key revisions, no 4H card");
    for record in &out.revisions {
        assert_eq!(record.revision.kind, ScenarioRevisionKind::Revised);
        assert_eq!(
            (record.card.view_id, record.card.scenario_tf),
            (moved, Tf::H1)
        );
    }
    let into = |id| crypto_scenario::arbitrate::Absorber::Card(id);
    let htf = Some(crypto_scenario::arbitrate::ConfirmEvidence::HtfConfirms);
    let reasons: Vec<(CardKind, WhyNot)> = out.funnel.iter().map(|f| (f.kind, f.reason)).collect();
    assert_eq!(
        reasons,
        vec![
            (
                CardKind::SB,
                WhyNot::Duplicate {
                    into: into(sb.card_id),
                    evidence: htf
                }
            ),
            (
                CardKind::SX,
                WhyNot::Duplicate {
                    into: into(sx.card_id),
                    evidence: htf
                }
            ),
        ]
    );
    Ok(())
}

/// SB-F suppression (SC-CORE SB-F row, 심볼 안 충돌 "ROLE_FLIP 뒤 같은 방향 거부형"): after RB
/// triggered and its long campaign opened, the first support retest of the flipped level makes
/// no SB-F card; the event is the campaign's evidence (R 0). The breakdown SX is still carded.
#[test]
fn flip_rejection_card_is_suppressed_by_the_open_breakout_campaign() -> TestResult {
    let mut book = book_new();
    let below = ApproachSide::Below;
    let approaching_below = state(
        TRACK_S,
        vid(S),
        Tf::H1,
        LsmPhase::Approaching,
        below,
        1,
        None,
    );
    let mut first = StfData::new(
        standard_views(hour(1))?,
        vec![approaching_below.clone()],
        vec![approach(hour(1))?],
    );
    first.last_px = px(950);
    let out = run_step(
        &mut book,
        hour(1),
        &[SymbolData::btc(vec![first])],
        &Extras::default(),
    )?;
    let rb = card_of(&out, CardKind::RB)?;
    let accept = on_s(LevelEventKind::Accept, LsmRow::L10, 1, None, hour(2))?;
    let mut second = StfData::new(
        standard_views(hour(2))?,
        vec![approaching_below],
        vec![accept],
    );
    second.last_px = px(1100);
    let out = run_step(
        &mut book,
        hour(2),
        &[SymbolData::btc(vec![second])],
        &Extras::default(),
    )?;
    assert_eq!(
        card_of(&out, CardKind::RB)?.lifecycle,
        ScenarioLifecycle::Triggered
    );
    let mut flipped = testing(TOUCH_B, 2)?;
    flipped.role_history = vec![crypto_domain::level::RoleChange {
        at: hour(2),
        from: crypto_domain::level::StructuralRole::Resistance,
        to: crypto_domain::level::StructuralRole::Support,
    }];
    let retest = on_s(
        LevelEventKind::Touch,
        LsmRow::L16,
        2,
        Some(TOUCH_B),
        hour(3),
    )?;
    let extras = Extras {
        campaigns: vec![campaign(
            7,
            Side::Long,
            CampaignLifecycle::Open,
            rb.card_id,
            vid(S),
            vid(R),
        )],
        ..Extras::default()
    };
    let third = StfData::new(standard_views(hour(3))?, vec![flipped], vec![retest]);
    let out = run_step(&mut book, hour(3), &[SymbolData::btc(vec![third])], &extras)?;
    assert!(last_of(&out, CardKind::SB).is_none(), "no SB-F card");
    assert_eq!(
        card_of(&out, CardKind::SX)?.lifecycle,
        ScenarioLifecycle::Armed
    );
    let sb = out
        .funnel
        .iter()
        .find(|f| f.kind == CardKind::SB)
        .ok_or("sb funnel")?;
    let into = crypto_scenario::arbitrate::Absorber::Campaign(crypto_domain::ids::CampaignId(7));
    assert_eq!(
        sb.reason,
        WhyNot::Duplicate {
            into,
            evidence: None
        }
    );
    Ok(())
}

/// The rejection bundles before the E-3 scope change: R variants only, no flip retest.
#[derive(Debug)]
struct NoFlipPackages;
impl crypto_scenario::book::CardPackageSelector for NoFlipPackages {
    fn read_stage_plan(
        &self,
        pin: &crypto_domain::strategy_activation::PackagePin,
        request: &crypto_scenario::bundle::stages::PackageStageRequest<'_>,
    ) -> Result<Vec<StagePlanEntry>, crypto_scenario::book::BookError> {
        crypto_scenario::book::CardPackageSelector::read_stage_plan(&FixturePackages, pin, request)
    }
    fn select(
        &self,
        request: crypto_scenario::book::CardPackageRequest<'_>,
    ) -> Result<crypto_scenario::book::CardPackageSelection, crypto_scenario::book::BookError> {
        if matches!(request.variant, CardVariant::SbF | CardVariant::RfF) {
            return Ok(crypto_scenario::book::CardPackageSelection::default());
        }
        crypto_scenario::book::CardPackageSelector::select(&FixturePackages, request)
    }
    fn review(
        &self,
        request: crypto_scenario::book::CardPackageReviewRequest<'_>,
    ) -> Result<crypto_scenario::book::CardPackageReview, crypto_scenario::book::BookError> {
        crypto_scenario::book::CardPackageSelector::review(&FixturePackages, request)
    }
    fn read_limits(
        &self,
        pin: &crypto_domain::strategy_activation::PackagePin,
    ) -> Result<crypto_scenario::bundle::source::ScenarioLimits, crypto_scenario::book::BookError>
    {
        crypto_scenario::book::CardPackageSelector::read_limits(&FixturePackages, pin)
    }
}

/// 2026-10-14 pre-shadow review E-3: no package trades the flip retest (SB-F). Before, the
/// refused first card left no trace, every later event of the track was again "first since flip"
/// and the track never had an SB card. The refused first creation is spent; the next is SB-R.
#[test]
fn refused_flip_retest_does_not_block_later_rejection_cards() -> TestResult {
    let mut book = book_new();
    let flip = crypto_domain::level::RoleChange {
        at: hour(2),
        from: crypto_domain::level::StructuralRole::Resistance,
        to: crypto_domain::level::StructuralRole::Support,
    };
    let step = |book: &mut ScenarioBook,
                touch,
                episode,
                at|
     -> Fallible<crypto_scenario::book::StepOutput> {
        let mut flipped = testing(touch, episode)?;
        flipped.role_history = vec![flip];
        let retest = on_s(LevelEventKind::Touch, LsmRow::L16, episode, Some(touch), at)?;
        let data = StfData::new(standard_views(at)?, vec![flipped], vec![retest]);
        Ok(run_step_selected(
            book,
            at,
            &[SymbolData::btc(vec![data])],
            &Extras::default(),
            &policy(),
            &[],
            &NoFlipPackages,
        )?)
    };
    let out = step(&mut book, TOUCH_A, 2, hour(3))?;
    assert!(last_of(&out, CardKind::SB).is_none(), "SB-F has no package");
    assert!(
        out.funnel
            .iter()
            .any(|f| f.kind == CardKind::SB && f.reason == WhyNot::PackageIneligible)
    );
    let out = step(&mut book, TOUCH_B, 3, hour(5))?;
    assert_eq!(card_of(&out, CardKind::SB)?.variant, CardVariant::SbR);
    Ok(())
}

/// The size multiplier refuses an overflow instead of saturating.
#[test]
fn target_plan_size_overflow_is_an_error() {
    let mut huge = policy();
    huge.alignment_mult.with = Rate(i64::MAX);
    huge.rank_mult_primary = Rate(i64::MAX);
    let plan = crypto_scenario::cards::build_target_plan(Alignment::With, Rank::Primary, &huge);
    assert!(plan.is_err());
}

/// TF_CONFLICT window is inclusive: a firing exactly 24 sTF bars before the decision counts, one
/// microsecond earlier does not.
#[test]
fn tf_conflict_window_includes_its_boundary() {
    use crypto_domain::ids::LevelId;
    use crypto_domain::num::Dur;
    use crypto_domain::scenario::Branch;
    use crypto_scenario::tags::{BranchFiring, is_tf_conflict};
    let window = Dur(24 * HOUR);
    let firing = |at: Ts| BranchFiring {
        symbol: crypto_domain::symbol::Symbol::BTC,
        level_id: LevelId(S),
        stf: Tf::H4,
        branch: Branch::Rejection,
        available_at: at,
    };
    let card = (
        crypto_domain::symbol::Symbol::BTC,
        LevelId(S),
        Tf::H1,
        Branch::Acceptance,
    );
    let decision = hour(30);
    assert!(is_tf_conflict(&[firing(hour(6))], card, decision, window));
    assert!(!is_tf_conflict(
        &[firing(Ts(hour(6).0 - 1))],
        card,
        decision,
        window
    ));
}

/// T42c tag source: M1_MISSING / BOOK_MISSING / FUNDING_ESTIMATED follow the capability state,
/// not which slip term happened to be present; a READY capability without its cost input (or an
/// input under a not-READY capability) is a diagnostic, and pricing reads only admitted inputs.
#[test]
fn capability_tags_follow_the_capability_and_mismatches_are_diagnosed() -> TestResult {
    use crypto_scenario::book::{CostInput, CostInputMismatch};
    let run = |edit: &dyn Fn(&mut SymbolData)| -> Fallible<(ScenarioCard, Vec<CostInputMismatch>)> {
        let mut symbols = btc_1h(vec![approaching()], vec![approach(hour(1))?], hour(1))?;
        edit(&mut symbols[0]);
        let out = run_step(&mut book_new(), hour(1), &symbols, &Extras::default())?;
        Ok((card_of(&out, CardKind::SB)?, out.diagnostics))
    };
    let (sb, diagnostics) = run(&|s| s.costs.spread_p95 = None)?;
    assert!(!sb.tags.contains(&CardTag::BookMissing), "BOOK is READY");
    let ready_without_input = CostInputMismatch {
        at: hour(1),
        symbol: crypto_domain::symbol::Symbol::BTC,
        input: CostInput::Spread,
        capability_ready: true,
        input_present: false,
    };
    assert_eq!(diagnostics, vec![ready_without_input]);
    let (sb, diagnostics) = run(&|s| s.caps.book = CapabilityState::Missing)?;
    assert!(sb.tags.contains(&CardTag::BookMissing));
    let input_without_ready = CostInputMismatch {
        capability_ready: false,
        input_present: true,
        ..ready_without_input
    };
    assert_eq!(diagnostics, vec![input_without_ready]);
    let (_, diagnostics) = run(&|_| {})?;
    assert!(diagnostics.is_empty());
    Ok(())
}

/// SC-CORE `supporting_evidence[]` / `conflicting_evidence[]`: the card side's SUPPORTING and
/// CONFLICTING micro and provider items with provenance and time; SILENT / UNKNOWN stay out,
/// `evidence_score` stays 0 (I13, I14); a later revision without a feed keeps the lists.
#[test]
fn card_evidence_lists_come_from_micro_and_provider_verdicts() -> TestResult {
    use crypto_domain::envelope::Provenance;
    use crypto_domain::scenario::{EvidenceItem, EvidenceSource, EvidenceStance};
    use crypto_scenario::book::{MicroFeed, SymbolEvidence};
    use crypto_scenario::evidence::{
        EvidenceInput, EvidenceProvider, EvidenceRecord, EvidenceVerdict, InputProvenance,
    };
    use crypto_scenario::micro::{MicroEvidence, MicroFeature, split_micro_evidence};
    let micro = |feature, card_side, verdict| MicroEvidence {
        feature,
        card_side,
        verdict,
        not_ready: None,
        silence: None,
        book_revision: None,
    };
    let lists = split_micro_evidence(&[
        micro(MicroFeature::Cvd, Side::Long, EvidenceVerdict::Supporting),
        micro(
            MicroFeature::TakerShare,
            Side::Long,
            EvidenceVerdict::Conflicting,
        ),
        micro(MicroFeature::Ofi, Side::Long, EvidenceVerdict::Unknown),
        micro(
            MicroFeature::Absorption,
            Side::Short,
            EvidenceVerdict::Supporting,
        ),
    ]);
    let record = |provider, verdict, inputs: Vec<InputProvenance>| EvidenceRecord {
        provider,
        card_side: Side::Long,
        verdict,
        unknown_cause: None,
        silent_reason: None,
        inputs,
        legacy_source: "test",
    };
    let funding = InputProvenance {
        input: EvidenceInput::FundingRate,
        available_at: hour(0),
        provenance: Provenance::ADirect,
    };
    let providers = vec![
        record(
            EvidenceProvider::Rf4,
            EvidenceVerdict::Supporting,
            vec![funding],
        ),
        record(EvidenceProvider::Rf3, EvidenceVerdict::Unknown, vec![]),
    ];
    let micro_at = Ts(hour(1).0 - 60_000_000);
    let feed = [SymbolEvidence {
        symbol: crypto_domain::symbol::Symbol::BTC,
        micro: Some(MicroFeed {
            lists: &lists,
            available_at: micro_at,
            provenance: Provenance::BReconstructed,
        }),
        providers: &providers,
        liquidation: None,
        macro_regime: None,
        macro_surprise: None,
        text_event: None,
        vol_regime: None,
        gamma: None,
        cross_venue: None,
        data_axes: Default::default(),
    }];
    let mut book = book_new();
    let symbols = btc_1h(vec![approaching()], vec![approach(hour(1))?], hour(1))?;
    let out = run_step_evidence(
        &mut book,
        hour(1),
        &symbols,
        &Extras::default(),
        &policy(),
        &feed,
    )?;
    let item = |source, stance, provenance, available_at| EvidenceItem {
        source,
        stance,
        provenance,
        available_at,
    };
    let (sb, sx) = (card_of(&out, CardKind::SB)?, card_of(&out, CardKind::SX)?);
    let supporting = vec![
        item(
            EvidenceSource::Rf4,
            EvidenceStance::Supporting,
            Provenance::ADirect,
            hour(0),
        ),
        item(
            EvidenceSource::Cvd,
            EvidenceStance::Supporting,
            Provenance::BReconstructed,
            micro_at,
        ),
    ];
    assert_eq!(sb.supporting_evidence, supporting);
    let conflicting = vec![item(
        EvidenceSource::TakerShare,
        EvidenceStance::Conflicting,
        Provenance::BReconstructed,
        micro_at,
    )];
    assert_eq!(sb.conflicting_evidence, conflicting);
    assert_eq!(sx.supporting_evidence.len(), 1);
    assert!(sx.conflicting_evidence.is_empty());
    assert!(
        sb.evidence_score_f64.abs() < f64::EPSILON,
        "recorded only (I14)"
    );
    let touch = on_s(
        LevelEventKind::Touch,
        LsmRow::L02,
        1,
        Some(TOUCH_A),
        hour(2),
    )?;
    let symbols = btc_1h(vec![testing(TOUCH_A, 1)?], vec![touch], hour(2))?;
    let out = run_step(&mut book, hour(2), &symbols, &Extras::default())?;
    assert_eq!(card_of(&out, CardKind::SB)?.supporting_evidence, supporting);
    Ok(())
}
