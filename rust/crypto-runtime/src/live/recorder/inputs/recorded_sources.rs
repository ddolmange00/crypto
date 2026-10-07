//! Retained source identities from authenticated applied cuts, distinct from raw recurrence.
use super::*;

pub(in crate::live::recorder) struct PreparedRecordedSources {
    bars: BTreeMap<(Symbol, Ts), Digest32>,
    consumed_bars: std::collections::BTreeSet<(Symbol, Ts)>,
    funding: BTreeMap<(Symbol, Ts), FundingFact>,
    positioning: BTreeMap<(Symbol, Ts), PositioningFact>,
    liquidation: BTreeMap<(Symbol, u8, Ts), LiquidationFact>,
    trade_minutes: BTreeMap<(Symbol, Ts), TradeMinuteFact>,
    marks: marks::PreparedRecordedMarks,
    keep: Ts,
    catchup: Option<crate::live::ingest::MinuteBackfillProof>,
}

impl DecisionInputs {
    /// The recovery coordinator authenticates the complete physical cut before calling this.
    /// Only touched identities and at most ten sample owners are staged; no history clone.
    pub(in crate::live::recorder) fn prepare_recorded_sources(
        &self,
        step: &TapeStep,
    ) -> Result<PreparedRecordedSources, LiveError> {
        self.check_failure()?;
        let mut catchup = self.catchup.clone();
        if let Some(proof) = &catchup {
            proof.validate_sealed(step.batch.decision_at)?;
        }
        if let Some(proof) = &mut catchup
            && !proof.finished
        {
            proof.validate_sealed(step.batch.decision_at)?;
            let plan = proof.window.ok_or_else(|| {
                LiveError::frame("recorded startup cut lacks pre-row range authorization")
            })?;
            let initial_tail = proof.seed_tail_reconstruction && proof.through < self.seed_at;
            let expected = proof.through.checked_add(if initial_tail {
                Dur::MINUTE.checked_mul(2)?
            } else {
                Dur::MINUTE
            })?;
            let already_confirmed = step.batch.boundary == proof.through
                && self.last_decision == Some(step.batch.decision_at);
            if (!already_confirmed && step.batch.boundary != expected)
                || step.batch.boundary > plan.end
            {
                return Err(LiveError::frame(
                    "recorded startup cut skips consumer confirmed cursor",
                ));
            }
            for symbol in CORE_SYMBOLS {
                let mut opens = vec![step.batch.boundary.checked_sub(Dur::MINUTE)?];
                if proof.seed_tail_reconstruction
                    && step.batch.boundary == self.seed_at.checked_add(Dur::MINUTE)?
                {
                    opens.insert(0, proof.start);
                }
                for open in opens {
                    let has_bar = step.batch.events.iter().any(|event| event.symbol == Some(symbol)
                    && matches!(step.payloads.get(&event.event_id),Some(EventPayload::Bar(bar))
                        if bar.open_time == open && bar.late));
                    let has_mark = step.batch.events.iter().any(|event| event.symbol == Some(symbol)
                    && matches!(step.payloads.get(&event.event_id),Some(EventPayload::Mark(mark))
                        if mark.open_time == open && (mark.official.is_some()
                            || self.marks.backfill.get(&symbol).is_some_and(|source|
                                open.checked_add(Dur::MINUTE).is_ok_and(|close|close <= source.preserved_mark_through)))));
                    if !has_bar || !has_mark {
                        return Err(LiveError::frame(
                            "recorded startup cut lacks complete CORE5 R1/R3",
                        ));
                    }
                }
            }
            proof.through = step.batch.boundary;
        }
        let keep = step.batch.boundary.checked_add(Dur::MINUTE)?.checked_sub(
            Dur::MINUTE.checked_mul(
                i64::try_from(self.policy.retained_minutes)
                    .map_err(|_| LiveError::frame("source reconciliation retention overflow"))?,
            )?,
        )?;
        let mut bars = BTreeMap::new();
        let mut consumed_bars = std::collections::BTreeSet::new();
        let mut funding = BTreeMap::new();
        let mut positioning = BTreeMap::new();
        let mut liquidation = BTreeMap::new();
        let mut trade_minutes = BTreeMap::new();
        let mut marked = Vec::new();
        for envelope in &step.batch.events {
            let body = step
                .payloads
                .get(&envelope.event_id)
                .ok_or_else(|| LiveError::frame("source reconciliation missing body"))?;
            match body {
                EventPayload::Bar(bar) => {
                    validate_source(envelope, bar.open_time, step)?;
                    if bar.series_id.venue != Venue::BinanceUm
                        || bar.series_id.origin != SeriesOrigin::Native
                        || Some(bar.series_id.symbol) != envelope.symbol
                        || bar.tf != Tf::M1
                        || !bar.finalized
                        || bar.bar_source_revision != 0
                        || envelope.source_event_time != Some(bar.open_time)
                    {
                        return Err(LiveError::frame("recorded recorder bar source differs"));
                    }
                    // LATE belongs to a decision boundary; the source REST identity is raw.
                    let mut raw = bar.clone().into_fields();
                    raw.late = false;
                    let digest = EventPayload::Bar(Bar::try_from(raw)?).digest()?;
                    let key = (bar.series_id.symbol, bar.open_time);
                    consumed_bars.insert(key);
                    if self.bars.get(&key).is_some_and(|old| old.digest != digest)
                        || bars.get(&key).is_some_and(|old| *old != digest)
                    {
                        return Err(LiveError::frame("recorded confirmed bar identity changed"));
                    }
                    if bar.open_time >= keep {
                        bars.insert(key, digest);
                    }
                }
                EventPayload::Mark(mark) => {
                    let symbol = validate_source(envelope, mark.open_time, step)?;
                    marked.push((symbol, *mark, envelope.available_at));
                }
                EventPayload::Funding(fact) => {
                    fact.validate(envelope, step.batch.decision_at)
                        .map_err(LiveError::frame)?;
                    let symbol = envelope
                        .symbol
                        .ok_or_else(|| LiveError::frame("recorded funding symbol missing"))?;
                    if !crypto_domain::symbol::CORE_SYMBOLS.contains(&symbol)
                        || fact.economic_close().map_err(LiveError::frame)? > step.batch.boundary
                    {
                        return Err(LiveError::frame(
                            "recorded funding source or economic close differs",
                        ));
                    }
                    let key = (symbol, fact.funding_time);
                    if let Some(old) = funding.get(&key).or_else(|| self.funding.get(&key)) {
                        super::funding::validate_repeat(old, fact)?;
                    } else {
                        funding.insert(key, *fact);
                    }
                }
                EventPayload::Positioning(fact) => {
                    fact.validate(envelope, step.batch.decision_at)
                        .map_err(LiveError::frame)?;
                    let symbol = envelope
                        .symbol
                        .ok_or_else(|| LiveError::frame("recorded positioning symbol missing"))?;
                    if fact.economic_close().map_err(LiveError::frame)? > step.batch.boundary {
                        return Err(LiveError::frame(
                            "recorded positioning economic close differs",
                        ));
                    }
                    let key = (symbol, fact.snapshot_at);
                    if let Some(old) = positioning.get(&key).or_else(|| self.positioning.get(&key))
                    {
                        super::positioning::validate_repeat(old, fact)?;
                    } else {
                        positioning.insert(key, *fact);
                    }
                }
                EventPayload::Liquidation(fact) => {
                    fact.validate(envelope, step.batch.decision_at)
                        .map_err(LiveError::frame)?;
                    if fact.economic_close().map_err(LiveError::frame)? > step.batch.boundary {
                        return Err(LiveError::frame("recorded map economic close differs"));
                    }
                    let symbol = envelope
                        .symbol
                        .ok_or_else(|| LiveError::frame("recorded map symbol missing"))?;
                    let (kind, time) = fact.key();
                    let key = (symbol, kind, time);
                    if let Some(old) = liquidation.get(&key).or_else(|| self.liquidation.get(&key))
                    {
                        super::liquidation::validate_repeat(old, fact)?;
                    } else {
                        liquidation.insert(key, *fact);
                    }
                }
                EventPayload::TradeMinute(fact) => {
                    fact.validate(envelope, step.batch.decision_at)
                        .map_err(LiveError::frame)?;
                    if fact.economic_close().map_err(LiveError::frame)? > step.batch.boundary {
                        return Err(LiveError::frame(
                            "recorded trade minute economic close differs",
                        ));
                    }
                    let symbol = envelope
                        .symbol
                        .ok_or_else(|| LiveError::frame("recorded trade minute symbol missing"))?;
                    let key = (symbol, fact.open_time);
                    if let Some(old) = trade_minutes
                        .get(&key)
                        .or_else(|| self.trade_minutes.get(&key))
                    {
                        super::trades::validate_repeat(old, fact)?;
                    } else {
                        trade_minutes.insert(key, *fact);
                    }
                }
                _ => {}
            }
        }
        for symbol in crypto_domain::symbol::CORE_SYMBOLS {
            let retained = self
                .bars
                .iter()
                .filter(|(key, identity)| {
                    key.0 == symbol
                        && key.1 >= keep
                        && (!identity.pending || bars.contains_key(key))
                })
                .count();
            let added = bars
                .keys()
                .filter(|key| key.0 == symbol && !self.bars.contains_key(key))
                .count();
            if retained
                .checked_add(added)
                .is_none_or(|n| n > self.policy.retained_minutes)
            {
                return Err(LiveError::frame("recorded bar identity capacity exceeded"));
            }
        }
        let retained_total = self
            .bars
            .iter()
            .filter(|(key, identity)| {
                key.1 >= keep || (identity.pending && !consumed_bars.contains(key))
            })
            .count();
        let added_total = bars
            .keys()
            .filter(|key| !self.bars.contains_key(key))
            .count();
        let bar_limit = self.bar_identity_limit()?;
        if retained_total
            .checked_add(added_total)
            .is_none_or(|count| count > bar_limit)
        {
            return Err(LiveError::frame(
                "recorded bar identity total budget exceeded",
            ));
        }
        let mark_keep = self
            .pending
            .iter()
            .filter_map(|p| match p.body {
                EventPayload::Mark(m) => Some(m.open_time),
                _ => None,
            })
            .min()
            .map_or(keep, |old| old.min(keep));
        let marks = if self.marks.backfill.is_empty() {
            self.marks
                .prepare_recorded(&marked, mark_keep, step.batch.decision_at)?
        } else {
            // The guarded recovery coordinator has authenticated all ten original full pages.
            let mut sources = self.marks.backfill.clone();
            for proof in sources.values_mut() {
                proof.page_bar_received = true;
                proof.page_mark_received = true;
            }
            self.marks.prepare_recorded_with_backfill(
                &marked,
                mark_keep,
                step.batch.decision_at,
                sources,
            )?
        };
        let retained_funding = self.funding.iter().filter(|(key, fact)| {
            fact.received_at >= keep || self.pending.iter().any(|pending| {
                matches!(&pending.body, EventPayload::Funding(f) if pending.facts.symbol == Some(key.0) && f.funding_time == key.1)
            })
        }).count();
        let added_funding = funding
            .values()
            .filter(|fact| fact.received_at >= keep)
            .count();
        if retained_funding
            .checked_add(added_funding)
            .is_none_or(|n| n > self.policy.max_pending_events)
        {
            return Err(LiveError::frame(
                "recorded funding identity capacity exceeded",
            ));
        }
        let retained_positioning = self.positioning.iter().filter(|(key, fact)| {
            fact.received_at >= keep || self.pending.iter().any(|pending| {
                matches!(&pending.body, EventPayload::Positioning(f) if pending.facts.symbol == Some(key.0) && f.snapshot_at == key.1)
            })
        }).count();
        let added_positioning = positioning
            .values()
            .filter(|fact| fact.received_at >= keep)
            .count();
        if retained_positioning
            .checked_add(added_positioning)
            .is_none_or(|n| n > self.policy.max_pending_events)
        {
            return Err(LiveError::frame(
                "recorded positioning identity capacity exceeded",
            ));
        }
        let retained_map=self.liquidation.iter().filter(|(key,fact)|fact.received_at()>=keep || self.pending.iter().any(|p|matches!(p.body,EventPayload::Liquidation(f) if p.facts.symbol==Some(key.0) && f.key()==(key.1,key.2)))).count();
        let added_map = liquidation
            .values()
            .filter(|f| f.received_at() >= keep)
            .count();
        if retained_map
            .checked_add(added_map)
            .is_none_or(|n| n > self.policy.max_pending_events)
        {
            return Err(LiveError::frame("recorded map identity capacity exceeded"));
        }
        let retained_trades = self.trade_minutes.iter().filter(|(key,fact)|fact.available_at >= keep || self.pending.iter().any(|p|matches!(p.body,EventPayload::TradeMinute(f) if p.facts.symbol == Some(key.0) && f.open_time == key.1))).count();
        let added_trades = trade_minutes
            .values()
            .filter(|f| f.available_at >= keep)
            .count();
        if retained_trades
            .checked_add(added_trades)
            .is_none_or(|n| n > self.policy.max_pending_events)
        {
            return Err(LiveError::frame("recorded trade minute capacity exceeded"));
        }
        Ok(PreparedRecordedSources {
            bars,
            consumed_bars,
            funding,
            positioning,
            liquidation,
            trade_minutes,
            marks,
            keep,
            catchup,
        })
    }

