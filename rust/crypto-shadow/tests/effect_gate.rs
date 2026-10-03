//! Effect gate at runtime step ⑩ (PLAN I31; STRATEGY §8 RISK-06 · RISK-00 5; §9 EXEC-04 EXIT
//! 내부 순서 · D-27 · D-31; T19 T44 T99). Campaign 1 holds the approved SCOUT (qty 8) of the
//! fixtures; other campaigns carry inventory only.
#[allow(dead_code)] // shared fixtures; each test file uses a part
mod fixtures;

use std::collections::BTreeMap;

use crypto_campaign::approval::{EffectRefusal, SpentIntents};
use crypto_campaign::reservation::CampaignBudget;
use crypto_domain::authority::KillMode;
use crypto_domain::ids::{CampaignId, Digest32};
use crypto_domain::shadow::StopLine;
use crypto_domain::symbol::{Side, Symbol};
use crypto_shadow::effect_gate::{
    AdmittedEffect, CampaignExposure, EffectContext, EffectOutcome, EffectRequest, GateRefusal,
    NoOpReason, effect_gate,
};
use fixtures::*;

fn exposure(side: Side, units: i64) -> CampaignExposure {
    CampaignExposure {
        symbol: Symbol::BTC,
        side,
        inventory: qty(units),
        realtime_stop: StopLine {
            px: px(9_800),
            version: 4,
        },
    }
}

fn budgets() -> Fallible<BTreeMap<CampaignId, CampaignBudget>> {
    Ok(BTreeMap::from([(CAMPAIGN, reserved_budget()?)]))
}

fn scout_policy() -> crypto_domain::trigger::LimitPolicy {
    limit_policy(Side::Long, px(10_030), px(10_030), at(10))
}

#[test]
fn pending_partial_and_full_reductions_keep_protection_on_the_actual_inventory() -> TestResult {
    let clear = authority(2, KillMode::Clear)?;
    let budgets = budgets()?;
    let campaign_id = CampaignId(3);
    let actual = exposure(Side::Long, 8);
    let exposures = BTreeMap::from([(campaign_id, actual)]);
    let ctx = EffectContext {
        authority: &clear,
        budgets: &budgets,
        exposures: &exposures,
        now: at(1),
    };
    for requested in [3, 8, 12] {
        let result = outcomes(effect_gate(
            vec![
                EffectRequest::Reduce {
                    order: reduce_intent(campaign_id, Side::Long, requested, at(1))?,
                },
                EffectRequest::ProtectionRearm {
                    campaign_id,
                    stop: actual.realtime_stop,
                    qty: qty(12),
                },
            ],
            &ctx,
            &mut SpentIntents::new(),
        ));
        let EffectOutcome::Admitted(AdmittedEffect::Reduce { qty: reduced, .. }) = result[0].1
        else {
            return Err("reduction must be admitted".into());
        };
        assert_eq!(reduced, qty(requested.min(8)));
        assert_eq!(
            result[1].1,
            EffectOutcome::Admitted(AdmittedEffect::ProtectionRearm {
                campaign_id,
                stop: actual.realtime_stop,
                qty: actual.inventory,
            })
        );
    }
    Ok(())
}

/// (request index, outcome) in application order.
fn outcomes(
    verdicts: Vec<crypto_shadow::effect_gate::EffectVerdict>,
) -> Vec<(usize, EffectOutcome)> {
    verdicts
        .into_iter()
        .map(|verdict| (verdict.request_index, verdict.outcome))
        .collect()
}

