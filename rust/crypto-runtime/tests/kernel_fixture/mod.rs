//! Shared fixtures of the kernel tests: lake-window run specs, and a synthetic one-symbol kernel
//! (hand-built minutes, bar book and a campaign placed through `Kernel::restore_state`, the
//! recovery `apply` target) for the step-order counterexamples.
#![allow(dead_code)]
mod confirmation;
#[allow(unused_imports)]
pub use confirmation::verify_accounting_boundary;

use std::collections::{BTreeMap, BTreeSet};
use std::path::PathBuf;

use crypto_campaign::accounting::{CampaignLedger, FillTarget, LedgerFill, Liquidity};
use crypto_campaign::feasibility::{IsolatedPosition, compute_margin_claim, parse_mmr_table};
use crypto_campaign::reservation::{CampaignBudget, LegReservation, ReservationPolicy};
use crypto_domain::authority::{AuthorityState, AuthorityStateFields, KillMode};
use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::campaign::{CampaignPin, LayerKind};
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields, Multipliers};
use crypto_domain::envelope::Provenance;
use crypto_domain::fingerprint::RunKey;
use crypto_domain::ids::{
    CampaignId, CardId, Digest32, LayerId, LevelId, ReservationId, Revision, ViewId,
};
use crypto_domain::level::{EpisodeGeom, EpisodeGeomFields};
use crypto_domain::num::{E8, Money, Px, Qty, Rate, Ts, Vol};
use crypto_domain::scenario::{EntryStage, ScenarioCard};
use crypto_domain::shadow::{
    MarkSource, ProtectionState, ProtectionStateFields, ProtectionStatus, ShadowFill,
    ShadowFillFields, StopLine,
};
use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch, StepBatchFields};
use crypto_domain::symbol::{Side, Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Rank};
use crypto_runtime::chain::DurableTransition;
use crypto_runtime::dump::book::BarBook;
use crypto_runtime::kernel::commitment::{GrantedMarginBook, GrantedMarginSource};
use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, StepPayloads, build_envelope};
use crypto_runtime::kernel::state::{CampaignState, CampaignStepFacts, DecisionState, TargetPin};
use crypto_runtime::kernel::{FaultPlan, KernelConfig, KernelPolicies};
use crypto_runtime::perf::campaign::build_spec;
use crypto_runtime::replay::kernel_run::{KernelRunSpec, TapeStep};
use crypto_shadow::costs::{Liquidity as ShadowLiquidity, compute_fill_fee};
use crypto_shadow::protection::ProtectionBook;

pub type Fallible<T> = Result<T, Box<dyn std::error::Error>>;

pub const MINUTE: i64 = 60_000_000;
pub const HOUR: i64 = 60 * MINUTE;
/// 2026-08-01T00:00:00Z.
pub const AUG_2026: i64 = 1_785_542_400_000_000;
/// 2026-08-20T00:00:00Z.
pub const AUG_20_2026: i64 = 1_787_184_000_000_000;
/// 2024-07-01T00:00:00Z (synthetic kernel start).
pub const SYNTH_START: i64 = 1_719_792_000_000_000;

pub fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
}

/// A BTC binance_um kernel replay of `[from, from + days)`, H1 + H4, the §12 policies.
pub fn lake_spec(name: &str, from_us: i64, days: i64, clear: bool) -> KernelRunSpec {
    let root = repo_root();
    KernelRunSpec {
        name: name.to_string(),
        venue: Venue::BinanceUm,
        symbols: vec![Symbol::BTC],
        from_us,
        to_us: from_us + days * 24 * HOUR,
        stfs: vec![Tf::H1, Tf::H4],
        trend_bars: 1500,
        tick: Px(1),
        lake_root: root.join("data/lake"),
        ledger: root.join("config/v3/holdout_ledger.jsonl"),
        mmr_table: root.join("config/v3/mmr_table.v1.toml"),
        strategies_root: root.join("strategies"),
        registry_manifest: root.join("config/v3/strategy_registry.v1.toml"),
        clear_at: clear.then_some(Ts(from_us)),
        policies: KernelPolicies::v3_initial(),
        faults: FaultPlan::default(),
        injection: None,
    }
}

pub fn px(units: f64) -> Px {
    Px((units * 1e8).round() as i64)
}

