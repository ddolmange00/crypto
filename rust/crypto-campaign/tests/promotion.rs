//! PROMOTE / REPLAN requests, the explicit management revision, the entry pin, same-tick exit order
//! and the LLM fallback alert (PLAN I30 C70-06; STRATEGY §6 MGMT-01 R14 · R17 · MGMT-06; §9 EXEC-00
//! 3; T07 T35 T90 T91 T99 T106). Synthetic campaigns; prices in USDT.
use std::collections::{BTreeMap, BTreeSet};

use crypto_campaign::accounting::{
    CampaignLedger, FillTarget, LedgerFill, Liquidity, ReduceCause, ReduceScope,
};
use crypto_campaign::promotion::{
    CurrentCardRef, FallbackAlert, PinAxis, PromoteBlock, PromotionError, PromotionFacts,
    apply_scenario_revision, assess_management_basis, build_promote_request, build_replan_request,
    compute_accept_stop_floor, evaluate_llm_fallback, evaluate_promotion,
};
use crypto_campaign::ratchet::close_stop::{CancelScope, ExitStep, build_exit_steps};
use crypto_campaign::reservation::{
    CampaignBudget, LegReservation, ReleaseReason, ReservationError, ReservationPolicy,
};
use crypto_domain::campaign::{
    BuildPhase, Campaign, CampaignFields, CampaignLifecycle, CampaignPin, ExitCause, ExitReason,
    LayerKind, ManageAction, ManageIntent, ManageIntentFields, ManageRule, TEvent, ThesisDeath,
};
use crypto_domain::capability::CapabilityState;
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields, Multipliers};
use crypto_domain::ids::{
    CampaignId, CardId, Digest32, EpisodeId, LayerId, LevelId, LevelTrackId, ReservationId,
    Revision, ViewId,
};
use crypto_domain::level::{LevelEventKey, LevelEventKind};
use crypto_domain::num::{CashFlow, Dur, E8, Money, Px, Qty, Rate, Ts, settle_cash_flow};
use crypto_domain::scenario::{
    CardPin, ChangeAction, EntryStage, RevisionCause, ScenarioChangeRequest, ScenarioRevision,
    ScenarioRevisionFields, ScenarioRevisionKind, ZoneBand,
};
use crypto_domain::semantic::{
    ClassificationEnvelopeV1, ClassificationEnvelopeV1Fields, EventClassificationV1Fields,
    FallbackReason, PolicyTone, TextDirection, TextEventKind, TextHorizon, TextRisk,
    ValidationStatus,
};
use crypto_domain::shadow::{
    FillArm, MarkSource, ProtectionState, ProtectionStateFields, ProtectionStatus, ShadowFill,
    ShadowFillFields, StopLine,
};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::Alignment;
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::tags::{SymbolCapabilities, evaluate_readiness};

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
type TestResult = Fallible<()>;

const CAMPAIGN: CampaignId = CampaignId(3);
const CARD: CardId = CardId(11);
const MANAGEMENT_REVISION: Revision = Revision(4);

fn px(units: i64) -> Px {
    Px(units * E8)
}

fn usdt(amount: i128) -> Money {
    Money(amount * i128::from(E8) * i128::from(E8))
}

fn entry_pin() -> CampaignPin {
    CampaignPin {
        entry_recipe: None,
        package: None,
        card_id: CARD,
        card_revision: Revision(2),
        map_revision: Revision(9),
        recipe_versions: Vec::new(),
        policy_version: "campaign.v3.1".to_string(),
        config_hash: Digest32([1; 32]),
        release_bundle_id: Digest32([2; 32]),
    }
}

/// NEUTRAL long campaign: R0 100, realized 12, `S_close` 98, `E_rt` 95.
fn campaign(latch: bool) -> Fallible<Campaign> {
    let protection = ProtectionState::try_from(ProtectionStateFields {
        campaign_id: CAMPAIGN,
        side: Side::Long,
        close_stop: Some(StopLine {
            px: px(98),
            version: 1,
        }),
        realtime_stop: StopLine {
            px: px(95),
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
        entry_card_pin: entry_pin(),
        current_management_scenario_revision: MANAGEMENT_REVISION,
        r0_plan: usdt(100),
        r_filled: Money(0),
        build_state: BuildPhase::Built,
        layers: Vec::new(),
        realized: usdt(12),
        unrealized: usdt(30),
        protection,
        cost_budget: usdt(25),
        cost_spent: usdt(1),
        promotion_history: Vec::new(),
        htf_reversal_latch: latch,
    })?)
}

