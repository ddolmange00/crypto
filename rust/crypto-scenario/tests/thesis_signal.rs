//! `crypto_scenario::thesis` (STRATEGY §5 SC-CORE 「논지 = 짝 발화 (캠페인 핀 기하)」, OBS-05 핀
//! 기하): SC-CORE signals of the pinned track — T50 (RISK → BREAK_FAIL = RISK_CLEARED), T52 (HELD →
//! re-touch → two BEYOND closes = pair fire), T108 (RB SCOUT in TESTING → sTF HELD = pair fire),
//! RB before / after its own ACCEPT, and a live track re-frozen by L14 onto a moved view while the
//! pinned thesis keeps the first-fill band and gives the correct verdict.
//!
//! One synthetic zone [10 000, 10 100] (mid 10 050), A = 100, ε = 25 at the `lsm.*` initial values.
#[path = "thesis_signal/first_fill.rs"]
mod first_fill;
#[path = "thesis_signal/first_fill_held.rs"]
mod first_fill_held;
use std::collections::BTreeSet;
use std::error::Error;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::campaign::ThesisDeath;
use crypto_domain::ids::{BreakId, CampaignId, CardId, Digest32, EpisodeId, LevelId, LevelTrackId};
use crypto_domain::ids::{Revision, TouchId, ViewId};
use crypto_domain::level::{ApproachSide, EpisodeGeom, EpisodeGeomFields, Grade, LevelEvent};
use crypto_domain::level::{LevelEventKind, LsmPhase, LsmState, RelativePosition};
use crypto_domain::level::{StructuralRole, ZoneView, ZoneViewFields};
use crypto_domain::num::{E8, Px, Rate, Ts, Vol};
use crypto_domain::scenario::{CardKind, CardPin, CardVariant, EntryStage, FirstTargetRef};
use crypto_domain::scenario::{ScenarioCard, ScenarioCardFields, ScenarioLifecycle, SecondTarget};
use crypto_domain::scenario::{Targets, ZoneBand};
use crypto_domain::symbol::{Side, Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, MapBiasSource, Rank};
use crypto_domain::trigger::ThesisSignalKind;
use crypto_map::lsm::lsm_on_stf_close;
use crypto_map::lsm::{LevelTrack, LsmContext, LsmProgress, PinnedBar, RangeSource, StfClose};
use crypto_map::member::{AnchorKind, MapMember, MemberSource};
use crypto_map::policy::LsmPolicy;
use crypto_map::views::ViewEntry;
use crypto_scenario::thesis::{PinnedThesis, ThesisError, ThesisStep};
use crypto_scenario::thesis::{apply_thesis_bar, create_pinned_thesis};

use ApproachSide::{Above, Below};
use ThesisSignalKind::{PairFired, Risk, RiskCleared};

type TestResult = Result<(), Box<dyn Error>>;
type Fallible<T> = Result<T, Box<dyn Error>>;

const HOUR: i64 = 3_600_000_000;
const MINUTE: i64 = 60_000_000;
/// 2026-09-18T03:00:00Z.
const T0: i64 = 1_789_700_400_000_000;

fn px(units: i64) -> Px {
    Px(units * E8)
}

fn view_id() -> ViewId {
    ViewId {
        level_id: LevelId(1),
        sub_index: 7,
    }
}

fn geom(lo: i64, hi: i64) -> Fallible<EpisodeGeom> {
    Ok(EpisodeGeom::try_from(EpisodeGeomFields {
        lo: px(lo),
        hi: px(hi),
        mid: px((lo + hi) / 2),
        eps: px(25),
        a_f64: 100.0,
    })?)
}

/// `(open, high, low, close)` in whole quote units.
fn bar(tf: Tf, open_time: i64, (o, h, l, c): (i64, i64, i64, i64)) -> Fallible<Bar> {
    Ok(Bar::try_from(BarFields {
        series_id: SeriesId {
            venue: Venue::BinanceUm,
            symbol: Symbol::BTC,
            origin: SeriesOrigin::Native,
        },
        tf,
        open_time: Ts(open_time),
        open: px(o),
        high: px(h),
        low: px(l),
        close: px(c),
        volume: Vol(0),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })?)
}

/// Live track of the zone at the first fill: `phase`, approach `a`, episode 1 frozen on
/// [10 000, 10 100], last close = hour 1.
fn live(phase: LsmPhase, a: ApproachSide) -> Fallible<LevelTrack> {
    let broken = phase == LsmPhase::BrokenProv;
    let state = LsmState {
        track_id: LevelTrackId(11),
        view_id: view_id(),
        stf: Tf::H1,
        phase,
        a,
        episode_id: EpisodeId(1),
        geom: Some(geom(10_000, 10_100)?),
        break_id: broken.then_some(BreakId(1)),
        accept_count: u32::from(broken),
        dwell: 0,
        retest_count: 0,
        fail_count: 0,
        departure_ok: false,
        pending_expire: false,
        role_uncertain: false,
        role_history: Vec::new(),
        touch_id: Some(TouchId(5)),
    };
    let progress = LsmProgress {
        last_stf_close: Some(Ts(T0 + HOUR)),
        last_intrabar_close: Some(Ts(T0 + HOUR)),
        prev_stf_close: Some(px(10_050)),
        emitted: true,
        ..LsmProgress::default()
    };
    Ok(LevelTrack { state, progress })
}

