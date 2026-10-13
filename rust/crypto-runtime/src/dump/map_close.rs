//! One `map dump` line (`crypto.v3.map_dump.v1`, `super` module docs): the card's views at an sTF
//! close `T` (producers → `members::build_card_views`), the active levels and, with `--members`,
//! the card members. A close that cannot be computed is an error line, never a silent skip: its
//! history meets a `NOT_COLLECTED` / `REFUSED` span, its sTF bar is GAPPED or missing (OBS-05 L20),
//! D1 is below `map.min_history` (NOT_READY), `A_s` has no value (its ATR window holds a hole), or
//! a kernel step refused.
//!
//! History of a close `T` (decided here): the FINALIZED bars opening at or after `S_T` = the MO1
//! open [`compute_warm_up_months`] months before the month of `T`, closed by `T`. `S_T` depends on
//! `T` only, so a close's line does not depend on `--from` (two ranges agree on their common
//! closes) and the cost per close stays bounded. Zone identities (`level_id`) are those of that
//! history: a zone whose founding member is older than `S_T` gets the identity of its oldest member
//! inside it, so identities are stable within a month and may change at a month boundary.
//!
//! Producer facts ([`FactsSource`]): the closes of one month share `S_T`, so their histories are
//! prefixes of one history and a [`ReplayGroup`] loads the producers once over it
//! (`crypto_map::producers::MapReplay`, PIT prefix property) and advances close by close — the
//! same facts as `build_pit_facts` over each close's own history ([`FactsSource::PerClose`], the
//! oracle the tests compare with). Decision: when the replay of a group refuses to load (a series
//! or timeline refusal somewhere in the group's history), each close of the group falls back to its
//! own `build_pit_facts`, so a close before the refused bar keeps its map and a later one gets the
//! refusal it would get alone.
use std::collections::BTreeSet;

use crypto_domain::bar::Bar;
use crypto_domain::error::ContractError;
use crypto_domain::ids::ViewId;
use crypto_domain::level::{Grade, RelativePosition};
use crypto_domain::num::{Dur, NumError, Px, Rate, Ts};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::{Tf, TimeError};
use crypto_map::atr::{AtrError, compute_wilder_atr};
use crypto_map::blocking::{BlockingError, evaluate_mo1_status};
use crypto_map::lsm::geometry::compute_eps;
use crypto_map::member::{AnchorKind, MapMember, MemberSource};
use crypto_map::members::{
    CardMap, CardViewInput, MemberError, build_card_views, compute_months_back,
};
use crypto_map::overlay::{OverlayInput, build_overlay_views};
use crypto_map::policy::{ChurnRule, Lookback, LsmPolicy, MapPolicy};
use crypto_map::producers::{ProducerError, ProducerInput};
use crypto_map::targets::{ActiveLevels, select_active_levels};
use crypto_map::views::ViewEntry;
use crypto_store::lake::venue_name;
use serde::Serialize;

use super::UnreadKind;
use super::book::BarBook;
pub use super::facts::{FactsMemo, FactsSource, GroupReport, ReplayGroup, compute_elapsed_us};

pub const MAP_DUMP_SCHEMA: &str = "crypto.v3.map_dump.v1";

/// Settings of one map close (the dump's, or a test's with another policy).
#[derive(Debug, Clone, Copy)]
pub struct MapSettings<'p> {
    pub venue: Venue,
    pub symbol: Symbol,
    pub stf: Tf,
    /// Period-level width floor (`super::map` module docs, `--tick`).
    pub tick: Px,
    pub warm_up_months: u32,
    pub policy: &'p MapPolicy,
    pub with_members: bool,
    /// `lsm.eps_k`: ε = max(tick, eps_k · A_s) of `map.churn` (read only while the churn rule is on,
    /// ablation ⑭).
    pub lsm_eps_k: Rate,
}

