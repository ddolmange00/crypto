//! History ownership for the same scenario driver: immutable replay range or admitted live bars.
//! The live owner updates the existing bar SSOT and persistent producer reducer; it does not
//! rebuild the producer timeline at each close or read future preloaded bars.
//!
//! 15m sTF (STRATEGY D-50): an owned lane set with 15m runs on a book that keeps 15m bars
//! ([`BarBook::create_with_m15`]) and a producer stream that owns a 15m series
//! ([`MapStream::create_with_m15`]); 15m bars then flow from the book to the stream like every
//! map timeframe ([`BarBook::read_tracked_tfs`]) and are bounded by the same `max_bars_per_tf`.
//! Without 15m nothing here changes.
use crypto_domain::bar::Bar;
use crypto_domain::num::Ts;
use crypto_map::producers::{MapStream, PitFacts, StreamLimits};

use super::ReplaySettings;
use crate::dump::DumpError;
use crate::dump::book::BarBook;
use crate::dump::map_close::{
    FactsMemo, FactsSource, MapSettings, ReplayGroup, compute_warm_up_months,
};

pub(super) mod borrowed_snapshot;
pub(super) mod snapshot;

enum HistoryBook<'a> {
    Borrowed(&'a BarBook),
    Owned(Box<BarBook>),
}
enum ProducerState<'a> {
    Replay(FactsMemo<'a>),
    Stream {
        stream: MapStream<'a>,
        held: Option<PitFacts>,
        pending: Vec<Bar>,
        seed_at: Ts,
        /// Capability derived only from the immutable normalized original seed.
        seed_native_tail: Option<Ts>,
        seed_tail_consumed: bool,
        limits: StreamLimits,
    },
}

pub(super) struct DriverHistory<'a> {
    source_binding: Result<crypto_domain::ids::Digest32, String>,
    book: HistoryBook<'a>,
    producer: ProducerState<'a>,
    failed: Option<String>,
    /// A restore base authenticates the original seed, but cannot supply trading facts.
    restoring: bool,
}

fn refuse(detail: impl ToString) -> DumpError {
    DumpError::History(detail.to_string())
}

impl<'a> DriverHistory<'a> {
    pub(super) fn borrowed(
        book: &'a BarBook,
        settings: ReplaySettings<'a>,
        last_close: Ts,
    ) -> Self {
        let map = MapSettings {
            venue: settings.venue,
            symbol: settings.symbol,
            stf: settings
                .stfs
                .first()
                .copied()
                .unwrap_or(crypto_domain::time::Tf::H1),
            tick: settings.tick,
            warm_up_months: compute_warm_up_months(settings.map),
            policy: settings.map,
            with_members: false,
            lsm_eps_k: settings.lsm.eps_k,
        };
        let memo = FactsMemo::new(ReplayGroup::new(
            book,
            &map,
            settings.history_start,
            last_close,
        ));
        let source_binding = memo
            .immutable_history_binding()
            .map_err(|error| error.to_string());
        Self {
            source_binding,
            book: HistoryBook::Borrowed(book),
            failed: None,
            restoring: false,
            producer: ProducerState::Replay(memo),
        }
    }

    pub(super) fn owned(
        book: BarBook,
        settings: ReplaySettings<'a>,
        seed_at: Ts,
        limits: StreamLimits,
    ) -> Result<Self, DumpError> {
        let mut history = Self::owned_restore_base(book, settings, seed_at, limits)?;
        let seed: Vec<Bar> = history
            .book()
            .read_tracked_tfs()
            .flat_map(|tf| {
                history
                    .book()
                    .read_closed(tf, settings.history_start, seed_at)
                    .unwrap_or_default()
                    .iter()
                    .cloned()
            })
            .collect();
        if let ProducerState::Stream {
            stream,
            held,
            seed_native_tail,
            ..
        } = &mut history.producer
        {
            *held = Some(
                stream
                    .apply_closed_current(&seed, seed_native_tail.unwrap_or(seed_at))
                    .map_err(refuse)?,
            );
        }
        history.restoring = false;
        Ok(history)
    }

