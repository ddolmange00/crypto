//! Public WebSocket lane: HTTP/1.1 upgrade of a [`PublicWsSubscription`] (reqwest), then RFC 6455
//! framing by `tungstenite` over the upgraded connection.
//!
//! Decision (dependency constraint, reported): `tokio_tungstenite::WebSocketStream` is read
//! through the `futures` `Stream` trait, and `futures-util`/`futures-core` are not direct
//! dependencies of this crate (adding one is a dependency change that needs approval). The
//! lane therefore performs the upgrade with reqwest (`Response::upgrade`, which keeps any bytes
//! read past the 101 response) and runs the synchronous `tungstenite::WebSocket` on one blocking
//! thread over a small bridge ([`BlockingIo`]) that drives the async connection with the runtime
//! handle. Each read carries the idle deadline, so a silent socket ends the lane with
//! [`WsLaneEnd::IdleTimeout`] and the thread exits; pings are answered with pongs (tungstenite
//! queues the pong, the lane flushes it at once — Binance drops a connection that does not pong).
//! Dropping the reader cancels the blocking worker's IO and channel send, so resubscription or
//! shutdown also releases an idle, ping-only or backpressured socket.
//! The bridge blocks a `spawn_blocking` thread on the runtime handle, so the lane needs a
//! multi-thread tokio runtime (the recorder start path, once approved, must build one; the duplex
//! test runs on one).
use std::io::{self, Read, Write};
use std::sync::Arc;
use std::time::Duration;

use reqwest::StatusCode;
use reqwest::header::{
    CONNECTION, SEC_WEBSOCKET_ACCEPT, SEC_WEBSOCKET_KEY, SEC_WEBSOCKET_VERSION, UPGRADE,
};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
use tokio::runtime::Handle;
use tokio::sync::{mpsc, watch};
use tokio_tungstenite::tungstenite::handshake::client::generate_key;
use tokio_tungstenite::tungstenite::handshake::derive_accept_key;
use tokio_tungstenite::tungstenite::protocol::{Role, WebSocket};
use tokio_tungstenite::tungstenite::{Error as WsError, Message};

use crypto_domain::num::Ts;

use crate::live::clock::WallClock;
use crate::live::endpoint::PublicWsSubscription;
use crate::live::error::LiveError;
use crate::live::policy::TransportPolicy;

use super::to_std_duration;

/// One text frame and the instant it was read.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WsDelivery {
    pub text: String,
    pub received_at: Ts,
}

/// Why a connected lane ended.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum WsLaneEnd {
    /// No frame of any kind within the idle deadline.
    IdleTimeout,
    /// The venue closed the connection (Binance closes every connection after 24 h).
    ClosedByPeer,
    /// The dequeue side dropped its receiver (shutdown).
    ReceiverGone,
    /// Protocol or I/O failure.
    Failed(String),
}

/// std `Read`/`Write` over an async connection, for the blocking-thread `tungstenite` socket.
/// Must run on a blocking thread (`spawn_blocking`): it blocks on the runtime `handle`.
pub struct BlockingIo<S> {
    inner: S,
    handle: Handle,
    idle: Duration,
    cancellation: Option<IoCancellation>,
}

struct IoCancellation {
    stop: watch::Receiver<bool>,
    deliveries: mpsc::Sender<WsDelivery>,
}

struct CancelReaderOnDrop(watch::Sender<bool>);

impl Drop for CancelReaderOnDrop {
    fn drop(&mut self) {
        self.0.send_replace(true);
    }
}

#[derive(Debug)]
struct CancelledIo;

impl std::fmt::Display for CancelledIo {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str("WebSocket reader cancelled")
    }
}

impl std::error::Error for CancelledIo {}

fn cancelled_io() -> io::Error {
    io::Error::new(io::ErrorKind::ConnectionAborted, CancelledIo)
}

