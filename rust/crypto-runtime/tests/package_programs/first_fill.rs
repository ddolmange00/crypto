//! Actual map/book card -> restored approved unfilled order -> first fill -> pinned management.
//! This is an existing-order recovery boundary, not acceptance of a newly approved entry.
pub(super) mod fixture;
use super::super::{Fallible, kernel_fixture};
use crypto_domain::level::LevelEventKind;
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::kernel::Kernel;
use fixture::{
    actual_card_and_fill_touch, actual_card_and_fill_track, bars, config, restore_order, source,
    warm_book,
};
use kernel_fixture::{CAMPAIGN, HOUR, MINUTE, SYNTH_START, px};

#[test]
fn actual_first_fill_before_and_at_stf_close_pins_real_touch_and_consumes_the_fill_once()
-> Fallible<()> {
    for fill_minute in [178, 179] {
        let config = config()?;
        let bars = bars(fill_minute)?;
        let book = warm_book(&bars)?;
        let (card, fill_touch) =
            actual_card_and_fill_touch(&config, &book, &bars[..=usize::try_from(fill_minute)?])?;
        // First-fill management starts with the live episode, while the approved card's
        // original pin/geometry remains intact. A later TOUCH must not seed the old episode.
        assert_ne!(fill_touch.episode_id, card.episode_id);
        let mut kernel = Kernel::create(
            &config,
            vec![source(&book, bars.last().ok_or("bars")?.close_time()?)],
            None,
        )?;
        for bar in &bars[..120] {
            let step = kernel_fixture::bar_step(bar)?;
            kernel.step(&step.batch, &step.payloads)?;
        }
        let mut state = kernel.state().clone();
        let hash = restore_order(&mut state, &config, &card)?;
        assert_eq!(state.campaigns[&CAMPAIGN].inventory().0, 0);
        assert!(state.campaigns[&CAMPAIGN].opened_at.is_none());
        kernel.restore_state(state, *kernel.chain(), Some(Ts(SYNTH_START + 2 * HOUR)));
        let mut fills = Vec::new();
        let mut opened = 0;
        for bar in &bars[120..] {
            let step = kernel_fixture::bar_step(bar)?;
            for row in kernel.step(&step.batch, &step.payloads)? {
                if row.kind == K::FillObserved && row.payload["intent_hash"] == hash.to_hex() {
                    fills.push(row.payload);
                }
                opened += usize::from(row.kind == K::CampaignOpened);
            }
            if bar.open_time == Ts(SYNTH_START + fill_minute * MINUTE) {
                let c = &kernel.state().campaigns[&CAMPAIGN];
                assert_eq!(c.opened_at, Some(bar.close_time()?));
                assert_eq!(c.inventory().0, 100_000_000);
                assert_eq!(c.card.pin.package, card.pin.package);
                assert_eq!(
                    serde_json::to_value(c.geometry)?,
                    serde_json::to_value(card.pinned_geometry.ok_or("geometry")?)?
                );
                let thesis = c.thesis.as_ref().ok_or("first-fill thesis")?;
                assert_eq!(thesis.pinned_episode.view_id, card.view_id);
                assert_eq!(thesis.pinned_episode.episode_id, fill_touch.episode_id);
                let touch = c
                    .mgmt
                    .package_pinned_touch
                    .ok_or("actual first-fill TOUCH")?;
                assert_eq!(touch.track_id, card.track_id);
                assert_eq!(touch.touch_id, fill_touch.touch_id);
                assert_eq!(touch.episode_id, thesis.pinned_episode.episode_id);
                assert!(touch.available_at <= bar.close_time()?);
                assert!(c.protection.is_some_and(|p| p.reduce_only));
                // A fill between closes waits for the next book step; under D-49 (engine v60) a
                // minute-armed step can take it before the close, so at most the one fill queues.
                // The fill is booked once either way (`fills.len() == 1` below).
                let queued = kernel.state().pending_fill_facts.get(&Symbol::BTC);
                assert!(queued.map_or(0, Vec::len) <= usize::from(fill_minute == 178));
            }
        }
        assert_eq!(fills.len(), 1);
        assert_eq!(opened, 1);
        assert!(kernel.state().pending_fill_facts.is_empty());
        assert!(kernel.state().orders.is_empty());
        assert_eq!(kernel.state().campaigns[&CAMPAIGN].stages_filled.len(), 1);
        let pin = card.pin.package.as_deref().ok_or("pin")?;
        config.package_registry.require_entry_programs(pin)?;
        let missing = std::collections::BTreeMap::from([(
            (
                Some(Symbol::BTC),
                crypto_domain::capability::Capability::Ohlcv1m,
            ),
            crypto_domain::capability::CapabilityState::Missing,
        )]);
        assert_eq!(
            config
                .package_registry
                .assess_increase_inputs(pin, Symbol::BTC, crypto_domain::time::Tf::H1, &missing)
                .reason(),
            Some("PACKAGE_REQUIRED_CAPABILITY:Ohlcv1m:Missing")
        );
    }
    Ok(())
}