fn accept_key() -> LevelEventKey {
    LevelEventKey {
        track_id: LevelTrackId(5),
        stf: Tf::H1,
        episode_id: EpisodeId(8),
        kind: LevelEventKind::Accept,
        bar_close_time: Ts(3_600_000_000),
    }
}

fn neutral_runner_accept_with() -> PromotionFacts {
    PromotionFacts {
        t_event: TEvent::Accept,
        entry_alignment: Alignment::Neutral,
        current_alignment: Alignment::With,
        runner_qty: Qty(40_000_000),
    }
}

fn answer(
    request: &ScenarioChangeRequest,
    kind: ScenarioRevisionKind,
) -> Fallible<ScenarioRevision> {
    Ok(ScenarioRevision::try_from(ScenarioRevisionFields {
        card_id: CARD,
        from: request.current_revision,
        to: Revision(request.current_revision.0 + 1),
        kind,
        cause: RevisionCause::ChangeRequest {
            campaign_id: request.campaign_id,
            current_revision: request.current_revision,
        },
    })?)
}

const NEXT_T: ViewId = ViewId {
    level_id: LevelId(21),
    sub_index: 0,
};

#[test]
fn t91_neutral_runner_at_t1_accept_turning_with_is_promoted_not_exited() -> TestResult {
    let before = campaign(false)?;
    let facts = neutral_runner_accept_with();
    assert!(evaluate_promotion(&before, &facts).is_empty());
    let t1 = ZoneBand {
        lo: px(110),
        hi: px(112),
    };
    let floor = compute_accept_stop_floor(Side::Long, t1, Px(50_000_000), Px(1_000_000))?;
    let request = build_promote_request(&before, &facts, accept_key(), floor, Some(NEXT_T))?;
    assert_eq!(request.action, ChangeAction::Promote);
    assert_eq!(request.entry_card_pin, before.entry_card_pin);
    let delta = request.requested_policy_delta;
    assert_eq!(delta.runner_alignment, Some(Alignment::With));
    assert_eq!(delta.pyramid_allowed, Some(true));
    assert_eq!(delta.close_stop_floor, Some(Px(109 * E8 + 50_000_000)));

    let revision = answer(&request, ScenarioRevisionKind::Promoted)?;
    let after = apply_scenario_revision(&before, &request, &revision, Ts(7))?;
    assert_eq!(after.current_management_scenario_revision, Revision(5));
    assert_eq!(after.promotion_history.len(), 1);
    assert_eq!(
        after.protection.close_stop.map(|line| line.px),
        Some(Px(109 * E8 + 50_000_000)),
        "S := max(S, T.lo − ε)"
    );
    // R0_plan, realized PnL, campaign id and the entry pin do not move (T35).
    assert_eq!(
        (after.r0_plan, after.realized, after.campaign_id),
        (before.r0_plan, before.realized, before.campaign_id)
    );
    assert_eq!(after.entry_card_pin, before.entry_card_pin);
    assert_eq!(after.lifecycle, CampaignLifecycle::Open);
    // Promoted once: the next ACCEPT is REPLAN only.
    assert!(evaluate_promotion(&after, &facts).contains(&PromoteBlock::AlreadyPromoted));
    Ok(())
}

#[test]
fn t90_against_campaign_is_never_promoted() -> TestResult {
    let against = PromotionFacts {
        entry_alignment: Alignment::Against,
        ..neutral_runner_accept_with()
    };
    let blocks = evaluate_promotion(&campaign(false)?, &against);
    assert!(blocks.contains(&PromoteBlock::AgainstEntry));
    assert!(matches!(
        build_promote_request(&campaign(false)?, &against, accept_key(), px(109), None),
        Err(PromotionError::NotEligible(_))
    ));
    // Every other failed condition is named too (why-not record).
    let latched = evaluate_promotion(
        &campaign(true)?,
        &PromotionFacts {
            t_event: TEvent::Touch,
            current_alignment: Alignment::Neutral,
            runner_qty: Qty(0),
            ..neutral_runner_accept_with()
        },
    );
    let expected: BTreeSet<_> = [
        PromoteBlock::NotAccept,
        PromoteBlock::NotWithNow,
        PromoteBlock::NoRunner,
        PromoteBlock::HtfReversalLatch,
    ]
    .into();
    assert_eq!(latched, expected);
    Ok(())
}

