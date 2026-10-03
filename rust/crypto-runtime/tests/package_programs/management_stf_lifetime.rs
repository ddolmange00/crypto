//! Actual confirmed pivots -> cached package proof -> minute steps and a missing next STF close.
use super::super::{Fallible, kernel_fixture};
use super::management::registry_with_owner;
use super::management_axes::state;
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::chain::HashChain;
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_scenario::bundle::expression::{ConditionRef, Expression};

#[test]
fn actual_stf_swing_and_pullback_survive_minutes_then_reset_or_expire_on_gap() -> Fallible<()> {
    use kernel_fixture::{CAMPAIGN, HOUR, MINUTE, SYNTH_START};
    for gap in [false, true] {
        let mut config = kernel_fixture::synthetic_config()?;
        config.package_registry = registry_with_owner(
            "A",
            true,
            config.config_hash,
            Some(Expression::Condition(ConditionRef {
                recipe_id: "A".into(),
                condition_id: "proof_pullback_resume".into(),
            })),
        )?;
        // Default k_trail=2: high at h2, lower internal high at h7, pullback at h10.
        // The pullback confirms at h13; h14 is the first close beyond the internal high.
        let prices = [
            105., 106., 110., 106., 105., 104., 106., 108., 106., 106., 105., 106., 107., 109.,
            109., 109.,
        ];
        let bars = prices
            .iter()
            .enumerate()
            .flat_map(|(h, px)| (0..60).map(move |m| (h, m, *px)))
            .filter(|(h, m, _)| !gap || (*h, *m) != (14, 20))
            .map(|(h, m, px)| {
                kernel_fixture::minute_bar(
                    SYNTH_START + (h as i64 * 60 + m) * MINUTE,
                    px,
                    px + 0.05,
                    px - 0.05,
                    px,
                )
            })
            .collect::<Fallible<Vec<_>>>()?;
        let book = kernel_fixture::synthetic_book(&bars)?;
        let initial = state(&config)?;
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
        kernel.restore_state(initial, HashChain::genesis(&config.run_key), None);
        let mut resume = None;
        let mut next_close = None;
        let mut observed = 0;
        for bar in &bars {
            let at = bar.close_time()?;
            let step = kernel_fixture::bar_step(bar)?;
            for row in kernel.step(&step.batch, &step.payloads)? {
                if row.kind == K::PackageEvaluated
                    && row.payload["schema"] == "crypto.v3.package_management.v3"
                {
                    if at == Ts(SYNTH_START + 14 * HOUR) {
                        resume = Some(row.payload);
                    } else if at == Ts(SYNTH_START + 15 * HOUR) {
                        next_close = Some(row.payload);
                    }
                }
            }
            if [
                13 * HOUR,
                13 * HOUR + MINUTE,
                14 * HOUR,
                14 * HOUR + MINUTE,
                15 * HOUR,
                15 * HOUR + MINUTE,
            ]
            .contains(&(at.0 - SYNTH_START))
            {
                let c = &kernel.state().campaigns[&CAMPAIGN];
                assert!(
                    c.is_open() && c.inventory().0 > 0,
                    "campaign closed before observation at {at:?}"
                );
                if at.0 < SYNTH_START + 15 * HOUR || !gap {
                    let proof = c.mgmt.package_stf_proof.as_ref().ok_or("STF proof")?;
                    let close = if at.0 < SYNTH_START + 14 * HOUR {
                        13
                    } else if at.0 < SYNTH_START + 15 * HOUR {
                        14
                    } else {
                        15
                    };
                    assert_eq!(proof.bar.close_time, Ts(SYNTH_START + close * HOUR));
                    if close == 13 {
                        assert!(proof.new_trail_swing.is_some());
                        assert!(c.mgmt.package_axis_gates.is_some_and(|g| g.continuation));
                    } else if close == 14 {
                        assert!(proof.pullback.is_some());
                        assert!(c.mgmt.package_permissions.is_some_and(|p| p.build));
                    } else {
                        assert!(proof.new_trail_swing.is_none() && proof.pullback.is_none());
                        assert!(c.mgmt.package_permissions.is_some_and(|p| !p.build));
                    }
                } else {
                    assert!(c.mgmt.package_stf_proof.is_none());
                    assert!(c.mgmt.package_permissions.is_some_and(|p| !p.build));
                }
                assert!(
                    kernel.state().orders.is_empty(),
                    "readiness guard must remain active"
                );
                observed += 1;
            }
        }
        assert_eq!(observed, 6);
        let row = resume.ok_or("actual pullback receipt")?;
        assert_eq!(row["evaluation"]["build"]["truth"], "TRUE");
        assert_eq!(
            row["evaluation"]["build"]["atoms"][0]["reading"]["valid_until"],
            SYNTH_START + 15 * HOUR
        );
        let row = next_close.ok_or("next close/reset receipt")?;
        assert_eq!(row["evaluation"]["build"]["truth"], "UNKNOWN");
    }
    Ok(())
}

