//! Cold, read-only verification. Never called by a hot step; streams evidence without
//! retaining the terminal archive history. Physical seq and chain ordinal stay distinct.
use super::*;
use crypto_store::ledger::LedgerReader;

impl AccountingBoundary {
    /// Latest completed economic boundary visible to the caller. A later partial commit is
    /// deliberately outside through_seq; proof assembly must stop at that physical row.
    pub fn read_latest(
        reader: &LedgerReader,
        run_key: RunKey,
        known_at: Ts,
    ) -> Result<(u64, Self, ConfirmedAccountingBoundary), KernelError> {
        let mut latest = None;
        for row in reader.rows_after(0) {
            let row = row.map_err(boundary_error)?;
            if row.kind == K::AccountingBoundary && row.available_at <= known_at {
                latest = Some(row.seq);
            }
        }
        let seq = latest.ok_or_else(|| boundary_error("no confirmed accounting boundary"))?;
        let (body, confirmed) = Self::read_at(reader, seq, run_key)?;
        Ok((seq, body, confirmed))
    }

    /// Verifies the ledger and the entire effect group at this P1 fence. An earlier committed
    /// P0/P1 prefix is insufficient. Returns the physical row's verified chain coordinates.
    pub fn read_at(
        reader: &LedgerReader,
        through_seq: u64,
        run_key: RunKey,
    ) -> Result<(Self, ConfirmedAccountingBoundary), KernelError> {
        let tail = reader.verify().map_err(boundary_error)?;
        if reader.meta().genesis != run_key || through_seq > tail.last_seq {
            return Err(boundary_error("unconfirmed or foreign boundary"));
        }
        let row = reader
            .read_row(through_seq)
            .map_err(boundary_error)?
            .ok_or_else(|| boundary_error("missing boundary"))?;
        let payload = match row.external_payload() {
            Some(reference) => serde_json::from_slice(
                &reader
                    .read_external_payload(&reference)
                    .map_err(boundary_error)?,
            )
            .map_err(boundary_error)?,
            None => row.payload_value().map_err(boundary_error)?,
        };
        let boundary = Self::decode(&DurableTransition {
            kind: row.kind,
            available_at: row.available_at,
            payload,
        })?;
        if boundary.run_key != run_key {
            return Err(boundary_error("boundary run differs"));
        }
        // Hash the canonical wire form just like HashChain. A CAS-backed source is bound by
        // its digest reference; require the referenced bytes as well before recovery uses it.
        let mut effects = Vec::new();
        for prior in reader.rows_after(0) {
            let prior = prior.map_err(boundary_error)?;
            if prior.seq >= through_seq {
                break;
            }
            if prior.available_at != boundary.decision_at {
                continue;
            }
            if prior.kind == K::AccountingBoundary {
                return Err(boundary_error("duplicate boundary for one barrier"));
            }
            if !is_effect(prior.kind) {
                continue;
            }
            if let Some(reference) = prior.external_payload() {
                reader
                    .read_external_payload(&reference)
                    .map_err(boundary_error)?;
            }
            effects.push(
                DurableTransition {
                    kind: prior.kind,
                    available_at: prior.available_at,
                    payload: prior.payload_value().map_err(boundary_error)?,
                }
                .digest()?,
            );
            if effects.len() > boundary.effects_count {
                return Err(boundary_error("conflicting effect group length"));
            }
        }
        if effects.len() != boundary.effects_count
            || canonical_digest(EFFECTS_TAG, &effects)? != boundary.effects_digest
        {
            return Err(boundary_error("incomplete or conflicting effect group"));
        }
        let confirmed = ConfirmedAccountingBoundary {
            chain_seq: row.chain_seq,
            chain_head: row.chain_head,
            boundary_id: boundary.digest()?,
            decision_at: boundary.decision_at,
            decision_digest: boundary.decision_digest,
            registry_digest: boundary.registry_digest,
        };
        Ok((boundary, confirmed))
    }
}
