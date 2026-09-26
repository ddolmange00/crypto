//! No IO. EventEnvelope validation, PIT fact store, bar SSOT, order-book state, derivatives state, capability judgement, mark series (STRATEGY §3 OBS-01·02·07). Public WS/REST IO lives in `crypto-runtime` behind the `live` feature (ARCHITECTURE §1-1·§1-4).
//!
//! Skeleton (2026-09-23). Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
//!
//! Landed: [`bars`] (bar SSOT) and [`pit`] (PIT bar fact store), plan/scenario_first_v3.md C20-10.
#![forbid(unsafe_code)]

pub mod barrier;
pub mod bars;
pub mod pit;
