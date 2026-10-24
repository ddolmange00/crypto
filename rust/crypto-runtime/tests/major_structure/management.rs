//! Actual package owner filters feed the common manager; optional adds cannot veto reductions.
use super::{Fallible, bundle, pin};
use crypto_campaign::checkpoint::CheckpointDecision;
use crypto_campaign::checkpoint::fingerprint::FingerprintGrade;
use crypto_campaign::manage::{
    AccountingStatus, AdvanceFacts, ContinuationFacts, DegradeFacts, GateFacts, IncreaseBlock,
    IncreaseKind, ManageDecision, ManageInput, MarginFacts, MgmtPolicy, OrderStyle, PositionFacts,
    ProtectionFacts, PyramidPath, StfBar, TargetFacts, ThesisFacts, manage_decide, orient_t_event,
};
use crypto_campaign::ratchet::close_stop::CloseStopVerdict;
use crypto_domain::authority::KillMode;
use crypto_domain::bar::{BarRef, BarRefFields};
use crypto_domain::campaign::{BuildPhase, ExitReason, ManageAction as A, ManageRule, TEvent};
use crypto_domain::ids::CampaignId;
use crypto_domain::num::{E8, Px, Qty, Ts};
use crypto_domain::scenario::ZoneBand;
use crypto_domain::shadow::ProtectionStatus;
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::Alignment;
use crypto_scenario::bundle::CompiledBundle;
use crypto_scenario::bundle::facts::{FactSnapshot, Observation};
use crypto_scenario::bundle::management::{
    ManagementPermissions, ManagementProgramEvaluation, evaluate_management_programs,
};
use crypto_scenario::bundle::management_conditions::{ManagementConditionFrame, PullbackProof};
use crypto_scenario::bundle::program::{FactIssue, Truth};
use crypto_scenario::cards::ScenarioPolicy;

const HOUR: i64 = 3_600_000_000;
const PACKAGES: [(&str, &str); 2] = [
    ("MAJOR_REJECTION", "MJR_REJECTION"),
    ("MAJOR_ACCEPTANCE", "B"),
];

fn bar(hour: i64) -> Fallible<BarRef> {
    Ok(BarRef::try_from(BarRefFields {
        symbol: Symbol::BTC,
        tf: Tf::H1,
        open_time: Ts((hour - 1) * HOUR),
        close_time: Ts(hour * HOUR),
    })?)
}

fn frame(side: Side) -> Fallible<ManagementConditionFrame> {
    let (internal, close) = match side {
        Side::Long => (110, 112),
        Side::Short => (90, 88),
    };
    Ok(ManagementConditionFrame {
        symbol: Symbol::BTC,
        side,
        stf: Tf::H1,
        opened_at: Ts(0),
        decision_at: Ts(4 * HOUR),
        bar: Some(bar(4)?),
        pullback: Some(PullbackProof {
            internal: bar(1)?,
            pullback: bar(2)?,
            internal_px: Px(internal * E8),
            close: Px(close * E8),
        }),
    })
}

fn evaluate(
    body: &CompiledBundle,
    owner: &str,
    frame: &ManagementConditionFrame,
) -> Fallible<ManagementProgramEvaluation> {
    let facts = FactSnapshot {
        alignment: Some(Observation {
            value: Alignment::With,
            available_at: Ts(3 * HOUR),
            valid_until: Some(Ts(6 * HOUR)),
        }),
        ..FactSnapshot::default()
    };
    Ok(evaluate_management_programs(
        body.ir(),
        &pin(owner),
        frame.decision_at,
        |fact| facts.read(fact, frame.decision_at),
        |condition| frame.read(&condition.condition),
    )?)
}

fn input(side: Side, permissions: ManagementPermissions) -> ManageInput {
    ManageInput {
        permissions,
        campaign_id: CampaignId(11),
        side,
        decided_at: Ts(4 * HOUR),
        position: PositionFacts {
            build: BuildPhase::Built,
            inventory: Qty(E8),
            avg_px: Px(100 * E8),
            tick: Px(E8 / 100),
            step: Qty(E8 / 1_000),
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
            pinned_eps: Px(E8 / 10),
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
            runner_fraction: ScenarioPolicy::v3_initial().runner_fraction,
            r_unit_px: None,
            zone: match side {
                Side::Long => ZoneBand {
                    lo: Px(110 * E8),
                    hi: Px(111 * E8),
                },
                Side::Short => ZoneBand {
                    lo: Px(89 * E8),
                    hi: Px(90 * E8),
                },
            },
            eps: Px(E8 / 10),
            a_pin_f64: 2.0,
            also_accepted: Vec::new(),
            stf_bar: None,
            best_opposite: None,
            tactical_filled_qty: Qty(0),
            round_trip_cost_px: Px(3 * E8 / 10),
            pyramid_retest: None,
            synthetic_approach: false,
        },
        checkpoint: CheckpointDecision::NotFired,
        advance: AdvanceFacts::default(),
    }
}