/// A BTC 1m bar.
pub fn minute_bar(open_us: i64, open: f64, high: f64, low: f64, close: f64) -> Fallible<Bar> {
    Ok(Bar::try_from(BarFields {
        series_id: SeriesId {
            venue: Venue::BinanceUm,
            symbol: Symbol::BTC,
            origin: SeriesOrigin::Native,
        },
        tf: Tf::M1,
        open_time: Ts(open_us),
        open: px(open),
        high: px(high),
        low: px(low),
        close: px(close),
        volume: Vol(E8 as i128),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })?)
}

/// One barrier at `bar`'s close holding `bar` (and nothing else).
pub fn bar_step(bar: &Bar) -> Fallible<TapeStep> {
    let at = bar.close_time()?;
    let payload = EventPayload::Bar(bar.clone());
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(Symbol::BTC),
            source_event_time: None,
            available_at: at,
            ingest_seq: None,
            provenance: Provenance::ADirect,
        },
        &payload,
    )?;
    let mut payloads = StepPayloads::new();
    payloads.insert(envelope.event_id, payload);
    let batch = StepBatch::try_from(StepBatchFields {
        decision_at: at,
        boundary: at,
        events: vec![envelope],
        barrier: BarrierClosed::try_from(BarrierClosedFields {
            boundary: at,
            present_mask: BTreeSet::from([Symbol::BTC]),
            closed_at: at,
        })?,
    })?;
    Ok(TapeStep { batch, payloads, execution: None })
}

/// The §12 policies with the v59 strategy arms: one-leg SCOUT (D-53), nearest-blocking anchors
/// (D-47), shared-sTF view geometry (D-48), no entry score (D-54) and the time-fired checkpoint
/// (D-52). The synthetic kernel tests pin order, kill, recovery and fill contracts that do not
/// depend on those strategy rules; each rule has its own tests.
pub fn one_leg_scout_policies() -> KernelPolicies {
    let mut policies = KernelPolicies::v3_initial();
    apply_v59_strategy_arms(&mut policies);
    policies
}

/// Sets the v59 strategy arms on `policies` (see [`one_leg_scout_policies`]).
pub fn apply_v59_strategy_arms(policies: &mut KernelPolicies) {
    policies.scenario.scout_ladder = crypto_scenario::cards::ScoutLadder::SINGLE;
    policies.scenario.anchor_rule = crypto_map::targets::AnchorRule::NearestBlocking;
    policies.map.view_width = crypto_map::policy::ViewWidthRule::SharedStf;
    policies.entry.score = crypto_scenario::score::ScorePolicy::OFF;
    policies.entry.quiet_idle_evidence = false;
    policies.checkpoint.time_horizon = true;
    // engine v61 (D-57) arms off.
    policies.entry.confirmation_pricing = crypto_scenario::trigger::ConfirmationPricing::Zone;
    policies.entry.scout_budget_carry = false;
    policies.entry.side_slot = None;
    policies.entry.broken_level_ban = false;
    policies.entry.arbitration_gate = false;
    policies.entry.sizing_room_floor = false;
    policies.scenario.trail_emergency_m = policies.scenario.emergency_m;
    policies.scenario.trail_stop_reason = false;
    // engine v61 phase 2 (D-64 · D-65 · D-66) arms off (already off under `ScorePolicy::OFF`;
    // set explicitly so a later score arm cannot turn them on silently).
    policies.entry.score.external = false;
    policies.entry.score.regime = false;
    policies.entry.score.strength = false;
    // engine v62 (D-70) indicator overlay views off.
    policies.map.overlay = crypto_map::overlay::OverlayPolicy::OFF;
    // engine v62 (D-73) counter-trend confirm-only off (the score is off too).
    policies.entry.counter_trend_confirm_only = false;
    policies.scenario.anchor_strength = false;
    // engine v63 (D-2 ⓒ) SECONDARY size multiplier back to 0.7, (D-1 ①) no TURN bias.
    policies.scenario.rank_mult_secondary = crypto_domain::num::Rate(70_000_000);
    policies.trend.bias_turn = false;
    // engine v63 (D-6 ⓑ) the SCOUT_UNCONFIRMED TTL from the card's creation.
    policies.scenario.scout_ttl_from_fill = false;
}