#[test]
fn actual_missing_stf_inside_pivot_window_cannot_confirm_a_swing() -> Fallible<()> {
    use kernel_fixture::{CAMPAIGN, HOUR, MINUTE, SYNTH_START};
    let mut config = kernel_fixture::synthetic_config()?;
    config.package_registry = registry_with_owner(
        "A",
        true,
        config.config_hash,
        Some(Expression::Condition(ConditionRef {
            recipe_id: "A".into(),
            condition_id: "swing_k_trail".into(),
        })),
    )?;
    // H3 is GAPPED. H4's low has no two consecutive observed H1 neighbours on its left.
    // A compacted list of finalized bars would falsely confirm it at H6.
    let prices = [
        106., 105., 104., 101., 103., 105., 104., 102., 104., 105., 105.,
    ];
    let bars = prices
        .iter()
        .enumerate()
        .flat_map(|(h, px)| (0..60).map(move |m| (h, m, *px)))
        .filter(|(h, m, _)| ![(2, 20), (10, 20)].contains(&(*h, *m)))
        .map(|(h, m, px)| {
            kernel_fixture::minute_bar(
                SYNTH_START + (h as i64 * 60 + m) * MINUTE,
                px,
                px + 0.05,
                px - 0.05,
                px,
            )
        })
        .collect::<Fallible<Vec<_>>>()?;
    let book = kernel_fixture::synthetic_book(&bars)?;
    let initial = state(&config)?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close: Ts(SYNTH_START + 11 * HOUR),
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    kernel.restore_state(initial, HashChain::genesis(&config.run_key), None);
    let mut receipts = Vec::new();
    for bar in &bars {
        let step = kernel_fixture::bar_step(bar)?;
        for row in kernel.step(&step.batch, &step.payloads)? {
            if row.kind == K::PackageEvaluated
                && row.payload["schema"] == "crypto.v3.package_management.v3"
            {
                receipts.push(row.payload);
            }
        }
        let hours = [6, 8, 10, 11];
        if let Some(hour) = hours
            .iter()
            .find(|hour| bar.close_time().ok() == Some(Ts(SYNTH_START + **hour * HOUR)))
        {
            let c = &kernel.state().campaigns[&CAMPAIGN];
            if *hour == 11 {
                assert!(c.mgmt.package_stf_proof.is_none());
                assert_eq!(
                    c.mgmt.last_proof_at,
                    Some(Ts(SYNTH_START + 10 * HOUR)),
                    "a missing next STF close cannot renew the common continuation proof"
                );
                continue;
            }
            let proof = c.mgmt.package_stf_proof.as_ref().ok_or("actual STF bar")?;
            assert_eq!(proof.bar.close_time, Ts(SYNTH_START + hour * HOUR));
            assert_eq!(proof.swing_observed, *hour != 6);
            assert_eq!(
                proof.new_trail_swing.is_some(),
                *hour == 10,
                "only a real consecutive confirmation window may produce a swing"
            );
        }
    }
    let c = &kernel.state().campaigns[&CAMPAIGN];
    assert!(c.is_open() && c.inventory().0 > 0);
    for (hour, expected) in [(6, "UNKNOWN"), (8, "FALSE"), (10, "TRUE")] {
        let row = receipts
            .iter()
            .find(|row| row["at"] == SYNTH_START + hour * HOUR)
            .ok_or("window management receipt")?;
        assert_eq!(row["evaluation"]["build"]["truth"], expected);
    }
    assert!(
        kernel.state().orders.is_empty(),
        "readiness guard remains active"
    );
    Ok(())
}
