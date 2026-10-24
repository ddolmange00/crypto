//! Engine v64 side slot (STRATEGY D-86, replacing D-58 ①) on the synthetic kernel fixture, the
//! pattern of `kernel_v61_slot.rs`: the slot predicate (①–④ of the design row, `SYMBOL_SIDE_OPEN`
//! unchanged) is called as the kernel's trigger and approval call it, on kernel-fixture states;
//! the sibling joint liquidation line (⑤ approval, ⑥ fill and tick) runs through the kernel's
//! minute fills on placed waiting campaigns and through the pure functions the kernel calls.
//! A full card → trigger → approval run needs a package history (and the lake) the synthetic
//! fixture does not build.
//!
//! Numbers (BTC MMR 0.4 %, `risk.max_leverage` 10, `A_pin` 1.0 → liquidation buffer ≈ 0.5): a 1H
//! long resting at 100 with E 92 granted L* 10 liquidates near 90.4, beyond E; a deep 4H sibling
//! at 95 with E 85 granted L* 5 liquidates near 76.3, beyond E; together (average 97.5) at the
//! higher L* 10 the joint liquidates near 88.1 — before the outer E 85. Each alone passes, the pair
//! does not: the case the v63 slot hid (design §1 C1 1-3).
mod kernel_fixture;

use std::collections::{BTreeMap, BTreeSet};

