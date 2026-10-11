//! Confirmed consumer cursor and bounded startup windows; no fast-forward or synthetic receipt.
use super::*;
use crate::live::ingest::{ClosedMinutePlan, MinuteBackfillProof};
use crypto_store::holdout::HoldoutLedger;

/// Conservative bound for the fixed native M1 bar/mark plus envelope JSON (bounded integer
/// fields, fixed digests, no provider text). Actual serialized bytes retain their existing check.
const MAX_MINUTE_INPUT_BYTES: usize = 4096;
pub(in crate::live::recorder) struct PreparedCatchupArm {
    pub consumer: MinuteBackfillProof,
    pub sources: std::collections::BTreeMap<Symbol, MinuteBackfillProof>,
}
pub(in crate::live::recorder) struct PreparedCatchupWindow {
    consumer: MinuteBackfillProof,
    plan: ClosedMinutePlan,
    late_fence: Ts,
}
pub(in crate::live::recorder) struct PreparedCatchupAcknowledgement {
    consumer: MinuteBackfillProof,
    receipt: crate::live::ingest::MinuteAdmissionReceipt,
}

impl DecisionInputs {
    /// Whether the restored native minute tails can start a catch-up at `start`. A tail may be
    /// behind the confirmed cursor only when the barrier closed before that minute's REST bar
    /// arrived and the received bar still waits in pending for the next step (late input):
    /// every close in `(tail, start]` must be an original pending bar of that symbol. REST bars
    /// regularly miss their own barrier (2026-10-11 00:01 BTC/ETH only, 00:02 none), so a
    /// checkpoint or stop inside that one-step lag is ordinary, not a lost minute.
    pub(in crate::live::recorder) fn accepts_native_tails(
        &self,
        tails: &std::collections::BTreeMap<Symbol, Option<Ts>>,
        start: Ts,
        reconstruction: bool,
        at: Ts,
    ) -> Result<bool, LiveError> {
        if tails.len() != CORE_SYMBOLS.len() {
            return Ok(false);
        }
        for (&symbol, tail) in tails {
            if !CORE_SYMBOLS.contains(&symbol) {
                return Ok(false);
            }
            let Some(tail) = *tail else {
                return Ok(false);
            };
            if tail == start {
                continue;
            }
            if reconstruction || tail > start {
                return Ok(false);
            }
            let mut close = tail.checked_add(Dur::MINUTE)?;
            while close <= start {
                let open = close.checked_sub(Dur::MINUTE)?;
                let waiting = self.pending.iter().any(|p| {
                    p.close == close
                        && p.facts.symbol == Some(symbol)
                        && p.facts.available_at <= at
                        && matches!(&p.body, EventPayload::Bar(bar)
                            if bar.open_time == open
                                && self.bars.get(&(symbol, open)).is_some_and(|identity| {
                                    identity.pending
                                        && p.body.digest().is_ok_and(|actual| actual == identity.digest)
                                }))
                });
                if !waiting {
                    return Ok(false);
                }
                close = close.checked_add(Dur::MINUTE)?;
            }
        }
        Ok(true)
    }

    pub(in crate::live::recorder) fn is_catchup_active(&self) -> bool {
        self.catchup.as_ref().is_some_and(|proof| !proof.finished)
    }
    pub(in crate::live::recorder) fn read_catchup_window(&self) -> Option<ClosedMinutePlan> {
        self.catchup.as_ref().and_then(|proof| proof.window)
    }
    pub(in crate::live::recorder) fn read_catchup_confirmed_through(
        &self,
    ) -> Result<Option<Ts>, LiveError> {
        self.check_failure()?;
        self.catchup
            .as_ref()
            .map(|proof| {
                if proof.finished {
                    self.boundary
                        .checked_sub(Dur::MINUTE)
                        .map_err(LiveError::from)
                } else {
                    Ok(proof.through)
                }
            })
            .transpose()
    }
    pub(in crate::live::recorder) fn read_backfill_proofs(
        &self,
    ) -> &std::collections::BTreeMap<Symbol, MinuteBackfillProof> {
        &self.marks.backfill
    }
    pub(in crate::live::recorder) fn read_catchup_proof(&self) -> Option<&MinuteBackfillProof> {
        self.catchup.as_ref()
    }

