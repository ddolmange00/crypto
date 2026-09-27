//! Arrow/Parquet lake IO, SQLite WAL ledgers and checkpoints, DataFusion queries (ARCHITECTURE.md §3).
//!
//! Skeleton (2026-09-23). Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
#![forbid(unsafe_code)]

pub mod holdout;
pub mod lake;
pub mod ledger;
pub mod retention;
pub mod tape;