/// The synthetic kernel's config (BTC spec from the MMR table, no recipes; one-leg SCOUT arm).
pub fn synthetic_config() -> Fallible<KernelConfig> {
    let text = std::fs::read_to_string(repo_root().join("config/v3/mmr_table.v1.toml"))?;
    let mmr = parse_mmr_table(&text)?;
    let spec = build_spec(Venue::BinanceUm, Symbol::BTC, &mmr)?;
    Ok(KernelConfig {
        run_key: RunKey(Digest32([9; 32])),
        venue: Venue::BinanceUm,
        stfs: vec![Tf::H1, Tf::H4],
        tick: Px(1),
        trend_bars: 1500,
        config_hash: Digest32([0; 32]),
        policies: one_leg_scout_policies(),
        specs: BTreeMap::from([(Symbol::BTC, spec)]),
        mmr,
        recipes: BTreeMap::new(),
        package_registry: crypto_runtime::strategy_registry::PackageRegistry::default(),
        genesis_at: Ts(SYNTH_START),
        faults: FaultPlan::default(),
        injections: BTreeMap::new(),
        macro_ctx: crypto_runtime::replay::context::MacroContext::default(),
        text_ctx: crypto_runtime::replay::context::TextContext::default(),
        options_ctx: crypto_runtime::replay::context::OptionsContext::default(),
        cross_venue_ctx: crypto_runtime::replay::context::CrossVenueContext::default(),
    })
}

/// A bar book holding the minutes of `bars` (the H1 bars they complete are FINALIZED).
pub fn synthetic_book(bars: &[Bar]) -> Fallible<BarBook> {
    let mut book = BarBook::new(Venue::BinanceUm, Symbol::BTC)?;
    for bar in bars {
        book.apply_minute(bar.clone())?;
    }
    if let Some(last) = bars.last() {
        book.materialize_through(last.close_time()?)?;
    }
    Ok(book)
}

pub fn clear_authority(at: Ts) -> Fallible<AuthorityState> {
    Ok(AuthorityState::try_from(AuthorityStateFields {
        kill_epoch: 2,
        mode: KillMode::Clear,
        reason: "test operator KILL_CLEAR".to_string(),
        tripped_at: at,
        available_at: at,
    })?)
}

/// The entry card of the synthetic long campaign as the campaign pins it (SB card on the
/// anchor band `[entry − 2, entry − 1]`, T1 = the view `LevelId(12)` at `entry + 10`).
pub fn synthetic_card(spec: &LongCampaign, geometry: EpisodeGeom) -> Fallible<ScenarioCard> {
    use crypto_domain::ids::{EpisodeId, LevelTrackId, RecipeId, TouchId};
    use crypto_domain::level::StructuralRole;
    use crypto_domain::scenario::{
        CardPin, CardVariant, FirstTargetRef, ScenarioCardFields, ScenarioLifecycle, SecondTarget,
        Targets,
    };
    use crypto_domain::trend::MapBiasSource;
    Ok(ScenarioCard::try_from(ScenarioCardFields {
        card_id: CardId(14),
        revision: Revision(1),
        symbol: Symbol::BTC,
        scenario_tf: Tf::H1,
        view_id: ViewId {
            level_id: LevelId(11),
            sub_index: 0,
        },
        track_id: LevelTrackId(11),
        episode_id: EpisodeId(1),
        touch_id: Some(TouchId(1)),
        structural_role: StructuralRole::Support,
        side: Side::Long,
        kind: CardVariant::SbR.kind(),
        variant: CardVariant::SbR,
        lifecycle: ScenarioLifecycle::Triggered,
        alignment: Alignment::With,
        map_bias_source: MapBiasSource::D1,
        rank: Rank::Primary,
        approach_character: None,
        evidence_score_f64: 0.0,
        calibrated_probability: None,
        anchor_zone: crypto_domain::scenario::ZoneBand {
            lo: geometry.lo,
            hi: geometry.hi,
        },
        pinned_geometry: Some(geometry),
        anchor_strength: None,
        anchor_line: None,
        stages: vec![EntryStage::Confirmation],
        // I = E + max(m·A_pin, tick) (SC-CORE: E lies beyond I by the emergency buffer).
        thesis_px: px(spec.e_rt + 0.5),
        emergency_px: px(spec.e_rt),
        targets: Targets {
            t1: FirstTargetRef::View {
                view_id: ViewId {
                    level_id: LevelId(12),
                    sub_index: 0,
                },
            },
            t1_near: px(spec.entry + 10.0),
            t2: SecondTarget::BlueSky {
                virtual_px: px(spec.entry + 20.0),
            },
        },
        net_room_r: Rate(E8),
        allowed_recipes: vec![RecipeId("PB01".to_string())],
        supporting_evidence: Vec::new(),
        conflicting_evidence: Vec::new(),
        tags: BTreeSet::new(),
        ttl_bars: 24,
        pin: CardPin {
            package: None,
            map_revision: Revision(1),
            recipe_versions: Vec::new(),
            config_hash: Digest32([0; 32]),
            emergency_px: px(spec.e_rt),
            calibration_artifact_id: None,
        },
        created_at: Ts(spec.first_minute),
        revised_at: Ts(spec.first_minute),
    })?)
}