#[test]
fn actual_first_fill_on_close_break_keeps_initial_risk_and_blocks_adds_without_exit() -> Fallible<()>
{
    let config = config()?;
    let mut bars = bars(179)?;
    bars[179] =
        kernel_fixture::minute_bar(SYNTH_START + 179 * MINUTE, 100.0, 100.05, 98.94, 98.94)?;
    let book = warm_book(&bars)?;
    let (card, live, events) = actual_card_and_fill_track(&config, &book, &bars[..180])?;
    let geometry = card.pinned_geometry.ok_or("geometry")?;
    assert!(px(98.94) > card.emergency_px, "fixture does not breach E");
    assert!(px(98.94).0 < geometry.lo.0 - geometry.eps.0);
    assert_eq!(live.state.phase, crypto_domain::level::LsmPhase::BrokenProv);
    let actual_break = events
        .iter()
        .find(|event| {
            event.kind == LevelEventKind::CloseBreak
                && event.episode_id == live.state.episode_id
                && event.touch_id == live.state.touch_id
        })
        .ok_or("actual first-fill CLOSE_BREAK")?;
    let mut kernel = Kernel::create(
        &config,
        vec![source(&book, bars.last().ok_or("bars")?.close_time()?)],
        None,
    )?;
    for bar in &bars[..120] {
        let step = kernel_fixture::bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    let mut state = kernel.state().clone();
    restore_order(&mut state, &config, &card)?;
    kernel.restore_state(state, *kernel.chain(), Some(Ts(SYNTH_START + 2 * HOUR)));
    let mut risk_receipt = None;
    for bar in &bars[120..] {
        let step = kernel_fixture::bar_step(bar)?;
        let rows = kernel.step(&step.batch, &step.payloads)?;
        if bar.open_time == bars[179].open_time {
            risk_receipt = rows
                .into_iter()
                .find(|row| {
                    row.kind == K::PackageEvaluated
                        && row.payload["schema"] == "crypto.v3.package_management.v3"
                })
                .map(|row| row.payload);
            let c = &kernel.state().campaigns[&CAMPAIGN];
            let thesis = c.thesis.as_ref().ok_or("first-fill thesis")?;
            assert!(thesis.risk_active);
            assert!(!thesis.dead);
            assert_eq!(thesis.track.state.episode_id, live.state.episode_id);
            assert_eq!(c.mgmt.package_close_break, Some(*actual_break));
            assert!(c.protection.is_some_and(|p| p.reduce_only));
            assert!(c.closed.is_none());
            assert!(kernel.state().exits.is_empty());
        }
    }
    let risk = risk_receipt.ok_or("actual first-fill risk receipt")?;
    assert_eq!(risk["axes"]["add"]["truth"], "TRUE");
    assert_eq!(risk["axes"]["hard"]["truth"], "UNKNOWN");
    assert_eq!(risk["permissions"]["build"], false);
    assert_eq!(risk["permissions"]["pyramid_accept"], false);
    assert_eq!(
        risk["frame"]["thesis"]["close_break"],
        serde_json::to_value(actual_break)?
    );
    assert_eq!(
        kernel.state().campaigns[&CAMPAIGN].inventory().0,
        100_000_000
    );
    assert!(kernel.state().orders.is_empty());
    Ok(())
}
