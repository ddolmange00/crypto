//! HOLD_CHECKPOINT, funding accumulation, kill duty and the fingerprint grade (PLAN I30 C70-05;
//! STRATEGY §6 MGMT-07 · MGMT-01 kill 표 · 특수 사건; §4 STATE-05; §8 RISK-00 5; §12 PARAM-00; T86
//! T87 T88c T89). T85 (window × PYRAMID) is in `pyramid.rs`, next to the budget fixtures. Prices in
//! cents, amounts in USDT.
use std::collections::{BTreeMap, BTreeSet};

use crypto_campaign::checkpoint::fingerprint::{
    FingerprintField, FingerprintGrade, evaluate_fingerprint_grade,
};
use crypto_campaign::checkpoint::gate::{
    IncreaseGateInputs, KillDuty, evaluate_increase_blocks, evaluate_kill_duty, is_action_allowed,
};
use crypto_campaign::checkpoint::{
    CheckpointDecision, CheckpointFacts, CheckpointFire, CheckpointMarket, CheckpointPolicy,
    CheckpointState, compute_funding_charge, evaluate_checkpoint,
};
use crypto_campaign::manage::IncreaseBlock;
use crypto_domain::authority::KillMode;
use crypto_domain::campaign::{CheckpointOutcome, ExitReason, ManageAction, ManageRule};
use crypto_domain::envelope::Provenance;
use crypto_domain::fingerprint::SemanticFingerprint;
use crypto_domain::ids::Digest32;
use crypto_domain::instrument::{InstrumentSpec, InstrumentSpecFields};
use crypto_domain::num::{Dur, E8, Money, Px, Qty, Rate, Ts};
use crypto_domain::symbol::{Side, Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_domain::trend::Alignment;
use crypto_scenario::tags::MacroWindow;

const T0: Ts = Ts(1_790_380_800_000_000);

/// The v59 horizon arm: these tests pin the time-fired checkpoint; D-52 (engine v60) turns it off.
const V59_TIME_HORIZON: CheckpointPolicy = CheckpointPolicy {
    time_horizon: true,
    ..CheckpointPolicy::INITIAL
};

fn c(cents: i64) -> Px {
    Px(cents * 1_000_000)
}

fn usdt(amount: i128) -> Money {
    Money(amount * i128::from(E8) * i128::from(E8))
}

fn spec() -> Result<InstrumentSpec, String> {
    InstrumentSpec::try_from(InstrumentSpecFields {
        venue: Venue::BinanceUm,
        symbol: Symbol::SOL,
        effective_from: Ts(0),
        tick: c(1),
        step: Qty(100_000),
        min_qty: Qty(100_000),
        min_notional: usdt(5),
        mmr: Rate(1_000_000),
        mmr_cum: Money(0),
        mmr_table_version: "mmr_table.v1".to_string(),
        provenance: Provenance::CModelled,
    })
    .map_err(|e| e.to_string())
}

/// 1H campaign, 72 bars without event, costs 10 of a κ budget of 25 USDT.
fn quiet_facts(bars: u32) -> CheckpointFacts {
    CheckpointFacts {
        stf: Tf::H1,
        bars_elapsed: bars,
        cost_spent: usdt(10),
        cost_budget: usdt(25),
        break_void: false,
        event_critical: false,
        target_reached: false,
        bars_since_continuation_proof: None,
    }
}

/// Long 10 units, T_near 112.00, E_rt 99.75, slip 0.05, WITH (room 0.8, runner 0.6), in profit.
/// `mark` 103.00 → room_now ≈ 2.0; `mark` 110.00 → room_now ≈ 0.19.
fn market(mark: Px, spec: &InstrumentSpec) -> CheckpointMarket<'_> {
    CheckpointMarket {
        side: Side::Long,
        mark,
        t_near: c(11200),
        e_rt: c(9975),
        slip: c(5),
        taker: Rate(50_000),
        fund_rate: Rate(10_000),
        room_min_r: Rate(80_000_000),
        runner_fraction: Rate(60_000_000),
        alignment: Alignment::With,
        htf_reversal_latch: false,
        r_e_pnl: usdt(20),
        inventory: Qty(10 * E8),
        spec,
    }
}

