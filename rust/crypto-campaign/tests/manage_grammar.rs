//! Management grammar (PLAN I30 C70-01 · C70-02; STRATEGY §6 MGMT-00 · MGMT-01 · MGMT-02 · D-38;
//! T17 T35 T79 T80 T81 T90 T91 T108 T133). Long campaigns on a synthetic BTC 1H book: average
//! 100.00, inventory 1.0, T = [110.00, 111.00], ε 0.10, A_pin 2.0 (TACTICAL limit 110.20).
use std::collections::BTreeSet;

use crypto_campaign::checkpoint::fingerprint::{FingerprintField, FingerprintGrade};
use crypto_campaign::checkpoint::{CheckpointDecision, CheckpointFire, CheckpointState, RoomNow};
use crypto_campaign::manage::{
    AccountingStatus, AdvanceFacts, ContinuationFacts, DegradeFacts, GateFacts, HtfReversalAction,
    IncreaseBlock, ManageDecision, ManageInput, ManageReason, MarginFacts, MgmtPolicy, OrderStyle,
    PositionFacts, ProtectionFacts, RetestLayer, StfBar, TargetFacts, ThesisFacts,
    evaluate_near_reject, manage_decide, orient_t_event,
};
use crypto_campaign::promotion::{PromotionFacts, evaluate_promotion};
use crypto_campaign::pyramid::RetestLayerVerdict;
use crypto_campaign::ratchet::close_stop::CloseStopVerdict;
use crypto_domain::authority::KillMode;
use crypto_domain::bar::{BarRef, BarRefFields};
use crypto_domain::campaign::{
    BuildPhase, Campaign, CampaignFields, CampaignLifecycle, CampaignPin, ExitReason,
    ManageAction as A, ManageRule, TEvent, ThesisDeath,
};
use crypto_domain::ids::{
    CampaignId, CardId, Digest32, EpisodeId, LevelId, LevelTrackId, Revision, TouchId, ViewId,
};
use crypto_domain::level::{HeldShape, LevelEvent, LevelEventFields, LevelEventKind, LsmRow};
use crypto_domain::num::{E8, Money, Px, Qty, Ts};
use crypto_domain::scenario::{EntryStage, ZoneBand};
use crypto_domain::shadow::{
    MarkSource, ProtectionState, ProtectionStateFields, ProtectionStatus, StopLine,
};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::Alignment;
use crypto_domain::trigger::{PinnedEpisode, ThesisSignal, ThesisSignalKind};
use crypto_scenario::thesis::ThesisEmission;

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
type TestResult = Fallible<()>;

#[test]
fn package_axis_block_cancels_increases_and_keeps_common_ratchet() -> TestResult {
    let mut input = base()?;
    input.gates.package_add_blocked = true;
    input.position.resting_increase = true;
    input.thesis.continuation.new_trail_swing = Some(px("103")?);
    let decision = manage_decide(&input, &MgmtPolicy::v3_initial())?;
    assert!(
        decision
            .increase_blocks
            .contains(&IncreaseBlock::ThesisDegrade)
    );
    assert!(decision.bundle.actions.contains(&A::Cancel));
    assert!(decision.bundle.actions.contains(&A::AdjustProtection));
    assert!(decision.increase.is_none());
    assert_eq!(decision.close_stop_candidate, Some(px("102.9")?));
    input.protection.realtime_stop_filled = true;
    let emergency = manage_decide(&input, &MgmtPolicy::v3_initial())?;
    assert_eq!(emergency.bundle.rule, ManageRule::R2);
    assert!(emergency.bundle.actions.contains(&A::Exit));
    Ok(())
}

const CAMPAIGN: CampaignId = CampaignId(11);
const VIEW: ViewId = ViewId {
    level_id: LevelId(5),
    sub_index: 0,
};
const PINNED: PinnedEpisode = PinnedEpisode {
    view_id: VIEW,
    stf: Tf::H1,
    episode_id: EpisodeId(7),
};
const HOUR_US: i64 = 3_600_000_000;

fn px(text: &str) -> Fallible<Px> {
    Ok(Px::from_decimal_str(text)?)
}

fn qty(text: &str) -> Fallible<Qty> {
    Ok(Qty::from_decimal_str(text)?)
}

/// WITH long, nothing happening: R19 HOLD.
fn base() -> Fallible<ManageInput> {
    Ok(ManageInput {
        permissions: crypto_scenario::bundle::management::ManagementPermissions::COMMON,
        campaign_id: CAMPAIGN,
        side: Side::Long,
        decided_at: Ts(10 * HOUR_US),
        position: PositionFacts {
            build: BuildPhase::Built,
            inventory: Qty(E8),
            avg_px: px("100")?,
            tick: px("0.01")?,
            step: qty("0.001")?,
            resting_increase: false,
            tactical_resting_qty: Qty(0),
            layer_filled: false,
        },
        accounting: AccountingStatus::Consistent,
        kill: KillMode::Clear,
        protection: ProtectionFacts {
            status: ProtectionStatus::Protected,
            unprotected_since: None,
            realtime_stop_filled: false,
            close_stop: None,
            pinned_eps: px("0.1")?,
        },
        margin: MarginFacts {
            buffer_violated: false,
            feasible_reduce_qty: None,
        },
        thesis: ThesisFacts {
            signals: Vec::new(),
            anchor_risk_active: false,
            close_stop_verdict: CloseStopVerdict::NotStfBar,
            scout_unconfirmed: false,
            htf_opposite_confirmed: false,
            htf_latch: false,
            degrade: DegradeFacts::default(),
            continuation: ContinuationFacts::default(),
        },
        gates: GateFacts::default(),
        fingerprint: FingerprintGrade::Identical,
        target: TargetFacts {
            event: TEvent::None,
            alignment: Alignment::With,
            runner_fraction: crypto_scenario::cards::ScenarioPolicy::v3_initial().runner_fraction,
            r_unit_px: None,
            zone: ZoneBand {
                lo: px("110")?,
                hi: px("111")?,
            },
            eps: px("0.1")?,
            a_pin_f64: 2.0,
            also_accepted: Vec::new(),
            stf_bar: None,
            best_opposite: None,
            tactical_filled_qty: Qty(0),
            round_trip_cost_px: px("0.3")?,
            pyramid_retest: None,
            synthetic_approach: false,
        },
        checkpoint: CheckpointDecision::NotFired,
        advance: AdvanceFacts::default(),
    })
}

fn decide(input: &ManageInput) -> Fallible<ManageDecision> {
    Ok(manage_decide(input, &MgmtPolicy::v3_initial())?)
}