use crypto_campaign::accounting::CampaignLedger;
use crypto_campaign::feasibility::{IsolatedPosition, MaintenanceTerms, liq_feasible};
use crypto_campaign::reservation::{CampaignBudget, ReservationPolicy};
use crypto_domain::authority::{AuthorityState, AuthorityStateFields, KillMode};
use crypto_domain::bar::Bar;
use crypto_domain::ids::{CampaignId, CardId, Digest32, LevelId, ViewId};
use crypto_domain::level::{EpisodeGeom, EpisodeGeomFields, StructuralRole};
use crypto_domain::num::{E8, Money, Px, Qty, Ts};
use crypto_domain::scenario::{CardVariant, EntryStage, ScenarioCard, ZoneBand};
use crypto_domain::symbol::{Side, Symbol};
use crypto_runtime::chain::HashChain;
use crypto_runtime::kernel::campaign::siblings::{
    JointLeg, is_side_joint_admissible, read_working_legs, select_sibling_cancels,
};
use crypto_runtime::kernel::commitment::GrantedMarginBook;
use crypto_runtime::kernel::level_ban::{
    NewCampaign, SideClaim, SideClaims, assess_new_campaign, compute_pending_risk_cap,
};
use crypto_runtime::kernel::state::DecisionState;
use crypto_runtime::kernel::{Kernel, KernelConfig, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_scenario::trigger::SideSlotPolicy;
use kernel_fixture::*;

/// The fixture config with the D-86 slot on (§12 initial values).
fn v64_config() -> Fallible<KernelConfig> {
    let mut config = synthetic_config()?;
    config.policies.entry.side_slot = Some(SideSlotPolicy::V64);
    config.policies.entry.broken_level_ban = true;
    Ok(config)
}

/// One USDT as `Money` (e16).
fn usdt(units: i128) -> Money {
    Money(units * i128::from(E8) * i128::from(E8))
}

/// D-86 ③ cap at the §12 Equity 10,000 USDT and `risk.r_fraction` 1 %: 4 R = 400 USDT.
fn cap() -> Fallible<Money> {
    let config = v64_config()?;
    Ok(compute_pending_risk_cap(
        &SideSlotPolicy::V64,
        usdt(10_000),
        config.policies.risk.r_fraction,
    )?)
}

fn zone(lo: f64, hi: f64) -> ZoneBand {
    ZoneBand {
        lo: px(lo),
        hi: px(hi),
    }
}

/// A waiting (never filled) BTC campaign with one resting CONFIRMATION leg.
#[derive(Clone, Copy)]
struct Sibling {
    id: u64,
    side: Side,
    zone: (f64, f64),
    limit: f64,
    emergency: f64,
    qty: i64,
    leverage: u32,
    /// `R0_plan` in USDT.
    r0: i128,
}

/// The 1H long near the market (E 92, L* 10) and the deep 4H long (E 85, L* 5): each alone
/// liquidation-feasible, jointly not (module docs).
const NEAR: Sibling = Sibling {
    id: 21,
    side: Side::Long,
    zone: (99.5, 100.0),
    limit: 100.0,
    emergency: 92.0,
    qty: 1_000_000,
    leverage: 10,
    r0: 100,
};
const DEEP: Sibling = Sibling {
    id: 22,
    side: Side::Long,
    zone: (94.5, 95.0),
    limit: 95.0,
    emergency: 85.0,
    qty: 1_000_000,
    leverage: 5,
    r0: 100,
};

/// Places `s` as a waiting campaign (no fill, no protection) with its leg resting; the order key.
fn place_sibling(
    state: &mut DecisionState,
    config: &KernelConfig,
    s: Sibling,
) -> Fallible<Digest32> {
    let mut template = long_campaign_state(config, &open_long())?;
    let mut c = template.campaigns.remove(&CAMPAIGN).ok_or("template")?;
    let id = CampaignId(s.id);
    let (lo, hi) = s.zone;
    let geometry = EpisodeGeom::try_from(EpisodeGeomFields {
        lo: px(lo),
        hi: px(hi),
        mid: px((lo + hi) / 2.0),
        eps: px(0.25),
        a_f64: 1.0,
    })?;
    let mut card = c.card.clone().into_fields();
    card.card_id = CardId(s.id);
    card.side = s.side;
    let (variant, role, thesis) = match s.side {
        Side::Long => (CardVariant::SbR, StructuralRole::Support, s.emergency + 0.5),
        Side::Short => (
            CardVariant::RfR,
            StructuralRole::Resistance,
            s.emergency - 0.5,
        ),
    };
    card.variant = variant;
    card.kind = variant.kind();
    card.structural_role = role;
    card.anchor_zone = zone(lo, hi);
    card.pinned_geometry = None;
    card.touch_id = None;
    card.view_id = ViewId {
        level_id: LevelId(s.id),
        sub_index: 0,
    };
    card.thesis_px = px(thesis);
    card.emergency_px = px(s.emergency);
    card.pin.emergency_px = px(s.emergency);
    c.card = ScenarioCard::try_from(card)?;
    c.campaign_id = id;
    c.card_id = CardId(s.id);
    c.pin.card_id = CardId(s.id);
    c.side = s.side;
    c.entry_view = c.card.view_id;
    c.geometry = geometry;
    c.r0_plan = usdt(s.r0);
    c.budget = CampaignBudget::open(
        id,
        c.r0_plan,
        &[EntryStage::Confirmation],
        ReservationPolicy::INITIAL,
    )?;
    c.ledger = CampaignLedger::open(id, s.side, config.policies.scenario.fees);
    c.opened_at = None;
    c.protection = None;
    c.protection_book = None;
    c.stages_filled = BTreeSet::new();
    c.claims = Vec::new();
    c.margin_sources = Some(GrantedMarginBook::new(config.policies.margin_source_limit)?);
    c.mgmt.leverage = s.leverage;
    c.target = None;
    state.campaigns.insert(id, c);
    rest_campaign_stage_order_with(
        state,
        config,
        id,
        &RestingOrder {
            stage: EntryStage::Confirmation,
            layer: 1,
            reservation: 1,
            limit: s.limit,
            emergency: s.emergency,
            qty: s.qty,
            at: SYNTH_START,
        },
        s.leverage,
    )
}

/// A clear-authority decision state with no campaign.
fn empty_state() -> Fallible<DecisionState> {
    let mut state = DecisionState::genesis(Ts(SYNTH_START));
    state.authority = clear_authority(Ts(SYNTH_START))?;
    Ok(state)
}

/// The fixture's filled long BTC campaign (card 14, zone [98.2, 99.2], E_rt `e_rt`).
fn open_long() -> LongCampaign {
    LongCampaign {
        entry: 100.2,
        qty: 1_000_000,
        e_rt: 92.0,
        s_close: None,
        first_minute: SYNTH_START,
    }
}

fn new_long(id: u64, lo: f64, hi: f64, r0: Option<i128>) -> NewCampaign {
    NewCampaign {
        campaign_id: CampaignId(id),
        symbol: Symbol::BTC,
        side: Side::Long,
        level_id: LevelId(id),
        zone: zone(lo, hi),
        r0_plan: r0.map(usdt),
    }
}

/// What a kernel run left: the state, the funnel stage reasons, the chain head.
struct Run {
    state: DecisionState,
    reasons: BTreeMap<(String, String), u64>,
    head: String,
    /// `cause` of every `ShadowOrderCanceled`, in ledger order.
    canceled: Vec<String>,
}

fn run(config: &KernelConfig, bars: &[Bar], state: DecisionState) -> Fallible<Run> {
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
    let mut canceled = Vec::new();
    for bar in bars {
        let step = bar_step(bar)?;
        for t in kernel.step(&step.batch, &step.payloads)? {
            if format!("{:?}", t.kind) == "ShadowOrderCanceled" {
                canceled.push(t.payload["cause"].as_str().unwrap_or_default().to_string());
            }
        }
    }
    Ok(Run {
        state: kernel.state().clone(),
        reasons: kernel.funnel().stage_reasons().clone(),
        head: kernel.chain().head().to_hex(),
        canceled,
    })
}

fn reason(run: &Run, stage: &str, code: &str) -> u64 {
    run.reasons
        .get(&(stage.to_string(), code.to_string()))
        .copied()
        .unwrap_or(0)
}

fn inventory(state: &DecisionState, s: Sibling) -> Qty {
    state
        .campaigns
        .get(&CampaignId(s.id))
        .map_or(Qty(0), |c| c.inventory())
}

/// One minute whose low (94.5) trades through both long limits (100 and 95) and stays above every
/// emergency line.
fn through_both() -> Fallible<Vec<Bar>> {
    Ok(vec![minute_bar(SYNTH_START, 100.3, 100.4, 94.5, 99.0)?])
}

/// The liquidation predicates the fixture numbers rest on (module docs), with the kernel's own
/// primitive: the reachability of ⑥ is shown on these numbers, not assumed.
#[test]
fn d86_fixture_numbers_each_feasible_alone_and_jointly_not() -> Fallible<()> {
    let config = v64_config()?;
    let spec = config.specs.get(&Symbol::BTC).ok_or("spec")?;
    let terms = MaintenanceTerms::from(spec);
    let buffer = px(0.5);
    let position = |legs: &[(f64, i64)]| IsolatedPosition {
        side: Side::Long,
        qty: Qty(legs.iter().map(|(_, q)| q).sum()),
        cost: Money(
            legs.iter()
                .map(|(p, q)| Money::notional(px(*p), Qty(*q)).0)
                .sum(),
        ),
    };
    let near = position(&[(NEAR.limit, NEAR.qty)]);
    let deep = position(&[(DEEP.limit, DEEP.qty)]);
    let both = position(&[(NEAR.limit, NEAR.qty), (DEEP.limit, DEEP.qty)]);
    assert!(liq_feasible(
        &near,
        NEAR.leverage,
        &terms,
        px(NEAR.emergency),
        buffer
    )?);
    assert!(liq_feasible(
        &deep,
        DEEP.leverage,
        &terms,
        px(DEEP.emergency),
        buffer
    )?);
    assert!(!liq_feasible(
        &both,
        NEAR.leverage,
        &terms,
        px(DEEP.emergency),
        buffer
    )?);
    // A shallower deep sibling (E 92) is jointly feasible: the control of the kernel cases below.
    assert!(liq_feasible(
        &both,
        NEAR.leverage,
        &terms,
        px(92.0),
        buffer
    )?);
    Ok(())
}

/// ① two same-side waiting campaigns with disjoint zones are both admitted (a third too), and
/// several legs of one new campaign claim once; the trigger-stage call (no R0 yet) skips ③.
#[test]
fn d86_1_disjoint_same_side_campaigns_wait_together() -> Fallible<()> {
    let config = v64_config()?;
    let policy = &config.policies.entry;
    let cap = Some(cap()?);
    let mut state = empty_state()?;
    let none = SideClaims::new();
    assert_eq!(
        assess_new_campaign(
            &state,
            policy,
            new_long(30, 99.5, 100.0, Some(100)),
            &none,
            cap
        ),
        None
    );
    place_sibling(&mut state, &config, NEAR)?;
    assert_eq!(
        assess_new_campaign(
            &state,
            policy,
            new_long(30, 96.0, 96.5, Some(100)),
            &none,
            cap
        ),
        None,
        "a second waiting sibling"
    );
    place_sibling(&mut state, &config, DEEP)?;
    assert_eq!(
        assess_new_campaign(
            &state,
            policy,
            new_long(30, 97.0, 97.5, Some(100)),
            &none,
            cap
        ),
        None,
        "a third waiting sibling (max_unfilled 3)"
    );
    // The claim of the new campaign's own earlier leg in this step does not count against it.
    let own: SideClaims = BTreeMap::from([(
        (Symbol::BTC, Side::Long),
        BTreeMap::from([(
            CampaignId(30),
            SideClaim {
                r0_plan: usdt(100),
                zone: zone(97.0, 97.5),
            },
        )]),
    )]);
    assert_eq!(
        assess_new_campaign(
            &state,
            policy,
            new_long(30, 97.0, 97.5, Some(100)),
            &own,
            cap
        ),
        None
    );
    Ok(())
}

/// ② the fourth waiting campaign of a side is `SIDE_UNFILLED_CAP` (two in the state, one claimed
/// earlier in the step); the other side is untouched.
#[test]
fn d86_2_fourth_waiting_campaign_is_side_unfilled_cap() -> Fallible<()> {
    let config = v64_config()?;
    let policy = &config.policies.entry;
    let cap = Some(cap()?);
    let mut state = empty_state()?;
    place_sibling(&mut state, &config, NEAR)?;
    place_sibling(&mut state, &config, DEEP)?;
    let claimed: SideClaims = BTreeMap::from([(
        (Symbol::BTC, Side::Long),
        BTreeMap::from([(
            CampaignId(23),
            SideClaim {
                r0_plan: usdt(100),
                zone: zone(97.0, 97.5),
            },
        )]),
    )]);
    assert_eq!(
        assess_new_campaign(
            &state,
            policy,
            new_long(30, 90.0, 90.5, Some(100)),
            &claimed,
            cap
        ),
        Some("SIDE_UNFILLED_CAP")
    );
    assert_eq!(
        assess_new_campaign(
            &state,
            policy,
            new_long(30, 90.0, 90.5, None),
            &claimed,
            None
        ),
        Some("SIDE_UNFILLED_CAP"),
        "the trigger-stage call refuses it too"
    );
    let mut short = new_long(30, 99.5, 100.0, Some(100));
    short.side = Side::Short;
    assert_eq!(
        assess_new_campaign(&state, policy, short, &claimed, cap),
        None
    );
    Ok(())
}

/// ③ two top-tier (×3) waiting campaigns exceed 4 R: `SIDE_PENDING_RISK_CAP`; a base one beside a
/// top-tier one fits exactly (sum = cap); the trigger stage (R0 unknown) defers ③.
#[test]
fn d86_3_two_top_tier_campaigns_exceed_the_pending_risk_cap() -> Fallible<()> {
    let config = v64_config()?;
    let policy = &config.policies.entry;
    let cap = cap()?;
    assert_eq!(cap, usdt(400));
    let mut state = empty_state()?;
    place_sibling(&mut state, &config, Sibling { r0: 300, ..NEAR })?;
    let none = SideClaims::new();
    assert_eq!(
        assess_new_campaign(
            &state,
            policy,
            new_long(30, 96.0, 96.5, Some(300)),
            &none,
            Some(cap)
        ),
        Some("SIDE_PENDING_RISK_CAP")
    );
    assert_eq!(
        assess_new_campaign(
            &state,
            policy,
            new_long(30, 96.0, 96.5, Some(100)),
            &none,
            Some(cap)
        ),
        None,
        "300 + 100 = 4 R is within the cap"
    );
    assert_eq!(
        assess_new_campaign(&state, policy, new_long(30, 96.0, 96.5, None), &none, None),
        None,
        "trigger stage: R0_plan unknown, ③ waits for the approval"
    );
    Ok(())
}

/// ④ a new card whose fixed zone overlaps a waiting sibling's (a shared edge too) is
/// `SIDE_ZONE_OVERLAP`; the opposite side's zone is not compared.
#[test]
fn d86_4_overlapping_zone_is_side_zone_overlap() -> Fallible<()> {
    let config = v64_config()?;
    let policy = &config.policies.entry;
    let cap = Some(cap()?);
    let mut state = empty_state()?;
    place_sibling(&mut state, &config, NEAR)?;
    let none = SideClaims::new();
    for (lo, hi) in [(99.8, 100.5), (99.0, 99.5), (99.6, 99.7)] {
        assert_eq!(
            assess_new_campaign(&state, policy, new_long(30, lo, hi, Some(100)), &none, cap),
            Some("SIDE_ZONE_OVERLAP"),
            "[{lo}, {hi}] against [99.5, 100]"
        );
    }
    let mut short = new_long(30, 99.6, 99.7, Some(100));
    short.side = Side::Short;
    assert_eq!(assess_new_campaign(&state, policy, short, &none, cap), None);
    let mut arm = *policy;
    arm.side_slot = Some(SideSlotPolicy {
        zone_disjoint: false,
        ..SideSlotPolicy::V64
    });
    assert_eq!(
        assess_new_campaign(
            &state,
            &arm,
            new_long(30, 99.6, 99.7, Some(100)),
            &none,
            cap
        ),
        None
    );
    Ok(())
}

/// ⑤ (predicate) once a campaign of the side has filled, a NEW one is `SYMBOL_SIDE_OPEN` as in v63
/// — beside a waiting sibling too; that campaign's own next stage passes.
#[test]
fn d86_5_inventory_held_keeps_symbol_side_open() -> Fallible<()> {
    let config = v64_config()?;
    let policy = &config.policies.entry;
    let cap = Some(cap()?);
    let mut state = long_campaign_state(&config, &open_long())?;
    let none = SideClaims::new();
    assert_eq!(
        assess_new_campaign(
            &state,
            policy,
            new_long(30, 90.0, 90.5, Some(100)),
            &none,
            cap
        ),
        Some("SYMBOL_SIDE_OPEN")
    );
    place_sibling(&mut state, &config, DEEP)?;
    assert_eq!(
        assess_new_campaign(
            &state,
            policy,
            new_long(30, 90.0, 90.5, Some(100)),
            &none,
            cap
        ),
        Some("SYMBOL_SIDE_OPEN")
    );
    // S2-5: invariant of the slot policy (the v59 arm without a slot too).
    let mut arm = *policy;
    arm.side_slot = None;
    assert_eq!(
        assess_new_campaign(
            &state,
            &arm,
            new_long(30, 90.0, 90.5, Some(100)),
            &none,
            cap
        ),
        Some("SYMBOL_SIDE_OPEN")
    );
    assert_eq!(
        assess_new_campaign(
            &state,
            policy,
            new_long(CAMPAIGN.0, 98.2, 99.2, Some(100)),
            &none,
            cap
        ),
        None
    );
    Ok(())
}

/// ⑤ (allocation joint line) a candidate beside a waiting sibling is admitted only if the joint
/// with the sibling's whole resting leg is feasible at the highest granted L*: the deep candidate
/// next to the resting near leg is refused, alone it passes, a shallow one passes; a joint of one
/// campaign keeps the v63 existence check.
#[test]
fn d86_5_allocation_joint_counts_sibling_resting_legs() -> Fallible<()> {
    let config = v64_config()?;
    let mut state = empty_state()?;
    place_sibling(&mut state, &config, NEAR)?;
    let resting = read_working_legs(&state, Symbol::BTC, Side::Long, &BTreeSet::new())
        .map_err(|_| "working legs")?;
    assert_eq!(resting.len(), 1);
    let candidate = |emergency: f64, campaign: u64| JointLeg {
        campaign_id: CampaignId(campaign),
        qty: Qty(DEEP.qty),
        cost: Money::notional(px(DEEP.limit), Qty(DEEP.qty)),
        emergency: px(emergency),
        leverage: DEEP.leverage,
    };
    let facts = (Px(1), 1.0);
    let joint = |extra: JointLeg| {
        let mut legs = resting.clone();
        legs.push(extra);
        is_side_joint_admissible(&config, Symbol::BTC, Side::Long, &legs, facts)
    };
    assert!(
        !joint(candidate(DEEP.emergency, DEEP.id)),
        "deep sibling refused"
    );
    assert!(joint(candidate(92.0, DEEP.id)), "shallow sibling admitted");
    assert!(is_side_joint_admissible(
        &config,
        Symbol::BTC,
        Side::Long,
        &[candidate(DEEP.emergency, DEEP.id)],
        facts
    ));
    assert!(
        joint(candidate(DEEP.emergency, NEAR.id)),
        "the same legs as one campaign: v63 check (some L feasible)"
    );
    Ok(())
}

/// ⑥ two waiting siblings reached in the same minute: the first fill books, the second leg does
/// not fill on the joint line (`fill:SIBLING_LIQ_INFEASIBLE`); a jointly feasible pair on a
/// narrower minute fills both. Which sibling fills first is the order-key order; exactly one holds
/// inventory.
#[test]
fn d86_6_same_minute_siblings_recertified_on_the_joint_line() -> Fallible<()> {
    let config = v64_config()?;
    let mut state = empty_state()?;
    place_sibling(&mut state, &config, NEAR)?;
    place_sibling(&mut state, &config, DEEP)?;
    let out = run(&config, &through_both()?, state)?;
    let filled = [NEAR, DEEP]
        .iter()
        .filter(|s| inventory(&out.state, **s).0 > 0)
        .count();
    assert_eq!(filled, 1, "exactly one sibling holds inventory");
    assert_eq!(reason(&out, "fill", "SIBLING_LIQ_INFEASIBLE"), 1);
    // Control: E 96 under both, a 1.4 range minute (buffer 1.4 + 0.5): the joint at L* 10
    // (average 99.6, liquidation ≈ 90.0) clears E by more than the buffer — both fill.
    let first = Sibling {
        emergency: 96.0,
        ..NEAR
    };
    let second = Sibling {
        zone: (98.7, 99.2),
        limit: 99.2,
        emergency: 96.0,
        leverage: 10,
        ..DEEP
    };
    let mut control = empty_state()?;
    place_sibling(&mut control, &config, first)?;
    place_sibling(&mut control, &config, second)?;
    let bars = vec![minute_bar(SYNTH_START, 100.3, 100.4, 99.0, 99.9)?];
    let out = run(&config, &bars, control)?;
    assert!(inventory(&out.state, first).0 > 0 && inventory(&out.state, second).0 > 0);
    assert_eq!(reason(&out, "fill", "SIBLING_LIQ_INFEASIBLE"), 0);
    Ok(())
}

/// S1 (2026-10-21 safety review): the fill gate's stress slip is the evaluated minute's own range,
/// never a fallback. The synthetic lane has no book (no spread), where a cost-statistics slip fell
/// back to one tick: with E 90 under the deep sibling the pair passes at a one-tick buffer but not
/// at the minute's 5.9 range, and the second leg is blocked. The same run gives the same verdict.
#[test]
fn d86_6_missing_spread_never_shrinks_the_fill_gate_buffer() -> Fallible<()> {
    let config = v64_config()?;
    let spec = config.specs.get(&Symbol::BTC).ok_or("spec")?;
    let deep = Sibling {
        emergency: 90.0,
        ..DEEP
    };
    let both = IsolatedPosition {
        side: Side::Long,
        qty: Qty(NEAR.qty + deep.qty),
        cost: Money(
            Money::notional(px(NEAR.limit), Qty(NEAR.qty)).0
                + Money::notional(px(deep.limit), Qty(deep.qty)).0,
        ),
    };
    let terms = MaintenanceTerms::from(spec);
    let tick_buffer = Px(px(0.5).0 + spec.tick.0);
    let range_buffer = Px(px(0.5).0 + px(100.4 - 94.5).0);
    assert!(liq_feasible(
        &both,
        NEAR.leverage,
        &terms,
        px(90.0),
        tick_buffer
    )?);
    assert!(!liq_feasible(
        &both,
        NEAR.leverage,
        &terms,
        px(90.0),
        range_buffer
    )?);
    let build = || -> Fallible<DecisionState> {
        let mut state = empty_state()?;
        place_sibling(&mut state, &config, NEAR)?;
        place_sibling(&mut state, &config, deep)?;
        Ok(state)
    };
    let out = run(&config, &through_both()?, build()?)?;
    let filled = [NEAR, deep]
        .iter()
        .filter(|s| inventory(&out.state, **s).0 > 0)
        .count();
    assert_eq!(filled, 1);
    assert_eq!(reason(&out, "fill", "SIBLING_LIQ_INFEASIBLE"), 1);
    let again = run(&config, &through_both()?, build()?)?;
    assert_eq!(out.head, again.head);
    Ok(())
}

/// ⑥ ⑨ the order-tick re-certification after a fill (S2-4 survivor rule): legs are visited newest
/// campaign first (card creation, then campaign id) and the newest is cancelled first, so an older
/// sibling that fits beside the filled campaign is kept; a missing slip input selects every
/// sibling leg (fail-closed); the same state gives the same selection.
#[test]
fn d86_6_9_tick_recertification_cancels_the_newest_sibling_first() -> Fallible<()> {
    let config = v64_config()?;
    let slip = |_| Some(Px(1));
    let mut state = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            e_rt: NEAR.emergency,
            ..open_long()
        },
    )?;
    state
        .campaigns
        .get_mut(&CAMPAIGN)
        .ok_or("campaign")?
        .mgmt
        .leverage = NEAR.leverage;
    let deep = place_sibling(&mut state, &config, DEEP)?;
    assert_eq!(
        select_sibling_cancels(&state, &config, slip),
        BTreeSet::from([deep])
    );
    // A shallow sibling (E 92, L* 10) fits beside the filled one, not beside both.
    let shallow = Sibling {
        id: 20,
        zone: (96.5, 97.0),
        limit: 97.0,
        emergency: 92.0,
        leverage: 10,
        ..DEEP
    };
    // Older than the deep one (campaign 20 < 22, same card time): the deep one goes, it stays.
    let mut older = state.clone();
    place_sibling(&mut older, &config, shallow)?;
    assert_eq!(
        select_sibling_cancels(&older, &config, slip),
        BTreeSet::from([deep])
    );
    assert_eq!(
        select_sibling_cancels(&older.clone(), &config, slip),
        BTreeSet::from([deep])
    );
    // Newer than the deep one (campaign 23): it is visited first and cancelled, then the deep one.
    let mut newer = state.clone();
    let newest = place_sibling(&mut newer, &config, Sibling { id: 23, ..shallow })?;
    assert_eq!(
        select_sibling_cancels(&newer, &config, slip),
        BTreeSet::from([deep, newest])
    );
    // No deterministic slip input → every sibling leg is selected.
    assert_eq!(select_sibling_cancels(&older, &config, |_| None).len(), 2);
    // Without the filled campaign nothing is re-certified (siblings only wait).
    let mut waiting = older.clone();
    waiting.campaigns.remove(&CAMPAIGN);
    assert!(select_sibling_cancels(&waiting, &config, slip).is_empty());
    Ok(())
}

