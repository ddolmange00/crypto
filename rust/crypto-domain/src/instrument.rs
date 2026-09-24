//! Instrument specification and its history (ARCHITECTURE.md §2 `InstrumentSpec` /
//! `InstrumentHistory` · §5-2; STRATEGY §8 RISK-00 3 `mmr_table.v1`). No IO.
//!
//! Quantization happens at one boundary only (`CapitalGrant`/`OrderIntent`, §5-1); these methods
//! are the spec-bound form of the num.rs alignment functions.
use serde::{Deserialize, Serialize};

use crate::envelope::Provenance;
use crate::error::{ContractError, ensure};
use crate::num::{self, E8, Money, NumError, Px, Qty, Rate, Ts};
use crate::symbol::{Side, Symbol, Venue};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InstrumentSpecFields {
    pub venue: Venue,
    pub symbol: Symbol,
    /// First instant this spec is in force (the spec history key).
    pub effective_from: Ts,
    pub tick: Px,
    pub step: Qty,
    pub min_qty: Qty,
    pub min_notional: Money,
    pub mmr: Rate,
    pub mmr_cum: Money,
    pub mmr_table_version: String,
    pub provenance: Provenance,
}

fn check_instrument_spec(fields: &InstrumentSpecFields) -> Result<(), ContractError> {
    const OBJECT: &str = "InstrumentSpec";
    ensure(fields.tick.0 > 0, OBJECT, "tick > 0")?;
    ensure(fields.step.0 > 0, OBJECT, "step > 0")?;
    ensure(fields.min_qty.0 >= 0, OBJECT, "min_qty >= 0")?;
    ensure(fields.min_notional.0 >= 0, OBJECT, "min_notional >= 0")?;
    ensure(
        (0..E8).contains(&fields.mmr.0),
        OBJECT,
        "0 <= mmr < 1 (Arm A VenueBracket)",
    )?;
    ensure(fields.mmr_cum.0 >= 0, OBJECT, "mmr_cum >= 0")?;
    ensure(
        !fields.mmr_table_version.is_empty(),
        OBJECT,
        "mmr_table_version is set",
    )
}

validated_contract!(
    #[derive(Debug, Clone, PartialEq, Eq)]
    InstrumentSpec,
    InstrumentSpecFields,
    check_instrument_spec
);

/// Quantity refused at the venue minimums (§5-2 "최소 미달 = DENY"; never raised to meet them).
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum QtyDenied {
    #[error(transparent)]
    Num(#[from] NumError),
    #[error("quantity {qty:?} is below min_qty {min_qty:?}")]
    BelowMinQty { qty: Qty, min_qty: Qty },
    #[error("notional {notional:?} is below min_notional {min_notional:?}")]
    BelowMinNotional {
        notional: Money,
        min_notional: Money,
    },
}

impl InstrumentSpec {
    pub fn floor_to_tick(&self, px: Px) -> Result<Px, NumError> {
        num::floor_to_tick(px, self.tick)
    }

    pub fn ceil_to_tick(&self, px: Px) -> Result<Px, NumError> {
        num::ceil_to_tick(px, self.tick)
    }

    pub fn stop_outward(&self, px: Px, side: Side) -> Result<Px, NumError> {
        num::stop_outward(px, self.tick, side)
    }

    /// Floors `qty` to the step, then denies it below `min_qty` or below `min_notional` at
    /// `reference_px` (the approved worst fill price). No round-up path exists.
    pub fn floor_qty(&self, qty: Qty, reference_px: Px) -> Result<Qty, QtyDenied> {
        let floored = num::floor_to_step(qty, self.step)?;
        if floored < self.min_qty || floored.0 == 0 {
            return Err(QtyDenied::BelowMinQty {
                qty: floored,
                min_qty: self.min_qty,
            });
        }
        let notional = Money::notional(reference_px, floored);
        if notional < self.min_notional {
            return Err(QtyDenied::BelowMinNotional {
                notional,
                min_notional: self.min_notional,
            });
        }
        Ok(floored)
    }
}

/// Specs over time per `(venue, symbol)`, sorted by `(venue, symbol, effective_from)` without
/// duplicates.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InstrumentHistoryFields {
    pub specs: Vec<InstrumentSpec>,
}

fn check_instrument_history(fields: &InstrumentHistoryFields) -> Result<(), ContractError> {
    let strictly_sorted = fields.specs.windows(2).all(|pair| {
        (pair[0].venue, pair[0].symbol, pair[0].effective_from)
            < (pair[1].venue, pair[1].symbol, pair[1].effective_from)
    });
    ensure(
        strictly_sorted,
        "InstrumentHistory",
        "specs strictly sorted by (venue, symbol, effective_from)",
    )
}

validated_contract!(
    #[derive(Debug, Clone, PartialEq, Eq)]
    InstrumentHistory,
    InstrumentHistoryFields,
    check_instrument_history
);

/// No spec is in force for the request.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("no instrument spec for {venue:?} {symbol:?} at {at:?}")]
pub struct SpecMissing {
    pub venue: Venue,
    pub symbol: Symbol,
    pub at: Ts,
}

impl InstrumentHistory {
    /// The spec in force at `at`: the latest `effective_from <= at` of `(venue, symbol)`.
    pub fn spec_at(
        &self,
        venue: Venue,
        symbol: Symbol,
        at: Ts,
    ) -> Result<&InstrumentSpec, SpecMissing> {
        self.specs
            .iter()
            .rev()
            .find(|spec| spec.venue == venue && spec.symbol == symbol && spec.effective_from <= at)
            .ok_or(SpecMissing { venue, symbol, at })
    }
}