    pub(in crate::live::recorder) fn apply_recorded_sources(
        &mut self,
        prepared: PreparedRecordedSources,
    ) {
        for key in prepared.consumed_bars {
            if let Some(identity) = self.bars.get_mut(&key) {
                identity.pending = false;
            }
        }
        self.bars
            .extend(prepared.bars.into_iter().map(|(key, digest)| {
                (
                    key,
                    BarIdentity {
                        digest,
                        pending: false,
                    },
                )
            }));
        self.marks.apply_recorded(prepared.marks);
        self.catchup = prepared.catchup;
        self.funding.extend(prepared.funding);
        self.retain_funding(prepared.keep);
        self.positioning.extend(prepared.positioning);
        self.retain_positioning(prepared.keep);
        self.liquidation.extend(prepared.liquidation);
        self.retain_liquidation(prepared.keep);
        self.trade_minutes.extend(prepared.trade_minutes);
        self.retain_trade_minutes(prepared.keep);
        // The original CP pending vector is adopted only after the physical scan. A touched
        // native bar is already completed even while that old checkpoint copy is retained.
        self.retain_source_identities(prepared.keep);
    }
}

fn validate_source(
    envelope: &crypto_domain::envelope::EventEnvelope,
    open: Ts,
    step: &TapeStep,
) -> Result<Symbol, LiveError> {
    let symbol = envelope
        .symbol
        .ok_or_else(|| LiveError::frame("recorded source lacks symbol"))?;
    if envelope.venue != Venue::BinanceUm
        || envelope.provenance != Provenance::ADirect
        || envelope.received_at != envelope.available_at
        || envelope.available_at > step.batch.decision_at
        || open.checked_add(Dur::MINUTE)? > envelope.available_at
        || open.checked_add(Dur::MINUTE)? > step.batch.boundary
        || !Tf::M1.is_bar_open(open)?
        || envelope.ingest_seq.is_none()
    {
        return Err(LiveError::frame(
            "recorded source time/venue/sequence differs",
        ));
    }
    Ok(symbol)
}