/// ⑦ a long and a short wait on BTC at once (the slot is per side); the bar reaches both, the side
/// it reaches first fills and the other does not (`OPPOSITE_INVENTORY_NO_FILL`, one-way account).
#[test]
fn d86_7_opposite_side_siblings_first_fill_wins() -> Fallible<()> {
    let config = v64_config()?;
    let mut state = empty_state()?;
    place_sibling(&mut state, &config, NEAR)?;
    let short = Sibling {
        id: 31,
        side: Side::Short,
        zone: (100.5, 101.0),
        limit: 100.5,
        emergency: 108.0,
        ..NEAR
    };
    let none = SideClaims::new();
    let mut new_short = new_long(31, 100.5, 101.0, Some(100));
    new_short.side = Side::Short;
    assert_eq!(
        assess_new_campaign(
            &state,
            &config.policies.entry,
            new_short,
            &none,
            Some(cap()?)
        ),
        None
    );
    place_sibling(&mut state, &config, short)?;
    // Close ≥ open: the bar went low first (buy limits first, protection M-1).
    let bars = vec![minute_bar(SYNTH_START, 100.2, 100.6, 99.9, 100.4)?];
    let out = run(&config, &bars, state)?;
    assert!(inventory(&out.state, NEAR).0 > 0);
    assert_eq!(inventory(&out.state, short).0, 0);
    assert_eq!(reason(&out, "fill", "OPPOSITE_INVENTORY_NO_FILL"), 1);
    Ok(())
}

