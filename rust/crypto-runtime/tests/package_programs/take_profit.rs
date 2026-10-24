//! Pinned TP declaration -> refusal/receipt -> common tactical effect and real reduce booking.
//! Restored, protected inventory; not the normal-history first-entry acceptance.
use super::super::{Fallible, kernel_fixture};
use super::management::registry_with_recipe_change;
use crypto_domain::ids::{RecipeId, RecipeVersion};
use crypto_domain::num::{Money, Qty, Ts};
use crypto_domain::scenario::{CardKind, CardVariant, FirstTargetRef, ScenarioCard, ZoneBand};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_domain::trend::Alignment;
use crypto_runtime::chain::HashChain;
use crypto_runtime::kernel::state::TargetPin;
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_scenario::recipe::package::TakeProfitEvent;
use std::collections::BTreeMap;

fn exercise_tactical(
    owner_id: &str,
    alignment: Alignment,
    change: impl FnOnce(&mut crypto_scenario::recipe::package::RecipePackage),
) -> Fallible<serde_json::Value> {
    exercise_tactical_on(owner_id, alignment, false, change)
}

/// `provisional`: T1 is the SB/RF approach-origin band `[110, 111]` (no view, so the campaign has
/// no `TargetPin`) instead of the pinned view at the same band; the resting TACTICAL and its fill
/// must be the same, never priced off the entry anchor `[98, 99]` on the stop side.
fn exercise_tactical_on(
    owner_id: &str,
    alignment: Alignment,
    provisional: bool,
    change: impl FnOnce(&mut crypto_scenario::recipe::package::RecipePackage),
) -> Fallible<serde_json::Value> {
    use kernel_fixture::{CAMPAIGN, HOUR, LongCampaign, MINUTE, SYNTH_START};
    let mut config = kernel_fixture::synthetic_config()?;
    config.package_registry =
        registry_with_recipe_change(owner_id, true, config.config_hash, None, None, |recipe| {
            recipe.version = "1.0.1".into();
            change(recipe);
        })?;
    let (kind, variant, role) = if owner_id == "B" {
        (
            CardKind::RB,
            CardVariant::RbR,
            crypto_domain::level::StructuralRole::Resistance,
        )
    } else {
        (
            CardKind::SB,
            CardVariant::SbR,
            crypto_domain::level::StructuralRole::Support,
        )
    };
    let pin = config
        .package_registry
        .select_pins(Symbol::BTC, Tf::H1, variant, kind, &BTreeMap::new())?
        .pop()
        .ok_or("pin")?;
    let mut state = kernel_fixture::long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            qty: 20_000_000,
            e_rt: 97.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    state.package_registry = config.package_registry.clone();
    let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    let owner = RecipeVersion {
        recipe_id: RecipeId(owner_id.into()),
        version: "1.0.1".into(),
    };
    c.pin.package = Some(Box::new(pin.clone()));
    c.pin.recipe_versions = vec![owner.clone()];
    c.pin.entry_recipe = Some(owner.clone());
    let mut fields = c.card.clone().into_fields();
    fields.kind = kind;
    fields.variant = variant;
    fields.structural_role = role;
    fields.pin.package = Some(Box::new(pin.clone()));
    fields.pin.recipe_versions = vec![owner.clone()];
    fields.allowed_recipes = vec![owner.recipe_id.clone()];
    let t1_view = match fields.targets.t1 {
        FirstTargetRef::View { view_id } => view_id,
        _ => return Err("fixture requires view target".into()),
    };
    let t1_band = ZoneBand {
        lo: kernel_fixture::px(110.0),
        hi: kernel_fixture::px(111.0),
    };
    if provisional {
        fields.targets.t1 = FirstTargetRef::ApproachOrigin { band: t1_band };
    }
    c.card = ScenarioCard::try_from(fields)?;
    c.alignment = alignment;
    c.fill_unmanaged = true;
    c.target = (!provisional).then_some(TargetPin {
        view_id: t1_view,
        zone: t1_band,
        eps: kernel_fixture::px(0.1),
    });
    let protection = c.protection.ok_or("protection")?;
    let expected = match alignment {
        // D-92 (engine v64): WITH runner 0.75 → TACTICAL 0.2 × 0.25 (v63: 0.2 × 0.4).
        Alignment::With => 5_000_000,
        Alignment::Neutral => 12_000_000,
        Alignment::Against => 20_000_000,
    };
    let bars = [
        // Supply every protected minute; missing the initial minute correctly stalls the
        // in-order protection backlog and is not a same-bar stop acceptance fixture.
        kernel_fixture::minute_bar(SYNTH_START, 100.2, 100.3, 100.1, 100.2)?,
        kernel_fixture::minute_bar(SYNTH_START + MINUTE, 100.2, 110.5, 100.1, 110.2)?,
        kernel_fixture::minute_bar(SYNTH_START + 2 * MINUTE, 110.2, 110.5, 110.1, 110.2)?,
        kernel_fixture::minute_bar(SYNTH_START + 3 * MINUTE, 110.2, 110.3, 96.0, 96.5)?,
    ];
    let book = kernel_fixture::synthetic_book(&bars)?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close: bars[3].close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    let step = kernel_fixture::bar_step(&bars[0])?;
    let rows = kernel.step(&step.batch, &step.payloads)?;
    let receipt = rows
        .iter()
        .find(|row| {
            row.kind == K::PackageEvaluated
                && row.payload["schema"]
                    .as_str()
                    .is_some_and(|s| s.starts_with("crypto.v3.package_management."))
        })
        .ok_or("management receipt")?
        .payload
        .clone();
    assert_eq!(receipt["schema"], "crypto.v3.package_management.v3");
    let temp = tempfile::Builder::new()
        .prefix("crypto_i43_take_profit_")
        .tempdir()?;
    let path = temp.path().join("ledger.sqlite3");
    let mut writer = kernel_fixture::open_ledger_writer(&path, config.run_key)?;
    let row = rows
        .iter()
        .find(|row| row.payload == receipt)
        .ok_or("receipt row")?;
    writer.append(&[row.to_record()], crypto_store::ledger::Watermark::W1)?;
    drop(writer);
    let reader = crypto_store::ledger::LedgerReader::open(
        &path,
        &crypto_store::ledger::LedgerPolicy::default(),
    )?;
    reader.verify()?;
    let saved = reader.rows_after(0).next().ok_or("saved TP receipt")??;
    assert_eq!(
        crypto_store::ledger::lane_of(saved.kind),
        crypto_store::ledger::LedgerLane::P2
    );
    assert_eq!(
        serde_json::from_str::<serde_json::Value>(&saved.payload)?,
        receipt
    );
    drop(reader);
    let order = kernel
        .state()
        .tactical
        .get(&CAMPAIGN)
        .ok_or("resting TP")?
        .clone();
    assert_eq!(order.qty, Qty(expected));
    assert_eq!(order.limit_px, kernel_fixture::px(110.1));
    assert!(order.intent.body.reduce_only);
    assert_eq!(order.intent.body.package.as_deref(), Some(&pin));
    assert_eq!(order.intent.body.recipe.as_ref(), Some(&owner));
    assert_eq!(
        kernel.state().campaigns[&CAMPAIGN].inventory(),
        Qty(20_000_000)
    );
    let next = kernel_fixture::bar_step(&bars[1])?;
    let rows = kernel.step(&next.batch, &next.payloads)?;
    let fills: Vec<_> = rows
        .iter()
        .filter(|row| row.kind == K::FillObserved)
        .collect();
    assert_eq!(fills.len(), 1, "one TP booking");
    assert_eq!(fills[0].payload["qty_e8"], expected);
    assert_eq!(fills[0].payload["reduce"], true);
    assert_eq!(fills[0].payload["cause"], "TacticalTp");
    let campaign = &kernel.state().campaigns[&CAMPAIGN];
    assert_eq!(campaign.inventory(), Qty(20_000_000 - expected));
    assert_eq!(
        campaign.ledger.realized()?,
        Money::notional(kernel_fixture::px(10.1), Qty(expected))
    );
    let gross = Money::notional(kernel_fixture::px(10.1), Qty(expected)).checked_add(
        Money::notional(kernel_fixture::px(10.2), campaign.inventory()),
    )?;
    let net = gross
        .checked_sub(campaign.ledger.fees_paid())?
        .checked_sub(campaign.ledger.funding_paid()?)?;
    assert_eq!(
        campaign
            .ledger
            .compute_equity_delta(kernel_fixture::px(110.2))?,
        net
    );
    if campaign.inventory().0 > 0 {
        let current = campaign.protection.ok_or("runner protection missing")?;
        assert!(current.realtime_stop.px >= protection.realtime_stop.px);
        assert!(current.reduce_only);
    }
    assert_eq!(campaign.closed.is_some(), alignment == Alignment::Against);
    assert!(!kernel.state().tactical.contains_key(&CAMPAIGN));
    let repeat = kernel_fixture::bar_step(&bars[2])?;
    let rows = kernel.step(&repeat.batch, &repeat.payloads)?;
    assert!(
        !rows.iter().any(|row| row.kind == K::FillObserved),
        "no repeat TP fill"
    );
    // A refused declaration cannot disable the existing runner's real protection fill.
    let stop = kernel_fixture::bar_step(&bars[3])?;
    let rows = kernel.step(&stop.batch, &stop.payloads)?;
    let fills: Vec<_> = rows
        .iter()
        .filter(|row| row.kind == K::FillObserved)
        .collect();
    if alignment == Alignment::Against {
        assert!(fills.is_empty(), "already flat campaign cannot fill again");
    } else {
        assert_eq!(fills.len(), 1, "runner protection books exactly once");
        assert_eq!(fills[0].payload["qty_e8"], 20_000_000 - expected);
        assert_eq!(fills[0].payload["reduce"], true);
    }
    let campaign = &kernel.state().campaigns[&CAMPAIGN];
    assert_eq!(campaign.inventory(), Qty(0));
    assert!(campaign.closed.is_some());
    assert_eq!(campaign.pin.entry_recipe.as_ref(), Some(&owner));
    assert_eq!(campaign.pin.package.as_deref(), Some(&pin));
    Ok(receipt)
}