    pub(super) fn validate_catchup_snapshot(&self, at: Ts) -> Result<(), LiveError> {
        match &self.catchup {
            None if !self.marks.backfill.is_empty() => {
                Err(LiveError::frame("mark proof without startup consumer"))
            }
            Some(proof) => {
                for symbol in CORE_SYMBOLS {
                    let source =
                        self.marks.backfill.get(&symbol).ok_or_else(|| {
                            LiveError::frame("CORE5 startup source proof missing")
                        })?;
                    source.validate_sealed(at)?;
                    if source.start != proof.start
                        || source.armed_at != proof.armed_at
                        || source.window != proof.window
                        || source.finished != proof.finished
                        || source.admission != proof.admission
                        || source.seed_tail_reconstruction != proof.seed_tail_reconstruction
                        || source.intake_armed_at != proof.intake_armed_at
                        || source.previous_admission != proof.previous_admission
                        || source.intake_start != proof.intake_start
                        || source.through < proof.through
                    {
                        return Err(LiveError::frame(
                            "startup source/consumer proof binding differs",
                        ));
                    }
                }
                Ok(())
            }
            _ => Ok(()),
        }
    }
    pub(in crate::live::recorder) fn prepare_catchup_arm(
        &self,
        start: Ts,
        reconstruction: bool,
        at: Ts,
        prefixes: &std::collections::BTreeMap<
            Symbol,
            crate::live::recorder::core::MinuteSourcePrefix,
        >,
    ) -> Result<PreparedCatchupArm, LiveError> {
        self.check_failure()?;
        let confirmed = self.boundary.checked_sub(Dur::MINUTE)?;
        if if reconstruction {
            self.last_decision.is_some()
                || confirmed != self.seed_at
                || start != self.seed_at.checked_sub(Dur::MINUTE)?
        } else {
            start != confirmed
        } {
            return Err(LiveError::frame(
                "startup origin lacks exact native confirmed tail",
            ));
        }
        let mut proof = if let Some(old) = &self.catchup {
            if reconstruction {
                return Err(LiveError::frame(
                    "consumed seed cannot reconstruct its original tail again",
                ));
            }
            old.rearm(start, at)?
        } else {
            MinuteBackfillProof::arm(start, at)?
        };
        proof.seed_tail_reconstruction |= reconstruction;
        let mut sources = std::collections::BTreeMap::new();
        for symbol in CORE_SYMBOLS {
            let prefix = prefixes
                .get(&symbol)
                .ok_or_else(|| LiveError::frame("CORE5 original source prefix absent"))?;
            if prefix.bar_through > Tf::M1.bar_open(at)?
                || prefix.mark_through > Tf::M1.bar_open(at)?
            {
                return Err(LiveError::frame(
                    "original pending source prefix is after actual arm receipt",
                ));
            }
            let mut close = start.checked_add(Dur::MINUTE)?;
            while close <= prefix.bar_through {
                let open = close.checked_sub(Dur::MINUTE)?;
                if !self.pending.iter().any(|p|p.close == close && p.facts.symbol == Some(symbol)
                    && p.facts.available_at <= at && matches!(&p.body,EventPayload::Bar(bar)
                        if bar.open_time == open && self.bars.get(&(symbol,open)).is_some_and(|identity|
                            identity.pending && p.body.digest().is_ok_and(|actual|actual == identity.digest)))) {
                    return Err(LiveError::frame("original R1 scalar cursor contains a missing pending minute"));
                }
                close = close.checked_add(Dur::MINUTE)?;
            }
            self.marks.validate_original_prefix(
                symbol,
                start,
                prefix.mark_through,
                &self.pending,
                at,
            )?;
            let mut source = proof.clone();
            source.preserved_mark_through = prefix.mark_through;
            source.preserved_bar_through = prefix.bar_through;
            source.through = prefix.mark_through;
            sources.insert(symbol, source);
        }
        Ok(PreparedCatchupArm {
            consumer: proof,
            sources,
        })
    }

