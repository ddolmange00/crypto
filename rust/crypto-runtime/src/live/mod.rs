//! Feature `live`: Binance USDⓈ-M **public** market-data ingest (ARCHITECTURE.md §1-1 row 8 ·
//! §3-3 · §4-1 · §5-3 · §5-5; STRATEGY §3 OBS-01; PLAN I34-a C80-10 · C80-11; T118).
//!
//! Safety (AGENTS.md §1-§3): only public GET and WebSocket market-data URLs exist
//! ([`endpoint`]) plus one read-only Hyperliquid info POST with a fixed body ([`hyperliquid`], no
//! `/exchange`, no parameter, no signature); there is no account, order, key or signing
//! capability, no credential is read, and nothing here places, cancels or amends anything. The recorder
//! ([`recorder`]) is capture-only; `crypto-runtime record --run` starts it (대표님 approval, OWN-L).
//!
//! Modules: [`endpoint`] allowlist · [`policy`] numbers · [`clock`] the wall clock ·
//! [`transport`] tokio REST / WS with deadlines and bounded backoff · [`ingest`] receive tasks ·
//! [`normalize`] frame → `EventEnvelope` with `received_at` / `ingest_seq` · [`census`]
//! capability states with hysteresis · [`sources`] capability source choice and WS subscription
//! planning (REST serves what the host does not deliver over WS) · [`rollup`] capture-only 1m
//! rollups · [`recorder`] the capture loop, its start mode and its dry-run plan.
//!
//! Delivery is measured by the census for each routed source. Historical results from the old
//! single route do not establish availability of the current public/market routes.
pub mod books;
pub mod census;
pub mod clock;
pub mod depth_fetch;
pub mod endpoint;
pub mod error;
pub mod hyperliquid;
pub mod ingest;
pub mod normalize;
pub mod policy;
pub mod recorder;
pub mod rollup;
pub mod sources;
pub mod transport;
