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
use std::time::Instant;

use crypto_domain::bar::Bar;
use crypto_domain::error::ContractError;
use crypto_domain::ids::ViewId;
use crypto_domain::level::{Grade, RelativePosition};
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::{Tf, TimeError};
use crypto_map::atr::{AtrError, compute_wilder_atr};
use crypto_map::blocking::{BlockingError, evaluate_mo1_status};
use crypto_map::member::{AnchorKind, MapMember, MemberSource};
use crypto_map::members::{
    CardMap, CardViewInput, MemberError, build_card_views, compute_months_back,
};
use crypto_map::policy::{Lookback, MapPolicy};
use crypto_map::producers::{
    BookCounts, MapBars, MapReplay, PitFacts, ProducerError, ProducerInput, ReplayCounts,
    build_pit_facts,
};
use crypto_map::targets::{ActiveLevels, select_active_levels};
use crypto_map::views::ViewEntry;
use crypto_store::lake::venue_name;
use serde::Serialize;

use super::UnreadKind;
use super::book::{BarBook, MAP_TFS};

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
        .chain(&policy.lookback.h4_card);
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
    let (stf_bars, mo1, d1) = (read(stf)?, read(Tf::MO1)?, read(Tf::D1)?);
    let count = |bars: &[Bar]| u32::try_from(bars.len()).map_err(|_| MapCloseError::Count);
    let mo1_status = evaluate_mo1_status(count(mo1)?, count(d1)?, policy)?;
    let a_s = compute_wilder_atr(stf_bars, policy.atr_period)?;
    let a_s = a_s.ok_or(MapCloseError::AtrUnavailable { at_us })?;
    let (w1, h4, h1) = (read(Tf::W1)?, read(Tf::H4)?, read(Tf::H1)?);
    let (symbol, tick) = (settings.symbol, settings.tick);
    let bars = MapBars {
        mo1,
        w1,
        d1,
        h4,
        h1,
    };
    let input = ProducerInput {
        symbol,
        decision_at,
        tick,
        bars,
    };
    let facts = facts.fetch_facts(&input, policy)?;
    let card = CardViewInput {
        stf,
        a_s,
        reference_px: stf_bar.close,
        stf_bars,
        mo1: mo1_status,
        churn_eps: None,
        role_uncertain: request.role_uncertain,
    };
    let card = build_card_views(&facts, &card, policy)?;
    let active = select_active_levels(&card.views, stf_bar.close);
    Ok(MapClose { a_s, card, active })
}

/// Where the producer facts of a close come from (module docs).
pub enum FactsSource<'g, 'b> {
    /// `build_pit_facts` over the close's own history (the oracle).
    PerClose,
    /// The replay of the close's group.
    Group(&'g mut ReplayGroup<'b>),
    /// The replay of the close's group, shared by several sTF cards of one close.
    Memo(&'g mut FactsMemo<'b>),
}

impl FactsSource<'_, '_> {
    fn fetch_facts(
        &mut self,
        input: &ProducerInput<'_>,
        policy: &MapPolicy,
    ) -> Result<PitFacts, ProducerError> {
        match self {
            FactsSource::PerClose => build_pit_facts(input, policy),
            FactsSource::Group(group) => group.fetch_facts(input, policy),
            FactsSource::Memo(memo) => memo.fetch_facts(input, policy),
        }
    }
}

/// A [`ReplayGroup`] whose facts at one decision time serve every card of that close (the 1H and
/// 4H cards of the scenario replay read one producer replay). The held snapshot shares the
/// replay's lineage storage, so [`FactsMemo::clear`] must run before the next close advances the
/// replay (otherwise the advance copies the lineages, `MapReplay` copy on write).
pub struct FactsMemo<'b> {
    group: ReplayGroup<'b>,
    held: Option<PitFacts>,
}

