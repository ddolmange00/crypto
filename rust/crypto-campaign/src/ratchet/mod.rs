//! Protection two lines `S_close` · `E_rt`, structural ratchet and no-retreat CAS (PLAN I30 C70-03;
//! STRATEGY §6 MGMT-05 · MGMT-02 (ACCEPT · REJECT 규칙 C · BREAK_FAIL · 한 봉 다중 관통 rows) ·
//! MGMT-06 PROMOTE; §5 SC-CORE 「논지선 I와 비상선 E」; §9 EXEC-00 4; ARCHITECTURE §5 "E_rt 갱신
//! 적용"; T12 T31 T32 T103 T130; golden `stop_no_retreat` · `net_breakeven_line`). Pure, no IO.
//!
//! API for the decision list (`manage`, R6 · R11 · R13 · R14):
//! - [`ratchet_close_stop`]: structural sources ([`RatchetSource`]) → the most protective `S_close`
//!   candidate → no-retreat + CAS on the `S_close` version → [`RatchetOutcome`]. A tightened
//!   `S_close` also yields the `E_rt` candidate `max(E_rt, S_close − m·A_pin)` as a
//!   [`PendingRealtimeStop`] that takes effect from the next 1m boundary.
//! - [`apply_realtime_stop`]: applies a pending `E_rt` at or after its `effective_from` with the
//!   CAS on the `E_rt` version.
//! - [`close_stop::evaluate_close_stop`] (R6 input) and [`close_stop::build_exit_steps`] (EXIT
//!   inner order).
//! - [`no_retreat`]: the scalar no-retreat primitives (`enforce_no_retreat`, `apply_stop_update`,
//!   `more_protective_stop`), golden `stop_no_retreat`.
//! - [`breakeven::net_breakeven_line`]: `평단 + c_rt` of MGMT-02 규칙 C and ablation ⑦ B, golden
//!   `net_breakeven_line`.
//!
//! There is no time, R, MFE or `proof_r` source (MGMT-05 "ratchet 사건에서 시간·R·MFE는 제외",
//! D-2): a price move alone never moves a line (T12, T103). A decision-list candidate computed
//! elsewhere (규칙 C `S_cand`; ablation ⑦ B's `평단 + c_rt` line) enters as
//! [`RatchetSource::RuleC`] and passes the same no-retreat + CAS.
//!
//! Decisions (canon silent):
//! - D-62 ②: once `S_close` is beyond the average entry on the profit side the `E_rt` buffer is
//!   `max(trail_emergency_m·A_pin, tick)` (0.25, "먼지 휩쏘에 털리지 않게"); before that (entry,
//!   loss side, no average) `emergency_m` (0.1, D-44). A wider buffer that would lower `E_rt` does
//!   not apply: the no-retreat compare keeps the old line.
//! - Candidates are aligned outward to the tick (`stop_outward`, ARCHITECTURE §5-2 stop rows) before
//!   the no-retreat compare; the E_rt buffer is `max(emergency_m·A_pin, tick)`, ceil — the same
//!   buffer as the SC-CORE E formula (MGMT-05 "E 식 하나로 대체") — conservative against the
//!   MGMT-05 table wording `S_close − 0.5·A_pin` (never a thinner buffer than one tick; the
//!   candidate is aligned outward, so E_rt sits at or beyond the exact value).
//! - Several sources in one evaluation (e.g. T and T+1 accepted in one bar) → the most protective
//!   candidate wins (MGMT-02 "통과 구역 중 가장 높은 T.lo − ε"), one CAS, one version bump.
//! - The pending `E_rt` carries the `E_rt` version seen at the decision; if another `E_rt` update
//!   lands first, applying it is refused as stale (MGMT-05 "stale 판단이 새 stop을 덮어쓰면 실패").
//! - `effective_from` = open of the 1m bar after the one containing `decided_at` (a decision at a
//!   sTF close, itself a 1m boundary, applies one minute later; step ③ of that boundary already ran
//!   with the old `E_rt`).
pub mod breakeven;
pub mod close_stop;
pub mod no_retreat;

use crypto_domain::num::{Dur, NumError, Px, Rate, Ts, stop_outward};
use crypto_domain::scenario::ZoneBand;
use crypto_domain::shadow::{NoRetreatError, ProtectionState, StopLine};
use crypto_domain::symbol::Side;
use crypto_domain::time::{Tf, TimeError};
use crypto_scenario::risk_geometry::compute_a_buffer;

/// Which protection line a CAS refers to.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum ProtectionLine {
    /// `S_close` (sTF close stop).
    Close,
    /// `E_rt` (resident mark stop).
    Realtime,
}

