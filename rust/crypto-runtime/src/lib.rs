//! Single assembly point: live mode and replay mode share one kernel; dirty DAG, supervisor, decision hash (ARCHITECTURE.md §4·§5).
//!
//! Skeleton (2026-09-23). Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
#![forbid(unsafe_code)]

// intentionally empty until the corresponding PLAN.md task lands
