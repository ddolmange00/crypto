//! Synthetic fixtures of the ScenarioBook tests (PLAN I26 C50-01~05). Prices in whole quote
//! units with `A_s` = 100 on 1H (and 4H unless stated), tick 0.1, so at the policy initial values
//! ε = 25, `m·A` = 50, peg cap = 15, build zone = 50. The standard map (BTC 1H, price 1100):
//! support S `[1000, 1050]` (level 10), resistance R `[1400, 1450]` (level 20), deeper support D
//! `[700, 750]` (level 30); last confirmed leg 900 → 1300 for BLUE_SKY.
#![allow(dead_code)]

use std::collections::{BTreeMap, BTreeSet};
use std::error::Error;

use crypto_domain::bar::{BarRef, BarRefFields};
use crypto_domain::campaign::{CampaignLifecycle, CampaignPin, CampaignView};
use crypto_domain::capability::CapabilityState;
use crypto_domain::ids::{
    CampaignId, CardId, Digest32, EpisodeId, LevelId, LevelTrackId, Revision, TouchId, ViewId,
};
use crypto_domain::level::{
    ApproachSide, EpisodeGeom, EpisodeGeomFields, Grade, HeldShape, LevelEvent, LevelEventFields,
    LevelEventKind, LsmPhase, LsmRow, LsmState, RelativePosition, ZoneView, ZoneViewFields,
};
use crypto_domain::num::{E8, Px, Qty, Rate, Ts};
use crypto_domain::scenario::{CardKind, ScenarioCard};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{
    Direction, Hazard, Health, Location, MapBias, MapBiasSource, Maturity, TrendContext,
};
use crypto_map::alignment::BtcZoneState;
use crypto_map::blocking::Mo1Status;
use crypto_map::member::{AnchorKind, MapMember, MemberSource};
use crypto_map::policy::{LsmPolicy, MapPolicy};
use crypto_map::targets::ConfirmedLeg;
use crypto_map::views::{ViewEntry, ViewSet, compute_view_scales};
use crypto_scenario::book::{
    BookError, CostInputs, FillFact, ProvisionalOrigin, ScenarioBook, StepInput, StepOutput,
    StfStep, SymbolEvidence, SymbolStep, TrackSweep,
};
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::tags::{MacroWindow, SymbolCapabilities};

pub type TestResult = Result<(), Box<dyn Error>>;
pub type Fallible<T> = Result<T, Box<dyn Error>>;

pub const HOUR: i64 = 3_600_000_000;
/// 2025-09-18T00:00:00Z (4H-aligned).
pub const T0: Ts = Ts(1_758_153_600_000_000);
pub const A_S: f64 = 100.0;
pub const S: u64 = 10;
pub const R: u64 = 20;
pub const D: u64 = 30;
pub const TRACK_S: LevelTrackId = LevelTrackId(100);

pub fn px(units: i64) -> Px {
    Px(units * E8)
}

/// Tenths of a quote unit (the tick grid).
pub fn px10(tenths: i64) -> Px {
    Px(tenths * (E8 / 10))
}

pub fn tick() -> Px {
    Px(E8 / 10)
}

pub fn hour(h: i64) -> Ts {
    Ts(T0.0 + h * HOUR)
}

pub fn vid(level: u64) -> ViewId {
    ViewId {
        level_id: LevelId(level),
        sub_index: 0,
    }
}

/// The book fixtures' geometry (E = 925 on the 1,000 anchor, …) was derived at the v57
/// emergency margin 0.5·A; D-44 changed only that parameter, not the book mechanics.
pub fn policy() -> ScenarioPolicy {
    ScenarioPolicy::before_v58()
}

pub fn lsm_policy() -> LsmPolicy {
    LsmPolicy::v3_initial()
}

/// Blocking MAJOR view `[lo, hi]` of parent `level` on `stf` with `A_s` = `a`.
pub fn view_on(
    stf: Tf,
    level: u64,
    lo: i64,
    hi: i64,
    a: f64,
    blocking: bool,
) -> Fallible<ViewEntry> {
    let anchor_member = MapMember {
        parent: LevelId(level),
        symbol: Symbol::BTC,
        tf: Tf::D1,
        source: MemberSource::SwingPivot,
        kind: AnchorKind::High,
        anchor: px(hi),
        formed_at: hour(-500),
        available_at: hour(-480),
    };
    let view = ZoneView::try_from(ZoneViewFields {
        view_id: vid(level),
        stf,
        lo: px(lo),
        hi: px(hi),
        mid: Px(px(lo).0 + (px(hi).0 - px(lo).0) / 2),
        a_s_f64: a,
        grade: Grade::Major,
        blocking,
        relative_position: RelativePosition::Above,
    })?;
    Ok(ViewEntry {
        view,
        members: vec![anchor_member],
        anchor_member,
        role_uncertain: false,
        line: None,
    })
}