fn open_state() -> Result<CheckpointState, String> {
    CheckpointState::open(&V59_TIME_HORIZON, Tf::H1).map_err(|e| e.to_string())
}

/// D-52 (정민님 2026-10-13 "시간손절은 빼자"): under the v60 default, elapsed bars alone never
/// fire the checkpoint — not at the horizon, not far beyond it — while the cost budget still does.
#[test]
fn d52_default_policy_has_no_time_fired_checkpoint() {
    let spec = spec().unwrap();
    let policy = CheckpointPolicy::INITIAL;
    assert!(!policy.time_horizon);
    let state = CheckpointState::open(&policy, Tf::H1).unwrap();
    let roomy = market(c(10300), &spec);
    for bars in [72, 144, 10_000] {
        assert_eq!(
            evaluate_checkpoint(&state, &policy, &quiet_facts(bars), &roomy).unwrap(),
            CheckpointDecision::NotFired,
            "{bars} quiet bars"
        );
    }
}

/// T87 (room path): at 72 quiet bars the decision is "enter now?": enough room → HOLD (+36 bars),
/// twice at most; without room → REDUCE to the runner once, then EXIT. A recent CONTINUATION_PROOF
/// (within 36 bars) or a reached T keeps it silent. Same input → same decision.
#[test]
fn t87_quiet_horizon_is_decided_by_room_now_hold_twice_then_reduce_then_exit() {
    let (policy, spec) = (V59_TIME_HORIZON, spec().unwrap());
    let state = open_state().unwrap();
    assert_eq!(state.due_bars, 72);
    let roomy = market(c(10300), &spec);
    let hold = |state: &CheckpointState, bars| match evaluate_checkpoint(
        state,
        &policy,
        &quiet_facts(bars),
        &roomy,
    )
    .unwrap()
    {
        CheckpointDecision::Hold { next, fired, .. } => {
            assert_eq!(fired, BTreeSet::from([CheckpointFire::Horizon]));
            next
        }
        other => panic!("expected Hold, got {other:?}"),
    };
    assert_eq!(
        evaluate_checkpoint(&state, &policy, &quiet_facts(71), &roomy).unwrap(),
        CheckpointDecision::NotFired
    );
    let first = hold(&state, 72);
    assert_eq!((first.extensions, first.due_bars), (1, 108));
    let second = hold(&first, 108);
    assert_eq!((second.extensions, second.due_bars), (2, 144));

    let decision = evaluate_checkpoint(&second, &policy, &quiet_facts(144), &roomy).unwrap();
    let CheckpointDecision::Reduce {
        reduce_qty,
        keep_qty,
        next,
        ..
    } = decision.clone()
    else {
        panic!("third fire cannot HOLD: {decision:?}");
    };
    assert_eq!((reduce_qty, keep_qty), (Qty(4 * E8), Qty(6 * E8)));
    assert_eq!(
        decision.exit_reason(),
        Some(ExitReason::Checkpoint(CheckpointOutcome::Reduce))
    );
    assert_eq!(
        evaluate_checkpoint(&second, &policy, &quiet_facts(144), &roomy).unwrap(),
        decision
    );
    let last = evaluate_checkpoint(&next, &policy, &quiet_facts(180), &roomy).unwrap();
    assert_eq!(
        last.exit_reason(),
        Some(ExitReason::Checkpoint(CheckpointOutcome::Exit))
    );

    let tight = market(c(11000), &spec);
    assert!(matches!(
        evaluate_checkpoint(&state, &policy, &quiet_facts(72), &tight).unwrap(),
        CheckpointDecision::Reduce { .. }
    ));
    let proof = CheckpointFacts {
        bars_since_continuation_proof: Some(35),
        ..quiet_facts(72)
    };
    assert_eq!(
        evaluate_checkpoint(&state, &policy, &proof, &tight).unwrap(),
        CheckpointDecision::NotFired
    );
    let stale_proof = CheckpointFacts {
        bars_since_continuation_proof: Some(36),
        ..quiet_facts(72)
    };
    assert_ne!(
        evaluate_checkpoint(&state, &policy, &stale_proof, &tight).unwrap(),
        CheckpointDecision::NotFired
    );
    let reached = CheckpointFacts {
        target_reached: true,
        ..quiet_facts(72)
    };
    assert_eq!(
        evaluate_checkpoint(&state, &policy, &reached, &tight).unwrap(),
        CheckpointDecision::NotFired
    );
}