/// A structural event that may raise `S_close` (MGMT-05 ratchet column).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RatchetSource {
    /// A `mgmt.k_trail`-confirmed sTF swing (long: the new HL low, short: the new LH high):
    /// `swing ∓ ε`. R13; also the MGMT-02 BREAK_FAIL row "`S := max(S, k_trail 스윙 − ε)`".
    TrailSwing { swing: Px },
    /// T ACCEPT (2 bars) of zone `zone`: long `T.lo − ε`, short `T.hi + ε` (MGMT-02 ACCEPT; one
    /// source per zone accepted in the bar).
    TAccept { zone: ZoneBand },
    /// PROMOTE revision: the same line as T ACCEPT (MGMT-05 "PROMOTE: 같음", MGMT-06).
    Promote { zone: ZoneBand },
    /// MGMT-02 규칙 C keep: `S_cand` as computed by the decision list (ε already applied).
    RuleC { candidate: Px },
}

/// Pinned geometry the ratchet reads (campaign pin: ε, `A_pin`, tick; `mgmt.emergency_m` from
/// `crypto_scenario::cards::ScenarioPolicy::emergency_m`).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct RatchetGeometry {
    pub side: Side,
    /// ε of the pinned episode geometry (`lsm.eps_k · A`, frozen).
    pub eps: Px,
    /// `A_pin`, the campaign's pinned ATR (statistic).
    pub a_pin: f64,
    /// `mgmt.emergency_m` (0.1, D-44): `E_rt` ratchet `S_close − m·A_pin` until `S_close` passes
    /// the average entry on the profit side.
    pub emergency_m: Rate,
    /// `mgmt.trail_emergency_m` (0.25, D-62 ②): the buffer once `S_close` is beyond
    /// `average_entry` on the profit side.
    pub trail_emergency_m: Rate,
    /// Average entry of the open position (`None` = no inventory: `emergency_m`).
    pub average_entry: Option<Px>,
    pub tick: Px,
}

/// New `E_rt` produced by an `S_close` ratchet, applied from `effective_from` (MGMT-05 평가 순서).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PendingRealtimeStop {
    pub px: Px,
    /// `E_rt` version at the decision (CAS on apply).
    pub expected_version: u64,
    pub effective_from: Ts,
}

/// Result of [`ratchet_close_stop`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RatchetOutcome {
    /// No structural source this evaluation: nothing moves (T12).
    NoCandidate,
    /// The best candidate does not tighten `S_close` (equal or looser): no-op, no version bump.
    NoImprovement { candidate: Px },
    /// The decision read a stale `S_close` version: refused, state unchanged.
    Stale {
        line: ProtectionLine,
        expected: u64,
        current: u64,
    },
    /// `S_close` tightened (`state` carries it with its bumped version); `realtime` is the E_rt
    /// update to apply from the next 1m boundary (`None` if it would not tighten `E_rt`).
    Tightened {
        state: ProtectionState,
        close_stop: StopLine,
        realtime: Option<PendingRealtimeStop>,
    },
}

/// Result of [`apply_realtime_stop`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RealtimeApply {
    Applied(ProtectionState),
    /// Before `effective_from`: the old `E_rt` still protects this 1m boundary.
    NotYetEffective {
        effective_from: Ts,
    },
    NoImprovement,
    Stale {
        expected: u64,
        current: u64,
    },
}

/// Malformed ratchet input or arithmetic failure.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum RatchetError {
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Time(#[from] TimeError),
    #[error("stop prices must be positive")]
    NonPositivePrice,
    #[error("protection side {state:?} differs from the geometry side {geometry:?}")]
    SideMismatch { state: Side, geometry: Side },
    #[error("stop version overflow")]
    VersionOverflow,
    #[error("round-trip cost fraction f_m + f_t must lie in [0, 1) and slip must not be negative")]
    InvalidCost,
}

/// The `S_close` candidate of one source, aligned outward.
pub fn compute_close_candidate(
    source: RatchetSource,
    geometry: &RatchetGeometry,
) -> Result<Px, RatchetError> {
    let side = geometry.side;
    let raw = match (source, side) {
        (RatchetSource::TrailSwing { swing }, Side::Long) => swing.checked_sub(geometry.eps)?,
        (RatchetSource::TrailSwing { swing }, Side::Short) => swing.checked_add(geometry.eps)?,
        (RatchetSource::TAccept { zone } | RatchetSource::Promote { zone }, Side::Long) => {
            zone.lo.checked_sub(geometry.eps)?
        }
        (RatchetSource::TAccept { zone } | RatchetSource::Promote { zone }, Side::Short) => {
            zone.hi.checked_add(geometry.eps)?
        }
        (RatchetSource::RuleC { candidate }, _) => candidate,
    };
    Ok(stop_outward(raw, geometry.tick, side)?)
}

/// `S_close` is beyond the average entry on the profit side (long above, short below; D-62).
pub fn is_close_stop_in_profit(side: Side, close_stop: Px, average_entry: Option<Px>) -> bool {
    average_entry.is_some_and(|average| match side {
        Side::Long => close_stop > average,
        Side::Short => close_stop < average,
    })
}

