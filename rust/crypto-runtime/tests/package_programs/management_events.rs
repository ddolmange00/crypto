//! Actual pinned and live target LSM producer -> B when/axes -> existing common kernel.
use super::super::{Fallible, kernel_fixture};
use super::management::registry_with_owner;
use super::management_axes::state_for;
use crypto_domain::bar::Bar;
use crypto_domain::num::Ts;
use crypto_domain::scenario::CardKind;
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::chain::HashChain;
use crypto_runtime::kernel::{Kernel, KernelConfig, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_scenario::bundle::expression::{ConditionRef, Expression};

fn when(id: &str) -> Expression {
    Expression::Condition(ConditionRef {
        recipe_id: "B".into(),
        condition_id: id.into(),
    })
}

fn hours(closes: &[f64]) -> Fallible<Vec<Bar>> {
    use kernel_fixture::{MINUTE, SYNTH_START};
    closes
        .iter()
        .enumerate()
        .flat_map(|(hour, close)| (0..60).map(move |m| (hour, m, *close)))
        .map(|(h, m, px)| {
            kernel_fixture::minute_bar(
                SYNTH_START + (h as i64 * 60 + m) * MINUTE,
                px,
                px + 0.05,
                px - 0.05,
                px,
            )
        })
        .collect()
}

fn run(
    config: &KernelConfig,
    bars: &[Bar],
    state: crypto_runtime::kernel::state::DecisionState,
    history: &[Bar],
) -> Fallible<(
    Vec<serde_json::Value>,
    crypto_runtime::kernel::state::DecisionState,
)> {
    let (receipts, state, _) = run_with_observation(config, bars, state, history, None)?;
    Ok((receipts, state))
}

fn run_with_observation(
    config: &KernelConfig,
    bars: &[Bar],
    state: crypto_runtime::kernel::state::DecisionState,
    history: &[Bar],
    observed_at: Option<Ts>,
) -> Fallible<(
    Vec<serde_json::Value>,
    crypto_runtime::kernel::state::DecisionState,
    Option<crypto_runtime::kernel::state::DecisionState>,
)> {
    use kernel_fixture::{HOUR, SYNTH_START};
    let all = history
        .iter()
        .chain(bars.iter())
        .cloned()
        .collect::<Vec<_>>();
    let book = kernel_fixture::synthetic_book(&all)?;
    let mut kernel = Kernel::create(
        config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: history
                .first()
                .map_or(Ts(SYNTH_START - 24 * HOUR), |bar| bar.open_time),
            last_close: bars.last().ok_or("bars")?.close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    let mut receipts = Vec::new();
    let mut observed = None;
    for bar in bars {
        let step = kernel_fixture::bar_step(bar)?;
        for row in kernel.step(&step.batch, &step.payloads)? {
            if row.kind == K::PackageEvaluated
                && row.payload["schema"] == "crypto.v3.package_management.v3"
            {
                receipts.push(row.payload);
            }
        }
        if observed_at == Some(bar.close_time()?) {
            observed = Some(kernel.state().clone());
        }
    }
    Ok((receipts, kernel.state().clone(), observed))
}

#[test]
fn b_actual_l14_death_keeps_the_old_break_and_new_episode_lineage() -> Fallible<()> {
    use kernel_fixture::{HOUR, SYNTH_START};
    let mut config = kernel_fixture::synthetic_config()?;
    config.package_registry = registry_with_owner("B", true, config.config_hash, None)?;
    let state = state_for(&config, CardKind::RB)?;
    let bars = hours(&[99.5, 98.2, 98.2])?;
    let (receipts, _) = run(&config, &bars, state, &[])?;
    let death = receipts
        .iter()
        .find(|r| r["at"] == serde_json::json!(SYNTH_START + 2 * HOUR))
        .ok_or("L14 death receipt")?;
    assert_eq!(death["axes"]["hard"]["truth"], "TRUE");
    let thesis = &death["frame"]["thesis"];
    assert_eq!(thesis["close_break"]["episode_id"], "0000000000000001");
    assert_eq!(thesis["current_episode"], "0000000000000002");
    assert_eq!(thesis["emissions"][0]["event"]["kind"], "BREAK_FAIL");
    Ok(())
}

#[test]
fn b_actual_break_void_blocks_when_without_suppressing_checkpoint_exit() -> Fallible<()> {
    use kernel_fixture::{CAMPAIGN, HOUR, SYNTH_START};
    let mut config = kernel_fixture::synthetic_config()?;
    config.package_registry = registry_with_owner(
        "B",
        true,
        config.config_hash,
        Some(Expression::Not(Box::new(when("break_void")))),
    )?;
    let mut state = state_for(&config, CardKind::RB)?;
    // T below the mark, so the R12 checkpoint can only EXIT (the pre-v59 anchor fallback band).
    kernel_fixture::pin_passed_target(&mut state, 100.0)?;
    // Own ACCEPT first; the flipped original geometry then breaks, dwells DEAD and emits L13.
    let mut bars = hours(&[99.5, 99.5, 97.5, 98.3, 98.3, 98.3, 98.3])?;
    // Actual intrabar TOUCH precedes the confirmed break; an L03 price gap is not this proof.
    bars[120] = kernel_fixture::minute_bar(SYNTH_START + 2 * HOUR, 99.5, 99.55, 97.45, 97.5)?;
    let (receipts, state) = run(&config, &bars, state, &[])?;
    let void = receipts
        .iter()
        .find(|r| r["at"] == serde_json::json!(SYNTH_START + 6 * HOUR))
        .ok_or("void receipt")?;
    assert_eq!(
        void["frame"]["thesis"]["break_void"]["event"]["kind"],
        "BREAK_VOID"
    );
    assert_eq!(
        void["frame"]["thesis"]["break_void"]["close_break"]["kind"],
        "CLOSE_BREAK"
    );
    let condition = void["axes"]["add"]["conditions"]
        .as_array()
        .ok_or("conditions")?
        .iter()
        .find(|c| c["reference"]["condition_id"] == "break_void")
        .ok_or("void condition")?;
    assert_eq!(
        condition["reading"]["truth"], "TRUE",
        "condition={condition} thesis={}",
        void["frame"]["thesis"]
    );
    assert_eq!(void["evaluation"]["build"]["truth"], "FALSE");
    assert_eq!(void["permissions"]["build"], false);
    let c = &state.campaigns[&CAMPAIGN];
    assert_eq!(
        c.closed,
        Some(crypto_domain::campaign::ExitReason::Checkpoint(
            crypto_domain::campaign::CheckpointOutcome::Exit
        ))
    );
    assert_eq!(c.inventory().0, 0);
    assert!(c.mgmt.package_break_void.is_some());
    Ok(())
}

#[test]
fn actual_target_close_break_accept_supplies_b_continuation_and_general_when() -> Fallible<()> {
    evaluate_target_condition_case(false)
}

#[test]
fn target_retouch_keeps_confirmed_sequence_without_suppressing_runner_exit() -> Fallible<()> {
    evaluate_target_condition_case(true)
}

fn target_fixture(
    condition: &str,
) -> Fallible<(
    KernelConfig,
    crypto_runtime::kernel::state::DecisionState,
    Vec<Bar>,
)> {
    use crypto_domain::ids::{LevelId, ViewId};
    use crypto_domain::level::Grade;
    use crypto_domain::scenario::ZoneBand;
    use crypto_domain::time::Tf;
    use crypto_runtime::dump::lsm::{InjectedZone, MapInjection};
    use kernel_fixture::{CAMPAIGN, MINUTE, SYNTH_START, px};
    let mut config = kernel_fixture::synthetic_config()?;
    config.package_registry =
        registry_with_owner("B", true, config.config_hash, Some(when(condition)))?;
    config.injections.insert(
        (Symbol::BTC, Tf::H1),
        MapInjection {
            zones: vec![InjectedZone {
                level_id: LevelId(12),
                lo: px(103.0),
                hi: px(104.0),
                grade: Grade::Major,
                blocking: true,
            }],
            trend: None,
        },
    );
    let mut state = state_for(&config, CardKind::RB)?;
    state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?.target =
        Some(crypto_runtime::kernel::state::TargetPin {
            view_id: ViewId {
                level_id: LevelId(12),
                sub_index: 0,
            },
            zone: ZoneBand {
                lo: px(103.0),
                hi: px(104.0),
            },
            eps: px(0.25),
        });
    // The unchanged map contract requires 365 complete D1 bars before an injected view.
    let history = (-366 * 24 * 60..0)
        .map(|i| kernel_fixture::minute_bar(SYNTH_START + i * MINUTE, 100.0, 100.1, 99.9, 100.0))
        .collect::<Fallible<Vec<_>>>()?;
    Ok((config, state, history))
}

#[test]
fn actual_accepted_target_retest_hold_reads_the_held_close_and_keeps_common_runner_exit()
-> Fallible<()> {
    use kernel_fixture::{CAMPAIGN, HOUR, MINUTE, SYNTH_START};
    let (config, initial, history) = target_fixture("proof_retest_hold")?;
    let mut bars = hours(&[100.0, 104.6, 105.0, 105.0])?;
    bars[60] = kernel_fixture::minute_bar(SYNTH_START + HOUR, 100.0, 104.7, 99.9, 104.6)?;
    bars[180] = kernel_fixture::minute_bar(SYNTH_START + 3 * HOUR, 105.0, 105.05, 103.9, 105.0)?;
    // A decision at H4 can fill only on the following minute; it cannot use the bar
    // which caused the decision as execution evidence.
    bars.push(kernel_fixture::minute_bar(
        SYNTH_START + 4 * HOUR,
        105.0,
        105.05,
        104.95,
        105.0,
    )?);
    let (receipts, state, decided) = run_with_observation(
        &config,
        &bars,
        initial,
        &history,
        Some(Ts(SYNTH_START + 4 * HOUR)),
    )?;
    let held = receipts
        .iter()
        .find(|r| r["at"] == serde_json::json!(SYNTH_START + 4 * HOUR))
        .ok_or("actual target held-close receipt")?;
    assert_eq!(
        held["frame"]["target"]["event"]["event"]["kind"],
        "LEVEL_HELD"
    );
    assert_eq!(
        held["evaluation"]["build"]["truth"], "TRUE",
        "the actual held retest after ACCEPT must supply the owner's declared proof; frame={}",
        held["frame"]["target"]
    );
    assert_eq!(
        held["frame"]["target"]["event"]["predecessor"]["kind"],
        "ACCEPT"
    );
    assert_eq!(held["axes"]["continuation"]["truth"], "TRUE");
    let decided = decided.ok_or("H4 exit decision state")?;
    assert!(decided.campaigns[&CAMPAIGN].closed.is_none());
    assert!(decided.exits.iter().any(|exit| {
        exit.campaign_id == CAMPAIGN
            && exit.reason == Some(crypto_domain::campaign::ExitReason::T1RejectRunner)
            && exit.intent.body.created_at == Ts(SYNTH_START + 4 * HOUR)
    }));
    assert_eq!(
        state.campaigns[&CAMPAIGN].closed,
        Some(crypto_domain::campaign::ExitReason::T1RejectRunner)
    );
    assert_eq!(state.campaigns[&CAMPAIGN].inventory().0, 0);
    assert_eq!(
        bars.last().ok_or("execution minute")?.close_time()?,
        Ts(SYNTH_START + 4 * HOUR + MINUTE)
    );
    assert!(
        state.orders.is_empty(),
        "unbound readiness still prevents new increases"
    );
    Ok(())
}

fn evaluate_target_condition_case(retouch_case: bool) -> Fallible<()> {
    use kernel_fixture::{CAMPAIGN, HOUR, MINUTE, SYNTH_START};
    let (config, state, history) = target_fixture("proof_t_accept")?;
    let mut closes = vec![100.0, 104.6];
    closes.extend([105.0; 18]);
    let mut bars = hours(&closes)?;
    // Cross the injected target after it was observed, so the common intrabar LSM emits TOUCH.
    bars[60] = kernel_fixture::minute_bar(SYNTH_START + HOUR, 100.0, 104.7, 99.9, 104.6)?;
    if retouch_case {
        bars[180] =
            kernel_fixture::minute_bar(SYNTH_START + 3 * HOUR, 105.0, 105.05, 103.9, 105.0)?;
    }
    // A missing minute makes H4 genuinely GAPPED; no stale target observation is authoritative.
    bars.retain(|bar| bar.open_time != Ts(SYNTH_START + 200 * MINUTE));
    let (receipts, state, retouch) = run_with_observation(
        &config,
        &bars,
        state,
        &history,
        retouch_case.then_some(Ts(SYNTH_START + 3 * HOUR + MINUTE)),
    )?;
    let accepted = receipts
        .iter()
        .find(|r| r["at"] == serde_json::json!(SYNTH_START + 3 * HOUR))
        .ok_or("target accept receipt")?;
    assert_eq!(
        accepted["frame"]["target"]["event"]["event"]["kind"], "ACCEPT",
        "target={}",
        accepted["frame"]["target"]
    );
    assert_eq!(accepted["frame"]["target"]["event"]["oriented"], "ACCEPT");
    assert_eq!(
        accepted["frame"]["target"]["close_break"]["kind"],
        "CLOSE_BREAK"
    );
    assert_eq!(accepted["axes"]["continuation"]["truth"], "TRUE");
    assert_eq!(accepted["evaluation"]["build"]["truth"], "TRUE");
    assert_eq!(accepted["permissions"]["build"], true);
    assert_eq!(accepted["permissions"]["pyramid_accept"], false);
    let gap = receipts
        .iter()
        .find(|r| r["at"] == serde_json::json!(SYNTH_START + 4 * HOUR))
        .ok_or("target gap receipt")?;
    assert!(gap["frame"]["target"]["observed_at"].is_null());
    assert_eq!(gap["evaluation"]["build"]["truth"], "UNKNOWN");
    assert_eq!(
        gap["frame"]["target"]["accepted"],
        accepted["frame"]["target"]["accepted"]
    );
    if retouch_case {
        // An unchanged permission has no extra P2 snapshot; inspect the actual post-step state.
        let retouch = retouch.ok_or("target retouch state")?;
        let retouch = &retouch.campaigns[&CAMPAIGN];
        assert!(retouch.mgmt.package_permissions.is_some_and(|p| p.build));
        let retouch = retouch.mgmt.package_target.ok_or("target retouch proof")?;
        assert_eq!(
            serde_json::to_value(retouch.event)?,
            accepted["frame"]["target"]["event"]
        );
        assert!(retouch.close_break.is_none());
        assert_eq!(
            state.campaigns[&CAMPAIGN].closed,
            Some(crypto_domain::campaign::ExitReason::T1RejectRunner)
        );
        assert_eq!(state.campaigns[&CAMPAIGN].inventory().0, 0);
        return Ok(());
    }
    let recovered = receipts
        .iter()
        .find(|r| r["at"] == serde_json::json!(SYNTH_START + 20 * HOUR))
        .ok_or_else(|| {
            format!(
                "target recovery receipt: closed={:?}, inventory={:?}, last_at={:?}",
                state.campaigns[&CAMPAIGN].closed,
                state.campaigns[&CAMPAIGN].inventory(),
                receipts.last().map(|r| &r["at"])
            )
        })?;
    assert_eq!(
        recovered["frame"]["target"]["observed_at"],
        serde_json::json!(SYNTH_START + 20 * HOUR)
    );
    assert_eq!(
        recovered["frame"]["target"]["accepted"],
        accepted["frame"]["target"]["accepted"]
    );
    assert_eq!(
        recovered["evaluation"]["build"]["truth"], "FALSE",
        "an old ACCEPT is not this close's proof"
    );
    assert!(
        state.orders.is_empty(),
        "unbound readiness remains enforced"
    );
    Ok(())
}
