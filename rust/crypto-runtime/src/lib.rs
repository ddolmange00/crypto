//! Single assembly point: live mode and replay mode share one kernel; dirty DAG, supervisor, decision hash (ARCHITECTURE.md §4·§5).
//!
//! Skeleton (2026-09-23). Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
//!
//! Storage commands (ARCHITECTURE.md §3): [`maintain`] (`maintain --plan|--once`), [`archive`]
//! (`archive seal|verify`) and [`lake`] (`lake ingest|verify`); evidence exports [`dump`]
//! (`bars dump`, `map dump`, PLAN I23 C30-04~09); stage timing [`perf`] (`perf step --stage map`,
//! C40-11 · `--stage scenario`, C50-12); the scenario replay [`replay`] (`replay --stage
//! scenario`, PLAN I26 C50-14 · C50-11); recipe packages [`recipe_cli`] (`recipe compile|verify`, PLAN I27 C50-08); the binary
//! `src/bin/crypto-runtime.rs` only parses arguments.
#![forbid(unsafe_code)]

#[cfg(test)]
extern crate self as crypto_runtime;

pub mod archive;
pub mod bundle_cli;
pub mod chain;
pub mod config;
pub mod control;
pub mod decision_tape;
pub mod dump;
pub mod error;
pub mod funnel;
pub mod kernel;
pub mod lake;
#[cfg(feature = "live")]
pub mod live;
pub mod maintain;
pub mod perf;
pub mod projection;
pub mod recipe_cli;
pub mod recovery;
pub mod replay;
pub mod strategy_registry;
