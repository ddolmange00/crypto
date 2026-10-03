//! Immutable first funding selection (PLAN I43 B1). No IO or execution authority.
//! Receipt availability and economic settlement time are distinct. Absent historical price is
//! explicit; later observations never rewrite this selection. The digest identifies the selected
//! facts, not a vendor event id which retained OHLC readers do not supply.
use serde::{Deserialize, Serialize};

use crate::error::{ContractError, ensure};
use crate::fingerprint::RunKey;
use crate::ids::{Digest32, canonical_digest};
use crate::num::{Dur, Px, Rate, Ts};
use crate::shadow::MarkSource;
use crate::symbol::Symbol;

pub const FUNDING_SOURCE_TAG: &str = "crypto.v3.FundingSource.v1";

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum FundingBasis {
    Observed,
    /// The configured missing-rate assumption, paid by either side.
    FallbackAssumed,
}

/// Full selected historical quote. LAST_1M has no invented official receipt timestamp.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingMark {
    pub minute_open: Ts,
    pub source: MarkSource,
    pub open: Px,
    pub high: Px,
    pub low: Px,
    pub px: Px,
    pub official_received_at: Option<Ts>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingSourceFields {
    pub source_id: Digest32,
    pub run_key: RunKey,
    pub symbol: Symbol,
    pub settlement_at: Ts,
    pub decided_at: Ts,
    pub rate: Rate,
    pub basis: FundingBasis,
    /// Observed row admission at the decision barrier; None for the configured assumption.
    pub rate_available_at: Option<Ts>,
    pub rate_interval: Dur,
    pub mark: Option<FundingMark>,
}

validated_contract!(
    #[derive(Debug, Clone, PartialEq, Eq)]
    FundingSource,
    FundingSourceFields,
    check_source
);

impl FundingSource {
    /// Computes the canonical identity over every field except source_id, then validates.
    pub fn seal(mut fields: FundingSourceFields) -> Result<Self, ContractError> {
        fields.source_id = compute_source_id(&fields)?;
        Self::try_from(fields)
    }
}

fn compute_source_id(fields: &FundingSourceFields) -> Result<Digest32, ContractError> {
    let mut value = serde_json::to_value(fields).map_err(|error| ContractError::Serialize {
        detail: error.to_string(),
    })?;
    if let serde_json::Value::Object(object) = &mut value {
        object.remove("source_id");
    }
    canonical_digest(FUNDING_SOURCE_TAG, &value)
}

fn check_source(fields: &FundingSourceFields) -> Result<(), ContractError> {
    ensure(
        fields.settlement_at <= fields.decided_at && fields.rate_interval.0 > 0,
        "FundingSource",
        "settlement is no later than decision and rate interval is positive",
    )?;
    let rate_admitted = match fields.basis {
        FundingBasis::Observed => fields
            .rate_available_at
            .is_some_and(|at| at <= fields.decided_at),
        FundingBasis::FallbackAssumed => fields.rate_available_at.is_none() && fields.rate.0 > 0,
    };
    ensure(
        rate_admitted,
        "FundingSource",
        "rate is admitted or a positive explicit assumption",
    )?;
    if let Some(mark) = fields.mark {
        check_mark(mark, fields.settlement_at, fields.decided_at)?;
    }
    ensure(
        fields.source_id == compute_source_id(fields)?,
        "FundingSource",
        "source identity matches immutable selected facts",
    )
}

fn check_mark(mark: FundingMark, settlement: Ts, decision: Ts) -> Result<(), ContractError> {
    ensure(
        mark.minute_open.checked_add(Dur::MINUTE)? <= settlement
            && mark.low.0 > 0
            && mark.low <= mark.open.min(mark.px)
            && mark.high >= mark.open.max(mark.px),
        "FundingSource",
        "selected quote is well formed and closes no later than settlement",
    )?;
    let admitted = match mark.source {
        MarkSource::MarkOfficial => mark.official_received_at.is_some_and(|at| at <= decision),
        MarkSource::Last1m => mark.official_received_at.is_none(),
        _ => false,
    };
    ensure(
        admitted,
        "FundingSource",
        "funding selects admitted official or confirmed last close",
    )
}
