//! Private original held-row authority and unpublished native trade catchup quarantine.
use super::super::context::{ContextRow, NativeContextBoundary};
use super::super::core::NativeMarkBoundary;
use super::*;
use crypto_domain::symbol::CORE_SYMBOLS;
mod snapshot;
pub(in crate::live::recorder) use snapshot::RecoveryPublicationsSnapshot;

#[cfg(test)]
mod tests;

pub(in crate::live::recorder) struct RecoveryPublications {
    held_marks: BTreeMap<(Symbol, Ts), MarkRow>,
    /// Held marks of minutes an unfinished startup minute backfill still blocks (selector
    /// `release_due` waits for it, and the backfill only continues after the decision handoff).
    /// They keep checkpoint authority past the handoff; the selector's backfill proof decides
    /// admission, so an official row admitted by it may replace the held sampled/WS row.
    deferred_marks: BTreeMap<(Symbol, Ts), MarkRow>,
    quarantined_trades: BTreeMap<(Symbol, Ts), TradeRow>,
    max_entries: usize,
    released: bool,
}

fn validate<R: LakeRow>(symbol: Symbol, row: &R) -> Result<(), LiveError> {
    if !CORE_SYMBOLS.contains(&symbol)
        || row.revision() != 0
        || row.open_time_us().rem_euclid(Dur::MINUTE.0) != 0
        || row
            .open_time_us()
            .checked_add(Dur::MINUTE.0)
            .is_none_or(|close| close > row.available_at_us())
    {
        return Err(sink_error("invalid recovered publication row"));
    }
    row.validate_values()
        .map_err(|(rule, detail)| sink_error(format!("{rule:?}: {detail}")))
}

impl RecoveryPublications {
    pub(in crate::live::recorder) fn new(
        held_marks: BTreeMap<(Symbol, Ts), MarkRow>,
        max_entries: usize,
    ) -> Result<Self, LiveError> {
        if held_marks.len() > max_entries {
            return Err(sink_error("recovery publication entry budget exceeded"));
        }
        for (&(symbol, open), row) in &held_marks {
            validate(symbol, row)?;
            if open.0 != row.open_time_us {
                return Err(sink_error("held mark identity differs"));
            }
        }
        Ok(Self {
            held_marks,
            deferred_marks: BTreeMap::new(),
            quarantined_trades: BTreeMap::new(),
            max_entries,
            released: false,
        })
    }
}

impl StoreRollupSink {
    pub(in crate::live::recorder) fn record_native_recovery_context(
        &mut self,
        row: ContextRow,
        boundary: Option<&NativeContextBoundary>,
    ) -> Result<(), LiveError> {
        match row {
            ContextRow::OpenInterestHist(symbol, row) => self.record_native_context_row(
                symbol,
                row,
                boundary,
                PublicationHistory::assess_oi_hist,
                |sink| &mut sink.oi_hist,
            ),
            ContextRow::Positioning(symbol, row) => self.record_native_context_row(
                symbol,
                row,
                boundary,
                PublicationHistory::assess_positioning,
                |sink| &mut sink.positioning,
            ),
            ContextRow::Funding(symbol, row) => self.record_native_context_row(
                symbol,
                row,
                boundary,
                PublicationHistory::assess_funding,
                |sink| &mut sink.funding,
            ),
            row @ ContextRow::HlAssetCtx(..) => self.record_context(row),
        }
    }

    fn record_native_context_row<R: LakeRow>(
        &mut self,
        symbol: Symbol,
        row: R,
        boundary: Option<&NativeContextBoundary>,
        assess: fn(&PublicationHistory, Symbol, &R) -> Result<PublicationDisposition, LakeError>,
        select: fn(&mut StoreRollupSink) -> &mut Windows<R>,
    ) -> Result<(), LiveError> {
        let Some(history) = &self.publication else {
            return self.record_context_row(symbol, row, assess, select);
        };
        let window = history.window();
        if row.open_time_us() >= window.t1_us
            || history.has_original(R::STREAM, symbol, row.open_time_us())
        {
            return self.record_context_row(symbol, row, assess, select);
        }
        validate(symbol, &row)?;
        if self.recovery.is_none()
            || row.open_time_us() < window.t0_us
            || row.available_at_us() <= history.availability_cutoff_us()
            || boundary.is_none_or(|boundary| !boundary.permits(symbol, &row))
        {
            return Err(sink_error(
                "native historical context lacks original stream/cursor/receipt authority",
            ));
        }
        self.buffer(select, symbol, row);
        Ok(())
    }

