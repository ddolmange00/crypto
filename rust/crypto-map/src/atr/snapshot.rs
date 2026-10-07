//! Exact recurrence memory, separate from rounded statistical wire output. The enclosing
//! checkpoint authenticates source history and policy; this DTO only checks native shape.
use crypto_domain::error::ContractError;
use serde::{Deserialize, Serialize};

use super::{AtrError, WilderState};

pub const WILDER_SNAPSHOT_SCHEMA: &str = "crypto.v3.WilderStateSnapshot.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WilderStateSnapshot {
    pub schema: String,
    pub period: u32,
    /// Original accumulation order, including zero true ranges.
    pub seed: Vec<RawFloatSnapshot>,
    pub atr: Option<RawFloatSnapshot>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(transparent)]
pub struct RawFloatSnapshot(#[serde(with = "crypto_domain::snapshot::float_bits")] pub u64);

fn require(holds: bool, rule: &'static str) -> Result<(), AtrError> {
    if holds {
        Ok(())
    } else {
        Err(ContractError::Invariant {
            object: "WilderStateSnapshot",
            rule,
        }
        .into())
    }
}

fn native_nonnegative(bits: u64) -> bool {
    let value = f64::from_bits(bits);
    value.is_finite() && !value.is_sign_negative()
}

impl WilderState {
    pub fn capture_snapshot(&self) -> WilderStateSnapshot {
        WilderStateSnapshot {
            schema: WILDER_SNAPSHOT_SCHEMA.into(),
            period: self.period,
            seed: self
                .seed
                .iter()
                .map(|value| RawFloatSnapshot(value.to_bits()))
                .collect(),
            atr: self.atr.map(|value| RawFloatSnapshot(value.to_bits())),
        }
    }

    pub fn restore_snapshot_checked(
        snapshot: WilderStateSnapshot,
        trusted_period: u32,
        max_entries: usize,
    ) -> Result<Self, AtrError> {
        require(snapshot.schema == WILDER_SNAPSHOT_SCHEMA, "schema mismatch")?;
        require(
            snapshot.period == trusted_period && trusted_period >= 2,
            "period mismatch or below two",
        )?;
        let period = usize::try_from(trusted_period).map_err(|_| ContractError::Invariant {
            object: "WilderStateSnapshot",
            rule: "period does not fit platform",
        })?;
        require(
            snapshot.seed.len() <= max_entries,
            "seed exceeds caller limit",
        )?;
        require(
            match snapshot.atr {
                None => snapshot.seed.len() < period,
                Some(_) => snapshot.seed.is_empty() || snapshot.seed.len() == period,
            },
            "seed length outside native recurrence shape",
        )?;
        require(
            snapshot
                .seed
                .iter()
                .all(|value| native_nonnegative(value.0))
                && snapshot.atr.is_none_or(|value| native_nonnegative(value.0)),
            "raw values must be finite nonnegative native values",
        )?;
        Ok(Self {
            period: trusted_period,
            seed: snapshot
                .seed
                .into_iter()
                .map(|value| f64::from_bits(value.0))
                .collect(),
            atr: snapshot.atr.map(|value| f64::from_bits(value.0)),
        })
    }
}
