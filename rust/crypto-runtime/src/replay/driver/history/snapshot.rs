//! Healthy owned history at a completed cut. Borrowed replay uses separate immutable bindings.
use super::*;
use crate::dump::book::BarBookSnapshot;
use crypto_domain::ids::Digest32;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use crypto_map::producers::MapStreamSnapshot;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OwnedHistorySnapshot {
    pub source_binding: Digest32,
    pub schema: String,
    pub captured_at: Ts,
    pub symbol: Symbol,
    pub config_hash: Digest32,
    pub history_start: Ts,
    pub book: BarBookSnapshot,
    pub stream: MapStreamSnapshot,
    pub pending: Vec<Bar>,
    pub seed_at: Ts,
    /// Original capability, bound to the freshly normalized immutable source owner.
    pub seed_native_tail: Option<Ts>,
    /// One-way native admission. The original seed/source binding is never replaced.
    pub seed_tail_consumed: bool,
    pub limits: StreamLimits,
    pub held_at: Option<Ts>,
}
mod artifact;
impl<'a> DriverHistory<'a> {
    pub(in crate::replay::driver) fn capture_owned_snapshot(
        &self,
        settings: ReplaySettings<'_>,
        at: Ts,
    ) -> Result<OwnedHistorySnapshot, DumpError> {
        self.check_failure()?;
        let (
            HistoryBook::Owned(book),
            ProducerState::Stream {
                stream,
                held,
                pending,
                seed_at,
                seed_native_tail,
                seed_tail_consumed,
                limits,
            },
        ) = (&self.book, &self.producer)
        else {
            return Err(refuse("borrowed history requires immutable replay binding"));
        };
        Ok(OwnedHistorySnapshot {
            source_binding: *self.source_binding.as_ref().map_err(refuse)?,
            schema: "crypto.v3.OwnedHistorySnapshot.v2".into(),
            captured_at: at,
            symbol: settings.symbol,
            config_hash: settings.config_hash,
            history_start: settings.history_start,
            book: book.capture_snapshot_checked(at)?,
            stream: stream.capture_snapshot_checked(at).map_err(refuse)?,
            pending: pending.clone(),
            seed_at: *seed_at,
            seed_native_tail: *seed_native_tail,
            seed_tail_consumed: *seed_tail_consumed,
            limits: *limits,
            held_at: held.as_ref().map(PitFacts::decision_at),
        })
    }
    pub(in crate::replay::driver) fn prepare_owned_snapshot(
        &self,
        s: OwnedHistorySnapshot,
        settings: ReplaySettings<'a>,
        at: Ts,
        budget: SnapshotLimits,
    ) -> Result<Self, DumpError> {
        // A private original-seed base is allowed here, but a terminal failure is not cleared.
        self.check_restore_eligible()?;
        let ProducerState::Stream {
            limits,
            seed_at,
            seed_native_tail,
            seed_tail_consumed,
            ..
        } = &self.producer
        else {
            return Err(refuse("owned history cannot replace borrowed replay"));
        };
        if s.schema != "crypto.v3.OwnedHistorySnapshot.v2"
            || s.source_binding != *self.source_binding.as_ref().map_err(refuse)?
            || s.captured_at != at
            || s.symbol != settings.symbol
            || s.config_hash != settings.config_hash
            || s.history_start != settings.history_start
            || s.limits != *limits
            || s.seed_at != *seed_at
            || s.seed_native_tail != *seed_native_tail
            || (s.seed_tail_consumed && s.seed_native_tail.is_none())
            || (*seed_tail_consumed && !s.seed_tail_consumed)
            || s.seed_at < s.history_start
            || s.seed_at > at
            || s.pending.len() > budget.max_entries
        {
            return Err(refuse(
                "owned history snapshot identity/seed/cut/limits differs",
            ));
        }
        let book =
            BarBook::restore_snapshot_checked(s.book, settings.venue, settings.symbol, at, budget)?;
        // D-50: the book's and the stream's 15m sections exist exactly for a 15m lane.
        if book.is_tracking_m15() != settings.stfs.contains(&crypto_domain::time::Tf::M15) {
            return Err(refuse("owned history 15m section differs from its 15m sTF"));
        }
        if let Some(tail) = s.seed_native_tail
            && (tail.checked_add(crypto_domain::num::Dur::MINUTE)? != s.seed_at
                || (!s.seed_tail_consumed && !book.read_seed_tail_reconstruction_ready(s.seed_at))
                || (s.seed_tail_consumed && !book.has_consumed_seed_tail(s.seed_at)?))
        {
            return Err(refuse(
                "owned seed-tail capability/admitted native minute differs",
            ));
        }
        let mut stream = MapStream::restore_snapshot_checked(
            s.stream,
            settings.symbol,
            settings.tick,
            settings.map,
            *limits,
            at,
            budget,
        )
        .map_err(refuse)?;
        if stream.is_tracking_m15() != book.is_tracking_m15() {
            return Err(refuse(
                "owned producer 15m series differs from its bar book",
            ));
        }
        let producer_at = stream
            .read_applied_at()
            .ok_or_else(|| refuse("missing owned producer cut"))?;
        let producer_start = s.seed_native_tail.unwrap_or(s.seed_at);
        if producer_at < producer_start
            || (s.seed_native_tail.is_some()
                && !s.seed_tail_consumed
                && producer_at != producer_start)
            || s.held_at.is_some_and(|held| held != producer_at)
        {
            return Err(refuse("owned history producer/held cut differs"));
        }
        let mut pending = std::collections::BTreeMap::new();
        let mut last_pending = std::collections::BTreeMap::new();
        for bar in &s.pending {
            let close = bar.close_time()?;
            if !book.read_tracked_tfs().any(|tf| tf == bar.tf)
                || close <= producer_at
                || close > at
                || pending.insert((bar.tf, bar.open_time), bar).is_some()
                || last_pending
                    .insert(bar.tf, bar.open_time)
                    .is_some_and(|previous| previous >= bar.open_time)
            {
                return Err(refuse("owned pending map bar cut/identity differs"));
            }
        }
        // Every known history bar is either already in the exact producer prefix or pending;
        // a dropped pending close would silently omit a future level arrival after restore.
        for tf in book.read_tracked_tfs() {
            let all = book
                // Seed trimming already selected the origin. A newly completed week/month
                // can open before that origin and is nevertheless a native pending input.
                .read_closed(tf, Ts(i64::MIN), at)
                .unwrap_or_default();
            if all.len() > limits.max_bars_per_tf {
                return Err(refuse(
                    "owned retained history exceeds native timeframe capacity",
                ));
            }
            let split =
                all.partition_point(|bar| bar.close_time().is_ok_and(|close| close <= producer_at));
            if &all[..split] != stream.read_retained_bars(tf).map_err(refuse)? {
                return Err(refuse(
                    "owned bar book differs from original producer input",
                ));
            }
            for bar in &all[split..] {
                if pending.remove(&(bar.tf, bar.open_time)) != Some(bar) {
                    return Err(refuse(
                        "owned pending close omitted or differs from bar book",
                    ));
                }
            }
        }
        if !pending.is_empty() {
            return Err(refuse("pending input is absent from owned bar book"));
        }
        // Recovery checkpoints precede the first new decision. Apply the owned current-cut
        // retention contract now, after authenticating the complete original producer input.
        stream.retain_current_revisions().map_err(refuse)?;
        let held = if s.held_at.is_some() {
            stream.read_restored_facts().map_err(refuse)?
        } else {
            None
        };
        Ok(Self {
            source_binding: self.source_binding.clone(),
            book: HistoryBook::Owned(Box::new(book)),
            failed: None,
            restoring: false,
            producer: ProducerState::Stream {
                stream,
                held,
                pending: s.pending,
                seed_at: s.seed_at,
                seed_native_tail: s.seed_native_tail,
                seed_tail_consumed: s.seed_tail_consumed,
                limits: s.limits,
            },
        })
    }
}
