//! PYRAMID ② through the one entry path (PLAN I33 C90-02; STRATEGY §6 MGMT-01 R15 · MGMT-03 3-② ·
//! 4 · 5; §8 RISK-00 4; §9 EXEC-00 2): on the synthetic kernel a held long whose card-sTF path
//! makes an impulse, a correction with an internal lower high, a confirmed higher low and then
//! the first close through the LH gets a `PYRAMID` decision, a post-only layer order at
//! `LH + 0.10·A_pin` under the layer cap `add_risk_r × R0_plan` (D-91), the fill books
//! `LayerKind::Pyramid(1)` with the protection line intact and re-armed; under `KILL_ENTRIES`
//! nothing posts.
#[allow(dead_code)]
mod first_trade_fixture;
mod kernel_fixture;
mod kernel_pyramid_owner;

use crypto_campaign::feasibility::{IsolatedPosition, compute_margin_claim};
use crypto_campaign::reservation::ReleaseReason;
use crypto_domain::authority::AuthorityState;
use crypto_domain::bar::Bar;
use crypto_domain::campaign::LayerKind;
use crypto_domain::ids::{LevelId, ReservationId, ViewId};
use crypto_domain::num::{E8, Money, Px, Qty, Ts};
use crypto_domain::scenario::ZoneBand;
use crypto_domain::symbol::Symbol;
use crypto_runtime::chain::{DurableTransition, HashChain};
use crypto_runtime::kernel::commitment;
use crypto_runtime::kernel::state::{DecisionState, TargetPin};
use crypto_runtime::kernel::{Kernel, KernelConfig, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use kernel_fixture::*;

type StepTransitions = Vec<(Ts, Vec<DurableTransition>)>;

fn run_synthetic(
    config: &KernelConfig,
    bars: &[Bar],
    state: DecisionState,
) -> Fallible<(StepTransitions, DecisionState)> {
    run_with_campaign_restore(config, bars, state, false)
}

fn run_with_campaign_restore(
    config: &KernelConfig,
    bars: &[Bar],
    state: DecisionState,
    restore_campaigns: bool,
) -> Fallible<(StepTransitions, DecisionState)> {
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
    let mut out = Vec::new();
    for bar in bars {
        let step = bar_step(bar)?;
        let chained = kernel.step(&step.batch, &step.payloads)?;
        out.push((step.batch.decision_at, chained));
        if restore_campaigns {
            let limits = crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits {
                max_entries: 4096,
                max_string_bytes: 65536,
                protection: crypto_shadow::protection::ProtectionSnapshotLimits {
                    max_pending_minutes: 4096,
                    max_line_history: 4096,
                    max_filled_versions: 4096,
                },
            };
            let bytes = serde_json::to_vec(&kernel.state().capture_snapshot(
                config,
                step.batch.decision_at,
                limits,
            )?)?;
            let restored = DecisionState::restore_snapshot_checked(
                serde_json::from_slice(&bytes)?,
                config,
                step.batch.decision_at,
                limits,
                None,
            )?;
            kernel.restore_state(restored, *kernel.chain(), Some(step.batch.decision_at));
            let books = kernel.capture_books_snapshot(step.batch.decision_at)?;
            kernel.restore_books_snapshot_checked(
                serde_json::from_slice(&serde_json::to_vec(&books)?)?,
                step.batch.decision_at,
                crypto_domain::snapshot::SnapshotLimits {
                    max_entries: 4096,
                    max_string_bytes: 65536,
                },
            )?;
        }
    }
    Ok((out, kernel.state().clone()))
}

#[test]
fn campaign_wire_restore_keeps_actual_pyramid_proof_ratchet_and_fill_identical() -> Fallible<()> {
    let mut config = first_trade_fixture::config()?;
    config.policies.risk = crypto_campaign::policy::CampaignRiskPolicy::v3_initial();
    let initial = pyramid_ready_state(&config)?;
    let bars = path_bars()?;
    let (expected, state) = run_with_campaign_restore(&config, &bars, initial.clone(), false)?;
    let (actual, restored) = run_with_campaign_restore(&config, &bars, initial, true)?;
    assert!(
        find_kind(&expected, "FillObserved", 1).is_some(),
        "positive actual PYRAMID fill"
    );
    assert_eq!(actual, expected);
    assert_eq!(restored.build_summary(), state.build_summary());
    assert_eq!(restored.campaigns[&CAMPAIGN].budget.adds_filled(), 1);
    Ok(())
}

/// Hourly path (open, close, high, low): impulse top 103 (3rd hour), correction with the internal
/// lower high 102.1 (7th), the higher low 100.85 (9th, confirmed at the 11th close, below the LH),
/// the first close through the LH at the 12th, a wick through the resting layer price in the
/// 13th (every pivot has its `k_trail = 2` clearance).
const HOURS: [(f64, f64, f64, f64); 13] = [
    (100.0, 101.0, 101.0, 100.0),
    (101.0, 102.0, 102.0, 101.0),
    (102.0, 102.9, 103.0, 102.0),
    (102.9, 101.5, 102.95, 101.5),
    (101.5, 100.9, 101.6, 100.7),
    (100.9, 101.7, 101.8, 100.9),
    (101.7, 102.0, 102.1, 101.6),
    (102.0, 101.2, 102.05, 101.1),
    (101.2, 100.9, 101.3, 100.85),
    (100.9, 101.4, 101.5, 100.9),
    (101.4, 101.9, 102.0, 101.3),
    (101.9, 102.4, 102.45, 101.8),
    // Closes stay above the resting limit (a post-only bid at the last trade cannot rest); the
    // 30th minute's wick trades through it.
    (102.4, 102.3, 102.45, 101.9),
];

fn path_bars() -> Fallible<Vec<Bar>> {
    let mut bars = Vec::new();
    for (hour, (open, close, high, low)) in HOURS.iter().enumerate() {
        for minute in 0..60 {
            let t = minute as f64 / 59.0;
            let px_open = open + (close - open) * t;
            let px_close = open + (close - open) * ((minute + 1) as f64 / 60.0).min(1.0);
            let (h, l) = if minute == 30 {
                (*high, *low)
            } else {
                (px_open.max(px_close), px_open.min(px_close))
            };
            bars.push(minute_bar(
                SYNTH_START + (hour as i64 * 60 + minute) * MINUTE,
                px_open,
                h.max(px_open.max(px_close)),
                l.min(px_open.min(px_close)),
                px_close,
            )?);
        }
    }
    Ok(bars)
}

/// The fixture long (10 BTC at 100, `E_rt` 98) with its BUILD reservation completed and the
/// management target T = the view `LevelId(12)` at `[110, 111]`.
fn pyramid_ready_state(config: &KernelConfig) -> Fallible<DecisionState> {
    let mut state = long_campaign_state(
        config,
        &LongCampaign {
            entry: 100.0,
            qty: 10 * E8,
            e_rt: 98.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    let campaign = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    campaign
        .budget
        .release(ReservationId(1), ReleaseReason::Completed)?;
    campaign.target = Some(TargetPin {
        view_id: ViewId {
            level_id: LevelId(12),
            sub_index: 0,
        },
        zone: ZoneBand {
            lo: px(110.0),
            hi: px(111.0),
        },
        eps: px(0.25),
    });
    kernel_pyramid_owner::bind_reference_owner(&mut state, config)?;
    Ok(state)
}

fn find_kind<'r>(
    run: &'r StepTransitions,
    kind: &str,
    layer: i64,
) -> Option<(Ts, &'r DurableTransition)> {
    run.iter().find_map(|(at, transitions)| {
        transitions
            .iter()
            .find(|t| {
                format!("{:?}", t.kind) == kind && t.payload["layer_kind"]["PYRAMID"] == layer
            })
            .map(|t| (*at, t))
    })
}

#[test]
fn pullback_resume_posts_a_pyramid_layer_under_the_layer_cap_and_the_fill_books_it_protected()
-> Fallible<()> {
    let mut config = first_trade_fixture::config()?;
    config.policies.risk = crypto_campaign::policy::CampaignRiskPolicy::v3_initial();
    let state = pyramid_ready_state(&config)?;
    let held_source = state.campaigns[&CAMPAIGN]
        .margin_sources
        .as_ref()
        .and_then(|book| book.sources.get(&ReservationId(1)))
        .copied()
        .ok_or("original held grant")?;
    let (run, after) = run_synthetic(&config, &path_bars()?, state)?;
    let r15 = run
        .iter()
        .flat_map(|(at, t)| t.iter().map(move |t| (*at, t)))
        .find(|(_, t)| format!("{:?}", t.kind) == "ManageIntent" && t.payload["rule"] == "R15")
        .ok_or("an R15 PYRAMID decision")?;
    assert_eq!(
        r15.0,
        Ts(SYNTH_START + 12 * HOUR),
        "the first close through the LH"
    );
    let (posted_at, order) = find_kind(&run, "OrderIntent", 1).ok_or("a PYRAMID(1) order")?;
    assert_eq!(posted_at, Ts(SYNTH_START + 12 * HOUR));
    assert_eq!(order.payload["stage"], serde_json::Value::Null);
    assert_eq!(
        order.payload["limit_e8"],
        px(102.2).0,
        "LH + 0.10·A_pin, post-only"
    );
    // The higher low confirmed at the 11th close ratcheted `S_close` and with it `E_rt` (MGMT-05),
    // so the layer carries the current, tighter line — never the opening 98.
    let e_rt_at_post = order.payload["emergency_e8"].as_i64().ok_or("emergency")?;
    assert!(
        e_rt_at_post > px(98.0).0,
        "E_rt ratcheted above the opening line"
    );
    assert_eq!(
        order.payload["time_box_end_us"],
        SYNTH_START + 13 * HOUR,
        "PYRAMID ② time box = 1 sTF bar"
    );
    let (_, reserved) = find_kind(&run, "CapitalReserved", 1)
        .or_else(|| {
            run.iter().find_map(|(at, t)| {
                t.iter()
                    .find(|t| {
                        format!("{:?}", t.kind) == "CapitalReserved"
                            && t.payload["kind"]["PYRAMID"] == 1
                    })
                    .map(|t| (*at, t))
            })
        })
        .ok_or("a PYRAMID(1) reservation")?;
    let reserved_qty = reserved.payload["qty_e8"].as_i64().ok_or("qty")?;
    assert!(reserved_qty > 0);
    let (filled_at, fill) = find_kind(&run, "FillObserved", 1).ok_or("a PYRAMID(1) fill")?;
    assert!(filled_at > posted_at && filled_at <= Ts(SYNTH_START + 13 * HOUR));
    assert_eq!(fill.payload["cause"], "PYRAMID");
    assert_eq!(fill.payload["qty_e8"], reserved_qty);
    let campaign = after.campaigns.get(&CAMPAIGN).ok_or("campaign")?;
    assert_eq!(campaign.budget.adds_filled(), 1);
    let risk = campaign.budget.pyramid_risk(1);
    let cap = campaign.budget.pyramid_layer_cap(1)?;
    assert!(
        risk.0 > 0 && risk <= cap,
        "layer risk {risk:?} within the cap {cap:?}"
    );
    // D-91 (engine v64): the layer cap base is the campaign's fixed `R0_plan`, not `R_filled`.
    assert_eq!(
        cap,
        campaign.budget.r0_plan().mul_rate(
            crypto_domain::num::Rate(50_000_000),
            crypto_domain::num::Rounding::Floor
        )?,
        "cap = add_risk_r 0.5 × R0_plan"
    );
    assert_eq!(campaign.inventory(), Qty(10 * E8 + reserved_qty));
    let protection = campaign.protection.ok_or("protection")?;
    assert!(
        protection.realtime_stop.px.0 >= e_rt_at_post,
        "E_rt never retreats after the add ({:?} vs {e_rt_at_post})",
        protection.realtime_stop.px
    );
    assert!(
        after.debt.debt(CAMPAIGN)?.is_none(),
        "re-armed after the fill"
    );
    assert!(campaign.is_open());
    let sources = campaign.margin_sources.as_ref().ok_or("margin sources")?;
    assert_eq!(sources.sources.get(&ReservationId(1)), Some(&held_source));
    let add_source = sources
        .sources
        .values()
        .find(|source| source.kind == LayerKind::Pyramid(1))
        .ok_or("original ADD grant")?;
    assert_eq!(add_source.target_qty, Qty(reserved_qty));
    assert_eq!(add_source.limit_px, px(102.2));
    assert_eq!(add_source.emergency_px, Px(e_rt_at_post));
    assert_ne!(
        add_source.leverage, held_source.leverage,
        "the new joint approval cannot replace the original held L*"
    );
    assert_eq!(
        add_source.claim(),
        compute_margin_claim(
            &IsolatedPosition {
                side: campaign.side,
                qty: Qty(reserved_qty),
                cost: Money::notional(px(102.2), Qty(reserved_qty)),
            },
            add_source.leverage,
            Px(e_rt_at_post),
            campaign.ledger.fee_schedule(),
        )?,
        "the ADD source must claim only the newly reserved leg"
    );
    let fill_px = Px(fill.payload["px_e8"]
        .as_i64()
        .ok_or("actual ADD fill price")?);
    let current_emergency = protection.realtime_stop.px;
    let expected_held = compute_margin_claim(
        &IsolatedPosition {
            side: campaign.side,
            qty: Qty(10 * E8),
            cost: Money::notional(px(100.0), Qty(10 * E8)),
        },
        held_source.leverage,
        current_emergency,
        campaign.ledger.fee_schedule(),
    )?;
    let expected_add = compute_margin_claim(
        &IsolatedPosition {
            side: campaign.side,
            qty: Qty(reserved_qty),
            cost: Money::notional(fill_px, Qty(reserved_qty)),
        },
        add_source.leverage,
        current_emergency,
        campaign.ledger.fee_schedule(),
    )?;
    assert_eq!(campaign.claims, vec![expected_held, expected_add]);
    assert_eq!(commitment::validate_sources(campaign), Ok(()));
    assert_eq!(
        commitment::refusal(campaign),
        None,
        "the actual first ADD must not block subsequent increases with a source mismatch"
    );
    Ok(())
}

#[test]
fn kill_entries_leaves_the_pyramid_unposted() -> Fallible<()> {
    let mut config = first_trade_fixture::config()?;
    config.policies.risk = crypto_campaign::policy::CampaignRiskPolicy::v3_initial();
    let mut state = pyramid_ready_state(&config)?;
    state.authority = AuthorityState::genesis(Ts(SYNTH_START));
    let (run, after) = run_synthetic(&config, &path_bars()?, state)?;
    assert!(
        find_kind(&run, "OrderIntent", 1).is_none(),
        "no PYRAMID order under KILL_ENTRIES"
    );
    assert!(
        !run.iter().any(|(_, t)| t
            .iter()
            .any(|t| format!("{:?}", t.kind) == "CapitalReserved")),
        "no reservation"
    );
    let campaign = after.campaigns.get(&CAMPAIGN).ok_or("campaign")?;
    assert_eq!(campaign.budget.adds_filled(), 0);
    assert_eq!(campaign.inventory(), Qty(10 * E8));
    assert!(campaign.is_open(), "KILL_ENTRIES blocks increases only");
    Ok(())
}
