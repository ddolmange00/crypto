//! Level producers, zone contract, merge, level state machine, trend 5-state, alignment tag (STRATEGY §3 OBS-03~06 · §4).
//!
//! Skeleton (2026-09-23). Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
#![forbid(unsafe_code)]

pub mod alignment;
pub mod atr;
pub mod blocking;
pub mod float_sum;
pub mod liquidation;
pub mod lsm;
pub mod member;
pub mod members;
pub mod overlay;
pub mod policy;
pub mod producers;
pub mod snapshot;
pub mod studies;
pub mod targets;
pub mod trend;
pub mod views;
