//! Native settled funding observations, preserving the actual receipt separately from availability.
use super::*;
use crypto_domain::num::{Dur, Rate};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingFact {
    pub funding_time: Ts,
    pub rate: Rate,
    pub interval: Dur,
    pub received_at: Ts,
}

#[cfg(test)]
mod tests {
    use super::*;

    fn native() -> Result<(FundingFact, EventEnvelope), Box<dyn std::error::Error>> {
        let fact = FundingFact {
            funding_time: Ts(Dur::MINUTE.0 + 1),
            rate: Rate(-125),
            interval: Dur(8 * Dur::HOUR.0),
            received_at: Ts(Dur::MINUTE.0 + 2),
        };
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: Some(Symbol::BTC),
                source_event_time: Some(fact.funding_time),
                available_at: Ts(2 * Dur::MINUTE.0),
                ingest_seq: Some(7),
                provenance: Provenance::ADirect,
            },
            &EventPayload::Funding(fact),
        )?;
        Ok((fact, envelope))
    }

    #[test]
    fn native_negative_rate_preserves_receipt_and_exact_json_identity()
    -> Result<(), Box<dyn std::error::Error>> {
        let (fact, envelope) = native()?;
        assert_eq!(envelope.received_at, fact.received_at);
        assert!(envelope.received_at < envelope.available_at);
        assert_eq!(EventPayload::Funding(fact).class(), EventClass::Deriv);
        let event = FundingEvent { envelope, fact };
        let restored: FundingEvent = serde_json::from_slice(&serde_json::to_vec(&event)?)?;
        assert_eq!(restored, event);
        assert!(
            restored
                .fact
                .validate(&restored.envelope, Ts(2 * Dur::MINUTE.0))
                .is_ok()
        );
        assert!(
            restored
                .fact
                .validate(&restored.envelope, Ts(2 * Dur::MINUTE.0 - 1))
                .is_err()
        );
        Ok(())
    }

    #[test]
    fn funding_refuses_changed_identity_time_interval_and_provenance()
    -> Result<(), Box<dyn std::error::Error>> {
        let (fact, envelope) = native()?;
        let at = Ts(2 * Dur::MINUTE.0);
        for kind in 0..7 {
            let mut changed = envelope.clone();
            match kind {
                0 => changed.available_at.0 += 1,
                1 => changed.received_at.0 += 1,
                2 => changed.source_event_time = None,
                3 => changed.venue_seq = Some(9),
                4 => changed.ingest_seq = None,
                5 => changed.provenance = Provenance::BReconstructed,
                _ => changed.payload_hash = Digest32([0; 32]),
            }
            assert!(fact.validate(&changed, at).is_err());
        }
        for interval in [Dur(0), Dur(Dur::HOUR.0 + 1), Dur(25 * Dur::HOUR.0)] {
            assert!(
                FundingFact { interval, ..fact }
                    .validate(&envelope, at)
                    .is_err()
            );
        }
        Ok(())
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingEvent {
    pub envelope: EventEnvelope,
    pub fact: FundingFact,
}

impl FundingFact {
    /// Native R4 row label is floor_minute(settlement - 1 microsecond).
    pub fn economic_close(&self) -> Result<Ts, &'static str> {
        let previous = self
            .funding_time
            .0
            .checked_sub(1)
            .ok_or("funding label overflows")?;
        let open = previous
            .div_euclid(Dur::MINUTE.0)
            .checked_mul(Dur::MINUTE.0)
            .ok_or("funding label overflows")?;
        open.checked_add(Dur::MINUTE.0)
            .map(Ts)
            .ok_or("funding close overflows")
    }

    pub fn availability(&self) -> Result<Ts, &'static str> {
        Ok(self.received_at.max(self.economic_close()?))
    }

    pub fn validate(&self, envelope: &EventEnvelope, decision_at: Ts) -> Result<(), &'static str> {
        if self.interval.0 < Dur::HOUR.0
            || self.interval.0 > 24 * Dur::HOUR.0
            || self.interval.0.rem_euclid(Dur::HOUR.0) != 0
        {
            return Err("funding interval must be whole hours in 1..24");
        }
        if envelope.venue != Venue::BinanceUm
            || !envelope
                .symbol
                .is_some_and(|s| crypto_domain::symbol::CORE_SYMBOLS.contains(&s))
            || envelope.stream.as_str() != "R4"
            || envelope.venue_seq.is_some()
            || envelope.ingest_seq.is_none()
            || envelope.schema_version != 1
            || envelope.source_revision != 0
            || envelope.provenance != Provenance::ADirect
            || envelope.source_event_time != Some(self.funding_time)
            || envelope.received_at != self.received_at
            || self.funding_time > self.received_at
            || envelope.available_at != self.availability()?
            || envelope.available_at > decision_at
        {
            return Err("funding source/receipt/availability identity is not point-in-time");
        }
        let digest = EventPayload::Funding(*self)
            .digest()
            .map_err(|_| "funding digest invalid")?;
        let id = canonical_digest(
            EVENT_ID_TAG,
            &(
                "R4",
                envelope.symbol,
                envelope.available_at,
                envelope.ingest_seq,
                digest,
            ),
        )
        .map_err(|_| "funding identity invalid")?;
        if envelope.payload_hash != digest || envelope.event_id != EventId(id) {
            return Err("funding payload/event identity differs");
        }
        Ok(())
    }
}
