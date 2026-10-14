//! Line contracts of `lsm dump` (`super` module docs): `crypto.v3.lsm_dump.event.v1` (one
//! `LevelEvent`), `crypto.v3.lsm_dump.close.v1` (one sTF close: counts, trend, error).
//!
//! Decisions (canon silent):
//! - Event geometry: `view_*` = the event's view in the view set built at that close (close steps),
//!   else in the view set in force (intrabar steps, and a view absent at the close: L18 / L19);
//!   `track_id` / `touch_id` come from the event itself (`touch_id` = the track's touch after the
//!   row, or the touch an ending row resolves); `geom`, `phase_after` and `a_after` = the track after the whole step (`None` once an EXPIRED
//!   track is dropped; after an identity-drift re-bind in that step they show the fresh track, so
//!   read an event's own transition from `kind` / `lsm_row`, not from `a_after`).
//! - Trend line: ① direction readings of the card sTF, 4H (`flow`), D1 and W1 over the run's bars
//!   closed by `T`, `map_bias` · source (STATE-03, W1 passed as measured, never MISSING), and the
//!   card-sTF `TrendContext` when the close has a view set. ② location reads the view set at `T`
//!   with `A_s`; its cost units are not reported — v3 has no round-trip cost model yet (EXEC-00),
//!   so `compute_location` gets the e8 unit as the cost divisor and only the ATR-unit rooms and
//!   `near_major` are written. ④ maturity is evaluated without the leg-target BREAK_FAIL input (the
//!   leg-target zone is a card fact). ⑤ hazard = the LSM phase of the view holding the defending
//!   swing (`select_defense_view`); `opposite_accept` = the zone's last role flip is against the
//!   trend and came after the defending swing formed (an ACCEPT through it, STATE-02).
use crypto_domain::bar::Bar;
use crypto_domain::level::{
    ApproachSide, HeldShape, LevelEvent, LevelEventKind, LsmPhase, LsmRow, ZoneView,
};
use crypto_domain::num::{Px, Ts};
use crypto_domain::time::Tf;
use crypto_domain::trend::{
    Direction, Hazard, Health, MapBias, MapBiasSource, Maturity, TrendContext,
};
use crypto_map::alignment::{MapFrame, build_map_frame_leaning};
use crypto_map::lsm::LsmBook;
use crypto_map::lsm::LsmError;
use crypto_map::policy::{MapPolicy, TrendPolicy};
use crypto_map::trend::location::{LocationInput, compute_location, select_defense_view};
use crypto_map::trend::maturity::evaluate_maturity;
use crypto_map::trend::{
    DefenseZoneState, TfTrend, TrendError, assess_trend, build_trend_context, evaluate_hazard,
};
use crypto_map::views::ViewSet;
use crypto_store::lake::venue_name;
use serde::Serialize;

use super::super::DumpError;
use super::super::book::BarBook;
use super::super::map_close::{MapClose, MapCloseError, MapSettings};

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
    /// `LevelTrackId` as 16 lowercase hex digits: the event's track (stable across view re-keys).
    pub track_id: String,
    /// LSM `TouchId` of the event as 16 lowercase hex digits: the track's touch after the row, or
    /// the touch an ending row resolves (null without touch lineage).
    pub touch_id: Option<String>,
    /// Parent `LevelId` of the event's view as 16 lowercase hex digits.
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

/// A `u64` id (level, track, touch) as 16 lowercase hex digits.
fn format_level_id(id: u64) -> String {
    format!("{id:016x}")
}

/// The event line of `event` (module docs: view lookup in `built`, then `fallback`; track after the
/// step).
pub fn build_event_line(
    lsm: &LsmBook,
    map: &MapSettings<'_>,
    event: &LevelEvent,
    (built, fallback): (Option<&ViewSet>, Option<&ViewSet>),
) -> LsmEventLine {
    let view_id = event.view_id;
    let view = built
        .and_then(|set| set.read_view(view_id))
        .or_else(|| fallback.and_then(|set| set.read_view(view_id)))
        .map(|entry| &entry.view);
    let track = lsm.read_track(view_id).map(|track| &track.state);
    let geom = track.and_then(|state| state.geom).map(|geom| GeomLine {
        lo_e8: geom.lo.0,
        hi_e8: geom.hi.0,
        mid_e8: geom.mid.0,
        eps_e8: geom.eps.0,
        a_f64: geom.a_f64,
    });
    LsmEventLine {
        schema: LSM_EVENT_SCHEMA,
        venue: venue_name(map.venue),
        symbol: map.symbol.code(),
        stf: event.stf,
        track_id: format_level_id(event.track_id.0),
        touch_id: event.touch_id.map(|touch| format_level_id(touch.0)),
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
    }
}

/// Everything a close line reports besides the trend.
pub struct CloseParts<'a> {
    pub close: Ts,
    pub stf_bar: Option<&'a Bar>,
    pub applied: Option<&'a MapClose>,
    pub error: Option<String>,
    pub refusals: Vec<String>,
    pub events: u64,
}