#[test]
fn actual_incompatible_take_profit_declaration_refuses_optional_actions_but_keeps_reduction()
-> Fallible<()> {
    for owner in ["A", "B"] {
        for event in [
            TakeProfitEvent::Touch,
            TakeProfitEvent::T1NearReject,
            TakeProfitEvent::Reject,
            TakeProfitEvent::BreakFail,
            TakeProfitEvent::Accept,
        ] {
            let receipt = exercise_tactical(owner, Alignment::With, |recipe| {
                if event == TakeProfitEvent::Accept {
                    recipe.management.take_profit_events.insert(event);
                } else {
                    recipe.management.take_profit_events.remove(&event);
                }
            })?;
            let refusal = receipt["refusal"]
                .as_str()
                .ok_or("incompatible TP declaration was ignored")?;
            assert!(refusal.contains("bundle.take_profit_contract"), "{refusal}");
            assert!(
                refusal.contains(serde_json::to_value(event)?.as_str().ok_or("event label")?),
                "{refusal}"
            );
            assert_eq!(
                receipt["permissions"],
                serde_json::to_value(
                    crypto_scenario::bundle::management::ManagementPermissions::DENIED
                )?
            );
        }
    }
    Ok(())
}

#[test]
fn actual_pinned_take_profit_contract_books_tactical_and_preserves_common_runner() -> Fallible<()> {
    for owner in ["A", "B"] {
        for alignment in [Alignment::With, Alignment::Neutral, Alignment::Against] {
            let receipt = exercise_tactical(owner, alignment, |_| {})?;
            assert!(receipt["refusal"].is_null());
            assert_eq!(
                receipt["evaluation"]["take_profit"]["owner"],
                serde_json::json!({"recipe_id": owner, "version": "1.0.1"})
            );
            assert_eq!(
                receipt["evaluation"]["take_profit"]["events"],
                serde_json::json!(["TOUCH", "T1_NEAR_REJECT", "REJECT", "BREAK_FAIL"])
            );
        }
    }
    Ok(())
}