/// ⑧ a kill cancels every waiting sibling's leg (D-53: the kill blocks new risk, cancels the rest).
#[test]
fn d86_8_kill_cancels_every_sibling() -> Fallible<()> {
    let config = v64_config()?;
    let mut state = empty_state()?;
    place_sibling(&mut state, &config, NEAR)?;
    place_sibling(&mut state, &config, DEEP)?;
    place_sibling(
        &mut state,
        &config,
        Sibling {
            id: 23,
            zone: (96.5, 97.0),
            limit: 97.0,
            ..DEEP
        },
    )?;
    assert_eq!(state.orders.len(), 3);
    state.authority = AuthorityState::try_from(AuthorityStateFields {
        kill_epoch: 3,
        mode: KillMode::Entries,
        reason: "test operator KILL".to_string(),
        tripped_at: Ts(SYNTH_START),
        available_at: Ts(SYNTH_START),
    })?;
    // Two minutes that reach no limit: the cancel request, then the cancel.
    let bars = vec![
        minute_bar(SYNTH_START, 100.3, 100.4, 100.1, 100.2)?,
        minute_bar(SYNTH_START + MINUTE, 100.3, 100.4, 100.1, 100.2)?,
    ];
    let out = run(&config, &bars, state)?;
    assert!(out.state.orders.is_empty(), "every sibling leg cancelled");
    assert_eq!(out.canceled.len(), 3);
    assert!(
        out.canceled.iter().all(|cause| cause.ends_with(":Killed")),
        "{:?}",
        out.canceled
    );
    for s in [NEAR, DEEP] {
        assert_eq!(inventory(&out.state, s).0, 0);
    }
    Ok(())
}

