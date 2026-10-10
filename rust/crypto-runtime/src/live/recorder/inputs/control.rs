//! Validated local control observations share original sequencer, pending owner and Tape cuts.
use super::*;

#[cfg(test)]
#[path = "control/tests/mod.rs"]
mod tests;

impl DecisionInputs {
    /// The economic owner can be newer than the analysis checkpoint. Remove only
    /// original pending audit facts that match authenticated native applied rows.
    pub(in crate::live::recorder) fn reconcile_confirmed_retention(
        &mut self,
        reader: &crypto_store::ledger::LedgerReader,
        cursor: crypto_store::retention::RetentionAuditCursor,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.check_failure()?;
        let mut expected = BTreeMap::new();
        for pending in &self.pending {
            if let EventPayload::RetentionAudit(fact) = &pending.body {
                let next = fact.next_cursor(at).map_err(LiveError::frame)?;
                if next.line <= cursor.line {
                    expected.insert(fact.previous.line, pending.body.digest()?);
                }
            }
        }
        if expected.is_empty() {
            return Ok(());
        }
        let mut matched = std::collections::BTreeSet::new();
        let mut anchored = false;
        for row in reader.rows_after(0) {
            let row = row.map_err(|error| LiveError::frame(error.to_string()))?;
            if row.kind != crypto_domain::transition::DurableTransitionKind::RetentionApplied
                || row.available_at > at
            {
                continue;
            }
            let fact: crypto_store::retention::RetentionAuditFact = match row.external_payload() {
                Some(reference) => serde_json::from_slice(
                    &reader
                        .read_external_payload(&reference)
                        .map_err(|error| LiveError::frame(error.to_string()))?,
                ),
                None => serde_json::from_str(&row.payload),
            }
            .map_err(|error| LiveError::frame(error.to_string()))?;
            let next = fact
                .next_cursor(row.available_at)
                .map_err(LiveError::frame)?;
            anchored |= next == cursor;
            if let Some(digest) = expected.get(&fact.previous.line) {
                let line = fact.previous.line;
                if next.line > cursor.line
                    || EventPayload::RetentionAudit(fact).digest()? != *digest
                {
                    return Err(LiveError::frame(
                        "pending audit differs from native applied row",
                    ));
                }
                matched.insert(line);
            }
        }
        if !anchored || matched.len() != expected.len() {
            return Err(LiveError::frame(
                "pending audit lacks native consumption proof",
            ));
        }
        self.pending.retain(|pending| {
            !matches!(&pending.body, EventPayload::RetentionAudit(fact)
                if matched.contains(&fact.previous.line))
        });
        self.bytes = self.pending.iter().map(|pending| pending.bytes).sum();
        Ok(())
    }

    pub(in crate::live::recorder) fn has_pending_retention_audit(
        &self,
        fact: &crypto_store::retention::RetentionAuditFact,
    ) -> Result<bool, LiveError> {
        self.check_failure()?;
        match self.pending.iter().find_map(|pending| match &pending.body {
            EventPayload::RetentionAudit(old) if old.previous.line == fact.previous.line => {
                Some(old)
            }
            _ => None,
        }) {
            Some(old) if old == fact => Ok(true),
            Some(_) => Err(LiveError::frame("pending retention audit identity changed")),
            None => Ok(false),
        }
    }

