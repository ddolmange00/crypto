//! Scalar no-retreat primitives (STRATEGY §6 MGMT-05 "no-retreat는 모든 stop source의 공통
//! 불변식 … 현행 `position/stops.py:27-83` 의미 승계"; ARCHITECTURE §5-2 no-retreat = aligned
//! integer compare + revision CAS; golden `stop_no_retreat`, verdict PORT-SEMANTICS). Pure.
//!
//! Semantics ported from Arm A (`position/stops.py::enforce_no_retreat` · `apply_stop_update`,
//! `position/service.py::more_protective_stop`): long = max, short = min; a stale version is refused
//! before the improvement check; a non-improving proposal is a no-op; a non-positive price is refused
//! before the version check. The version is `u64`, so the legacy "negative version" refusal cannot
//! be expressed (it is refused at the type boundary).
use crypto_domain::num::Px;
use crypto_domain::shadow::{NoRetreatError, StopLine};
use crypto_domain::symbol::Side;

use super::RatchetError;

/// Result of [`apply_stop_update`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StopUpdate {
    /// The line tightened; its version is bumped.
    Accepted(StopLine),
    /// Equal or looser proposal: nothing changes.
    NoImprovement,
    /// `expected_version` is not the line's version: refused, whatever the price.
    Stale { expected: u64, current: u64 },
}

fn is_tighter(side: Side, candidate: Px, current: Px) -> bool {
    match side {
        Side::Long => candidate > current,
        Side::Short => candidate < current,
    }
}

/// The more protective of two optional stops (long higher, short lower).
pub fn more_protective_stop(side: Side, a: Option<Px>, b: Option<Px>) -> Option<Px> {
    match (a, b) {
        (Some(a), Some(b)) if is_tighter(side, b, a) => Some(b),
        (Some(a), _) => Some(a),
        (None, b) => b,
    }
}

/// `current` or `proposed`, whichever does not retreat (both must be positive).
pub fn enforce_no_retreat(side: Side, current: Px, proposed: Px) -> Result<Px, RatchetError> {
    if current.0 <= 0 || proposed.0 <= 0 {
        return Err(RatchetError::NonPositivePrice);
    }
    Ok(if is_tighter(side, proposed, current) {
        proposed
    } else {
        current
    })
}

/// CAS stop update on one line: price check, then version, then improvement (module doc).
pub fn apply_stop_update(
    line: StopLine,
    side: Side,
    proposed: Px,
    expected_version: u64,
) -> Result<StopUpdate, RatchetError> {
    if line.px.0 <= 0 || proposed.0 <= 0 {
        return Err(RatchetError::NonPositivePrice);
    }
    match line.ratchet(side, proposed, expected_version) {
        Ok(next) if next == line => Ok(StopUpdate::NoImprovement),
        Ok(next) => Ok(StopUpdate::Accepted(next)),
        Err(NoRetreatError::Retreat { .. }) => Ok(StopUpdate::NoImprovement),
        Err(NoRetreatError::StaleVersion { expected, current }) => {
            Ok(StopUpdate::Stale { expected, current })
        }
        Err(NoRetreatError::VersionOverflow) => Err(RatchetError::VersionOverflow),
    }
}