fn decide(input: &ManageInput) -> Fallible<ManageDecision> {
    Ok(manage_decide(input, &MgmtPolicy::v3_initial())?)
}

fn target_accept(input: &mut ManageInput) {
    let close = match input.side {
        Side::Long => Px(112 * E8),
        Side::Short => Px(88 * E8),
    };
    input.target.stf_bar = Some(StfBar {
        high: close,
        low: close,
        close,
    });
    input.target.event = orient_t_event(
        input.side,
        TEvent::Accept,
        input.target.stf_bar,
        input.target.zone,
    );
}

#[test]
fn target_accept_uses_only_acceptance_retest_permission_and_common_gates() -> Fallible<()> {
    for (id, owner) in PACKAGES {
        let body = bundle(id)?;
        for side in [Side::Long, Side::Short] {
            let evaluated = evaluate(&body, owner, &frame(side)?)?;
            let acceptance = id == "MAJOR_ACCEPTANCE";
            assert_eq!(evaluated.permissions.pyramid_accept, acceptance);
            let mut base = input(side, evaluated.permissions);
            target_accept(&mut base);
            assert_eq!(base.target.event, TEvent::Accept);
            base.advance.pyramid_accept_eligible = true;
            base.position.tactical_resting_qty = Qty(4 * E8 / 10);
            let accepted = decide(&base)?;
            assert_eq!(
                accepted.increase,
                acceptance.then_some(IncreaseKind::Pyramid(PyramidPath::AcceptRetest)),
                "{id} {side:?}",
            );
            assert_eq!(accepted.bundle.actions.contains(&A::Pyramid), acceptance);
            assert!(accepted.bundle.actions.contains(&A::AdjustProtection));
            assert!(accepted.bundle.actions.contains(&A::Cancel));
            assert!(!accepted.bundle.actions.contains(&A::Exit));
            assert!(!accepted.bundle.actions.contains(&A::Reduce));
            for gate in 0..4 {
                let mut blocked = base.clone();
                match gate {
                    0 => blocked.advance.pyramid_accept_eligible = false,
                    1 => blocked.kill = KillMode::Entries,
                    2 => blocked.gates.data_gap = true,
                    _ => blocked.target.alignment = Alignment::Neutral,
                }
                let decision = decide(&blocked)?;
                assert!(decision.increase.is_none(), "{id} {side:?} gate {gate}");
                assert!(decision.bundle.actions.contains(&A::AdjustProtection));
                if gate == 1 {
                    assert!(
                        decision
                            .increase_blocks
                            .contains(&IncreaseBlock::KillEntries)
                    );
                }
                if gate == 2 {
                    assert!(decision.increase_blocks.contains(&IncreaseBlock::DataGap));
                }
            }
        }
    }
    Ok(())
}