fn has(decision: &ManageDecision, action: A) -> bool {
    decision.bundle.actions.contains(&action)
}

fn exit_reason(decision: &ManageDecision) -> Option<ExitReason> {
    decision.bundle.exit.map(|cause| cause.reason)
}

fn is_increase(decision: &ManageDecision) -> bool {
    has(decision, A::Pyramid) || has(decision, A::Build) || has(decision, A::Promote)
}

/// A LevelEvent on the pinned 1H view (`episode` ≥ 7 = pinned lineage).
fn level_event(kind: LevelEventKind, row: LsmRow, retest_hold: bool) -> Fallible<LevelEvent> {
    let bar_ref = BarRef::try_from(BarRefFields {
        symbol: Symbol::BTC,
        tf: Tf::H1,
        open_time: Ts(9 * HOUR_US),
        close_time: Ts(10 * HOUR_US),
    })?;
    Ok(LevelEvent::try_from(LevelEventFields {
        track_id: LevelTrackId(1),
        view_id: VIEW,
        stf: Tf::H1,
        kind,
        lsm_row: row,
        held_shape: (kind == LevelEventKind::LevelHeld).then_some(HeldShape::Reject),
        gapped: false,
        retest_hold,
        retest: false,
        episode_id: EpisodeId(7),
        touch_id: Some(TouchId(3)),
        bar_ref,
        available_at: Ts(10 * HOUR_US),
    })?)
}

/// A `crypto_scenario::thesis` emission (the pinned reading itself is tested in crypto-scenario
/// `thesis_signal`; this crate has no `crypto-map` dependency to drive `apply_thesis_bar`).
fn emission(
    kind: ThesisSignalKind,
    event: LevelEvent,
    death: Option<ThesisDeath>,
) -> ThesisEmission {
    ThesisEmission {
        signal: ThesisSignal {
            campaign_id: CAMPAIGN,
            kind,
            level_event: event.idempotency_key(),
            pinned_episode: PINNED,
        },
        event,
        death,
    }
}

fn pair_fire(event: LevelEvent, death: ThesisDeath) -> ThesisEmission {
    emission(ThesisSignalKind::PairFired, event, Some(death))
}

/// T17: the TACTICAL fill at T is booked as a REDUCE of the filled part only, and a T ACCEPT
/// neither reduces nor exits — reaching or accepting T is never an automatic full take-profit.
#[test]
fn t17_target_touch_and_accept_are_not_full_exits() -> TestResult {
    let mut touch = base()?;
    touch.target.event = TEvent::Touch;
    touch.target.tactical_filled_qty = qty("0.4")?;
    touch.position.inventory = qty("0.6")?;
    let decision = decide(&touch)?;
    assert_eq!(decision.bundle.rule, ManageRule::R11);
    assert!(has(&decision, A::Reduce) && !has(&decision, A::Exit));
    assert_eq!(decision.bundle.reduce_qty, Some(qty("0.4")?));
    assert_eq!(exit_reason(&decision), Some(ExitReason::TacticalTp));
    assert_eq!(
        decision.order.map(|order| order.style),
        Some(OrderStyle::FillRecord)
    );

    let mut accept = base()?;
    accept.target.event = TEvent::Accept;
    let decision = decide(&accept)?;
    assert!(!has(&decision, A::Exit) && !has(&decision, A::Reduce));
    assert!(has(&decision, A::Replan));
    Ok(())
}

/// T79: T1 REJECT — without a confirmed HL above the average the runner exits (marketable,
/// TACTICAL resting untouched); with `HL − ε ≥ avg + c_rt` the runner stays and S := HL − ε.
#[test]
fn t79_reject_runner_rule_c() -> TestResult {
    let mut input = base()?;
    input.target.event = TEvent::Reject;
    input.position.tactical_resting_qty = qty("0.4")?;
    let no_swing = decide(&input)?;
    assert_eq!(exit_reason(&no_swing), Some(ExitReason::T1RejectRunner));
    assert_eq!(no_swing.bundle.reduce_qty, Some(qty("0.6")?));
    assert_eq!(
        no_swing.order.map(|o| o.style),
        Some(OrderStyle::Marketable)
    );

    // S_cand 100.25 < avg + c_rt 100.30: no structure worth keeping.
    input.thesis.continuation.latest_trail_swing = Some(px("100.35")?);
    assert_eq!(
        exit_reason(&decide(&input)?),
        Some(ExitReason::T1RejectRunner)
    );

    input.thesis.continuation.latest_trail_swing = Some(px("101")?);
    let keep = decide(&input)?;
    assert!(!has(&keep, A::Reduce) && !has(&keep, A::Exit));
    assert!(has(&keep, A::AdjustProtection));
    assert_eq!(keep.close_stop_candidate, Some(px("100.9")?));
    Ok(())
}

/// A break-type T event counts as a T1 break only with the sTF close beyond T in the campaign's
/// direction: the same ACCEPT from a track crossed downward (long T = [110, 111], close 108 — the
/// 2022-09-06 BTC replay case that ratcheted a long's stop above the market) is no T event.
#[test]
fn break_type_t_event_needs_a_close_beyond_t_in_the_campaign_direction() -> TestResult {
    let zone = base()?.target.zone;
    let bar = |close: &str| -> Fallible<Option<StfBar>> {
        Ok(Some(StfBar {
            high: px("112")?,
            low: px("107")?,
            close: px(close)?,
        }))
    };
    for event in [TEvent::Accept, TEvent::CloseBreak] {
        assert_eq!(
            orient_t_event(Side::Long, event, bar("111.5")?, zone),
            event
        );
        assert_eq!(
            orient_t_event(Side::Long, event, bar("108")?, zone),
            TEvent::None
        );
        assert_eq!(orient_t_event(Side::Long, event, None, zone), TEvent::None);
        assert_eq!(orient_t_event(Side::Short, event, bar("108")?, zone), event);
        assert_eq!(
            orient_t_event(Side::Short, event, bar("111.5")?, zone),
            TEvent::None
        );
    }
    assert_eq!(
        orient_t_event(Side::Long, TEvent::RetestHold, bar("110.5")?, zone),
        TEvent::RetestHold
    );
    assert_eq!(
        orient_t_event(Side::Long, TEvent::RetestHold, bar("109")?, zone),
        TEvent::None
    );
    for event in [
        TEvent::Touch,
        TEvent::Reject,
        TEvent::BreakFail,
        TEvent::Approach,
    ] {
        assert_eq!(orient_t_event(Side::Long, event, bar("108")?, zone), event);
    }
    Ok(())
}

