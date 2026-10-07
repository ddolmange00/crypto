//! Symbol execution/trigger input owners; driver history and reducer books remain separate.
use super::*;
use crate::kernel::event::MarkFact;
use crate::kernel::feed::TriggerSeriesSnapshot;
use crate::replay::market_input::{MarketInputSnapshot, MarketInputState};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Venue;
use serde::{Deserialize, Serialize};

fn require(ok: bool, rule: &'static str) -> Result<(), KernelError> {
    if ok {
        Ok(())
    } else {
        Err(KernelError::Batch(format!("symbol input snapshot: {rule}")))
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrackRecordSnapshot {
    pub track_id: LevelTrackId,
    pub phase: LsmPhase,
    pub phase_since: Ts,
    pub episode_start: Ts,
    pub gapped_episode: bool,
    pub episode: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SymbolInputSnapshot {
    pub symbol: Symbol,
    pub feed: TriggerSeriesSnapshot,
    pub market: MarketInputSnapshot,
    pub marks: Vec<MarkFact>,
    pub closed: Vec<(usize, bool)>,
    pub tracks: Vec<TrackRecordSnapshot>,
    /// Physical order and logical retention cursor both matter; do not resurrect the stale prefix.
    pub recent_events: Vec<LevelEvent>,
    pub recent_event_start: usize,
}

pub(crate) struct PreparedSymbolInput {
    feed: TriggerSeries,
    market: MarketInputState,
    marks: BTreeMap<Ts, MarkMinute>,
    closed: Vec<(usize, bool)>,
    tracks: BTreeMap<LevelTrackId, TrackRecord>,
    recent_events: Vec<LevelEvent>,
    recent_event_start: usize,
}

fn mark_snapshot(m: &MarkMinute) -> MarkFact {
    let ohlc = |b: crypto_shadow::protection::MarkBar| MarkOhlc {
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
    };
    MarkFact {
        open_time: m.open_time,
        ws: m.ws.map(ohlc),
        sampled: m.sampled.map(ohlc),
        official: m.official.map(|b| (ohlc(b.bar), b.received_at)),
        last: m.last.map(ohlc),
    }
}

impl SymbolLane<'_> {
    pub fn capture_input_snapshot(
        &self,
        venue: Venue,
        at: Ts,
    ) -> Result<SymbolInputSnapshot, KernelError> {
        Ok(SymbolInputSnapshot {
            symbol: self.symbol,
            feed: self.feed.capture_snapshot_checked(at)?,
            market: self.driver.market.capture_snapshot(
                venue,
                self.symbol,
                at,
                self.driver.market_policy,
            ),
            marks: self.marks.values().map(mark_snapshot).collect(),
            closed: self.closed.clone(),
            tracks: self
                .tracks
                .iter()
                .map(|(id, r)| TrackRecordSnapshot {
                    track_id: *id,
                    phase: r.phase,
                    phase_since: r.facts.phase_since,
                    episode_start: r.facts.episode_start,
                    gapped_episode: r.facts.gapped_episode,
                    episode: r.episode,
                })
                .collect(),
            recent_events: self.recent_events.clone(),
            recent_event_start: self.recent_event_start,
        })
    }

    /// Standalone owner import; full kernel recovery uses prepare/apply across all symbols.
    pub fn restore_input_snapshot_checked(
        &mut self,
        saved: SymbolInputSnapshot,
        venue: Venue,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<(), KernelError> {
        let prepared = self.prepare_input_snapshot(saved, venue, at, limits)?;
        self.apply_input_snapshot(prepared);
        Ok(())
    }

    pub(crate) fn prepare_input_snapshot(
        &self,
        s: SymbolInputSnapshot,
        venue: Venue,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<PreparedSymbolInput, KernelError> {
        let count = [
            s.marks.len(),
            s.closed.len(),
            s.tracks.len(),
            s.recent_events.len(),
        ]
        .into_iter()
        .try_fold(0usize, |n, k| n.checked_add(k));
        require(
            s.symbol == self.symbol
                && count.is_some_and(|n| n <= limits.max_entries)
                && s.recent_event_start <= s.recent_events.len(),
            "owner/allocation/cursor differs",
        )?;
        let feed = TriggerSeries::restore_snapshot_checked(
            s.feed,
            venue,
            self.symbol,
            at,
            limits.max_entries,
        )?;
        let market = MarketInputState::restore_snapshot_checked(
            s.market,
            venue,
            self.symbol,
            at,
            &self.driver.market_policy,
            limits.max_entries,
        )
        .map_err(|e| KernelError::Batch(e.to_string()))?;
        require(
            s.marks.windows(2).all(|w| w[0].open_time < w[1].open_time),
            "duplicate/unordered marks",
        )?;
        let mut marks = BTreeMap::new();
        for fact in s.marks {
            let m = fact.to_minute();
            require(
                m.is_well_formed()
                    && Tf::M1.is_bar_open(m.open_time)?
                    && Tf::M1.bar_close(m.open_time)? <= at
                    && m.official.is_none_or(|o| o.received_at <= at),
                "future/malformed mark",
            )?;
            marks.insert(m.open_time, m);
        }
        let lane_count = self.driver.lanes().len();
        require(
            s.closed.iter().all(|(i, _)| *i < lane_count)
                && s.closed.windows(2).all(|w| w[0].0 < w[1].0),
            "pending lane index differs",
        )?;
        require(
            s.tracks.windows(2).all(|w| w[0].track_id < w[1].track_id)
                && s.tracks
                    .iter()
                    .all(|t| t.phase_since <= at && t.episode_start <= at),
            "duplicate/future track history",
        )?;
        require(
            s.recent_events.iter().all(|e| {
                e.bar_ref.symbol == self.symbol
                    && e.bar_ref.close_time <= e.available_at
                    && e.available_at <= at
            }),
            "foreign/future retained event",
        )?;
        let tracks = s
            .tracks
            .into_iter()
            .map(|t| {
                (
                    t.track_id,
                    TrackRecord {
                        phase: t.phase,
                        episode: t.episode,
                        facts: TrackFacts {
                            phase_since: t.phase_since,
                            episode_start: t.episode_start,
                            gapped_episode: t.gapped_episode,
                        },
                    },
                )
            })
            .collect();
        Ok(PreparedSymbolInput {
            feed,
            market,
            marks,
            closed: s.closed,
            tracks,
            recent_events: s.recent_events,
            recent_event_start: s.recent_event_start,
        })
    }

    pub(crate) fn apply_input_snapshot(&mut self, s: PreparedSymbolInput) {
        self.feed = s.feed;
        self.driver.market = s.market;
        self.marks = s.marks;
        self.closed = s.closed;
        self.tracks = s.tracks;
        self.recent_events = s.recent_events;
        self.recent_event_start = s.recent_event_start;
    }
}