#[test]
fn the_management_revision_moves_only_by_the_reducer_answer_to_this_request() -> TestResult {
    let before = campaign(false)?;
    let request = build_replan_request(
        &before,
        RevisionCause::LevelEvent(LevelEventKey {
            kind: LevelEventKind::LevelExpire,
            ..accept_key()
        }),
        NEXT_T,
    );
    let good = answer(&request, ScenarioRevisionKind::Revised)?;
    // A map revision the campaign did not ask for does not move it.
    let unrequested = ScenarioRevision::try_from(ScenarioRevisionFields {
        cause: RevisionCause::MapRevision {
            map_revision: Revision(10),
        },
        ..*good
    })?;
    assert_eq!(
        apply_scenario_revision(&before, &request, &unrequested, Ts(1)),
        Err(PromotionError::NotRequested)
    );
    // A stale answer (CAS on the current management revision).
    let stale_request = ScenarioChangeRequest {
        current_revision: Revision(3),
        ..request.clone()
    };
    let stale = answer(&stale_request, ScenarioRevisionKind::Revised)?;
    assert!(matches!(
        apply_scenario_revision(&before, &stale_request, &stale, Ts(1)),
        Err(PromotionError::StaleRevision { .. })
    ));
    // The entry pin is immutable: a request carrying another pin is refused.
    let repinned = ScenarioChangeRequest {
        entry_card_pin: CampaignPin {
            entry_recipe: None,
            package: None,
            map_revision: Revision(10),
            ..entry_pin()
        },
        ..request.clone()
    };
    assert_eq!(
        apply_scenario_revision(&before, &repinned, &good, Ts(1)),
        Err(PromotionError::PinMismatch)
    );
    // A PROMOTED answer does not answer a REPLAN.
    let promoted = answer(&request, ScenarioRevisionKind::Promoted)?;
    assert!(matches!(
        apply_scenario_revision(&before, &request, &promoted, Ts(1)),
        Err(PromotionError::KindMismatch { .. })
    ));
    // REPLAN: the target moves, protection stays (보호 불변), no promotion recorded.
    let after = apply_scenario_revision(&before, &request, &good, Ts(1))?;
    assert_eq!(request.requested_policy_delta.target_view, Some(NEXT_T));
    assert_eq!(after.current_management_scenario_revision, Revision(5));
    assert_eq!(after.protection, before.protection);
    assert!(after.promotion_history.is_empty());
    Ok(())
}

#[test]
fn an_answer_that_revises_another_card_is_refused() -> TestResult {
    let before = campaign(false)?;
    let request = build_replan_request(
        &before,
        RevisionCause::LevelEvent(LevelEventKey {
            kind: LevelEventKind::LevelExpire,
            ..accept_key()
        }),
        NEXT_T,
    );
    let foreign = ScenarioRevision::try_from(ScenarioRevisionFields {
        card_id: CardId(99),
        ..*answer(&request, ScenarioRevisionKind::Revised)?
    })?;
    assert_eq!(
        apply_scenario_revision(&before, &request, &foreign, Ts(1)),
        Err(PromotionError::ForeignCard(CardId(99)))
    );
    Ok(())
}

#[test]
fn t07_a_card_that_moved_on_keeps_the_pinned_rules_and_is_reevaluated() -> TestResult {
    let held = campaign(false)?;
    let same = CardPin {
        package: None,
        map_revision: Revision(9),
        recipe_versions: Vec::new(),
        config_hash: Digest32([1; 32]),
        emergency_px: px(95),
        calibration_artifact_id: None,
    };
    let steady = assess_management_basis(
        &held,
        CurrentCardRef {
            card_id: CARD,
            revision: MANAGEMENT_REVISION,
            pin: &same,
        },
    )?;
    assert!(steady.drift.is_empty());
    assert_eq!(
        (steady.revalidate_against, steady.cancel_unfilled_stages),
        (None, false)
    );

    // The structure was re-drawn: new map revision, new E, a revision the campaign never asked for.
    let redrawn = CardPin {
        package: None,
        map_revision: Revision(12),
        emergency_px: px(93),
        ..same.clone()
    };
    let moved = assess_management_basis(
        &held,
        CurrentCardRef {
            card_id: CARD,
            revision: Revision(6),
            pin: &redrawn,
        },
    )?;
    assert_eq!(moved.rules, &held.entry_card_pin, "원 규칙 보존");
    let expected: BTreeSet<_> = [PinAxis::ManagementRevision, PinAxis::MapRevision].into();
    assert_eq!(moved.drift, expected);
    assert_eq!(moved.revalidate_against, Some(Revision(6)));
    assert!(moved.cancel_unfilled_stages);
    assert!(matches!(
        assess_management_basis(
            &held,
            CurrentCardRef {
                card_id: CardId(99),
                revision: MANAGEMENT_REVISION,
                pin: &same,
            },
        ),
        Err(PromotionError::ForeignCard(CardId(99)))
    ));
    Ok(())
}

