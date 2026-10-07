//! D release: immutable receipt replay, both deferred settlements, explicit frozen-order cancel.
use super::*;
use crypto_domain::ids::{CampaignId, CardId};

const NEVER_HELD: CampaignId = CampaignId(17);

#[test]
fn verified_interval_releases_funding_once_and_cancels_frozen_stages() -> Fallible<()> {
    verify_release(false)
}

#[test]
fn released_campaign_cancels_only_its_stage_and_preserves_never_held_same_symbol_order()
-> Fallible<()> {
    verify_release(true)
}

fn verify_release(with_never_held_campaign: bool) -> Fallible<()> {
    let config = synthetic_config()?;
    let mut context = context();
    context.funding.push(FundingPoint {
        funding_time: Ts(KNOWN + MINUTE),
        admitted_at: Ts(KNOWN + MINUTE),
        interval: Dur::HOUR,
        rate: Rate(10_000),
    });
    let bars = (0..10)
        .map(|i| minute_bar(SYNTH_START + i * MINUTE, 100.0, 100.5, 99.5, 100.0))
        .collect::<Fallible<Vec<_>>>()?;
    let book = synthetic_book(&bars)?;
    let dir = tempfile::Builder::new()
        .prefix("crypto_i43_release_")
        .tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close: bars.last().ok_or("bars")?.close_time()?,
            context: &context,
        }],
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    kernel.restore_state(
        initial_state(&config, true)?,
        HashChain::genesis(&config.run_key),
        None,
    );
    for bar in &bars[..6] {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    let mut state = kernel.state().clone();
    let hash = pending_native(&mut state, &config, SETTLEMENT - MINUTE)?;
    let native = state.orders[&hash].order.fills()[0];
    state
        .campaigns
        .get_mut(&CAMPAIGN)
        .ok_or("campaign")?
        .ledger
        .retain_inventory_from(Ts(SETTLEMENT))?;
    kernel.restore_state(state, *kernel.chain(), Some(Ts(KNOWN)));
    let held = bar_step(&bars[6])?;
    kernel.step(&held.batch, &held.payloads)?;
    assert_eq!(kernel.state().funding_holds.len(), 1);
    let c = &kernel.state().campaigns[&CAMPAIGN];
    assert_eq!(c.inventory(), native.qty);
    assert_eq!(
        c.ledger.inventory_before(Ts(SETTLEMENT))?,
        Qty(0),
        "no guessed past exposure"
    );
    assert_eq!(c.ledger.funding_paid()?, Money(0));
    let before = c.ledger.clone();
    let pin = c.pin.clone();
    let r0 = c.r0_plan;
    let mut state = kernel.state().clone();
    let frozen = rest_stage_order(
        &mut state,
        &config,
        &RestingOrder {
            at: KNOWN + MINUTE,
            ..base_order()
        },
    )?;
    let other = if with_never_held_campaign {
        Some(add_never_held_stage(&mut state, &config)?)
    } else {
        None
    };
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let originals = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    assert!(state.restore_funding_interval(&reader, CAMPAIGN, &config)?);
    assert!(
        state.funding_holds.contains_key(&CAMPAIGN),
        "assembly alone cannot release"
    );
    assert_eq!(state.campaigns[&CAMPAIGN].ledger, before);
    let limits = crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits {
        max_entries: 4096,
        max_string_bytes: 65536,
        protection: crypto_shadow::protection::ProtectionSnapshotLimits {
            max_pending_minutes: 4096,
            max_line_history: 4096,
            max_filled_versions: 4096,
        },
    };
    let snapshot = state.capture_snapshot(&config, Ts(KNOWN + MINUTE), limits)?;
    assert_eq!(snapshot.funding_releases.len(), 1);
    assert!(
        DecisionState::restore_snapshot_checked(
            snapshot.clone(),
            &config,
            Ts(KNOWN + MINUTE),
            limits,
            None
        )
        .is_err()
    );
    let mut corrupt = snapshot.clone();
    corrupt.funding_releases[0].proof_digest = Digest32([9; 32]);
    assert!(
        DecisionState::restore_snapshot_checked(
            corrupt,
            &config,
            Ts(KNOWN + MINUTE),
            limits,
            Some(&reader)
        )
        .is_err()
    );
    let restored = DecisionState::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&snapshot)?)?,
        &config,
        Ts(KNOWN + MINUTE),
        limits,
        Some(&reader),
    )?;
    assert_eq!(restored.build_summary(), state.build_summary());
    assert_eq!(restored.campaigns[&CAMPAIGN].ledger, before);
    state = restored;
    drop(reader);
    kernel.restore_state(state, *kernel.chain(), Some(Ts(KNOWN + MINUTE)));
    let release = bars_step(Ts(KNOWN + 2 * MINUTE), &[])?;
    let rows = kernel.step(&release.batch, &release.payloads)?;
    verify_accounting_boundary(&kernel, &path)?;
    assert_eq!(
        rows.iter()
            .filter(|r| r.kind == K::FundingReconciliationReleased)
            .count(),
        1
    );
    assert_eq!(
        rows.iter()
            .filter(|r| r.kind == K::FundingCorrected)
            .count(),
        2
    );
    assert!(!kernel.state().funding_holds.contains_key(&CAMPAIGN));
    assert!(
        !kernel.state().orders.contains_key(&frozen),
        "frozen stages cancel, never resume"
    );
    assert!(
        rows.iter()
            .all(|r| r.kind != K::CapitalReserved && r.kind != K::CampaignOpened)
    );
    let c = &kernel.state().campaigns[&CAMPAIGN];
    assert_eq!(c.pin, pin);
    assert_eq!(c.r0_plan, r0);
    assert_eq!(c.ledger.inventory_before(Ts(SETTLEMENT))?, native.qty);
    assert_eq!(c.ledger.funding_paid()?, Money(20_000_000_000_000));
    assert_eq!(
        c.budget.cost_spent(),
        native.fee.checked_add(c.ledger.funding_paid()?)?
    );
    assert_eq!(c.ledger.funding_entries(), before.funding_entries());
    c.ledger.validate_against_budget(&c.budget)?;
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    if let Some(hash) = other {
        assert!(kernel.state().orders.contains_key(&hash));
        assert!(!kernel.state().funding_holds.contains_key(&NEVER_HELD));
        let released_rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
        let mut frozen_cancellations = 0;
        let mut frozen_archives = 0;
        for row in &released_rows {
            let payload: serde_json::Value = serde_json::from_str(&row.payload)?;
            match row.kind {
                K::ShadowOrderCanceled => {
                    assert_ne!(payload["campaign_id"], serde_json::to_value(NEVER_HELD)?);
                    frozen_cancellations += usize::from(payload["intent_hash"] == frozen.to_hex());
                }
                K::ShadowOrderSourceArchived => {
                    let source: crypto_runtime::kernel::terminal_source::TerminalOrderSource =
                        serde_json::from_value(payload)?;
                    assert_ne!(source.body().stage.campaign_id, NEVER_HELD);
                    if source.body().native.fields().intent.intent_hash == frozen {
                        assert_eq!(source.body().removal, crypto_runtime::kernel::terminal_source::OrderRemoval::FundingReconciled);
                        frozen_archives += 1;
                    }
                }
                _ => {}
            }
        }
        assert_eq!(frozen_cancellations, 1);
        assert_eq!(frozen_archives, 1);
        assert_eq!(
            released_rows
                .iter()
                .filter(|r| r.kind == K::FundingReconciliationReleased)
                .count(),
            1
        );
    }
    for original in originals {
        assert_eq!(
            reader.read_row(original.seq)?.ok_or("row")?.payload,
            original.payload
        );
    }
    let mut state = kernel.state().clone();
    assert!(!state.restore_funding_interval(&reader, CAMPAIGN, &config)?);
    drop(reader);
    let next = bar_step(&bars[8])?;
    let rows = kernel.step(&next.batch, &next.payloads)?;
    assert!(rows.iter().all(|r| !matches!(
        r.kind,
        K::FundingCorrected | K::FundingReconciliationReleased
    )));
    assert_eq!(kernel.state().campaigns[&CAMPAIGN].inventory(), Qty(0));
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    Ok(())
}

fn add_never_held_stage(state: &mut DecisionState, config: &KernelConfig) -> Fallible<Digest32> {
    let mut seed = initial_state(config, true)?;
    let mut c = seed.campaigns.remove(&CAMPAIGN).ok_or("campaign")?;
    c.campaign_id = NEVER_HELD;
    c.card_id = CardId(NEVER_HELD.0);
    c.pin.card_id = c.card_id;
    let mut card = c.card.into_fields();
    card.card_id = c.card_id;
    c.card = crypto_domain::scenario::ScenarioCard::try_from(card)?;
    c.ledger = CampaignLedger::open(NEVER_HELD, c.side, config.policies.scenario.fees);
    c.budget = CampaignBudget::open(
        NEVER_HELD,
        c.r0_plan,
        &[EntryStage::Confirmation],
        ReservationPolicy::INITIAL,
    )?;
    state.campaigns.insert(NEVER_HELD, c);
    assert!(!state.funding_holds.contains_key(&NEVER_HELD));
    rest_campaign_stage_order(
        state,
        config,
        NEVER_HELD,
        &RestingOrder {
            at: KNOWN + MINUTE,
            ..base_order()
        },
    )
}
