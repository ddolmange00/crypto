//! Line contracts of `lsm dump` (`super` module docs): `crypto.v3.lsm_dump.event.v1` (one
//! `LevelEvent`), `crypto.v3.lsm_dump.close.v1` (one sTF close: counts, trend, error).
//!
//! Decisions (canon silent):
//! - Event geometry: `view_*` = the event's view in the view set built at that close (close steps),
//!   else in the view set in force (intrabar steps, and a view absent at the close: L18 / L19);
//!   `geom`, `phase_after` and `a_after` = the track after the whole step (`None` once an EXPIRED
//!   track is dropped; after an identity-drift re-bind in that step they show the fresh track, so
//!   read an event's own transition from `kind` / `lsm_row`, not from `a_after`).
//! - Trend line: ① direction readings of the card sTF, 4H (`flow`), D1 and W1 over the run's bars
//!   closed by `T`, `map_bias` · source (STATE-03, W1 passed as measured, never MISSING), and the
//!   card-sTF `TrendContext` when the close has a view set. ② location reads the view set at `T`
//!   with `A_s`; its cost units are not reported — v3 has no round-trip cost model yet (EXEC-00),
//!   so `compute_location` gets the e8 unit as the cost divisor and only the ATR-unit rooms and
//!   `near_major` are written. ④ maturity is evaluated without the leg-target BREAK_FAIL input (the
//!   leg-target zone is a card fact). ⑤ hazard = the LSM phase of the view holding the defending
//!   swing (`select_defense_view`) with `opposite_accept = false` (the direction of an ACCEPT
//!   against the trend is not tracked here).
use crypto_domain::bar::Bar;
use crypto_domain::level::{
    ApproachSide, HeldShape, LevelEvent, LevelEventKind, LsmPhase, LsmRow, ZoneView,
};
use crypto_domain::num::{Px, Ts};
use crypto_domain::time::Tf;
use crypto_domain::trend::{
    Direction, Hazard, Health, MapBias, MapBiasSource, Maturity, TrendContext,
};
use crypto_map::alignment::{MapFrame, build_map_frame};
use crypto_map::lsm::LsmError;
use crypto_map::trend::location::{LocationInput, compute_location, select_defense_view};
use crypto_map::trend::maturity::evaluate_maturity;
use crypto_map::trend::{
    DefenseZoneState, TfTrend, TrendError, assess_trend, build_trend_context, evaluate_hazard,
};
use crypto_map::views::ViewSet;
use crypto_store::lake::venue_name;
use serde::Serialize;

use super::super::DumpError;
use super::super::map_close::{MapClose, MapCloseError};
use super::LsmRun;

pub const LSM_EVENT_SCHEMA: &str = "crypto.v3.lsm_dump.event.v1";
pub const LSM_CLOSE_SCHEMA: &str = "crypto.v3.lsm_dump.close.v1";

/// Frozen episode geometry of a track.
#[derive(Debug, Clone, Copy, Serialize)]
pub struct GeomLine {
    pub lo_e8: i64,
    pub hi_e8: i64,
    pub mid_e8: i64,
    pub eps_e8: i64,
    pub a_f64: f64,
}

/// One `LevelEvent` (`crypto.v3.lsm_dump.event.v1`).
#[derive(Debug, Clone, Serialize)]
pub struct LsmEventLine {
    pub schema: &'static str,
    pub venue: &'static str,
    pub symbol: &'static str,
    pub stf: Tf,
    /// Parent `LevelId` as 16 lowercase hex digits.
    pub level_id: String,
    pub sub_index: u32,
    pub kind: LevelEventKind,
    pub lsm_row: LsmRow,
    pub held_shape: Option<HeldShape>,
    pub gapped: bool,
    pub retest_hold: bool,
    pub retest: bool,
    pub episode_id: u64,
    pub bar_tf: Tf,
    pub bar_open_us: i64,
    pub bar_close_us: i64,
    pub available_at_us: i64,
    pub view_lo_e8: Option<i64>,
    pub view_hi_e8: Option<i64>,
    pub view_mid_e8: Option<i64>,
    pub phase_after: Option<LsmPhase>,
    pub a_after: Option<ApproachSide>,
    pub geom: Option<GeomLine>,
}

/// ① readings of one TF.
#[derive(Debug, Clone, Serialize)]
pub struct TfReadingLine {
    pub tf: Tf,
    pub direction: Direction,
    pub ema_fast_f64: Option<f64>,
    pub ema_slow_f64: Option<f64>,
    pub slope_atr_per_bar_f64: Option<f64>,
    /// `Up` · `Down` · `Mixed` (last two highs and lows), null below two of each.
    pub pattern: Option<String>,
    pub health: Health,
    pub atr_f64: Option<f64>,
    pub last_bar_close_us: Option<i64>,
}