/// T80: T1_NEAR_REJECT (untouched, within n_arm·A_pin, CLV ≤ 0.3) sells the TACTICAL unfilled
/// part post-only at `max(best_ask, c − 0.25·A_pin)`; CLV 0.35, a touch or a far close is not one.
/// NEUTRAL column: from engine v64 the WITH column holds on it (D-92,
/// `d92_with_near_reject_holds_and_neutral_against_keep_the_exit`).
#[test]
fn t80_near_reject_realizes_tactical_post_only() -> TestResult {
    let policy = MgmtPolicy::v3_initial();
    let input = base()?;
    let zone = input.target.zone;
    let bar = |high: &str, low: &str, close: &str| -> Fallible<StfBar> {
        Ok(StfBar {
            high: px(high)?,
            low: px(low)?,
            close: px(close)?,
        })
    };
    let near = bar("109", "107", "107.5")?; // CLV 0.25, 2.5 from T ≤ 3.0
    assert!(evaluate_near_reject(Side::Long, near, zone, 2.0, &policy)?);
    let strong_close = bar("109", "107", "107.7")?; // CLV 0.35
    assert!(!evaluate_near_reject(
        Side::Long,
        strong_close,
        zone,
        2.0,
        &policy
    )?);
    let touched = bar("110", "107", "107.5")?;
    assert!(!evaluate_near_reject(
        Side::Long,
        touched,
        zone,
        2.0,
        &policy
    )?);
    let far = bar("106.5", "106", "106.1")?; // 3.9 from T
    assert!(!evaluate_near_reject(Side::Long, far, zone, 2.0, &policy)?);

    let mut input = input;
    input.target.alignment = Alignment::Neutral;
    input.target.event = TEvent::NearReject;
    input.target.stf_bar = Some(near);
    input.target.best_opposite = Some(px("107.6")?);
    input.position.tactical_resting_qty = qty("0.4")?;
    let decision = decide(&input)?;
    assert_eq!(exit_reason(&decision), Some(ExitReason::T1NearReject));
    assert_eq!(decision.bundle.reduce_qty, Some(qty("0.4")?));
    let limit_px = px("107.6")?;
    assert_eq!(
        decision.order.map(|o| o.style),
        Some(OrderStyle::PostOnly { limit_px })
    );
    input.target.best_opposite = None;
    let fixed = decide(&input)?;
    let limit_px = px("107")?;
    assert_eq!(
        fixed.order.map(|o| o.style),
        Some(OrderStyle::PostOnly { limit_px })
    );
    Ok(())
}

/// T81: T1 ACCEPT (2 closes, no retest) lifts S to `T1.lo − ε`; a bar that accepts T and T+1
/// together lifts it to the highest `T.lo − ε` passed.
#[test]
fn t81_accept_raises_close_stop_to_target_floor() -> TestResult {
    let mut input = base()?;
    input.target.event = TEvent::Accept;
    input.protection.close_stop = Some(px("99")?);
    let decision = decide(&input)?;
    assert!(has(&decision, A::AdjustProtection));
    assert_eq!(decision.close_stop_candidate, Some(px("109.9")?));

    input.target.also_accepted = vec![ZoneBand {
        lo: px("112")?,
        hi: px("113")?,
    }];
    assert_eq!(decide(&input)?.close_stop_candidate, Some(px("111.9")?));

    // Off-grid ε: the floor is aligned outward (long down) to the 0.01 tick.
    input.target.also_accepted.clear();
    input.target.eps = px("0.105")?;
    assert_eq!(decide(&input)?.close_stop_candidate, Some(px("109.89")?));
    Ok(())
}

/// D-95: the TACTICAL rests at the nearer of T1 (110.2) and `avg + 1.5·R` (R = 4 → 106.00);
/// without an R unit the T1 price stands.
#[test]
fn d95_tactical_rests_at_the_nearer_of_t1_and_one_and_a_half_r() -> TestResult {
    let mut input = base()?;
    input.target.alignment = Alignment::Against;
    input.target.event = TEvent::Approach;
    input.target.r_unit_px = Some(px("4")?);
    let capped = decide(&input)?;
    let limit_px = px("106")?;
    assert_eq!(
        capped.order.map(|o| o.style),
        Some(OrderStyle::PostOnly { limit_px })
    );
    input.target.r_unit_px = Some(px("10")?);
    let limit_px = px("110.2")?;
    assert_eq!(
        decide(&input)?.order.map(|o| o.style),
        Some(OrderStyle::PostOnly { limit_px })
    );
    Ok(())
}

/// T90: AGAINST rests 100 % at T, a T fill closes the rest (`T1_FULL`), and an AGAINST ACCEPT is
/// not a PROMOTE (nor a PYRAMID) even when the promotion facts say ready.
#[test]
fn t90_against_realizes_all_at_target_and_never_promotes() -> TestResult {
    let mut input = base()?;
    input.target.alignment = Alignment::Against;
    input.target.event = TEvent::Approach;
    let rest = decide(&input)?;
    assert_eq!(rest.bundle.reduce_qty, Some(Qty(E8)));
    let limit_px = px("110.2")?;
    assert_eq!(
        rest.order.map(|o| o.style),
        Some(OrderStyle::PostOnly { limit_px })
    );

    input.target.event = TEvent::Touch;
    input.target.tactical_filled_qty = qty("0.6")?;
    input.position.inventory = qty("0.4")?;
    let touch = decide(&input)?;
    assert_eq!(exit_reason(&touch), Some(ExitReason::T1Full));
    assert!(has(&touch, A::Exit));

    input.target.event = TEvent::Accept;
    input.advance.promotion = Some(BTreeSet::new());
    input.advance.pyramid_accept_eligible = true;
    let accept = decide(&input)?;
    assert!(!is_increase(&accept));
    assert_eq!(
        accept.reason,
        ManageReason::Blocked(IncreaseBlock::UnknownUnsupported)
    );
    Ok(())
}

