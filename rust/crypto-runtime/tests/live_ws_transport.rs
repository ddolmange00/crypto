//! Cancellation of the public reader over local duplex streams; no network connections.
#![cfg(feature = "live")]

use std::pin::Pin;
use std::sync::Arc;
use std::task::{Context, Poll};
use std::time::Duration;

use crypto_domain::num::Ts;
use crypto_runtime::live::clock::WallClock;
use crypto_runtime::live::transport::ws::{WsDelivery, WsLaneEnd, read_ws_frames};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, DuplexStream, ReadBuf};
use tokio::sync::{Notify, mpsc, oneshot};

type TestResult = Result<(), Box<dyn std::error::Error>>;
const DEADLINE: Duration = Duration::from_secs(2);
const IDLE: Duration = Duration::from_secs(60);

struct ObservedIo {
    inner: DuplexStream,
    started: Arc<Notify>,
    dropped: Option<oneshot::Sender<()>>,
}

impl Drop for ObservedIo {
    fn drop(&mut self) {
        if let Some(dropped) = self.dropped.take() {
            let _ = dropped.send(());
        }
    }
}

impl AsyncRead for ObservedIo {
    fn poll_read(
        self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &mut ReadBuf<'_>,
    ) -> Poll<std::io::Result<()>> {
        let stream = self.get_mut();
        stream.started.notify_one();
        Pin::new(&mut stream.inner).poll_read(cx, buf)
    }
}

impl AsyncWrite for ObservedIo {
    fn poll_write(
        self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &[u8],
    ) -> Poll<std::io::Result<usize>> {
        Pin::new(&mut self.get_mut().inner).poll_write(cx, buf)
    }

    fn poll_flush(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<std::io::Result<()>> {
        Pin::new(&mut self.get_mut().inner).poll_flush(cx)
    }

    fn poll_shutdown(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<std::io::Result<()>> {
        Pin::new(&mut self.get_mut().inner).poll_shutdown(cx)
    }
}

fn observed_duplex(size: usize) -> (ObservedIo, DuplexStream, Arc<Notify>, oneshot::Receiver<()>) {
    let (client, server) = tokio::io::duplex(size);
    let started = Arc::new(Notify::new());
    let (dropped_tx, dropped_rx) = oneshot::channel();
    (
        ObservedIo {
            inner: client,
            started: Arc::clone(&started),
            dropped: Some(dropped_tx),
        },
        server,
        started,
        dropped_rx,
    )
}

struct DeliveryClock(Arc<Notify>);

impl WallClock for DeliveryClock {
    fn read_now(&self) -> Ts {
        self.0.notify_one();
        Ts(7)
    }
}

fn clock() -> Arc<dyn WallClock> {
    Arc::new(DeliveryClock(Arc::new(Notify::new())))
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn aborted_idle_reader_releases_socket_before_idle_deadline() -> TestResult {
    let (client, mut server, started, dropped) = observed_duplex(1024);
    let (sender, _receiver) = mpsc::channel(1);
    let reader = tokio::spawn(read_ws_frames(client, IDLE, sender, clock()));
    tokio::time::timeout(DEADLINE, started.notified()).await?;
    reader.abort();
    assert!(reader.await.is_err_and(|error| error.is_cancelled()));
    tokio::time::timeout(DEADLINE, dropped).await??;
    let mut byte = [0];
    assert_eq!(
        tokio::time::timeout(DEADLINE, server.read(&mut byte)).await??,
        0
    );
    Ok(())
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn closed_receiver_ends_ping_only_reader_as_receiver_gone() -> TestResult {
    let (client, mut server, started, dropped) = observed_duplex(1024);
    let (sender, receiver) = mpsc::channel(1);
    let reader = tokio::spawn(read_ws_frames(client, IDLE, sender, clock()));
    tokio::time::timeout(DEADLINE, started.notified()).await?;
    server.write_all(&[0x89, 0x01, b'p']).await?;
    drop(receiver);
    let outcome = tokio::time::timeout(DEADLINE, reader).await??;
    assert_eq!(outcome, (WsLaneEnd::ReceiverGone, 0));
    tokio::time::timeout(DEADLINE, dropped).await??;
    Ok(())
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn abort_cancels_delivery_blocked_by_full_channel() -> TestResult {
    let (client, mut server, _started, dropped) = observed_duplex(1024);
    let (sender, _receiver) = mpsc::channel(1);
    sender.try_send(WsDelivery {
        text: "occupied".into(),
        received_at: Ts(0),
    })?;
    let delivery_started = Arc::new(Notify::new());
    let clock: Arc<dyn WallClock> = Arc::new(DeliveryClock(Arc::clone(&delivery_started)));
    let reader = tokio::spawn(read_ws_frames(client, IDLE, sender, clock));
    server.write_all(&[0x81, 0x02, b'h', b'i']).await?;
    tokio::time::timeout(DEADLINE, delivery_started.notified()).await?;
    reader.abort();
    assert!(reader.await.is_err_and(|error| error.is_cancelled()));
    tokio::time::timeout(DEADLINE, dropped).await??;
    Ok(())
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn abort_cancels_pong_write_under_socket_backpressure() -> TestResult {
    let (client, mut server, _started, dropped) = observed_duplex(1);
    let (sender, _receiver) = mpsc::channel(1);
    let reader = tokio::spawn(read_ws_frames(client, IDLE, sender, clock()));
    tokio::time::timeout(DEADLINE, server.write_all(&[0x89, 0x01, b'p'])).await??;
    let mut first_byte = [0];
    tokio::time::timeout(DEADLINE, server.read_exact(&mut first_byte)).await??;
    assert_eq!(first_byte, [0x8a]);
    // Only one byte fits; the remaining masked pong cannot finish without peer reads.
    reader.abort();
    assert!(reader.await.is_err_and(|error| error.is_cancelled()));
    tokio::time::timeout(DEADLINE, dropped).await??;
    Ok(())
}
