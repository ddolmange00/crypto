//! Reconcile only proved selected marks; raw trade recurrence must actually catch up.
use super::*;
use crypto_domain::num::Dur;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::time::Tf;
use crypto_store::lake::{MarkRow, PublicationHistory};
mod snapshot;
pub(in crate::live::recorder) use snapshot::TradePublicationReplaySnapshot;

pub(in crate::live::recorder) struct PreparedPublications {
    selectors: BTreeMap<Symbol, MarkRowSelector>,
    replay: TradePublicationReplay,
    used: SnapshotLimits,
}

impl PreparedPublications {
    pub(in crate::live::recorder) fn validate_guard_budget(
        &self,
        entries: usize,
        limits: SnapshotLimits,
    ) -> Result<(), LiveError> {
        if self
            .used
            .max_entries
            .checked_add(entries)
            .is_none_or(|n| n > limits.max_entries)
            || self.used.max_string_bytes > limits.max_string_bytes
        {
            return Err(LiveError::frame(
                "merged publication and quarantine owners exceed budget",
            ));
        }
        Ok(())
    }

    pub(in crate::live::recorder) fn adopt_checkpoint_replay(
        &mut self,
        saved: TradePublicationReplaySnapshot,
        core: &RecorderCore,
        history: &PublicationHistory,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<(), LiveError> {
        let before = self.replay.pending.len() + self.replay.expected.len();
        self.replay
            .adopt_checkpoint(saved, core, history, at, limits)?;
        let after = self.replay.pending.len() + self.replay.expected.len();
        self.used.max_entries = self
            .used
            .max_entries
            .checked_add(after - before)
            .ok_or_else(|| LiveError::frame("merged publication budget overflow"))?;
        if self.used.max_entries > limits.max_entries {
            return Err(LiveError::frame("merged publication owners exceed budget"));
        }
        Ok(())
    }
    /// Authenticated cold adoption may preserve these exact unpublished selector rows.
    /// The added map coexists with the prepared native owners, so its entries share their budget.
    pub(in crate::live::recorder) fn unpublished_marks(
        &self,
        limits: SnapshotLimits,
    ) -> Result<BTreeMap<(Symbol, Ts), MarkRow>, LiveError> {
        let mut entries = self.used.max_entries;
        for selector in self.selectors.values() {
            entries = entries
                .checked_add(selector.pending_rows().len())
                .ok_or_else(|| LiveError::frame("unpublished mark adoption budget overflow"))?;
        }
        if entries > limits.max_entries || self.used.max_string_bytes > limits.max_string_bytes {
            return Err(LiveError::frame(
                "unpublished mark adoption budget exceeded",
            ));
        }
        Ok(self
            .selectors
            .iter()
            .flat_map(|(&symbol, selector)| {
                selector
                    .pending_rows()
                    .map(move |row| ((symbol, Ts(row.open_time_us)), row.clone()))
            })
            .collect())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(in crate::live::recorder) enum TradeRecoveryReadiness {
    Waiting,
    Ready,
}

pub(in crate::live::recorder) struct TradePublicationReplay {
    pending: BTreeSet<(Symbol, Ts)>,
    expected: BTreeMap<Symbol, (Ts, u64)>,
    through: Ts,
    gaps_before: u64,
}

impl TradePublicationReplay {
    pub(in crate::live::recorder) fn acknowledge(&mut self, symbol: Symbol, open: Ts) {
        self.pending.remove(&(symbol, open));
    }
    pub(in crate::live::recorder) fn pending_count(&self) -> usize {
        self.pending.len()
    }

    pub(in crate::live::recorder) fn read_readiness(
        &self,
        core: &RecorderCore,
    ) -> Result<TradeRecoveryReadiness, LiveError> {
        core.last_decision_position_checked()?;
        if core.counters.trade_gaps != self.gaps_before {
            return Err(LiveError::frame("trade catchup crossed an ID gap"));
        }
        let mut waiting = !self.pending.is_empty();
        for symbol in CORE_SYMBOLS {
            let native = core
                .trades
                .get(&symbol)
                .ok_or_else(|| LiveError::frame("trade catchup owner missing"))?
                .capture_snapshot();
            if !native.poll_coverage_required
                || native.catchup_until.is_some()
                || native
                    .poll_covered_through
                    .is_none_or(|covered| covered < self.through)
            {
                waiting = true;
            }
            if let Some(open) = native.open {
                let due = open
                    .open_time
                    .checked_add(Dur::MINUTE)?
                    .checked_add(core.policy.rollup_close_grace)?;
                if due <= self.through {
                    waiting = true;
                }
            }
            if let Some(&(open, last_id)) = self.expected.get(&symbol)
                && !self.pending.contains(&(symbol, open))
                && (native.last_emitted.is_none_or(|last| last < open)
                    || native.last_id.is_none_or(|last| last < last_id))
            {
                return Err(LiveError::frame(
                    "trade publication acknowledgment exceeds native recurrence",
                ));
            }
        }
        Ok(if waiting {
            TradeRecoveryReadiness::Waiting
        } else {
            TradeRecoveryReadiness::Ready
        })
    }

    /// What the readiness above is still waiting for, by value (resident progress line).
    pub(in crate::live::recorder) fn describe_waiting(&self, core: &RecorderCore) -> String {
        let mut out = format!(
            "through={} pending={} first_pending={:?}",
            self.through.0,
            self.pending.len(),
            self.pending
                .iter()
                .next()
                .map(|(s, t)| (s.to_string(), t.0)),
        );
        for symbol in CORE_SYMBOLS {
            if let Some(native) = core.trades.get(&symbol).map(|t| t.capture_snapshot()) {
                out.push_str(&format!(
                    " {symbol}:[required={} catchup_until={:?} covered={:?} open={:?}]",
                    native.poll_coverage_required,
                    native.catchup_until.map(|t| t.0),
                    native.poll_covered_through.map(|t| t.0),
                    native.open.map(|o| o.open_time.0),
                ));
            }
        }
        out
    }

    pub(in crate::live::recorder) fn confirm(&self, core: &RecorderCore) -> Result<(), LiveError> {
        match self.read_readiness(core)? {
            TradeRecoveryReadiness::Ready => Ok(()),
            TradeRecoveryReadiness::Waiting => Err(LiveError::frame(
                "trade publications, query coverage or native timer remain incomplete",
            )),
        }
    }
}

impl RecorderCore {
    /// The selector's startup minute backfill is unfinished and has not reached this minute,
    /// so `release_due` still holds its pending row (`MarkRowSelector::release_due`).
    pub(in crate::live::recorder) fn is_mark_minute_blocked_by_backfill(
        &self,
        symbol: Symbol,
        open: Ts,
    ) -> bool {
        self.selectors
            .get(&symbol)
            .and_then(|selector| selector.backfill_proof())
            .is_some_and(|proof| !proof.finished && open >= proof.start)
    }

    pub(in crate::live::recorder) fn describe_mark_selectors(&self) -> String {
        self.selectors
            .iter()
            .map(|(symbol, selector)| format!(" sel:{symbol}:[{}]", selector.describe()))
            .collect()
    }

    pub(in crate::live::recorder) fn prepare_publication_reconciliation(
        &self,
        history: &PublicationHistory,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<PreparedPublications, LiveError> {
        self.last_decision_position_checked()?;
        let window = history.window();
        if at < self.observed_through
            || history.availability_cutoff_us() != at.0
            || window.t1_us != Tf::M1.bar_open(at)?.0
        {
            return Err(LiveError::frame(
                "publication history does not cover the current reconciliation cutoff",
            ));
        }
        let mut entries = self.selectors.len();
        let mut string_bytes = 0usize;
        for selector in self.selectors.values() {
            let usage = selector.capture_snapshot().budget_usage()?;
            entries = entries
                .checked_add(usage.max_entries)
                .ok_or_else(|| LiveError::frame("publication selector budget overflow"))?;
            string_bytes = string_bytes
                .checked_add(usage.max_string_bytes)
                .ok_or_else(|| LiveError::frame("publication selector text budget overflow"))?;
        }
        if entries > limits.max_entries || string_bytes > limits.max_string_bytes {
            return Err(LiveError::frame("publication selector budget exceeded"));
        }
        let mut selectors = self.selectors.clone();
        for (&symbol, selector) in &mut selectors {
            let mut originals = BTreeMap::new();
            for row in selector.pending_rows() {
                if row.open_time_us < window.t0_us || row.open_time_us >= window.t1_us {
                    return Err(LiveError::frame(
                        "publication history omits a checkpoint mark selection",
                    ));
                }
                if let Some(original) = history.read_mark(symbol, row.open_time_us) {
                    originals.insert(Ts(row.open_time_us), original.clone());
                }
            }
            selector.reconcile_published_rows(&originals, at, limits.max_entries)?;
        }
        let mut pending = BTreeSet::new();
        let mut expected = BTreeMap::new();
        for symbol in CORE_SYMBOLS {
            let native = self
                .trades
                .get(&symbol)
                .map(TradeMinuteBuilder::capture_snapshot);
            let last_emitted = native.as_ref().and_then(|state| state.last_emitted);
            let start = match last_emitted {
                Some(last) => Some(last.checked_add(Dur::MINUTE)?),
                None => native
                    .as_ref()
                    .and_then(|state| state.open.as_ref().map(|open| open.open_time)),
            };
            if start.is_some_and(|start| start.0 < window.t0_us) {
                return Err(LiveError::frame(
                    "publication history omits the checkpoint trade prefix",
                ));
            }
            for row in history.trade_rows(symbol) {
                let open = Ts(row.open_time_us);
                if last_emitted.is_some_and(|last| open <= last) {
                    continue;
                }
                let last_id = u64::try_from(row.last_agg_trade_id)
                    .map_err(|_| LiveError::frame("negative original trade cursor"))?;
                // One acknowledgment key per row and one latest native cursor per symbol.
                // Resolved mark slots replace pending slots one-for-one in the same budget.
                let added = 1 + usize::from(!expected.contains_key(&symbol));
                entries = entries
                    .checked_add(added)
                    .ok_or_else(|| LiveError::frame("publication replay budget overflow"))?;
                if entries > limits.max_entries {
                    return Err(LiveError::frame(
                        "publication reconciliation entry budget exceeded",
                    ));
                }
                pending.insert((symbol, open));
                expected.insert(symbol, (open, last_id));
            }
        }
        Ok(PreparedPublications {
            selectors,
            used: SnapshotLimits {
                max_entries: entries,
                max_string_bytes: string_bytes,
            },
            replay: TradePublicationReplay {
                pending,
                expected,
                through: at,
                gaps_before: self.counters.trade_gaps,
            },
        })
    }

    pub(in crate::live::recorder) fn apply_publication_reconciliation(
        &mut self,
        prepared: PreparedPublications,
    ) -> TradePublicationReplay {
        self.selectors = prepared.selectors;
        // No raw sample, bar cursor, trade cursor, counter, sequence or economic cut is advanced.
        prepared.replay
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_domain::num::Px;

    #[test]
    fn unpublished_mark_copy_preserves_native_row_and_shares_prepared_owner_budget() {
        let mut builder = MarkMinuteBuilder::new(MarkSource::MarkWs);
        let mut selector = MarkRowSelector::new(Dur::MINUTE);
        let mut native = BTreeMap::new();
        for minute in 0..=3 {
            let at = Ts(minute * Dur::MINUTE.0);
            if let Some(row) = builder.record_sample(at, Px(100), at).unwrap() {
                native.insert(Ts(row.open_time_us), row.clone());
                selector.record_sampled(row);
            }
        }
        let known = Ts(2 * Dur::MINUTE.0);
        let at = Ts(4 * Dur::MINUTE.0);
        selector
            .reconcile_published_rows(&BTreeMap::from([(known, native[&known].clone())]), at, 10)
            .unwrap();
        let usage = selector.capture_snapshot().budget_usage().unwrap();
        let used = SnapshotLimits {
            max_entries: 1 + usage.max_entries,
            max_string_bytes: usage.max_string_bytes,
        };
        let prepared = PreparedPublications {
            selectors: BTreeMap::from([(Symbol::BTC, selector)]),
            replay: TradePublicationReplay {
                pending: BTreeSet::new(),
                expected: BTreeMap::new(),
                through: at,
                gaps_before: 0,
            },
            used,
        };
        let before = prepared.selectors[&Symbol::BTC].capture_snapshot();
        // The returned map alone fits, but it must coexist with three prepared owner entries.
        assert_eq!(used.max_entries, 3);
        assert!(prepared.unpublished_marks(used).is_err());
        let limits = SnapshotLimits {
            max_entries: used.max_entries + 1,
            ..used
        };
        assert!(
            prepared
                .unpublished_marks(SnapshotLimits {
                    max_string_bytes: used.max_string_bytes - 1,
                    ..limits
                })
                .is_err()
        );
        let held = Ts(Dur::MINUTE.0);
        let rows = prepared.unpublished_marks(limits).unwrap();
        assert_eq!(
            rows,
            BTreeMap::from([((Symbol::BTC, held), native[&held].clone())])
        );
        assert_eq!(prepared.selectors[&Symbol::BTC].capture_snapshot(), before);
        assert!(!rows.contains_key(&(Symbol::BTC, known)));
    }
}