/// T87 (cost path): accumulated fees + funding ≥ κ·R0_plan fires before the horizon and forbids
/// HOLD even with room: REDUCE once, then EXIT at the next fire. Runner 0 (AGAINST / R7) or a
/// losing campaign exits at once.
#[test]
fn t87_cost_budget_fire_cannot_hold_reduces_once_then_exits() {
    let (policy, spec) = (V59_TIME_HORIZON, spec().unwrap());
    let roomy = market(c(10300), &spec);
    let spent = CheckpointFacts {
        cost_spent: usdt(25),
        ..quiet_facts(20)
    };
    let decision = evaluate_checkpoint(&open_state().unwrap(), &policy, &spent, &roomy).unwrap();
    let CheckpointDecision::Reduce { fired, next, .. } = decision else {
        panic!("expected Reduce, got {decision:?}");
    };
    assert_eq!(fired, BTreeSet::from([CheckpointFire::CostBudget]));
    let again = CheckpointFacts {
        bars_elapsed: 21,
        ..spent
    };
    assert!(matches!(
        evaluate_checkpoint(&next, &policy, &again, &roomy).unwrap(),
        CheckpointDecision::Exit { .. }
    ));

    let against = CheckpointMarket {
        runner_fraction: Rate(0),
        ..roomy
    };
    assert!(matches!(
        evaluate_checkpoint(&open_state().unwrap(), &policy, &spent, &against).unwrap(),
        CheckpointDecision::Exit { .. }
    ));
    let losing = CheckpointMarket {
        r_e_pnl: usdt(-3),
        ..roomy
    };
    assert!(matches!(
        evaluate_checkpoint(&open_state().unwrap(), &policy, &spent, &losing).unwrap(),
        CheckpointDecision::Exit { .. }
    ));
}

/// T86: a funding settlement is cost only — the charge is recorded (missing rate → the paid
/// fallback, scaled to the settlement interval; received funding not credited), no window opens,
/// risk increase stays allowed and the checkpoint below κ does not change the size.
#[test]
fn t86_funding_settlement_close_is_cost_only_and_keeps_size() {
    let eight = Dur(8 * Dur::HOUR.0);
    let notional = usdt(1_000);
    let paid = compute_funding_charge(
        Side::Long,
        notional,
        Some(Rate(10_000)),
        eight,
        Rate(10_000),
        eight,
    )
    .unwrap();
    assert_eq!((paid.paid, paid.estimated), (Money(usdt(1).0 / 10), false));
    let received = compute_funding_charge(
        Side::Short,
        notional,
        Some(Rate(10_000)),
        eight,
        Rate(10_000),
        eight,
    )
    .unwrap();
    assert_eq!(received.paid, Money(0));
    let missing =
        compute_funding_charge(Side::Short, notional, None, Dur::HOUR, Rate(10_000), eight)
            .unwrap();
    assert_eq!(
        (missing.paid, missing.estimated),
        (Money(usdt(1).0 / 80), true)
    );

    let settlement = Ts(T0.0 + 8 * Dur::HOUR.0);
    let cpi = [MacroWindow {
        start: Ts(T0.0 + 12 * Dur::HOUR.0),
        end: Ts(T0.0 + 13 * Dur::HOUR.0),
    }];
    let gate = IncreaseGateInputs {
        macro_windows: &cpi,
        at: settlement,
        authority: KillMode::Clear,
        fingerprint: &FingerprintGrade::Identical,
    };
    assert!(evaluate_increase_blocks(&gate).is_empty());
    let spec = spec().unwrap();
    let facts = CheckpointFacts {
        cost_spent: usdt(10).checked_add(paid.paid).unwrap(),
        ..quiet_facts(8)
    };
    assert_eq!(
        evaluate_checkpoint(
            &open_state().unwrap(),
            &V59_TIME_HORIZON,
            &facts,
            &market(c(10300), &spec)
        )
        .unwrap(),
        CheckpointDecision::NotFired
    );
}