#[test]
fn t19_duplicate_certificates_and_a_retried_reduce_produce_one_effect_each() -> TestResult {
    let (order, first) = approved_scout(2, at(0), at(10), scout_policy())?;
    let (again, second) = approved_scout(2, at(0), at(10), scout_policy())?;
    let exit = reduce_intent(CampaignId(2), Side::Long, 5, at(0))?;
    let clear = authority(2, KillMode::Clear)?;
    let budgets = budgets()?;
    let exposures = BTreeMap::from([(CampaignId(2), exposure(Side::Long, 5))]);
    let ctx = EffectContext {
        authority: &clear,
        budgets: &budgets,
        exposures: &exposures,
        now: at(1),
    };
    let requests = vec![
        EffectRequest::Increase {
            order,
            approval: first,
        },
        EffectRequest::Increase {
            order: again,
            approval: second,
        },
        EffectRequest::Reduce {
            order: exit.clone(),
        },
        EffectRequest::Reduce { order: exit },
    ];
    let result = outcomes(effect_gate(requests, &ctx, &mut SpentIntents::new()));
    let order_of: Vec<usize> = result.iter().map(|(index, _)| *index).collect();
    assert_eq!(
        order_of,
        vec![2, 3, 0, 1],
        "reduces before increases (EXEC-04)"
    );
    assert!(matches!(
        result[0].1,
        EffectOutcome::Admitted(AdmittedEffect::Reduce { .. })
    ));
    assert_eq!(
        result[1].1,
        EffectOutcome::NoOp(NoOpReason::AlreadyEffected)
    );
    let EffectOutcome::Admitted(AdmittedEffect::Increase {
        admitted,
        kill_epoch,
        ..
    }) = &result[2].1
    else {
        return Err(format!("first certificate must admit: {:?}", result[2]).into());
    };
    assert_eq!((admitted.intent_hash(), *kill_epoch), (INTENT, 2));
    assert_eq!(
        result[3].1,
        EffectOutcome::Refused(GateRefusal::Effect(EffectRefusal::IntentSpent))
    );
    Ok(())
}

#[test]
fn kill_refuses_the_new_risk_but_admits_cancels_exits_and_protection() -> TestResult {
    let (order, approval) = approved_scout(2, at(0), at(10), scout_policy())?;
    let flatten = authority(3, KillMode::Flatten)?;
    let budgets = budgets()?;
    let exposures = BTreeMap::from([
        (CampaignId(2), exposure(Side::Long, 3)),
        (CampaignId(3), exposure(Side::Long, 4)),
    ]);
    let ctx = EffectContext {
        authority: &flatten,
        budgets: &budgets,
        exposures: &exposures,
        now: at(1),
    };
    let stop = StopLine {
        px: px(9_800),
        version: 4,
    };
    let requests = vec![
        EffectRequest::Increase { order, approval },
        EffectRequest::ProtectionRearm {
            campaign_id: CampaignId(3),
            stop,
            qty: qty(8),
        },
        EffectRequest::Reduce {
            order: reduce_intent(CampaignId(2), Side::Long, 5, at(1))?,
        },
        EffectRequest::CancelIncrease {
            campaign_id: CAMPAIGN,
            intent_hash: Digest32([1; 32]),
        },
    ];
    let result = outcomes(effect_gate(requests, &ctx, &mut SpentIntents::new()));
    assert_eq!(
        result[0],
        (
            3,
            EffectOutcome::Admitted(AdmittedEffect::CancelIncrease {
                campaign_id: CAMPAIGN,
                intent_hash: Digest32([1; 32]),
            })
        )
    );
    let EffectOutcome::Admitted(AdmittedEffect::Reduce { qty: reduced, .. }) = &result[1].1 else {
        return Err(format!("exit must pass kill: {:?}", result[1]).into());
    };
    assert_eq!(
        *reduced,
        qty(3),
        "clamped to the inventory (reduce-only never flips)"
    );
    assert_eq!(
        result[2],
        (
            1,
            EffectOutcome::Admitted(AdmittedEffect::ProtectionRearm {
                campaign_id: CampaignId(3),
                stop,
                qty: qty(4),
            })
        )
    );
    assert_eq!(
        result[3],
        (
            0,
            EffectOutcome::Refused(GateRefusal::Effect(EffectRefusal::StaleKillEpoch {
                approved: 2,
                current: 3,
            }))
        )
    );
    Ok(())
}

