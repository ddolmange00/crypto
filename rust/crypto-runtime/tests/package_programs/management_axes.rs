//! Real pinned LSM producer -> package axes -> common management/exit/protection on small Tape.
use super::super::{Fallible, kernel_fixture};
use super::management::registry;
use crypto_domain::ids::{RecipeId, RecipeVersion};
use crypto_domain::level::{LsmPhase, LsmState};
use crypto_domain::num::Ts;
use crypto_domain::scenario::{CardKind, CardVariant};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_map::lsm::{LevelTrack, LsmProgress};
use crypto_runtime::chain::HashChain;
use crypto_runtime::kernel::{Kernel, KernelConfig, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_scenario::thesis::create_pinned_thesis;
use std::collections::BTreeMap;

pub(super) fn state(
    config: &KernelConfig,
) -> Fallible<crypto_runtime::kernel::state::DecisionState> {
    state_for(config, CardKind::SB)
}

pub(super) fn state_for(
    config: &KernelConfig,
    kind: CardKind,
) -> Fallible<crypto_runtime::kernel::state::DecisionState> {
    use kernel_fixture::{CAMPAIGN, LongCampaign, SYNTH_START};
    let pin = config
        .package_registry
        .select_pins(
            Symbol::BTC,
            Tf::H1,
            if kind == CardKind::RB {
                CardVariant::RbR
            } else {
                CardVariant::SbR
            },
            kind,
            &BTreeMap::new(),
        )?
        .pop()
        .ok_or("pin")?;
    let mut state = kernel_fixture::long_campaign_state(
        config,
        &LongCampaign {
            entry: 100.0,
            qty: 1_000_000,
            e_rt: 95.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    state.package_registry = config.package_registry.clone();
    let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    let owner = RecipeVersion {
        recipe_id: RecipeId(if kind == CardKind::RB { "B" } else { "A" }.into()),
        version: "1.0.0".into(),
    };
    c.pin.package = Some(Box::new(pin.clone()));
    c.pin.recipe_versions = vec![owner.clone()];
    c.pin.entry_recipe = Some(owner.clone());
    let mut fields = c.card.clone().into_fields();
    fields.kind = kind;
    fields.variant = if kind == CardKind::RB {
        CardVariant::RbR
    } else {
        CardVariant::SbR
    };
    fields.structural_role = if kind == CardKind::RB {
        crypto_domain::level::StructuralRole::Resistance
    } else {
        crypto_domain::level::StructuralRole::Support
    };
    fields.pin.package = Some(Box::new(pin));
    fields.pin.recipe_versions = vec![owner.clone()];
    fields.allowed_recipes = vec![owner.recipe_id];
    c.card = crypto_domain::scenario::ScenarioCard::try_from(fields)?;
    let live = LevelTrack {
        state: LsmState {
            track_id: c.card.track_id,
            view_id: c.card.view_id,
            stf: c.stf,
            phase: LsmPhase::Testing,
            a: kind.approach_side(),
            episode_id: c.card.episode_id,
            geom: Some(c.geometry),
            break_id: None,
            accept_count: 0,
            dwell: 0,
            retest_count: 0,
            fail_count: 0,
            departure_ok: false,
            pending_expire: false,
            role_uncertain: false,
            role_history: vec![],
            touch_id: c.card.touch_id,
        },
        progress: LsmProgress {
            prev_stf_close: Some(c.geometry.mid),
            ..LsmProgress::default()
        },
    };
    c.thesis = Some(create_pinned_thesis(c.campaign_id, &c.card, &live)?);
    Ok(state)
}

#[test]
fn actual_pinned_close_break_and_accept_consume_axes_and_exit_once() -> Fallible<()> {
    use kernel_fixture::{CAMPAIGN, HOUR, MINUTE, SYNTH_START};
    let mut config = kernel_fixture::synthetic_config()?;
    config.package_registry = registry(true, config.config_hash)?;
    let state = state(&config)?;
    let bars = (0..122)
        .map(|i| kernel_fixture::minute_bar(SYNTH_START + i * MINUTE, 97.0, 97.1, 96.9, 97.0))
        .collect::<Fallible<Vec<_>>>()?;
    let book = kernel_fixture::synthetic_book(&bars)?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close: bars[121].close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    let mut receipts = Vec::new();
    for bar in &bars[..120] {
        let step = kernel_fixture::bar_step(bar)?;
        let rows = kernel.step(&step.batch, &step.payloads)?;
        for row in rows {
            if row.kind == K::PackageEvaluated
                && row.payload["schema"] == "crypto.v3.package_management.v3"
            {
                receipts.push(row.payload);
            }
        }
    }
    let risk = receipts
        .iter()
        .find(|row| row["at"] == serde_json::json!(SYNTH_START + HOUR))
        .ok_or("risk receipt")?;
    assert_eq!(risk["axes"]["add"]["truth"], "TRUE");
    assert_eq!(risk["axes"]["hard"]["truth"], "FALSE");
    assert_eq!(risk["permissions"]["build"], false);
    assert_eq!(risk["frame"]["mark"]["source"], "LAST_1M");
    let death = receipts
        .iter()
        .find(|row| row["at"] == serde_json::json!(SYNTH_START + 2 * HOUR))
        .ok_or("death receipt")?;
    assert_eq!(death["axes"]["hard"]["truth"], "TRUE");
    assert_eq!(
        death["frame"]["thesis"]["close_break"]["kind"],
        "CLOSE_BREAK"
    );
    assert!(kernel.state().campaigns[&CAMPAIGN].inventory().0 > 0);
    assert!(
        kernel.state().campaigns[&CAMPAIGN]
            .mgmt
            .package_thesis_death
            .is_some()
    );
    let empty = kernel_fixture::bars_step(Ts(SYNTH_START + 121 * MINUTE), &[])?;
    kernel.step(&empty.batch, &empty.payloads)?;
    let pending = &kernel.state().campaigns[&CAMPAIGN];
    assert!(pending.inventory().0 > 0, "no bar to fill the pending exit");
    assert!(
        pending
            .mgmt
            .package_axis_gates
            .is_some_and(|g| g.add_blocked)
    );
    let fill = kernel_fixture::bar_step(&bars[121])?;
    kernel.step(&fill.batch, &fill.payloads)?;
    let c = &kernel.state().campaigns[&CAMPAIGN];
    assert_eq!(c.inventory().0, 0);
    assert_eq!(
        c.closed,
        Some(crypto_domain::campaign::ExitReason::Thesis(
            crypto_domain::campaign::ThesisDeath::AcceptAgainst
        ))
    );
    assert!(kernel.state().exits.is_empty());
    assert!(kernel.state().orders.is_empty());
    Ok(())
}

#[test]
fn actual_mark_stop_records_package_emergency_even_when_owner_is_missing() -> Fallible<()> {
    use kernel_fixture::{CAMPAIGN, HOUR, SYNTH_START};
    for missing_owner in [false, true] {
        let mut config = kernel_fixture::synthetic_config()?;
        config.package_registry = registry(true, config.config_hash)?;
        let mut state = state(&config)?;
        if missing_owner {
            state
                .campaigns
                .get_mut(&CAMPAIGN)
                .ok_or("campaign")?
                .pin
                .entry_recipe = None;
        }
        let bar = kernel_fixture::minute_bar(SYNTH_START, 96.0, 96.1, 94.0, 94.5)?;
        let book = kernel_fixture::synthetic_book(std::slice::from_ref(&bar))?;
        let mut kernel = Kernel::create(
            &config,
            vec![SymbolSource {
                symbol: Symbol::BTC,
                book: &book,
                history_start: Ts(SYNTH_START - 24 * HOUR),
                last_close: bar.close_time()?,
                context: &EMPTY_CONTEXT,
            }],
            None,
        )?;
        kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
        let step = kernel_fixture::bar_step(&bar)?;
        let rows = kernel.step(&step.batch, &step.payloads)?;
        let receipt = rows
            .iter()
            .find(|row| {
                row.kind == K::PackageEvaluated
                    && row.payload["schema"] == "crypto.v3.package_emergency.v1"
            })
            .ok_or("emergency receipt")?;
        assert_eq!(receipt.payload["proof"]["source"], "LAST_1M");
        assert_eq!(receipt.payload["proof"]["breached"], true);
        if missing_owner {
            assert!(!receipt.payload["refusal"].is_null());
        } else {
            assert_eq!(receipt.payload["evaluation"]["truth"], "TRUE");
        }
        assert_eq!(kernel.state().campaigns[&CAMPAIGN].inventory().0, 0);
        assert_eq!(
            kernel.state().campaigns[&CAMPAIGN].closed,
            Some(crypto_domain::campaign::ExitReason::Emergency)
        );
        let later = kernel_fixture::bar_step(&bar)?;
        let summary = kernel.state().build_summary();
        assert!(
            matches!(
                kernel.step(&later.batch, &later.payloads),
                Err(crypto_runtime::kernel::KernelError::OutOfOrder { .. })
            ),
            "same Tape step is rejected before an emergency effect"
        );
        assert_eq!(kernel.state().build_summary(), summary);
    }
    Ok(())
}

/// 2026-10-14 pre-shadow review M-2: the card re-bound to a new TOUCH between posting and the
/// first fill, so the pinned thesis band differs from the sized geometry. The axes still read the
/// pinned thesis; before, they stayed Unknown for the rest of the campaign.
#[test]
fn thesis_pinned_on_a_rebound_band_still_feeds_the_axes() -> Fallible<()> {
    use kernel_fixture::{CAMPAIGN, HOUR, MINUTE, SYNTH_START};
    let mut config = kernel_fixture::synthetic_config()?;
    config.package_registry = registry(true, config.config_hash)?;
    let mut state = state(&config)?;
    let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    let mut geometry = c.geometry.into_fields();
    geometry.eps = crypto_domain::num::Px(geometry.eps.0 + 1);
    c.geometry = crypto_domain::level::EpisodeGeom::try_from(geometry)?;
    let bars = (0..62)
        .map(|i| kernel_fixture::minute_bar(SYNTH_START + i * MINUTE, 97.0, 97.1, 96.9, 97.0))
        .collect::<Fallible<Vec<_>>>()?;
    let book = kernel_fixture::synthetic_book(&bars)?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close: bars[61].close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    let mut receipt = None;
    for bar in &bars[..61] {
        let step = kernel_fixture::bar_step(bar)?;
        for row in kernel.step(&step.batch, &step.payloads)? {
            if row.kind == K::PackageEvaluated
                && row.payload["schema"] == "crypto.v3.package_management.v3"
                && row.payload["at"] == serde_json::json!(SYNTH_START + HOUR)
            {
                receipt = Some(row.payload);
            }
        }
    }
    let receipt = receipt.ok_or("risk receipt")?;
    assert!(!receipt["frame"]["thesis"].is_null(), "{receipt}");
    assert_eq!(receipt["axes"]["add"]["truth"], "TRUE");
    assert_eq!(receipt["axes"]["hard"]["truth"], "FALSE");
    Ok(())
}
