//! Owned pending observations at a dequeue boundary. The enclosing artifact must authenticate
//! these bytes together with the matching kernel, recorder and physical Tape position.
use super::*;
use crypto_domain::envelope::EventEnvelope;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

const SCHEMA: &str = "crypto.v3.DecisionInputs.v6";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InputPolicySnapshot {
    pub barrier_timeout: Dur,
    pub max_pending_events: usize,
    pub max_pending_bytes: usize,
    pub retained_minutes: usize,
    pub official_mark_window: Dur,
    pub mark_close_grace: Dur,
}

impl From<DecisionInputPolicy> for InputPolicySnapshot {
    fn from(p: DecisionInputPolicy) -> Self {
        Self {
            barrier_timeout: p.barrier.barrier_timeout,
            max_pending_events: p.max_pending_events,
            max_pending_bytes: p.max_pending_bytes,
            retained_minutes: p.retained_minutes,
            official_mark_window: p.official_mark_window,
            mark_close_grace: p.mark_close_grace,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PendingInputSnapshot {
    pub envelope: EventEnvelope,
    pub body: EventPayload,
    pub close: Ts,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DecisionInputsSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub policy: InputPolicySnapshot,
    pub seed_at: Ts,
    pub boundary: Ts,
    pub last_decision: Option<Ts>,
    pub recovery_late_through: Option<Ts>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub catchup: Option<crate::live::ingest::MinuteBackfillProof>,
    pub pending: Vec<PendingInputSnapshot>,
    pub bars: Vec<(Symbol, Ts, Digest32)>,
    pub funding: Vec<(Symbol, FundingFact)>,
    pub positioning: Vec<(Symbol, PositioningFact)>,
    pub liquidation: Vec<(Symbol, LiquidationFact)>,
    pub trade_minutes: Vec<(Symbol, crate::kernel::event::TradeMinuteFact)>,
    pub marks: marks::LiveMarksSnapshot,
}

fn refuse(message: impl std::fmt::Display) -> LiveError {
    LiveError::frame(format!("decision input snapshot: {message}"))
}

impl DecisionInputs {
    /// An outer byte limit must constrain deserialization before checked restoration.
    /// Capturing failed inputs is forbidden: their pending ownership is no longer complete.
    pub fn capture_snapshot_checked(
        &self,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<DecisionInputsSnapshot, LiveError> {
        self.check_failure()?;
        let snapshot = DecisionInputsSnapshot {
            schema: if self.catchup.is_some() {
                "crypto.v3.DecisionInputs.v7"
            } else {
                SCHEMA
            }
            .into(),
            captured_at: at,
            policy: self.policy.into(),
            seed_at: self.seed_at,
            boundary: self.boundary,
            last_decision: self.last_decision,
            recovery_late_through: self.recovery_late_through,
            catchup: self.catchup.clone(),
            pending: self
                .pending
                .iter()
                .map(|p| {
                    Ok(PendingInputSnapshot {
                        envelope: build_envelope(p.facts, &p.body)?,
                        body: p.body.clone(),
                        close: p.close,
                    })
                })
                .collect::<Result<_, LiveError>>()?,
            bars: self
                .bars
                .iter()
                .map(|(&(symbol, open), identity)| (symbol, open, identity.digest))
                .collect(),
            funding: self
                .funding
                .iter()
                .map(|(&(symbol, _), &fact)| (symbol, fact))
                .collect(),
            marks: self.marks.capture_snapshot(),
            positioning: self
                .positioning
                .iter()
                .map(|(&(symbol, _), &fact)| (symbol, fact))
                .collect(),
            liquidation: self
                .liquidation
                .iter()
                .map(|(&(symbol, _, _), &fact)| (symbol, fact))
                .collect(),
            trade_minutes: self.capture_trade_sources(),
        };
        // Capture and restore share the same owner invariants, including nested resource sums.
        Self::restore_snapshot_checked(snapshot.clone(), at, self.seed_at, self.policy, limits)?;
        Ok(snapshot)
    }

    pub fn restore_snapshot_checked(
        snapshot: DecisionInputsSnapshot,
        at: Ts,
        seed_at: Ts,
        policy: DecisionInputPolicy,
        limits: SnapshotLimits,
    ) -> Result<Self, LiveError> {
        let mut inputs = Self::new(seed_at, policy)?;
        let activation_entries = snapshot.pending.iter().try_fold(0usize, |total, pending| {
            let count = match &pending.body {
                EventPayload::PackageActivation(request) => activation_resources(request)?.0,
                EventPayload::RetentionAudit(fact) => fact.record.src_paths.len(),
                _ => 0,
            };
            total
                .checked_add(count)
                .ok_or_else(|| refuse("activation nested entry count overflow"))
        })?;
        let own_entries = snapshot
            .pending
            .len()
            .checked_add(snapshot.bars.len())
            .and_then(|n| n.checked_add(snapshot.funding.len()))
            .and_then(|n| n.checked_add(snapshot.positioning.len()))
            .and_then(|n| n.checked_add(snapshot.liquidation.len()))
            .and_then(|n| n.checked_add(snapshot.trade_minutes.len()))
            .and_then(|n| n.checked_add(usize::from(snapshot.catchup.is_some())))
            .and_then(|n| n.checked_add(activation_entries))
            .ok_or_else(|| refuse("entry count overflow"))?;
        let own_text =
            snapshot
                .pending
                .iter()
                .try_fold(snapshot.schema.len(), |total, pending| {
                    let bytes = match &pending.body {
                        EventPayload::Operator(command) => command
                            .nonce
                            .len()
                            .checked_add(command.reason.len())
                            .and_then(|n| n.checked_add(command.requested_by.len())),
                        EventPayload::InboxAvailability(fact) => Some(fact.reason.len()),
                        EventPayload::RetentionAudit(fact) => Some(
                            fact.text_bytes().map_err(refuse)?
                        ),
                        EventPayload::PackageActivation(request) => {
                            Some(activation_resources(request)?.1)
                        }
                        _ => Some(0),
                    }
                    .ok_or_else(|| refuse("pending control text overflow"))?;
                    total
                        .checked_add(bytes)
                        .ok_or_else(|| refuse("snapshot text overflow"))
                })?;
        if !(snapshot.schema == SCHEMA && snapshot.catchup.is_none()
            || snapshot.schema == "crypto.v3.DecisionInputs.v7" && snapshot.catchup.is_some())
            || snapshot.captured_at != at
            || snapshot.seed_at != seed_at
            || at < seed_at
            || snapshot.policy != InputPolicySnapshot::from(policy)
            || own_entries > limits.max_entries
            || own_text > limits.max_string_bytes
            || snapshot.pending.len() > policy.max_pending_events
            || snapshot.funding.len() > policy.max_pending_events
            || snapshot.positioning.len() > policy.max_pending_events
            || snapshot.liquidation.len() > policy.max_pending_events
            || !Tf::M1.is_bar_open(snapshot.boundary)?
            || snapshot.boundary < inputs.boundary
            || snapshot.last_decision.is_some_and(|last| last > at)
        {
            return Err(refuse("identity, cursor or budget differs"));
        }
        if let Some(fence) = snapshot.recovery_late_through
            && (!Tf::M1.is_bar_open(fence)? || fence < seed_at || fence > Tf::M1.bar_open(at)?)
        {
            return Err(refuse("restart late fence differs from observation cutoff"));
        }
        match snapshot.last_decision {
            None if snapshot.boundary != inputs.boundary => {
                return Err(refuse("uncommitted cursor advanced"));
            }
            Some(last)
                if snapshot.boundary == inputs.boundary
                    || last < snapshot.boundary.checked_sub(Dur::MINUTE)? =>
            {
                return Err(refuse("committed cursor differs"));
            }
            _ => {}
        }
        inputs.boundary = snapshot.boundary;
        inputs.last_decision = snapshot.last_decision;
        inputs.recovery_late_through = snapshot.recovery_late_through;
        if let Some(proof) = &snapshot.catchup {
            proof.validate_sealed(at)?;
            let confirmed = snapshot.boundary.checked_sub(Dur::MINUTE)?;
            let initial_reconstruction = proof.seed_tail_reconstruction
                && proof.through == proof.start
                && snapshot.last_decision.is_none()
                && confirmed == seed_at;
            let origin_differs = if proof.seed_tail_reconstruction {
                proof.start != seed_at.checked_sub(Dur::MINUTE)?
            } else {
                proof.start < seed_at
            };
            if origin_differs
                || if proof.finished {
                    proof.through > confirmed
                } else {
                    proof.through != confirmed && !initial_reconstruction
                }
            {
                return Err(refuse(
                    "backfill proof differs from consumer confirmed tail",
                ));
            }
        }
        inputs.catchup = snapshot.catchup;
        let floor = inputs.retained_from()?;
        let expected_trim = snapshot.last_decision.map(|_| {
            snapshot
                .pending
                .iter()
                .filter_map(|p| match p.body {
                    EventPayload::Mark(m) => Some(m.open_time),
                    _ => None,
                })
                .min()
                .map_or(floor, |old| old.min(floor))
        });
        if snapshot.marks.trimmed_before != expected_trim {
            return Err(refuse("mark retention cursor differs"));
        }
        let nested_limits = SnapshotLimits {
            max_entries: limits.max_entries - own_entries,
            max_string_bytes: limits.max_string_bytes - own_text,
        };
        inputs.marks = LiveMarks::restore_snapshot_checked(
            snapshot.marks.clone(),
            at,
            policy
                .retained_minutes
                .checked_add(policy.max_pending_events)
                .ok_or_else(|| refuse("mark budget overflow"))?,
            policy.official_mark_window,
            nested_limits,
        )?;
        inputs.validate_catchup_snapshot(at)?;
        let pending_bars = snapshot
            .pending
            .iter()
            .filter_map(|p| match &p.body {
                EventPayload::Bar(b) => Some((b.series_id.symbol, b.open_time)),
                _ => None,
            })
            .collect();
        inputs.restore_bars(snapshot.bars, at, floor, &pending_bars)?;
        inputs.restore_funding(snapshot.funding, at, &snapshot.pending)?;
        inputs.restore_positioning(snapshot.positioning, at, &snapshot.pending)?;
        inputs.restore_liquidation(snapshot.liquidation, at, &snapshot.pending)?;
        inputs.restore_trade_sources(snapshot.trade_minutes, &snapshot.pending, at, floor)?;
        let known_marks: BTreeMap<_, _> = snapshot
            .marks
            .minutes
            .iter()
            .map(|m| ((m.symbol, m.fact.open_time), (m.fact, m.receipt)))
            .collect();
        let mut previous_sequence = None;
        let mut pending_identities = std::collections::BTreeSet::new();
        let mut command_sequences = std::collections::BTreeSet::new();
        let mut audit_lines = std::collections::BTreeSet::new();
        // Validate borrowed identities before consuming their owner; never clone request text
        // into a second restore index outside the authenticated snapshot string budget.
        {
            let mut activation_commands = std::collections::BTreeSet::new();
            let mut activation_nonces = std::collections::BTreeSet::new();
            for request in snapshot
                .pending
                .iter()
                .filter_map(|pending| match &pending.body {
                    EventPayload::PackageActivation(request) => Some(request),
                    _ => None,
                })
            {
                if !activation_commands.insert(request.command_id.as_str())
                    || !activation_nonces.insert(request.nonce.as_str())
                {
                    return Err(refuse("duplicate pending activation command/nonce"));
                }
            }
        }
        for pending in snapshot.pending {
            let (facts, sequence) = validate_pending(
                &pending,
                at,
                seed_at,
                floor,
                inputs.boundary,
                inputs.can_admit_seed_tail(pending.close, pending.envelope.available_at),
            )?;
            if previous_sequence.is_some_and(|previous| sequence <= previous) {
                return Err(refuse(
                    "pending dequeue sequences are not strictly increasing",
                ));
            }
            previous_sequence = Some(sequence);
            let local = matches!(
                pending.body,
                EventPayload::Operator(_)
                    | EventPayload::PackageActivation(_)
                    | EventPayload::RetentionAudit(_)
                    | EventPayload::InboxAvailability(_)
                    | EventPayload::Capability(_)
            );
            if !local && !pending_identities.insert((facts.symbol, pending.body.digest()?)) {
                return Err(refuse("duplicate pending observation"));
            }
            match &pending.body {
                EventPayload::Operator(command) => {
                    if !command_sequences.insert(command.seq) {
                        return Err(refuse("duplicate pending inbox command sequence"));
                    }
                }
                EventPayload::InboxAvailability(_) | EventPayload::Capability(_) => {}
                EventPayload::PackageActivation(_) => {}
                EventPayload::RetentionAudit(fact) => {
                    if !audit_lines.insert(fact.previous.line) {
                        return Err(refuse("duplicate pending retention audit line"));
                    }
                }
                EventPayload::Bar(bar) => {
                    let digest = pending.body.digest()?;
                    if inputs
                        .bars
                        .get(&(bar.series_id.symbol, bar.open_time))
                        .is_none_or(|identity| !identity.pending || identity.digest != digest)
                    {
                        return Err(refuse("pending bar identity differs"));
                    }
                }
                EventPayload::Mark(mark) => {
                    let symbol = facts.symbol.ok_or_else(|| refuse("mark symbol missing"))?;
                    let (latest, receipt) = known_marks
                        .get(&(symbol, mark.open_time))
                        .ok_or_else(|| refuse("pending mark identity missing"))?;
                    if facts.available_at > *receipt || !mark_subset(mark, latest) {
                        return Err(refuse("pending mark revision differs"));
                    }
                }
                EventPayload::Funding(fact) => {
                    let symbol = facts
                        .symbol
                        .ok_or_else(|| refuse("funding symbol missing"))?;
                    if inputs.funding.get(&(symbol, fact.funding_time)) != Some(fact) {
                        return Err(refuse("pending funding identity differs"));
                    }
                }
                EventPayload::Positioning(fact) => {
                    let symbol = facts
                        .symbol
                        .ok_or_else(|| refuse("positioning symbol missing"))?;
                    if inputs.positioning.get(&(symbol, fact.snapshot_at)) != Some(fact) {
                        return Err(refuse("pending positioning identity differs"));
                    }
                }
                EventPayload::Liquidation(fact) => {
                    let symbol = facts
                        .symbol
                        .ok_or_else(|| refuse("liquidation symbol missing"))?;
                    let (kind, time) = fact.key();
                    if inputs.liquidation.get(&(symbol, kind, time)) != Some(fact) {
                        return Err(refuse("pending liquidation identity differs"));
                    }
                }
                EventPayload::TradeMinute(fact) => {
                    inputs.validate_pending_trade(&pending, *fact, at)?;
                }
                _ => return Err(refuse("unsupported pending payload")),
            }
            inputs.append_pending(facts, pending.body, pending.close)?;
        }
        if inputs.last_decision.is_some() && inputs.funding.iter().any(|(key, fact)| {
            fact.received_at < floor && !inputs.pending.iter().any(|pending| {
                matches!(&pending.body, EventPayload::Funding(f) if pending.facts.symbol == Some(key.0) && f.funding_time == key.1)
            })
        }) {
            return Err(refuse("funding identity lies outside receipt retention"));
        }
        if inputs.last_decision.is_some() && inputs.positioning.iter().any(|(key, fact)| {
            fact.received_at < floor && !inputs.pending.iter().any(|pending| {
                matches!(&pending.body, EventPayload::Positioning(f) if pending.facts.symbol == Some(key.0) && f.snapshot_at == key.1)
            })
        }) { return Err(refuse("positioning identity lies outside receipt retention")); }
        if inputs.last_decision.is_some() && inputs.liquidation.iter().any(|(key,fact)| fact.received_at()<floor
            && !inputs.pending.iter().any(|p|matches!(p.body,EventPayload::Liquidation(f) if p.facts.symbol==Some(key.0) && f.key()==(key.1,key.2)))) {
            return Err(refuse("liquidation identity lies outside receipt retention"));
        }
        Ok(inputs)
    }

    fn restore_bars(
        &mut self,
        bars: Vec<(Symbol, Ts, Digest32)>,
        at: Ts,
        floor: Ts,
        pending: &std::collections::BTreeSet<(Symbol, Ts)>,
    ) -> Result<(), LiveError> {
        let mut previous = None;
        if bars.len() > self.bar_identity_limit()? {
            return Err(refuse("retained and pending bar identity budget exceeded"));
        }
        let mut per_symbol = BTreeMap::<Symbol, usize>::new();
        for (symbol, open, digest) in bars {
            let key = (symbol, open);
            let is_pending = pending.contains(&key);
            let count = per_symbol.entry(symbol).or_default();
            *count += usize::from(!is_pending);
            if previous.is_some_and(|old| key <= old)
                || !CORE_SYMBOLS.contains(&symbol)
                || *count > self.policy.retained_minutes
                || !Tf::M1.is_bar_open(open)?
                || (open < self.seed_at
                    && !self
                        .catchup
                        .as_ref()
                        .is_some_and(|proof| proof.seed_tail_reconstruction && open == proof.start))
                || (open < floor && !is_pending)
                || (!is_pending
                    && (self.last_decision.is_none()
                        || open.checked_add(Dur::MINUTE)? >= self.boundary))
                || open.checked_add(Dur::MINUTE)? > at
            {
                return Err(refuse("retained bar identity is invalid"));
            }
            previous = Some(key);
            self.bars.insert(
                key,
                BarIdentity {
                    digest,
                    pending: is_pending,
                },
            );
        }
        Ok(())
    }

    fn restore_funding(
        &mut self,
        rows: Vec<(Symbol, FundingFact)>,
        at: Ts,
        pending: &[PendingInputSnapshot],
    ) -> Result<(), LiveError> {
        let mut previous = None;
        for (symbol, fact) in rows {
            let key = (symbol, fact.funding_time);
            if previous.is_some_and(|old| key <= old)
                || !crypto_domain::symbol::CORE_SYMBOLS.contains(&symbol)
            {
                return Err(refuse(
                    "funding identities are duplicated, unordered or outside CORE5",
                ));
            }
            let envelope = build_envelope(
                EnvelopeFacts {
                    venue: Venue::BinanceUm,
                    symbol: Some(symbol),
                    source_event_time: Some(fact.funding_time),
                    available_at: fact.availability().map_err(refuse)?,
                    ingest_seq: Some(0),
                    provenance: Provenance::ADirect,
                },
                &EventPayload::Funding(fact),
            )?;
            if fact.received_at > at
                || (envelope.available_at > at
                    && !pending.iter().any(|p| {
                        p.envelope.symbol == Some(symbol) && p.body == EventPayload::Funding(fact)
                    }))
            {
                return Err(refuse(
                    "funding received after capture or future row lacks pending owner",
                ));
            }
            fact.validate(&envelope, at.max(envelope.available_at))
                .map_err(refuse)?;
            previous = Some(key);
            self.funding.insert(key, fact);
        }
        Ok(())
    }

    fn restore_positioning(
        &mut self,
        rows: Vec<(Symbol, PositioningFact)>,
        at: Ts,
        pending: &[PendingInputSnapshot],
    ) -> Result<(), LiveError> {
        let mut previous = None;
        for (symbol, fact) in rows {
            let key = (symbol, fact.snapshot_at);
            if previous.is_some_and(|old| key <= old) {
                return Err(refuse("positioning identities duplicated or unordered"));
            }
            let envelope = build_envelope(
                EnvelopeFacts {
                    venue: Venue::BinanceUm,
                    symbol: Some(symbol),
                    source_event_time: Some(fact.snapshot_at),
                    available_at: fact.availability().map_err(refuse)?,
                    ingest_seq: Some(0),
                    provenance: Provenance::ADirect,
                },
                &EventPayload::Positioning(fact),
            )?;
            if fact.received_at > at
                || (envelope.available_at > at
                    && !pending.iter().any(|p| {
                        p.envelope.symbol == Some(symbol)
                            && p.body == EventPayload::Positioning(fact)
                    }))
            {
                return Err(refuse(
                    "positioning received after capture or future row lacks pending owner",
                ));
            }
            fact.validate(&envelope, at.max(envelope.available_at))
                .map_err(refuse)?;
            previous = Some(key);
            self.positioning.insert(key, fact);
        }
        Ok(())
    }

    fn restore_liquidation(
        &mut self,
        rows: Vec<(Symbol, LiquidationFact)>,
        at: Ts,
        pending: &[PendingInputSnapshot],
    ) -> Result<(), LiveError> {
        let mut previous = None;
        for (symbol, fact) in rows {
            let (kind, time) = fact.key();
            let key = (symbol, kind, time);
            if previous.is_some_and(|old| key <= old) {
                return Err(refuse("liquidation identities duplicate or unordered"));
            }
            let facts = EnvelopeFacts {
                venue: fact.venue(),
                symbol: Some(symbol),
                source_event_time: Some(fact.source_time()),
                available_at: fact.availability().map_err(refuse)?,
                ingest_seq: Some(0),
                provenance: Provenance::ADirect,
            };
            if fact.received_at() > at
                || (facts.available_at > at
                    && (!matches!(fact, LiquidationFact::OpenInterest { .. })
                        || !pending.iter().any(|p| {
                            p.envelope.symbol == Some(symbol)
                                && p.body == EventPayload::Liquidation(fact)
                        })))
            {
                return Err(refuse(
                    "liquidation received after capture or future row lacks pending owner",
                ));
            }
            fact.validate(
                &build_envelope(facts, &EventPayload::Liquidation(fact))?,
                at.max(facts.available_at),
            )
            .map_err(refuse)?;
            self.liquidation.insert(key, fact);
            previous = Some(key);
        }
        Ok(())
    }
}

fn validate_pending(
    p: &PendingInputSnapshot,
    at: Ts,
    seed: Ts,
    _floor: Ts,
    boundary: Ts,
    seed_tail: bool,
) -> Result<(EnvelopeFacts, u64), LiveError> {
    let e = &p.envelope;
    let sequence = e
        .ingest_seq
        .ok_or_else(|| refuse("pending sequence missing"))?;
    let facts = EnvelopeFacts {
        venue: e.venue,
        symbol: e.symbol,
        source_event_time: e.source_event_time,
        available_at: e.available_at,
        ingest_seq: e.ingest_seq,
        provenance: e.provenance,
    };
    if (e.venue != Venue::BinanceUm
        && !matches!(
            p.body,
            EventPayload::Liquidation(LiquidationFact::Hyperliquid { .. })
        ))
        || (e.symbol.is_none()
            && !matches!(
                p.body,
                EventPayload::Operator(_)
                    | EventPayload::PackageActivation(_)
                    | EventPayload::RetentionAudit(_)
                    | EventPayload::InboxAvailability(_)
                    | EventPayload::Capability(_)
            ))
        || e.received_at > at
        || (e.available_at > at
            && !matches!(
                p.body,
                EventPayload::Funding(_)
                    | EventPayload::Positioning(_)
                    | EventPayload::Liquidation(LiquidationFact::OpenInterest { .. })
            ))
        || e.source_event_time
            .is_some_and(|source| source > e.available_at)
        || build_envelope(facts, &p.body)? != *e
    {
        return Err(refuse("pending envelope receipt/identity differs"));
    }
    let close = match &p.body {
        EventPayload::RetentionAudit(fact) if e.symbol.is_none()
            && fact.next_cursor(e.available_at).is_ok()
            && fact.source_time().ok() == e.source_event_time => { p.close }
        EventPayload::PackageActivation(request)
            if e.symbol.is_none()
                && request.schema == crypto_domain::strategy_activation::ACTIVATION_SCHEMA
                && !request.command_id.trim().is_empty()
                && !request.nonce.trim().is_empty()
                && request.requested_at.0 >= 0
                && request.requested_at <= e.available_at
                && e.source_event_time == Some(request.requested_at) =>
        {
            p.close
        }
        EventPayload::Operator(command)
            if e.symbol.is_none()
                && command.requested_at_us <= e.available_at
                && e.source_event_time == Some(command.requested_at_us) =>
        {
            p.close
        }
        EventPayload::InboxAvailability(fact)
            if e.symbol.is_none()
                && !fact.reason.is_empty()
                && fact.reason.len() <= 256
                && e.source_event_time == Some(e.received_at) =>
        {
            p.close
        }
        EventPayload::Capability(_)
            if e.symbol.is_none() && e.source_event_time == Some(e.received_at) =>
        {
            p.close
        }
        EventPayload::Bar(bar)
            if bar.tf == Tf::M1
                && bar.finalized
                && !bar.late
                && bar.bar_source_revision == 0
                && bar.series_id.venue == Venue::BinanceUm
                && bar.series_id.origin == SeriesOrigin::Native
                && Some(bar.series_id.symbol) == e.symbol =>
        {
            bar.close_time()?
        }
        EventPayload::Mark(mark)
            if Tf::M1.is_bar_open(mark.open_time)?
                && mark
                    .official
                    .is_none_or(|(_, receipt)| receipt <= e.available_at) =>
        {
            mark.open_time.checked_add(Dur::MINUTE)?
        }
        EventPayload::Funding(fact) => {
            fact.validate(e, at.max(e.available_at)).map_err(refuse)?;
            fact.economic_close().map_err(refuse)?
        }
        EventPayload::Positioning(fact) => {
            fact.validate(e, at.max(e.available_at)).map_err(refuse)?;
            fact.economic_close().map_err(refuse)?
        }
        EventPayload::Liquidation(fact) => {
            fact.validate(e, at.max(e.available_at)).map_err(refuse)?;
            fact.economic_close().map_err(refuse)?
        }
        EventPayload::TradeMinute(fact) => {
            fact.validate(e, at).map_err(refuse)?;
            fact.economic_close().map_err(refuse)?
        }
        _ => return Err(refuse("pending body is not a native closed observation")),
    };
    let context = matches!(
        p.body,
        EventPayload::Funding(_)
            | EventPayload::Positioning(_)
            | EventPayload::Liquidation(_)
            | EventPayload::TradeMinute(_)
    );
    let local = matches!(
        p.body,
        EventPayload::Operator(_)
            | EventPayload::PackageActivation(_)
                    | EventPayload::RetentionAudit(_)
            | EventPayload::InboxAvailability(_)
            | EventPayload::Capability(_)
    );
    if p.close != close
        || (!context && close <= seed && !seed_tail)
        || (!local && close > e.available_at)
        || (local
            && (!Tf::M1.is_bar_open(p.close)?
                || p.close > boundary
                || p.close <= seed
                || e.provenance != Provenance::ADirect))
    {
        return Err(refuse("pending close is future or outside retention"));
    }
    Ok((facts, sequence))
}

/// Only original heap-owned strings/collections: fixed Digest32/enums stay inline.
fn activation_resources(
    request: &crypto_domain::strategy_activation::PackageActivation,
) -> Result<(usize, usize), LiveError> {
    let mut entries = request.active.len();
    let mut text = request
        .schema
        .len()
        .checked_add(request.command_id.len())
        .and_then(|n| n.checked_add(request.nonce.len()))
        .ok_or_else(|| refuse("activation text overflow"))?;
    for package in &request.active {
        entries = entries
            .checked_add(package.symbols.len())
            .and_then(|n| n.checked_add(package.scenario_tfs.len()))
            .ok_or_else(|| refuse("activation nested entry count overflow"))?;
        text = text
            .checked_add(package.key.id.len())
            .and_then(|n| n.checked_add(package.key.version.len()))
            .ok_or_else(|| refuse("activation text overflow"))?;
    }
    Ok((entries, text))
}

fn mark_subset(
    mark: &crate::kernel::event::MarkFact,
    latest: &crate::kernel::event::MarkFact,
) -> bool {
    mark.last.is_none()
        && (mark.ws.is_some() || mark.sampled.is_some() || mark.official.is_some())
        && mark.ws.is_none_or(|x| latest.ws == Some(x))
        && mark.sampled.is_none_or(|x| latest.sampled == Some(x))
        && mark.official.is_none_or(|x| latest.official == Some(x))
}
