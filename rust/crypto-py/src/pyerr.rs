//! Boundary error conversion: every kernel error becomes a Python `ValueError` carrying the
//! kernel's own `Display` text (ARCHITECTURE.md §1-1 row 10; task brief "errors become Python
//! exceptions with the kernel error text"). No error is swallowed or reworded.
use pyo3::PyErr;
use pyo3::exceptions::PyValueError;

/// Wraps any kernel error's `Display` text as a Python `ValueError`.
pub fn to_value_error<E: std::fmt::Display>(error: E) -> PyErr {
    PyValueError::new_err(error.to_string())
}
