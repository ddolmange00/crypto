//! No IO. EventEnvelope validation, PIT fact store, bar SSOT, order-book state, derivatives state, capability judgement, mark series (STRATEGY §3 OBS-01·02·07). Public WS/REST IO lives in `crypto-runtime` behind the `live` feature (ARCHITECTURE §1-1·§1-4).
//!
//! Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
//!
//! Landed: [`bars`] (bar SSOT), [`pit`] (PIT bar fact store), [`barrier`] (decision cuts),
//! and [`orderbook`] (bounded snapshot/diff reconstruction without IO).
#![forbid(unsafe_code)]

pub mod barrier;
pub mod bars;
pub mod orderbook;
pub mod pit;