/// Long campaign for `evaluate_promotion` (no promotion yet, no R7 latch).
fn promotion_campaign() -> Fallible<Campaign> {
    let protection = ProtectionState::try_from(ProtectionStateFields {
        campaign_id: CAMPAIGN,
        side: Side::Long,
        close_stop: None,
        realtime_stop: StopLine {
            px: px("95")?,
            version: 1,
        },
        reduce_only: true,
        status: ProtectionStatus::Protected,
        mark_source: MarkSource::Last1m,
    })?;
    Ok(Campaign::try_from(CampaignFields {
        campaign_id: CAMPAIGN,
        symbol: Symbol::BTC,
        side: Side::Long,
        lifecycle: CampaignLifecycle::Open,
        entry_card_pin: CampaignPin {
            entry_recipe: None,
            package: None,
            card_id: CardId(4),
            card_revision: Revision(1),
            map_revision: Revision(1),
            recipe_versions: Vec::new(),
            policy_version: "campaign.v3.1".to_owned(),
            config_hash: Digest32([1; 32]),
            release_bundle_id: Digest32([2; 32]),
        },
        current_management_scenario_revision: Revision(1),
        r0_plan: Money(100 * i128::from(E8) * i128::from(E8)),
        r_filled: Money(0),
        build_state: BuildPhase::Built,
        layers: Vec::new(),
        realized: Money(0),
        unrealized: Money(0),
        protection,
        cost_budget: Money(0),
        cost_spent: Money(0),
        promotion_history: Vec::new(),
        htf_reversal_latch: false,
    })?)
}

/// NEUTRAL management campaign at a T1 ACCEPT whose alignment turned WITH; the PROMOTE verdict
/// comes from `crate::promotion::evaluate_promotion` with `entry` and the runner manage sees.
fn neutral_accept(entry: Alignment, tactical_resting: Qty) -> Fallible<ManageInput> {
    let mut input = base()?;
    input.target.alignment = Alignment::Neutral;
    input.target.event = TEvent::Accept;
    input.position.tactical_resting_qty = tactical_resting;
    input.advance.pyramid_accept_eligible = true;
    let facts = PromotionFacts {
        t_event: TEvent::Accept,
        entry_alignment: entry,
        current_alignment: Alignment::With,
        runner_qty: Qty(input.position.inventory.0 - tactical_resting.0),
    };
    input.advance.promotion = Some(evaluate_promotion(&promotion_campaign()?, &facts));
    Ok(input)
}

/// T35 · T91 (MGMT-06): an eligible NEUTRAL runner at T1 ACCEPT + WITH turn asks PROMOTE and lifts
/// S, with no exit, no reduce and no PYRAMID before PROMOTE; no runner or a WITH entry → no PROMOTE.
#[test]
fn t35_t91_promote_only_on_an_eligible_verdict() -> TestResult {
    let decision = decide(&neutral_accept(Alignment::Neutral, Qty(0))?)?;
    assert_eq!(decision.bundle.rule, ManageRule::R11);
    assert!(has(&decision, A::Promote) && has(&decision, A::AdjustProtection));
    assert_eq!(decision.close_stop_candidate, Some(px("109.9")?));
    assert!(!has(&decision, A::Pyramid));
    assert!(!has(&decision, A::Exit) && !has(&decision, A::Reduce));

    let no_runner = decide(&neutral_accept(Alignment::Neutral, Qty(E8))?)?;
    assert!(!has(&no_runner, A::Promote));
    let with_entry = decide(&neutral_accept(Alignment::With, Qty(0))?)?;
    assert!(!has(&with_entry, A::Promote));
    Ok(())
}

#[test]
fn package_filters_cover_accept_actions_without_suppressing_protection_or_cancel() -> TestResult {
    use crypto_scenario::bundle::management::ManagementPermissions as P;
    let mut input = neutral_accept(Alignment::Neutral, qty("0.3")?)?;
    let allowed = decide(&input)?;
    assert!(has(&allowed, A::Promote) && has(&allowed, A::Replan));
    input.permissions = P::DENIED;
    let denied = decide(&input)?;
    assert_eq!(denied.bundle.rule, ManageRule::R11);
    assert!(!has(&denied, A::Promote) && !has(&denied, A::Replan) && !has(&denied, A::Pyramid));
    assert!(has(&denied, A::AdjustProtection) && has(&denied, A::Cancel));
    assert_eq!(denied.close_stop_candidate, allowed.close_stop_candidate);
    input.target.alignment = Alignment::With;
    input.permissions = P {
        pyramid_accept: true,
        ..P::DENIED
    };
    assert!(has(&decide(&input)?, A::Pyramid));
    input.permissions = P::DENIED;
    assert!(!has(&decide(&input)?, A::Pyramid));
    Ok(())
}

#[test]
fn package_filters_cover_standalone_rows_and_allow_later_required_ratchet() -> TestResult {
    use crypto_scenario::bundle::management::ManagementPermissions as P;
    let mut input = base()?;
    input.thesis.continuation.pullback_resume = true;
    input.advance.pyramid_pullback_eligible = true;
    assert_eq!(decide(&input)?.bundle.rule, ManageRule::R15);
    input.permissions = P::DENIED;
    assert_eq!(decide(&input)?.bundle.rule, ManageRule::R19);
    input.thesis.continuation.pullback_resume = false;
    input.advance.build_stage = Some(EntryStage::Conviction);
    input.permissions = P::COMMON;
    assert_eq!(decide(&input)?.bundle.rule, ManageRule::R16);
    input.permissions = P::DENIED;
    assert_eq!(decide(&input)?.bundle.rule, ManageRule::R19);
    input.advance.new_blocking_inside = true;
    assert!(!has(&decide(&input)?, A::Replan));
    input.permissions.replan = true;
    assert_eq!(decide(&input)?.bundle.rule, ManageRule::R17);
    input.permissions = P::DENIED;
    input.thesis.continuation.new_trail_swing = Some(px("104")?);
    let ratchet = decide(&input)?;
    assert_eq!(ratchet.bundle.rule, ManageRule::R13);
    assert!(has(&ratchet, A::AdjustProtection));
    Ok(())
}

#[test]
fn unavailable_package_blocks_increases_but_keeps_reduce_rearm_and_emergency_exit() -> TestResult {
    use crypto_scenario::bundle::management::ManagementPermissions as P;
    let mut input = base()?;
    input.permissions = P::DENIED;
    input.gates.package_unavailable = true;
    input.position.resting_increase = true;
    assert!(
        decide(&input)?
            .increase_blocks
            .contains(&IncreaseBlock::UnknownUnsupported)
    );
    assert!(has(&decide(&input)?, A::Cancel));
    // NEUTRAL: the WITH column holds on a near reject from engine v64 (D-92).
    input.target.alignment = Alignment::Neutral;
    input.target.event = TEvent::NearReject;
    input.position.tactical_resting_qty = qty("0.4")?;
    input.target.stf_bar = Some(StfBar {
        high: px("109")?,
        low: px("107")?,
        close: px("107.5")?,
    });
    let reduce = decide(&input)?;
    assert!(has(&reduce, A::Reduce));
    input.protection.status = ProtectionStatus::Pending;
    input.protection.unprotected_since = Some(input.decided_at);
    assert!(has(&decide(&input)?, A::Rearm));
    input.protection.realtime_stop_filled = true;
    assert!(has(&decide(&input)?, A::Exit));
    Ok(())
}

