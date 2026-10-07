//! Producer facts of a map close (`super::map_close` module docs "Producer facts"): computed
//! for the close alone ([`FactsSource::PerClose`], the oracle), from the replay of the close's
//! history-start group ([`ReplayGroup`]), or from one replay snapshot shared by several sTF cards of
//! one close ([`FactsMemo`], the scenario replay).
use std::time::Instant;

use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::Symbol;
use crypto_map::policy::MapPolicy;
use crypto_map::producers::{
    BookCounts, MapBars, MapReplay, PitFacts, ProducerError, ProducerInput, ReplayCounts,
    build_pit_facts,
};

use super::book::{BarBook, MAP_TFS};
use super::map_close::MapSettings;

mod snapshot;
pub use snapshot::FactsMemoSnapshot;
pub(crate) use snapshot::calculate_history_binding;

/// Where the producer facts of a close come from (module docs).
pub enum FactsSource<'g, 'b> {
    /// `build_pit_facts` over the close's own history (the oracle).
    PerClose,
    /// The replay of the close's group.
    Group(&'g mut ReplayGroup<'b>),
    /// The replay of the close's group, shared by several sTF cards of one close.
    Memo(&'g mut FactsMemo<'b>),
    /// Exact incremental snapshot shared by the lanes of this close.
    Snapshot(&'g PitFacts),
}

impl FactsSource<'_, '_> {
    pub(super) fn fetch_facts(
        &mut self,
        input: &ProducerInput<'_>,
        policy: &MapPolicy,
    ) -> Result<PitFacts, ProducerError> {
        match self {
            FactsSource::PerClose => build_pit_facts(input, policy),
            FactsSource::Group(group) => group.fetch_facts(input, policy),
            FactsSource::Memo(memo) => memo.fetch_facts(input, policy),
            FactsSource::Snapshot(facts)
                if facts.decision_at() == input.decision_at && facts.symbol() == input.symbol =>
            {
                Ok((*facts).clone())
            }
            FactsSource::Snapshot(_) => Err(ProducerError::Replay {
                rule: "incremental facts do not match the requested symbol/close",
            }),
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
    history_binding: Result<crypto_domain::ids::Digest32, String>,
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
            history_binding: snapshot::calculate_history_binding(book, settings, start, end)
                .map_err(|error| error.to_string()),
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