/// Drives one thesis hour by hour (1H closes, 1m bars inside the open hour).
struct Run {
    thesis: PinnedThesis,
    hour: i64,
}

/// A TRIGGERED card of `kind` on the zone, bound to TOUCH 5 with `pinned` as its pinned geometry.
fn card(kind: CardKind, pinned: Option<EpisodeGeom>) -> Fallible<ScenarioCard> {
    let side = kind.side();
    let variant = match kind {
        CardKind::SB => CardVariant::SbR,
        CardKind::SX => CardVariant::SxA,
        CardKind::RB => CardVariant::RbR,
        CardKind::RF => CardVariant::RfR,
    };
    let (thesis_px, emergency_px) = match side {
        Side::Long => (px(9_975), px(9_925)),
        Side::Short => (px(10_125), px(10_175)),
    };
    let at = Ts(T0);
    Ok(ScenarioCard::try_from(ScenarioCardFields {
        card_id: CardId(9),
        revision: Revision(1),
        symbol: Symbol::BTC,
        scenario_tf: Tf::H1,
        view_id: view_id(),
        track_id: LevelTrackId(11),
        episode_id: EpisodeId(1),
        touch_id: pinned.map(|_| TouchId(5)),
        structural_role: StructuralRole::Support,
        side,
        kind,
        variant,
        lifecycle: ScenarioLifecycle::Triggered,
        alignment: Alignment::Neutral,
        map_bias_source: MapBiasSource::Range,
        rank: Rank::Primary,
        approach_character: None,
        evidence_score_f64: 0.0,
        calibrated_probability: None,
        anchor_zone: ZoneBand {
            lo: px(10_000),
            hi: px(10_100),
        },
        pinned_geometry: pinned,
        anchor_strength: None,
        anchor_line: None,
        stages: vec![EntryStage::Confirmation],
        thesis_px,
        emergency_px,
        targets: Targets {
            t1: FirstTargetRef::ApproachOrigin {
                band: ZoneBand {
                    lo: px(10_400),
                    hi: px(10_500),
                },
            },
            t1_near: px(10_400),
            t2: SecondTarget::BlueSky {
                virtual_px: px(10_900),
            },
        },
        net_room_r: Rate(E8),
        allowed_recipes: Vec::new(),
        supporting_evidence: Vec::new(),
        conflicting_evidence: Vec::new(),
        tags: BTreeSet::new(),
        ttl_bars: 24,
        pin: CardPin {
            package: None,
            map_revision: Revision(1),
            recipe_versions: Vec::new(),
            config_hash: Digest32([3; 32]),
            emergency_px,
            calibration_artifact_id: None,
        },
        created_at: at,
        revised_at: at,
    })?)
}

impl Run {
    fn start(kind: CardKind, phase: LsmPhase, a: ApproachSide) -> Fallible<Run> {
        let live = live(phase, a)?;
        let card = card(kind, Some(geom(10_000, 10_100)?))?;
        let thesis = create_pinned_thesis(CampaignId(3), &card, &live)?;
        Ok(Run { thesis, hour: 1 })
    }

    fn step(&mut self, input: PinnedBar<'_>, at: Ts) -> Fallible<ThesisStep> {
        let ctx = LsmContext {
            tick: Px(E8 / 10),
            available_at: at,
        };
        let (thesis, step) = apply_thesis_bar(&self.thesis, input, &ctx, &LsmPolicy::v3_initial())?;
        self.thesis = thesis;
        Ok(step)
    }

    fn minute(&mut self, minute: i64, ohlc: (i64, i64, i64, i64)) -> Fallible<ThesisStep> {
        let bar = bar(Tf::M1, T0 + self.hour * HOUR + minute * MINUTE, ohlc)?;
        self.step(PinnedBar::Intrabar(&bar), bar.close_time()?)
    }

    fn close(&mut self, ohlc: (i64, i64, i64, i64)) -> Fallible<ThesisStep> {
        let bar = bar(Tf::H1, T0 + self.hour * HOUR, ohlc)?;
        self.hour += 1;
        let close = StfClose::Closed {
            bar: &bar,
            range_source: RangeSource::Intrabar,
        };
        self.step(PinnedBar::Close(close), bar.close_time()?)
    }
}