    pub(in crate::live::recorder) fn apply_catchup_arm(&mut self, prepared: PreparedCatchupArm) {
        self.marks.backfill = prepared.sources;
        self.catchup = Some(prepared.consumer);
    }

    pub(in crate::live::recorder) fn prepare_catchup_plan(
        &self,
        guard: &HoldoutLedger,
        maximum_rows: u16,
        now: Ts,
    ) -> Result<Option<ClosedMinutePlan>, LiveError> {
        self.check_failure()?;
        let Some(proof) = &self.catchup else {
            return Ok(None);
        };
        if proof.finished {
            return Ok(None);
        }
        proof.validate(now)?;
        let confirmed = self.boundary.checked_sub(Dur::MINUTE)?;
        let start = if proof.seed_tail_reconstruction && proof.through < self.seed_at {
            proof.start
        } else {
            confirmed
        };
        if start != proof.through {
            return Err(LiveError::frame(
                "backfill consumer confirmed cursor differs",
            ));
        }
        if let Some(plan) = proof.window
            && start < plan.end
        {
            ClosedMinutePlan::authorize(
                guard,
                plan.start,
                plan.end,
                plan.limit,
                plan.authorized_at,
            )?;
            plan.validate(now)?;
            return Ok(Some(plan));
        }
        let target = Tf::M1.bar_open(now)?;
        if start > target {
            return Err(LiveError::frame(
                "backfill clock precedes confirmed consumer",
            ));
        }
        if start == target {
            return Ok(None);
        }
        let per_minute = CORE_SYMBOLS.len() * 3;
        let available_events = self
            .policy
            .max_pending_events
            .saturating_sub(self.pending.len());
        let available_bytes = self.policy.max_pending_bytes.saturating_sub(self.bytes);
        let rows = (available_events / per_minute)
            .min(available_bytes / per_minute / MAX_MINUTE_INPUT_BYTES)
            .min(self.policy.retained_minutes)
            .min(usize::from(maximum_rows));
        if rows == 0 {
            return Err(LiveError::frame(
                "startup backfill has no bounded pending capacity",
            ));
        }
        let span = Dur::MINUTE.checked_mul(
            i64::try_from(rows).map_err(|_| LiveError::frame("startup row budget overflow"))?,
        )?;
        let end = start.checked_add(span)?.min(target);
        if proof.seed_tail_reconstruction && proof.through < self.seed_at && end < self.boundary {
            return Err(LiveError::frame(
                "seed tail reconstruction requires two minutes of bounded capacity and current clock",
            ));
        }
        ClosedMinutePlan::authorize(guard, start, end, maximum_rows, now).map(Some)
    }

    pub(in crate::live::recorder) fn refresh_catchup_late_fence(
        &mut self,
        at: Ts,
    ) -> Result<(), LiveError> {
        let current = Tf::M1.bar_open(at)?;
        if self.recovery_late_through.is_some_and(|old| old > current) {
            return Err(LiveError::frame("startup moving clock precedes late fence"));
        }
        self.recovery_late_through = Some(current);
        Ok(())
    }

    pub(super) fn can_admit_seed_tail(&self, close: Ts, receipt: Ts) -> bool {
        self.catchup.as_ref().is_some_and(|proof| {
            proof.seed_tail_reconstruction
                && !proof.finished
                && proof.admission.is_some()
                && self.last_decision.is_none()
                && close == self.seed_at
                && proof
                    .start
                    .checked_add(Dur::MINUTE)
                    .is_ok_and(|x| x == close)
                && receipt >= proof.armed_at
                && proof.window.is_some_and(|window| {
                    window.contains(proof.start)
                        && receipt >= window.authorized_at
                        && window.end <= receipt
                })
        })
    }

