//! Native public inputs of the existing liquidation map. Publication and original sample receipt differ.
use super::*;
use crypto_domain::num::{Dur, Vol};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "SCREAMING_SNAKE_CASE", deny_unknown_fields)]
pub enum LiquidationFact {
    Minute {
        open_time: Ts,
        high: Px,
        low: Px,
        volume: Vol,
        quote_volume: Vol,
        taker_buy_quote: Vol,
        received_at: Ts,
    },
    OpenInterest {
        snapshot_at: Ts,
        open_interest: Vol,
        received_at: Ts,
    },
    Hyperliquid {
        open_time: Ts,
        sample_time: Ts,
        open_interest: Vol,
        max_leverage: u32,
        available_at: Ts,
    },
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LiquidationEvent {
    pub envelope: EventEnvelope,
    pub fact: LiquidationFact,
}
impl LiquidationFact {
    pub fn stream(self) -> &'static str {
        match self {
            Self::Minute { .. } => "R1",
            Self::OpenInterest { .. } => "R12",
            Self::Hyperliquid { .. } => "R13",
        }
    }
    pub fn venue(self) -> Venue {
        if matches!(self, Self::Hyperliquid { .. }) {
            Venue::Hyperliquid
        } else {
            Venue::BinanceUm
        }
    }
    pub fn source_time(self) -> Ts {
        match self {
            Self::Minute { open_time, .. } => open_time,
            Self::OpenInterest { snapshot_at, .. } => snapshot_at,
            Self::Hyperliquid { sample_time, .. } => sample_time,
        }
    }
    pub fn received_at(self) -> Ts {
        match self {
            Self::Minute { received_at, .. } | Self::OpenInterest { received_at, .. } => {
                received_at
            }
            Self::Hyperliquid { sample_time, .. } => sample_time,
        }
    }
    pub fn economic_close(self) -> Result<Ts, &'static str> {
        let open = match self {
            Self::Hyperliquid { open_time, .. } => open_time,
            other => other.source_time(),
        };
        open.0
            .checked_add(Dur::MINUTE.0)
            .map(Ts)
            .ok_or("liquidation input close overflows")
    }
    pub fn availability(self) -> Result<Ts, &'static str> {
        match self {
            Self::Hyperliquid { available_at, .. } => Ok(available_at),
            other => Ok(other.received_at().max(other.economic_close()?)),
        }
    }
    pub fn key(self) -> (u8, Ts) {
        (
            match self {
                Self::Minute { .. } => 0,
                Self::OpenInterest { .. } => 1,
                Self::Hyperliquid { .. } => 3,
            },
            self.source_time(),
        )
    }
    pub fn same_value(self, other: Self) -> bool {
        match (self, other) {
            (
                Self::Minute {
                    open_time: a,
                    high: b,
                    low: c,
                    volume: d,
                    quote_volume: e,
                    taker_buy_quote: f,
                    ..
                },
                Self::Minute {
                    open_time: g,
                    high: h,
                    low: i,
                    volume: j,
                    quote_volume: k,
                    taker_buy_quote: l,
                    ..
                },
            ) => (a, b, c, d, e, f) == (g, h, i, j, k, l),
            (
                Self::OpenInterest {
                    snapshot_at: a,
                    open_interest: b,
                    ..
                },
                Self::OpenInterest {
                    snapshot_at: c,
                    open_interest: d,
                    ..
                },
            ) => (a, b) == (c, d),
            (
                Self::Hyperliquid {
                    open_time: a,
                    sample_time: b,
                    open_interest: c,
                    max_leverage: d,
                    ..
                },
                Self::Hyperliquid {
                    open_time: e,
                    sample_time: f,
                    open_interest: g,
                    max_leverage: h,
                    ..
                },
            ) => (a, b, c, d) == (e, f, g, h),
            _ => false,
        }
    }
    pub fn validate(self, envelope: &EventEnvelope, at: Ts) -> Result<(), &'static str> {
        let close = self.economic_close()?;
        let values_valid = match self {
            Self::Minute {
                open_time,
                high,
                low,
                volume,
                quote_volume,
                taker_buy_quote,
                received_at,
            } => {
                open_time.0.rem_euclid(Dur::MINUTE.0) == 0
                    && low.0 > 0
                    && high >= low
                    && volume.0 >= 0
                    && high.0.checked_mul(2).is_some()
                    && volume.0.checked_mul(5).is_some()
                    && quote_volume.0 >= 0
                    && quote_volume.0.checked_mul(100_000_000).is_some()
                    && taker_buy_quote.0.checked_mul(1_000_000).is_some()
                    && taker_buy_quote.0 >= 0
                    && taker_buy_quote <= quote_volume
                    && received_at >= close
            }
            Self::OpenInterest {
                snapshot_at,
                open_interest,
                ..
            } => snapshot_at.0.rem_euclid(5 * Dur::MINUTE.0) == 0 && open_interest.0 > 0,
            Self::Hyperliquid {
                open_time,
                sample_time,
                open_interest,
                max_leverage,
                available_at,
            } => {
                open_time.0.rem_euclid(Dur::MINUTE.0) == 0
                    && sample_time >= open_time
                    && sample_time < close
                    && open_interest.0 >= 0
                    && max_leverage > 0
                    && available_at >= close
            }
        };
        if !values_valid
            || envelope.venue != self.venue()
            || envelope.stream.as_str() != self.stream()
            || !envelope
                .symbol
                .is_some_and(|s| crypto_domain::symbol::CORE_SYMBOLS.contains(&s))
            || envelope.source_event_time != Some(self.source_time())
            || envelope.received_at != self.received_at()
            || self.source_time() > self.received_at()
            || envelope.available_at != self.availability()?
            || envelope.received_at > envelope.available_at
            || envelope.available_at > at
            || envelope.venue_seq.is_some()
            || envelope.ingest_seq.is_none()
            || envelope.schema_version != 1
            || envelope.source_revision != 0
            || envelope.provenance != Provenance::ADirect
        {
            return Err("native liquidation source/value/receipt/availability differs");
        }
        let body = EventPayload::Liquidation(self);
        let digest = body.digest().map_err(|_| "liquidation payload invalid")?;
        let id = canonical_digest(
            EVENT_ID_TAG,
            &(
                self.stream(),
                envelope.symbol,
                envelope.available_at,
                envelope.ingest_seq,
                digest,
            ),
        )
        .map_err(|_| "liquidation identity invalid")?;
        if envelope.payload_hash != digest || envelope.event_id != EventId(id) {
            return Err("liquidation identity differs");
        }
        Ok(())
    }
}