/// Pins the synthetic campaign's management target at `[entry − 2, entry − 1]`: a T the mark has
/// already passed (room_now < 0 for the long). Before engine v59 an unpinned campaign fell back to
/// its entry anchor, which is exactly that band; tests of the passed-target branches (R12 HOLD
/// impossible) pin it explicitly instead (`manage/facts.rs::read_target_band`).
pub fn pin_passed_target(state: &mut DecisionState, entry: f64) -> Fallible<()> {
    let campaign = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    campaign.target = Some(TargetPin {
        view_id: ViewId {
            level_id: LevelId(12),
            sub_index: 0,
        },
        zone: crypto_domain::scenario::ZoneBand {
            lo: px(entry - 2.0),
            hi: px(entry - 1.0),
        },
        eps: px(0.25),
    });
    Ok(())
}

/// What a synthetic long campaign holds.
pub struct LongCampaign {
    pub entry: f64,
    pub qty: i64,
    pub e_rt: f64,
    pub s_close: Option<f64>,
    /// First protected minute (open).
    pub first_minute: i64,
}

pub const CAMPAIGN: CampaignId = CampaignId(7);
// The original synthetic filled/resting fixture has always used unlevered L*=1. Capture it
// when constructing that grant; never recover leverage from today's inventory or ordinal.
const FIXTURE_ORIGINAL_LEVERAGE: u32 = 1;