fn kinds(step: &ThesisStep) -> Vec<ThesisSignalKind> {
    step.signals
        .iter()
        .map(|emission| emission.signal.kind)
        .collect()
}

/// The thesis pins the card's `pinned_geometry`, not the live track's current freeze (here re-frozen
/// to [9 940, 10 040]); a card without a pinned geometry or of another track is refused.
#[test]
fn thesis_pins_the_cards_geometry_and_refuses_a_foreign_card() -> TestResult {
    let mut live_track = live(LsmPhase::Testing, Above)?;
    live_track.state.geom = Some(geom(9_940, 10_040)?);
    let pinned = geom(10_000, 10_100)?;
    let thesis = create_pinned_thesis(
        CampaignId(3),
        &card(CardKind::SB, Some(pinned))?,
        &live_track,
    )?;
    assert_eq!(thesis.geom.lo, px(10_000));
    assert_eq!(thesis.track.state.geom.map(|g| g.lo), Some(px(10_000)));
    let untouched = card(CardKind::SB, None)?;
    assert!(create_pinned_thesis(CampaignId(3), &untouched, &live_track).is_err());
    live_track.state.track_id = LevelTrackId(12);
    let result = create_pinned_thesis(
        CampaignId(3),
        &card(CardKind::SB, Some(pinned))?,
        &live_track,
    );
    assert!(
        matches!(result, Err(ThesisError::Input { .. })),
        "{result:?}"
    );
    Ok(())
}

/// T50: SB holding; one BEYOND close below = RISK; the next close ≥ mid = BREAK_FAIL = RISK
/// cleared, the position is kept.
#[test]
fn sb_risk_then_break_fail_clears_risk_t50() -> TestResult {
    let mut run = Run::start(CardKind::SB, LsmPhase::Testing, Above)?;
    assert_eq!(kinds(&run.close((10_050, 10_060, 9_960, 9_970))?), [Risk]);
    assert!(run.thesis.risk_active);
    let fail = run.close((9_970, 10_080, 9_965, 10_060))?;
    assert_eq!(kinds(&fail), [RiskCleared]);
    assert_eq!(fail.signals[0].event.kind, LevelEventKind::BreakFail);
    assert!(!run.thesis.risk_active && !run.thesis.dead);
    Ok(())
}

/// T52: SB after HELD; separation and re-touch (new pinned episode, no signal), then two BEYOND
/// closes below = RISK + pair fire (ACCEPT_against); nothing afterwards.
#[test]
fn sb_held_retouch_two_beyond_closes_fire_the_pair_t52() -> TestResult {
    let mut run = Run::start(CardKind::SB, LsmPhase::Held, Above)?;
    for minute in 1..=3 {
        assert!(
            run.minute(minute, (10_190, 10_200, 10_180, 10_190))?
                .signals
                .is_empty()
        );
    }
    let retouch = run.minute(4, (10_190, 10_190, 10_080, 10_090))?;
    assert!(retouch.signals.is_empty());
    assert_eq!(retouch.pinned_events[0].kind, LevelEventKind::Touch);
    assert_eq!(kinds(&run.close((10_190, 10_200, 9_950, 9_960))?), [Risk]);
    let fire = run.close((9_960, 9_965, 9_900, 9_910))?;
    assert_eq!(kinds(&fire), [PairFired]);
    let emission = fire.signals[0];
    assert_eq!(emission.death, Some(ThesisDeath::AcceptAgainst));
    assert_eq!(
        emission.signal.level_event,
        emission.event.idempotency_key()
    );
    assert!(run.thesis.dead);
    assert!(
        run.close((9_910, 9_915, 9_800, 9_810))?.signals.is_empty(),
        "dead thesis"
    );
    Ok(())
}

/// T108: RB SCOUT filled during TESTING; an sTF HELD (resistance rejects) is the RF pair fire.
#[test]
fn rb_scout_in_testing_dies_on_sttf_held_t108() -> TestResult {
    let mut run = Run::start(CardKind::RB, LsmPhase::Testing, Below)?;
    let held = run.close((9_990, 10_060, 9_950, 9_970))?;
    assert_eq!(kinds(&held), [PairFired]);
    assert_eq!(held.signals[0].death, Some(ThesisDeath::PairHeld));
    Ok(())
}

