//! Only never-opened orphans can be reconstructed from B2 alone. Previously filled campaigns
//! require their original accounting interval; a summary is not a full-state checkpoint.
use super::{TerminalOrderSource, source_error};
use crate::kernel::{CampaignState, KernelConfig, KernelError};
use crypto_campaign::{accounting::CampaignLedger, reservation::CampaignBudget};

pub(super) fn build_orphan(
    source: &TerminalOrderSource,
    config: &KernelConfig,
) -> Result<CampaignState, KernelError> {
    let body = source.body();
    let c = &body.campaign;
    if body.run_key != config.run_key
        || c.opened_at.is_some()
        || c.closed.is_some()
        || body.stage.consumed_fills != 0
        || c.protection.is_some()
    {
        return Err(source_error("orphan original accounting interval required"));
    }
    let budget = CampaignBudget::restore_unfilled_release(
        c.campaign_id,
        c.r0_plan,
        config.policies.reservation,
        body.reservation,
    )
    .map_err(source_error)?;
    let margin_sources = body
        .stage
        .margin_source
        .map(|original| {
            let mut book = crate::kernel::commitment::GrantedMarginBook::new(
                config.policies.margin_source_limit,
            )?;
            book.register(original)?;
            if let Some(terms) = body.stage.execution_terms {
                book.execution_terms.insert(original.reservation_id, terms);
            }
            Ok::<_, KernelError>(book)
        })
        .transpose()?;
    Ok(CampaignState {
        campaign_id: c.campaign_id,
        card_id: c.card.card_id,
        symbol: c.symbol,
        side: c.side,
        stf: c.stf,
        alignment: c.alignment,
        rank: c.rank,
        entry_view: c.entry_view,
        pin: c.pin.clone(),
        current_management_scenario_revision: c.current_management_scenario_revision,
        planned: c.planned.clone(),
        r0_plan: c.r0_plan,
        budget,
        ledger: CampaignLedger::open(c.campaign_id, c.side, config.policies.scenario.fees),
        geometry: c.geometry,
        target: c
            .target
            .map(|(view_id, zone, eps)| crate::kernel::state::TargetPin { view_id, zone, eps }),
        runner_fraction: crypto_scenario::cards::policy::AlignmentTable {
            with: c.runner_fraction[0],
            neutral: c.runner_fraction[1],
            against: c.runner_fraction[2],
        },
        opened_at: None,
        protection: None,
        unprotected_since: None,
        protection_book: None,
        pending_stop: None,
        thesis: None,
        htf_latch: false,
        stages_filled: Default::default(),
        next_reservation: 0,
        closed: None,
        step_facts: Default::default(),
        claims: Vec::new(),
        margin_sources,
        stop_lines: Vec::new(),
        fill_unmanaged: false,
        closure_reported: true,
        mgmt: crate::kernel::state::ManagementMemory {
            leverage: c.leverage,
            ..Default::default()
        },
        card: c.card.clone(),
    })
}
