//! Small prepared source proofs; no Kernel copy, source fetch or transport restart.
use super::*;
use crate::live::ingest::{
    ClosedMinutePlan, ClosedMinutePollCommand, MinuteAdmissionReceipt, MinuteBackfillProof,
};

pub(in crate::live::recorder) struct PreparedCoreBackfill {
    selectors: Vec<(Symbol, MinuteBackfillProof)>,
    observed_at: Ts,
}

pub(in crate::live::recorder) struct PreparedRecordedCoreSources {
    selectors: Vec<(Symbol, MarkRowSelector)>,
    pub(in crate::live::recorder) marks: Vec<(Symbol, MarkRow)>,
    observed_at: Ts,
}
#[derive(Clone, Copy)]
pub(in crate::live::recorder) struct MinuteSourcePrefix {
    pub bar_through: Ts,
    pub mark_through: Ts,
}

/// Lent by the original selector for one whole, acknowledged official-mark page.
pub(in crate::live::recorder) struct NativeMarkBoundary {
    symbol: Symbol,
    first_unemitted: Ts,
    window: ClosedMinutePlan,
    receipt: Ts,
}

impl NativeMarkBoundary {
    pub(in crate::live::recorder) fn permits(&self, symbol: Symbol, row: &MarkRow) -> bool {
        self.symbol == symbol
            && row.mark_source == MarkSource::MarkOfficial
            && row.available_at_us == self.receipt.0
            && row.open_time_us >= self.first_unemitted.0
            && self.window.contains(Ts(row.open_time_us))
    }
}

impl RecorderCore {
    pub(in crate::live::recorder) fn read_native_mark_boundary(
        &self,
        input: &IngestInput,
    ) -> Result<Option<NativeMarkBoundary>, LiveError> {
        let IngestInput::RestPolled {
            endpoint: RestEndpoint::MarkPriceKlines1m,
            symbol,
            frames,
            at,
            ..
        } = input
        else {
            return Ok(None);
        };
        let Some(selector) = self.selectors.get(symbol) else {
            return Ok(None);
        };
        let Some(proof) = selector.backfill_proof().filter(|proof| !proof.finished) else {
            return Ok(None);
        };
        proof.validate_sealed(*at)?;
        let Some(window) = proof.window else {
            return Ok(None);
        };
        // The page receipt is its frames' reply receipt; `at` is the poller's later observation
        // (`ingest/minute_poll.rs` reads the clock after decoding), as in `validate_backfill_input`.
        // Passing `at` failed every page by a few ms (2026-10-08 01:54 "page hole, order or
        // receipt differs": frame 061361378 vs page 061371997).
        let receipt = frames
            .first()
            .ok_or_else(|| LiveError::frame("empty startup minute page"))?
            .received_at;
        if receipt > *at {
            return Err(LiveError::frame(
                "startup minute receipt is after poll observation",
            ));
        }
        window.validate_frames(RestEndpoint::MarkPriceKlines1m, *symbol, receipt, frames)?;
        let first_unemitted = selector
            .read_last_emitted_close()?
            .unwrap_or(proof.preserved_mark_through)
            .max(proof.through);
        Ok(Some(NativeMarkBoundary {
            symbol: *symbol,
            first_unemitted,
            window,
            receipt,
        }))
    }

    pub(in crate::live::recorder) fn read_native_context_boundary(
        &self,
        input: &IngestInput,
    ) -> Result<Option<super::super::context::NativeContextBoundary>, LiveError> {
        let IngestInput::RestPolled {
            endpoint, symbol, ..
        } = input
        else {
            return Ok(None);
        };
        self.context.read_publication_boundary(*endpoint, *symbol)
    }

    /// Borrow the original monotone R1 boundary before this poll advances its native owner.
    /// An empty owner has no grant unless the original bounded startup proof supplies it.
    pub(in crate::live::recorder) fn read_native_bar_floor(
        &self,
        input: &IngestInput,
    ) -> Result<Option<(Symbol, Ts)>, LiveError> {
        let IngestInput::RestPolled {
            endpoint: RestEndpoint::Klines1m,
            symbol,
            ..
        } = input
        else {
            return Ok(None);
        };
        let floor = self.bars.read_last_close(*symbol)?.or_else(|| {
            self.selectors
                .get(symbol)
                .and_then(|selector| selector.backfill_proof())
                .map(|proof| proof.preserved_bar_through)
        });
        Ok(floor.map(|floor| (*symbol, floor)))
    }