/// Months of history a close reads before its month (module docs): the largest of every
/// `map.lookback` of both cards (`Days(d)` → ⌈(d + seed) / 28⌉ months, seed = (`map.atr` + 1 +
/// the largest `map.pivot_k`) weeks, the widest bar a Days lookback searches), the MO1 and D1
/// `map.min_history` (D1 bars / 28), and `map.atr` + 2 months (the ATR of the previous-month
/// period levels). An undefined value adds nothing (the kernel refuses it where it needs it). §12
/// initial values: max(36, ⌈(365 + 20 · 7) / 28⌉ = 19, 24, ⌈365 / 28⌉ = 14, 16) = 36.
pub fn compute_warm_up_months(policy: &MapPolicy) -> u32 {
    let pivot_tfs = [Tf::W1, Tf::D1, Tf::H4, Tf::H1];
    let pivot_k = pivot_tfs
        .into_iter()
        .filter_map(|tf| policy.pivot_k.get(tf))
        .max();
    let seed_weeks = policy
        .atr_period
        .saturating_add(1)
        .saturating_add(pivot_k.unwrap_or(0));
    let seed_days = seed_weeks.saturating_mul(7);
    let mut months = policy.atr_period.saturating_add(2);
    let lookbacks = policy
        .lookback
        .h1_card
        .iter()
        .chain(&policy.lookback.h4_card)
        .chain(&policy.m15.lookback);
    for (_, lookback) in lookbacks {
        let needed = match lookback {
            Lookback::Days(days) => days.saturating_add(seed_days).div_ceil(28),
            Lookback::Months(count) => *count,
        };
        months = months.max(needed);
    }
    let history = &policy.min_history;
    let d1_months = history.d1.map(|bars| bars.div_ceil(28));
    months
        .max(history.mo1.unwrap_or(0))
        .max(d1_months.unwrap_or(0))
}

/// First 15m bar a run with a 15m sTF keeps (STRATEGY D-50, `super::book` module docs): the 15m
/// open `max(map.m15.stf_window_days, trend_bars × 15m)` before the run's first close, so the first
/// 15m card reads the same `A_s` window and trend bars as every later one. `None` without a 15m
/// sTF (the book keeps no 15m bars).
pub fn compute_m15_history_start(
    stfs: &[Tf],
    policy: &MapPolicy,
    first_close: Ts,
    trend_bars: usize,
) -> Result<Option<Ts>, super::DumpError> {
    if !stfs.contains(&Tf::M15) {
        return Ok(None);
    }
    let bar = Dur(15 * Dur::MINUTE.0);
    let window = Dur::DAY.checked_mul(i64::from(policy.m15.stf_window_days))?;
    let bars = i64::try_from(trend_bars)
        .map_err(|_| super::DumpError::History("trend_bars exceeds i64".into()))?;
    let trend = bar.checked_mul(bars)?;
    let span = if trend.0 > window.0 { trend } else { window };
    Ok(Some(Tf::M15.bar_open(first_close.checked_sub(span)?)?))
}

/// `S_T`: the MO1 open `warm_up_months` before the month of `decision_at` (module docs).
pub fn compute_history_start(decision_at: Ts, warm_up_months: u32) -> Result<Ts, MemberError> {
    compute_months_back(Tf::MO1.bar_open(decision_at)?, warm_up_months)
}

/// One view of a map line.
#[derive(Debug, Clone, Serialize)]
pub struct ViewLine {
    /// Parent `LevelId` as 16 lowercase hex digits.
    pub level_id: String,
    pub sub_index: u32,
    pub lo_e8: i64,
    pub hi_e8: i64,
    pub mid_e8: i64,
    pub grade: Grade,
    pub blocking: bool,
    pub relative_position: RelativePosition,
}

/// One card member of a map line (`--members`).
#[derive(Debug, Clone, Serialize)]
pub struct MemberLine {
    pub source: MemberSource,
    pub kind: AnchorKind,
    pub tf: Tf,
    pub anchor_e8: i64,
    pub formed_at_us: i64,
    pub available_at_us: i64,
    pub level_id: String,
}

