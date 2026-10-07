//! Hyperliquid public **read-only** asset contexts (registry R13, PLAN I38-b C90-16): one
//! `POST https://api.hyperliquid.xyz/info` with the fixed body `{"type":"metaAndAssetCtxs"}`
//! (Hyperliquid docs "Info endpoint › Perpetuals › Retrieve perpetuals asset contexts"), decoded into
//! one frame per core coin (open interest in coins, max leverage).
//!
//! **Safety (AGENTS.md §1-§2).** Hyperliquid is also an exchange; its order path is `POST /exchange`
//! with a signed action. Nothing here can reach it: the URL is one constant ending in `/info`, the
//! body is chosen from the closed enum [`HlInfoType`] (a fixed string per variant, no parameters —
//! no user address, no vault, no nonce, no signature field can be expressed), the client sets no
//! header but `Content-Type`, refuses redirects and plain HTTP, and reads no key, wallet or
//! credential. `clearinghouseState` / leaderboard cohorts are not used: the official docs publish
//! no public position or liquidation distribution (only per-user state), and the leaderboard is
//! an undocumented front-end file (`stats-data.hyperliquid.xyz`, ~39 MB) — not a documented
//! public cohort source.
//!
//! **Forward only.** Hyperliquid publishes no archive of asset contexts; the stream starts at the
//! first capture and a replay before it reads MISSING (`replay::context::liquidation`).
//!
//! Rate: `metaAndAssetCtxs` is an "other documented info request" of weight 20 against the 1200
//! per minute IP budget (docs "Rate limits and user limits"); one call a minute uses 20.
use crypto_domain::capability::Capability;
use crypto_domain::envelope::EventClass;
use crypto_domain::num::{Ts, Vol};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};
use reqwest::StatusCode;
use reqwest::header::{CONTENT_TYPE, RETRY_AFTER};
use serde_json::Value;

use super::census::CensusSource;
use super::clock::WallClock;
use super::endpoint::registry_stream;
use super::error::LiveError;
use super::normalize::fields::{read_array, read_field, read_index, read_object, read_str};
use super::normalize::{DecodedFrame, MarketPayload, compute_payload_hash};
use super::policy::TransportPolicy;
use super::transport::rest::RestReply;
use super::transport::to_std_duration;

/// The only Hyperliquid URL this runtime knows (read-only info endpoint).
pub const HL_INFO_URL: &str = "https://api.hyperliquid.xyz/info";
/// Venue label of Hyperliquid errors.
const VENUE: &str = "hyperliquid";

/// Read-only info request types this runtime may send (closed set, no parameters).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum HlInfoType {
    /// Perpetuals universe (with `maxLeverage`) and asset contexts (with `openInterest`).
    MetaAndAssetCtxs,
}

impl HlInfoType {
    pub const ALL: [HlInfoType; 1] = [HlInfoType::MetaAndAssetCtxs];

    /// The request body: a fixed JSON text per type.
    pub const fn body(self) -> &'static str {
        match self {
            Self::MetaAndAssetCtxs => r#"{"type":"metaAndAssetCtxs"}"#,
        }
    }

    /// OBS-01 capability of the payload (cross-venue open interest).
    pub const fn capability(self) -> Capability {
        match self {
            Self::MetaAndAssetCtxs => Capability::OpenInterest,
        }
    }

    /// Request weight (docs "Rate limits and user limits": other documented info requests = 20).
    pub const fn weight(self) -> u32 {
        match self {
            Self::MetaAndAssetCtxs => 20,
        }
    }
}

/// One Hyperliquid coin's asset context.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HlAssetCtx {
    /// Open interest in coins × 1e8.
    pub open_interest: Vol,
    pub max_leverage: u32,
}

/// Read-only POST client of [`HL_INFO_URL`].
#[derive(Debug, Clone)]
pub struct HlInfoClient {
    http: reqwest::Client,
}

impl HlInfoClient {
    /// Builds the client (no network access): https only, no redirects, the policy deadline.
    pub fn build(policy: &TransportPolicy) -> Result<HlInfoClient, LiveError> {
        let http = reqwest::Client::builder()
            .timeout(to_std_duration(policy.rest_timeout))
            .connect_timeout(to_std_duration(policy.rest_timeout))
            .redirect(reqwest::redirect::Policy::none())
            .https_only(true)
            .build()
            .map_err(|error| LiveError::Transport {
                detail: error.to_string(),
            })?;
        Ok(HlInfoClient { http })
    }