/// The trend of one close.
#[derive(Debug, Clone, Serialize)]
pub struct TrendLine {
    /// Card sTF, 4H, D1, W1 (4H once on a 4H card).
    pub readings: Vec<TfReadingLine>,
    pub map_bias: MapBias,
    pub map_bias_source: MapBiasSource,
    pub flow: Direction,
    /// Card-sTF context (module docs); null when the close has no view set.
    pub context: Option<ContextLine>,
}

/// The card-sTF `TrendContext` without the cost units of ② (module docs).
#[derive(Debug, Clone, Serialize)]
pub struct ContextLine {
    pub tf: Tf,
    pub direction: Direction,
    pub health: Health,
    pub maturity: Maturity,
    pub hazard: Hazard,
    pub near_major: bool,
    /// Room to the nearest MAJOR blocking view above / below, in `A_s` units.
    pub room_up_atr_f64: Option<f64>,
    pub room_down_atr_f64: Option<f64>,
}

impl ContextLine {
    fn build(context: &TrendContext) -> ContextLine {
        let location = &context.location;
        ContextLine {
            tf: context.tf,
            direction: context.direction,
            health: context.health,
            maturity: context.maturity,
            hazard: context.hazard,
            near_major: location.near_major,
            room_up_atr_f64: location.room_up.map(|room| room.atr_units_f64),
            room_down_atr_f64: location.room_down.map(|room| room.atr_units_f64),
        }
    }
}

/// One sTF close (`crypto.v3.lsm_dump.close.v1`).
#[derive(Debug, Clone, Serialize)]
pub struct LsmCloseLine {
    pub schema: &'static str,
    pub venue: &'static str,
    pub symbol: &'static str,
    pub stf: Tf,
    pub t_us: i64,
    /// Close of the sTF bar closing at `T` (null when it is GAPPED or missing).
    pub close_e8: Option<i64>,
    pub a_s_f64: Option<f64>,
    /// Views of the set built at `T` (0 when the close has none) and tracks after the close.
    pub views: usize,
    pub tracks: usize,
    /// Events of this interval's 1m bars and of this close.
    pub events: u64,
    pub trend: Option<TrendLine>,
    pub trend_error: Option<String>,
    pub error: Option<String>,
}

pub(super) fn refuse_lsm(error: LsmError) -> DumpError {
    DumpError::Argument {
        name: "stf",
        value: error.to_string(),
        rule: "an sTF the LSM book accepts (1H or 4H)",
    }
}

pub(super) fn refuse_map(error: MapCloseError) -> DumpError {
    DumpError::Argument {
        name: "stf",
        value: error.to_string(),
        rule: "a map timeframe the bar book holds",
    }
}

fn format_level_id(level_id: u64) -> String {
    format!("{level_id:016x}")
}

/// The event line of `event` (module docs: view lookup, track after the step).
pub(super) fn build_event_line(
    run: &LsmRun<'_, '_>,
    event: &LevelEvent,
    built: Option<&ViewSet>,
) -> Result<LsmEventLine, DumpError> {
    let view_id = event.view_id;
    let view = built
        .and_then(|set| set.read_view(view_id))
        .or_else(|| run.views.as_ref().and_then(|set| set.read_view(view_id)))
        .map(|entry| &entry.view);
    let track = run.lsm.read_track(view_id).map(|track| &track.state);
    let geom = track.and_then(|state| state.geom).map(|geom| GeomLine {
        lo_e8: geom.lo.0,
        hi_e8: geom.hi.0,
        mid_e8: geom.mid.0,
        eps_e8: geom.eps.0,
        a_f64: geom.a_f64,
    });
    let map = &run.settings.map;
    Ok(LsmEventLine {
        schema: LSM_EVENT_SCHEMA,
        venue: venue_name(map.venue),
        symbol: run.symbol().code(),
        stf: event.stf,
        level_id: format_level_id(view_id.level_id.0),
        sub_index: view_id.sub_index,
        kind: event.kind,
        lsm_row: event.lsm_row,
        held_shape: event.held_shape,
        gapped: event.gapped,
        retest_hold: event.retest_hold,
        retest: event.retest,
        episode_id: event.episode_id.0,
        bar_tf: event.bar_ref.tf,
        bar_open_us: event.bar_ref.open_time.0,
        bar_close_us: event.bar_ref.close_time.0,
        available_at_us: event.available_at.0,
        view_lo_e8: view.map(|view| view.lo.0),
        view_hi_e8: view.map(|view| view.hi.0),
        view_mid_e8: view.map(|view| view.mid.0),
        phase_after: track.map(|state| state.phase),
        a_after: track.map(|state| state.a),
        geom,
    })
}