async fn wait_for_cancellation(cancellation: &mut Option<IoCancellation>) {
    let Some(cancellation) = cancellation else {
        return std::future::pending().await;
    };
    if *cancellation.stop.borrow() {
        return;
    }
    tokio::select! {
        _ = cancellation.stop.changed() => {}
        _ = cancellation.deliveries.closed() => {}
    }
}

impl<S> BlockingIo<S> {
    pub fn new(inner: S, handle: Handle, idle: Duration) -> BlockingIo<S> {
        BlockingIo {
            inner,
            handle,
            idle,
            cancellation: None,
        }
    }

    fn send_delivery(&mut self, sender: &mpsc::Sender<WsDelivery>, delivery: WsDelivery) -> bool {
        let cancellation = &mut self.cancellation;
        self.handle.block_on(async move {
            tokio::select! {
                biased;
                _ = wait_for_cancellation(cancellation) => false,
                result = sender.send(delivery) => result.is_ok(),
            }
        })
    }
}

impl<S: AsyncRead + Unpin> Read for BlockingIo<S> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let idle = self.idle;
        let inner = &mut self.inner;
        let cancellation = &mut self.cancellation;
        self.handle.block_on(async move {
            tokio::select! {
                biased;
                _ = wait_for_cancellation(cancellation) => Err(cancelled_io()),
                result = tokio::time::timeout(idle, inner.read(buf)) => result
                    .unwrap_or_else(|_| Err(io::Error::new(io::ErrorKind::TimedOut, "idle deadline"))),
            }
        })
    }
}

impl<S: AsyncWrite + Unpin> Write for BlockingIo<S> {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        let inner = &mut self.inner;
        let cancellation = &mut self.cancellation;
        self.handle.block_on(async move {
            tokio::select! {
                biased;
                _ = wait_for_cancellation(cancellation) => Err(cancelled_io()),
                result = inner.write(buf) => result,
            }
        })
    }

    fn flush(&mut self) -> io::Result<()> {
        let inner = &mut self.inner;
        let cancellation = &mut self.cancellation;
        self.handle.block_on(async move {
            tokio::select! {
                biased;
                _ = wait_for_cancellation(cancellation) => Err(cancelled_io()),
                result = inner.flush() => result,
            }
        })
    }
}

/// Client for the upgrade request (connect deadline, no redirect, `https` only).
#[derive(Debug, Clone)]
pub struct WsConnector {
    http: reqwest::Client,
    connect_timeout: Duration,
}

impl WsConnector {
    /// Builds the client (no network access).
    pub fn build(policy: &TransportPolicy) -> Result<WsConnector, LiveError> {
        let connect_timeout = to_std_duration(policy.ws_connect_timeout);
        let http = reqwest::Client::builder()
            .connect_timeout(connect_timeout)
            .redirect(reqwest::redirect::Policy::none())
            .https_only(true)
            .build()
            .map_err(|error| LiveError::Transport {
                detail: error.to_string(),
            })?;
        Ok(WsConnector {
            http,
            connect_timeout,
        })
    }

    /// Upgrade request for `subscription`; the whole handshake is bounded by the connect deadline.
    pub async fn connect(
        &self,
        subscription: &PublicWsSubscription,
    ) -> Result<reqwest::Upgraded, LiveError> {
        let deadline = self.connect_timeout;
        let timeout = || LiveError::Timeout {
            what: "WebSocket upgrade",
            after_ms: i64::try_from(deadline.as_millis()).unwrap_or(i64::MAX),
        };
        tokio::time::timeout(deadline, self.upgrade(subscription))
            .await
            .map_err(|_| timeout())?
    }

