//! Capital/risk sizing, staged entry, campaign management grammar, promotion, accounting identities (STRATEGY §6 · §8).
//!
//! Skeleton (2026-09-23). Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
#![forbid(unsafe_code)]

pub mod accounting;
pub mod approval;
pub mod breakout;
pub mod checkpoint;
pub mod feasibility;
pub mod manage;
pub mod policy;
pub mod promotion;
pub mod protection_debt;
pub mod pyramid;
pub mod ratchet;
pub mod reservation;
pub mod sizing;
pub mod snapshot;
pub mod thesis_health;