    /// Separate original package body; the kill payload allowlist and its cursor stay unchanged.
    pub(in crate::live::recorder) fn append_package_activation(
        &mut self,
        request: crypto_domain::strategy_activation::PackageActivation,
        receipt: Ts,
        sequence: u64,
    ) -> Result<bool, LiveError> {
        self.check_failure()?;
        if receipt < self.seed_at
            || self.last_decision.is_some_and(|last| receipt < last)
            || request.requested_at > receipt
        {
            return Err(LiveError::frame(
                "activation observation precedes native owner or request",
            ));
        }
        if let Some(old) = self.pending.iter().find_map(|pending| match &pending.body {
            EventPayload::PackageActivation(old)
                if old.command_id == request.command_id || old.nonce == request.nonce =>
            {
                Some(old)
            }
            _ => None,
        }) {
            return if old == &request {
                Ok(false)
            } else {
                Err(LiveError::frame(
                    "pending activation original identity changed",
                ))
            };
        }
        let requested_at = request.requested_at;
        self.append_pending(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: None,
                source_event_time: Some(requested_at),
                available_at: receipt,
                ingest_seq: Some(sequence),
                provenance: Provenance::ADirect,
            },
            EventPayload::PackageActivation(request),
            self.boundary,
        )?;
        Ok(true)
    }

    /// Borrowed pending identity, including authenticated cold restoration; no extra cursor/history.
    pub(in crate::live::recorder) fn has_pending_activation(
        &self,
        request: &crypto_domain::strategy_activation::PackageActivation,
    ) -> Result<bool, LiveError> {
        self.check_failure()?;
        for pending in &self.pending {
            if let EventPayload::PackageActivation(old) = &pending.body
                && (old.command_id == request.command_id || old.nonce == request.nonce)
            {
                return if old == request {
                    Ok(true)
                } else {
                    Err(LiveError::frame(
                        "pending activation original identity changed",
                    ))
                };
            }
        }
        Ok(false)
    }

    pub(in crate::live::recorder) fn append_control(
        &mut self,
        body: EventPayload,
        receipt: Ts,
        sequence: u64,
    ) -> Result<bool, LiveError> {
        self.check_failure()?;
        if receipt < self.seed_at || self.last_decision.is_some_and(|last| receipt < last) {
            return Err(LiveError::frame(
                "control observation precedes native owner",
            ));
        }
        let source = match &body {
            EventPayload::RetentionAudit(fact) => {
                fact.next_cursor(receipt).map_err(LiveError::frame)?;
                if self.has_pending_retention_audit(fact)? {
                    return Ok(false);
                }
                Some(fact.source_time().map_err(LiveError::frame)?)
            }
            EventPayload::Operator(command) => {
                if command.requested_at_us > receipt {
                    return Err(LiveError::frame("future operator command"));
                }
                if let Some(old) = self.pending.iter().find_map(|p| match &p.body {
                    EventPayload::Operator(old) if old.seq == command.seq => Some(old),
                    _ => None,
                }) {
                    return if old == command {
                        Ok(false)
                    } else {
                        Err(LiveError::frame("pending operator identity changed"))
                    };
                }
                Some(command.requested_at_us)
            }
            EventPayload::InboxAvailability(fact) => {
                if fact.reason.is_empty() || fact.reason.len() > 256 {
                    return Err(LiveError::frame("invalid inbox health"));
                }
                if self
                    .pending
                    .iter()
                    .rev()
                    .find_map(|p| match &p.body {
                        EventPayload::InboxAvailability(old) => Some(old),
                        _ => None,
                    })
                    .is_some_and(|old| old == fact)
                {
                    return Ok(false);
                }
                Some(receipt)
            }
            EventPayload::Capability(fact) => {
                if self
                    .pending
                    .iter()
                    .rev()
                    .find_map(|p| match &p.body {
                        EventPayload::Capability(old) if old.capability == fact.capability => {
                            Some(old)
                        }
                        _ => None,
                    })
                    .is_some_and(|old| old == fact)
                {
                    return Ok(false);
                }
                Some(receipt)
            }
            _ => {
                return Err(LiveError::frame(
                    "non-control payload in local inbox ingress",
                ));
            }
        };
        self.append_pending(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: None,
                source_event_time: source,
                available_at: receipt,
                ingest_seq: Some(sequence),
                provenance: Provenance::ADirect,
            },
            body,
            self.boundary,
        )?;
        Ok(true)
    }
}