#[test]
fn an_increase_is_refused_when_its_campaign_exits_the_symbol_is_opposite_or_it_would_take()
-> TestResult {
    let clear = authority(2, KillMode::Clear)?;
    let budgets = budgets()?;
    let run = |exposures: BTreeMap<CampaignId, CampaignExposure>, requests: Vec<EffectRequest>| {
        let ctx = EffectContext {
            authority: &clear,
            budgets: &budgets,
            exposures: &exposures,
            now: at(1),
        };
        outcomes(effect_gate(requests, &ctx, &mut SpentIntents::new()))
    };
    // T99: thesis EXIT and an unfilled stage in one step → the exit is the one decision.
    let (order, approval) = approved_scout(2, at(0), at(10), scout_policy())?;
    let exiting = run(
        BTreeMap::from([(CAMPAIGN, exposure(Side::Long, 2))]),
        vec![
            EffectRequest::Increase { order, approval },
            EffectRequest::Reduce {
                order: reduce_intent(CAMPAIGN, Side::Long, 2, at(1))?,
            },
        ],
    );
    assert!(matches!(
        exiting[0].1,
        EffectOutcome::Admitted(AdmittedEffect::Reduce { .. })
    ));
    assert_eq!(
        exiting[1].1,
        EffectOutcome::Refused(GateRefusal::ExitInSameStep)
    );

    // D-27 one-way: another campaign holds the symbol short.
    let (order, approval) = approved_scout(2, at(0), at(10), scout_policy())?;
    let opposite = run(
        BTreeMap::from([(CampaignId(4), exposure(Side::Short, 2))]),
        vec![EffectRequest::Increase { order, approval }],
    );
    assert_eq!(
        opposite[0].1,
        EffectOutcome::Refused(GateRefusal::OppositeInventory)
    );

    // D-31: a non-post-only increase is a taker entry.
    let taker = crypto_domain::trigger::LimitPolicy {
        post_only: false,
        ..scout_policy()
    };
    let (order, approval) = approved_scout(2, at(0), at(10), taker)?;
    let refused = run(
        BTreeMap::new(),
        vec![EffectRequest::Increase { order, approval }],
    );
    assert_eq!(
        refused[0].1,
        EffectOutcome::Refused(GateRefusal::NotPostOnly)
    );
    Ok(())
}

#[test]
fn a_rearm_never_loosens_the_line_and_a_stale_version_is_refused_even_under_kill() -> TestResult {
    let flatten = authority(3, KillMode::Flatten)?;
    let budgets = BTreeMap::new();
    let exposures = BTreeMap::from([(CampaignId(3), exposure(Side::Long, 4))]);
    let ctx = EffectContext {
        authority: &flatten,
        budgets: &budgets,
        exposures: &exposures,
        now: at(1),
    };
    let current = StopLine {
        px: px(9_800),
        version: 4,
    };
    let rearm = |cents: i64, version: u64| EffectRequest::ProtectionRearm {
        campaign_id: CampaignId(3),
        stop: StopLine {
            px: px(cents),
            version,
        },
        qty: qty(4),
    };
    let result = outcomes(effect_gate(
        vec![
            rearm(9_790, 5),
            rearm(9_810, 4),
            rearm(9_810, 6),
            rearm(9_810, 5),
        ],
        &ctx,
        &mut SpentIntents::new(),
    ));
    let proposed = |cents: i64, version: u64| StopLine {
        px: px(cents),
        version,
    };
    assert_eq!(
        result[0].1,
        EffectOutcome::Refused(GateRefusal::StopRetreat {
            current,
            proposed: proposed(9_790, 5)
        })
    );
    assert_eq!(
        result[1].1,
        EffectOutcome::Refused(GateRefusal::StaleStop {
            current,
            proposed: proposed(9_810, 4)
        })
    );
    assert_eq!(
        result[2].1,
        EffectOutcome::Refused(GateRefusal::StaleStop {
            current,
            proposed: proposed(9_810, 6)
        })
    );
    assert_eq!(
        result[3].1,
        EffectOutcome::Admitted(AdmittedEffect::ProtectionRearm {
            campaign_id: CampaignId(3),
            stop: proposed(9_810, 5),
            qty: qty(4),
        })
    );
    Ok(())
}