/// RB before its ACCEPT reads HELD / BREAK_FAIL as death and its own CLOSE_BREAK / ACCEPT as no
/// signal; after the ACCEPT the flipped zone is read as support: HELD = no signal, the first BEYOND
/// close below = RISK, the second = pair fire.
#[test]
fn rb_reads_the_zone_differently_before_and_after_its_accept() -> TestResult {
    let mut run = Run::start(CardKind::RB, LsmPhase::Testing, Below)?;
    assert!(
        run.close((10_050, 10_140, 10_040, 10_130))?
            .signals
            .is_empty(),
        "own break"
    );
    let accept = run.close((10_130, 10_160, 10_120, 10_150))?;
    assert!(accept.signals.is_empty(), "own ACCEPT");
    assert!(run.thesis.own_accept_seen);
    assert_eq!(run.thesis.track.state.a, Above, "flipped zone = support");
    assert!(
        run.minute(5, (10_150, 10_155, 10_090, 10_110))?
            .signals
            .is_empty(),
        "retest TOUCH"
    );
    let held = run.close((10_110, 10_200, 10_090, 10_190))?;
    assert_eq!(held.pinned_events[0].kind, LevelEventKind::LevelHeld);
    assert!(
        held.signals.is_empty(),
        "HELD after ACCEPT is the RB thesis holding"
    );
    assert_eq!(kinds(&run.close((10_190, 10_195, 9_960, 9_970))?), [Risk]);
    let fire = run.close((9_970, 9_975, 9_900, 9_910))?;
    assert_eq!(kinds(&fire), [PairFired]);
    assert_eq!(fire.signals[0].death, Some(ThesisDeath::AcceptAgainst));
    Ok(())
}

/// A 1H view of the zone at a moved band (the live track's view after the map moved).
fn moved_view(lo: i64, hi: i64) -> Fallible<ViewEntry> {
    let anchor_member = MapMember {
        parent: LevelId(1),
        symbol: Symbol::BTC,
        tf: Tf::H4,
        source: MemberSource::SwingPivot,
        kind: AnchorKind::Low,
        anchor: px(lo),
        formed_at: Ts(T0 - 100 * HOUR),
        available_at: Ts(T0 - 95 * HOUR),
    };
    let view = ZoneView::try_from(ZoneViewFields {
        view_id: view_id(),
        stf: Tf::H1,
        lo: px(lo),
        hi: px(hi),
        mid: px((lo + hi) / 2),
        a_s_f64: 100.0,
        grade: Grade::Major,
        blocking: true,
        relative_position: RelativePosition::Inside,
    })?;
    Ok(ViewEntry {
        view,
        members: vec![anchor_member],
        anchor_member,
        role_uncertain: false,
        line: None,
    })
}

/// SB-S filled during the down break (RISK standing). BREAK_FAIL re-freezes the live track onto the
/// moved view [9 940, 10 040]; the pinned thesis keeps [10 000, 10 100]. The next two closes 9 970
/// and 9 960 are FAR_HALF on the live band (no live event: the live-event stand-in would keep the
/// campaign) but BEYOND on the pinned band: RISK, then the pair fire.
#[test]
fn pinned_thesis_keeps_the_first_fill_band_after_a_live_refreeze() -> TestResult {
    let mut live_track = live(LsmPhase::BrokenProv, Above)?;
    let mut run = Run::start(CardKind::SB, LsmPhase::BrokenProv, Above)?;
    assert!(run.thesis.risk_active, "the break came before the fill");
    let view = moved_view(9_940, 10_040)?;
    let closes = [
        (9_970, 10_080, 9_965, 10_060),
        (10_060, 10_065, 9_965, 9_970),
        (9_970, 9_975, 9_955, 9_960),
    ];
    let mut live_events: Vec<Vec<LevelEvent>> = Vec::new();
    let mut thesis_kinds = Vec::new();
    for (index, ohlc) in closes.into_iter().enumerate() {
        let hour = i64::try_from(index)? + 1;
        let stf_bar = bar(Tf::H1, T0 + hour * HOUR, ohlc)?;
        let close = StfClose::Closed {
            bar: &stf_bar,
            range_source: RangeSource::Intrabar,
        };
        let ctx = LsmContext {
            tick: Px(E8 / 10),
            available_at: stf_bar.close_time()?,
        };
        let policy = LsmPolicy::v3_initial();
        let (next, events) = lsm_on_stf_close(&live_track, Some(&view), close, &ctx, &policy)?;
        live_track = next;
        live_events.push(events);
        thesis_kinds.push(kinds(&run.close(ohlc)?));
        if index == 0 {
            let lo = |track: &LevelTrack| track.state.geom.map(|g| g.lo);
            assert_eq!(
                lo(&live_track),
                Some(px(9_940)),
                "live re-froze on the moved view"
            );
            assert_eq!(
                lo(&run.thesis.track),
                Some(px(10_000)),
                "pinned keeps the band"
            );
        }
    }
    assert_eq!(live_events[0][0].kind, LevelEventKind::BreakFail);
    assert!(
        live_events[1].is_empty() && live_events[2].is_empty(),
        "{live_events:?}"
    );
    assert_eq!(
        thesis_kinds,
        [vec![RiskCleared], vec![Risk], vec![PairFired]]
    );
    Ok(())
}
