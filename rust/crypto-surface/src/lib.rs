//! Axum read models and WebSocket deltas for the read-only desk. Zero mutation authority.
//!
#![forbid(unsafe_code)]

pub mod readmodel_reader;
pub mod routes;
pub mod ws;

pub use readmodel_reader::{ReaderLimits, ReadmodelReader, ReadmodelSnapshot, SurfaceError};
pub use routes::{build_router, build_router_with_control, build_router_with_feed};