/// A filled, protected long BTC campaign (1H card), placed as a decision state.
pub fn long_campaign_state(config: &KernelConfig, spec: &LongCampaign) -> Fallible<DecisionState> {
    let at = Ts(spec.first_minute);
    let mut state = DecisionState::genesis(Ts(SYNTH_START));
    state.authority = clear_authority(at)?;
    let fees = config.policies.scenario.fees;
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        Money(100 * i128::from(E8) * i128::from(E8)),
        &[EntryStage::Confirmation],
        ReservationPolicy::INITIAL,
    )?;
    let (entry, qty) = (px(spec.entry), Qty(spec.qty));
    let u_px = Px(px(spec.entry).0 - px(spec.e_rt).0);
    let request = CapitalRequest::try_from(CapitalRequestFields {
        campaign_id: CAMPAIGN,
        layer_id: LayerId(1),
        symbol: Symbol::BTC,
        side: Side::Long,
        risk_fraction: Rate(1_000_000),
        multipliers: Multipliers {
            alignment: Rate(E8),
            rank: Rate(E8),
        },
        stage_fraction: ReservationPolicy::INITIAL.stage_share(EntryStage::Confirmation),
        limit_px: entry,
        emergency_px: px(spec.e_rt),
        intent_hash: Digest32([3; 32]),
        requested_at: at,
    })?;
    budget.reserve_stage(
        EntryStage::Confirmation,
        &request,
        LegReservation {
            reservation_id: ReservationId(1),
            layer_id: LayerId(1),
            qty,
            u_px,
            leg_cost: Money(0),
        },
    )?;
    let claim = compute_margin_claim(
        &IsolatedPosition {
            side: request.side,
            qty,
            cost: Money::notional(request.limit_px, qty),
        },
        FIXTURE_ORIGINAL_LEVERAGE,
        request.emergency_px,
        fees,
    )?;
    let mut margin_sources = GrantedMarginBook::new(config.policies.margin_source_limit)?;
    margin_sources.register(GrantedMarginSource {
        reservation_id: ReservationId(1),
        layer_id: request.layer_id,
        approval_intent_hash: request.intent_hash,
        kind: LayerKind::Build(EntryStage::Confirmation),
        target_qty: qty,
        limit_px: request.limit_px,
        emergency_px: request.emergency_px,
        u_px,
        leverage: FIXTURE_ORIGINAL_LEVERAGE,
        margin: claim.margin,
        expected_fees: claim.expected_fees,
    })?;
    budget.record_fill(ReservationId(1), qty, u_px)?;
    let mut ledger = CampaignLedger::open(CAMPAIGN, Side::Long, fees);
    let fee = compute_fill_fee(entry, qty, ShadowLiquidity::Maker, &config.policies.fees)?;
    let fill = ShadowFill::try_from(ShadowFillFields {
        intent_hash: Digest32([4; 32]),
        qty,
        px: entry,
        fee,
        arm: crypto_domain::shadow::FillArm::TradeThrough,
        filled_at: at,
        late: false,
    })?;
    ledger.record_fill(LedgerFill {
        fill: &fill,
        target: FillTarget::Increase {
            layer_id: LayerId(1),
            kind: LayerKind::Build(EntryStage::Confirmation),
            u_px,
        },
        liquidity: Liquidity::Maker,
        decision_mid: None,
    })?;
    state.debt.record_entry_fill(CAMPAIGN, qty, at)?;
    state.debt.record_protection_ack(CAMPAIGN, qty, at)?;
    let protection = ProtectionState::try_from(ProtectionStateFields {
        campaign_id: CAMPAIGN,
        side: Side::Long,
        close_stop: spec.s_close.map(|s| StopLine {
            px: px(s),
            version: 1,
        }),
        realtime_stop: StopLine {
            px: px(spec.e_rt),
            version: 1,
        },
        reduce_only: true,
        status: ProtectionStatus::Protected,
        mark_source: MarkSource::Last1m,
    })?;
    let view = ViewId {
        level_id: LevelId(11),
        sub_index: 0,
    };
    let geometry = EpisodeGeom::try_from(EpisodeGeomFields {
        lo: px(spec.entry - 2.0),
        hi: px(spec.entry - 1.0),
        mid: px(spec.entry - 1.5),
        eps: px(0.25),
        a_f64: 1.0,
    })?;
    state.campaigns.insert(
        CAMPAIGN,
        CampaignState {
            margin_sources: Some(margin_sources),
            current_management_scenario_revision: Revision(1),
            campaign_id: CAMPAIGN,
            card_id: CardId(14),
            symbol: Symbol::BTC,
            side: Side::Long,
            stf: Tf::H1,
            alignment: Alignment::With,
            rank: Rank::Primary,
            entry_view: view,
            pin: CampaignPin {
                entry_recipe: None,
                package: None,
                card_id: CardId(14),
                card_revision: Revision(1),
                map_revision: Revision(1),
                recipe_versions: Vec::new(),
                policy_version: "v3_initial".to_string(),
                config_hash: Digest32([0; 32]),
                release_bundle_id: Digest32([0; 32]),
            },
            planned: vec![EntryStage::Confirmation],
            r0_plan: budget.r0_plan(),
            budget,
            ledger,
            geometry,
            target: None,
            runner_fraction: config.policies.scenario.runner_fraction,
            opened_at: Some(at),
            protection: Some(protection),
            unprotected_since: None,
            protection_book: Some(ProtectionBook::open(
                CAMPAIGN,
                at,
                protection.realtime_stop,
            )?),
            pending_stop: None,
            thesis: None,
            htf_latch: false,
            stages_filled: BTreeSet::from([EntryStage::Confirmation]),
            next_reservation: 2,
            closed: None,
            step_facts: CampaignStepFacts::default(),
            claims: vec![claim],
            stop_lines: Vec::new(),
            fill_unmanaged: false,
            closure_reported: false,
            mgmt: crypto_runtime::kernel::state::ManagementMemory {
                leverage: FIXTURE_ORIGINAL_LEVERAGE,
                ..Default::default()
            },
            card: synthetic_card(spec, geometry)?,
        },
    );
    Ok(state)
}

