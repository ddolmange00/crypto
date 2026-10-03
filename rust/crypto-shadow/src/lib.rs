//! Shadow-only execution: limit policy, queue model, 3-arm fills, protection state machine. Never a private endpoint (AGENTS.md §1·§2).
//!
//! Skeleton (2026-09-23). Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
#![forbid(unsafe_code)]

pub mod arms;
pub mod costs;
pub mod counterfactual;
pub mod effect_gate;
pub mod fills;
pub mod limit_policy;
pub mod order_source;
pub mod protection;