/// The close line (`crypto.v3.lsm_dump.close.v1`).
pub(super) fn build_close_line(
    lsm: &LsmBook,
    map: &MapSettings<'_>,
    parts: CloseParts<'_>,
    trend: Result<TrendReport, TrendError>,
) -> LsmCloseLine {
    let (trend, trend_error) = match trend {
        Ok(report) => (Some(report.line), None),
        Err(error) => (None, Some(error.to_string())),
    };
    let refusals = parts.refusals;
    let error = match (parts.error, refusals.is_empty()) {
        (error, true) => error,
        (Some(error), false) => Some(format!("{error}; lsm: {}", refusals.join("; "))),
        (None, false) => Some(format!("lsm: {}", refusals.join("; "))),
    };
    let applied = parts.applied;
    LsmCloseLine {
        schema: LSM_CLOSE_SCHEMA,
        venue: venue_name(map.venue),
        symbol: map.symbol.code(),
        stf: map.stf,
        t_us: parts.close.0,
        close_e8: parts.stf_bar.map(|bar| bar.close.0),
        a_s_f64: applied.map(|map_close| map_close.a_s),
        views: applied.map_or(0, |map_close| map_close.card.views.views.len()),
        tracks: lsm.tracks.len(),
        events: parts.events,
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

/// Inputs of one trend reading at `close`.
#[derive(Clone, Copy)]
pub struct TrendRequest<'a> {
    pub book: &'a BarBook,
    pub history_start: Ts,
    pub map: &'a MapPolicy,
    pub trend: &'a TrendPolicy,
    /// Card sTF.
    pub stf: Tf,
    pub close: Ts,
    /// Read only the last `n` confirmed bars of each TF (`None` = the whole history since
    /// `history_start`; the scenario replay bounds the per-close cost with it).
    pub trend_bars: Option<usize>,
}

/// One trend reading: the line, the card-sTF context (with a view set) and the card-sTF reading.
#[derive(Debug, Clone)]
pub struct TrendReport {
    pub line: TrendLine,
    pub context: Option<TrendContext>,
    /// Card-sTF reading; its swing indices index [`read_trend_bars`] of the same request.
    pub card: TfTrend,
}

/// The confirmed `tf` bars a trend reading of `request` reads.
pub fn read_trend_bars<'a>(request: &TrendRequest<'a>, tf: Tf) -> &'a [Bar] {
    let bars = request
        .book
        .read_closed(tf, request.history_start, request.close)
        .unwrap_or_default();
    match request.trend_bars {
        Some(n) => &bars[bars.len().saturating_sub(n)..],
        None => bars,
    }
}

/// ① of the card sTF, 4H, D1 and W1, the map frame, and the card context when `views` (the view
/// set in force and the reference price) is given (module docs).
pub fn compute_trend(
    request: &TrendRequest<'_>,
    views: Option<(&ViewSet, Px)>,
    lsm: &LsmBook,
) -> Result<TrendReport, TrendError> {
    let assess = |tf: Tf| {
        let bars = read_trend_bars(request, tf);
        assess_trend(tf, bars, request.close, request.map, request.trend)
    };
    let card = assess(request.stf)?;
    let mut others = Vec::new();
    for tf in [Tf::H4, Tf::D1, Tf::W1] {
        if tf != request.stf {
            others.push(assess(tf)?);
        }
    }
    let direction_of = |tf: Tf| {
        std::iter::once(&card)
            .chain(&others)
            .find(|trend| trend.tf == tf)
            .map_or(Direction::Unknown, |trend| trend.direction)
    };
    // D-1 ①: the lean of D1's EMA order and slope (`trend.bias_turn`; none on the earlier arms).
    let d1_lean = std::iter::once(&card)
        .chain(&others)
        .find(|trend| trend.tf == Tf::D1 && request.trend.bias_turn)
        .and_then(|trend| {
            crypto_map::trend::read_ema_slope_lean(
                trend.readings.ema_fast,
                trend.readings.ema_slow,
                trend.readings.slope_atr_per_bar,
            )
        });
    let frame = build_map_frame_leaning(
        direction_of(Tf::D1),
        d1_lean,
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
    let context = match views {
        Some((set, price)) => {
            let context = build_card_context(request, (&card, &frame), set, price, lsm)?;
            line.context = Some(ContextLine::build(&context));
            Some(context)
        }
        None => None,
    };
    Ok(TrendReport {
        line,
        context,
        card,
    })
}

fn build_card_context(
    request: &TrendRequest<'_>,
    (card, frame): (&TfTrend, &MapFrame),
    set: &ViewSet,
    price: Px,
    lsm: &LsmBook,
) -> Result<TrendContext, TrendError> {
    let views: Vec<ZoneView> = set.views.iter().map(|entry| entry.view).collect();
    let side = card.structure.side();
    let location = compute_location(
        &LocationInput {
            views: &views,
            price,
            a_s: set.a_s,
            atr_tf: set.a_s,
            // No v3 cost model yet: the cost units are not reported (module docs).
            round_trip_cost: Px(1),
            side,
        },
        request.map,
    )?;
    let maturity = evaluate_maturity(card, location.near_major, false, request.trend)?;
    // Trend side `Up` defends a support (an ACCEPT down through it flips it to RESISTANCE);
    // `Down` mirrored.
    let against = side.map(|side| match side {
        crypto_map::trend::TrendSide::Up => crypto_domain::level::StructuralRole::Resistance,
        crypto_map::trend::TrendSide::Down => crypto_domain::level::StructuralRole::Support,
    });
    let defense = card.structure.defending_swing().and_then(|swing| {
        let view_id = select_defense_view(&views, swing.price)?;
        let track = lsm.read_track(view_id)?;
        Some(DefenseZoneState {
            phase: track.state.phase,
            // STATE-02 `original_thesis_invalid`: an ACCEPT against the trend through the
            // defending zone after its swing formed (the flip the ACCEPT wrote into the zone's
            // role history). Before, this was never set and hazard CONFIRMED was unreachable
            // (⚠-9; 2026-10-14 pre-shadow review G-3).
            opposite_accept: track.state.role_history.last().is_some_and(|change| {
                Some(change.to) == against && change.at >= swing.available_at
            }),
        })
    });
    let hazard = evaluate_hazard(defense);
    Ok(build_trend_context(card, location, maturity, hazard, frame))
}
