//! Errors of the public market-data ingest (`live` feature).
use crypto_domain::error::ContractError;
use crypto_domain::num::NumError;
use crypto_domain::time::TimeError;

use super::endpoint::{RestEndpoint, WsRoute};

#[derive(Debug, thiserror::Error)]
pub enum LiveError {
    #[error("checkpoint physical byte budget exhausted before publication")]
    CheckpointBudget,
    #[error("limit {limit} is outside 1..={max}")]
    LimitOutOfRange { limit: u16, max: u16 },
    #[error("a combined WebSocket subscription needs at least one stream")]
    EmptySubscription,
    #[error("a combined WebSocket subscription mixes {expected:?} and {found:?} routes")]
    MixedWsRoutes { expected: WsRoute, found: WsRoute },
    #[error("stream `{id}` is not in the kernel input registry R1~R14")]
    UnregisteredStream { id: &'static str },
    #[error("malformed frame: {detail}")]
    Frame { detail: String },
    #[error("frame names stream `{label}`, which the subscription allowlist does not contain")]
    UnknownStream { label: String },
    #[error("{endpoint:?} answered HTTP {status}")]
    HttpStatus { endpoint: RestEndpoint, status: u16 },
    #[error("{endpoint:?} rate limited (HTTP {status}); retry after {retry_after_s:?} s")]
    RateLimited {
        endpoint: RestEndpoint,
        status: u16,
        retry_after_s: Option<u64>,
    },
    #[error("{venue} answered HTTP {status}")]
    VenueHttpStatus { venue: &'static str, status: u16 },
    #[error("{venue} rate limited (HTTP {status}); retry after {retry_after_s:?} s")]
    VenueRateLimited {
        venue: &'static str,
        status: u16,
        retry_after_s: Option<u64>,
    },
    #[error("transport: {detail}")]
    Transport { detail: String },
    #[error("WebSocket handshake refused: {detail}")]
    Handshake { detail: String },
    #[error("timed out after {after_ms} ms: {what}")]
    Timeout { what: &'static str, after_ms: i64 },
    #[error("aggTrades id gap for {symbol}: expected {expected}, got {got}")]
    TradeIdGap {
        symbol: &'static str,
        expected: u64,
        got: u64,
    },
    #[error("invalid live policy: {detail}")]
    Policy { detail: String },
    #[error("rollup row refused by the lake row rule: {detail}")]
    RollupRow { detail: String },
    #[error("rollup sink: {detail}")]
    Sink { detail: String },
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Time(#[from] TimeError),
    #[error(transparent)]
    Contract(#[from] ContractError),
}

impl LiveError {
    pub(crate) fn frame(detail: impl Into<String>) -> LiveError {
        LiveError::Frame {
            detail: detail.into(),
        }
    }
}
