//! Campaign and shadow contract invariants: order intents, capital grants and denials, management
//! bundles, protection no-retreat + CAS, TEXT classification envelope (ARCHITECTURE.md §2 · §5-2;
//! STRATEGY MGMT-01 · MGMT-05 · RISK-00 · §19).
use crypto_domain::campaign::{
    BuildPhase, Campaign, CampaignFields, CampaignLifecycle, CampaignPin, CheckpointOutcome,
    ExitCause, ExitReason, Layer, LayerFields, LayerKind, ManageAction, ManageIntent,
    ManageIntentFields, ManageRule, ThesisDeath,
};
use crypto_domain::capital::{
    CapitalGrant, CapitalGrantFields, CapitalRequest, CapitalRequestFields, DenialReason,
    FeasibilityChecks, Multipliers,
};
use crypto_domain::error::ContractError;
use crypto_domain::ids::{
    ApprovalId, CampaignId, CardId, Digest32, LayerId, ReservationId, Revision,
};
use crypto_domain::num::{E8, Money, Px, Qty, Rate, Ts};
use crypto_domain::semantic::{
    ClassificationEnvelopeV1, ClassificationEnvelopeV1Fields, EventClassificationV1,
    EventClassificationV1Fields, FallbackReason, PolicyTone, TextDirection, TextEventKind,
    TextHorizon, TextRisk, ValidationStatus,
};
use crypto_domain::shadow::{
    MarkSource, NoRetreatError, OrderIntent, OrderIntentBody, ProtectionState,
    ProtectionStateFields, ProtectionStatus, StopLine,
};
use crypto_domain::symbol::{Side, Symbol};
use serde_json::json;

/// 2026-09-18T08:00:00Z.
const H1_OPEN: Ts = Ts(1_789_718_400_000_000);
const HOUR: i64 = 3_600_000_000;

#[test]
fn risk_increasing_order_needs_an_approval() {
    let body = |reduce_only, approval_id| OrderIntentBody {
        recipe: None,
        package: None,
        campaign_id: CampaignId(5),
        layer_id: LayerId(1),
        symbol: Symbol::SOL,
        side: Side::Long,
        qty: Qty(100_000_000),
        reduce_only,
        approval_id,
        limit_policy: None,
        created_at: H1_OPEN,
    };
    assert!(
        OrderIntent::seal(body(true, None)).is_ok(),
        "risk reduction needs no approval"
    );
    assert!(OrderIntent::seal(body(false, None)).is_err());
    assert!(OrderIntent::seal(body(false, Some(ApprovalId(1)))).is_ok());
}

#[test]
fn selected_recipe_is_sealed_into_order_identity_and_old_orders_decode_unchanged()
-> Result<(), Box<dyn std::error::Error>> {
    use crypto_domain::ids::{RecipeId, RecipeVersion};
    let old = OrderIntent::seal(OrderIntentBody {
        recipe: None,
        package: None,
        campaign_id: CampaignId(5),
        layer_id: LayerId(1),
        symbol: Symbol::SOL,
        side: Side::Long,
        qty: Qty(100_000_000),
        reduce_only: false,
        approval_id: Some(ApprovalId(1)),
        limit_policy: None,
        created_at: H1_OPEN,
    })?;
    let old_json = serde_json::to_value(&old)?;
    assert!(old_json["body"].get("recipe").is_none());
    let decoded: OrderIntent = serde_json::from_value(old_json)?;
    assert_eq!(decoded, old);
    let mut body = old.body.clone();
    body.recipe = Some(RecipeVersion {
        recipe_id: RecipeId("A".into()),
        version: "1.0.0".into(),
    });
    let selected = OrderIntent::seal(body)?;
    assert_ne!(selected.intent_hash, old.intent_hash);
    let mut altered = selected.clone().into_fields();
    altered.body.recipe.as_mut().ok_or("recipe")?.version = "1.0.1".into();
    assert!(OrderIntent::try_from(altered).is_err());
    assert_eq!(
        serde_json::from_slice::<OrderIntent>(&serde_json::to_vec(&selected)?)?,
        selected
    );
    Ok(())
}

