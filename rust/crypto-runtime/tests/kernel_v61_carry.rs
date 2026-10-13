//! v61 review #2 on the synthetic kernel fixture: a campaign removed before any fill keeps its
//! D-57 ① CONFIRMATION carry per card (with its `R0_plan`), without a shell campaign that would
//! hold `SYMBOL_SIDE_OPEN`. The re-seed into the reopened budget is
//! `crypto-campaign/tests/scout_ladder.rs::removed_campaign_carry_is_seeded_into_the_reopened_confirmation_budget`.
mod kernel_fixture;

use crypto_campaign::reservation::{CampaignBudget, ReleaseReason, ReservationPolicy};
use crypto_domain::ids::{CardId, ReservationId};
use crypto_domain::num::Ts;
use crypto_domain::scenario::EntryStage;
use crypto_runtime::kernel::state::PendingCarry;
use kernel_fixture::*;

#[test]
fn removed_unfilled_campaign_keeps_its_carry_per_card() -> Fallible<()> {
    let config = synthetic_config()?;
    let spec = LongCampaign {
        entry: 100.2,
        qty: 1_000_000,
        e_rt: 99.0,
        s_close: None,
        first_minute: SYNTH_START,
    };
    let mut state = long_campaign_state(&config, &spec)?;
    let campaign = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    let r0_plan = campaign.r0_plan;
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        r0_plan,
        &[EntryStage::Scout, EntryStage::Confirmation],
        ReservationPolicy::INITIAL,
    )?;
    reserve_order_stage(
        &mut budget,
        &RestingOrder {
            stage: EntryStage::Scout,
            layer: 1,
            reservation: 1,
            limit: 100.2,
            emergency: 99.0,
            qty: 1_000_000,
            at: SYNTH_START,
        },
    )?;
    // TRIGGERED cancels the only SCOUT leg with nothing filled: the whole SCOUT budget carries.
    budget.mark_scout_carry(ReservationId(1));
    budget.release(ReservationId(1), ReleaseReason::Cancelled)?;
    let carry = budget.stage_carry(EntryStage::Confirmation);
    assert_eq!(
        carry,
        r0_plan.mul_rate(
            ReservationPolicy::INITIAL.stage_share(EntryStage::Scout),
            crypto_domain::num::Rounding::Floor
        )?
    );
    campaign.budget = budget;
    let at = Ts(SYNTH_START + HOUR);
    state.remove_unfilled_campaign(CAMPAIGN, at, 64);
    assert!(
        !state.campaigns.contains_key(&CAMPAIGN),
        "no shell campaign holds SYMBOL_SIDE_OPEN"
    );
    assert_eq!(
        state.pending_carry.get(&CardId(14)),
        Some(&PendingCarry {
            r0_plan,
            carry,
            recorded_at: at,
        })
    );
    Ok(())
}
