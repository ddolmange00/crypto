//! Contract types, enums, versions and semantic fingerprint for the v3 scenario-first kernel (ARCHITECTURE.md §2). No IO.
//!
//! Skeleton (2026-09-23). Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
#![forbid(unsafe_code)]

pub mod canonical;
pub mod stream_registry;

/// Kernel version string that enters the semantic fingerprint (ARCHITECTURE.md §5).
pub const KERNEL_VERSION: &str = "0.1.0-skeleton";
