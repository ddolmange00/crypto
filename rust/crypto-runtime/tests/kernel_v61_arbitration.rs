//! Engine v61 D-61 (⚠-1) on the synthetic kernel fixture: the entry arbitration's pure core
//! (`evaluate_arbitration_refusals`, the function the kernel's entry selection calls) over the
//! kernel's own campaign views. A lane with a live scenario book is not built by the fixture.
mod kernel_fixture;

use std::collections::BTreeMap;

use crypto_domain::ids::CardId;
use crypto_domain::scenario::{ScenarioCard, ScenarioCardFields};
use crypto_domain::symbol::Symbol;
use crypto_runtime::kernel::campaign::entry::arbitration::evaluate_arbitration_refusals;
use kernel_fixture::*;

/// The fixture's filled long BTC campaign (card 14, SB support at level 11, E_rt 99.00).
fn open_long() -> LongCampaign {
    LongCampaign {
        entry: 100.2,
        qty: 1_000_000,
        e_rt: 99.0,
        s_close: None,
        first_minute: SYNTH_START,
    }
}

/// (c) D-61: a second long card on the live campaign's level is DENY `T1_ZONE_OWNED` (the open
/// campaign's target zone is its entry level) and posts no increase stage; the campaign's own card
/// is admitted.
#[test]
fn d61_arbitration_refuses_a_second_card_on_an_owned_zone() -> Fallible<()> {
    let config = synthetic_config()?;
    let state = long_campaign_state(&config, &open_long())?;
    let views = state.build_campaign_views();
    let btc = views.get(&Symbol::BTC).ok_or("campaign views")?;
    let own = state.campaigns[&CAMPAIGN].card.clone();
    let rival = ScenarioCard::try_from(ScenarioCardFields {
        card_id: CardId(20),
        ..own.clone().into_fields()
    })?;
    let refusals = evaluate_arbitration_refusals(&[&own, &rival], &state, btc);
    assert_eq!(
        refusals,
        BTreeMap::from([(CardId(20), "ARBITRATION_T1_ZONE_OWNED")])
    );
    Ok(())
}

