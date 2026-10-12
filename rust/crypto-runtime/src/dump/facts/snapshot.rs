//! Borrowed immutable history binding and exact mutable memo/replay state.
use super::*;
use crate::dump::book::MAP_TFS;
use crypto_domain::canonical::TaggedHasher;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::time::Tf;
use crypto_map::producers::MapReplaySnapshot;
use serde::{Deserialize, Serialize};

// Canonical identity encoding boundary; not a history/trading retention parameter.
const HISTORY_BINDING_CHUNK_ROWS: usize = 1024;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FactsMemoSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub history_binding: Digest32,
    pub replay: Option<MapReplaySnapshot>,
    pub held_at: Option<Ts>,
    pub pending_load_us: Option<u64>,
    pub peak_live_members: usize,
}
mod artifact;

fn refuse(detail: impl ToString) -> super::super::DumpError {
    super::super::DumpError::History(format!("borrowed facts snapshot: {}", detail.to_string()))
}

impl<'a> FactsMemo<'a> {
    pub(crate) fn immutable_history_binding(&self) -> Result<Digest32, super::super::DumpError> {
        self.group.history_binding.as_ref().copied().map_err(refuse)
    }
    pub fn capture_snapshot_checked(
        &self,
        at: Ts,
    ) -> Result<FactsMemoSnapshot, super::super::DumpError> {
        if self
            .held
            .as_ref()
            .is_some_and(|facts| facts.decision_at() > at)
        {
            return Err(refuse("future held facts"));
        }
        let replay = match &self.group.replay {
            None => None,
            Some(Ok(replay)) => Some(replay.capture_snapshot_checked(at).map_err(refuse)?),
            Some(Err(error)) => {
                return Err(refuse(format!("replay load previously refused: {error}")));
            }
        };
        Ok(FactsMemoSnapshot {
            schema: "crypto.v3.FactsMemoSnapshot.v1".into(),
            captured_at: at,
            history_binding: *self.group.history_binding.as_ref().map_err(refuse)?,
            replay,
            held_at: self.held.as_ref().map(PitFacts::decision_at),
            pending_load_us: self.group.pending_load_us,
            peak_live_members: self.group.peak_live_members,
        })
    }

    pub fn prepare_snapshot_checked(
        &self,
        s: FactsMemoSnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<Self, super::super::DumpError> {
        if self.group.replay.as_ref().is_some_and(Result::is_err) {
            return Err(refuse("cannot replace a refused replay group"));
        }
        if let Some(Ok(replay)) = &self.group.replay {
            replay.capture_snapshot_checked(at).map_err(refuse)?;
        }
        if s.schema != "crypto.v3.FactsMemoSnapshot.v1"
            || s.captured_at != at
            || s.history_binding != *self.group.history_binding.as_ref().map_err(refuse)?
            || s.schema.len() > limits.max_string_bytes
            || s.peak_live_members > limits.max_entries
            || s.held_at
                .is_some_and(|held| held > at || held > self.group.end)
            || (s.replay.is_none()
                && (s.held_at.is_some() || s.pending_load_us.is_some() || s.peak_live_members != 0))
        {
            return Err(refuse("schema/binding/cut/budget/memo state differs"));
        }
        let mut replay = if let Some(saved) = s.replay {
            let input = ProducerInput {
                symbol: self.group.symbol,
                decision_at: self.group.end,
                tick: self.group.tick,
                bars: self
                    .group
                    .book
                    .read_map_bars(self.group.start, self.group.end),
            };
            Some(Ok(MapReplay::restore_snapshot_checked(
                saved,
                &input,
                self.group.policy,
                at,
                limits,
            )
            .map_err(refuse)?))
        } else {
            None
        };
        let held = match (s.held_at, &mut replay) {
            (Some(held), Some(Ok(replay))) => {
                Some(replay.read_restored_facts(held).map_err(refuse)?)
            }
            (None, _) => None,
            _ => return Err(refuse("held facts without healthy replay")),
        };
        if replay.as_ref().is_some_and(|loaded| {
            loaded
                .as_ref()
                .is_ok_and(|replay| replay.measure_book().live_members > s.peak_live_members)
        }) {
            return Err(refuse("replay live members exceed original peak"));
        }
        if held
            .as_ref()
            .is_some_and(|facts| facts.members().len() > s.peak_live_members)
        {
            return Err(refuse("held facts exceed peak count"));
        }
        Ok(Self {
            group: ReplayGroup {
                book: self.group.book,
                policy: self.group.policy,
                symbol: self.group.symbol,
                tick: self.group.tick,
                start: self.group.start,
                end: self.group.end,
                history_binding: self.group.history_binding.clone(),
                replay,
                pending_load_us: s.pending_load_us,
                peak_live_members: s.peak_live_members,
            },
            held,
        })
    }
}

pub(crate) fn calculate_history_binding(
    book: &BarBook,
    settings: &MapSettings<'_>,
    start: Ts,
    end: Ts,
) -> Result<Digest32, crypto_domain::error::ContractError> {
    let mut hash = TaggedHasher::new("crypto.v3.BorrowedBarHistory.chunked.v1");
    hash.update(&book.capture_aggregator_identity()?.0);
    hash.update(
        &canonical_digest(
            "crypto.v3.BorrowedBarHistory.identity.v1",
            &(
                book.source(),
                book.latest_minute_close(),
                settings.symbol,
                settings.tick,
                settings.policy,
                start,
                end,
                HISTORY_BINDING_CHUNK_ROWS,
            ),
        )?
        .0,
    );
    // The 15m section exists only on a book that keeps 15m bars (15m sTF, D-50), so the binding of
    // a 1H · 4H history is unchanged.
    let m15 = book.is_tracking_m15().then_some(Tf::M15);
    for tf in MAP_TFS.into_iter().chain(m15) {
        let bars = book
            .read_closed(tf, Ts(i64::MIN), Ts(i64::MAX))
            .unwrap_or_default();
        hash.update(
            &canonical_digest("crypto.v3.BorrowedBarHistory.section.v1", &(tf, bars.len()))?.0,
        );
        for (index, chunk) in bars.chunks(HISTORY_BINDING_CHUNK_ROWS).enumerate() {
            hash.update(
                &canonical_digest("crypto.v3.BorrowedBarHistory.chunk.v1", &(tf, index, chunk))?.0,
            );
        }
    }
    hash.update(
        &canonical_digest(
            "crypto.v3.BorrowedBarHistory.unread.v1",
            &book.read_unread().len(),
        )?
        .0,
    );
    for (index, chunk) in book
        .read_unread()
        .chunks(HISTORY_BINDING_CHUNK_ROWS)
        .enumerate()
    {
        let rows: Vec<_> = chunk
            .iter()
            .map(|s| (s.t0_us, s.t1_us, s.kind, s.reason.as_str()))
            .collect();
        hash.update(
            &canonical_digest(
                "crypto.v3.BorrowedBarHistory.unreadchunk.v1",
                &(index, rows),
            )?
            .0,
        );
    }
    Ok(Digest32(hash.finalize()))
}
