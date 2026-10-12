//! Whole decision-owner wire roundtrips inside the real common kernel. Remaining lane owners
//! stay resident in this test: this does not claim a complete cold boot from a snapshot.
#[allow(dead_code)]
mod first_trade_fixture;
mod kernel_fixture;
mod kernel_pyramid_owner;

use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::chain::HashChain;
use crypto_runtime::kernel::state::DecisionState;
use crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits;
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_shadow::protection::ProtectionSnapshotLimits;
use kernel_fixture::*;
use serde::Serialize;
use serde::de::DeserializeOwned;

fn wire<T: Serialize + DeserializeOwned>(value: T) -> Fallible<T> {
    Ok(serde_json::from_slice(&serde_json::to_vec(&value)?)?)
}

fn restore_native_owners(
    state: &DecisionState,
    at: Ts,
    config: &crypto_runtime::kernel::KernelConfig,
) -> Fallible<DecisionState> {
    let bounds = CampaignSnapshotLimits {
        max_entries: 4096,
        max_string_bytes: 65536,
        protection: ProtectionSnapshotLimits {
            max_pending_minutes: 4096,
            max_line_history: 4096,
            max_filled_versions: 4096,
        },
    };
    Ok(DecisionState::restore_snapshot_checked(
        wire(state.capture_snapshot(config, at, bounds)?)?,
        config,
        at,
        bounds,
        None,
    )?)
}

#[test]
fn checkpoint_reduction_stays_consumed_after_campaign_restore() -> Fallible<()> {
    let mut config = synthetic_config()?;
    config.policies.checkpoint.horizon_bars = crypto_scenario::cards::policy::StfTable {
        m15: 2,
        h1: 2,
        h4: 2,
    };
    let bars = (0..241)
        .map(|i| minute_bar(SYNTH_START + i * MINUTE, 100.2, 100.4, 100.1, 100.2))
        .collect::<Result<Vec<_>, _>>()?;
    let book = synthetic_book(&bars)?;
    let source = || SymbolSource {
        symbol: Symbol::BTC,
        book: &book,
        history_start: Ts(SYNTH_START - 24 * HOUR),
        last_close: Ts(SYNTH_START + 241 * MINUTE),
        context: &EMPTY_CONTEXT,
    };
    let mut state = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            qty: 10 * crypto_domain::num::E8,
            e_rt: 98.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    // T below the mark: R12 can only REDUCE, then EXIT (the pre-v59 anchor fallback band).
    pin_passed_target(&mut state, 100.0)?;
    let mut original = Kernel::create(&config, vec![source()], None)?;
    let mut restored = Kernel::create(&config, vec![source()], None)?;
    original.restore_state(state.clone(), HashChain::genesis(&config.run_key), None);
    restored.restore_state(state, HashChain::genesis(&config.run_key), None);
    let mut checkpoints = Vec::new();
    let mut consumed = false;
    for bar in &bars {
        let step = bar_step(bar)?;
        let expected = original.step(&step.batch, &step.payloads)?;
        let actual = restored.step(&step.batch, &step.payloads)?;
        assert_eq!(actual, expected);
        for row in &actual {
            if row.kind == K::ManageIntent && row.payload["rule"] == "R12" {
                checkpoints.push(step.batch.decision_at);
            }
        }
        let next = restore_native_owners(restored.state(), step.batch.decision_at, &config)?;
        consumed |= next.campaigns[&CAMPAIGN]
            .mgmt
            .checkpoint
            .is_some_and(|c| c.reduce_used);
        restored.restore_state(next, *restored.chain(), Some(step.batch.decision_at));
        assert_eq!(
            restored.state().build_summary(),
            original.state().build_summary()
        );
    }
    assert!(
        consumed,
        "the one-use reduction memory was actually exercised"
    );
    assert_eq!(
        checkpoints,
        vec![Ts(SYNTH_START + 2 * HOUR), Ts(SYNTH_START + 3 * HOUR)]
    );
    assert_eq!(restored.state().campaigns[&CAMPAIGN].inventory().0, 0);
    Ok(())
}