pub fn view(level: u64, lo: i64, hi: i64) -> Fallible<ViewEntry> {
    view_on(Tf::H1, level, lo, hi, A_S, true)
}

pub fn view_set_on(stf: Tf, decision_at: Ts, mut views: Vec<ViewEntry>) -> Fallible<ViewSet> {
    views.sort_by_key(|entry| entry.view.lo);
    Ok(ViewSet {
        symbol: Symbol::BTC,
        stf,
        decision_at,
        a_s: A_S,
        scales: compute_view_scales(A_S, &MapPolicy::v3_initial())?,
        mo1: Mo1Status::Ready,
        views,
        excluded: Vec::new(),
        overlays: Vec::new(),
    })
}

/// The standard 1H map S · R · D.
pub fn standard_views(decision_at: Ts) -> Fallible<ViewSet> {
    view_set_on(
        Tf::H1,
        decision_at,
        vec![
            view(D, 700, 750)?,
            view(S, 1000, 1050)?,
            view(R, 1400, 1450)?,
        ],
    )
}

pub fn geom(lo: i64, hi: i64) -> Fallible<EpisodeGeom> {
    Ok(EpisodeGeom::try_from(EpisodeGeomFields {
        lo: px(lo),
        hi: px(hi),
        mid: Px(px(lo).0 + (px(hi).0 - px(lo).0) / 2),
        eps: px(25),
        a_f64: A_S,
    })?)
}

/// LSM state of a track; `touch` carries the frozen geometry of `[lo, hi]`.
pub fn state(
    track: LevelTrackId,
    view_id: ViewId,
    stf: Tf,
    phase: LsmPhase,
    a: ApproachSide,
    episode: u64,
    touch: Option<(TouchId, EpisodeGeom)>,
) -> LsmState {
    LsmState {
        track_id: track,
        view_id,
        stf,
        phase,
        a,
        episode_id: EpisodeId(episode),
        geom: touch.map(|(_, geom)| geom),
        break_id: None,
        accept_count: 0,
        dwell: 0,
        retest_count: 0,
        fail_count: 0,
        departure_ok: false,
        pending_expire: false,
        role_uncertain: false,
        role_history: Vec::new(),
        touch_id: touch.map(|(touch, _)| touch),
    }
}

/// The track an event belongs to.
#[derive(Debug, Clone, Copy)]
pub struct On {
    pub track: LevelTrackId,
    pub view: ViewId,
    pub stf: Tf,
}

pub fn on(track: LevelTrackId, view: ViewId, stf: Tf) -> On {
    On { track, view, stf }
}

/// A LevelEvent decided on the sTF bar closing at `close`.
pub fn event(
    kind: LevelEventKind,
    row: LsmRow,
    on: On,
    episode: u64,
    touch: Option<TouchId>,
    close: Ts,
) -> Fallible<LevelEvent> {
    let On {
        track,
        view: view_id,
        stf,
    } = on;
    let interval = stf.fixed_interval().ok_or("fixed interval")?;
    let bar_ref = BarRef::try_from(BarRefFields {
        symbol: Symbol::BTC,
        tf: stf,
        open_time: Ts(close.0 - interval.0),
        close_time: close,
    })?;
    Ok(LevelEvent::try_from(LevelEventFields {
        track_id: track,
        view_id,
        stf,
        kind,
        lsm_row: row,
        held_shape: (kind == LevelEventKind::LevelHeld).then_some(HeldShape::Reject),
        gapped: false,
        retest_hold: false,
        retest: false,
        episode_id: EpisodeId(episode),
        touch_id: touch,
        bar_ref,
        available_at: close,
    })?)
}

/// HEALTHY · MID · hazard LOW context with the given bias, source and flow.
pub fn trend(stf: Tf, map_bias: MapBias, source: MapBiasSource, flow: Direction) -> TrendContext {
    TrendContext {
        tf: stf,
        direction: flow,
        location: Location {
            room_up: None,
            room_down: None,
            near_major: false,
        },
        health: Health::Healthy,
        maturity: Maturity::Mid,
        hazard: Hazard::Low,
        map_bias,
        map_bias_source: source,
        flow,
    }
}