/// 2026-10-21 replay: the first-observation wait right after leg 1 filled cancelled SCOUT legs 2·3
/// one minute later (16 of 17 filled ladders kept leg 1 only). AwaitingObservation holds new
/// increases (ADD_BLOCK) but leaves the planned resting legs (D-53 cancel list); any other block
/// still cancels them.
#[test]
fn awaiting_observation_holds_new_increases_but_keeps_resting_ladder_legs() -> TestResult {
    let mut input = base()?;
    input.gates.package_unavailable = true;
    input.gates.package_awaiting = true;
    input.position.resting_increase = true;
    let waiting = decide(&input)?;
    assert!(
        waiting
            .increase_blocks
            .contains(&IncreaseBlock::AwaitingObservation)
    );
    assert!(has(&waiting, A::AddBlock));
    assert!(!has(&waiting, A::Cancel));
    input.gates.event_window = true;
    assert!(has(&decide(&input)?, A::Cancel));
    Ok(())
}

/// 2026-10-21 replay: the first fill arms E_rt PENDING and the same decision's R4 REARM confirms
/// it; that arming-step ProtectionDebt holds new increases but keeps the resting ladder legs. A
/// PENDING older than the decision is real debt and cancels them.
#[test]
fn arming_step_protection_debt_keeps_resting_ladder_legs() -> TestResult {
    let mut input = base()?;
    input.position.resting_increase = true;
    input.protection.status = ProtectionStatus::Pending;
    input.protection.unprotected_since = Some(input.decided_at);
    let arming = decide(&input)?;
    assert!(arming.increase_blocks.contains(&IncreaseBlock::ProtectionDebt));
    assert!(has(&arming, A::Rearm) && has(&arming, A::AddBlock));
    assert!(!has(&arming, A::Cancel));
    input.protection.unprotected_since = Some(Ts(input.decided_at.0 - 60_000_000));
    let stale = decide(&input)?;
    assert!(has(&stale, A::Rearm) && has(&stale, A::Cancel));
    Ok(())
}

/// KILL_FLATTEN exits on R1 and records the increase block (parity with `checkpoint::gate`).
#[test]
fn kill_flatten_exits_and_records_the_block() -> TestResult {
    let mut input = base()?;
    input.kill = KillMode::Flatten;
    let decision = decide(&input)?;
    assert_eq!(exit_reason(&decision), Some(ExitReason::KillFlatten));
    assert!(
        decision
            .increase_blocks
            .contains(&IncreaseBlock::KillFlatten)
    );
    Ok(())
}

/// T108 (manage half): the pinned thesis reports the RB pair fire (sTF HELD after a SCOUT filled
/// in TESTING, `THESIS{PAIR_HELD}`); the decision exits the whole inventory on R5.
#[test]
fn t108_pair_fire_emission_exits() -> TestResult {
    let held = level_event(LevelEventKind::LevelHeld, LsmRow::L06, false)?;
    let mut input = base()?;
    input.position.build = BuildPhase::ScoutOnly;
    input.position.inventory = qty("0.4")?;
    input.thesis.signals = vec![pair_fire(held, ThesisDeath::PairHeld)];
    let decision = decide(&input)?;
    assert_eq!(decision.bundle.rule, ManageRule::R5);
    assert_eq!(
        exit_reason(&decision),
        Some(ExitReason::Thesis(ThesisDeath::PairHeld))
    );
    assert_eq!(decision.order.map(|o| o.qty), Some(qty("0.4")?));
    Ok(())
}

/// Same-step thesis EXIT with an unfilled CONFIRMATION resting: one bundle, the increase cancel
/// first (SC-CORE 카드 수명 "증가 취소가 먼저이고 결정은 1개").
#[test]
fn thesis_exit_cancels_resting_increase_first_in_one_bundle() -> TestResult {
    let mut input = base()?;
    input.position.build = BuildPhase::Building;
    input.position.resting_increase = true;
    let retest_reject = level_event(LevelEventKind::Accept, LsmRow::L11, true)?;
    input.thesis.signals = vec![pair_fire(retest_reject, ThesisDeath::RetestReject)];
    let decision = decide(&input)?;
    assert_eq!(decision.ordered_actions(), vec![A::Cancel, A::Exit]);
    assert_eq!(
        exit_reason(&decision),
        Some(ExitReason::Thesis(ThesisDeath::RetestReject))
    );
    Ok(())
}

/// T133: 1H SB held while 4H confirms the opposite structure, zone intact — no EXIT, the R7 latch
/// is written, resting increases cancelled; afterwards T rests 100 % (runner 0), PYRAMID and
/// PROMOTE stay blocked, and only the pair fire exits. Ablation ⑰ (config) is the EXIT variant.
#[test]
fn t133_htf_opposite_structure_degrades_until_pair_fire() -> TestResult {
    let mut input = base()?;
    input.position.resting_increase = true;
    input.thesis.htf_opposite_confirmed = true;
    let latch = decide(&input)?;
    assert_eq!(latch.bundle.rule, ManageRule::R7);
    assert_eq!(latch.reason, ManageReason::HtfReversalDegrade);
    assert!(latch.set_htf_latch && latch.bundle.exit.is_none());
    assert!(has(&latch, A::Cancel) && has(&latch, A::Hold) && has(&latch, A::AddBlock));

    let mut latched = base()?;
    latched.thesis.htf_latch = true;
    latched.target.event = TEvent::Approach;
    assert_eq!(decide(&latched)?.bundle.reduce_qty, Some(Qty(E8)));

    latched.target.event = TEvent::None;
    latched.thesis.continuation.pullback_resume = true;
    latched.advance = AdvanceFacts {
        promotion: Some(BTreeSet::new()),
        pyramid_accept_eligible: true,
        pyramid_pullback_eligible: true,
        build_stage: Some(EntryStage::Conviction),
        new_blocking_inside: false,
    };
    let blocked = decide(&latched)?;
    assert!(!is_increase(&blocked) && blocked.bundle.exit.is_none());
    assert_eq!(blocked.bundle.rule, ManageRule::R18);

    let accept_against = level_event(LevelEventKind::Accept, LsmRow::L10, false)?;
    latched.thesis.signals = vec![pair_fire(accept_against, ThesisDeath::AcceptAgainst)];
    let death = decide(&latched)?;
    assert_eq!(
        exit_reason(&death),
        Some(ExitReason::Thesis(ThesisDeath::AcceptAgainst))
    );

    let arm = MgmtPolicy {
        htf_reversal: HtfReversalAction::Exit,
        ..MgmtPolicy::v3_initial()
    };
    let exit = manage_decide(&input, &arm)?;
    assert_eq!(exit_reason(&exit), Some(ExitReason::HtfReversal));
    Ok(())
}