    /// Official REST repeats must respect the original selector's completed ownership.
    pub(in crate::live::recorder) fn read_native_mark_floor(
        &self,
        input: &IngestInput,
    ) -> Result<Option<(Symbol, Ts)>, LiveError> {
        let IngestInput::RestPolled {
            endpoint: RestEndpoint::MarkPriceKlines1m,
            symbol,
            ..
        } = input
        else {
            return Ok(None);
        };
        self.selectors
            .get(symbol)
            .map(MarkRowSelector::read_last_emitted_close)
            .transpose()
            .map(|floor| floor.flatten().map(|floor| (*symbol, floor)))
    }

    pub(in crate::live::recorder) fn validate_recorded_closed_minute_page(
        &self,
        endpoint: RestEndpoint,
        symbol: Symbol,
        frames: &[SequencedFrame],
        at: Ts,
    ) -> Result<(), LiveError> {
        let proof = self
            .selectors
            .get(&symbol)
            .and_then(|selector| selector.backfill_proof())
            .ok_or_else(|| {
                LiveError::frame("recorded minute page lacks CORE5 checkpoint source proof")
            })?;
        proof.validate_sealed(at)?;
        proof
            .window
            .ok_or_else(|| LiveError::frame("recorded minute page lacks acknowledged Range"))?
            .validate_sequenced_page(endpoint, symbol, frames, at)
    }
    /// The coordinator first matches this original cut to its complete authenticated raw pages.
    pub(in crate::live::recorder) fn prepare_recorded_closed_minute_sources(
        &self,
        step: &crate::replay::kernel_run::TapeStep,
    ) -> Result<PreparedRecordedCoreSources, LiveError> {
        let mut selectors = Vec::new();
        let mut marks = Vec::new();
        for symbol in CORE_SYMBOLS {
            let Some(original) = self.selectors.get(&symbol) else {
                continue;
            };
            let Some(mut proof) = original.backfill_proof().cloned() else {
                continue;
            };
            proof.page_bar_received = true;
            proof.page_mark_received = true;
            proof.validate_sealed(step.batch.decision_at)?;
            let mut selector = original.clone();
            selector.apply_backfill(proof);
            for e in &step.batch.events {
                if e.symbol != Some(symbol) {
                    continue;
                }
                // Same admission as the pending-input owner (`inputs/marks/recorded.rs`): only a
                // mark the proof can admit advances it. An ordinary-poll mark after the backfill
                // finished is not backfill evidence; recording it failed every resume
                // ("finished=true window=None", 2026-10-07) and would split the two proofs that
                // `validate_backfill_binding` requires to be equal.
                if let Some(crate::kernel::event::EventPayload::Mark(mark)) =
                    step.payloads.get(&e.event_id)
                    && let Some((ohlc, receipt)) = mark.official
                    && selector.backfill_proof().is_some_and(|proof| {
                        !proof.contains_recorded(mark.open_time, receipt)
                            && proof.can_admit(mark.open_time, receipt)
                    })
                {
                    // The guarded caller has matched this cut to its complete original raw
                    // page. Replay the native selector with that exact OHLC and receipt, not
                    // just its permission cursor. Carry every emitted row to buffer adoption
                    // so a committed cut cannot manufacture a publication or lose its row.
                    let bar = crate::live::normalize::MarkKline {
                        open_time: mark.open_time,
                        open: ohlc.open,
                        high: ohlc.high,
                        low: ohlc.low,
                        close: ohlc.close,
                    };
                    marks.extend(
                        selector
                            .record_official(&bar, receipt)?
                            .into_iter()
                            .map(|row| (symbol, row)),
                    );
                }
            }
            selectors.push((symbol, selector));
        }
        Ok(PreparedRecordedCoreSources {
            selectors,
            marks,
            observed_at: step.batch.decision_at,
        })
    }

