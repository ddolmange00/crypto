//! Trade acknowledgments remain obligations across repeated authenticated checkpoints.
use super::*;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(in crate::live::recorder) struct TradePublicationReplaySnapshot {
    pending: Vec<(Symbol, Ts)>,
    expected: Vec<(Symbol, Ts, u64)>,
    through: Ts,
    gaps_before: u64,
}

impl TradePublicationReplay {
    pub(in crate::live::recorder) fn capture_snapshot(&self) -> TradePublicationReplaySnapshot {
        TradePublicationReplaySnapshot {
            pending: self.pending.iter().copied().collect(),
            expected: self
                .expected
                .iter()
                .map(|(&s, &(at, id))| (s, at, id))
                .collect(),
            through: self.through,
            gaps_before: self.gaps_before,
        }
    }

    pub(in crate::live::recorder) fn adopt_checkpoint(
        &mut self,
        saved: TradePublicationReplaySnapshot,
        core: &RecorderCore,
        history: &PublicationHistory,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<(), LiveError> {
        saved.validate_checked(at, limits)?;
        if saved.through > self.through || saved.gaps_before != core.counters.trade_gaps {
            return Err(LiveError::frame(
                "checkpoint trade catchup horizon/gap baseline differs",
            ));
        }
        for &(symbol, open, id) in &saved.expected {
            let row = history.read_trade(symbol, open.0).ok_or_else(|| {
                LiveError::frame("checkpoint trade cursor lacks original publication")
            })?;
            if u64::try_from(row.last_agg_trade_id).ok() != Some(id) {
                return Err(LiveError::frame("checkpoint original trade ID changed"));
            }
            let native = core
                .trades
                .get(&symbol)
                .ok_or_else(|| LiveError::frame("checkpoint trade native owner missing"))?
                .capture_snapshot();
            if !saved.pending.contains(&(symbol, open))
                && (native.last_emitted.is_none_or(|last| last < open)
                    || native.last_id.is_none_or(|last| last < id))
            {
                return Err(LiveError::frame(
                    "checkpoint trade acknowledgment exceeds native owner",
                ));
            }
            self.expected
                .entry(symbol)
                .and_modify(|old| {
                    if old.0 < open {
                        *old = (open, id);
                    }
                })
                .or_insert((open, id));
        }
        for key in saved.pending {
            if history.read_trade(key.0, key.1.0).is_none() {
                return Err(LiveError::frame(
                    "checkpoint pending trade lacks original publication",
                ));
            }
            self.pending.insert(key);
        }
        self.gaps_before = saved.gaps_before;
        if self
            .pending
            .len()
            .checked_add(self.expected.len())
            .is_none_or(|n| n > limits.max_entries)
        {
            return Err(LiveError::frame(
                "checkpoint merged trade obligations exceed budget",
            ));
        }
        Ok(())
    }
}

impl TradePublicationReplaySnapshot {
    pub(in crate::live::recorder) fn validate_native_checkpoint(
        &self,
        core: &crate::live::recorder::core::RecorderCoreSnapshot,
    ) -> Result<(), LiveError> {
        if self.gaps_before != core.counters.trade_gaps {
            return Err(LiveError::frame(
                "checkpoint crossed original trade gap baseline",
            ));
        }
        for &(symbol, open, id) in &self.expected {
            if self.pending.contains(&(symbol, open)) {
                continue;
            }
            let native = core
                .trades
                .iter()
                .find(|(s, _)| *s == symbol)
                .map(|(_, state)| state)
                .ok_or_else(|| {
                    LiveError::frame("acknowledged checkpoint trade lacks native owner")
                })?;
            if native.last_emitted.is_none_or(|last| last < open)
                || native.last_id.is_none_or(|last| last < id)
            {
                return Err(LiveError::frame(
                    "checkpoint acknowledgment exceeds native recurrence",
                ));
            }
        }
        Ok(())
    }

    pub(in crate::live::recorder) fn validate_originals(
        &self,
        history: &crypto_store::lake::PublicationHistorySnapshot,
    ) -> Result<(), LiveError> {
        for &(symbol, open, id) in &self.expected {
            if history
                .read_trade(symbol, open.0)
                .is_none_or(|row| u64::try_from(row.last_agg_trade_id).ok() != Some(id))
            {
                return Err(LiveError::frame(
                    "saved trade cursor lacks original publication proof",
                ));
            }
        }
        for &(symbol, open) in &self.pending {
            if history.read_trade(symbol, open.0).is_none() {
                return Err(LiveError::frame(
                    "saved pending trade lacks original publication proof",
                ));
            }
        }
        Ok(())
    }

    pub(in crate::live::recorder) fn budget_usage(&self) -> Result<SnapshotLimits, LiveError> {
        Ok(SnapshotLimits {
            max_entries: self
                .pending
                .len()
                .checked_add(self.expected.len())
                .and_then(|n| n.checked_add(1))
                .ok_or_else(|| LiveError::frame("trade obligation budget overflow"))?,
            max_string_bytes: 0,
        })
    }

    pub(in crate::live::recorder) fn validate_checked(
        &self,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<(), LiveError> {
        if self.budget_usage()?.max_entries > limits.max_entries
            || self.through > at
            || self.through.0 < 0
        {
            return Err(LiveError::frame(
                "invalid checkpoint trade obligation budget/horizon",
            ));
        }
        let mut previous = None;
        for &(symbol, open, _) in &self.expected {
            if !CORE_SYMBOLS.contains(&symbol)
                || open.0.rem_euclid(Dur::MINUTE.0) != 0
                || open.checked_add(Dur::MINUTE)? > self.through
                || previous.is_some_and(|old| old >= symbol)
            {
                return Err(LiveError::frame("invalid checkpoint expected trade cursor"));
            }
            previous = Some(symbol);
        }
        let mut previous = None;
        for &key in &self.pending {
            if !CORE_SYMBOLS.contains(&key.0)
                || key.1.0.rem_euclid(Dur::MINUTE.0) != 0
                || key.1.checked_add(Dur::MINUTE)? > self.through
                || !self
                    .expected
                    .iter()
                    .any(|&(symbol, open, _)| symbol == key.0 && open >= key.1)
                || previous.is_some_and(|old| old >= key)
            {
                return Err(LiveError::frame(
                    "invalid checkpoint pending trade obligation",
                ));
            }
            previous = Some(key);
        }
        Ok(())
    }
}
