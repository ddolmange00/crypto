//! The existing recorder's accepted sealed R9 rollup, with original publication identity.
use super::*;
use crypto_domain::num::{Dur, Vol};
use crypto_scenario::micro::{AggIdRange, TapeMinute, TradeMinuteStats, TradeRollup1m};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TradeMinuteIds {
    #[serde(with = "crypto_domain::snapshot::float_bits")]
    pub first: u64,
    #[serde(with = "crypto_domain::snapshot::float_bits")]
    pub last: u64,
}
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TradeMinuteStatsFact {
    pub taker_buy: Vol,
    pub taker_sell: Vol,
    pub agg_ids: Option<TradeMinuteIds>,
}
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TradeMinuteFact {
    pub open_time: Ts,
    /// Actual publication by the original assembler, never an archive barrier mapping.
    pub available_at: Ts,
    /// None is GAPPED; Some(0,0,None) is a proven complete zero minute.
    pub stats: Option<TradeMinuteStatsFact>,
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TradeMinuteEvent {
    pub envelope: EventEnvelope,
    pub fact: TradeMinuteFact,
}
impl TradeMinuteFact {
    pub fn economic_close(self) -> Result<Ts, &'static str> {
        self.open_time
            .0
            .checked_add(Dur::MINUTE.0)
            .map(Ts)
            .ok_or("trade minute close overflows")
    }
    pub fn same_value(self, other: Self) -> bool {
        (self.open_time, self.stats) == (other.open_time, other.stats)
    }
    pub fn rollup(self) -> TradeRollup1m {
        TradeRollup1m {
            open_time: self.open_time,
            available_at: self.available_at,
            tape: self.stats.map_or(TapeMinute::Gapped, |s| {
                TapeMinute::Complete(TradeMinuteStats {
                    taker_buy: s.taker_buy,
                    taker_sell: s.taker_sell,
                    agg_ids: s.agg_ids.map(|ids| AggIdRange {
                        first: ids.first,
                        last: ids.last,
                    }),
                })
            }),
        }
    }
    pub fn validate(self, envelope: &EventEnvelope, at: Ts) -> Result<(), &'static str> {
        if self.stats.is_some_and(|s| {
            s.taker_buy.0 < 0
                || s.taker_sell.0 < 0
                || s.taker_buy.0.checked_add(s.taker_sell.0).is_none()
                || s.agg_ids.is_some_and(|ids| ids.first > ids.last)
                || s.agg_ids.is_some() != (s.taker_buy.0 != 0 || s.taker_sell.0 != 0)
        }) || !crypto_domain::time::Tf::M1
            .is_bar_open(self.open_time)
            .unwrap_or(false)
            || self.economic_close()? > self.available_at
            || envelope.venue != Venue::BinanceUm
            || !envelope
                .symbol
                .is_some_and(|s| crypto_domain::symbol::CORE_SYMBOLS.contains(&s))
            || envelope.stream.as_str() != "R9"
            || envelope.source_event_time != Some(self.open_time)
            || envelope.received_at != self.available_at
            || envelope.available_at != self.available_at
            || self.available_at > at
            || envelope.venue_seq.is_some()
            || envelope.ingest_seq.is_none()
            || envelope.schema_version != 1
            || envelope.source_revision != 0
            || envelope.provenance != Provenance::ADirect
        {
            return Err("sealed trade minute source/publication is not point-in-time");
        }
        let payload = EventPayload::TradeMinute(self);
        let digest = payload
            .digest()
            .map_err(|_| "trade minute digest invalid")?;
        let event = canonical_digest(
            EVENT_ID_TAG,
            &(
                "R9",
                envelope.symbol,
                self.available_at,
                envelope.ingest_seq,
                digest,
            ),
        )
        .map_err(|_| "trade minute identity invalid")?;
        if envelope.payload_hash != digest || envelope.event_id != EventId(event) {
            return Err("trade minute payload/event identity differs");
        }
        Ok(())
    }
}