/// ⑨ replay and resume determinism (T73): the same inputs give the same chain head and the same
/// sibling that fills; placing the siblings in the other order changes nothing.
#[test]
fn d86_9_same_inputs_same_fill_and_cancel_order() -> Fallible<()> {
    let config = v64_config()?;
    let build = |first: Sibling, second: Sibling| -> Fallible<DecisionState> {
        let mut state = empty_state()?;
        place_sibling(&mut state, &config, first)?;
        place_sibling(&mut state, &config, second)?;
        Ok(state)
    };
    let a = run(&config, &through_both()?, build(NEAR, DEEP)?)?;
    let b = run(&config, &through_both()?, build(NEAR, DEEP)?)?;
    let c = run(&config, &through_both()?, build(DEEP, NEAR)?)?;
    assert_eq!(a.head, b.head);
    assert_eq!(a.head, c.head);
    for s in [NEAR, DEEP] {
        assert_eq!(inventory(&a.state, s), inventory(&c.state, s));
    }
    Ok(())
}

/// Reachability (feedback rule: every new cap fires on a realistic distribution): one BTC long
/// day of cards in arrival order — 4H / 1H / 15m zones a few tenths of a percent wide, tiers ×1
/// to ×3 — through the predicate as the approval calls it, each approved card joining the step's
/// claims. ② ③ ④ each fire, and at least three campaigns wait at once (v63: one).
#[test]
fn d86_caps_fire_on_a_day_of_cards() -> Fallible<()> {
    let config = v64_config()?;
    let policy = &config.policies.entry;
    let cap = Some(cap()?);
    let state = empty_state()?;
    // (id, zone lo, zone hi, R0 in USDT): a 1H base card, a 4H MAJOR ×2 card below, a 15m ×0.5
    // card inside the 1H zone (④), a 4H top-tier ×3 card (③), a 15m ×0.5 card (the third
    // waiting), then two 1H base cards (②).
    let day = [
        (40, 99.40, 99.70, 100),
        (41, 97.80, 98.30, 200),
        (42, 99.55, 99.65, 50),
        (43, 96.90, 97.40, 300),
        (44, 98.90, 99.10, 50),
        (45, 98.50, 98.70, 100),
        (46, 95.90, 96.20, 100),
    ];
    let mut claims = SideClaims::new();
    let mut fired: BTreeMap<&'static str, u32> = BTreeMap::new();
    for (id, lo, hi, r0) in day {
        match assess_new_campaign(&state, policy, new_long(id, lo, hi, Some(r0)), &claims, cap) {
            Some(code) => *fired.entry(code).or_default() += 1,
            None => {
                claims.entry((Symbol::BTC, Side::Long)).or_default().insert(
                    CampaignId(id),
                    SideClaim {
                        r0_plan: usdt(r0),
                        zone: zone(lo, hi),
                    },
                );
            }
        }
    }
    let waiting = claims
        .get(&(Symbol::BTC, Side::Long))
        .map_or(0, BTreeMap::len);
    assert_eq!(waiting, 3, "three campaigns wait at once");
    for code in [
        "SIDE_UNFILLED_CAP",
        "SIDE_PENDING_RISK_CAP",
        "SIDE_ZONE_OVERLAP",
    ] {
        assert!(
            fired.get(code).copied().unwrap_or(0) >= 1,
            "{code}: {fired:?}"
        );
    }
    // The v63 arm on the same day: one campaign.
    let mut arm = *policy;
    arm.side_slot = Some(SideSlotPolicy::ONE_CAMPAIGN);
    let mut one = SideClaims::new();
    for (id, lo, hi, r0) in day {
        if assess_new_campaign(&state, &arm, new_long(id, lo, hi, Some(r0)), &one, cap).is_none() {
            one.entry((Symbol::BTC, Side::Long)).or_default().insert(
                CampaignId(id),
                SideClaim {
                    r0_plan: usdt(r0),
                    zone: zone(lo, hi),
                },
            );
        }
    }
    assert_eq!(
        one.get(&(Symbol::BTC, Side::Long)).map_or(0, BTreeMap::len),
        1
    );
    Ok(())
}