fn request(layer: u64, stage_fraction: Rate) -> Fallible<CapitalRequest> {
    Ok(CapitalRequest::try_from(CapitalRequestFields {
        campaign_id: CAMPAIGN,
        layer_id: LayerId(layer),
        symbol: Symbol::BTC,
        side: Side::Long,
        risk_fraction: Rate(1_000_000),
        multipliers: Multipliers {
            alignment: Rate(E8),
            rank: Rate(E8),
        },
        stage_fraction,
        limit_px: px(100),
        emergency_px: px(95),
        intent_hash: Digest32([u8::try_from(layer)?; 32]),
        requested_at: Ts(0),
    })?)
}

fn leg(layer: u64, units: i64) -> LegReservation {
    LegReservation {
        reservation_id: ReservationId(layer),
        layer_id: LayerId(layer),
        qty: Qty(units * E8),
        u_px: px(1),
        leg_cost: Money(0),
    }
}

fn shadow(qty: Qty, price: Px, liquidity: Liquidity) -> Fallible<ShadowFill> {
    let fees = ScenarioPolicy::v3_initial().fees;
    let rate = match liquidity {
        Liquidity::Maker => fees.maker,
        Liquidity::Taker => fees.taker,
    };
    Ok(ShadowFill::try_from(ShadowFillFields {
        intent_hash: Digest32([9; 32]),
        qty,
        px: price,
        fee: settle_cash_flow(Money::notional(price, qty), rate, CashFlow::Pay)?,
        arm: FillArm::Tob,
        filled_at: Ts(1),
        late: false,
    })?)
}

#[test]
fn t99_same_tick_thesis_exit_cancels_the_unfilled_confirmation_first_in_one_decision() -> TestResult
{
    let policy = ReservationPolicy::INITIAL;
    let stages = [EntryStage::Scout, EntryStage::Confirmation];
    let mut budget = CampaignBudget::open(CAMPAIGN, usdt(100), &stages, policy)?;
    let mut ledger = CampaignLedger::open(CAMPAIGN, Side::Long, ScenarioPolicy::v3_initial().fees);
    budget.reserve_stage(
        EntryStage::Scout,
        &request(1, policy.stage_split.scout)?,
        leg(1, 40),
    )?;
    let scout = shadow(Qty(40 * E8), px(100), Liquidity::Maker)?;
    budget.record_fill(ReservationId(1), scout.qty, px(1))?;
    ledger.record_fill(LedgerFill {
        fill: &scout,
        target: FillTarget::Increase {
            layer_id: LayerId(1),
            kind: LayerKind::Build(EntryStage::Scout),
            u_px: px(1),
        },
        liquidity: Liquidity::Maker,
        decision_mid: None,
    })?;
    budget.release(ReservationId(1), ReleaseReason::Completed)?;
    budget.reserve_stage(
        EntryStage::Confirmation,
        &request(2, policy.stage_split.confirmation)?,
        leg(2, 35),
    )?;
    let r_filled = budget.r_filled();

    // Pair fire and the unfilled CONFIRMATION on the same tick: one bundle {CANCEL + EXIT}.
    let bundle = ManageIntent::try_from(ManageIntentFields {
        campaign_id: CAMPAIGN,
        rule: ManageRule::R5,
        actions: [ManageAction::Cancel, ManageAction::Exit].into(),
        exit: Some(ExitCause {
            reason: ExitReason::Thesis(ThesisDeath::AcceptAgainst),
            late: false,
        }),
        reduce_qty: None,
        decided_at: Ts(2),
    })?;
    let steps = build_exit_steps(CancelScope::IncreaseOnly, Qty(0));
    assert_eq!(
        steps,
        vec![
            ExitStep::Cancel(CancelScope::IncreaseOnly),
            ExitStep::ReduceOnlyExit
        ]
    );
    let mut applied: BTreeMap<usize, &str> = BTreeMap::new();
    for (index, step) in steps.iter().enumerate() {
        match step {
            ExitStep::Cancel(_) => {
                let released = budget.release_all(ReleaseReason::Cancelled)?;
                assert_eq!(released.len(), 1);
                assert_eq!(released[0].unfilled_risk, usdt(35), "dropped, not carried");
                applied.insert(index, "cancel");
            }
            ExitStep::ReduceOnlyExit => {
                assert_eq!(
                    budget.open_reservations().count(),
                    0,
                    "cancel precedes the exit"
                );
                let exit = shadow(ledger.open_qty(), px(97), Liquidity::Taker)?;
                ledger.record_fill(LedgerFill {
                    fill: &exit,
                    target: FillTarget::Reduce {
                        scope: ReduceScope::Campaign,
                        cause: ReduceCause::Voluntary,
                    },
                    liquidity: Liquidity::Taker,
                    decision_mid: None,
                })?;
                applied.insert(index, "exit");
            }
            ExitStep::RearmProtection => {
                applied.insert(index, "rearm");
            }
        }
    }
    assert_eq!(
        applied.values().copied().collect::<Vec<_>>(),
        ["cancel", "exit"]
    );
    assert_eq!(bundle.actions.len(), 2, "one decision");
    assert_eq!((ledger.open_qty(), budget.r_filled()), (Qty(0), r_filled));
    ledger.validate_against_budget(&budget)?;
    // The cancelled increase cannot come back as a new fill of the budget.
    assert_eq!(
        budget.record_fill(ReservationId(2), Qty(E8), px(1)),
        Err(ReservationError::UnknownReservation(ReservationId(2)))
    );
    Ok(())
}