    /// Only the cold owner's native R1 adapter can lend its pre-poll monotone boundary.
    /// A newly received catch-up row beyond that boundary is not a historical publication.
    pub(in crate::live::recorder) fn record_native_recovery_bar(
        &mut self,
        symbol: Symbol,
        row: BarRow,
        floor: Option<(Symbol, Ts)>,
    ) -> Result<(), LiveError> {
        let Some(history) = &self.publication else {
            return self.record_bar(symbol, row);
        };
        let window = history.window();
        if history.read_bar(symbol, row.open_time_us).is_some() || row.open_time_us >= window.t1_us
        {
            return self.record_bar(symbol, row);
        }
        validate(symbol, &row)?;
        let Some((owner_symbol, original_close)) = floor else {
            return Err(sink_error(
                "native historical bar lacks original R1 boundary",
            ));
        };
        if self.recovery.is_none()
            || owner_symbol != symbol
            || original_close.0.rem_euclid(Dur::MINUTE.0) != 0
            || row.open_time_us < original_close.0
            || row.open_time_us < window.t0_us
            || row.available_at_us <= history.availability_cutoff_us()
        {
            return Err(sink_error(
                "native historical bar precedes original owner/receipt boundary",
            ));
        }
        self.buffer(|sink| &mut sink.bars, symbol, row);
        Ok(())
    }

    /// Only the controlled market owner's private native-selector adapter may call this.
    /// Public record_mark retains exact checkpoint-row authority, without upgrade grants.
    pub(in crate::live::recorder) fn record_native_recovery_mark(
        &mut self,
        symbol: Symbol,
        row: MarkRow,
        official_window: Dur,
        boundary: Option<&NativeMarkBoundary>,
    ) -> Result<(), LiveError> {
        let (Some(history), Some(recovery)) = (&self.publication, &mut self.recovery) else {
            return self.record_mark(symbol, row);
        };
        let window = history.window();
        if row.open_time_us < window.t0_us
            || row.open_time_us >= window.t1_us
            || history.read_mark(symbol, row.open_time_us).is_some()
        {
            return self.record_mark(symbol, row);
        }
        validate(symbol, &row)?;
        let key = (symbol, Ts(row.open_time_us));
        let Some(original) = recovery
            .held_marks
            .get(&key)
            .or_else(|| recovery.deferred_marks.get(&key))
        else {
            if row.available_at_us > history.availability_cutoff_us()
                && boundary.is_some_and(|boundary| boundary.permits(symbol, &row))
            {
                self.buffer(|sink| &mut sink.marks, symbol, row);
                return Ok(());
            }
            return Err(sink_error(format!(
                "native historical mark has no checkpoint/source authority: symbol={symbol} \
                 open={} source={:?} available={} cutoff={}",
                row.open_time_us,
                row.mark_source,
                row.available_at_us,
                history.availability_cutoff_us(),
            )));
        };
        if original != &row {
            use crypto_domain::shadow::MarkSource;
            let upgrade = matches!(
                (original.mark_source, row.mark_source),
                (
                    MarkSource::MarkSampled,
                    MarkSource::MarkWs | MarkSource::MarkOfficial
                ) | (MarkSource::MarkWs, MarkSource::MarkOfficial)
            );
            let close = key.1.checked_add(Dur::MINUTE)?;
            let deadline = close.checked_add(official_window)?;
            if official_window.0 < 0
                || !upgrade
                || row.available_at_us < original.available_at_us
                || row.available_at_us > deadline.0
            {
                return Err(sink_error(
                    "native held mark source/receipt upgrade invalid",
                ));
            }
        }
        recovery.held_marks.remove(&key);
        recovery.deferred_marks.remove(&key);
        self.buffer(|sink| &mut sink.marks, symbol, row);
        Ok(())
    }

    /// Moves held marks whose minute `blocked` reports as still waiting for the selector's
    /// unfinished startup backfill into the deferred set; returns how many were moved.
    pub(in crate::live::recorder) fn defer_backfill_held_marks(
        &mut self,
        blocked: impl Fn(Symbol, Ts) -> bool,
    ) -> usize {
        let Some(recovery) = self.recovery.as_mut() else {
            return 0;
        };
        let keys: Vec<_> = recovery
            .held_marks
            .keys()
            .copied()
            .filter(|&(symbol, open)| blocked(symbol, open))
            .collect();
        for key in &keys {
            if let Some(row) = recovery.held_marks.remove(key) {
                recovery.deferred_marks.insert(*key, row);
            }
        }
        keys.len()
    }

    pub(in crate::live::recorder) fn deferred_mark_count(&self) -> usize {
        self.recovery.as_ref().map_or(0, |r| r.deferred_marks.len())
    }

    pub fn quarantined_trade_count(&self) -> usize {
        self.recovery
            .as_ref()
            .map_or(0, |r| r.quarantined_trades.len())
    }
    pub fn held_mark_count(&self) -> usize {
        self.recovery.as_ref().map_or(0, |r| r.held_marks.len())
    }