/// T88c: KILL_FLATTEN obliges R1 (cancel all → reduce-only EXIT `KILL_FLATTEN`) and never clears
/// itself; KILL_ENTRIES keeps holdings (R10: increase orders cancelled, ratchet / reduce normal).
#[test]
fn t88c_kill_flatten_exits_everything_kill_entries_keeps_holdings() {
    let flatten = evaluate_kill_duty(KillMode::Flatten);
    assert_eq!(flatten, KillDuty::Flatten);
    assert_eq!(
        (flatten.manage_rule(), flatten.exit_reason()),
        (Some(ManageRule::R1), Some(ExitReason::KillFlatten))
    );
    let entries = evaluate_kill_duty(KillMode::Entries);
    assert_eq!(
        (entries.manage_rule(), entries.exit_reason()),
        (Some(ManageRule::R10), None)
    );
    assert_eq!(evaluate_kill_duty(KillMode::Clear), KillDuty::None);

    for (mode, block) in [
        (KillMode::Entries, IncreaseBlock::KillEntries),
        (KillMode::Flatten, IncreaseBlock::KillFlatten),
    ] {
        let gate = IncreaseGateInputs {
            macro_windows: &[],
            at: T0,
            authority: mode,
            fingerprint: &FingerprintGrade::Identical,
        };
        assert_eq!(evaluate_increase_blocks(&gate), BTreeSet::from([block]));
        for action in [ManageAction::Build, ManageAction::Pyramid] {
            assert!(!is_action_allowed(action, &gate), "{mode:?} {action:?}");
        }
        for action in [
            ManageAction::AdjustProtection,
            ManageAction::Reduce,
            ManageAction::Exit,
            ManageAction::Cancel,
        ] {
            assert!(is_action_allowed(action, &gate), "{mode:?} {action:?}");
        }
    }
}

/// A mutation of the current fingerprint.
type Change = fn(&mut SemanticFingerprint);

fn fingerprint() -> SemanticFingerprint {
    SemanticFingerprint {
        engine_version: "crypto-v3 0.7.0".to_string(),
        domain_schema_hash: Digest32([1; 32]),
        map_policy_version: "map.v1".to_string(),
        lsm_policy_version: "lsm.v1".to_string(),
        trend_policy_version: "trend.v1".to_string(),
        scenario_policy_version: "scenario.v1".to_string(),
        recipe_set_hash: Digest32([2; 32]),
        campaign_policy_version: "campaign.v1".to_string(),
        execution_model_version: "exec.v1".to_string(),
        cost_model_version: "cost.v1".to_string(),
        config_hashes: BTreeMap::from([
            ("card".to_string(), Digest32([3; 32])),
            ("mgmt".to_string(), Digest32([4; 32])),
        ]),
        calibration_versions: BTreeMap::new(),
        numeric_contract_version: "crypto.v3.numeric.v1".to_string(),
        time_contract_version: "crypto.v3.time.v1".to_string(),
        ordering_contract_version: "ordering.v1".to_string(),
        latency_model_version: "latency.v1".to_string(),
        capability_mask_hash: Digest32([5; 32]),
        calibration_set_hash: Digest32([6; 32]),
    }
}

