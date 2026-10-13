//! Actual map/book card -> restored approved unfilled order -> first fill -> pinned management.
//! This is an existing-order recovery boundary, not acceptance of a newly approved entry.
use super::super::super::{Fallible, kernel_fixture};
use super::super::management::registry_with_regime;
use crypto_campaign::accounting::CampaignLedger;
use crypto_campaign::reservation::{CampaignBudget, ReservationPolicy};
use crypto_domain::bar::Bar;
use crypto_domain::campaign::CampaignPin;
use crypto_domain::ids::{Digest32, LevelId};
use crypto_domain::level::Grade;
use crypto_domain::level::{LevelEvent, LevelEventKind};
use crypto_domain::num::{Money, Ts};
use crypto_domain::scenario::{CardKind, EntryStage, FirstTargetRef, ScenarioCard, ZoneBand};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::trend::{
    Direction, Hazard, Health, Location, MapBias, MapBiasSource, Maturity, TrendContext,
};
use crypto_map::lsm::LevelTrack;
use crypto_map::lsm::geometry::compute_zone_eps;
use crypto_runtime::dump::book::BarBook;
use crypto_runtime::dump::lsm::{InjectedZone, MapInjection};
use crypto_runtime::kernel::event::StepInputs;
use crypto_runtime::kernel::state::{
    CampaignState, CampaignStepFacts, DecisionState, ManagementMemory, TargetPin,
};
use crypto_runtime::kernel::symbol::SymbolLane;
use crypto_runtime::kernel::{KernelConfig, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_runtime::replay::driver::BookContext;
use crypto_runtime::strategy_registry::RegistryCardSelector;
use crypto_scenario::bundle::expression::{Expression, Fact};
use std::collections::BTreeMap;

use kernel_fixture::{CAMPAIGN, HOUR, MINUTE, SYNTH_START, px};

pub(crate) fn config() -> Fallible<KernelConfig> {
    let mut config = kernel_fixture::synthetic_config()?;
    config.package_registry = registry_with_regime(
        "A",
        true,
        config.config_hash,
        None,
        Some(Expression::Fact(Fact::Always(true))),
    )?;
    config.injections.insert(
        (Symbol::BTC, Tf::H1),
        MapInjection {
            zones: vec![
                InjectedZone {
                    level_id: LevelId(11),
                    lo: px(99.0),
                    hi: px(99.8),
                    grade: Grade::Major,
                    blocking: true,
                },
                InjectedZone {
                    level_id: LevelId(12),
                    lo: px(104.0),
                    hi: px(105.0),
                    grade: Grade::Major,
                    blocking: true,
                },
                InjectedZone {
                    level_id: LevelId(13),
                    lo: px(108.0),
                    hi: px(109.0),
                    grade: Grade::Major,
                    blocking: true,
                },
            ],
            // Contract-vector WITH frame: A's declared alignment remains mandatory.
            // This fixture does not certify the normal-history trend producer.
            trend: Some(TrendContext {
                tf: Tf::H1,
                direction: Direction::Up,
                location: Location {
                    room_up: None,
                    room_down: None,
                    near_major: false,
                },
                health: Health::Healthy,
                maturity: Maturity::Mid,
                hazard: Hazard::Low,
                map_bias: MapBias::Up,
                map_bias_source: MapBiasSource::D1,
                flow: Direction::Up,
            }),
        },
    );
    Ok(config)
}

pub(crate) fn source(book: &BarBook, last: Ts) -> SymbolSource<'_> {
    SymbolSource {
        symbol: Symbol::BTC,
        book,
        history_start: Ts(SYNTH_START - 366 * 24 * HOUR),
        last_close: last,
        context: &EMPTY_CONTEXT,
    }
}

pub(crate) fn bars(fill_minute: i64) -> Fallible<Vec<Bar>> {
    let mut bars = (0..181)
        .map(|i| kernel_fixture::minute_bar(SYNTH_START + i * MINUTE, 100.0, 100.05, 99.95, 100.0))
        .collect::<Fallible<Vec<_>>>()?;
    // The map has exposed the view at H1; its existing LSM emits the real TOUCH here.
    bars[60] = kernel_fixture::minute_bar(SYNTH_START + HOUR, 100.0, 100.05, 99.7, 100.0)?;
    bars[usize::try_from(fill_minute)?] = kernel_fixture::minute_bar(
        SYNTH_START + fill_minute * MINUTE,
        100.0,
        100.05,
        99.75,
        100.0,
    )?;
    Ok(bars)
}

