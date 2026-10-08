//! Original authority and unconfirmed output are preserved without granting release authority.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(in crate::live::recorder) struct RecoveryPublicationsSnapshot {
    held_marks: Vec<(Symbol, MarkRow)>,
    quarantined_trades: Vec<(Symbol, TradeRow)>,
    max_entries: usize,
    released: bool,
}

impl RecoveryPublicationsSnapshot {
    pub(in crate::live::recorder) fn acknowledge_recorded_marks(
        &mut self,
        rows: &[(Symbol, MarkRow)],
    ) {
        // The native selector has actually replayed these authenticated original rows. Their
        // publication is now a prepared buffer obligation, including any official upgrade.
        self.held_marks.retain(|(symbol, held)| {
            !rows
                .iter()
                .any(|(s, row)| s == symbol && row.open_time_us == held.open_time_us)
        });
    }
}

impl RecoveryPublications {
    pub(in crate::live::recorder) fn entry_count(&self) -> Result<usize, LiveError> {
        self.held_marks
            .len()
            .checked_add(self.deferred_marks.len())
            .and_then(|n| n.checked_add(self.quarantined_trades.len()))
            .ok_or_else(|| sink_error("recovery publication count overflow"))
    }

    pub(in crate::live::recorder) fn capture_snapshot(&self) -> RecoveryPublicationsSnapshot {
        RecoveryPublicationsSnapshot {
            // Deferred marks are still selector-pending held authority; a later recovery
            // recomputes which of them the unfinished backfill blocks.
            held_marks: self
                .held_marks
                .iter()
                .chain(&self.deferred_marks)
                .map(|(&(symbol, _), row)| (symbol, row.clone()))
                .collect(),
            quarantined_trades: self
                .quarantined_trades
                .iter()
                .map(|(&(symbol, _), row)| (symbol, row.clone()))
                .collect(),
            max_entries: self.max_entries,
            released: self.released,
        }
    }

    pub(in crate::live::recorder) fn adopt_checkpoint(
        &mut self,
        saved: RecoveryPublicationsSnapshot,
        history: &PublicationHistory,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<(), LiveError> {
        saved.validate_checked(at, limits)?;
        // Fresh recovery requires new terminal query proof; a prior release cannot release
        // the new epoch. It may only attest that no unconfirmed output was outstanding then.
        for (symbol, row) in saved.held_marks {
            let key = (symbol, Ts(row.open_time_us));
            if history
                .assess_buffered_mark(symbol, &row)
                .map_err(sink_error)?
                == PublicationDisposition::AlreadyPublished
            {
                continue;
            }
            if self.held_marks.get(&key) != Some(&row) {
                return Err(sink_error(
                    "checkpoint held mark differs from native selection",
                ));
            }
        }
        for (symbol, row) in saved.quarantined_trades {
            if history
                .assess_buffered_trade(symbol, &row)
                .map_err(sink_error)?
                == PublicationDisposition::AlreadyPublished
            {
                continue;
            }
            let key = (symbol, Ts(row.open_time_us));
            if self.quarantined_trades.insert(key, row).is_some() {
                return Err(sink_error("duplicate checkpoint quarantined trade"));
            }
        }
        self.max_entries = self.max_entries.min(saved.max_entries);
        if self
            .held_marks
            .len()
            .checked_add(self.quarantined_trades.len())
            .is_none_or(|n| n > self.max_entries)
        {
            return Err(sink_error("merged recovery publication budget exceeded"));
        }
        Ok(())
    }
}

impl RecoveryPublicationsSnapshot {
    pub(in crate::live::recorder) fn validate_buffer_disjointness(
        &self,
        saved: &crate::live::recorder::sink::StoreSinkSnapshot,
    ) -> Result<(), LiveError> {
        for (symbol, row) in &self.held_marks {
            if saved
                .marks
                .iter()
                .filter(|window| window.symbol == *symbol)
                .flat_map(|window| &window.rows)
                .any(|buffered| buffered.open_time_us == row.open_time_us)
            {
                return Err(sink_error(
                    "checkpoint held mark overlaps consumed output buffer",
                ));
            }
        }
        for (symbol, row) in &self.quarantined_trades {
            if saved
                .trades
                .iter()
                .filter(|window| window.symbol == *symbol)
                .flat_map(|window| &window.rows)
                .any(|buffered| buffered.open_time_us == row.open_time_us)
            {
                return Err(sink_error(
                    "checkpoint quarantined trade overlaps released output buffer",
                ));
            }
        }
        Ok(())
    }

    pub(in crate::live::recorder) fn validate_native_checkpoint(
        &self,
        core: &crate::live::recorder::core::RecorderCoreSnapshot,
    ) -> Result<(), LiveError> {
        for (symbol, row) in &self.held_marks {
            let selector = core
                .selectors
                .iter()
                .find(|(s, _)| s == symbol)
                .map(|(_, selector)| selector)
                .ok_or_else(|| sink_error("checkpoint held mark lacks native selector"))?;
            if !selector.pending.iter().any(|selected| {
                selected.open_time.0 == row.open_time_us
                    && selected.revision == row.revision
                    && selected.available_at.0 == row.available_at_us
                    && selected.open.0 == row.open_e8
                    && selected.high.0 == row.high_e8
                    && selected.low.0 == row.low_e8
                    && selected.close.0 == row.close_e8
                    && selected.source == row.mark_source
            }) {
                return Err(sink_error(
                    "checkpoint held mark differs from native selector",
                ));
            }
        }
        Ok(())
    }

    pub(in crate::live::recorder) fn budget_usage(&self) -> Result<SnapshotLimits, LiveError> {
        Ok(SnapshotLimits {
            max_entries: self
                .held_marks
                .len()
                .checked_add(self.quarantined_trades.len())
                .and_then(|n| n.checked_add(1))
                .ok_or_else(|| sink_error("recovery publication budget overflow"))?,
            max_string_bytes: 0,
        })
    }

    pub(in crate::live::recorder) fn validate_checked(
        &self,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<(), LiveError> {
        let usage = self.budget_usage()?;
        if usage.max_entries > limits.max_entries
            || usage.max_entries - 1 > self.max_entries
            || (self.released && !self.quarantined_trades.is_empty())
        {
            return Err(sink_error(
                "invalid recovery publication checkpoint budget/release",
            ));
        }
        validate_rows(&self.held_marks, at)?;
        validate_rows(&self.quarantined_trades, at)
    }
}

fn validate_rows<R: LakeRow>(rows: &[(Symbol, R)], at: Ts) -> Result<(), LiveError> {
    let mut previous = None;
    for (symbol, row) in rows {
        validate(*symbol, row)?;
        let key = (*symbol, row.open_time_us());
        if row.available_at_us() > at.0 || previous.is_some_and(|old| old >= key) {
            return Err(sink_error(
                "invalid recovery publication checkpoint ordering/receipt",
            ));
        }
        previous = Some(key);
    }
    Ok(())
}
