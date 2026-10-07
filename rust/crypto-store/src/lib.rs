//! Arrow/Parquet lake IO, SQLite WAL ledgers and checkpoints, DataFusion queries (ARCHITECTURE.md §3).
//!
//! Skeleton (2026-09-23). Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
#![forbid(unsafe_code)]

pub mod checkpoint;
pub mod control_inbox;
pub mod holdout;
pub mod lake;
pub mod ledger;
pub mod readmodel;
pub mod retention;
pub mod tape;