    /// Normalize/hash the original seed without rebuilding a producer that a checked checkpoint
    /// immediately replaces. Read, append and capture stay refused until owner restoration.
    pub(super) fn owned_restore_base(
        mut book: BarBook,
        settings: ReplaySettings<'a>,
        seed_at: Ts,
        limits: StreamLimits,
    ) -> Result<Self, DumpError> {
        if book.source().venue != settings.venue
            || book.source().symbol != settings.symbol
            || settings.history_start > seed_at
        {
            return Err(refuse(
                "owned history identity or seed interval does not match its lane",
            ));
        }
        let m15 = settings.stfs.contains(&crypto_domain::time::Tf::M15);
        if m15 != book.is_tracking_m15() {
            // D-50: a 15m lane needs the seed's 15m bars, and only a 15m lane may keep them.
            return Err(refuse(
                "owned history 15m bars do not match its 15m sTF (D-50)",
            ));
        }
        if book
            .latest_minute_close()
            .is_some_and(|close| close > seed_at)
        {
            return Err(refuse(
                "owned history includes native bars after its seed cut",
            ));
        }
        book.materialize_through(seed_at)?;
        book.trim_before(settings.history_start);
        let seed_native_tail = if book.read_seed_tail_reconstruction_ready(seed_at) {
            book.latest_minute_close()
        } else {
            None
        };
        let stream = if m15 {
            MapStream::create_with_m15(settings.symbol, settings.tick, settings.map, limits)
        } else {
            MapStream::new(settings.symbol, settings.tick, settings.map, limits)
        }
        .map_err(refuse)?;
        let map = MapSettings {
            venue: settings.venue,
            symbol: settings.symbol,
            stf: settings
                .stfs
                .first()
                .copied()
                .unwrap_or(crypto_domain::time::Tf::H1),
            tick: settings.tick,
            warm_up_months: compute_warm_up_months(settings.map),
            policy: settings.map,
            with_members: false,
            lsm_eps_k: settings.lsm.eps_k,
        };
        // Original native seed after materialization and trim, before admitted live updates.
        let source_binding = crate::dump::facts::calculate_history_binding(
            &book,
            &map,
            settings.history_start,
            seed_at,
        )
        .map_err(|error| error.to_string());
        Ok(Self {
            source_binding,
            book: HistoryBook::Owned(Box::new(book)),
            failed: None,
            restoring: true,
            producer: ProducerState::Stream {
                stream,
                held: None,
                pending: Vec::new(),
                seed_at,
                seed_native_tail,
                seed_tail_consumed: false,
                limits,
            },
        })
    }

    pub(super) fn book(&self) -> &BarBook {
        match &self.book {
            HistoryBook::Borrowed(book) => book,
            HistoryBook::Owned(book) => book,
        }
    }

    pub(super) fn read_seed_tail_reconstruction_ready(&self) -> bool {
        self.failed.is_none()
            && !self.restoring
            && matches!(
                &self.producer,
                ProducerState::Stream { seed_at, seed_native_tail: Some(_), seed_tail_consumed: false, .. }
                    if self.book().read_seed_tail_reconstruction_ready(*seed_at)
            )
    }

