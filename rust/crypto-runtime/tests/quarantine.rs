//! Poisoned event quarantine (ARCHITECTURE §5-9; STRATEGY §9 EXEC-05 독소 사건; T104): the third
//! panic of a symbol's reducers on the same event writes `EventQuarantined`, freezes that
//! symbol's scenario and campaign reducers, keeps step ③ protection running, and replays to the
//! same DecisionHash.
mod kernel_fixture;

use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_runtime::chain::HashChain;
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_runtime::replay::kernel_run::execute_kernel_run_observed;
use kernel_fixture::*;

#[test]
fn t104_a_poisoned_event_quarantines_the_symbol_and_replays_to_the_same_hash() -> Fallible<()> {
    let poison = Ts(AUG_20_2026 + 2 * HOUR + MINUTE);
    let run = || -> Fallible<(String, Vec<(Ts, String)>)> {
        let mut spec = lake_spec("t104", AUG_20_2026, 1, true);
        spec.faults.reducer_panics.insert((Symbol::BTC, poison));
        let mut seen = Vec::new();
        let outcome = execute_kernel_run_observed(&spec, None, None, &mut |at, transitions| {
            for t in transitions {
                seen.push((at, format!("{:?}", t.kind)));
            }
        })?;
        assert_eq!(outcome.quarantined, vec![Symbol::BTC]);
        Ok((outcome.decision_hash, seen))
    };
    let (hash, seen) = run()?;
    let quarantined: Vec<_> = seen
        .iter()
        .filter(|(_, k)| k == "EventQuarantined")
        .collect();
    assert_eq!(quarantined.len(), 1);
    assert_eq!(quarantined[0].0, poison);
    let after_frozen = seen.iter().any(|(at, kind)| {
        *at > poison
            && (kind == "LevelEvent" || kind == "MapRevision" || kind.starts_with("Scenario"))
    });
    assert!(
        !after_frozen,
        "the frozen symbol's scenario reducers never run again"
    );
    assert!(
        seen.iter().any(|(at, k)| *at < poison && k == "LevelEvent"),
        "ran before"
    );
    let (again, _) = run()?;
    assert_eq!(hash, again, "the quarantine is in the replay hash (T104)");
    Ok(())
}

#[test]
fn t104_protection_keeps_evaluating_a_quarantined_symbols_campaign() -> Fallible<()> {
    let mut config = synthetic_config()?;
    let poison = Ts(SYNTH_START + 2 * MINUTE);
    config.faults.reducer_panics.insert((Symbol::BTC, poison));
    let bars: Vec<_> = (0..6)
        .map(|i| {
            let low = if i == 5 { 98.5 } else { 100.0 };
            minute_bar(SYNTH_START + i * MINUTE, 100.2, 100.4, low, 100.2)
        })
        .collect::<Fallible<_>>()?;
    let book = synthetic_book(&bars)?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close: bars.last().ok_or("bars")?.close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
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
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    let mut kinds_by_step = Vec::new();
    for bar in &bars {
        let step = bar_step(bar)?;
        kinds_by_step.push(kinds(&kernel.step(&step.batch, &step.payloads)?));
    }
    assert!(kinds_by_step[1].contains(&"EventQuarantined".to_string()));
    assert!(kernel.quarantined().contains(&Symbol::BTC));
    assert!(
        kinds_by_step[5].contains(&"ProtectionTriggered".to_string()),
        "③ protection still fills the frozen symbol's stop: {:?}",
        kinds_by_step[5]
    );
    Ok(())
}