    pub(in crate::live::recorder) fn apply_recorded_closed_minute_sources(
        &mut self,
        prepared: PreparedRecordedCoreSources,
    ) {
        for (symbol, selector) in prepared.selectors {
            self.selectors.insert(symbol, selector);
        }
        self.record_observation_time(prepared.observed_at);
    }
    pub(in crate::live::recorder) fn read_backfill_source_prefixes(
        &self,
        confirmed: Ts,
    ) -> Result<BTreeMap<Symbol, MinuteSourcePrefix>, LiveError> {
        CORE_SYMBOLS
            .into_iter()
            .map(|symbol| {
                Ok((
                    symbol,
                    MinuteSourcePrefix {
                        bar_through: self
                            .bars
                            .read_last_close(symbol)?
                            .unwrap_or(confirmed)
                            .max(confirmed),
                        mark_through: if let Some(selector) = self.selectors.get(&symbol) {
                            selector
                                .read_last_emitted_close()?
                                .unwrap_or(confirmed)
                                .max(confirmed)
                        } else {
                            confirmed
                        },
                    },
                ))
            })
            .collect()
    }
    pub(super) fn validate_backfill_input(&self, input: &IngestInput) -> Result<(), LiveError> {
        let IngestInput::RestPolled {
            endpoint,
            symbol,
            frames,
            trade_poll,
            at,
        } = input
        else {
            return Ok(());
        };
        if !matches!(
            endpoint,
            RestEndpoint::Klines1m | RestEndpoint::MarkPriceKlines1m
        ) {
            return Ok(());
        }
        let Some(proof) = self
            .selectors
            .get(symbol)
            .and_then(|selector| selector.backfill_proof())
        else {
            return Ok(());
        };
        proof.validate_sealed(*at)?;
        if proof.finished {
            return Ok(());
        }
        let window = proof.window.ok_or_else(|| {
            LiveError::frame("startup minute input precedes bounded authorization")
        })?;
        if trade_poll.is_some() {
            return Err(LiveError::frame(
                "minute backfill carries unrelated trade receipt",
            ));
        }
        let receipt = frames
            .first()
            .ok_or_else(|| LiveError::frame("empty startup minute page"))?
            .received_at;
        if receipt > *at {
            return Err(LiveError::frame(
                "startup minute receipt is after poll observation",
            ));
        }
        window.validate_frames(*endpoint, *symbol, receipt, frames)
    }
    pub(in crate::live::recorder) fn prepare_backfill_arm(
        &self,
        origins: &BTreeMap<Symbol, MinuteBackfillProof>,
        at: Ts,
    ) -> Result<PreparedCoreBackfill, LiveError> {
        if at < self.observed_through {
            return Err(LiveError::frame(
                "backfill arm precedes recorder observation",
            ));
        }
        let mut selectors = Vec::with_capacity(CORE_SYMBOLS.len());
        for symbol in CORE_SYMBOLS {
            let origin = origins
                .get(&symbol)
                .ok_or_else(|| LiveError::frame("CORE5 checked pending prefix proof missing"))?;
            let start = origin.intake_start;
            if self
                .bars
                .read_last_close(symbol)?
                .is_some_and(|close| close > origin.preserved_bar_through)
            {
                return Err(LiveError::frame(
                    "R1 source cursor already exceeds confirmed cut; consume original pending first",
                ));
            }
            let empty = MarkRowSelector::new(self.policy.mark_official_window);
            let selector = self.selectors.get(&symbol).unwrap_or(&empty);
            let mut proof = selector.prepare_backfill_arm_preserving(
                start,
                origin.preserved_mark_through,
                at,
            )?;
            proof.seed_tail_reconstruction = origin.seed_tail_reconstruction;
            proof.preserved_mark_through = origin.preserved_mark_through;
            proof.preserved_bar_through = origin.preserved_bar_through;
            proof.through = origin.through;
            if proof != *origin {
                return Err(LiveError::frame(
                    "recorder startup origin differs from consumer proof",
                ));
            }
            selectors.push((symbol, proof));
        }
        Ok(PreparedCoreBackfill {
            selectors,
            observed_at: at,
        })
    }

    pub(in crate::live::recorder) fn prepare_backfill_window(
        &self,
        plan: ClosedMinutePlan,
        at: Ts,
    ) -> Result<PreparedCoreBackfill, LiveError> {
        let mut selectors = Vec::with_capacity(CORE_SYMBOLS.len());
        for symbol in CORE_SYMBOLS {
            let selector = self
                .selectors
                .get(&symbol)
                .ok_or_else(|| LiveError::frame("CORE5 backfill selector is not armed"))?;
            let proof = selector.prepare_backfill_window(plan, at)?;
            if self
                .bars
                .read_last_close(symbol)?
                .is_some_and(|close| close > plan.end.max(proof.preserved_bar_through))
            {
                return Err(LiveError::frame(
                    "R1 cursor exceeds authenticated original pending prefix",
                ));
            }
            selectors.push((symbol, proof));
        }
        Ok(PreparedCoreBackfill {
            selectors,
            observed_at: at,
        })
    }