    pub(in crate::live::recorder) fn validate_catchup_window(
        &self,
        plan: ClosedMinutePlan,
        at: Ts,
    ) -> Result<PreparedCatchupWindow, LiveError> {
        let proof = self
            .catchup
            .as_ref()
            .ok_or_else(|| LiveError::frame("catchup not armed"))?;
        let next = proof.prepare_window(plan, at)?;
        self.marks.validate_catchup_window(plan, at)?;
        let current = Tf::M1.bar_open(at)?;
        Ok(PreparedCatchupWindow {
            consumer: next,
            plan,
            late_fence: self
                .recovery_late_through
                .map_or(current, |old| old.max(current)),
        })
    }

    pub(in crate::live::recorder) fn apply_catchup_window(
        &mut self,
        prepared: PreparedCatchupWindow,
        _at: Ts,
    ) {
        self.marks.apply_catchup_window(prepared.plan);
        self.recovery_late_through = Some(prepared.late_fence);
        self.catchup = Some(prepared.consumer);
    }

    pub(in crate::live::recorder) fn validate_catchup_acknowledgement(
        &self,
        command: crate::live::ingest::ClosedMinutePollCommand,
        receipt: crate::live::ingest::MinuteAdmissionReceipt,
    ) -> Result<PreparedCatchupAcknowledgement, LiveError> {
        self.check_failure()?;
        let proof = self
            .catchup
            .as_ref()
            .ok_or_else(|| LiveError::frame("startup admission is not armed"))?
            .acknowledge(command, receipt)?;
        self.marks
            .validate_catchup_acknowledgement(command, receipt)?;
        Ok(PreparedCatchupAcknowledgement {
            consumer: proof,
            receipt,
        })
    }
    pub(in crate::live::recorder) fn apply_catchup_acknowledgement(
        &mut self,
        prepared: PreparedCatchupAcknowledgement,
    ) {
        self.marks.apply_catchup_acknowledgement(prepared.receipt);
        self.catchup = Some(prepared.consumer);
    }

    pub(in crate::live::recorder) fn validate_catchup_finish(
        &self,
        at: Ts,
    ) -> Result<MinuteBackfillProof, LiveError> {
        let through = self.boundary.checked_sub(Dur::MINUTE)?;
        if through != Tf::M1.bar_open(at)? {
            return Err(LiveError::frame(
                "startup consumer is not at actual current cut",
            ));
        }
        self.marks.validate_catchup_finish(through, at)?;
        self.catchup
            .as_ref()
            .ok_or_else(|| LiveError::frame("catchup not armed"))?
            .finish(through, at)
    }

    pub(in crate::live::recorder) fn apply_catchup_finish(&mut self, proof: MinuteBackfillProof) {
        self.marks.apply_catchup_finish(proof.through);
        self.catchup = Some(proof);
    }

    pub(super) fn is_catchup_boundary_ready(&self, now: Ts) -> bool {
        let Some(proof) = &self.catchup else {
            return true;
        };
        if proof.finished {
            return proof.admission.is_some();
        }
        if proof.admission.is_none() {
            return false;
        }
        if proof.window.is_none_or(|plan| self.boundary > plan.end) {
            return false;
        }
        if CORE_SYMBOLS.into_iter().any(|symbol| {
            self.marks
                .backfill
                .get(&symbol)
                .is_none_or(|source| !source.page_bar_received || !source.page_mark_received)
        }) {
            return false;
        }
        let ready = |close| {
            CORE_SYMBOLS.into_iter().all(|symbol| {
                let available = |p: &Pending| {
                    p.close == close
                        && p.facts.symbol == Some(symbol)
                        && p.facts.available_at <= now
                };
                self.pending
                    .iter()
                    .any(|p| available(p) && matches!(p.body, EventPayload::Bar(_)))
                    && self.pending.iter().any(|p| {
                        available(p)
                            && matches!(p.body,EventPayload::Mark(mark)
                    if mark.official.is_some() || self.marks.backfill.get(&symbol)
                        .is_some_and(|source|close <= source.preserved_mark_through))
                    })
            })
        };
        ready(self.boundary)
            && (!proof.seed_tail_reconstruction
                || proof.through >= self.seed_at
                || ready(self.seed_at))
    }
}
