//! Bar book of one dump: the bar SSOT aggregator (`crypto_data::bars`) fed month by month with
//! retention after every materialization (memory stays flat over a long range), the FINALIZED MO1 ·
//! W1 · D1 · 4H · 1H bars the map reads, and the unread spans (`super` module docs).
//!
//! 15m (STRATEGY D-50): a book built with [`BarBook::create_with_m15`] also keeps the FINALIZED 15m
//! bars opening at or after its 15m start, for a run with a 15m sTF (the 15m lane's bars and the
//! map's 15m pivots). A book built with [`BarBook::new`] keeps none and reads 15m as before (`None`),
//! so a 1H · 4H run holds, reads and snapshots exactly what it did. The owned (resident) snapshot
//! carries the 15m slot as a sixth timeframe entry only when the book keeps one; like every other
//! timeframe it is bounded by the owner's `max_bars_per_tf` (a full slot refuses and requires a
//! rebase, `replay::driver::history`), never trimmed after the seed.
//!
//! - A GAPPED interval is a hole in its series (the map producers' gap rule: only outputs whose
//!   window holds it are dropped).
//! - An interval meeting an unread span is never a bar: its minutes were not read (under NO_TRADE
//!   it would even look FINALIZED). An unread span also restarts the aggregator, so it never holds
//!   a GAPPED stretch for minutes that were never offered.
use crypto_data::bars::{BarAggregator, BarStatus, DerivedInterval, WorkingSetSize};
use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::num::{Dur, Px, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::producers::MapBars;
use crypto_store::lake::BarRow;

use super::{DumpError, UnreadKind, UnreadSpan};

mod snapshot;
pub(crate) use snapshot::artifact;
pub use snapshot::{BarBookSnapshot, BarBookTfSnapshot, UnreadKindSnapshot, UnreadSpanSnapshot};

/// Timeframes the map reads (`crypto_map::producers::MapBars`).
pub const MAP_TFS: [Tf; 5] = [Tf::MO1, Tf::W1, Tf::D1, Tf::H4, Tf::H1];

/// FINALIZED bars of one timeframe by open time, with their closes.
#[derive(Debug, Clone, Default)]
struct TfBars {
    bars: Vec<Bar>,
    closes: Vec<Ts>,
}

impl TfBars {
    fn upsert(&mut self, bar: Bar, close: Ts) {
        match self
            .bars
            .binary_search_by_key(&bar.open_time, |held| held.open_time)
        {
            Ok(index) => {
                self.bars[index] = bar;
                self.closes[index] = close;
            }
            Err(index) => {
                self.bars.insert(index, bar);
                self.closes.insert(index, close);
            }
        }
    }

    fn remove(&mut self, open_time: Ts) {
        if let Ok(index) = self
            .bars
            .binary_search_by_key(&open_time, |held| held.open_time)
        {
            self.bars.remove(index);
            self.closes.remove(index);
        }
    }
}

/// FINALIZED 15m bars opening at or after `from` (module docs).
#[derive(Debug, Clone)]
struct M15Bars {
    from: Ts,
    bars: TfBars,
}

/// Aggregator, map series and unread spans of one `(venue, symbol)` dump.
pub struct BarBook {
    source: SeriesId,
    aggregator: BarAggregator,
    series: [TfBars; 5],
    /// `Some` only for a run with a 15m sTF (module docs).
    m15: Option<M15Bars>,
    unread: Vec<UnreadSpan>,
    latest_minute_close: Option<Ts>,
}

impl BarBook {
    pub fn new(venue: Venue, symbol: Symbol) -> Result<BarBook, DumpError> {
        let source = SeriesId {
            venue,
            symbol,
            origin: SeriesOrigin::Native,
        };
        Ok(BarBook {
            source,
            aggregator: BarAggregator::new(source)?,
            series: Default::default(),
            m15: None,
            unread: Vec::new(),
            latest_minute_close: None,
        })
    }

    /// A book that also keeps the FINALIZED 15m bars opening at or after `m15_from` (module docs).
    pub fn create_with_m15(
        venue: Venue,
        symbol: Symbol,
        m15_from: Ts,
    ) -> Result<BarBook, DumpError> {
        let mut book = BarBook::new(venue, symbol)?;
        book.m15 = Some(M15Bars {
            from: Tf::M15.bar_open(m15_from)?,
            bars: TfBars::default(),
        });
        Ok(book)
    }

    /// The book keeps 15m bars (built with [`BarBook::create_with_m15`]).
    pub fn is_tracking_m15(&self) -> bool {
        self.m15.is_some()
    }

    /// The timeframes whose FINALIZED bars this book keeps: the five map timeframes, then 15m on
    /// a book that keeps it (module docs).
    pub fn read_tracked_tfs(
        &self,
    ) -> std::iter::Chain<std::array::IntoIter<Tf, 5>, std::option::IntoIter<Tf>> {
        MAP_TFS
            .into_iter()
            .chain(self.m15.is_some().then_some(Tf::M15))
    }

    /// One finalized native 1m bar of the book's source.
    pub fn apply_minute(&mut self, bar: Bar) -> Result<(), DumpError> {
        let close = bar.close_time()?;
        self.aggregator.apply_minute(bar)?;
        self.latest_minute_close =
            Some(self.latest_minute_close.map_or(close, |old| old.max(close)));
        Ok(())
    }

    /// Greatest native close ever admitted, including minutes inside an unfinished higher TF.
    pub fn latest_minute_close(&self) -> Option<Ts> {
        self.latest_minute_close
    }

    /// Read-only capability of the original normalized PIT owner. Only its sole missing tail
    /// minute can repair seed GAPPED closes; unread ranges and admitted/finalized rows stay fixed.
    pub fn read_seed_tail_reconstruction_ready(&self, seed: Ts) -> bool {
        let Ok(tail) = seed.checked_sub(Dur::MINUTE) else {
            return false;
        };
        self.latest_minute_close == Some(tail)
            && self.find_unread(tail.0, seed.0, true).is_none()
            && self
                .aggregator
                .validate_seed_tail_reconstruction(tail, seed)
                .is_ok()
    }

    /// Explicit original-seed reconstruction, delegated to the same minute/derived SSOT.
    /// The caller owns the genuine receipt; this API requires its existing LATE bar unchanged.
    pub(crate) fn apply_seed_tail_checked(
        &mut self,
        bar: &Bar,
        seed: Ts,
    ) -> Result<Vec<DerivedInterval>, DumpError> {
        if !self.read_seed_tail_reconstruction_ready(seed)
            || bar.open_time != seed.checked_sub(Dur::MINUTE)?
            || bar.close_time()? != seed
            || !bar.late
            || bar.bar_source_revision != 0
        {
            return Err(DumpError::History(
                "original unadmitted LATE seed tail differs".into(),
            ));
        }
        self.apply_minute(bar.clone())?;
        self.materialize_through(seed)
    }

    pub(crate) fn has_consumed_seed_tail(&self, seed: Ts) -> Result<bool, DumpError> {
        Ok(self.latest_minute_close.is_some_and(|close| close >= seed)
            && self.aggregator.has_consumed_seed_tail(seed)?)
    }

    pub fn source(&self) -> SeriesId {
        self.source
    }

    /// Original unread insertion order, for immutable-history checkpoint binding.
    pub fn read_unread(&self) -> &[UnreadSpan] {
        &self.unread
    }

    pub(crate) fn capture_aggregator_identity(
        &self,
    ) -> Result<crypto_domain::ids::Digest32, crypto_domain::error::ContractError> {
        self.aggregator.capture_snapshot_identity()
    }

    /// Lake rows (`bar_ohlcv.v1`) as native 1m bars, in order.
    pub fn apply_rows(&mut self, rows: &[BarRow]) -> Result<(), DumpError> {
        for row in rows {
            let revision = u32::try_from(row.revision).map_err(|_| DumpError::Revision {
                open_time_us: row.open_time_us,
                revision: row.revision,
            })?;
            let bar = Bar::try_from(BarFields {
                series_id: self.source,
                tf: Tf::M1,
                open_time: Ts(row.open_time_us),
                open: Px(row.open_e8),
                high: Px(row.high_e8),
                low: Px(row.low_e8),
                close: Px(row.close_e8),
                volume: Vol(row.volume_e8),
                finalized: true,
                bar_source_revision: revision,
                late: false,
            })?;
            self.apply_minute(bar)?;
        }
        Ok(())
    }

    /// Records a span that was not read and restarts the aggregator (module docs).
    pub fn record_unread(&mut self, span: UnreadSpan) -> Result<(), DumpError> {
        self.unread.push(span);
        self.aggregator = BarAggregator::new(self.source)?;
        Ok(())
    }

    /// Materializes through `boundary`, updates the map series, applies retention; returns the
    /// emitted records.
    pub fn materialize_through(&mut self, boundary: Ts) -> Result<Vec<DerivedInterval>, DumpError> {
        let records = self.aggregator.materialize_through(boundary)?;
        for record in &records {
            self.apply_record(record)?;
        }
        self.aggregator.apply_retention()?;
        Ok(records)
    }

    fn apply_record(&mut self, record: &DerivedInterval) -> Result<(), DumpError> {
        let tf = record.tf();
        let open = record.open_time();
        let tracked = self
            .m15
            .as_ref()
            .is_some_and(|m15| tf == Tf::M15 && open >= m15.from);
        let slot = MAP_TFS.iter().position(|map_tf| *map_tf == tf);
        if slot.is_none() && !tracked {
            return Ok(());
        }
        let close = tf.bar_close(open)?;
        let unread = self.find_unread(open.0, close.0, true).is_some();
        let series = match (slot, self.m15.as_mut()) {
            (Some(slot), _) => &mut self.series[slot],
            (None, Some(m15)) => &mut m15.bars,
            // `tracked` implies a 15m slot.
            (None, None) => return Ok(()),
        };
        match record.bar() {
            Some(bar) if record.status() == BarStatus::Finalized && !unread => {
                series.upsert(bar.clone(), close);
            }
            _ => series.remove(open),
        }
        Ok(())
    }

    /// The first unread span meeting `[t0_us, t1_us)`; `BEFORE_COVERAGE` spans only when
    /// `with_before_coverage`.
    pub fn find_unread(
        &self,
        t0_us: i64,
        t1_us: i64,
        with_before_coverage: bool,
    ) -> Option<&UnreadSpan> {
        self.unread.iter().find(|span| {
            (with_before_coverage || span.kind != UnreadKind::BeforeCoverage)
                && span.t0_us < t1_us
                && t0_us < span.t1_us
        })
    }

    /// FINALIZED `tf` bars opening at or after `from` and closed by `at`, ascending. 15m only on a
    /// book that keeps them (module docs).
    pub fn read_closed(&self, tf: Tf, from: Ts, at: Ts) -> Option<&[Bar]> {
        let slot = match MAP_TFS.iter().position(|map_tf| *map_tf == tf) {
            Some(slot) => &self.series[slot],
            None if tf == Tf::M15 => &self.m15.as_ref()?.bars,
            None => return None,
        };
        let start = slot.bars.partition_point(|bar| bar.open_time < from);
        let end = slot.closes.partition_point(|close| *close <= at).max(start);
        slot.bars.get(start..end)
    }

    /// The map's producer input bars over `[from, at]`: the five map timeframes and, on a book
    /// that keeps them, 15m (empty otherwise).
    pub fn read_map_bars(&self, from: Ts, at: Ts) -> MapBars<'_> {
        let read = move |tf: Tf| self.read_closed(tf, from, at).unwrap_or_default();
        MapBars {
            mo1: read(Tf::MO1),
            w1: read(Tf::W1),
            d1: read(Tf::D1),
            h4: read(Tf::H4),
            h1: read(Tf::H1),
            m15: read(Tf::M15),
        }
    }

    /// Drops the map bars opening before `from` (no later close reads them).
    pub fn trim_before(&mut self, from: Ts) {
        let m15 = self.m15.as_mut().map(|m15| &mut m15.bars);
        for slot in self.series.iter_mut().chain(m15) {
            let cut = slot.bars.partition_point(|bar| bar.open_time < from);
            slot.bars.drain(..cut);
            slot.closes.drain(..cut);
        }
    }

    /// Aggregator working set (retention gauge).
    pub fn read_working_set(&self) -> WorkingSetSize {
        self.aggregator.read_working_set()
    }
}