/// `E_rt` candidate `S_close − max(m·A_pin, tick)` (long; short `+`), aligned outward (MGMT-05);
/// `m` = `trail_emergency_m` once `S_close` is beyond the average entry on the profit side, else
/// `emergency_m` (D-62 ②).
pub fn compute_realtime_candidate(
    close_stop: Px,
    geometry: &RatchetGeometry,
) -> Result<Px, RatchetError> {
    let m = if is_close_stop_in_profit(geometry.side, close_stop, geometry.average_entry) {
        geometry.trail_emergency_m
    } else {
        geometry.emergency_m
    };
    let buffer = compute_a_buffer(m, geometry.a_pin)?.max(geometry.tick);
    let raw = match geometry.side {
        Side::Long => close_stop.checked_sub(buffer)?,
        Side::Short => close_stop.checked_add(buffer)?,
    };
    Ok(stop_outward(raw, geometry.tick, geometry.side)?)
}

/// Open of the 1m bar after the one containing `at` (module decision).
pub fn compute_next_minute_boundary(at: Ts) -> Result<Ts, RatchetError> {
    let open = Tf::M1.bar_open(at)?;
    Ok(open.checked_add(Dur::MINUTE)?)
}

/// Structural `S_close` ratchet (module doc). `expected_close_version` is the `S_close` version the
/// decision read (0 while no line exists).
pub fn ratchet_close_stop(
    state: &ProtectionState,
    sources: &[RatchetSource],
    geometry: &RatchetGeometry,
    expected_close_version: u64,
    decided_at: Ts,
) -> Result<RatchetOutcome, RatchetError> {
    if state.side != geometry.side {
        return Err(RatchetError::SideMismatch {
            state: state.side,
            geometry: geometry.side,
        });
    }
    let mut best: Option<Px> = None;
    for source in sources {
        let candidate = compute_close_candidate(*source, geometry)?;
        best = no_retreat::more_protective_stop(geometry.side, best, Some(candidate));
    }
    let Some(candidate) = best else {
        return Ok(RatchetOutcome::NoCandidate);
    };
    if candidate.0 <= 0 {
        return Err(RatchetError::NonPositivePrice);
    }
    let next = match state.ratchet_close_stop(candidate, expected_close_version) {
        Ok(next) => next,
        Err(NoRetreatError::Retreat { .. }) => {
            return Ok(RatchetOutcome::NoImprovement { candidate });
        }
        Err(NoRetreatError::StaleVersion { expected, current }) => {
            return Ok(RatchetOutcome::Stale {
                line: ProtectionLine::Close,
                expected,
                current,
            });
        }
        Err(NoRetreatError::VersionOverflow) => return Err(RatchetError::VersionOverflow),
    };
    let close_stop = match next.close_stop {
        Some(line) if next.close_stop != state.close_stop => line,
        _ => return Ok(RatchetOutcome::NoImprovement { candidate }),
    };
    let realtime_px = compute_realtime_candidate(close_stop.px, geometry)?;
    let tightens = match geometry.side {
        Side::Long => realtime_px > state.realtime_stop.px,
        Side::Short => realtime_px < state.realtime_stop.px,
    };
    let realtime = if tightens {
        Some(PendingRealtimeStop {
            px: realtime_px,
            expected_version: state.realtime_stop.version,
            effective_from: compute_next_minute_boundary(decided_at)?,
        })
    } else {
        None
    };
    Ok(RatchetOutcome::Tightened {
        state: next,
        close_stop,
        realtime,
    })
}

/// Applies a pending `E_rt` at `at` (no-retreat + CAS on the `E_rt` version).
pub fn apply_realtime_stop(
    state: &ProtectionState,
    pending: &PendingRealtimeStop,
    at: Ts,
) -> Result<RealtimeApply, RatchetError> {
    if at < pending.effective_from {
        return Ok(RealtimeApply::NotYetEffective {
            effective_from: pending.effective_from,
        });
    }
    if pending.px.0 <= 0 {
        return Err(RatchetError::NonPositivePrice);
    }
    match state.ratchet_realtime_stop(pending.px, pending.expected_version) {
        Ok(next) if next.realtime_stop == state.realtime_stop => Ok(RealtimeApply::NoImprovement),
        Ok(next) => Ok(RealtimeApply::Applied(next)),
        Err(NoRetreatError::Retreat { .. }) => Ok(RealtimeApply::NoImprovement),
        Err(NoRetreatError::StaleVersion { expected, current }) => {
            Ok(RealtimeApply::Stale { expected, current })
        }
        Err(NoRetreatError::VersionOverflow) => Err(RatchetError::VersionOverflow),
    }
}