impl<'b> FactsMemo<'b> {
    pub fn new(group: ReplayGroup<'b>) -> FactsMemo<'b> {
        FactsMemo { group, held: None }
    }

    fn fetch_facts(
        &mut self,
        input: &ProducerInput<'_>,
        policy: &MapPolicy,
    ) -> Result<PitFacts, ProducerError> {
        if let Some(held) = &self.held
            && held.decision_at() == input.decision_at
        {
            return Ok(held.clone());
        }
        self.held = None;
        let facts = self.group.fetch_facts(input, policy)?;
        self.held = Some(facts.clone());
        Ok(facts)
    }

    /// Drops the held snapshot (end of a close).
    pub fn clear(&mut self) {
        self.held = None;
    }

    pub fn group_mut(&mut self) -> &mut ReplayGroup<'b> {
        &mut self.group
    }
}

/// The producer replay of closes sharing one history start `S_T` (module docs), loaded at the
/// first close that needs facts, over the bars `book` holds from `S_T` through the group's last
/// close; the load also applies the history before that close (`MapReplay::apply_before`), so a
/// close pays only its own batches.
pub struct ReplayGroup<'b> {
    book: &'b BarBook,
    policy: &'b MapPolicy,
    symbol: Symbol,
    tick: Px,
    start: Ts,
    end: Ts,
    replay: Option<Result<MapReplay<'b>, ProducerError>>,
    /// Wall time of the load, until [`ReplayGroup::take_load_us`] reads it.
    pending_load_us: Option<u64>,
    peak_live_members: usize,
}

/// Sizes of one group (`perf step --stage map`).
#[derive(Debug, Clone, Copy, Default)]
pub struct GroupReport {
    /// The replay loaded (false: no close needed facts, or the load was refused).
    pub loaded: bool,
    pub counts: ReplayCounts,
    /// Book after the group's last close.
    pub book: BookCounts,
    pub peak_live_members: usize,
}

impl<'b> ReplayGroup<'b> {
    /// The group of the closes sharing the history start `start`, the last one at `end`.
    pub fn new(
        book: &'b BarBook,
        settings: &MapSettings<'b>,
        start: Ts,
        end: Ts,
    ) -> ReplayGroup<'b> {
        ReplayGroup {
            book,
            policy: settings.policy,
            symbol: settings.symbol,
            tick: settings.tick,
            start,
            end,
            replay: None,
            pending_load_us: None,
            peak_live_members: 0,
        }
    }

    fn fetch_facts(
        &mut self,
        input: &ProducerInput<'_>,
        policy: &MapPolicy,
    ) -> Result<PitFacts, ProducerError> {
        if self.replay.is_none() {
            let clock = Instant::now();
            let loaded = self.load_replay().and_then(|mut replay| {
                replay.apply_before(input.decision_at)?;
                Ok(replay)
            });
            self.replay = Some(loaded);
            self.pending_load_us = Some(compute_elapsed_us(clock));
        }
        let facts = match &mut self.replay {
            Some(Ok(replay)) => replay.apply_through(input.decision_at),
            _ => build_pit_facts(input, policy),
        }?;
        self.peak_live_members = self.peak_live_members.max(facts.members().len());
        Ok(facts)
    }

    fn load_replay(&self) -> Result<MapReplay<'b>, ProducerError> {
        let [mo1, w1, d1, h4, h1] = MAP_TFS.map(|tf| {
            let bars = self.book.read_closed(tf, self.start, self.end);
            bars.unwrap_or_default()
        });
        let input = ProducerInput {
            symbol: self.symbol,
            decision_at: self.end,
            tick: self.tick,
            bars: MapBars {
                mo1,
                w1,
                d1,
                h4,
                h1,
            },
        };
        MapReplay::load(&input, self.policy)
    }

    /// Wall time of the load (µs) when it happened since the last call, once.
    pub fn take_load_us(&mut self) -> Option<u64> {
        self.pending_load_us.take()
    }

    pub fn report(&self) -> GroupReport {
        match &self.replay {
            Some(Ok(replay)) => GroupReport {
                loaded: true,
                counts: replay.counts(),
                book: replay.measure_book(),
                peak_live_members: self.peak_live_members,
            },
            _ => GroupReport {
                peak_live_members: self.peak_live_members,
                ..GroupReport::default()
            },
        }
    }
}

/// Wall-clock µs since `started` (runtime timing, never a kernel input), saturated.
pub fn compute_elapsed_us(started: Instant) -> u64 {
    u64::try_from(started.elapsed().as_micros()).unwrap_or(u64::MAX)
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