    pub(super) fn apply_minute(&mut self, bar: &Bar) -> Result<(), DumpError> {
        self.check_failure()?;
        let result = self.append_minute(bar);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
        }
        result
    }

    fn append_minute(&mut self, bar: &Bar) -> Result<(), DumpError> {
        let (
            HistoryBook::Owned(book),
            ProducerState::Stream {
                pending,
                seed_at,
                seed_native_tail,
                seed_tail_consumed,
                limits,
                ..
            },
        ) = (&mut self.book, &mut self.producer)
        else {
            return Ok(());
        };
        let close = bar.close_time()?;
        let reconstruct = close == *seed_at && seed_native_tail.is_some() && !*seed_tail_consumed;
        let records = if reconstruct {
            let records = book.apply_seed_tail_checked(bar, *seed_at)?;
            *seed_tail_consumed = true;
            records
        } else {
            if close <= *seed_at {
                return Err(refuse("owned live minute does not follow seed cut"));
            }
            if seed_native_tail.is_some() && !*seed_tail_consumed {
                return Err(refuse(
                    "unadmitted original seed tail must precede subsequent minutes",
                ));
            }
            book.apply_minute(bar.clone())?;
            book.materialize_through(close)?
        };
        for record in records {
            if !book.read_tracked_tfs().any(|tf| tf == record.tf()) {
                continue;
            }
            if record.is_revision() && !reconstruct {
                return Err(refuse(
                    "owned map history revision requires explicit reconstruction",
                ));
            }
            if record.status() == crypto_data::bars::BarStatus::Finalized
                && let Some(bar) = record.bar()
            {
                pending.push(bar.clone());
            }
        }
        for tf in book.read_tracked_tfs() {
            if book
                .read_closed(tf, Ts(i64::MIN), close)
                .is_some_and(|bars| bars.len() > limits.max_bars_per_tf)
            {
                return Err(refuse("owned history capacity reached; rebase required"));
            }
        }
        let tracked = book.read_tracked_tfs().count();
        if pending.len() > limits.max_bars_per_tf.saturating_mul(tracked) {
            return Err(refuse(
                "owned pending history capacity reached; decision cut required",
            ));
        }
        Ok(())
    }

    pub(super) fn read(&mut self, at: Ts) -> Result<(&BarBook, FactsSource<'_, 'a>), DumpError> {
        self.check_failure()?;
        if let Err(error) = self.prepare(at) {
            self.failed = Some(error.to_string());
            return Err(error);
        }
        let book = match &self.book {
            HistoryBook::Borrowed(book) => *book,
            HistoryBook::Owned(book) => book,
        };
        let facts = match &mut self.producer {
            ProducerState::Replay(memo) => FactsSource::Memo(memo),
            ProducerState::Stream { held, .. } => FactsSource::Snapshot(
                held.as_ref()
                    .ok_or_else(|| refuse("missing stream snapshot"))?,
            ),
        };
        Ok((book, facts))
    }

    fn prepare(&mut self, at: Ts) -> Result<(), DumpError> {
        if let ProducerState::Stream {
            seed_at,
            seed_native_tail: Some(_),
            seed_tail_consumed: false,
            ..
        } = &self.producer
            && at >= *seed_at
        {
            return Err(refuse(
                "original seed tail is not admitted at this map close",
            ));
        }
        if let ProducerState::Stream {
            stream,
            held,
            pending,
            ..
        } = &mut self.producer
            && held.as_ref().is_none_or(|facts| facts.decision_at() != at)
        {
            // Drop shared lineages before advancing to avoid copying old facts on mutation.
            *held = None;
            // Past first-layer revisions are rebuildable from the original seed/Tape. Scenario
            // and campaign owners retain their own pins; this current-cut producer is not them.
            *held = Some(stream.apply_closed_current(pending, at).map_err(refuse)?);
            pending.clear();
        }
        Ok(())
    }

    fn check_failure(&self) -> Result<(), DumpError> {
        self.check_restore_eligible()?;
        if self.restoring {
            return Err(refuse(
                "original history awaits authenticated checkpoint restoration",
            ));
        }
        Ok(())
    }

    fn check_restore_eligible(&self) -> Result<(), DumpError> {
        match &self.failed {
            Some(error) => Err(refuse(format!("history refused earlier: {error}"))),
            None => Ok(()),
        }
    }

    pub(super) fn clear(&mut self) {
        match &mut self.producer {
            ProducerState::Replay(memo) => memo.clear(),
            ProducerState::Stream { held, .. } => *held = None,
        }
    }

    pub(super) fn take_load_us(&mut self) -> Option<u64> {
        match &mut self.producer {
            ProducerState::Replay(memo) => memo.group_mut().take_load_us(),
            ProducerState::Stream { .. } => None,
        }
    }
}
