//! PyO3 bindings so research code can call the map/scenario/campaign kernels (ARCHITECTURE.md
//! §1-1 row 10 · §1-4 · §10). Five pure functions only: `canonical_hash` · `quantize_qty` ·
//! `quantize_from_f64_snap` · `map_snapshot` · `evaluate_trigger`, each delegating to the existing
//! kernel function of the same name in `crypto-domain`/`crypto-map`/`crypto-scenario` — no trading
//! decision or numeric rule is reimplemented in this crate. No live/ledger path: this crate does
//! not depend on `crypto-runtime` or `crypto-store` (§1-4), and carries no `serde`/`serde_json`
//! dependency (task brief) — structured, non-tabular input/output crosses as native PyO3
//! `dict`/`list` values (`#[derive(FromPyObject)]`), Arrow IPC bytes only where the data is
//! genuinely tabular (`map_snapshot`'s bars).
mod arrow_io;
mod bars;
mod canonical;
mod map_snapshot;
mod pyerr;
mod quantize;
mod trigger;
mod vocab;

use pyo3::prelude::*;

#[pymodule]
fn crypto_py(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(canonical::canonical_hash, m)?)?;
    m.add_function(wrap_pyfunction!(quantize::quantize_qty, m)?)?;
    m.add_function(wrap_pyfunction!(quantize::quantize_from_f64_snap, m)?)?;
    m.add_function(wrap_pyfunction!(map_snapshot::map_snapshot, m)?)?;
    m.add_function(wrap_pyfunction!(trigger::evaluate_trigger, m)?)?;
    Ok(())
}