/// A rejection card whose T1 is the provisional approach-origin band has no `TargetPin`; the
/// resting TACTICAL must still sit at that T1 (`110.1`), not at the entry anchor `[98, 99]` below
/// the entry (2026-10-12: an ETH H4 RF short's take-profit rested above its entry and booked a
/// loss as `TACTICAL_TP`).
#[test]
fn provisional_t1_tactical_take_profit_rests_at_t1_not_at_the_entry_anchor() -> Fallible<()> {
    // Owner A = the SB card (rejection); RB/SX cards never take the approach origin (T65).
    for alignment in [Alignment::With, Alignment::Neutral, Alignment::Against] {
        let receipt = exercise_tactical_on("A", alignment, true, |_| {})?;
        assert!(receipt["refusal"].is_null());
    }
    Ok(())
}

/// 2026-10-19: a TACTICAL rested while the price is already past T (long T1 `[110, 111]`, the
/// minute closes at 115) sits at the market's touch — without a BOOK, one tick above the last
/// available 1m close (the M-6 rule) — not at `T_near + 0.1·A_pin` = 110.1 under the market, and
/// the trade-through books it as a maker at that price, never at 110.1 with the mark at 115.
#[test]
fn tactical_take_profit_past_t_rests_at_the_touch_not_through_the_market() -> Fallible<()> {
    use kernel_fixture::{CAMPAIGN, HOUR, LongCampaign, MINUTE, SYNTH_START};
    let mut config = kernel_fixture::synthetic_config()?;
    config.package_registry =
        registry_with_recipe_change("A", true, config.config_hash, None, None, |recipe| {
            recipe.version = "1.0.1".into();
        })?;
    let pin = config
        .package_registry
        .select_pins(
            Symbol::BTC,
            Tf::H1,
            CardVariant::SbR,
            CardKind::SB,
            &BTreeMap::new(),
        )?
        .pop()
        .ok_or("pin")?;
    let mut state = kernel_fixture::long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            qty: 20_000_000,
            e_rt: 97.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    state.package_registry = config.package_registry.clone();
    let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    let owner = RecipeVersion {
        recipe_id: RecipeId("A".into()),
        version: "1.0.1".into(),
    };
    c.pin.package = Some(Box::new(pin.clone()));
    c.pin.recipe_versions = vec![owner.clone()];
    c.pin.entry_recipe = Some(owner.clone());
    let mut fields = c.card.clone().into_fields();
    fields.kind = CardKind::SB;
    fields.variant = CardVariant::SbR;
    fields.structural_role = crypto_domain::level::StructuralRole::Support;
    fields.pin.package = Some(Box::new(pin));
    fields.pin.recipe_versions = vec![owner.clone()];
    fields.allowed_recipes = vec![owner.recipe_id.clone()];
    let FirstTargetRef::View { view_id: t1_view } = fields.targets.t1 else {
        return Err("fixture requires view target".into());
    };
    c.card = ScenarioCard::try_from(fields)?;
    c.alignment = Alignment::With;
    c.fill_unmanaged = true;
    c.target = Some(TargetPin {
        view_id: t1_view,
        zone: ZoneBand {
            lo: kernel_fixture::px(110.0),
            hi: kernel_fixture::px(111.0),
        },
        eps: kernel_fixture::px(0.1),
    });
    let bars = [
        kernel_fixture::minute_bar(SYNTH_START, 114.8, 115.1, 114.7, 115.0)?,
        kernel_fixture::minute_bar(SYNTH_START + MINUTE, 115.0, 116.0, 114.9, 115.5)?,
    ];
    let book = kernel_fixture::synthetic_book(&bars)?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close: bars[1].close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    let step = kernel_fixture::bar_step(&bars[0])?;
    kernel.step(&step.batch, &step.payloads)?;
    let tick = config.specs.get(&Symbol::BTC).ok_or("BTC spec")?.tick;
    let touch = kernel_fixture::px(115.0).checked_add(tick)?;
    let order = kernel
        .state()
        .tactical
        .get(&CAMPAIGN)
        .ok_or("resting TP")?
        .clone();
    assert_eq!(
        order.limit_px, touch,
        "a TACTICAL past T rests at the touch, not at T_near + 0.1·A_pin = 110.1"
    );
    assert!(order.intent.body.reduce_only);
    let next = kernel_fixture::bar_step(&bars[1])?;
    let rows = kernel.step(&next.batch, &next.payloads)?;
    let fills: Vec<_> = rows
        .iter()
        .filter(|row| row.kind == K::FillObserved && row.payload["cause"] == "TacticalTp")
        .collect();
    assert_eq!(fills.len(), 1, "one TP booking");
    assert_eq!(fills[0].payload["px_e8"], touch.0);
    assert_eq!(fills[0].payload["qty_e8"], order.qty.0);
    Ok(())
}