#[test]
fn pinned_thesis_pair_fire_and_mandatory_exit_survive_campaign_restore() -> Fallible<()> {
    let config = first_trade_fixture::config()?;
    let bars = (0..121)
        .map(|i| minute_bar(SYNTH_START + i * MINUTE, 97.0, 97.1, 96.9, 97.0))
        .collect::<Result<Vec<_>, _>>()?;
    let book = synthetic_book(&bars)?;
    let source = || SymbolSource {
        symbol: Symbol::BTC,
        book: &book,
        history_start: Ts(SYNTH_START - 24 * HOUR),
        last_close: Ts(SYNTH_START + 121 * MINUTE),
        context: &EMPTY_CONTEXT,
    };
    let mut state = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            qty: crypto_domain::num::E8,
            e_rt: 90.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    kernel_pyramid_owner::bind_reference_owner(&mut state, &config)?;
    let mut original = Kernel::create(&config, vec![source()], None)?;
    let mut restored = Kernel::create(&config, vec![source()], None)?;
    original.restore_state(state.clone(), HashChain::genesis(&config.run_key), None);
    restored.restore_state(state, HashChain::genesis(&config.run_key), None);
    let mut saw_death = false;
    let mut saw_exit = false;
    for bar in &bars {
        let step = bar_step(bar)?;
        let expected = original.step(&step.batch, &step.payloads)?;
        let actual = restored.step(&step.batch, &step.payloads)?;
        assert_eq!(actual, expected);
        saw_exit |= actual
            .iter()
            .any(|row| row.kind == K::ManageIntent && row.payload["rule"] == "R5");
        let next = restore_native_owners(restored.state(), step.batch.decision_at, &config)?;
        saw_death |= next.campaigns[&CAMPAIGN]
            .mgmt
            .package_thesis_death
            .is_some();
        restored.restore_state(next, *restored.chain(), Some(step.batch.decision_at));
        assert_eq!(
            restored.state().build_summary(),
            original.state().build_summary()
        );
    }
    assert!(
        saw_death && saw_exit,
        "actual pair fire and common mandatory R5 exit"
    );
    assert_eq!(restored.state().campaigns[&CAMPAIGN].inventory().0, 0);
    Ok(())
}

#[test]
fn serialized_campaign_owners_keep_actual_protection_fill_fees_and_closed_accounting_identical()
-> Fallible<()> {
    let config = synthetic_config()?;
    let bars = vec![
        minute_bar(SYNTH_START, 100.2, 100.4, 100.1, 100.2)?,
        minute_bar(SYNTH_START + MINUTE, 100.2, 100.4, 98.0, 100.2)?,
        minute_bar(SYNTH_START + 2 * MINUTE, 100.2, 100.4, 97.0, 100.2)?,
    ];
    let book = synthetic_book(&bars)?;
    let source = || SymbolSource {
        symbol: Symbol::BTC,
        book: &book,
        history_start: Ts(SYNTH_START),
        last_close: Ts(SYNTH_START + 3 * MINUTE),
        context: &EMPTY_CONTEXT,
    };
    let state = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.2,
            qty: 1_000_000,
            e_rt: 99.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    let mut original = Kernel::create(&config, vec![source()], None)?;
    let mut restored = Kernel::create(&config, vec![source()], None)?;
    original.restore_state(state.clone(), HashChain::genesis(&config.run_key), None);
    restored.restore_state(
        restore_native_owners(&state, Ts(SYNTH_START), &config)?,
        HashChain::genesis(&config.run_key),
        None,
    );
    let mut triggered = 0;
    for bar in &bars {
        let step = bar_step(bar)?;
        let expected = original.step(&step.batch, &step.payloads)?;
        let actual = restored.step(&step.batch, &step.payloads)?;
        triggered += actual
            .iter()
            .filter(|row| row.kind == K::ProtectionTriggered)
            .count();
        assert_eq!(actual, expected);
        assert_eq!(restored.chain(), original.chain());
        assert_eq!(
            restored.state().build_summary(),
            original.state().build_summary()
        );
        let state = restore_native_owners(restored.state(), step.batch.decision_at, &config)?;
        restored.restore_state(state, *restored.chain(), Some(step.batch.decision_at));
    }
    assert_eq!(
        triggered, 1,
        "a restored consumed protection version never fills twice"
    );
    assert_eq!(restored.state().campaigns[&CAMPAIGN].inventory().0, 0);
    assert!(restored.state().fees_closed.0 > 0);
    assert!(restored.state().realized_closed.0 < 0);
    Ok(())
}