/// STATE-02: `continuation_weakened` and other label changes (flow, alignment, room) degrade the
/// thesis — HOLD with increases blocked — and never exit.
#[test]
fn label_changes_degrade_but_never_exit() -> TestResult {
    let mut input = base()?;
    input.thesis.degrade = DegradeFacts {
        flow_weakened: true,
        alignment_downgraded: true,
        room_recheck_failed: false,
    };
    input.advance.build_stage = Some(EntryStage::Confirmation);
    let decision = decide(&input)?;
    assert_eq!(decision.bundle.rule, ManageRule::R18);
    assert!(has(&decision, A::Hold) && has(&decision, A::AddBlock));
    assert!(decision.bundle.exit.is_none() && !is_increase(&decision));
    Ok(())
}

/// Same input → same decision (no hidden state, no clock).
#[test]
fn decisions_are_deterministic() -> TestResult {
    let mut input = base()?;
    input.target.event = TEvent::Accept;
    input.advance.pyramid_accept_eligible = true;
    input.position.tactical_resting_qty = qty("0.1")?;
    let first = decide(&input)?;
    assert_eq!(first, decide(&input.clone())?);
    assert_eq!(first, decide(&input)?);
    assert!(has(&first, A::Pyramid) && has(&first, A::Cancel));
    Ok(())
}

// ---- totality ------------------------------------------------------------------------------

const EVENTS: [TEvent; 11] = [
    TEvent::None,
    TEvent::Approach,
    TEvent::NearReject,
    TEvent::Touch,
    TEvent::Reject,
    TEvent::CloseBreak,
    TEvent::Accept,
    TEvent::RetestHold,
    TEvent::BreakFail,
    TEvent::Expire,
    TEvent::Leave,
];
const ALIGNMENTS: [Alignment; 3] = [Alignment::With, Alignment::Neutral, Alignment::Against];
const KILLS: [KillMode; 3] = [KillMode::Clear, KillMode::Entries, KillMode::Flatten];
const BUILDS: [BuildPhase; 4] = [
    BuildPhase::ScoutOnly,
    BuildPhase::Building,
    BuildPhase::Built,
    BuildPhase::Pyramided(1),
];
/// Identical · grade ① (config only) · grade ② PROTECT_ONLY.
fn fingerprint_grade(index: usize) -> FingerprintGrade {
    match index {
        1 => FingerprintGrade::PinnedConfig {
            sections: BTreeSet::from(["mgmt".to_owned()]),
            fields: BTreeSet::new(),
        },
        2 => FingerprintGrade::ProtectOnly {
            fields: BTreeSet::from([FingerprintField::EngineVersion]),
        },
        _ => FingerprintGrade::Identical,
    }
}

/// `checkpoint_decide` outcomes: not fired · HOLD · REDUCE 0.3 · EXIT.
fn checkpoint_decision(index: usize) -> Fallible<CheckpointDecision> {
    let fired = BTreeSet::from([CheckpointFire::Horizon]);
    let room = RoomNow {
        net_target: 0,
        u: 1,
        room_now: None,
    };
    let next = CheckpointState {
        extensions: 1,
        reduce_used: false,
        due_bars: 108,
    };
    Ok(match index {
        1 => CheckpointDecision::Hold { fired, room, next },
        2 => CheckpointDecision::Reduce {
            fired,
            room,
            reduce_qty: qty("0.3")?,
            keep_qty: qty("0.7")?,
            next,
        },
        3 => CheckpointDecision::Exit { fired, room },
        _ => CheckpointDecision::NotFired,
    })
}

/// Deterministic bit mixer (splitmix64) choosing the boolean facts of one combination.
fn mix(mut z: u64) -> u64 {
    z = z.wrapping_add(0x9E37_79B9_7F4A_7C15);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

struct Axes {
    reconciling: bool,
    kill: KillMode,
    protection: usize,
    signal: usize,
    event: TEvent,
    alignment: Alignment,
    checkpoint: usize,
    fingerprint: usize,
    build: BuildPhase,
    index: u64,
    profile: Profile,
}

/// How the boolean facts of one combination are chosen: all quiet, dense (each fact 1/2) and
/// sparse (1/16) deterministic mixes, and the two increase families R15 · R16 alone (quiet facts
/// are rare under the dense mix, so the increase rows would otherwise go unexercised).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Profile {
    Quiet,
    Dense,
    Sparse,
    PullbackPyramid,
    Build,
}

const PROFILES: [Profile; 5] = [
    Profile::Quiet,
    Profile::Dense,
    Profile::Sparse,
    Profile::PullbackPyramid,
    Profile::Build,
];

impl Axes {
    fn flag(&self, n: u64) -> bool {
        match self.profile {
            Profile::Quiet => false,
            Profile::Dense => mix(self.index) >> n & 1 == 1,
            Profile::Sparse => mix(self.index.wrapping_mul(64).wrapping_add(n)) & 15 == 0,
            Profile::PullbackPyramid => n == 24 || n == 27,
            Profile::Build => n == 28,
        }
    }
}

/// Thesis step of an SB (rejection) campaign: none · RISK · RISK_CLEARED · pair fire, with the
/// `risk_active` the pinned thesis reports after it (`standing` = RISK from an earlier step).
fn thesis_step(index: usize, standing: bool) -> Fallible<(Vec<ThesisEmission>, bool)> {
    use ThesisSignalKind::{Risk, RiskCleared};
    Ok(match index {
        1 => {
            let event = level_event(LevelEventKind::CloseBreak, LsmRow::L05, false)?;
            (vec![emission(Risk, event, None)], true)
        }
        2 => {
            let event = level_event(LevelEventKind::BreakFail, LsmRow::L14, false)?;
            (vec![emission(RiskCleared, event, None)], false)
        }
        3 => {
            let event = level_event(LevelEventKind::Accept, LsmRow::L10, false)?;
            (vec![pair_fire(event, ThesisDeath::AcceptAgainst)], false)
        }
        _ => (Vec::new(), standing),
    })
}