#[test]
fn capital_grant_is_whole_or_denied() {
    let checks = FeasibilityChecks {
        margin: true,
        liquidation: true,
        liquidity: true,
        min_qty: true,
        min_notional: true,
        protection: true,
        cost_budget: true,
    };
    let grant = |qty, feasibility| {
        CapitalGrant::try_from(CapitalGrantFields {
            campaign_id: CampaignId(5),
            layer_id: LayerId(1),
            qty: Qty(qty),
            feasibility,
            reservation_id: ReservationId(2),
            kill_epoch: 4,
            intent_hash: Digest32([1; 32]),
            expiry: Ts(H1_OPEN.0 + HOUR),
        })
    };
    assert!(grant(4_600_000, checks).is_ok());
    assert!(
        grant(0, checks).is_err(),
        "a sub-minimum leg is dropped, never granted as 0"
    );
    assert!(
        grant(
            4_600_000,
            FeasibilityChecks {
                liquidation: false,
                ..checks
            }
        )
        .is_err()
    );
    let request = |emergency| {
        CapitalRequest::try_from(CapitalRequestFields {
            campaign_id: CampaignId(5),
            layer_id: LayerId(1),
            symbol: Symbol::BTC,
            side: Side::Short,
            risk_fraction: Rate(1_000_000),
            multipliers: Multipliers {
                alignment: Rate(70_000_000),
                rank: Rate(100_000_000),
            },
            stage_fraction: Rate(40_000_000),
            limit_px: Px(8_215_000_000_000),
            emergency_px: Px(emergency),
            intent_hash: Digest32([1; 32]),
            requested_at: H1_OPEN,
        })
    };
    assert!(request(8_268_000_000_000).is_ok());
    assert!(
        request(8_200_000_000_000).is_err(),
        "short E sits above the entry"
    );
    let denial = serde_json::to_value(DenialReason::CapacityRankedOut {
        rank: 4,
        remaining_margin: Money(12),
    })
    .unwrap();
    assert_eq!(
        denial,
        json!({ "CAPACITY_RANKED_OUT": { "rank": 4, "remaining_margin": { "i128": "12" } } })
    );
    assert_eq!(
        serde_json::to_value(DenialReason::LiqBeforeEmergency).unwrap(),
        "LIQ_BEFORE_EMERGENCY"
    );
}

fn bundle(
    rule: ManageRule,
    actions: &[ManageAction],
    exit: Option<ExitReason>,
    reduce_qty: Option<i64>,
) -> Result<ManageIntent, ContractError> {
    ManageIntent::try_from(ManageIntentFields {
        campaign_id: CampaignId(5),
        rule,
        actions: actions.iter().copied().collect(),
        exit: exit.map(|reason| ExitCause {
            reason,
            late: false,
        }),
        reduce_qty: reduce_qty.map(Qty),
        decided_at: H1_OPEN,
    })
}

#[test]
fn manage_bundle_follows_mgmt_01() {
    use ManageAction as A;
    let thesis = Some(ExitReason::Thesis(ThesisDeath::AcceptAgainst));
    assert!(bundle(ManageRule::R5, &[A::Cancel, A::Exit], thesis, None).is_ok());
    assert!(bundle(ManageRule::R9, &[A::Cancel, A::Hold], None, None).is_ok());
    assert!(bundle(ManageRule::R18, &[A::Hold, A::AddBlock], None, None).is_ok());
    let checkpoint = Some(ExitReason::Checkpoint(CheckpointOutcome::Reduce));
    assert!(
        bundle(
            ManageRule::R12,
            &[A::Reduce, A::AdjustProtection],
            checkpoint,
            Some(4_000_000)
        )
        .is_ok()
    );
    assert!(
        bundle(ManageRule::R5, &[A::Exit, A::Build], thesis, None).is_err(),
        "no increase in a reducing bundle"
    );
    assert!(
        bundle(ManageRule::R5, &[A::Exit], None, None).is_err(),
        "an exit carries its reason"
    );
    assert!(
        bundle(ManageRule::R19, &[A::Hold], thesis, None).is_err(),
        "no reason without an exit"
    );
    assert!(bundle(ManageRule::R12, &[A::Hold, A::Exit], checkpoint, None).is_err());
    assert!(
        bundle(ManageRule::R12, &[A::Reduce], checkpoint, None).is_err(),
        "reduce needs a size"
    );
    assert!(bundle(ManageRule::R13, &[A::AdjustProtection], None, Some(1)).is_err());
    assert!(bundle(ManageRule::R19, &[], None, None).is_err());
}