pub(crate) fn actual_card_and_fill_track(
    config: &KernelConfig,
    book: &BarBook,
    prefix: &[Bar],
) -> Fallible<(ScenarioCard, LevelTrack, Vec<LevelEvent>)> {
    actual_card_and_fill_track_for(
        config,
        book,
        prefix,
        CardKind::SB,
        Ts(SYNTH_START + 2 * HOUR),
    )
}

pub(crate) fn actual_card_and_fill_track_for(
    config: &KernelConfig,
    book: &BarBook,
    prefix: &[Bar],
    kind: CardKind,
    card_at: Ts,
) -> Fallible<(ScenarioCard, LevelTrack, Vec<LevelEvent>)> {
    let (card, track, events, _) =
        actual_card_track_and_target(config, book, prefix, kind, card_at)?;
    Ok((card, track, events))
}

/// The recovered order's target is read from the actual map at approval, without future lookup.
pub(crate) fn actual_card_track_and_target(
    config: &KernelConfig,
    book: &BarBook,
    prefix: &[Bar],
    kind: CardKind,
    card_at: Ts,
) -> Fallible<(ScenarioCard, LevelTrack, Vec<LevelEvent>, Option<TargetPin>)> {
    let mut lane = SymbolLane::create(
        config,
        source(book, prefix.last().ok_or("prefix")?.close_time()?),
    )?;
    let caps = BTreeMap::new();
    let mut trace = Vec::new();
    let mut original_card = None;
    let mut original_target = None;
    for bar in prefix {
        let step = kernel_fixture::bar_step(bar)?;
        let at = bar.close_time()?;
        let selector = RegistryCardSelector {
            current: &config.package_registry,
            previous: &config.package_registry,
            observed: &caps,
            previous_observed: &caps,
            barrier: at,
            previous_barrier: Some(Ts(at.0 - MINUTE)),
        };
        let mut inputs = StepInputs::default();
        inputs.bars.insert(
            Symbol::BTC,
            vec![(step.batch.events[0].event_id, bar.clone())],
        );
        let mut out = lane.apply_bars_and_closes(
            &inputs,
            at,
            &BookContext {
                campaigns: &[],
                fills: &[],
                btc: &[],
                packages: &selector,
                late: false,
            },
        )?;
        lane.apply_book(at, &mut out, &[], &[], &[], &selector)?;
        if at == card_at {
            for id in lane.book().read_open_card_ids() {
                let c = lane.book().read_card(id)?.ok_or("card")?;
                if c.card.kind == kind && c.card.touch_id.is_some() {
                    assert!(c.filled.is_empty());
                    assert!(c.card.pin.package.is_some());
                    if let FirstTargetRef::View { view_id } = c.card.targets.t1 {
                        let lanes = lane.lanes();
                        let view = &lanes
                            .iter()
                            .find(|l| l.stf == c.card.scenario_tf)
                            .and_then(|l| l.views)
                            .and_then(|v| v.read_view(view_id))
                            .ok_or("actual approved target view")?
                            .view;
                        original_target = Some(TargetPin {
                            view_id,
                            zone: ZoneBand {
                                lo: view.lo,
                                hi: view.hi,
                            },
                            eps: compute_zone_eps(
                                view.a_s_f64,
                                config.tick,
                                (view.lo, view.hi),
                                &config.policies.lsm,
                            )?,
                        });
                    }
                    original_card = Some(c.card.clone());
                    break;
                }
            }
        }
        if !out.events.is_empty() || !out.funnel.is_empty() || !out.errors.is_empty() {
            trace.push(format!(
                "at={at:?} events={:?} revisions={:?} funnel={:?} errors={:?}",
                out.events, out.revisions, out.funnel, out.errors
            ));
        }
    }
    let card = original_card
        .ok_or_else(|| format!("actual touched {kind:?} card missing; producer trace={trace:?}"))?;
    let lanes = lane.lanes();
    let track = lanes
        .iter()
        .find(|l| l.stf == card.scenario_tf)
        .and_then(|l| l.lsm.read_track(card.view_id))
        .ok_or("first-fill live track")?;
    let events = lane.read_track_events(card.track_id);
    Ok((card, track.clone(), events, original_target))
}