fn build_input(axes: &Axes) -> Fallible<ManageInput> {
    let mut input = base()?;
    input.accounting = if axes.reconciling {
        AccountingStatus::Reconciling
    } else {
        AccountingStatus::Consistent
    };
    input.kill = axes.kill;
    input.protection.status = [
        ProtectionStatus::Protected,
        ProtectionStatus::Pending,
        ProtectionStatus::Degraded,
    ][axes.protection];
    // Pending: 1 minute old (re-arm); Degraded: 6 minutes old (exit).
    let age_min = [0, 1, 6][axes.protection];
    input.protection.unprotected_since =
        (axes.protection > 0).then(|| Ts(input.decided_at.0 - age_min * 60_000_000));
    let (signals, risk_active) = thesis_step(axes.signal, axes.flag(15))?;
    input.thesis.signals = signals;
    input.thesis.anchor_risk_active = risk_active;
    input.target.event = axes.event;
    input.target.alignment = axes.alignment;
    input.target.stf_bar = Some(StfBar {
        high: px("109")?,
        low: px("107")?,
        close: px("107.5")?,
    });
    input.target.tactical_filled_qty = if axes.flag(0) { qty("0.2")? } else { Qty(0) };
    input.checkpoint = checkpoint_decision(axes.checkpoint)?;
    input.fingerprint = fingerprint_grade(axes.fingerprint);
    input.position.build = axes.build;
    input.position.resting_increase = axes.flag(1);
    input.position.tactical_resting_qty = if axes.flag(2) { qty("0.4")? } else { Qty(0) };
    input.position.layer_filled = axes.flag(3);
    input.protection.realtime_stop_filled = axes.flag(4);
    input.margin.buffer_violated = axes.flag(6);
    input.margin.feasible_reduce_qty = axes.flag(8).then_some(Qty(E8 / 4));
    input.protection.close_stop = axes.flag(9).then_some(Px(101 * E8));
    input.thesis.close_stop_verdict = if axes.flag(10) {
        CloseStopVerdict::Breached
    } else {
        CloseStopVerdict::Held
    };
    input.thesis.scout_unconfirmed = axes.flag(11);
    input.thesis.htf_opposite_confirmed = axes.flag(13);
    input.thesis.htf_latch = axes.flag(14);
    input.thesis.degrade.flow_weakened = axes.flag(16);
    input.gates.data_gap = axes.flag(18);
    input.gates.event_window = axes.flag(20);
    input.thesis.continuation.new_trail_swing = axes.flag(22).then_some(Px(102 * E8));
    input.thesis.continuation.latest_trail_swing = axes.flag(23).then_some(Px(101 * E8));
    input.thesis.continuation.pullback_resume = axes.flag(24);
    input.advance = AdvanceFacts {
        promotion: axes.flag(25).then(BTreeSet::new),
        pyramid_accept_eligible: axes.flag(26),
        pyramid_pullback_eligible: axes.flag(27),
        build_stage: axes.flag(28).then_some(EntryStage::Confirmation),
        new_blocking_inside: axes.flag(29),
    };
    let verdict = match (axes.flag(30), axes.flag(31)) {
        (true, _) => RetestLayerVerdict::Fail,
        (false, true) => RetestLayerVerdict::Pending,
        (false, false) => RetestLayerVerdict::Confirmed,
    };
    input.target.pyramid_retest = axes.flag(32).then_some(RetestLayer {
        verdict,
        layer_qty: qty("0.1")?,
    });
    Ok(input)
}

/// The canon's stop rows R0~R9 in table order, read from the facts (MGMT-01), for comparison.
fn expected_stop_rule(axes: &Axes, input: &ManageInput, htf_exit: bool) -> Option<ManageRule> {
    let thesis = &input.thesis;
    let close_beyond = thesis.close_stop_verdict == CloseStopVerdict::Breached;
    let rows = [
        (axes.reconciling, ManageRule::R0),
        (axes.kill == KillMode::Flatten, ManageRule::R1),
        (input.protection.realtime_stop_filled, ManageRule::R2),
        (input.margin.buffer_violated, ManageRule::R3),
        (axes.protection > 0, ManageRule::R4),
        (axes.signal == 3, ManageRule::R5),
        (close_beyond, ManageRule::R6),
        (
            htf_exit && thesis.htf_opposite_confirmed && !thesis.htf_latch,
            ManageRule::R7,
        ),
        (thesis.scout_unconfirmed, ManageRule::R8),
        (axes.signal == 1, ManageRule::R9),
    ];
    rows.into_iter()
        .find_map(|(fires, rule)| fires.then_some(rule))
}

/// Any fact that must block every increase (MGMT-01 R0 · R4 · R7 · R9 · R10, MGMT-00 degrade).
fn increase_forbidden(axes: &Axes, input: &ManageInput) -> bool {
    let thesis = &input.thesis;
    let anchor_risk = thesis.anchor_risk_active;
    axes.reconciling
        || axes.kill != KillMode::Clear
        || axes.protection > 0
        || axes.fingerprint == 2
        || input.gates.data_gap
        || input.gates.event_window
        || thesis.htf_latch
        || thesis.htf_opposite_confirmed
        || anchor_risk
        || thesis.degrade.flow_weakened
}

fn check_combination(axes: &Axes, policy: &MgmtPolicy) -> Fallible<ManageRule> {
    let input = build_input(axes)?;
    let htf_exit = policy.htf_reversal == HtfReversalAction::Exit;
    let decision = manage_decide(&input, policy)?;
    let rule = decision.bundle.rule;
    if let Some(expected) = expected_stop_rule(axes, &input, htf_exit) {
        assert_eq!(rule, expected, "first-match stop row");
    }
    if increase_forbidden(axes, &input) {
        assert!(!is_increase(&decision), "increase under a block: {rule:?}");
    }
    let reduces = has(&decision, A::Exit) || has(&decision, A::Reduce);
    let exit_rows = [
        ManageRule::R1,
        ManageRule::R2,
        ManageRule::R3,
        ManageRule::R4,
        ManageRule::R5,
        ManageRule::R6,
        ManageRule::R8,
        ManageRule::R11,
        ManageRule::R12,
    ];
    if reduces {
        let allowed = exit_rows.contains(&rule) || (htf_exit && rule == ManageRule::R7);
        assert!(allowed, "reduce/exit from a non-reducing row {rule:?}");
    }
    if rule == ManageRule::R7 {
        assert!(input.thesis.htf_opposite_confirmed);
        assert_eq!(reduces, htf_exit, "R7 exits only on ablation ⑰");
    }
    if !decision.increase_blocks.is_empty() {
        assert!(has(&decision, A::AddBlock) || has(&decision, A::Exit));
    }
    Ok(rule)
}