/// One sTF close (`crypto.v3.map_dump.v1`).
#[derive(Debug, Clone, Serialize)]
pub struct MapLine {
    pub schema: &'static str,
    pub venue: &'static str,
    pub symbol: &'static str,
    pub stf: Tf,
    pub t_us: i64,
    /// Close of the sTF bar closing at `T` (null when it is GAPPED or missing).
    pub close_e8: Option<i64>,
    pub a_s_f64: Option<f64>,
    /// Views ascending by `lo`.
    pub views: Vec<ViewLine>,
    /// Index into `views` of the active level below / above the close.
    pub active_below: Option<usize>,
    pub active_above: Option<usize>,
    pub error: Option<String>,
    /// `--members` only (empty on an error line).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub members: Option<Vec<MemberLine>>,
}

/// Why one close has no map (the text of its error line).
#[derive(Debug, thiserror::Error)]
pub enum MapCloseError {
    #[error(
        "history [{t0_us}, {t1_us}) meets the unread {kind:?} span [{span_t0_us}, {span_t1_us}): {reason}"
    )]
    Unread {
        t0_us: i64,
        t1_us: i64,
        kind: UnreadKind,
        span_t0_us: i64,
        span_t1_us: i64,
        reason: String,
    },
    #[error("the {stf:?} bar closing at {at_us} is GAPPED or missing (OBS-05 L20)")]
    StfBar { stf: Tf, at_us: i64 },
    #[error("A_s has no value at {at_us}: its ATR window holds a GAPPED bar or is warming up")]
    AtrUnavailable { at_us: i64 },
    #[error("{tf:?} is not a map timeframe")]
    NotMapTf { tf: Tf },
    #[error("bar count exceeds u32")]
    Count,
    #[error(transparent)]
    Blocking(#[from] BlockingError),
    #[error(transparent)]
    Atr(#[from] AtrError),
    #[error(transparent)]
    Producer(#[from] ProducerError),
    #[error(transparent)]
    Member(#[from] MemberError),
    #[error(transparent)]
    Time(#[from] TimeError),
    #[error(transparent)]
    Contract(#[from] ContractError),
    #[error(transparent)]
    Num(#[from] NumError),
    /// D-70 overlay view build.
    #[error(transparent)]
    Overlay(#[from] crypto_map::views::ViewError),
}

/// The map of one computed close.
pub struct MapClose {
    pub a_s: f64,
    pub card: CardMap,
    pub active: ActiveLevels,
}

/// One close's map request beside the book: the close, the start of the history it reads and the
/// views the LSM marks `role_uncertain` (`ViewInput::role_uncertain`; empty for `map dump`).
#[derive(Debug, Clone, Copy)]
pub struct CloseRequest<'r> {
    pub decision_at: Ts,
    pub history_start: Ts,
    pub role_uncertain: &'r BTreeSet<ViewId>,
}

/// The line of the close `decision_at` over the bars `book` holds, facts computed for this close
/// alone ([`FactsSource::PerClose`]).
pub fn build_map_line(book: &BarBook, settings: &MapSettings<'_>, decision_at: Ts) -> MapLine {
    build_map_line_from(book, settings, decision_at, &mut FactsSource::PerClose)
}

/// The line of the close `decision_at` with the producer facts of `facts` (module docs).
pub fn build_map_line_from(
    book: &BarBook,
    settings: &MapSettings<'_>,
    decision_at: Ts,
    facts: &mut FactsSource<'_, '_>,
) -> MapLine {
    let mut line = MapLine {
        schema: MAP_DUMP_SCHEMA,
        venue: venue_name(settings.venue),
        symbol: settings.symbol.code(),
        stf: settings.stf,
        t_us: decision_at.0,
        close_e8: None,
        a_s_f64: None,
        views: Vec::new(),
        active_below: None,
        active_above: None,
        error: None,
        members: settings.with_members.then(Vec::new),
    };
    let role_uncertain = BTreeSet::new();
    let computed = find_stf_bar(book, settings.stf, decision_at).and_then(|stf_bar| {
        line.close_e8 = stf_bar.map(|bar| bar.close.0);
        let request = CloseRequest {
            decision_at,
            history_start: compute_history_start(decision_at, settings.warm_up_months)?,
            role_uncertain: &role_uncertain,
        };
        compute_map_close(book, settings, &request, stf_bar, facts)
    });
    match computed {
        Ok(map) => apply_map(&mut line, &map, settings.with_members),
        Err(error) => line.error = Some(error.to_string()),
    }
    line
}

/// The FINALIZED sTF bar closing exactly at `decision_at`, if any.
pub fn find_stf_bar(
    book: &BarBook,
    stf: Tf,
    decision_at: Ts,
) -> Result<Option<&Bar>, MapCloseError> {
    let bars = book
        .read_closed(stf, Ts(i64::MIN), decision_at)
        .ok_or(MapCloseError::NotMapTf { tf: stf })?;
    match bars.last() {
        Some(bar) if bar.close_time()? == decision_at => Ok(Some(bar)),
        _ => Ok(None),
    }
}

/// The map of the close `request.decision_at` over the history `[request.history_start, T]`
/// (module docs; `stf_bar` = [`find_stf_bar`]).
pub fn compute_map_close(
    book: &BarBook,
    settings: &MapSettings<'_>,
    request: &CloseRequest<'_>,
    stf_bar: Option<&Bar>,
    facts: &mut FactsSource<'_, '_>,
) -> Result<MapClose, MapCloseError> {
    let (stf, policy) = (settings.stf, settings.policy);
    let (decision_at, history_start) = (request.decision_at, request.history_start);
    validate_history(book, history_start, decision_at)?;
    let at_us = decision_at.0;
    let stf_bar = stf_bar.ok_or(MapCloseError::StfBar { stf, at_us })?;
    let read = |tf: Tf| {
        let bars = book.read_closed(tf, history_start, decision_at);
        bars.ok_or(MapCloseError::NotMapTf { tf })
    };
    let stf_bars = read_stf_window(book, settings, history_start, decision_at)?;
    let (mo1, d1) = (read(Tf::MO1)?, read(Tf::D1)?);
    let count = |bars: &[Bar]| u32::try_from(bars.len()).map_err(|_| MapCloseError::Count);
    let mo1_status = evaluate_mo1_status(count(mo1)?, count(d1)?, policy)?;
    let a_s = compute_wilder_atr(stf_bars, policy.atr_period)?;
    let a_s = a_s.ok_or(MapCloseError::AtrUnavailable { at_us })?;
    let (symbol, tick) = (settings.symbol, settings.tick);
    let input = ProducerInput {
        symbol,
        decision_at,
        tick,
        bars: book.read_map_bars(history_start, decision_at),
    };
    let facts = facts.fetch_facts(&input, policy)?;
    let card = CardViewInput {
        stf,
        a_s,
        reference_px: stf_bar.close,
        stf_bars,
        mo1: mo1_status,
        churn_eps: match policy.churn {
            ChurnRule::Off => None,
            ChurnRule::On { .. } => Some(compute_a_multiple_eps(settings, a_s)?),
        },
        role_uncertain: request.role_uncertain,
    };
    let mut card = build_card_views(&facts, &card, policy)?;
    // D-70: the indicator overlay views beside the structure views of this close.
    if policy.overlay.enabled {
        let m15_bars = if book.is_tracking_m15() {
            book.read_closed(Tf::M15, history_start, decision_at)
        } else {
            None
        };
        let input = OverlayInput {
            symbol,
            stf,
            decision_at,
            a_s,
            reference_px: stf_bar.close,
            stf_bars,
            m15_bars,
            h1_bars: read(Tf::H1)?,
            members: &card.members,
            structure: &card.views.views,
            max_width: card.views.scales.max_width,
        };
        card.views.overlays = build_overlay_views(&input, &policy.overlay)?;
        card.views.validate_invariants()?;
    }
    let active = select_active_levels(&card.views, stf_bar.close);
    Ok(MapClose { a_s, card, active })
}

/// The confirmed sTF bars a card reads (`A_s`, fatigue τ, churn): the whole history `[S_T, T]` for
/// 1H · 4H; the trailing `map.m15.stf_window_days` for 15m (D-50 — 15m bars are 4× the 1H count,
/// and the Wilder ATR over 384 bars no longer depends on the window start, `M15CardPolicy`).
fn read_stf_window<'b>(
    book: &'b BarBook,
    settings: &MapSettings<'_>,
    history_start: Ts,
    decision_at: Ts,
) -> Result<&'b [Bar], MapCloseError> {
    let stf = settings.stf;
    let from = if stf == Tf::M15 {
        let days = i64::from(settings.policy.m15.stf_window_days);
        let window_start = decision_at.checked_sub(Dur::DAY.checked_mul(days)?)?;
        window_start.max(history_start)
    } else {
        history_start
    };
    book.read_closed(stf, from, decision_at)
        .ok_or(MapCloseError::NotMapTf { tf: stf })
}

/// ε = max(tick, `lsm.eps_k` · A_s), ceil (OBS-04 척도; `crypto_map::lsm::geometry::compute_eps`).
fn compute_a_multiple_eps(settings: &MapSettings<'_>, a_s: f64) -> Result<Px, MapCloseError> {
    let lsm = LsmPolicy {
        eps_k: settings.lsm_eps_k,
        ..LsmPolicy::v3_initial()
    };
    Ok(compute_eps(a_s, settings.tick, &lsm)?)
}

/// The history `[S_T, T)` meets no `NOT_COLLECTED` / `REFUSED` span (module docs).
fn validate_history(book: &BarBook, start: Ts, decision_at: Ts) -> Result<(), MapCloseError> {
    let (t0_us, t1_us) = (start.0, decision_at.0);
    match book.find_unread(t0_us, t1_us, false) {
        None => Ok(()),
        Some(span) => Err(MapCloseError::Unread {
            t0_us,
            t1_us,
            kind: span.kind,
            span_t0_us: span.t0_us,
            span_t1_us: span.t1_us,
            reason: span.reason.clone(),
        }),
    }
}

fn apply_map(line: &mut MapLine, map: &MapClose, with_members: bool) {
    let views = &map.card.views.views;
    let index_of = |view_id: Option<ViewId>| {
        view_id.and_then(|id| views.iter().position(|entry| entry.view.view_id == id))
    };
    line.a_s_f64 = Some(map.a_s);
    line.views = views.iter().map(build_view_line).collect();
    line.active_below = index_of(map.active.below);
    line.active_above = index_of(map.active.above);
    if with_members {
        line.members = Some(map.card.members.iter().map(build_member_line).collect());
    }
}

fn build_view_line(entry: &ViewEntry) -> ViewLine {
    let view = &entry.view;
    ViewLine {
        level_id: format!("{:016x}", view.view_id.level_id.0),
        sub_index: view.view_id.sub_index,
        lo_e8: view.lo.0,
        hi_e8: view.hi.0,
        mid_e8: view.mid.0,
        grade: view.grade,
        blocking: view.blocking,
        relative_position: view.relative_position,
    }
}

fn build_member_line(member: &MapMember) -> MemberLine {
    MemberLine {
        source: member.source,
        kind: member.kind,
        tf: member.tf,
        anchor_e8: member.anchor.0,
        formed_at_us: member.formed_at.0,
        available_at_us: member.available_at.0,
        level_id: format!("{:016x}", member.parent.0),
    }
}