    /// POSTs the fixed body of `kind` to [`HL_INFO_URL`]. HTTP 429 → `VenueRateLimited`.
    pub async fn fetch(
        &self,
        kind: HlInfoType,
        clock: &dyn WallClock,
    ) -> Result<RestReply, LiveError> {
        let transport = |error: reqwest::Error| LiveError::Transport {
            detail: error.to_string(),
        };
        let requested_at = clock.read_now();
        let response = self
            .http
            .post(HL_INFO_URL)
            .header(CONTENT_TYPE, "application/json")
            .body(kind.body())
            .send()
            .await
            .map_err(transport)?;
        let status = response.status();
        if status == StatusCode::TOO_MANY_REQUESTS {
            let retry_after_s = response
                .headers()
                .get(RETRY_AFTER)
                .and_then(|value| value.to_str().ok())
                .and_then(|text| text.trim().parse::<u64>().ok());
            return Err(LiveError::VenueRateLimited {
                venue: VENUE,
                status: status.as_u16(),
                retry_after_s,
            });
        }
        if !status.is_success() {
            return Err(LiveError::VenueHttpStatus {
                venue: VENUE,
                status: status.as_u16(),
            });
        }
        let body = response.bytes().await.map_err(transport)?.to_vec();
        Ok(RestReply {
            body,
            requested_at,
            received_at: clock.read_now(),
        })
    }
}

/// A non-negative decimal text → e8, rounded half-even beyond 8 decimals. Hyperliquid writes open
/// interest with float artefacts (`"5632671.3799999962"`, SOL, measured 2026-09-27); an exact e8
/// value passes unchanged.
pub fn parse_decimal_e8_half_even(text: &str) -> Result<i128, LiveError> {
    let refuse = || LiveError::frame(format!("`{text}` is not a non-negative decimal"));
    let (whole, fraction) = text.split_once('.').unwrap_or((text, ""));
    let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
    if whole.is_empty() || !digits(whole) || !digits(fraction) || whole.len() > 28 {
        return Err(refuse());
    }
    let (kept, rest) = fraction.split_at(fraction.len().min(8));
    let mut value: i128 = format!("{whole}{kept:0<8}").parse().map_err(|_| refuse())?;
    let mut tail = rest.bytes();
    let round_up = match tail.next() {
        Some(b'6'..=b'9') => true,
        Some(b'5') => tail.any(|b| b != b'0') || value % 2 == 1,
        _ => false,
    };
    if round_up {
        value += 1;
    }
    Ok(value)
}

/// `maxLeverage` of a universe entry (a positive integer).
fn read_max_leverage(entry: &serde_json::Map<String, Value>) -> Result<u32, LiveError> {
    read_field(entry, "maxLeverage")?
        .as_u64()
        .and_then(|value| u32::try_from(value).ok())
        .filter(|value| *value >= 1)
        .ok_or_else(|| LiveError::frame("`maxLeverage` is not a positive integer"))
}

/// The asset context of `symbol` in a `[meta, ctxs]` response, `None` when the universe does not
/// list it (or lists it delisted).
fn find_coin(
    meta: &[Value],
    ctxs: &[Value],
    symbol: Symbol,
) -> Result<Option<HlAssetCtx>, LiveError> {
    for (index, entry) in meta.iter().enumerate() {
        let entry = read_object(entry, "universe entry")?;
        if read_str(read_field(entry, "name")?, "name")? != symbol.code() {
            continue;
        }
        if entry.get("isDelisted").and_then(Value::as_bool) == Some(true) {
            return Ok(None);
        }
        let ctx = read_object(read_index(ctxs, index)?, "asset context")?;
        let open_interest = read_str(read_field(ctx, "openInterest")?, "openInterest")?;
        return Ok(Some(HlAssetCtx {
            open_interest: Vol(parse_decimal_e8_half_even(open_interest)?),
            max_leverage: read_max_leverage(entry)?,
        }));
    }
    Ok(None)
}

/// Decodes a `metaAndAssetCtxs` body received at `received_at` into one frame per listed core coin.
pub fn decode_asset_ctxs(body: &[u8], received_at: Ts) -> Result<Vec<DecodedFrame>, LiveError> {
    let root: Value =
        serde_json::from_slice(body).map_err(|error| LiveError::frame(error.to_string()))?;
    let pair = read_array(&root, "metaAndAssetCtxs")?;
    let meta = read_object(read_index(pair, 0)?, "meta")?;
    let universe = read_array(read_field(meta, "universe")?, "universe")?;
    let ctxs = read_array(read_index(pair, 1)?, "assetCtxs")?;
    let mut out = Vec::new();
    for symbol in CORE_SYMBOLS {
        let Some(ctx) = find_coin(universe, ctxs, symbol)? else {
            continue;
        };
        let hashed = serde_json::json!({
            "coin": symbol.code(),
            "received_at_us": received_at.0,
            "open_interest_e8": ctx.open_interest.0.to_string(),
            "max_leverage": ctx.max_leverage,
        });
        out.push(DecodedFrame {
            symbol,
            source: CensusSource::Hyperliquid(HlInfoType::MetaAndAssetCtxs),
            stream: registry_stream("R13")?,
            class: EventClass::Deriv,
            tf: None,
            source_event_time: None,
            venue_seq: None,
            received_at,
            payload_hash: compute_payload_hash(&hashed)?,
            payload: MarketPayload::HlAssetCtx(ctx),
        });
    }
    Ok(out)
}