#[test]
fn rejection_pullback_add_requires_fresh_directional_proof() -> Fallible<()> {
    let rejection = bundle("MAJOR_REJECTION")?;
    let acceptance = bundle("MAJOR_ACCEPTANCE")?;
    for side in [Side::Long, Side::Short] {
        let fresh = frame(side)?;
        let evaluated = evaluate(&rejection, "MJR_REJECTION", &fresh)?;
        assert_eq!(evaluated.pyramid.truth, Truth::True);
        assert!(evaluated.permissions.pyramid_pullback);
        let mut base = input(side, evaluated.permissions);
        base.thesis.continuation.pullback_resume = true;
        base.advance.pyramid_accept_eligible = true;
        base.advance.pyramid_pullback_eligible = true;
        assert_eq!(
            decide(&base)?.increase,
            Some(IncreaseKind::Pyramid(PyramidPath::PullbackResume)),
        );
        base.permissions = evaluate(&acceptance, "B", &fresh)?.permissions;
        assert!(!base.permissions.pyramid_pullback);
        assert!(decide(&base)?.increase.is_none());

        // Leave common continuation/eligibility asserted: an invalid owner proof still vetoes add.
        for case in 0..4 {
            let mut invalid = fresh.clone();
            let expected_issue = match case {
                0 => {
                    invalid.pullback = None;
                    Some(FactIssue::Missing)
                }
                1 => {
                    invalid
                        .pullback
                        .as_mut()
                        .ok_or("pullback fixture")?
                        .pullback = bar(5)?;
                    Some(FactIssue::Future)
                }
                2 => {
                    invalid.decision_at = Ts(5 * HOUR);
                    Some(FactIssue::Expired)
                }
                _ => {
                    let proof = invalid.pullback.as_mut().ok_or("pullback fixture")?;
                    proof.close = match side {
                        Side::Long => Px(109 * E8),
                        Side::Short => Px(91 * E8),
                    };
                    None
                }
            };
            let evaluated = evaluate(&rejection, "MJR_REJECTION", &invalid)?;
            assert_eq!(
                evaluated.pyramid.truth,
                if expected_issue.is_some() {
                    Truth::Unknown
                } else {
                    Truth::False
                },
            );
            assert!(!evaluated.permissions.pyramid_pullback);
            if let Some(issue) = expected_issue {
                assert!(
                    evaluated
                        .pyramid
                        .atoms
                        .iter()
                        .any(|atom| atom.reading.issue == Some(issue))
                );
            }
            base.permissions = evaluated.permissions;
            base.decided_at = invalid.decision_at;
            assert!(
                decide(&base)?.increase.is_none(),
                "{side:?} proof case {case}"
            );
        }
        base.permissions = evaluate(&rejection, "MJR_REJECTION", &fresh)?.permissions;
        base.decided_at = fresh.decision_at;
        for gate in 0..3 {
            let mut blocked = base.clone();
            match gate {
                0 => blocked.advance.pyramid_pullback_eligible = false,
                1 => blocked.kill = KillMode::Entries,
                _ => blocked.gates.data_gap = true,
            }
            assert!(decide(&blocked)?.increase.is_none());
        }
    }
    Ok(())
}

#[test]
fn owner_filters_cannot_disable_common_target_tp_runner_or_emergency() -> Fallible<()> {
    for (id, owner) in PACKAGES {
        let body = bundle(id)?;
        for side in [Side::Long, Side::Short] {
            let evaluated = evaluate(&body, owner, &frame(side)?)?;
            assert_eq!(evaluated.take_profit.owner.recipe_id.0, owner);
            for permissions in [evaluated.permissions, ManagementPermissions::DENIED] {
                let mut base = input(side, permissions);
                base.kill = KillMode::Entries;
                base.target.event = TEvent::Approach;
                let tp = decide(&base)?;
                assert_eq!(tp.bundle.reduce_qty, Some(Qty(4 * E8 / 10)));
                assert!(matches!(
                    tp.order.map(|order| order.style),
                    Some(OrderStyle::PostOnly { .. })
                ));
                assert!(tp.increase.is_none());

                base.target.event = TEvent::Touch;
                base.target.tactical_filled_qty = Qty(4 * E8 / 10);
                base.position.inventory = Qty(6 * E8 / 10);
                let touch = decide(&base)?;
                assert_eq!(touch.bundle.reduce_qty, Some(Qty(4 * E8 / 10)));
                assert_eq!(
                    touch.order.map(|order| order.style),
                    Some(OrderStyle::FillRecord)
                );
                assert!(!touch.bundle.actions.contains(&A::Exit));

                base.position.inventory = Qty(E8);
                base.position.tactical_resting_qty = Qty(4 * E8 / 10);
                base.target.tactical_filled_qty = Qty(0);
                base.target.event = TEvent::Reject;
                let rejected = decide(&base)?;
                assert_eq!(
                    rejected.bundle.exit.map(|cause| cause.reason),
                    Some(ExitReason::T1RejectRunner)
                );
                assert_eq!(rejected.bundle.reduce_qty, Some(Qty(6 * E8 / 10)));
                base.thesis.continuation.latest_trail_swing = Some(match side {
                    Side::Long => Px(101 * E8),
                    Side::Short => Px(99 * E8),
                });
                let keep = decide(&base)?;
                assert!(keep.bundle.actions.contains(&A::AdjustProtection));
                assert_eq!(
                    keep.close_stop_candidate,
                    Some(match side {
                        Side::Long => Px(100 * E8 + 9 * E8 / 10),
                        Side::Short => Px(99 * E8 + E8 / 10),
                    })
                );
                assert!(keep.order.is_none() && keep.increase.is_none());

                base.position.resting_increase = true;
                base.protection.realtime_stop_filled = true;
                let emergency = decide(&base)?;
                assert_eq!(emergency.bundle.rule, ManageRule::R2);
                assert!(emergency.bundle.actions.contains(&A::Exit));
                assert_eq!(emergency.ordered_actions().first(), Some(&A::Cancel));
                assert_eq!(emergency.order.map(|order| order.qty), Some(Qty(E8)));
                assert!(emergency.increase.is_none());
            }
        }
    }
    Ok(())
}