    pub(in crate::live::recorder) fn prepare_backfill_finish(
        &self,
        through: Ts,
        at: Ts,
    ) -> Result<PreparedCoreBackfill, LiveError> {
        let selectors = CORE_SYMBOLS
            .into_iter()
            .map(|symbol| {
                let selector = self
                    .selectors
                    .get(&symbol)
                    .ok_or_else(|| LiveError::frame("CORE5 backfill selector is not armed"))?;
                Ok((symbol, selector.prepare_backfill_finish(through, at)?))
            })
            .collect::<Result<_, LiveError>>()?;
        Ok(PreparedCoreBackfill {
            selectors,
            observed_at: at,
        })
    }

    pub(in crate::live::recorder) fn prepare_backfill_acknowledgement(
        &self,
        command: ClosedMinutePollCommand,
        receipt: MinuteAdmissionReceipt,
    ) -> Result<PreparedCoreBackfill, LiveError> {
        let selectors = CORE_SYMBOLS
            .into_iter()
            .map(|symbol| {
                let proof = self
                    .selectors
                    .get(&symbol)
                    .and_then(|selector| selector.backfill_proof())
                    .ok_or_else(|| LiveError::frame("CORE5 source admission proof missing"))?;
                Ok((symbol, proof.acknowledge(command, receipt)?))
            })
            .collect::<Result<_, LiveError>>()?;
        Ok(PreparedCoreBackfill {
            selectors,
            observed_at: self.observed_through,
        })
    }

    pub(in crate::live::recorder) fn prepare_recorded_closed_minute_admission(
        &self,
        command: ClosedMinutePollCommand,
        receipt: MinuteAdmissionReceipt,
        guard: &crypto_store::holdout::HoldoutLedger,
        at: Ts,
    ) -> Result<PreparedCoreBackfill, LiveError> {
        let mut selectors = Vec::with_capacity(CORE_SYMBOLS.len());
        for symbol in CORE_SYMBOLS {
            let mut proof = self
                .selectors
                .get(&symbol)
                .and_then(|selector| selector.backfill_proof())
                .ok_or_else(|| {
                    LiveError::frame("recorded source admission lacks checkpoint proof")
                })?
                .clone();
            if proof.read_command() != Some(command) {
                proof = match command {
                    ClosedMinutePollCommand::Range(plan) => proof.prepare_window(plan, at)?,
                    ClosedMinutePollCommand::Ordinary => proof.finish(proof.through, at)?,
                    ClosedMinutePollCommand::Waiting => {
                        return Err(LiveError::frame(
                            "Waiting is not source admission authority",
                        ));
                    }
                };
            }
            if let ClosedMinutePollCommand::Range(plan) = command {
                ClosedMinutePlan::authorize(
                    guard,
                    plan.start,
                    plan.end,
                    plan.limit,
                    plan.authorized_at,
                )?;
                if self
                    .bars
                    .read_last_close(symbol)?
                    .is_some_and(|close| close > plan.end.max(proof.preserved_bar_through))
                {
                    return Err(LiveError::frame(
                        "recorded range runs behind original R1 source cursor",
                    ));
                }
            }
            proof = proof.acknowledge(command, receipt)?;
            proof.validate_sealed(at)?;
            selectors.push((symbol, proof));
        }
        Ok(PreparedCoreBackfill {
            selectors,
            observed_at: at,
        })
    }

    pub(in crate::live::recorder) fn apply_backfill(&mut self, prepared: PreparedCoreBackfill) {
        for (symbol, proof) in prepared.selectors {
            self.selectors
                .entry(symbol)
                .or_insert_with(|| MarkRowSelector::new(self.policy.mark_official_window))
                .apply_backfill(proof);
        }
        // This is the original successful permission observation, not a new market cut.
        self.record_observation_time(prepared.observed_at);
    }

    pub(in crate::live::recorder) fn validate_backfill_binding(
        &self,
        proofs: &BTreeMap<Symbol, MinuteBackfillProof>,
    ) -> Result<(), LiveError> {
        for symbol in CORE_SYMBOLS {
            if self
                .selectors
                .get(&symbol)
                .and_then(|selector| selector.backfill_proof())
                != proofs.get(&symbol)
            {
                return Err(LiveError::frame("recorder/input backfill proof differs"));
            }
        }
        Ok(())
    }
}