pub(crate) fn actual_card_and_fill_touch(
    config: &KernelConfig,
    book: &BarBook,
    prefix: &[Bar],
) -> Fallible<(ScenarioCard, LevelEvent)> {
    let (card, track, events) = actual_card_and_fill_track(config, book, prefix)?;
    let touch = events
        .into_iter()
        .find(|event| {
            event.kind == LevelEventKind::Touch
                && event.episode_id == track.state.episode_id
                && event.touch_id == track.state.touch_id
        })
        .ok_or("actual first-fill episode TOUCH")?;
    Ok((card, touch))
}

pub(crate) fn warm_book(bars: &[Bar]) -> Fallible<BarBook> {
    warm_book_with_range(bars, 100.1, 99.9)
}

pub(crate) fn warm_book_with_range(bars: &[Bar], high: f64, low: f64) -> Fallible<BarBook> {
    let history = (-366 * 24 * 60..0)
        .map(|i| kernel_fixture::minute_bar(SYNTH_START + i * MINUTE, 100.0, high, low, 100.0))
        .collect::<Fallible<Vec<_>>>()?;
    let all = history.iter().chain(bars).cloned().collect::<Vec<_>>();
    kernel_fixture::synthetic_book(&all)
}

pub(crate) fn restore_order(
    state: &mut DecisionState,
    config: &KernelConfig,
    card: &ScenarioCard,
) -> Fallible<Digest32> {
    restore_stage_order(
        state,
        config,
        card,
        "A",
        &kernel_fixture::RestingOrder {
            stage: EntryStage::Confirmation,
            layer: 1,
            reservation: 1,
            limit: 99.8,
            emergency: card.emergency_px.0 as f64 / 100_000_000.0,
            qty: 100_000_000,
            at: SYNTH_START + 2 * HOUR,
        },
    )
}

pub(crate) fn restore_stage_order(
    state: &mut DecisionState,
    config: &KernelConfig,
    card: &ScenarioCard,
    owner_id: &str,
    order: &kernel_fixture::RestingOrder,
) -> Fallible<Digest32> {
    let geometry = card.pinned_geometry.ok_or("actual TOUCH geometry")?;
    let owner = card
        .pin
        .recipe_versions
        .iter()
        .find(|r| r.recipe_id.0 == owner_id)
        .ok_or("owner")?
        .clone();
    let budget = CampaignBudget::open(
        CAMPAIGN,
        Money(100 * 100_000_000_i128.pow(2)),
        &card.stages,
        ReservationPolicy::INITIAL,
    )?;
    state.authority = kernel_fixture::clear_authority(Ts(order.at))?;
    state.campaigns.insert(
        CAMPAIGN,
        CampaignState {
            margin_sources: None,
            current_management_scenario_revision: card.revision,
            campaign_id: CAMPAIGN,
            card_id: card.card_id,
            symbol: card.symbol,
            side: card.side,
            stf: card.scenario_tf,
            alignment: card.alignment,
            rank: card.rank,
            entry_view: card.view_id,
            pin: CampaignPin {
                entry_recipe: Some(owner),
                package: card.pin.package.clone(),
                card_id: card.card_id,
                card_revision: card.revision,
                map_revision: card.pin.map_revision,
                recipe_versions: card.pin.recipe_versions.clone(),
                policy_version: "v3_initial".into(),
                config_hash: card.pin.config_hash,
                release_bundle_id: Digest32([0; 32]),
            },
            planned: card.stages.clone(),
            r0_plan: budget.r0_plan(),
            budget,
            ledger: CampaignLedger::open(CAMPAIGN, card.side, config.policies.scenario.fees),
            geometry,
            target: None,
            runner_fraction: config.policies.scenario.runner_fraction,
            opened_at: None,
            protection: None,
            unprotected_since: None,
            protection_book: None,
            pending_stop: None,
            thesis: None,
            htf_latch: false,
            stages_filled: Default::default(),
            next_reservation: 2,
            closed: None,
            step_facts: CampaignStepFacts::default(),
            claims: vec![],
            stop_lines: vec![],
            fill_unmanaged: false,
            closure_reported: false,
            mgmt: ManagementMemory {
                leverage: 1,
                ..Default::default()
            },
            card: card.clone(),
        },
    );
    kernel_fixture::rest_stage_order(state, config, order)
}