fn fallback_envelope(available_at: Ts) -> Fallible<ClassificationEnvelopeV1> {
    Ok(ClassificationEnvelopeV1::try_from(
        ClassificationEnvelopeV1Fields {
            classification: None,
            validation_status: ValidationStatus::Fallback,
            fallback_reason: Some(FallbackReason::Timeout),
            model: "local".to_string(),
            prompt_version: "v1".to_string(),
            input_hash: Digest32([4; 32]),
            generated_at: available_at,
            available_at,
            expires_at: Ts(available_at.0 + Dur::HOUR.0),
        },
    )?)
}

fn valid_envelope(available_at: Ts) -> Fallible<ClassificationEnvelopeV1> {
    let classification = EventClassificationV1Fields {
        evidence_quotes: Vec::new(),
        reasoning: String::new(),
        event_kind: TextEventKind::Regulatory,
        direction: TextDirection::Positive,
        magnitude: 2,
        risk: TextRisk::Medium,
        horizon: TextHorizon::Days,
        affected: vec!["BTC".to_string()],
        confidence: Rate(9 * E8 / 10),
        policy_tone: PolicyTone::NotStated,
    };
    Ok(ClassificationEnvelopeV1::try_from(
        ClassificationEnvelopeV1Fields {
            classification: Some(classification.try_into()?),
            validation_status: ValidationStatus::Valid,
            fallback_reason: None,
            model: "local".to_string(),
            prompt_version: "v1".to_string(),
            input_hash: Digest32([5; 32]),
            generated_at: available_at,
            available_at,
            expires_at: Ts(available_at.0 + Dur::HOUR.0),
        },
    )?)
}

/// STRATEGY D-41: a FALLBACK envelope is one alert and nothing else.
#[test]
fn t106_llm_fallback_raises_one_alert_and_holds_nothing() -> TestResult {
    let at = Ts(1_000 * Dur::SECOND.0);
    let ids = ["BTCUSDT", "DOGEUSDT", "ETH"].map(str::to_string);
    let envelope = fallback_envelope(at)?;
    // One alert naming the core symbols among the inputs (DOGEUSDT is outside CORE).
    assert_eq!(
        evaluate_llm_fallback(&envelope, &ids),
        Some(FallbackAlert {
            symbols: [Symbol::BTC, Symbol::ETH].into(),
            available_at: at,
            reason: Some(FallbackReason::Timeout),
        })
    );

    // It holds nothing: the readiness of an alerted core symbol is unchanged (SCOUT and new cards
    // stay open; the capability mask has no TEXT input, and MGMT-01 R10 has no LLM reason).
    let caps = SymbolCapabilities {
        bars: [Tf::D1, Tf::H4, Tf::H1, Tf::M15, Tf::M5]
            .map(|tf| (tf, CapabilityState::Ready))
            .into(),
        book: CapabilityState::Ready,
        funding: CapabilityState::Ready,
    };
    assert_eq!(
        evaluate_readiness(&caps).map(|ready| ready.scout_triggers),
        Ok(true)
    );
    // A FALLBACK envelope carries no classification body: no EVENT_IMPACT stance to give.
    assert!(envelope.classification.is_none());

    // No core symbol among the inputs: still the one alert, naming no symbol.
    let foreign = ["DOGEUSDT".to_string()];
    let alert = evaluate_llm_fallback(&envelope, &foreign).ok_or("the alert")?;
    assert!(alert.symbols.is_empty());

    // A VALID envelope raises nothing.
    assert_eq!(evaluate_llm_fallback(&valid_envelope(at)?, &ids), None);
    Ok(())
}
