//! Contract types, enums, versions and semantic fingerprint for the v3 scenario-first kernel (ARCHITECTURE.md §2). No IO.
//!
//! Skeleton (2026-09-23). Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
#![forbid(unsafe_code)]

#[macro_use]
mod validated;

pub mod artifact;
pub mod authority;
pub mod bar;
pub mod campaign;
pub mod canonical;
pub mod capability;
pub mod capital;
pub mod config;
pub mod envelope;
pub mod error;
pub mod fingerprint;
pub mod funding;
pub mod ids;
pub mod instrument;
pub mod level;
pub mod num;
pub mod readmodel;
pub mod scenario;
pub mod semantic;
pub mod shadow;
pub mod snapshot;
pub mod step;
pub mod strategy;
pub mod strategy_activation;
pub mod stream_registry;
pub mod symbol;
pub mod time;
pub mod transition;
pub mod trend;
pub mod trigger;

/// Kernel version string that enters the semantic fingerprint (ARCHITECTURE.md §5).
pub const KERNEL_VERSION: &str = "0.1.0-skeleton";
