//! Exact mutable replay book and original immutable timeline cursor. Restore rebuilds the
//! trusted timeline/ATR index once, skips consumed batches, and never replays zone formulas.
use super::*;
use crate::producers::cluster::snapshot::ZoneBookSnapshot;
use crate::producers::snapshot::require;
use crypto_domain::canonical::TaggedHasher;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

// Canonical identity encoding boundary; not a producer/trading parameter.
const INPUT_BINDING_CHUNK_ROWS: usize = 1024;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MapReplaySnapshot {
    schema: String,
    captured_at: Ts,
    input_binding: Digest32,
    consumed_batches: usize,
    last_applied: Option<Ts>,
    unscaled: u32,
    book: ZoneBookSnapshot,
}
mod artifact;

impl MapReplaySnapshot {
    /// Native nested entries retained by this capture, for sizing an explicit import budget.
    /// Overflow remains a refusal; immutable source history is supplied separately.
    pub fn allocation_count(&self) -> Option<usize> {
        self.book.allocation_count()
    }
}

impl<'a> MapReplay<'a> {
    pub fn capture_snapshot_checked(&self, at: Ts) -> Result<MapReplaySnapshot, ProducerError> {
        require(
            self.refusal.is_none() && self.last_applied.is_none_or(|last| last <= at),
            "cannot checkpoint refused/future replay as healthy",
        )?;
        Ok(MapReplaySnapshot {
            schema: "crypto.v3.MapReplaySnapshot.v1".into(),
            captured_at: at,
            input_binding: self.input_binding,
            consumed_batches: self.counts.batches - self.batches.len(),
            last_applied: self.last_applied,
            unscaled: self.unscaled,
            book: self.book.capture_snapshot(),
        })
    }

    pub fn restore_snapshot_checked(
        s: MapReplaySnapshot,
        input: &ProducerInput<'a>,
        policy: &'a MapPolicy,
        at: Ts,
        budget: SnapshotLimits,
    ) -> Result<Self, ProducerError> {
        require(
            s.book.has_complete_revision_history(),
            "replay snapshot requires cumulative revision history",
        )?;
        require(
            s.schema == "crypto.v3.MapReplaySnapshot.v1"
                && s.captured_at == at
                && s.schema.len() <= budget.max_string_bytes
                && s.last_applied.is_none_or(|last| last <= at),
            "replay snapshot schema/cut differs",
        )?;
        require(
            s.allocation_count()
                .is_some_and(|n| n <= budget.max_entries),
            "replay snapshot allocation bound",
        )?;
        let mut restored = Self::load(input, policy)?;
        require(
            s.input_binding == restored.input_binding,
            "replay snapshot immutable input binding differs",
        )?;
        require(
            s.consumed_batches <= restored.counts.batches,
            "replay snapshot consumed cursor exceeds timeline",
        )?;
        let mut last = None;
        let mut unscaled = 0u32;
        for _ in 0..s.consumed_batches {
            let (batch_at, batch) = restored.batches.next().ok_or(ProducerError::Replay {
                rule: "replay snapshot missing consumed batch",
            })?;
            require(batch_at <= at, "replay snapshot consumes future batch")?;
            last = Some(batch_at);
            unscaled = unscaled.saturating_add(batch.unscaled);
        }
        require(
            last == s.last_applied && unscaled == s.unscaled,
            "replay snapshot cursor/unscaled differs from immutable timeline",
        )?;
        let book_at = s.last_applied.unwrap_or(at);
        restored.book = ZoneBook::restore_snapshot_checked(
            s.book,
            input.symbol,
            policy,
            &restored.series,
            book_at,
            budget,
        )?;
        require(
            s.last_applied.is_some() || restored.book.measure().zones == 0,
            "unadvanced replay contains zones",
        )?;
        restored.last_applied = s.last_applied;
        restored.unscaled = s.unscaled;
        Ok(restored)
    }

    pub fn read_restored_facts(&mut self, at: Ts) -> Result<PitFacts, ProducerError> {
        require(
            self.refusal.is_none()
                && at <= self.range_end
                && self.last_applied.is_none_or(|last| last <= at),
            "restored replay read is refused/outside cut",
        )?;
        require(
            self.batches.peek().is_none_or(|(next, _)| *next > at),
            "restored held facts omit an immutable due batch",
        )?;
        let atrs = self.series.read_atrs(at);
        Ok(self.book.build_pit_facts(at, self.unscaled, atrs))
    }
}

pub(super) fn calculate_input_binding(
    input: &ProducerInput<'_>,
    policy: &MapPolicy,
) -> Result<Digest32, ProducerError> {
    let mut hash = TaggedHasher::new("crypto.v3.MapReplayInputs.chunked.v1");
    hash.update(
        &canonical_digest(
            "crypto.v3.MapReplayInputs.identity.v1",
            &(
                input.symbol,
                input.tick,
                input.decision_at,
                policy,
                INPUT_BINDING_CHUNK_ROWS,
            ),
        )?
        .0,
    );
    // 15m bars join the binding only when supplied (15m sTF, D-50), so the binding of a 1H · 4H
    // input is unchanged.
    let m15 =
        (!input.bars.m15.is_empty()).then_some((crypto_domain::time::Tf::M15, input.bars.m15));
    for (tf, bars) in [
        (crypto_domain::time::Tf::MO1, input.bars.mo1),
        (crypto_domain::time::Tf::W1, input.bars.w1),
        (crypto_domain::time::Tf::D1, input.bars.d1),
        (crypto_domain::time::Tf::H4, input.bars.h4),
        (crypto_domain::time::Tf::H1, input.bars.h1),
    ]
    .into_iter()
    .chain(m15)
    {
        hash.update(
            &canonical_digest("crypto.v3.MapReplayInputs.section.v1", &(tf, bars.len()))?.0,
        );
        for (index, chunk) in bars.chunks(INPUT_BINDING_CHUNK_ROWS).enumerate() {
            hash.update(
                &canonical_digest("crypto.v3.MapReplayInputs.chunk.v1", &(tf, index, chunk))?.0,
            );
        }
    }
    Ok(Digest32(hash.finalize()))
}
