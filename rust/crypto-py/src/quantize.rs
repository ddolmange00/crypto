//! `quantize_qty` and `quantize_from_f64_snap` bindings (ARCHITECTURE.md §1-1 row 10 · §5-2).
//! Both delegate to the existing `crypto-domain` quantizers; no rounding/step logic is
//! reimplemented here.
use pyo3::prelude::*;

use crypto_domain::instrument::{InstrumentSpec, InstrumentSpecFields};
use crypto_domain::num::convert::quantize_from_f64_snap as domain_quantize_from_f64_snap;
use crypto_domain::num::{Money, Px, Qty, Rate, Ts};

use crate::pyerr::to_value_error;
use crate::vocab::{parse_provenance, parse_symbol, parse_venue};

/// `InstrumentSpec::floor_qty` (venue step/minimum quantization, §5-2 "최소 미달 = DENY"; never
/// rounds up). `min_notional_e16` and `mmr_cum_e16` are `Money` (1e-16 quote, §5-1 table), passed
/// as Python `int` (pyo3 supports arbitrary-precision `i128` natively).
#[pyfunction]
#[pyo3(signature = (
    venue, symbol, effective_from_us, tick_e8, step_e8, min_qty_e8, min_notional_e16,
    mmr_e8, mmr_cum_e16, mmr_table_version, provenance, qty_e8, reference_px_e8,
))]
#[allow(clippy::too_many_arguments)]
pub fn quantize_qty(
    venue: &str,
    symbol: &str,
    effective_from_us: i64,
    tick_e8: i64,
    step_e8: i64,
    min_qty_e8: i64,
    min_notional_e16: i128,
    mmr_e8: i64,
    mmr_cum_e16: i128,
    mmr_table_version: &str,
    provenance: &str,
    qty_e8: i64,
    reference_px_e8: i64,
) -> PyResult<i64> {
    let fields = InstrumentSpecFields {
        venue: parse_venue(venue)?,
        symbol: parse_symbol(symbol)?,
        effective_from: Ts(effective_from_us),
        tick: Px(tick_e8),
        step: Qty(step_e8),
        min_qty: Qty(min_qty_e8),
        min_notional: Money(min_notional_e16),
        mmr: Rate(mmr_e8),
        mmr_cum: Money(mmr_cum_e16),
        mmr_table_version: mmr_table_version.to_string(),
        provenance: parse_provenance(provenance)?,
    };
    let spec = InstrumentSpec::try_from(fields).map_err(to_value_error)?;
    spec.floor_qty(Qty(qty_e8), Px(reference_px_e8))
        .map(|qty| qty.0)
        .map_err(to_value_error)
}

/// Float-born quantity → step multiple, Arm A `VenueBracket.quantize_quantity` semantics
/// (`crypto_domain::num::convert::quantize_from_f64_snap`, golden-pinned by
/// `tests/v3/golden/primitive/venue_qty_filter`).
#[pyfunction]
pub fn quantize_from_f64_snap(qty: f64, step_e8: i64) -> PyResult<i64> {
    domain_quantize_from_f64_snap(qty, Qty(step_e8))
        .map(|qty| qty.0)
        .map_err(to_value_error)
}
