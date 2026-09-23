//! StorageBudget preflight of one archive job (ARCHITECTURE.md §3-6 ③ · §3-7 C20-12).
//!
//! Before the first byte of a job is written, the volume holding the archive root must have
//! `free ≥ max(preflight.min_free, ⌈write_multiplier × planned write bytes⌉)`; the planned write
//! is the sealed source bytes (the staged Parquet copy of Arrow IPC sources is not larger). The
//! values come from the storage policy `[preflight]` table.
use std::io;
use std::path::Path;

use super::error::RetentionError;
use super::policy::Preflight;

/// `write_multiplier` is stored in thousandths ([`super::units::DecimalMilli`]).
const MILLI_PER_UNIT: u128 = 1000;

/// Source of the free-space figure, injectable so the boundary is testable without a full disk.
pub trait FreeSpaceProbe {
    /// Bytes available to this (non-privileged) process on the volume holding `path`.
    fn read_available_bytes(&self, path: &Path) -> io::Result<u64>;
}

/// The operating system's figure (`fs4::available_space`: caller-available bytes of the volume).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct SystemFreeSpaceProbe;

impl FreeSpaceProbe for SystemFreeSpaceProbe {
    fn read_available_bytes(&self, path: &Path) -> io::Result<u64> {
        fs4::available_space(path)
    }
}

/// `max(min_free, ⌈write_multiplier × planned_write_bytes⌉)`; a product beyond u64 saturates to
/// `u64::MAX`, which no volume satisfies (refusal, never a wrap).
pub fn compute_required_free_bytes(
    preflight: &Preflight,
    planned_write_bytes: u64,
) -> Result<u64, RetentionError> {
    let multiplier_milli = u64::try_from(preflight.write_multiplier.0).map_err(|_| {
        RetentionError::InvalidRequest(format!(
            "preflight write_multiplier {} (thousandths) is negative",
            preflight.write_multiplier.0
        ))
    })?;
    let scaled =
        (u128::from(planned_write_bytes) * u128::from(multiplier_milli)).div_ceil(MILLI_PER_UNIT);
    Ok(preflight
        .min_free
        .0
        .max(u64::try_from(scaled).unwrap_or(u64::MAX)))
}

/// Refuses the job with [`RetentionError::InsufficientSpace`] when the volume of `path` has less
/// than the required free bytes.
pub(crate) fn validate_storage_budget(
    probe: &dyn FreeSpaceProbe,
    path: &Path,
    preflight: &Preflight,
    planned_write_bytes: u64,
) -> Result<(), RetentionError> {
    let required = compute_required_free_bytes(preflight, planned_write_bytes)?;
    let available = probe
        .read_available_bytes(path)
        .map_err(RetentionError::io(path))?;
    if available < required {
        return Err(RetentionError::InsufficientSpace {
            path: path.to_path_buf(),
            available,
            required,
        });
    }
    Ok(())
}