/// Kinds of `transitions` as strings.
pub fn kinds(transitions: &[DurableTransition]) -> Vec<String> {
    transitions
        .iter()
        .map(|t| format!("{:?}", t.kind))
        .collect()
}

struct FakeFree;

impl crypto_store::retention::FreeSpaceProbe for FakeFree {
    fn read_available_bytes(&self, _path: &std::path::Path) -> std::io::Result<u64> {
        Ok(1 << 40)
    }
}

/// A ledger writer at `path` for `run_key` (temporary directory, generous free space).
pub fn open_ledger_writer(
    path: &std::path::Path,
    run_key: RunKey,
) -> Fallible<crypto_store::ledger::LedgerWriter> {
    use crypto_store::ledger::{LedgerOptions, LedgerPolicy, LedgerWriter, LockOwner};
    use crypto_store::retention::{ByteSize, DecimalMilli, Preflight};
    Ok(LedgerWriter::open(
        path,
        LedgerOptions {
            genesis: run_key,
            owner: LockOwner::current("kernel-test"),
            policy: LedgerPolicy::default(),
            preflight: Preflight {
                min_free: ByteSize(1 << 20),
                write_multiplier: DecimalMilli(1500),
            },
            free_space: Box::new(FakeFree),
        },
    )?)
}

/// `step` with every bar re-marked late (`Bar.late`) and re-enveloped at `at`.
pub fn late_bars(step: &TapeStep) -> Fallible<Vec<crypto_domain::bar::Bar>> {
    let mut bars = Vec::new();
    for payload in step.payloads.values() {
        if let EventPayload::Bar(bar) = payload {
            let mut fields = bar.clone().into_fields();
            fields.late = true;
            bars.push(crypto_domain::bar::Bar::try_from(fields)?);
        }
    }
    bars.sort_by_key(|bar| bar.open_time);
    Ok(bars)
}

/// One control-only `Quotes` cut at `at` (no bars), built the way the live recorder builds it
/// (`live/recorder/inputs/current_quotes.rs`): the barrier boundary is the 1m bar that holds `at`,
/// `closed_at` is `at` itself, and no symbol is marked present.
pub fn quotes_cut_step(at: Ts) -> Fallible<TapeStep> {
    let boundary = Tf::M1.bar_open(at)?;
    let batch = StepBatch::try_from(StepBatchFields {
        decision_at: at,
        boundary,
        events: Vec::new(),
        barrier: BarrierClosed::try_from(BarrierClosedFields {
            boundary,
            present_mask: BTreeSet::new(),
            closed_at: at,
        })?,
    })?;
    Ok(TapeStep { batch, payloads: StepPayloads::new(), execution: None })
}

/// One barrier at `at` holding `bars` (BTC).
pub fn bars_step(at: Ts, bars: &[crypto_domain::bar::Bar]) -> Fallible<TapeStep> {
    let mut payloads = StepPayloads::new();
    let mut events = Vec::new();
    for (index, bar) in bars.iter().enumerate() {
        let payload = EventPayload::Bar(bar.clone());
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: Some(Symbol::BTC),
                source_event_time: None,
                available_at: at,
                ingest_seq: Some(index as u64),
                provenance: Provenance::ADirect,
            },
            &payload,
        )?;
        payloads.insert(envelope.event_id, payload);
        events.push(envelope);
    }
    let batch = StepBatch::try_from(StepBatchFields {
        decision_at: at,
        boundary: at,
        events,
        barrier: BarrierClosed::try_from(BarrierClosedFields {
            boundary: at,
            present_mask: BTreeSet::from([Symbol::BTC]),
            closed_at: at,
        })?,
    })?;
    Ok(TapeStep { batch, payloads, execution: None })
}

/// 2026-09-18T00:00:00Z (FX-0918 day).
pub const FX_0918: i64 = 1_789_689_600_000_000;