fn protection(side: Side) -> Result<ProtectionState, ContractError> {
    ProtectionState::try_from(ProtectionStateFields {
        campaign_id: CampaignId(5),
        side,
        close_stop: None,
        realtime_stop: StopLine {
            px: Px(7_700_000_000_000),
            version: 1,
        },
        reduce_only: true,
        status: ProtectionStatus::Protected,
        mark_source: MarkSource::MarkSampled,
    })
}

#[test]
fn protection_lines_only_tighten_with_cas() {
    let long = protection(Side::Long).unwrap();
    let tightened = long
        .ratchet_realtime_stop(Px(7_710_000_000_000), 1)
        .unwrap();
    assert_eq!(
        tightened.realtime_stop,
        StopLine {
            px: Px(7_710_000_000_000),
            version: 2
        }
    );
    assert_eq!(
        tightened.ratchet_realtime_stop(Px(7_705_000_000_000), 2),
        Err(NoRetreatError::Retreat {
            from: Px(7_710_000_000_000),
            to: Px(7_705_000_000_000)
        })
    );
    assert_eq!(
        tightened.ratchet_realtime_stop(Px(7_720_000_000_000), 1),
        Err(NoRetreatError::StaleVersion {
            expected: 1,
            current: 2
        }),
        "a stale decision cannot overwrite a newer stop"
    );
    assert_eq!(
        tightened
            .ratchet_realtime_stop(Px(7_710_000_000_000), 2)
            .unwrap(),
        tightened,
        "equal = no-op"
    );
    let short = protection(Side::Short).unwrap();
    assert!(
        short
            .ratchet_realtime_stop(Px(7_710_000_000_000), 1)
            .is_err(),
        "short stop only moves down"
    );
    assert!(
        short
            .ratchet_realtime_stop(Px(7_690_000_000_000), 1)
            .is_ok()
    );
    let first_close = long.ratchet_close_stop(Px(7_720_000_000_000), 0).unwrap();
    assert_eq!(
        first_close.close_stop,
        Some(StopLine {
            px: Px(7_720_000_000_000),
            version: 1
        })
    );
    assert!(long.ratchet_close_stop(Px(7_720_000_000_000), 1).is_err());
    assert!(
        first_close
            .ratchet_close_stop(Px(7_715_000_000_000), 1)
            .is_err()
    );
    let mut not_reduce_only = serde_json::to_value(long).unwrap();
    not_reduce_only["reduce_only"] = json!(false);
    assert!(serde_json::from_value::<ProtectionState>(not_reduce_only).is_err());
}

fn classification(kind: TextEventKind, tone: PolicyTone) -> EventClassificationV1Fields {
    EventClassificationV1Fields {
        evidence_quotes: vec!["withdrawals suspended".to_string()],
        reasoning: "exchange halted withdrawals".to_string(),
        event_kind: kind,
        direction: TextDirection::Negative,
        magnitude: 3,
        risk: TextRisk::Critical,
        horizon: TextHorizon::Intraday,
        affected: vec!["BTCUSDT".to_string()],
        confidence: Rate(90_000_000),
        policy_tone: tone,
    }
}

