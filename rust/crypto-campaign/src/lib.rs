//! Capital/risk sizing, staged entry, campaign management grammar, promotion, accounting identities (STRATEGY §6 · §8).
//!
//! Skeleton (2026-09-23). Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
#![forbid(unsafe_code)]

pub mod approval;
pub mod feasibility;
pub mod policy;
pub mod protection_debt;
pub mod reservation;
pub mod sizing;