/// NEUTRAL (RANGE): SB · RF PRIMARY, SX · RB SECONDARY; every card NEUTRAL (room_min_r 1.0).
pub fn range_trend(stf: Tf) -> TrendContext {
    trend(
        stf,
        MapBias::Neutral,
        MapBiasSource::Range,
        Direction::Range,
    )
}

pub fn caps_ready() -> SymbolCapabilities {
    let tfs = [Tf::M1, Tf::M5, Tf::M15, Tf::H1, Tf::H4, Tf::D1, Tf::W1];
    SymbolCapabilities {
        bars: tfs
            .into_iter()
            .map(|tf| (tf, CapabilityState::Ready))
            .collect(),
        book: CapabilityState::Ready,
        funding: CapabilityState::Ready,
    }
}

/// spread 3 · ATR_1m 4 · ATR_5m 10 (slip = max(3, 2) = 3) · funding 0.01 %/8h.
pub fn costs() -> CostInputs {
    CostInputs {
        spread_p95: Some(px(3)),
        atr_1m: Some(4.0),
        atr_5m: Some(10.0),
        funding_per_interval: Some(Rate(10_000)),
    }
}

pub fn leg() -> ConfirmedLeg {
    ConfirmedLeg {
        start_px: px(900),
        end_px: px(1300),
        confirmed_at: hour(-10),
    }
}

/// Owned data of one sTF of the step.
#[derive(Debug, Clone)]
pub struct StfData {
    pub views: ViewSet,
    pub trend: Option<TrendContext>,
    pub states: Vec<LsmState>,
    pub events: Vec<LevelEvent>,
    pub last_px: Px,
    pub origins: Vec<ProvisionalOrigin>,
    pub leg: Option<ConfirmedLeg>,
    pub sweeps: Vec<TrackSweep>,
    pub gapped: bool,
}

impl StfData {
    pub fn new(views: ViewSet, states: Vec<LsmState>, events: Vec<LevelEvent>) -> Self {
        let stf = views.stf;
        Self {
            views,
            trend: Some(range_trend(stf)),
            states,
            events,
            last_px: px(1100),
            origins: Vec::new(),
            leg: Some(leg()),
            sweeps: Vec::new(),
            gapped: false,
        }
    }
}

#[derive(Debug, Clone)]
pub struct SymbolData {
    pub trends: Vec<crypto_scenario::bundle::facts::TrendObservation>,
    pub symbol: Symbol,
    pub caps: SymbolCapabilities,
    pub costs: CostInputs,
    pub stfs: Vec<StfData>,
}