/// T101 FX-0918-B contract vector (design `06_scenario_engine_v3_1.md` §I-1b; STRATEGY FX-0918-B
/// row): BTC 2026-09-18, 1H only, the injected map Z_B [77,291.2, 77,477.4] and T1 [78,131.7,
/// 78,314.9] with nothing between, map bias UP and flow UP (WITH), health HEALTHY, maturity MID,
/// hazard LOW (rank PRIMARY), R0_plan 100 (1 % of 10,000 × 1.0 × 1.0), the operator clear row.
pub fn fx0918b_spec() -> KernelRunSpec {
    use crypto_domain::ids::LevelId;
    use crypto_domain::level::Grade;
    use crypto_domain::trend::{
        Direction, Hazard, Health, Location, MapBias, MapBiasSource, Maturity, TrendContext,
    };
    use crypto_runtime::dump::lsm::{InjectedZone, MapInjection};
    let mut spec = lake_spec("fx0918b", FX_0918, 1, true);
    spec.stfs = vec![Tf::H1];
    let zone = |id: u64, lo: f64, hi: f64| InjectedZone {
        level_id: LevelId(id),
        lo: px(lo),
        hi: px(hi),
        grade: Grade::Major,
        blocking: true,
    };
    spec.injection = Some((
        Tf::H1,
        MapInjection {
            zones: vec![
                zone(0xB0, 77_291.2, 77_477.4),
                zone(0x71, 78_131.7, 78_314.9),
            ],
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
    ));
    spec
}

/// A resting risk-increasing stage order of [`CAMPAIGN`] (posted once at `at`).
pub struct RestingOrder {
    pub stage: EntryStage,
    pub layer: u64,
    pub reservation: u64,
    pub limit: f64,
    pub emergency: f64,
    pub qty: i64,
    pub at: i64,
}

/// Reserves `order`'s stage in `budget` (the budget must plan that stage); returns `u_px`.
pub fn reserve_order_stage(budget: &mut CampaignBudget, order: &RestingOrder) -> Fallible<Px> {
    reserve_stage_for_intent(
        budget,
        order,
        Digest32([5 + order.layer as u8; 32]),
        Side::Long,
    )
}

fn reserve_stage_for_intent(
    budget: &mut CampaignBudget,
    order: &RestingOrder,
    intent_hash: Digest32,
    side: Side,
) -> Fallible<Px> {
    let u_px = Px((px(order.limit).0 - px(order.emergency).0).abs());
    let request = CapitalRequest::try_from(CapitalRequestFields {
        campaign_id: budget.campaign_id(),
        layer_id: LayerId(order.layer),
        symbol: Symbol::BTC,
        side,
        risk_fraction: Rate(1_000_000),
        multipliers: Multipliers {
            alignment: Rate(E8),
            rank: Rate(E8),
        },
        stage_fraction: ReservationPolicy::INITIAL.stage_share(order.stage),
        limit_px: px(order.limit),
        emergency_px: px(order.emergency),
        intent_hash,
        requested_at: Ts(order.at),
    })?;
    budget.reserve_stage(
        order.stage,
        &request,
        LegReservation {
            reservation_id: ReservationId(order.reservation),
            layer_id: LayerId(order.layer),
            qty: Qty(order.qty),
            u_px,
            leg_cost: Money(0),
        },
    )?;
    Ok(u_px)
}

/// Reserves `order` in the campaign's budget and rests it (post-only buy, one hour box, ticked
/// at `order.at` on a last trade above the limit); returns its intent hash.
pub fn rest_stage_order(
    state: &mut DecisionState,
    config: &KernelConfig,
    order: &RestingOrder,
) -> Fallible<Digest32> {
    rest_campaign_stage_order(state, config, CAMPAIGN, order)
}

/// The same approved resting-stage fixture for a specified campaign on BTC.
pub fn rest_campaign_stage_order(
    state: &mut DecisionState,
    config: &KernelConfig,
    campaign_id: CampaignId,
    order: &RestingOrder,
) -> Fallible<Digest32> {
    rest_campaign_stage_order_with(state, config, campaign_id, order, FIXTURE_ORIGINAL_LEVERAGE)
}

/// [`rest_campaign_stage_order`] on the campaign's side (a short rests a post-only sell, ticked on
/// a last trade below the limit) with the original grant at `leverage` (D-86 sibling joints).
pub fn rest_campaign_stage_order_with(
    state: &mut DecisionState,
    config: &KernelConfig,
    campaign_id: CampaignId,
    order: &RestingOrder,
    leverage: u32,
) -> Fallible<Digest32> {
    use crypto_domain::ids::ApprovalId;
    use crypto_domain::shadow::{FillArm, OrderIntent, OrderIntentBody};
    use crypto_domain::trigger::LimitPolicy;
    use crypto_runtime::kernel::state::StageOrder;
    use crypto_shadow::limit_policy::{LimitTick, QuoteBasis, WorkingOrder};
    let campaign = state.campaigns.get_mut(&campaign_id).ok_or("campaign")?;
    let side = campaign.side;
    let intent = OrderIntent::seal(OrderIntentBody {
        recipe: campaign.pin.entry_recipe.clone(),
        package: campaign.pin.package.clone(),
        campaign_id,
        layer_id: LayerId(order.layer),
        symbol: Symbol::BTC,
        side,
        qty: Qty(order.qty),
        reduce_only: false,
        approval_id: Some(ApprovalId(order.layer)),
        limit_policy: Some(LimitPolicy {
            side,
            post_only: true,
            peg_to_best: false,
            cap_px: px(order.limit),
            room_limit_px: px(order.limit),
            time_box_end: Ts(order.at + HOUR),
            touch_peg: false,
        }),
        created_at: Ts(order.at),
    })?;
    let u_px = reserve_stage_for_intent(
        &mut campaign.budget,
        order,
        Digest32([5 + order.layer as u8; 32]),
        side,
    )?;
    let approval_intent_hash = campaign
        .budget
        .reservation_source(ReservationId(order.reservation))
        .ok_or("original approval source")?
        .0;
    let emergency = px(order.emergency);
    let original_claim = compute_margin_claim(
        &IsolatedPosition {
            side: campaign.side,
            qty: Qty(order.qty),
            cost: Money::notional(px(order.limit), Qty(order.qty)),
        },
        leverage,
        emergency,
        config.policies.scenario.fees,
    )?;
    let original_source = GrantedMarginSource {
        reservation_id: ReservationId(order.reservation),
        layer_id: LayerId(order.layer),
        approval_intent_hash,
        kind: LayerKind::Build(order.stage),
        target_qty: Qty(order.qty),
        limit_px: px(order.limit),
        emergency_px: emergency,
        u_px,
        leverage,
        margin: original_claim.margin,
        expected_fees: original_claim.expected_fees,
    };
    let margin_source = if let Some(book) = campaign.margin_sources.as_mut() {
        book.register(original_source)?;
        Some(original_source)
    } else {
        // An explicitly legacy owner stays legacy. One new reservation cannot invent its
        // missing earlier grant sources; those tests must retain the conservative refusal.
        None
    };
    let working = WorkingOrder::open(
        intent.clone(),
        state.authority.kill_epoch,
        emergency,
        emergency,
    )?;
    let arms: BTreeSet<FillArm> = [FillArm::TradeThrough, FillArm::Queue, FillArm::Tob].into();
    let posted = working.evaluate_tick(
        &LimitTick {
            now: Ts(order.at),
            tick: Px(1),
            quote: QuoteBasis::LastTrade(px(match side {
                Side::Long => order.limit + 0.5,
                Side::Short => order.limit - 0.5,
            })),
            authority: &state.authority,
            mark_extreme: None,
            sweep_extreme: None,
            cancel: None,
            fill_arms: &arms,
        },
        |_| None,
        &config.policies.fill,
    )?;
    if posted.order.resting_px() != Some(px(order.limit)) {
        return Err("the order rests at its limit".into());
    }
    campaign.next_reservation = campaign.next_reservation.max(
        order
            .reservation
            .checked_add(1)
            .ok_or("reservation cursor")?,
    );
    crypto_runtime::kernel::commitment::refresh(campaign)?;
    state.spent.record_spent(approval_intent_hash);
    state.orders.insert(
        intent.intent_hash,
        StageOrder {
            margin_source,
            terminal_source_id: None,
            order: posted.order,
            approval_intent_hash,
            consumed_fills: 0,
            campaign_id,
            symbol: Symbol::BTC,
            kind: crypto_domain::campaign::LayerKind::Build(order.stage),
            retest_zone: None,
            layer_id: LayerId(order.layer),
            reservation_id: ReservationId(order.reservation),
            u_px,
            sweep_extreme: emergency,
            pending_cancel: false,
            posted_at: Ts(order.at),
        },
    );
    Ok(intent.intent_hash)
}
