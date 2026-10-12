//! Scenario book: active levels, room gate, paired cards, revisions, trigger grammar, recipe packages (STRATEGY §5).
//!
//! Skeleton (2026-09-23). Trading semantics are added per `PLAN.md` I22~I37; this crate must not
//! contain authenticated order, signature or private-endpoint capability.
#![forbid(unsafe_code)]

pub mod arbitrate;
pub mod book;
pub mod bundle;
pub mod cards;
pub mod cot_ctx;
pub mod cross_venue_ctx;
pub mod data_axes;
pub mod evidence;
pub mod intent;
pub mod leg;
pub mod liquidity_ctx;
pub mod macro_ctx;
pub mod micro;
pub mod oi_aggregate_ctx;
pub mod options_ctx;
pub mod pairing;
pub mod rank;
pub mod recipe;
pub mod risk_geometry;
pub mod score;
pub mod room_gate;
pub mod sentiment_ctx;
pub mod tags;
pub mod text_ctx;
pub mod thesis;
pub mod trigger;
pub mod ttl;
