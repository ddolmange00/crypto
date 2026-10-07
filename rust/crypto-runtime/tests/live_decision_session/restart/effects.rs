//! Isolated injected campaign state: this proves restart execution gates, not entry approval
//! or profitability. All subsequent effects use decoded public inputs and the native session.
use super::*;
use crypto_campaign::reservation::{CampaignBudget, ReservationPolicy};
use crypto_domain::ids::ReservationId;
use crypto_domain::num::Qty;
use crypto_domain::scenario::EntryStage;
use crypto_runtime::chain::HashChain;
use crypto_runtime::kernel::event::LiquidationFact;
use kernel_fixture::{
    CAMPAIGN, LongCampaign, RestingOrder, long_campaign_state, reserve_order_stage,
    rest_stage_order,
};

fn injected_state(config: &KernelConfig) -> Fallible<crypto_runtime::kernel::state::DecisionState> {
    let mut state = long_campaign_state(
        config,
        &LongCampaign {
            entry: 100.0,
            qty: 1_000_000,
            e_rt: 85.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    let campaign = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    let stages = [EntryStage::Confirmation, EntryStage::Conviction];
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        campaign.r0_plan,
        &stages,
        ReservationPolicy::INITIAL,
    )?;
    let filled = RestingOrder {
        stage: EntryStage::Confirmation,
        layer: 1,
        reservation: 1,
        limit: 100.0,
        emergency: 85.0,
        qty: 1_000_000,
        at: SYNTH_START,
    };
    let u_px = reserve_order_stage(&mut budget, &filled)?;
    budget.record_fill(ReservationId(1), Qty(1_000_000), u_px)?;
    campaign.budget = budget;
    campaign.planned = stages.to_vec();
    rest_stage_order(
        &mut state,
        config,
        &RestingOrder {
            stage: EntryStage::Conviction,
            layer: 2,
            reservation: 2,
            limit: 98.0,
            ..filled
        },
    )?;
    Ok(state)
}

fn breached_bar(receipt: Ts) -> Fallible<IngestInput> {
    let open = minute(1);
    let request = PublicRestRequest::klines_1m(Symbol::BTC, 2)?;
    let body = json!([[
        open.0 / 1000,
        "100",
        "110",
        "80",
        "90",
        "1",
        (open.0 + MINUTE) / 1000 - 1,
        "100",
        1,
        "0.5",
        "50",
        "0"
    ]]);
    Ok(IngestInput::RestPolled {
        endpoint: RestEndpoint::Klines1m,
        symbol: Symbol::BTC,
        frames: decode_rest_body(&request, body.to_string().as_bytes(), receipt)?,
        trade_poll: None,
        at: receipt,
    })
}

struct Effects {
    first_inventory: Qty,
    final_inventory: Qty,
    final_open: bool,
    rows: Vec<crypto_store::ledger::LedgerRow>,
    steps: Vec<crypto_runtime::replay::kernel_run::TapeStep>,
}

fn execute_case(restart: bool) -> Fallible<Effects> {
    use crypto_domain::capability::CapabilityState;
    use crypto_runtime::live::census::{CensusKey, CensusSource};
    let config = kernel_config()?;
    let root = tempfile::TempDir::new()?;
    let path = root.path().join("effects.sqlite3");
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    kernel.restore_state(
        injected_state(&config)?,
        HashChain::genesis(&config.run_key),
        None,
    );
    let mut core = core();
    let mut tape = AcceptCut::new()?;
    let mut session = DecisionSession::new(&mut kernel, minute(0), policy())?;
    // Real closed-bar deliveries maintain census readiness but are outside the session seed.
    for seconds in [1, 61, 121] {
        for symbol in CORE_SYMBOLS {
            feed(
                &mut core,
                &mut session,
                rest_bar(
                    symbol,
                    minute(-1),
                    Ts(SYNTH_START + seconds * Dur::SECOND.0),
                    "100",
                )?,
            )?;
        }
    }
    let pre_restart =
        session.capture_snapshot_checked(&core, Ts(SYNTH_START + 121 * Dur::SECOND.0), limits())?;
    assert!(
        pre_restart.inputs.pending.iter().all(|row| match row.body {
            EventPayload::TradeMinute(_) => true,
            EventPayload::Liquidation(LiquidationFact::Minute { open_time, .. }) =>
                open_time.0 + MINUTE <= SYNTH_START,
            _ => false,
        }),
        "preseed deliveries create no postseed bar; original closed R1/R9 context remains allowed"
    );
    assert_eq!(
        core.census().state(CensusKey {
            symbol: Symbol::BTC,
            source: CensusSource::Rest(RestEndpoint::Klines1m),
        }),
        CapabilityState::Ready
    );
    let at = Ts(minute(3).0 + 5 * Dur::SECOND.0);
    if restart {
        session.prepare_transport_restart(&mut core, at)?;
    }
    for symbol in CORE_SYMBOLS {
        feed(
            &mut core,
            &mut session,
            rest_bar(symbol, minute(0), Ts(at.0 + 1000), "100")?,
        )?;
    }
    assert!(session.execute_ready(&mut core, &mut tape, Ts(at.0 + 2000))?);
    let dto = session.capture_snapshot_checked(&core, Ts(at.0 + 2000), limits())?;
    drop(session);
    let first_inventory = kernel
        .state()
        .campaigns
        .get(&CAMPAIGN)
        .ok_or("campaign")?
        .inventory();
    let mut session = DecisionSession::restore_snapshot_checked(
        &mut kernel,
        &core,
        dto,
        Ts(at.0 + 2000),
        minute(0),
        policy(),
        limits(),
    )?;
    for symbol in CORE_SYMBOLS {
        let receipt = Ts(at.0 + 3000);
        let input = if symbol == Symbol::BTC {
            breached_bar(receipt)?
        } else {
            rest_bar(symbol, minute(1), receipt, "100")?
        };
        feed(&mut core, &mut session, input)?;
    }
    assert!(session.execute_ready(&mut core, &mut tape, Ts(at.0 + 4000))?);
    drop(session);
    let steps = crypto_runtime::decision_tape::decode_steps(&tape.records)?;
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    reader.verify()?;
    let campaign = kernel.state().campaigns.get(&CAMPAIGN).ok_or("campaign")?;
    Ok(Effects {
        first_inventory,
        final_inventory: campaign.inventory(),
        final_open: campaign.is_open(),
        rows,
        steps,
    })
}

#[test]
fn restart_late_blocks_resting_increase_but_preserves_protective_reduction() -> Fallible<()> {
    let control = execute_case(false)?;
    let restarted = execute_case(true)?;
    assert!(
        control.first_inventory.0 > 1_000_000,
        "fresh control must fill native resting increase"
    );
    assert_eq!(restarted.first_inventory, Qty(1_000_000));
    let has_fill = |rows: &[crypto_store::ledger::LedgerRow], reduce: bool| -> Fallible<bool> {
        for row in rows {
            if format!("{:?}", row.kind) == "FillObserved" {
                let payload: serde_json::Value = serde_json::from_str(&row.payload)?;
                if payload["reduce"] == reduce {
                    return Ok(true);
                }
            }
        }
        Ok(false)
    };
    assert!(has_fill(&control.rows, false)?);
    assert!(!has_fill(&restarted.rows, false)?);
    assert!(
        has_fill(&restarted.rows, true)?,
        "native protective reduce fill required"
    );
    assert_eq!(restarted.final_inventory, Qty(0));
    assert!(!restarted.final_open);
    assert!(
        restarted
            .rows
            .iter()
            .any(|row| format!("{:?}", row.kind) == "CampaignClosed")
    );
    for (case, late) in [(&control, false), (&restarted, true)] {
        assert!(case.steps[0].payloads.values().any(|body| matches!(body, EventPayload::Bar(bar) if bar.series_id.symbol == Symbol::BTC && bar.late == late)));
    }
    Ok(())
}