    async fn upgrade(
        &self,
        subscription: &PublicWsSubscription,
    ) -> Result<reqwest::Upgraded, LiveError> {
        let key = generate_key();
        let transport = |error: reqwest::Error| LiveError::Transport {
            detail: error.to_string(),
        };
        let response = self
            .http
            .get(subscription.handshake_url())
            .header(CONNECTION, "Upgrade")
            .header(UPGRADE, "websocket")
            .header(SEC_WEBSOCKET_VERSION, "13")
            .header(SEC_WEBSOCKET_KEY, key.as_str())
            .send()
            .await
            .map_err(transport)?;
        if response.status() != StatusCode::SWITCHING_PROTOCOLS {
            return Err(LiveError::Handshake {
                detail: format!("HTTP {}", response.status().as_u16()),
            });
        }
        let expected = derive_accept_key(key.as_bytes());
        let accepted = response
            .headers()
            .get(SEC_WEBSOCKET_ACCEPT)
            .and_then(|value| value.to_str().ok());
        if accepted != Some(expected.as_str()) {
            return Err(LiveError::Handshake {
                detail: "Sec-WebSocket-Accept does not match the key".to_string(),
            });
        }
        response.upgrade().await.map_err(transport)
    }
}

/// Reads text frames from an upgraded connection until it ends; each frame is sent with its
/// receipt instant. Returns why the lane ended and how many text frames it enqueued. Dropping
/// this future cancels the socket worker; receiver closure returns [`WsLaneEnd::ReceiverGone`].
pub async fn read_ws_frames<S>(
    io: S,
    idle: Duration,
    sender: mpsc::Sender<WsDelivery>,
    clock: Arc<dyn WallClock>,
) -> (WsLaneEnd, u64)
where
    S: AsyncRead + AsyncWrite + Unpin + Send + 'static,
{
    let (stop_tx, stop_rx) = watch::channel(false);
    let _cancel_on_drop = CancelReaderOnDrop(stop_tx);
    let mut bridge = BlockingIo::new(io, Handle::current(), idle);
    bridge.cancellation = Some(IoCancellation {
        stop: stop_rx,
        deliveries: sender.clone(),
    });
    tokio::task::spawn_blocking(move || read_frames_blocking(bridge, &sender, clock.as_ref()))
        .await
        .unwrap_or_else(|error| (WsLaneEnd::Failed(error.to_string()), 0))
}

fn read_frames_blocking<S>(
    bridge: BlockingIo<S>,
    sender: &mpsc::Sender<WsDelivery>,
    clock: &dyn WallClock,
) -> (WsLaneEnd, u64)
where
    S: AsyncRead + AsyncWrite + Unpin,
{
    let mut socket = WebSocket::from_raw_socket(bridge, Role::Client, None);
    let mut delivered = 0u64;
    loop {
        if sender.is_closed() {
            return (WsLaneEnd::ReceiverGone, delivered);
        }
        let end = match socket.read() {
            Ok(Message::Text(text)) => {
                let delivery = WsDelivery {
                    text: text.as_str().to_string(),
                    received_at: clock.read_now(),
                };
                if socket.get_mut().send_delivery(sender, delivery) {
                    delivered += 1;
                    None
                } else {
                    Some(WsLaneEnd::ReceiverGone)
                }
            }
            Ok(Message::Ping(_)) => socket.flush().err().map(classify_error),
            Ok(Message::Close(_)) => Some(WsLaneEnd::ClosedByPeer),
            Ok(Message::Pong(_) | Message::Binary(_) | Message::Frame(_)) => None,
            Err(error) => Some(classify_error(error)),
        };
        if let Some(end) = end {
            return (end, delivered);
        }
    }
}

fn classify_error(error: WsError) -> WsLaneEnd {
    match error {
        WsError::Io(io_error)
            if io_error
                .get_ref()
                .is_some_and(|source| source.is::<CancelledIo>()) =>
        {
            WsLaneEnd::ReceiverGone
        }
        WsError::Io(io_error) if io_error.kind() == io::ErrorKind::TimedOut => {
            WsLaneEnd::IdleTimeout
        }
        WsError::ConnectionClosed | WsError::AlreadyClosed => WsLaneEnd::ClosedByPeer,
        other => WsLaneEnd::Failed(other.to_string()),
    }
}
