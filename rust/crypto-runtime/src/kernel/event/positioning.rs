//! A joined R12 snapshot from the existing recorder assembler, with actual partner receipt.
use super::*;
use crypto_domain::num::{Dur, Rate};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PositioningFact {
    pub snapshot_at: Ts,
    pub crowd: Rate,
    pub top: Rate,
    pub received_at: Ts,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PositioningEvent {
    pub envelope: EventEnvelope,
    pub fact: PositioningFact,
}

impl PositioningFact {
    pub fn economic_close(self) -> Result<Ts, &'static str> {
        self.snapshot_at
            .0
            .checked_add(Dur::MINUTE.0)
            .map(Ts)
            .ok_or("positioning close overflows")
    }

    pub fn availability(self) -> Result<Ts, &'static str> {
        Ok(self.received_at.max(self.economic_close()?))
    }

    pub fn validate(self, envelope: &EventEnvelope, at: Ts) -> Result<(), &'static str> {
        if self.snapshot_at.0.rem_euclid(5 * Dur::MINUTE.0) != 0
            || self.crowd.0 <= 0
            || self.top.0 <= 0
            || self.snapshot_at > self.received_at
            || envelope.venue != Venue::BinanceUm
            || !envelope
                .symbol
                .is_some_and(|s| crypto_domain::symbol::CORE_SYMBOLS.contains(&s))
            || envelope.stream.as_str() != "R12"
            || envelope.source_event_time != Some(self.snapshot_at)
            || envelope.received_at != self.received_at
            || envelope.available_at != self.availability()?
            || envelope.available_at > at
            || envelope.venue_seq.is_some()
            || envelope.ingest_seq.is_none()
            || envelope.schema_version != 1
            || envelope.source_revision != 0
            || envelope.provenance != Provenance::ADirect
        {
            return Err("joined positioning source/receipt/availability is not point-in-time");
        }
        let payload = EventPayload::Positioning(self);
        let digest = payload.digest().map_err(|_| "positioning digest invalid")?;
        let event = canonical_digest(
            EVENT_ID_TAG,
            &(
                "R12",
                envelope.symbol,
                envelope.available_at,
                envelope.ingest_seq,
                digest,
            ),
        )
        .map_err(|_| "positioning identity invalid")?;
        if envelope.payload_hash != digest || envelope.event_id != EventId(event) {
            return Err("positioning payload/event identity differs");
        }
        Ok(())
    }
}
