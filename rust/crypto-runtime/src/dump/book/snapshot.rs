//! Optional owned history checkpoint. Immutable borrowed HOT history is bound externally.
//!
//! `series` holds the five map timeframes in `MAP_TFS` order, then a sixth 15m entry only for a
//! book that keeps 15m bars (D-50, `super` module docs). A book without 15m captures exactly the
//! five entries it always did (unchanged bytes and hashes); five entries restore a book without
//! 15m.
use crypto_data::bars::{BarAggregator, BarAggregatorSnapshot};
use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use serde::{Deserialize, Serialize};

use super::{BarBook, DumpError, M15Bars, MAP_TFS, TfBars, UnreadKind, UnreadSpan};
pub(crate) mod artifact;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum UnreadKindSnapshot {
    BeforeCoverage,
    NotCollected,
    Refused,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct UnreadSpanSnapshot {
    pub t0_us: i64,
    pub t1_us: i64,
    pub kind: UnreadKindSnapshot,
    pub reason: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BarBookTfSnapshot {
    pub tf: Tf,
    pub bars: Vec<BarFields>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BarBookSnapshot {
    pub schema: String,
    pub source: SeriesId,
    pub captured_at: Ts,
    pub aggregator: BarAggregatorSnapshot,
    pub series: Vec<BarBookTfSnapshot>,
    /// Original insertion order is significant to find_unread's first match.
    pub unread: Vec<UnreadSpanSnapshot>,
    pub latest_minute_close: Option<Ts>,
}

fn require(ok: bool, rule: &'static str) -> Result<(), DumpError> {
    if ok {
        Ok(())
    } else {
        Err(DumpError::History(format!("bar book snapshot: {rule}")))
    }
}

impl BarBook {
    /// Copies this owner's history only when the enclosing checkpoint requests that section.
    pub fn capture_snapshot_checked(&self, at: Ts) -> Result<BarBookSnapshot, DumpError> {
        require(
            self.latest_minute_close.is_none_or(|close| close <= at),
            "future latest minute",
        )?;
        let aggregator = self.aggregator.capture_snapshot();
        validate_aggregator_cut(&aggregator, at)?;
        let m15 = self.m15.as_ref().map(|m15| &m15.bars);
        for series in self.series.iter().chain(m15) {
            require(
                series.closes.iter().all(|close| *close <= at),
                "future map bar",
            )?;
        }
        require(
            self.unread
                .iter()
                .all(|span| span.t0_us < span.t1_us && span.t1_us <= at.0),
            "invalid/future unread span",
        )?;
        Ok(BarBookSnapshot {
            schema: "crypto.v3.BarBookSnapshot.v1".into(),
            source: self.source,
            captured_at: at,
            aggregator,
            series: self
                .read_tracked_tfs()
                .zip(self.series.iter().chain(m15))
                .map(|(tf, series)| BarBookTfSnapshot {
                    tf,
                    bars: series.bars.iter().cloned().map(Bar::into_fields).collect(),
                })
                .collect(),
            unread: self
                .unread
                .iter()
                .map(|span| UnreadSpanSnapshot {
                    t0_us: span.t0_us,
                    t1_us: span.t1_us,
                    reason: span.reason.clone(),
                    kind: match span.kind {
                        UnreadKind::BeforeCoverage => UnreadKindSnapshot::BeforeCoverage,
                        UnreadKind::NotCollected => UnreadKindSnapshot::NotCollected,
                        UnreadKind::Refused => UnreadKindSnapshot::Refused,
                    },
                })
                .collect(),
            latest_minute_close: self.latest_minute_close,
        })
    }

    /// Builds a fresh owner; closes are verifiable indices reconstructed from domain bars.
    pub fn restore_snapshot_checked(
        s: BarBookSnapshot,
        venue: Venue,
        symbol: Symbol,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<Self, DumpError> {
        let count = [
            s.series.len(),
            s.unread.len(),
            s.aggregator.minutes.len(),
            s.aggregator.pending.len(),
            s.aggregator.materialized.len(),
            s.aggregator.sealed.len(),
        ]
        .into_iter()
        .chain(s.series.iter().map(|series| series.bars.len()))
        .try_fold(0usize, |total, count| total.checked_add(count));
        let text = s.unread.iter().try_fold(s.schema.len(), |total, span| {
            total.checked_add(span.reason.len())
        });
        require(
            count.is_some_and(|n| n <= limits.max_entries)
                && text.is_some_and(|n| n <= limits.max_string_bytes),
            "caller bounds exceeded",
        )?;
        let source = SeriesId {
            venue,
            symbol,
            origin: SeriesOrigin::Native,
        };
        require(
            s.schema == "crypto.v3.BarBookSnapshot.v1"
                && s.source == source
                && s.aggregator.source == source
                && s.captured_at == at,
            "schema/source/cut differs",
        )?;
        // Five map timeframes, then 15m only for a book that kept it (module docs).
        let m15 = (s.series.len() == MAP_TFS.len() + 1).then_some(Tf::M15);
        let order: Vec<Tf> = MAP_TFS.into_iter().chain(m15).collect();
        require(
            s.series.len() == order.len(),
            "timeframe owner count differs",
        )?;
        require(
            s.latest_minute_close
                .is_none_or(|close| close <= at && Tf::M1.is_bar_open(close).unwrap_or(false)),
            "invalid/future latest minute",
        )?;
        validate_aggregator_cut(&s.aggregator, at)?;
        require(
            s.latest_minute_close.is_some()
                || (s.aggregator.first_minute.is_none()
                    && s.series.iter().all(|series| series.bars.is_empty())),
            "history exists without a minute cursor",
        )?;
        if let Some(first) = s.aggregator.first_minute {
            require(
                s.latest_minute_close.is_some_and(|latest| {
                    Tf::M1.bar_close(first).is_ok_and(|close| close <= latest)
                }),
                "first source minute exceeds cursor",
            )?;
        }
        for minute in &s.aggregator.minutes {
            require(
                s.latest_minute_close.is_some_and(|latest| {
                    Tf::M1
                        .bar_close(minute.open_time)
                        .is_ok_and(|close| close <= latest)
                }),
                "source exceeds minute cursor",
            )?;
        }
        let mut book = Self::new(venue, symbol)?;
        for span in s.unread {
            require(
                span.t0_us < span.t1_us && span.t1_us <= at.0,
                "invalid/future unread span",
            )?;
            book.unread.push(UnreadSpan {
                t0_us: span.t0_us,
                t1_us: span.t1_us,
                reason: span.reason,
                kind: match span.kind {
                    UnreadKindSnapshot::BeforeCoverage => UnreadKind::BeforeCoverage,
                    UnreadKindSnapshot::NotCollected => UnreadKind::NotCollected,
                    UnreadKindSnapshot::Refused => UnreadKind::Refused,
                },
            });
        }
        let derived = book.aggregator.capture_snapshot().derived_series;
        for (index, saved) in s.series.into_iter().enumerate() {
            require(saved.tf == order[index], "timeframe order differs")?;
            let mut previous = None;
            let mut series = TfBars::default();
            for fields in saved.bars {
                let bar = Bar::try_from(fields)?;
                let close = bar.close_time()?;
                require(
                    bar.series_id == derived && bar.tf == saved.tf && bar.finalized && close <= at,
                    "invalid map bar owner/finality/time",
                )?;
                require(
                    previous.is_none_or(|open| open < bar.open_time),
                    "unordered/duplicate map bars",
                )?;
                if let Ok(record) = s
                    .aggregator
                    .materialized
                    .binary_search_by_key(&(bar.tf, bar.open_time), |record| {
                        (record.tf, record.open_time)
                    })
                {
                    require(
                        s.aggregator.materialized[record].bar.as_ref()
                            == Some(&bar.clone().into_fields()),
                        "map bar differs from materialized owner",
                    )?;
                }
                previous = Some(bar.open_time);
                series.bars.push(bar);
                series.closes.push(close);
            }
            match book.series.get_mut(index) {
                Some(slot) => *slot = series,
                None => {
                    // The 15m start has no wire slot: every record admitted after this cut opens
                    // at or after `bar_open(at)` (the interval in progress), and older 15m
                    // intervals are never re-admitted by the owner (a revision refuses), so the
                    // first kept bar (or `bar_open(at)` when none) is an exact lower bound.
                    let from = match series.bars.first() {
                        Some(bar) => bar.open_time,
                        None => Tf::M15.bar_open(at)?,
                    };
                    book.m15 = Some(M15Bars { from, bars: series });
                }
            }
        }
        book.aggregator = BarAggregator::restore_snapshot_checked(s.aggregator)?;
        book.latest_minute_close = s.latest_minute_close;
        Ok(book)
    }
}

fn validate_aggregator_cut(s: &BarAggregatorSnapshot, at: Ts) -> Result<(), DumpError> {
    require(
        s.boundary.is_none_or(|boundary| boundary <= at)
            && s.first_minute.is_none_or(|first| first <= at),
        "future aggregator cursor",
    )?;
    for minute in &s.minutes {
        require(
            Tf::M1.bar_close(minute.open_time)? <= at,
            "future source minute",
        )?;
    }
    Ok(())
}
