//! Single assembly point: live mode and replay mode share one kernel; dirty DAG, supervisor, decision hash (ARCHITECTURE.md §4·§5).
//!
//! Skeleton (2026-09-23). Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
//!
//! Storage commands (ARCHITECTURE.md §3): [`maintain`] (`maintain --plan|--once`), [`archive`]
//! (`archive seal|verify`) and [`lake`] (`lake ingest|verify`); evidence exports [`dump`]
//! (`bars dump`, `map dump`, PLAN I23 C30-04~09); stage timing [`perf`] (`perf step --stage map`,
//! C40-11); the binary `src/bin/crypto-runtime.rs` only parses arguments.
#![forbid(unsafe_code)]

pub mod archive;
pub mod dump;
pub mod error;
pub mod lake;
pub mod maintain;
pub mod perf;
