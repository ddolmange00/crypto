//! Engine v61 entry slot on the synthetic kernel fixture (D-58 ① one campaign per (symbol, side),
//! ② broken-level ban): the v59-arm fixture policies with the v61 flags under test switched back
//! on. A full card → trigger → approval scenario needs a package history the synthetic fixture
//! does not build, so the approval-side check calls the pure function the kernel's approval calls,
//! on kernel-fixture states (one of them after a real kernel EMERGENCY close).
mod kernel_fixture;

use std::collections::BTreeMap;

use crypto_domain::bar::Bar;
use crypto_domain::campaign::ExitReason;
use crypto_domain::ids::{CampaignId, LevelId};
use crypto_domain::level::ApproachSide;
use crypto_domain::num::Ts;
use crypto_domain::symbol::{Side, Symbol};
use crypto_runtime::chain::HashChain;
use crypto_runtime::kernel::level_ban::{
    NewCampaign, assess_new_campaign, record_closed_level_bans,
};
use crypto_runtime::kernel::state::DecisionState;
use crypto_runtime::kernel::{Kernel, KernelConfig, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use kernel_fixture::*;

/// The fixture config with the v61 D-58 flags on.
fn v61_config() -> Fallible<KernelConfig> {
    let mut config = synthetic_config()?;
    config.policies.entry.one_campaign_per_side = true;
    config.policies.entry.broken_level_ban = true;
    Ok(config)
}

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

fn new_campaign(id: u64, side: Side, level: u64) -> NewCampaign {
    NewCampaign {
        campaign_id: CampaignId(id),
        symbol: Symbol::BTC,
        side,
        level_id: LevelId(level),
    }
}

/// Steps `bars` on a kernel restored at `state`; the kernel's decision state after the last bar.
fn run_to_state(
    config: &KernelConfig,
    bars: &[Bar],
    state: DecisionState,
) -> Fallible<DecisionState> {
    let book = synthetic_book(bars)?;
    let last_close = bars.last().ok_or("bars")?.close_time()?;
    let mut kernel = Kernel::create(
        config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    for bar in bars {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    Ok(kernel.state().clone())
}

/// Two hours at 100.2; the first hour's last minute dips to 98.50, through E_rt 99.00.
fn breach_then_flat() -> Fallible<Vec<Bar>> {
    (0..120)
        .map(|i| {
            let open = SYNTH_START + i * MINUTE;
            if i == 59 {
                minute_bar(open, 100.2, 100.3, 98.5, 100.0)
            } else {
                minute_bar(open, 100.2, 100.4, 100.1, 100.2)
            }
        })
        .collect()
}

/// (a) D-58 ①: while the long campaign lives, a NEW long campaign of BTC is `SYMBOL_SIDE_OPEN`
/// (another level, too); a short, and the live campaign's own next stage, pass; two new long
/// campaigns in one step: the first claimed passes, the second is refused; the v59 arm passes.
#[test]
fn d58_second_same_side_campaign_is_refused_while_the_first_lives() -> Fallible<()> {
    let config = v61_config()?;
    let policy = &config.policies.entry;
    let state = long_campaign_state(&config, &open_long())?;
    let none = BTreeMap::new();
    assert_eq!(
        assess_new_campaign(&state, policy, new_campaign(99, Side::Long, 30), &none),
        Some("SYMBOL_SIDE_OPEN")
    );
    assert_eq!(
        assess_new_campaign(&state, policy, new_campaign(99, Side::Short, 30), &none),
        None
    );
    assert_eq!(
        assess_new_campaign(&state, policy, new_campaign(CAMPAIGN.0, Side::Long, 11), &none),
        None,
        "the live campaign's own stages, legs and PYRAMID pass"
    );
    let empty = DecisionState::genesis(Ts(SYNTH_START));
    let claimed = BTreeMap::from([((Symbol::BTC, Side::Long), CampaignId(98))]);
    assert_eq!(
        assess_new_campaign(&empty, policy, new_campaign(99, Side::Long, 30), &claimed),
        Some("SYMBOL_SIDE_OPEN")
    );
    assert_eq!(
        assess_new_campaign(&empty, policy, new_campaign(98, Side::Long, 30), &claimed),
        None
    );
    let mut arm = *policy;
    arm.one_campaign_per_side = false;
    assert_eq!(
        assess_new_campaign(&state, &arm, new_campaign(99, Side::Long, 30), &none),
        None
    );
    Ok(())
}

/// (b) D-58 ②: the kernel closes the long at a loss through E_rt (EMERGENCY); its level is then
/// banned for new longs (`LEVEL_BANNED`), not for another level or the short side; an approach
/// from the losing card's side (ABOVE, support) keeps the ban, one from the opposite side clears it.
/// The ban is recorded at the book hand-off; the recording half is also called directly so the
/// test does not depend on whether the synthetic lane's book stepped after the close.
#[test]
fn d58_losing_emergency_close_bans_the_level_until_an_opposite_approach() -> Fallible<()> {
    let config = v61_config()?;
    let state = long_campaign_state(&config, &open_long())?;
    let mut after = run_to_state(&config, &breach_then_flat()?, state)?;
    assert_eq!(
        after.campaigns[&CAMPAIGN].closed,
        Some(ExitReason::Emergency)
    );
    let views = after.build_campaign_views();
    record_closed_level_bans(
        &mut after,
        &config.policies.entry,
        Symbol::BTC,
        &views,
        Ts(SYNTH_START + 120 * MINUTE),
    )?;
    let key = (Symbol::BTC, LevelId(11), Side::Long);
    assert!(after.level_bans.is_banned(&key));
    let policy = &config.policies.entry;
    let none = BTreeMap::new();
    assert_eq!(
        assess_new_campaign(&after, policy, new_campaign(99, Side::Long, 11), &none),
        Some("LEVEL_BANNED")
    );
    assert_eq!(
        assess_new_campaign(&after, policy, new_campaign(99, Side::Long, 12), &none),
        None
    );
    assert_eq!(
        assess_new_campaign(&after, policy, new_campaign(99, Side::Short, 11), &none),
        None
    );
    after
        .level_bans
        .clear_level(Symbol::BTC, LevelId(11), Some(ApproachSide::Above));
    assert!(after.level_bans.is_banned(&key), "same-side approach keeps it");
    after
        .level_bans
        .clear_level(Symbol::BTC, LevelId(11), Some(ApproachSide::Below));
    assert_eq!(
        assess_new_campaign(&after, policy, new_campaign(99, Side::Long, 11), &none),
        None
    );
    Ok(())
}