/// T89: config_hash only → keep managing on the pinned config (increase allowed); engine, schema
/// or campaign policy → PROTECT_ONLY (increase 0, protection and reductions still allowed).
#[test]
fn t89_config_only_keeps_pinned_config_engine_change_is_protect_only() {
    let pinned = fingerprint();
    assert_eq!(
        evaluate_fingerprint_grade(&pinned, &pinned),
        FingerprintGrade::Identical
    );
    let mut config = pinned.clone();
    config
        .config_hashes
        .insert("mgmt".to_string(), Digest32([9; 32]));
    let grade = evaluate_fingerprint_grade(&pinned, &config);
    assert_eq!(
        grade,
        FingerprintGrade::PinnedConfig {
            sections: BTreeSet::from(["mgmt".to_string()]),
            fields: BTreeSet::new(),
        }
    );
    assert!(grade.allows_risk_increase());

    let changes: [(Change, FingerprintField); 3] = [
        (
            |f| f.engine_version = "crypto-v3 0.8.0".to_string(),
            FingerprintField::EngineVersion,
        ),
        (
            |f| f.domain_schema_hash = Digest32([7; 32]),
            FingerprintField::DomainSchemaHash,
        ),
        (
            |f| f.campaign_policy_version = "campaign.v2".to_string(),
            FingerprintField::CampaignPolicyVersion,
        ),
    ];
    for (change, field) in changes {
        let mut current = config.clone();
        change(&mut current);
        let grade = evaluate_fingerprint_grade(&pinned, &current);
        assert_eq!(
            grade,
            FingerprintGrade::ProtectOnly {
                fields: BTreeSet::from([field])
            }
        );
        let gate = IncreaseGateInputs {
            macro_windows: &[],
            at: T0,
            authority: KillMode::Clear,
            fingerprint: &grade,
        };
        assert_eq!(
            evaluate_increase_blocks(&gate),
            BTreeSet::from([IncreaseBlock::ProtectOnly])
        );
        assert!(!is_action_allowed(ManageAction::Pyramid, &gate));
        assert!(is_action_allowed(ManageAction::AdjustProtection, &gate));
        assert!(is_action_allowed(ManageAction::Exit, &gate));
    }
}

/// Coordinator rule on ARCHITECTURE §5-10: a new recipe package (recipe_set_hash only) keeps the
/// open campaign managing on its pins with risk increase allowed; an engine change is
/// PROTECT_ONLY even when it comes with the recipe change.
#[test]
fn recipe_set_change_keeps_pins_engine_change_is_protect_only() {
    let pinned = fingerprint();
    let mut recipes = pinned.clone();
    recipes.recipe_set_hash = Digest32([8; 32]);
    let grade = evaluate_fingerprint_grade(&pinned, &recipes);
    assert_eq!(
        grade,
        FingerprintGrade::PinnedConfig {
            sections: BTreeSet::new(),
            fields: BTreeSet::from([FingerprintField::RecipeSetHash]),
        }
    );
    assert!(grade.allows_risk_increase());

    let mut engine = recipes.clone();
    engine.engine_version = "crypto-v3 0.8.0".to_string();
    let grade = evaluate_fingerprint_grade(&pinned, &engine);
    assert_eq!(
        grade,
        FingerprintGrade::ProtectOnly {
            fields: BTreeSet::from([
                FingerprintField::EngineVersion,
                FingerprintField::RecipeSetHash
            ]),
        }
    );
    assert!(!grade.allows_risk_increase());
}

/// MGMT-07 "AGAINST → EXIT" and the R7 runner-zero latch hold even if the caller passes a non-zero
/// runner fraction: a failing room exits instead of reducing.
#[test]
fn against_or_latched_campaign_exits_at_checkpoint_whatever_the_runner_fraction() {
    let (policy, spec) = (V59_TIME_HORIZON, spec().unwrap());
    let tight = market(c(11000), &spec);
    assert!(matches!(
        evaluate_checkpoint(&open_state().unwrap(), &policy, &quiet_facts(72), &tight).unwrap(),
        CheckpointDecision::Reduce { .. }
    ));
    let against = CheckpointMarket {
        alignment: Alignment::Against,
        ..tight
    };
    let latched = CheckpointMarket {
        htf_reversal_latch: true,
        ..tight
    };
    for market in [against, latched] {
        assert!(matches!(
            evaluate_checkpoint(&open_state().unwrap(), &policy, &quiet_facts(72), &market)
                .unwrap(),
            CheckpointDecision::Exit { .. }
        ));
    }
}
