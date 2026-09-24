//! Deterministic bar series hash (ARCHITECTURE.md §5-6; T38′ 봉 해시). No IO.
//!
//! `SHA-256(BAR_SERIES_HASH_TAG ‖ 0x00 ‖ canonical({"bars": [...], "series_id": …, "tf": …}))`
//! where each element is the canonical JSON of a [`DerivedInterval`]: `bar` (the domain bar, or
//! `null` for a GAPPED interval without any source minute), `coverage`, `late`, `open_time`,
//! `revises`, `series_id`, `status`, `tf`. The document is streamed element by element; the bytes
//! equal the canonical encoding of the whole document because its keys `bars` < `series_id` <
//! `tf` are already in order.
use crypto_domain::bar::SeriesId;
use crypto_domain::canonical::{TaggedHasher, encode_canonical};
use crypto_domain::error::ContractError;
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use crypto_domain::time::Tf;
use serde::Serialize;

use super::{BarError, DerivedInterval};

/// Hash tag in the §5-6 form `crypto.v3.<Object>.v<N>`; bump it with any change of the hashed
/// document.
pub const BAR_SERIES_HASH_TAG: &str = "crypto.v3.BarSeries.v1";

/// Hash of the `(series_id, tf)` series `records`, which must belong to it and ascend strictly
/// by open time.
pub fn compute_series_hash<'a>(
    series_id: SeriesId,
    tf: Tf,
    records: impl IntoIterator<Item = &'a DerivedInterval>,
) -> Result<Digest32, BarError> {
    let mut hasher = TaggedHasher::new(BAR_SERIES_HASH_TAG);
    hasher.update(b"{\"bars\":[");
    let mut previous: Option<Ts> = None;
    for record in records {
        if record.series_id() != series_id {
            return Err(BarError::SeriesMismatch {
                expected: series_id,
                found: record.series_id(),
            });
        }
        if record.tf() != tf {
            return Err(BarError::TfMismatch {
                expected: tf,
                found: record.tf(),
            });
        }
        if let Some(earlier) = previous {
            if record.open_time() <= earlier {
                return Err(BarError::SeriesNotIncreasing {
                    open_time: record.open_time(),
                });
            }
            hasher.update(b",");
        }
        previous = Some(record.open_time());
        hasher.update(&build_canonical(record)?);
    }
    hasher.update(b"],\"series_id\":");
    hasher.update(&build_canonical(&series_id)?);
    hasher.update(b",\"tf\":");
    hasher.update(&build_canonical(&tf)?);
    hasher.update(b"}");
    Ok(Digest32(hasher.finalize()))
}

fn build_canonical<T: Serialize>(value: &T) -> Result<Vec<u8>, BarError> {
    let json = serde_json::to_value(value).map_err(|error| ContractError::Serialize {
        detail: error.to_string(),
    })?;
    encode_canonical(&json).map_err(|error| BarError::Contract(ContractError::from(error)))
}