#[test]
fn classification_envelope_is_valid_or_a_clean_fallback() {
    let body = EventClassificationV1::try_from(classification(
        TextEventKind::ExchangeNotice,
        PolicyTone::NotStated,
    ))
    .unwrap();
    assert!(
        EventClassificationV1::try_from(classification(
            TextEventKind::ExchangeNotice,
            PolicyTone::Hawkish
        ))
        .is_err(),
        "policy tone only for MACRO_STATEMENT"
    );
    let mut too_many = classification(TextEventKind::Other, PolicyTone::NotStated);
    too_many.evidence_quotes = vec![String::new(); 4];
    assert!(EventClassificationV1::try_from(too_many).is_err());
    let envelope = |classification, status, fallback_reason| {
        ClassificationEnvelopeV1::try_from(ClassificationEnvelopeV1Fields {
            classification,
            validation_status: status,
            fallback_reason,
            model: "qwen".to_string(),
            prompt_version: "v1".to_string(),
            input_hash: Digest32([3; 32]),
            generated_at: H1_OPEN,
            available_at: H1_OPEN,
            expires_at: Ts(H1_OPEN.0 + HOUR),
        })
    };
    assert!(envelope(Some(body.clone()), ValidationStatus::Valid, None).is_ok());
    assert!(
        envelope(
            None,
            ValidationStatus::Fallback,
            Some(FallbackReason::Timeout)
        )
        .is_ok()
    );
    assert!(
        envelope(
            Some(body),
            ValidationStatus::Fallback,
            Some(FallbackReason::LowConfidence)
        )
        .is_err()
    );
    assert!(envelope(None, ValidationStatus::Valid, None).is_err());
    let mut unknown = json!({
        "classification": null, "validation_status": "FALLBACK", "fallback_reason": "NOT_CALLED",
        "model": "m", "prompt_version": "p", "input_hash": "03".repeat(32),
        "generated_at": 1, "available_at": 1, "expires_at": 2,
    });
    assert!(serde_json::from_value::<ClassificationEnvelopeV1>(unknown.clone()).is_ok());
    unknown["extra"] = json!(true);
    assert!(
        serde_json::from_value::<ClassificationEnvelopeV1>(unknown).is_err(),
        "fields outside the schema"
    );
}

/// `R_filled` sums the BUILD layers only and stays within `R0_plan`; PYRAMID layer risk is kept
/// apart (RISK-00 1 · MGMT-03 · I7, `crypto-campaign::reservation`).
#[test]
fn campaign_r_filled_counts_build_layers_only() -> Result<(), ContractError> {
    let usdt = |units: i128| Money(units * i128::from(E8) * i128::from(E8));
    let layer = |id: u64, kind: LayerKind, u: i64| {
        Layer::try_from(LayerFields {
            layer_id: LayerId(id),
            kind,
            qty: Qty(E8),
            avg_px: Px(100 * E8),
            u_px: Px(u * E8),
            filled_at: H1_OPEN,
        })
    };
    let layers = vec![
        layer(
            1,
            LayerKind::Build(crypto_domain::scenario::EntryStage::Scout),
            40,
        )?,
        layer(
            2,
            LayerKind::Build(crypto_domain::scenario::EntryStage::Confirmation),
            60,
        )?,
        layer(3, LayerKind::Pyramid(1), 30)?,
    ];
    let campaign = |r0_plan: Money, r_filled: Money| {
        Campaign::try_from(CampaignFields {
            campaign_id: CampaignId(5),
            symbol: Symbol::BTC,
            side: Side::Long,
            lifecycle: CampaignLifecycle::Open,
            entry_card_pin: CampaignPin {
                entry_recipe: None,
                package: None,
                card_id: CardId(1),
                card_revision: Revision(1),
                map_revision: Revision(1),
                recipe_versions: Vec::new(),
                policy_version: "v3".to_string(),
                config_hash: Digest32([1; 32]),
                release_bundle_id: Digest32([2; 32]),
            },
            current_management_scenario_revision: Revision(1),
            r0_plan,
            r_filled,
            build_state: BuildPhase::Pyramided(1),
            layers: layers.clone(),
            realized: Money(0),
            unrealized: Money(0),
            protection: protection(Side::Long)?,
            cost_budget: Money(0),
            cost_spent: Money(0),
            promotion_history: Vec::new(),
            htf_reversal_latch: false,
        })
    };
    // BUILD 40 + 60 = R0_plan 100; the PYRAMID layer's 30 is not part of R_filled.
    assert!(campaign(usdt(100), usdt(100)).is_ok());
    assert!(
        campaign(usdt(100), usdt(130)).is_err(),
        "PYRAMID risk summed in"
    );
    assert!(
        campaign(usdt(90), usdt(100)).is_err(),
        "BUILD risk above R0_plan"
    );
    Ok(())
}
