//! Separate, local read-only desk process. Starting it remains an operator action.
use std::net::SocketAddr;
use std::path::PathBuf;

use crypto_surface::{ReaderLimits, ReadmodelReader, build_router_with_feed};

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = std::env::args().skip(1);
    let mut root = PathBuf::from("data/runtime_v3/readmodel");
    let mut dist = PathBuf::from("ui/desk/dist");
    let mut address: SocketAddr = "127.0.0.1:9113".parse()?;
    let mut lifecycle: Option<PathBuf> = None;
    let mut feed: Option<PathBuf> = None;
    let mut requests: Option<PathBuf> = None;
    while let Some(argument) = args.next() {
        let value = args.next().ok_or("each flag requires a value")?;
        match argument.as_str() {
            "--readmodel-root" => root = PathBuf::from(value),
            "--dist" => dist = PathBuf::from(value),
            "--bind" => address = value.parse()?,
            "--lifecycle-root" => lifecycle = Some(PathBuf::from(value)),
            "--feed-root" => feed = Some(PathBuf::from(value)),
            "--requests-root" => requests = Some(PathBuf::from(value)),
            _ => return Err(format!("unknown flag: {argument}").into()),
        }
    }
    if !address.ip().is_loopback() {
        return Err("desk must bind a loopback address".into());
    }
    let listener = tokio::net::TcpListener::bind(address).await?;
    axum::serve(
        listener,
        build_router_with_feed(
            ReadmodelReader::new(root, ReaderLimits::default()),
            dist,
            lifecycle,
            feed,
            requests,
        ),
    )
    .await?;
    Ok(())
}
