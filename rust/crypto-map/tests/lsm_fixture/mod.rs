//! Synthetic fixtures of the C40-01~05 LSM tests (`lsm_transitions.rs`): one zone
//! `[10 000, 10 100]` (mid 10 050) with `A_s` = 100, so at the `lsm.*` initial values ε = 25,
//! n_arm = 150, n_leave = 200, DEPART = 100 and the retest band = 15 (whole quote units).
//! `mirror` reflects a price through the zone centre, mapping the band onto itself, so every
//! a = BELOW case has an exact a = ABOVE twin.
#![allow(dead_code)]

use std::error::Error;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::ids::{EpisodeId, LevelId, LevelTrackId, ViewId};
use crypto_domain::level::{AnchorLine, ZoneView, ZoneViewFields};
use crypto_domain::level::{ApproachSide, EpisodeGeom, EpisodeGeomFields, Grade, LevelEvent};
use crypto_domain::level::{LevelEventKind, LsmPhase, LsmRow, LsmState, RelativePosition};
use crypto_domain::num::{E8, Px, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::blocking::Mo1Status;
use crypto_map::lsm::StfClose;
use crypto_map::lsm::{LevelTrack, LsmBook, LsmCloseStep, LsmContext, LsmProgress, RangeSource};
use crypto_map::member::{AnchorKind, MapMember, MemberSource};
use crypto_map::policy::{LsmPolicy, MapPolicy};
use crypto_map::views::{ViewEntry, ViewSet, compute_view_scales};

pub type TestResult = Result<(), Box<dyn Error>>;
pub type Fallible<T> = Result<T, Box<dyn Error>>;

pub const HOUR: i64 = 3_600_000_000;
pub const MINUTE: i64 = 60_000_000;
/// 2026-09-18T03:00:00Z (hour-aligned).
pub const T0: Ts = Ts(1_789_700_400_000_000);
pub const LO: i64 = 10_000;
pub const HI: i64 = 10_100;
pub const MID: i64 = 10_050;
pub const A_S: f64 = 100.0;
pub const EPS: i64 = 25;

pub fn px(units: i64) -> Px {
    Px(units * E8)
}

pub fn hour(h: i64) -> Ts {
    Ts(T0.0 + h * HOUR)
}

pub fn mirror(units: i64) -> i64 {
    LO + HI - units
}

pub fn policy() -> LsmPolicy {
    LsmPolicy::v3_initial()
}

pub fn ctx(available_at: Ts) -> LsmContext {
    LsmContext {
        tick: Px(E8 / 10),
        available_at,
    }
}

/// Open, high, low, close in whole quote units.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Ohlc(pub i64, pub i64, pub i64, pub i64);

impl Ohlc {
    /// The a = ABOVE twin: prices reflected through the zone centre, high and low swapped.
    pub fn mirrored(self) -> Ohlc {
        let Ohlc(open, high, low, close) = self;
        Ohlc(mirror(open), mirror(low), mirror(high), mirror(close))
    }

    pub fn oriented(self, a: ApproachSide) -> Ohlc {
        match a {
            ApproachSide::Below => self,
            ApproachSide::Above => self.mirrored(),
        }
    }
}

pub fn flip(a: ApproachSide) -> ApproachSide {
    match a {
        ApproachSide::Below => ApproachSide::Above,
        ApproachSide::Above => ApproachSide::Below,
    }
}

pub fn bar(tf: Tf, open_time: Ts, ohlc: Ohlc) -> Fallible<Bar> {
    let Ohlc(open, high, low, close) = ohlc;
    Ok(Bar::try_from(BarFields {
        series_id: SeriesId {
            venue: Venue::BinanceUm,
            symbol: Symbol::BTC,
            origin: SeriesOrigin::Native,
        },
        tf,
        open_time,
        open: px(open),
        high: px(high),
        low: px(low),
        close: px(close),
        volume: Vol(0),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })?)
}

/// 1H bar opening at `hour(h)`.
pub fn h1(h: i64, ohlc: Ohlc) -> Fallible<Bar> {
    bar(Tf::H1, hour(h), ohlc)
}

/// 1m bar opening `minute` minutes into hour `h`.
pub fn m1(h: i64, minute: i64, ohlc: Ohlc) -> Fallible<Bar> {
    bar(Tf::M1, Ts(hour(h).0 + minute * MINUTE), ohlc)
}

pub fn view_id(level: u64) -> ViewId {
    ViewId {
        level_id: LevelId(level),
        sub_index: 7,
    }
}

/// 1H view `[lo, hi]` of parent `level` (floor mid, `A_s` = 100).
pub fn entry(level: u64, lo: i64, hi: i64, position: RelativePosition) -> Fallible<ViewEntry> {
    let anchor_member = MapMember {
        parent: LevelId(level),
        symbol: Symbol::BTC,
        tf: Tf::H4,
        source: MemberSource::SwingPivot,
        kind: AnchorKind::High,
        anchor: px(hi),
        formed_at: hour(-100),
        available_at: hour(-95),
    };
    let view = ZoneView::try_from(ZoneViewFields {
        view_id: view_id(level),
        stf: Tf::H1,
        lo: px(lo),
        hi: px(hi),
        mid: Px(px(lo).0 + (px(hi).0 - px(lo).0) / 2),
        a_s_f64: A_S,
        grade: Grade::Major,
        blocking: true,
        relative_position: position,
    })?;
    Ok(ViewEntry {
        view,
        members: vec![anchor_member],
        anchor_member,
        role_uncertain: false,
        line: None,
    })
}

/// D-70: overlay view id of parent `level` (the overlay `sub_index` marker).
pub fn overlay_id(level: u64) -> ViewId {
    ViewId {
        level_id: LevelId(level),
        sub_index: ViewId::OVERLAY_SUB_INDEX,
    }
}

/// D-70: a 1H EMA20 overlay view `[lo, hi]` of parent `level` (Minor, non-blocking).
pub fn overlay_entry(
    level: u64,
    lo: i64,
    hi: i64,
    position: RelativePosition,
) -> Fallible<ViewEntry> {
    let mid = Px(px(lo).0 + (px(hi).0 - px(lo).0) / 2);
    let anchor_member = MapMember {
        parent: LevelId(level),
        symbol: Symbol::BTC,
        tf: Tf::H1,
        source: MemberSource::IndicatorLine,
        kind: AnchorKind::Center,
        anchor: mid,
        formed_at: hour(-1),
        available_at: hour(-1),
    };
    let view = ZoneView::try_from(ZoneViewFields {
        view_id: overlay_id(level),
        stf: Tf::H1,
        lo: px(lo),
        hi: px(hi),
        mid,
        a_s_f64: A_S,
        grade: Grade::Minor,
        blocking: false,
        relative_position: position,
    })?;
    Ok(ViewEntry {
        view,
        members: vec![anchor_member],
        anchor_member,
        role_uncertain: false,
        line: Some(AnchorLine::Ema20),
    })
}

/// The fixture zone `[LO, HI]` as parent 1.
pub fn zone_entry(position: RelativePosition) -> Fallible<ViewEntry> {
    entry(1, LO, HI, position)
}

pub fn view_set(decision_at: Ts, views: Vec<ViewEntry>) -> Fallible<ViewSet> {
    view_set_with(decision_at, views, Vec::new())
}

/// [`view_set`] with D-70 overlay views.
pub fn view_set_with(
    decision_at: Ts,
    views: Vec<ViewEntry>,
    overlays: Vec<ViewEntry>,
) -> Fallible<ViewSet> {
    Ok(ViewSet {
        symbol: Symbol::BTC,
        stf: Tf::H1,
        decision_at,
        a_s: A_S,
        scales: compute_view_scales(A_S, &MapPolicy::v3_initial())?,
        mo1: Mo1Status::Ready,
        views,
        excluded: Vec::new(),
        overlays,
    })
}

/// The fixture zone frozen at A = 100, ε = 25.
pub fn frozen_geom() -> Fallible<EpisodeGeom> {
    Ok(EpisodeGeom::try_from(EpisodeGeomFields {
        lo: px(LO),
        hi: px(HI),
        mid: px(MID),
        eps: px(EPS),
        a_f64: A_S,
    })?)
}

/// Track of the fixture zone in `phase` with approach side `a`, last close = `hour(1)`, previous
/// close `prev`, events emitted before (expiry not silent); TESTING / HELD / BROKEN_PROV carry the frozen geometry and episode 1.
pub fn track(phase: LsmPhase, a: ApproachSide, prev: i64) -> Fallible<LevelTrack> {
    let in_episode = matches!(
        phase,
        LsmPhase::Testing | LsmPhase::Held | LsmPhase::BrokenProv
    );
    let state = LsmState {
        track_id: LevelTrackId(1),
        view_id: view_id(1),
        stf: Tf::H1,
        phase,
        a,
        episode_id: EpisodeId(u64::from(in_episode)),
        geom: if in_episode {
            Some(frozen_geom()?)
        } else {
            None
        },
        break_id: None,
        accept_count: u32::from(phase == LsmPhase::BrokenProv),
        dwell: 0,
        retest_count: 0,
        fail_count: 0,
        departure_ok: false,
        pending_expire: false,
        role_uncertain: false,
        role_history: Vec::new(),
        touch_id: None,
    };
    let progress = LsmProgress {
        last_stf_close: Some(hour(1)),
        last_intrabar_close: Some(hour(1)),
        prev_stf_close: Some(px(prev)),
        // A track with history: its expiry is not silent.
        emitted: true,
        ..LsmProgress::default()
    };
    Ok(LevelTrack { state, progress })
}

/// `(row, kind)` of each event, in order.
pub fn rows_kinds(events: &[LevelEvent]) -> Vec<(LsmRow, LevelEventKind)> {
    events
        .iter()
        .map(|event| (event.lsm_row, event.kind))
        .collect()
}

/// A book of the given views driven hour by hour: `close` applies the 1H close of the current
/// hour with the view set built at that close, `minute` a 1m bar inside the current hour.
pub struct Runner {
    pub book: LsmBook,
    pub views: Vec<ViewEntry>,
    /// D-70 overlay views of the next view sets.
    pub overlays: Vec<ViewEntry>,
    /// Hour whose bar is open.
    pub hour: i64,
}

impl Runner {
    /// Registers `views` at the close of hour 0 (price `close`); hour 1 is then open.
    pub fn start(views: Vec<ViewEntry>, close: i64) -> Fallible<(Runner, Vec<LevelEvent>)> {
        let mut runner = Runner {
            book: LsmBook::create(Symbol::BTC, Tf::H1)?,
            views,
            overlays: Vec::new(),
            hour: 0,
        };
        let events = runner.close(Ohlc(close, close, close, close))?;
        Ok((runner, events))
    }

    pub fn minute(&mut self, minute: i64, ohlc: Ohlc) -> Fallible<Vec<LevelEvent>> {
        let bar = m1(self.hour, minute, ohlc)?;
        let in_force = self.book.last_close.unwrap_or(hour(self.hour));
        let views = view_set_with(in_force, self.views.clone(), self.overlays.clone())?;
        let close = bar.close_time()?;
        Ok(self
            .book
            .apply_intrabar_bar(&views, &bar, &ctx(close), &policy())?)
    }

    pub fn close_with(
        &mut self,
        ohlc: Ohlc,
        range_source: RangeSource,
    ) -> Fallible<Vec<LevelEvent>> {
        Ok(self.close_step(ohlc, range_source)?.events)
    }

    /// The close's full step output (events and the final states of expired tracks).
    pub fn close_step(&mut self, ohlc: Ohlc, range_source: RangeSource) -> Fallible<LsmCloseStep> {
        let bar = h1(self.hour, ohlc)?;
        let close = bar.close_time()?;
        let views = view_set_with(close, self.views.clone(), self.overlays.clone())?;
        let stf_close = StfClose::Closed {
            bar: &bar,
            range_source,
        };
        let step = self
            .book
            .apply_stf_close(stf_close, Some(&views), &ctx(close), &policy())?;
        self.hour += 1;
        Ok(step)
    }

    pub fn close(&mut self, ohlc: Ohlc) -> Fallible<Vec<LevelEvent>> {
        self.close_with(ohlc, RangeSource::Intrabar)
    }

    /// The current hour's bar is GAPPED (L20); the hour advances.
    pub fn gap(&mut self) -> Fallible<Vec<LevelEvent>> {
        let bar_ref = h1(self.hour, Ohlc(LO, LO, LO, LO))?.bar_ref()?;
        let at = bar_ref.close_time;
        let events =
            self.book
                .apply_stf_close(StfClose::Gapped { bar_ref }, None, &ctx(at), &policy())?;
        self.hour += 1;
        Ok(events.events)
    }

    pub fn state(&self, level: u64) -> Fallible<LsmState> {
        let track = self.book.read_track(view_id(level));
        Ok(track.ok_or("track of the view")?.state.clone())
    }
}