impl SymbolData {
    pub fn btc(stfs: Vec<StfData>) -> Self {
        Self {
            symbol: Symbol::BTC,
            trends: Vec::new(),
            caps: caps_ready(),
            costs: costs(),
            stfs,
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct Extras {
    pub campaigns: Vec<CampaignView>,
    pub fills: Vec<FillFact>,
    pub btc: Vec<BtcZoneState>,
    pub windows: Vec<MacroWindow>,
}

/// One book step over owned data with evidence feeds.
pub fn run_step_selected(
    book: &mut ScenarioBook,
    decision_at: Ts,
    symbols: &[SymbolData],
    extras: &Extras,
    policy: &ScenarioPolicy,
    evidence: &[SymbolEvidence<'_>],
    packages: &dyn crypto_scenario::book::CardPackageSelector,
) -> Result<StepOutput, BookError> {
    let stf_steps: Vec<Vec<StfStep<'_>>> = symbols
        .iter()
        .map(|symbol| {
            symbol
                .stfs
                .iter()
                .map(|stf| StfStep {
                    views: &stf.views,
                    trend: stf.trend,
                    lsm_states: &stf.states,
                    events: &stf.events,
                    last_px: stf.last_px,
                    origins: &stf.origins,
                    leg: stf.leg,
                    sweeps: &stf.sweeps,
                    gapped: stf.gapped,
                    late: false,
                })
                .collect()
        })
        .collect();
    let symbol_steps: Vec<SymbolStep<'_>> = symbols
        .iter()
        .zip(&stf_steps)
        .map(|(symbol, stfs)| SymbolStep {
            trends: &symbol.trends,
            symbol: symbol.symbol,
            tick: tick(),
            capabilities: symbol.caps.clone(),
            costs: symbol.costs,
            stfs,
        })
        .collect();
    let input = StepInput {
        decision_at,
        map_revision: Revision(1),
        config_hash: Digest32([3; 32]),
        symbols: &symbol_steps,
        campaigns: &extras.campaigns,
        fills: &extras.fills,
        btc: &extras.btc,
        macro_windows: &extras.windows,
        packages,
    };
    book.apply_step_with_evidence(&input, evidence, policy, &lsm_policy())
}

pub fn run_step_evidence(
    book: &mut ScenarioBook,
    decision_at: Ts,
    symbols: &[SymbolData],
    extras: &Extras,
    policy: &ScenarioPolicy,
    evidence: &[SymbolEvidence<'_>],
) -> Result<StepOutput, BookError> {
    run_step_selected(
        book,
        decision_at,
        symbols,
        extras,
        policy,
        evidence,
        &FixturePackages,
    )
}

/// One book step over owned data.
pub fn run_step_with(
    book: &mut ScenarioBook,
    decision_at: Ts,
    symbols: &[SymbolData],
    extras: &Extras,
    policy: &ScenarioPolicy,
) -> Result<StepOutput, BookError> {
    run_step_evidence(book, decision_at, symbols, extras, policy, &[])
}

pub fn run_step(
    book: &mut ScenarioBook,
    decision_at: Ts,
    symbols: &[SymbolData],
    extras: &Extras,
) -> Result<StepOutput, BookError> {
    run_step_with(book, decision_at, symbols, extras, &policy())
}

/// A campaign view of `symbol` on `side`, entered at `entry` with target view `target`.
pub fn campaign(
    id: u64,
    side: Side,
    lifecycle: CampaignLifecycle,
    entry_card: CardId,
    entry: ViewId,
    target: ViewId,
) -> CampaignView {
    CampaignView {
        campaign_id: CampaignId(id),
        symbol: Symbol::BTC,
        side,
        lifecycle,
        entry_card_pin: CampaignPin {
            entry_recipe: None,
            package: None,
            card_id: entry_card,
            card_revision: Revision(1),
            map_revision: Revision(1),
            recipe_versions: Vec::new(),
            policy_version: "test".to_string(),
            config_hash: Digest32([3; 32]),
            release_bundle_id: Digest32([4; 32]),
        },
        entry_view: entry,
        target_view: target,
        layer_count: 1,
        total_qty: Qty(E8),
    }
}

/// Distinct kinds of a set of revision snapshots.
pub fn kinds_of(out: &StepOutput) -> BTreeSet<crypto_domain::scenario::CardKind> {
    out.revisions
        .iter()
        .map(|record| record.card.kind)
        .collect()
}

// Standard S-track helpers of the book tests.

pub const TOUCH_A: TouchId = TouchId(501);
pub const TOUCH_B: TouchId = TouchId(502);

pub fn approaching() -> LsmState {
    let a = ApproachSide::Above;
    state(TRACK_S, vid(S), Tf::H1, LsmPhase::Approaching, a, 1, None)
}

pub fn testing(touch: TouchId, episode: u64) -> Fallible<LsmState> {
    let touch = Some((touch, geom(1000, 1050)?));
    let a = ApproachSide::Above;
    Ok(state(
        TRACK_S,
        vid(S),
        Tf::H1,
        LsmPhase::Testing,
        a,
        episode,
        touch,
    ))
}

pub fn on_s(
    kind: LevelEventKind,
    row: LsmRow,
    episode: u64,
    touch: Option<TouchId>,
    close: Ts,
) -> Fallible<LevelEvent> {
    event(
        kind,
        row,
        on(TRACK_S, vid(S), Tf::H1),
        episode,
        touch,
        close,
    )
}

pub fn approach(close: Ts) -> Fallible<LevelEvent> {
    on_s(LevelEventKind::LevelApproach, LsmRow::L01, 1, None, close)
}

/// L02 from IDLE: LEVEL_APPROACH + TOUCH in one bar (the card is created bound to the touch).
pub fn approach_and_touch(touch: TouchId, close: Ts) -> Fallible<Vec<LevelEvent>> {
    Ok(vec![
        on_s(
            LevelEventKind::LevelApproach,
            LsmRow::L02,
            1,
            Some(touch),
            close,
        )?,
        on_s(LevelEventKind::Touch, LsmRow::L02, 1, Some(touch), close)?,
    ])
}

pub fn btc_1h(states: Vec<LsmState>, events: Vec<LevelEvent>, at: Ts) -> Fallible<Vec<SymbolData>> {
    Ok(vec![SymbolData::btc(vec![StfData::new(
        standard_views(at)?,
        states,
        events,
    )])])
}

pub fn last_of(out: &StepOutput, kind: CardKind) -> Option<&ScenarioCard> {
    out.revisions
        .iter()
        .rev()
        .map(|r| &r.card)
        .find(|card| card.kind == kind)
}

pub fn card_of(out: &StepOutput, kind: CardKind) -> Fallible<ScenarioCard> {
    Ok(last_of(out, kind)
        .ok_or(format!("no {kind:?} revision"))?
        .clone())
}

/// Book with the S pair created and bound to `TOUCH_A` at hour 1.
pub fn bound_pair() -> Fallible<(ScenarioBook, ScenarioCard, ScenarioCard)> {
    let mut book = ScenarioBook::create();
    let symbols = btc_1h(
        vec![testing(TOUCH_A, 1)?],
        approach_and_touch(TOUCH_A, hour(1))?,
        hour(1),
    )?;
    let out = run_step(&mut book, hour(1), &symbols, &Extras::default())?;
    Ok((
        book,
        card_of(&out, CardKind::SB)?,
        card_of(&out, CardKind::SX)?,
    ))
}

pub fn book_new() -> ScenarioBook {
    ScenarioBook::create()
}

/// Synthetic identity for pure ScenarioBook grammar fixtures, never a runtime registry.
#[derive(Debug)]
pub(super) struct FixturePackages;
impl crypto_scenario::book::CardPackageSelector for FixturePackages {
    fn read_stage_plan(
        &self,
        _: &crypto_domain::strategy_activation::PackagePin,
        request: &crypto_scenario::bundle::stages::PackageStageRequest<'_>,
    ) -> Result<Vec<crypto_scenario::cards::StagePlanEntry>, BookError> {
        use crypto_scenario::cards::{
            build_stage_plan, compute_build_zone, is_build_zone_short_of_target, plan_stages,
        };
        let zone = compute_build_zone(request.side, request.anchor, request.common.build_zone_k)?;
        let stages = plan_stages(
            request.scout_allowed,
            is_build_zone_short_of_target(request.side, zone, request.t1_near),
        );
        Ok(build_stage_plan(
            &stages,
            request.side,
            request.anchor,
            request.reference_px,
            request.common,
        )?)
    }
    fn read_limits(
        &self,
        _: &crypto_domain::strategy_activation::PackagePin,
    ) -> Result<crypto_scenario::bundle::source::ScenarioLimits, BookError> {
        Ok(crypto_scenario::bundle::source::ScenarioLimits {
            min_room_r: crypto_scenario::recipe::decimal::DecimalText { e8: 0 },
            max_ttl_bars: Some(u32::MAX),
            max_ttl_hours: None,
            target: Default::default(),
        })
    }
    fn review(
        &self,
        r: crypto_scenario::book::CardPackageReviewRequest<'_>,
    ) -> Result<crypto_scenario::book::CardPackageReview, BookError> {
        use crypto_scenario::bundle::program::{AtomReading, ProgramEvaluation};
        Ok(crypto_scenario::book::CardPackageReview {
            limits: self.read_limits(r.pin)?,
            invalidate: ProgramEvaluation {
                truth: AtomReading::known(false, r.decision_at).truth,
                atoms: Vec::new(),
                valid_until: None,
            },
        })
    }
    fn select(
        &self,
        _: crypto_scenario::book::CardPackageRequest<'_>,
    ) -> Result<crypto_scenario::book::CardPackageSelection, BookError> {
        use crypto_domain::strategy_activation::PackagePin;
        Ok(crypto_scenario::book::CardPackageSelection {
            binding: Some(crypto_scenario::book::CardPackageBinding {
                limits: crypto_scenario::bundle::source::ScenarioLimits {
                    min_room_r: crypto_scenario::recipe::decimal::DecimalText { e8: 0 },
                    max_ttl_bars: Some(u32::MAX),
                    max_ttl_hours: None,
                    target: Default::default(),
                },
                pin: PackagePin {
                    key: crypto_domain::strategy::PackageKey {
                        id: "GRAMMAR_FIXTURE".into(),
                        version: "1".into(),
                    },
                    content_hash: Digest32([0; 32]),
                    ir_hash: Digest32([0; 32]),
                    ir_schema: "fixture".into(),
                    engine_version: "fixture".into(),
                    primitive_versions: BTreeMap::new(),
                    common_policy_hash: Digest32([0; 32]),
                    policy_fingerprint: Digest32([0; 32]),
                    config_hash: Digest32([3; 32]),
                    registry_generation: 0,
                },
                recipes: Vec::new(),
            }),
            assessments: Vec::new(),
        })
    }
}