/// The close line of `close` (resets the run's per-close event count and refusals).
pub(super) fn build_close_line(
    run: &mut LsmRun<'_, '_>,
    close: Ts,
    stf_bar: Option<&Bar>,
    applied: Option<&MapClose>,
    error: Option<String>,
) -> LsmCloseLine {
    let (trend, trend_error) = match build_trend_line(run, close, stf_bar, applied) {
        Ok(trend) => (Some(trend), None),
        Err(error) => (None, Some(error.to_string())),
    };
    let refusals = std::mem::take(&mut run.refusals);
    let error = match (error, refusals.is_empty()) {
        (error, true) => error,
        (Some(error), false) => Some(format!("{error}; lsm: {}", refusals.join("; "))),
        (None, false) => Some(format!("lsm: {}", refusals.join("; "))),
    };
    let map = &run.settings.map;
    LsmCloseLine {
        schema: LSM_CLOSE_SCHEMA,
        venue: venue_name(map.venue),
        symbol: run.symbol().code(),
        stf: map.stf,
        t_us: close.0,
        close_e8: stf_bar.map(|bar| bar.close.0),
        a_s_f64: applied.map(|map_close| map_close.a_s),
        views: applied.map_or(0, |map_close| map_close.card.views.views.len()),
        tracks: run.lsm.tracks.len(),
        events: std::mem::take(&mut run.close_events),
        trend,
        trend_error,
        error,
    }
}

fn build_reading_line(trend: &TfTrend) -> TfReadingLine {
    let readings = &trend.readings;
    TfReadingLine {
        tf: trend.tf,
        direction: trend.direction,
        ema_fast_f64: readings.ema_fast,
        ema_slow_f64: readings.ema_slow,
        slope_atr_per_bar_f64: readings.slope_atr_per_bar,
        pattern: readings.pattern.map(|pattern| format!("{pattern:?}")),
        health: trend.health,
        atr_f64: trend.atr,
        last_bar_close_us: trend.last_bar_close.map(|close| close.0),
    }
}

/// ① of the card sTF, 4H, D1 and W1, the map frame, and the card context (module docs).
fn build_trend_line(
    run: &LsmRun<'_, '_>,
    close: Ts,
    stf_bar: Option<&Bar>,
    applied: Option<&MapClose>,
) -> Result<TrendLine, TrendError> {
    let settings = run.settings;
    let map = &settings.map;
    let assess = |tf: Tf| {
        let bars = run.book.read_closed(tf, settings.history_start, close);
        assess_trend(
            tf,
            bars.unwrap_or_default(),
            close,
            map.policy,
            settings.trend,
        )
    };
    let card = assess(map.stf)?;
    let mut others = Vec::new();
    for tf in [Tf::H4, Tf::D1, Tf::W1] {
        if tf != map.stf {
            others.push(assess(tf)?);
        }
    }
    let direction_of = |tf: Tf| {
        std::iter::once(&card)
            .chain(&others)
            .find(|trend| trend.tf == tf)
            .map_or(Direction::Unknown, |trend| trend.direction)
    };
    let frame = build_map_frame(
        direction_of(Tf::D1),
        Some(direction_of(Tf::W1)),
        direction_of(Tf::H4),
    );
    let mut line = TrendLine {
        readings: std::iter::once(&card)
            .chain(&others)
            .map(build_reading_line)
            .collect(),
        map_bias: frame.map_bias,
        map_bias_source: frame.map_bias_source,
        flow: frame.flow,
        context: None,
    };
    if let (Some(map_close), Some(bar)) = (applied, stf_bar) {
        let context = build_card_context(run, &card, &frame, map_close, bar.close)?;
        line.context = Some(ContextLine::build(&context));
    }
    Ok(line)
}

fn build_card_context(
    run: &LsmRun<'_, '_>,
    card: &TfTrend,
    frame: &MapFrame,
    map_close: &MapClose,
    price: Px,
) -> Result<TrendContext, TrendError> {
    let settings = run.settings;
    let views: Vec<ZoneView> = map_close
        .card
        .views
        .views
        .iter()
        .map(|entry| entry.view)
        .collect();
    let side = card.structure.side();
    let location = compute_location(
        &LocationInput {
            views: &views,
            price,
            a_s: map_close.a_s,
            atr_tf: map_close.a_s,
            // No v3 cost model yet: the cost units are not reported (module docs).
            round_trip_cost: Px(1),
            side,
        },
        settings.map.policy,
    )?;
    let maturity = evaluate_maturity(card, location.near_major, false, settings.trend)?;
    let defense = card
        .structure
        .defending_swing()
        .and_then(|swing| select_defense_view(&views, swing.price))
        .and_then(|view_id| run.lsm.read_track(view_id))
        .map(|track| DefenseZoneState {
            phase: track.state.phase,
            opposite_accept: false,
        });
    let hazard = evaluate_hazard(defense);
    Ok(build_trend_context(card, location, maturity, hazard, frame))
}