    /// Held marks by symbol: count, first/last open and sources (resident progress line).
    pub(in crate::live::recorder) fn describe_held_marks(&self) -> String {
        let Some(recovery) = &self.recovery else {
            return String::new();
        };
        let mut by: BTreeMap<Symbol, (usize, i64, i64, std::collections::BTreeSet<String>)> =
            BTreeMap::new();
        for (&(symbol, open), row) in &recovery.held_marks {
            let e = by
                .entry(symbol)
                .or_insert((0, i64::MAX, i64::MIN, Default::default()));
            e.0 += 1;
            e.1 = e.1.min(open.0);
            e.2 = e.2.max(open.0);
            e.3.insert(format!("{:?}", row.mark_source));
        }
        by.iter()
            .map(|(s, (n, lo, hi, src))| {
                format!(" held:{s}:[n={n} first={lo} last={hi} src={src:?}]")
            })
            .collect()
    }

    pub(super) fn accept_recovered_mark(
        &mut self,
        symbol: Symbol,
        row: &MarkRow,
    ) -> Result<bool, LiveError> {
        let (Some(history), Some(recovery)) = (&self.publication, &mut self.recovery) else {
            return Ok(false);
        };
        let window = history.window();
        if row.open_time_us < window.t0_us
            || row.open_time_us >= window.t1_us
            || history.read_mark(symbol, row.open_time_us).is_some()
        {
            return Ok(false);
        }
        validate(symbol, row)?;
        let key = (symbol, Ts(row.open_time_us));
        if let Some(original) = recovery.deferred_marks.get(&key) {
            use crypto_domain::shadow::MarkSource;
            let upgrade = matches!(
                (original.mark_source, row.mark_source),
                (
                    MarkSource::MarkSampled,
                    MarkSource::MarkWs | MarkSource::MarkOfficial
                ) | (MarkSource::MarkWs, MarkSource::MarkOfficial)
            );
            if original != row && (!upgrade || row.available_at_us < original.available_at_us) {
                return Err(sink_error(
                    "deferred held mark replaced by a non-upgrade row",
                ));
            }
            recovery.deferred_marks.remove(&key);
            return Ok(true);
        }
        let original = recovery
            .held_marks
            .get(&key)
            .ok_or_else(|| sink_error("unknown historical mark has no checkpoint authority"))?;
        if original != row {
            return Err(sink_error("original held mark content or receipt differs"));
        }
        recovery.held_marks.remove(&key);
        Ok(true)
    }

    pub(super) fn quarantine_recovered_trade(
        &mut self,
        symbol: Symbol,
        row: &TradeRow,
    ) -> Result<bool, LiveError> {
        let (Some(history), Some(recovery)) = (&self.publication, &mut self.recovery) else {
            return Ok(false);
        };
        let window = history.window();
        if row.open_time_us < window.t0_us {
            return Err(sink_error("recovered trade precedes publication history"));
        }
        if history.read_trade(symbol, row.open_time_us).is_some() {
            return Ok(false);
        }
        if recovery.released {
            return if row.open_time_us >= window.t1_us {
                Ok(false)
            } else {
                Err(sink_error(
                    "unknown historical trade after recovery publication release",
                ))
            };
        }
        validate(symbol, row)?;
        let key = (symbol, Ts(row.open_time_us));
        if let Some(original) = recovery.quarantined_trades.get(&key) {
            return if original == row {
                Ok(true)
            } else {
                Err(sink_error("quarantined trade identity changed"))
            };
        }
        let count = recovery
            .held_marks
            .len()
            .checked_add(recovery.quarantined_trades.len())
            .and_then(|n| n.checked_add(1))
            .ok_or_else(|| sink_error("recovery publication count overflow"))?;
        if count > recovery.max_entries {
            return Err(sink_error("recovery publication entry budget exceeded"));
        }
        recovery.quarantined_trades.insert(key, row.clone());
        Ok(true)
    }

    /// Coverage, original-row obligations and native gap checks finish before release. The
    /// recovery actor retains execution quarantine independently of this publication step.
    pub(in crate::live::recorder) fn release_recovered_trades(
        &mut self,
        core: &super::super::core::RecorderCore,
    ) -> Result<(), LiveError> {
        self.confirm_trade_publications(core)?;
        let recovery = self
            .recovery
            .as_ref()
            .ok_or_else(|| sink_error("recovery publication guard missing"))?;
        for (&(symbol, open), row) in &recovery.quarantined_trades {
            validate(symbol, row)?;
            if self
                .trades
                .iter()
                .filter(|((s, _), _)| *s == symbol)
                .flat_map(|(_, rows)| rows)
                .any(|old| old.open_time_us >= open.0)
            {
                return Err(sink_error(
                    "recovered trade precedes or overlaps a buffered trade",
                ));
            }
        }
        let rows = std::mem::take(
            &mut self
                .recovery
                .as_mut()
                .ok_or_else(|| sink_error("recovery publication guard missing"))?
                .quarantined_trades,
        );
        for ((symbol, _), row) in rows {
            self.buffer(|sink| &mut sink.trades, symbol, row);
        }
        // All unconfirmed output shared the barrier, including new-window minutes. No newer
        // trade can have been buffered or staged ahead of the historical rows just released.
        self.recovery
            .as_mut()
            .ok_or_else(|| sink_error("recovery publication guard missing"))?
            .released = true;
        Ok(())
    }
}
