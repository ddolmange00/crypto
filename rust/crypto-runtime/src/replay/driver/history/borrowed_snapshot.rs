//! Borrowed history checkpoint binds immutable bars and preserves the native memo/replay owner.
use super::*;
use crate::dump::facts::FactsMemoSnapshot;
use crypto_domain::ids::Digest32;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BorrowedHistorySnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub venue: Venue,
    pub symbol: Symbol,
    pub tick: crypto_domain::num::Px,
    pub config_hash: Digest32,
    pub history_start: Ts,
    pub stfs: Vec<Tf>,
    pub memo: FactsMemoSnapshot,
}
mod artifact;

impl<'a> DriverHistory<'a> {
    pub(in crate::replay::driver) fn immutable_history_binding(
        &self,
    ) -> Result<Digest32, DumpError> {
        self.source_binding.as_ref().copied().map_err(refuse)
    }
    pub(in crate::replay::driver) fn is_borrowed(&self) -> bool {
        matches!(self.book, HistoryBook::Borrowed(_))
    }

    pub(in crate::replay::driver) fn capture_borrowed_snapshot(
        &self,
        settings: ReplaySettings<'_>,
        at: Ts,
    ) -> Result<BorrowedHistorySnapshot, DumpError> {
        self.check_failure()?;
        let (HistoryBook::Borrowed(book), ProducerState::Replay(memo)) =
            (&self.book, &self.producer)
        else {
            return Err(refuse("borrowed snapshot cannot capture owned history"));
        };
        if book.source().venue != settings.venue || book.source().symbol != settings.symbol {
            return Err(refuse("borrowed history source differs"));
        }
        Ok(BorrowedHistorySnapshot {
            schema: "crypto.v3.BorrowedHistorySnapshot.v1".into(),
            captured_at: at,
            venue: settings.venue,
            symbol: settings.symbol,
            tick: settings.tick,
            config_hash: settings.config_hash,
            history_start: settings.history_start,
            stfs: settings.stfs.to_vec(),
            memo: memo.capture_snapshot_checked(at)?,
        })
    }

    pub(in crate::replay::driver) fn prepare_borrowed_snapshot(
        &self,
        s: BorrowedHistorySnapshot,
        settings: ReplaySettings<'a>,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<Self, DumpError> {
        self.check_failure()?;
        let (HistoryBook::Borrowed(book), ProducerState::Replay(memo)) =
            (&self.book, &self.producer)
        else {
            return Err(refuse("borrowed snapshot cannot replace owned history"));
        };
        if s.schema != "crypto.v3.BorrowedHistorySnapshot.v1"
            || s.captured_at != at
            || s.venue != settings.venue
            || s.symbol != settings.symbol
            || s.tick != settings.tick
            || s.config_hash != settings.config_hash
            || s.history_start != settings.history_start
            || s.stfs != settings.stfs
            || s.stfs.len() > limits.max_entries
            || s.schema.len() > limits.max_string_bytes
        {
            return Err(refuse("borrowed history settings/cut/budget differs"));
        }
        Ok(Self {
            source_binding: self.source_binding.clone(),
            book: HistoryBook::Borrowed(book),
            producer: ProducerState::Replay(memo.prepare_snapshot_checked(s.memo, at, limits)?),
            failed: None,
            restoring: false,
        })
    }
}