/// C70-01 totality: over every combination of the enum axes (accounting · kill · protection ·
/// thesis signal · T event · alignment · checkpoint · fingerprint · build) under five boolean-fact
/// profiles and both R7 policies, `manage_decide` returns exactly one valid bundle whose
/// rule is the first matching stop row, never increases under a block, reduces only from a
/// reducing row, and R7 never exits on the policy path; every row R0~R19 is reached.
#[test]
fn manage_decide_is_total_first_match() -> TestResult {
    let policies = [
        MgmtPolicy::v3_initial(),
        MgmtPolicy {
            htf_reversal: HtfReversalAction::Exit,
            ..MgmtPolicy::v3_initial()
        },
    ];
    let mut index: u64 = 0;
    let mut evaluated = 0usize;
    let mut decisive = std::collections::BTreeSet::new();
    for reconciling in [false, true] {
        for kill in KILLS {
            for protection in 0..3 {
                for signal in 0..4 {
                    for event in EVENTS {
                        for alignment in ALIGNMENTS {
                            for checkpoint in 0..4 {
                                for fingerprint in 0..3 {
                                    for build in BUILDS {
                                        index += 1;
                                        for profile in PROFILES {
                                            let axes = Axes {
                                                reconciling,
                                                kill,
                                                protection,
                                                signal,
                                                event,
                                                alignment,
                                                checkpoint,
                                                fingerprint,
                                                build,
                                                index,
                                                profile,
                                            };
                                            let policy = &policies[(index % 2) as usize];
                                            decisive.insert(check_combination(&axes, policy)?);
                                        }
                                        evaluated += PROFILES.len();
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    assert_eq!(evaluated, 5 * 2 * 3 * 3 * 4 * 11 * 3 * 4 * 3 * 4);
    assert_eq!(
        decisive.len(),
        20,
        "every row R0~R19 decides somewhere: {decisive:?}"
    );
    Ok(())
}

// ---- D-92 (engine v64) ------------------------------------------------------------------------

/// D-92: T1_NEAR_REJECT holds in the WITH column (the trend runner is not cut before T1); NEUTRAL
/// realizes the TACTICAL part and AGAINST the whole inventory as before; the ≤ v63 arm
/// (`MgmtPolicy::before_v64`) still realizes in WITH; the master switch (ablation ⑫) turns every
/// column off.
#[test]
fn d92_with_near_reject_holds_and_neutral_against_keep_the_exit() -> TestResult {
    let mut input = base()?;
    input.target.event = TEvent::NearReject;
    input.target.stf_bar = Some(StfBar {
        high: px("109")?,
        low: px("107")?,
        close: px("107.5")?,
    });
    input.position.tactical_resting_qty = qty("0.25")?;
    let v64 = MgmtPolicy::v3_initial();
    let v63 = MgmtPolicy::before_v64();
    let mut off = v64;
    off.near_reject.enabled = false;
    for (alignment, reduce) in [
        (Alignment::With, None),
        (Alignment::Neutral, Some("0.25")),
        (Alignment::Against, Some("1")),
    ] {
        input.target.alignment = alignment;
        let decision = manage_decide(&input, &v64)?;
        match reduce {
            None => {
                assert_eq!(exit_reason(&decision), None, "{alignment:?}");
                assert!(!has(&decision, A::Reduce), "{alignment:?}");
                assert!(has(&decision, A::Hold), "{alignment:?}");
            }
            Some(q) => {
                assert_eq!(
                    exit_reason(&decision),
                    Some(ExitReason::T1NearReject),
                    "{alignment:?}"
                );
                assert_eq!(decision.bundle.reduce_qty, Some(qty(q)?), "{alignment:?}");
            }
        }
        let earlier = manage_decide(&input, &v63)?;
        assert_eq!(
            exit_reason(&earlier),
            Some(ExitReason::T1NearReject),
            "{alignment:?}"
        );
        assert_eq!(exit_reason(&manage_decide(&input, &off)?), None, "{alignment:?}");
    }
    Ok(())
}

/// D-92: WITH runner 0.75 (v63 arm 0.6) — the APPROACH TACTICAL rests `floor_step(inventory ×
/// 0.25)`, the rest (≥ `floor_step(inventory × 0.75)`) is the runner; NEUTRAL 0.4 and AGAINST 0
/// unchanged; the card target plan reads the same table (T1 share 0.25).
#[test]
fn d92_with_runner_is_three_quarters_of_inventory() -> TestResult {
    use crypto_domain::trend::Rank;
    use crypto_scenario::cards::{ScenarioPolicy, build_target_plan};
    let v64 = ScenarioPolicy::v3_initial();
    let v63 = ScenarioPolicy::before_v64();
    assert_eq!(v64.runner_fraction.with, crypto_domain::num::Rate(75_000_000));
    assert_eq!(v63.runner_fraction.with, crypto_domain::num::Rate(60_000_000));
    assert_eq!(v64.runner_fraction.neutral, v63.runner_fraction.neutral);
    assert_eq!(v64.runner_fraction.against, v63.runner_fraction.against);
    let plan = build_target_plan(Alignment::With, Rank::Primary, &v64)?;
    assert_eq!(plan.t1_fraction, crypto_domain::num::Rate(25_000_000));
    let mut input = base()?;
    input.target.event = TEvent::Approach;
    for (table, inventory, alignment, tactical, runner) in [
        (v64, "1", Alignment::With, "0.25", "0.75"),
        (v64, "0.333", Alignment::With, "0.083", "0.25"),
        (v64, "1", Alignment::Neutral, "0.6", "0.4"),
        (v64, "1", Alignment::Against, "1", "0"),
        (v63, "1", Alignment::With, "0.4", "0.6"),
    ] {
        input.target.runner_fraction = table.runner_fraction;
        input.target.alignment = alignment;
        input.position.inventory = qty(inventory)?;
        let decision = decide(&input)?;
        assert_eq!(
            decision.bundle.reduce_qty,
            Some(qty(tactical)?),
            "{alignment:?} {inventory}"
        );
        let left = qty(inventory)?.checked_sub(qty(tactical)?)?;
        assert_eq!(left, qty(runner)?);
    }
    // Inventory 0.333: the runner 0.250 is one step above floor_step(0.333 × 0.75) = 0.249 —
    // the TACTICAL share rounds down, so the runner never falls below 0.75 of the inventory.
    Ok(())
}
