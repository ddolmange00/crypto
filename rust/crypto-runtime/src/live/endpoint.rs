//! `PublicEndpoint` allowlist (ARCHITECTURE.md §1-1 row 8 · §3-3 · AGENTS.md §1-§2): Binance
//! USDⓈ-M **public market-data** GET and WebSocket URLs only.
//!
//! A URL exists only as the output of a builder that takes a closed enum ([`WsStreamKind`],
//! [`RestEndpoint`]) and a core [`Symbol`]; the URL fields are private and there is no
//! constructor from text, so an account, order, key, signed or other-venue URL has no value of
//! these types. Every REST request is a GET with a fixed query-key set (`symbol`, `interval`,
//! `period`, `limit`, `fromId`, `startTime`, `endTime`); no header, key or signing parameter can be attached.
//!
//! Only endpoints behind a kernel input registry row (§3-3 R1~R13) are listed. The Arm A path set
//! (`00_auto_trade/src/auto_trade/storage/market_data.py` `_PUBLIC_REST_PATHS`) also holds
//! exchange-info and time paths; those feed no registry row, so N1 (§3-4) leaves them out here.
//! `/fapi/v1/markPriceKlines` is newly listed for the mark chain S3 (§3-3 "PublicEndpoint enum
//! 신규 등록 필요"). PLAN I38-b adds the public 5m positioning snapshots of R12
//! (`/futures/data/openInterestHist` · `globalLongShortAccountRatio` · `topLongShortPositionRatio`,
//! the live twins of the Binance Vision `metrics` columns the lake already holds) and the settled
//! funding history of R4 (`/fapi/v1/fundingRate`). `topLongShortAccountRatio` and
//! `takerlongshortRatio` stay out: no kernel reader (N1) — the taker split is already R1's kline
//! taker-buy volume, and no rule reads the top-trader account ratio.
use std::collections::BTreeSet;

use crypto_domain::capability::Capability;
use crypto_domain::envelope::{EventClass, StreamId};
use crypto_domain::symbol::Symbol;

use super::error::LiveError;

/// Public USDⓈ-M REST host (Arm A `storage/endpoints.py` `BINANCE_PUBLIC_USDM_REST_URL`).
pub const PUBLIC_REST_BASE: &str = "https://fapi.binance.com";
/// Public USDⓈ-M WebSocket host (Arm A `storage/endpoints.py` `BINANCE_PUBLIC_USDM_WEBSOCKET_URL`).
pub const PUBLIC_WS_BASE: &str = "wss://fstream.binance.com";
/// The same WebSocket host addressed for the HTTP/1.1 upgrade request (RFC 6455 §3: `wss` = the
/// `https` origin of the handshake).
const PUBLIC_WS_HANDSHAKE_BASE: &str = "https://fstream.binance.com";

/// Largest `limit` of `/fapi/v1/klines` and `/fapi/v1/markPriceKlines` (Binance USDⓈ-M REST docs,
/// "Kline/Candlestick Data": default 500, max 1500).
pub const KLINES_MAX_LIMIT: u16 = 1500;
/// Largest `limit` of `/fapi/v1/aggTrades` (Binance docs "Compressed/Aggregate Trades List":
/// default 500, max 1000; Arm A `binance_rest.py` `AGG_TRADES_MAX_LIMIT`).
pub const AGG_TRADES_MAX_LIMIT: u16 = 1000;
/// Published query retention, checked 2026-10-06. An empty result outside it cannot prove
/// continuity from an old cursor. Binance USD-M "Compressed/Aggregate Trades List":
/// <https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data>.
pub const AGG_TRADES_HISTORY_WINDOW: crypto_domain::num::Dur =
    crypto_domain::num::Dur(48 * 60 * crypto_domain::num::Dur::MINUTE.0);
/// Largest `limit` of the `/futures/data` statistics endpoints (Binance docs "Open Interest
/// Statistics" · "Long/Short Ratio": default 30, max 500).
pub const FUTURES_DATA_MAX_LIMIT: u16 = 500;
/// Largest `limit` of `/fapi/v1/fundingRate` (Binance docs "Get Funding Rate History": default 100,
/// max 1000).
pub const FUNDING_RATE_MAX_LIMIT: u16 = 1000;
/// Exact supported depth snapshot sizes (Binance USDⓈ-M "Order Book").
pub const DEPTH_SNAPSHOT_LIMITS: [u16; 7] = [5, 10, 20, 50, 100, 500, 1000];
/// Largest snapshot on either side of the public depth response.
pub const DEPTH_SNAPSHOT_MAX_LIMIT: u16 = 1000;

/// Closed public market-data routes from Binance's USDⓈ-M WebSocket change notice:
/// <https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/Important-WebSocket-Change-Notice>.
#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, serde::Serialize, serde::Deserialize,
)]
pub enum WsRoute {
    Public,
    Market,
}

impl WsRoute {
    pub const ALL: [Self; 2] = [Self::Public, Self::Market];

    const fn stream_path(self) -> &'static str {
        match self {
            Self::Public => "/public/stream",
            Self::Market => "/market/stream",
        }
    }
}

/// WebSocket stream kinds this runtime may subscribe (Arm A `market_data.py` `_STREAM` allowlist,
/// narrowed to the registry rows R1 · R6 · R8 · R9 · R10).
#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, serde::Serialize, serde::Deserialize,
)]
pub enum WsStreamKind {
    BookTicker,
    Depth100ms,
    MarkPrice1s,
    Kline1m,
    AggTrade,
}

impl WsStreamKind {
    pub const ALL: [WsStreamKind; 5] = [
        WsStreamKind::BookTicker,
        WsStreamKind::Depth100ms,
        WsStreamKind::MarkPrice1s,
        WsStreamKind::Kline1m,
        WsStreamKind::AggTrade,
    ];

    /// Route required by Binance's USDⓈ-M WebSocket change notice.
    pub const fn route(self) -> WsRoute {
        match self {
            Self::BookTicker | Self::Depth100ms => WsRoute::Public,
            Self::MarkPrice1s | Self::Kline1m | Self::AggTrade => WsRoute::Market,
        }
    }

    /// Stream name after `<symbol>@` (Binance "Websocket Market Streams").
    pub const fn stream_suffix(self) -> &'static str {
        match self {
            Self::BookTicker => "bookTicker",
            Self::Depth100ms => "depth@100ms",
            Self::MarkPrice1s => "markPrice@1s",
            Self::Kline1m => "kline_1m",
            Self::AggTrade => "aggTrade",
        }
    }

    /// Inverse of [`WsStreamKind::stream_suffix`]; any other name is `None`.
    pub fn from_stream_suffix(text: &str) -> Option<WsStreamKind> {
        Self::ALL
            .into_iter()
            .find(|kind| kind.stream_suffix() == text)
    }

    /// OBS-01 capability the kind observes.
    pub const fn capability(self) -> Capability {
        match self {
            Self::BookTicker => Capability::BookTicker,
            Self::Depth100ms => Capability::OrderbookL2,
            Self::MarkPrice1s => Capability::Mark,
            Self::Kline1m => Capability::Ohlcv1m,
            Self::AggTrade => Capability::Trade,
        }
    }
}

/// Public REST GET endpoints (under `/fapi/v1/` and `/futures/data/`).
#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, serde::Serialize, serde::Deserialize,
)]
pub enum RestEndpoint {
    /// R1 confirmed 1m bars.
    Klines1m,
    /// R6 mark · index · funding sample (mark chain S2, R4 `lastFundingRate`).
    PremiumIndex,
    /// R3 official mark 1m OHLC (mark chain S3).
    MarkPriceKlines1m,
    /// R9 aggregate trades.
    AggTrades,
    /// R5 open interest sample.
    OpenInterest,
    /// R12 5m open-interest snapshots (`sumOpenInterest` = archive `sum_open_interest`).
    OpenInterestHist5m,
    /// R12 5m global account long/short ratio (= archive `count_long_short_ratio`).
    GlobalLongShortAccountRatio5m,
    /// R12 5m top-trader position long/short ratio (= archive `sum_toptrader_long_short_ratio`).
    TopLongShortPositionRatio5m,
    /// R4 settled funding history.
    FundingRate,
    /// R10 on-demand L2 snapshot for initial synchronization and recovery.
    DepthSnapshot,
}

impl RestEndpoint {
    pub const ALL: [RestEndpoint; 10] = [
        RestEndpoint::Klines1m,
        RestEndpoint::PremiumIndex,
        RestEndpoint::MarkPriceKlines1m,
        RestEndpoint::AggTrades,
        RestEndpoint::OpenInterest,
        RestEndpoint::OpenInterestHist5m,
        RestEndpoint::GlobalLongShortAccountRatio5m,
        RestEndpoint::TopLongShortPositionRatio5m,
        RestEndpoint::FundingRate,
        RestEndpoint::DepthSnapshot,
    ];

    /// Scheduled endpoints. Depth snapshots are requested only by book synchronization.
    pub const PERIODIC: [RestEndpoint; 9] = [
        RestEndpoint::Klines1m,
        RestEndpoint::PremiumIndex,
        RestEndpoint::MarkPriceKlines1m,
        RestEndpoint::AggTrades,
        RestEndpoint::OpenInterest,
        RestEndpoint::OpenInterestHist5m,
        RestEndpoint::GlobalLongShortAccountRatio5m,
        RestEndpoint::TopLongShortPositionRatio5m,
        RestEndpoint::FundingRate,
    ];

    /// The 5m statistics endpoints (`/futures/data`, `period=5m`).
    pub const fn is_five_minute(self) -> bool {
        matches!(
            self,
            Self::OpenInterestHist5m
                | Self::GlobalLongShortAccountRatio5m
                | Self::TopLongShortPositionRatio5m
        )
    }

    pub const fn path(self) -> &'static str {
        match self {
            Self::Klines1m => "/fapi/v1/klines",
            Self::PremiumIndex => "/fapi/v1/premiumIndex",
            Self::MarkPriceKlines1m => "/fapi/v1/markPriceKlines",
            Self::AggTrades => "/fapi/v1/aggTrades",
            Self::OpenInterest => "/fapi/v1/openInterest",
            Self::OpenInterestHist5m => "/futures/data/openInterestHist",
            Self::GlobalLongShortAccountRatio5m => "/futures/data/globalLongShortAccountRatio",
            Self::TopLongShortPositionRatio5m => "/futures/data/topLongShortPositionRatio",
            Self::FundingRate => "/fapi/v1/fundingRate",
            Self::DepthSnapshot => "/fapi/v1/depth",
        }
    }

    /// Request weight for one symbol at the limits this module builds (Binance USDⓈ-M REST docs:
    /// klines / markPriceKlines `limit` < 100 = 1; premiumIndex with symbol = 1; aggTrades = 20
    /// (Arm A `market_data.py` "IP weight 20"); openInterest = 1). The `/futures/data` statistics and
    /// `fundingRate` are limited by their own IP counters ("1000 requests/5min"; fundingRate "shares
    /// 500/5min/IP rate limit with GET /fapi/v1/fundingInfo"), not by REQUEST_WEIGHT; they are
    /// counted as 1 here so the dry-run plan still prints a request rate. Depth snapshot = 20 at
    /// bootstrap size 1000; [`PublicRestRequest::weight`] provides smaller-size request costs.
    pub const fn weight(self) -> u32 {
        match self {
            Self::AggTrades | Self::DepthSnapshot => 20,
            Self::Klines1m
            | Self::PremiumIndex
            | Self::MarkPriceKlines1m
            | Self::OpenInterest
            | Self::OpenInterestHist5m
            | Self::GlobalLongShortAccountRatio5m
            | Self::TopLongShortPositionRatio5m
            | Self::FundingRate => 1,
        }
    }

    /// OBS-01 capability the endpoint observes; `None` for the long/short ratios (their stream R12
    /// has no OBS-01 capability, `crypto_scenario::evidence` module docs).
    pub const fn capability(self) -> Option<Capability> {
        match self {
            Self::Klines1m => Some(Capability::Ohlcv1m),
            Self::PremiumIndex | Self::MarkPriceKlines1m => Some(Capability::Mark),
            Self::AggTrades => Some(Capability::Trade),
            Self::OpenInterest | Self::OpenInterestHist5m => Some(Capability::OpenInterest),
            Self::FundingRate => Some(Capability::Funding),
            Self::DepthSnapshot => Some(Capability::OrderbookL2),
            Self::GlobalLongShortAccountRatio5m | Self::TopLongShortPositionRatio5m => None,
        }
    }
}

/// Registry row (§3-3) of each normalized payload family; `StreamId` values exist only for R1~R13.
pub(crate) fn registry_stream(id: &'static str) -> Result<StreamId, LiveError> {
    StreamId::from_registry(id).ok_or(LiveError::UnregisteredStream { id })
}

/// Tape event class (§5-5 class_rank) of a WS kind. aggTrade = `Book`: canon silent; trade prints
/// are microstructure flow read by the same queue arm as the book (R9 · R10 consumers).
pub const fn ws_event_class(kind: WsStreamKind) -> EventClass {
    match kind {
        WsStreamKind::BookTicker | WsStreamKind::Depth100ms | WsStreamKind::AggTrade => {
            EventClass::Book
        }
        WsStreamKind::MarkPrice1s => EventClass::Mark,
        WsStreamKind::Kline1m => EventClass::Bar,
    }
}

/// One public GET request. Built only by the constructors below.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PublicRestRequest {
    endpoint: RestEndpoint,
    symbol: Symbol,
    url: String,
    weight: u32,
}

impl PublicRestRequest {
    fn build(endpoint: RestEndpoint, symbol: Symbol, extra: &[(&str, String)]) -> Self {
        let mut url = format!(
            "{PUBLIC_REST_BASE}{}?symbol={}",
            endpoint.path(),
            symbol.binance_um_code()
        );
        for (key, value) in extra {
            url.push('&');
            url.push_str(key);
            url.push('=');
            url.push_str(value);
        }
        Self {
            endpoint,
            symbol,
            url,
            weight: endpoint.weight(),
        }
    }

    /// `klines?symbol=&interval=1m&limit=` (1 ≤ limit ≤ 1500).
    pub fn klines_1m(symbol: Symbol, limit: u16) -> Result<Self, LiveError> {
        Self::minute_klines(RestEndpoint::Klines1m, symbol, limit, None)
    }

    /// `markPriceKlines?symbol=&interval=1m&limit=` (1 ≤ limit ≤ 1500).
    pub fn mark_price_klines_1m(symbol: Symbol, limit: u16) -> Result<Self, LiveError> {
        Self::minute_klines(RestEndpoint::MarkPriceKlines1m, symbol, limit, None)
    }

    /// One closed, bounded [start, end) minute range; public GET only.
    pub fn closed_minutes(
        endpoint: RestEndpoint,
        symbol: Symbol,
        plan: crate::live::ingest::ClosedMinutePlan,
    ) -> Result<Self, LiveError> {
        plan.validate(plan.authorized_at)?;
        Self::minute_klines(endpoint, symbol, plan.limit, Some((plan.start, plan.end)))
    }

    fn minute_klines(
        endpoint: RestEndpoint,
        symbol: Symbol,
        limit: u16,
        range: Option<(crypto_domain::num::Ts, crypto_domain::num::Ts)>,
    ) -> Result<Self, LiveError> {
        if !matches!(
            endpoint,
            RestEndpoint::Klines1m | RestEndpoint::MarkPriceKlines1m
        ) {
            return Err(LiveError::frame("closed minutes require R1 or R3 endpoint"));
        }
        let mut extra = vec![
            ("interval", "1m".to_string()),
            ("limit", check_limit(limit, KLINES_MAX_LIMIT)?),
        ];
        if let Some((start, end)) = range {
            extra.push(("startTime", (start.0 / 1000).to_string()));
            extra.push(("endTime", (end.0 / 1000 - 1).to_string()));
        }
        let mut request = Self::build(endpoint, symbol, &extra);
        // USDⓈ-M kline/markPriceKline request weight follows the selected limit.
        request.weight = match limit {
            1..=99 => 1,
            100..=499 => 2,
            500..=1000 => 5,
            _ => 10,
        };
        Ok(request)
    }

    /// `premiumIndex?symbol=`.
    pub fn premium_index(symbol: Symbol) -> Self {
        Self::build(RestEndpoint::PremiumIndex, symbol, &[])
    }

    /// `openInterest?symbol=`.
    pub fn open_interest(symbol: Symbol) -> Self {
        Self::build(RestEndpoint::OpenInterest, symbol, &[])
    }

    /// `depth?symbol=&limit=` with one of the venue's seven supported sizes.
    /// This is demand-only; bootstrap and recovery choose 1000 levels (weight 20).
    pub fn depth_snapshot(symbol: Symbol, limit: u16) -> Result<Self, LiveError> {
        if !DEPTH_SNAPSHOT_LIMITS.contains(&limit) {
            return Err(LiveError::Policy {
                detail: format!(
                    "depth snapshot limit {limit} must be one of {DEPTH_SNAPSHOT_LIMITS:?}"
                ),
            });
        }
        let mut request = Self::build(
            RestEndpoint::DepthSnapshot,
            symbol,
            &[("limit", limit.to_string())],
        );
        request.weight = match limit {
            5 | 10 | 20 | 50 => 2,
            100 => 5,
            500 => 10,
            1000 => 20,
            _ => unreachable!("depth snapshot limit was validated"),
        };
        Ok(request)
    }

    /// A `/futures/data` 5m statistics request: `?symbol=&period=5m&limit=` (1 ≤ limit ≤ 500).
    pub fn futures_data_5m(
        endpoint: RestEndpoint,
        symbol: Symbol,
        limit: u16,
    ) -> Result<Self, LiveError> {
        if !endpoint.is_five_minute() {
            return Err(LiveError::Policy {
                detail: format!("{} is not a 5m statistics endpoint", endpoint.path()),
            });
        }
        let limit = check_limit(limit, FUTURES_DATA_MAX_LIMIT)?;
        Ok(Self::build(
            endpoint,
            symbol,
            &[("period", "5m".to_string()), ("limit", limit)],
        ))
    }

    /// `fundingRate?symbol=&limit=` (1 ≤ limit ≤ 1000).
    pub fn funding_rate(symbol: Symbol, limit: u16) -> Result<Self, LiveError> {
        let limit = check_limit(limit, FUNDING_RATE_MAX_LIMIT)?;
        Ok(Self::build(
            RestEndpoint::FundingRate,
            symbol,
            &[("limit", limit)],
        ))
    }

    /// `aggTrades?symbol=&limit=` plus `fromId=` when a cursor is known (1 ≤ limit ≤ 1000).
    pub fn agg_trades(symbol: Symbol, from_id: Option<u64>, limit: u16) -> Result<Self, LiveError> {
        let limit = check_limit(limit, AGG_TRADES_MAX_LIMIT)?;
        let mut extra = vec![("limit", limit)];
        if let Some(id) = from_id {
            extra.push(("fromId", id.to_string()));
        }
        Ok(Self::build(RestEndpoint::AggTrades, symbol, &extra))
    }

    pub fn endpoint(&self) -> RestEndpoint {
        self.endpoint
    }

    pub fn symbol(&self) -> Symbol {
        self.symbol
    }

    pub fn url(&self) -> &str {
        &self.url
    }

    /// Request weight at the chosen size; depth snapshot cost is size-dependent.
    pub const fn weight(&self) -> u32 {
        self.weight
    }
}

fn check_limit(limit: u16, max: u16) -> Result<String, LiveError> {
    if (1..=max).contains(&limit) {
        Ok(limit.to_string())
    } else {
        Err(LiveError::LimitOutOfRange { limit, max })
    }
}

/// One combined-stream subscription on `/public/stream` or `/market/stream` over
/// (core symbol × kind) pairs, all belonging to the same route.
/// (Binance "Websocket Market Streams": combined stream frames are `{"stream":…,"data":…}`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PublicWsSubscription {
    pairs: BTreeSet<(Symbol, WsStreamKind)>,
    route: WsRoute,
    url: String,
}

impl PublicWsSubscription {
    /// Refuses an empty set or mixed routes. Pairs are a set, so the same stream cannot be asked
    /// twice; separate subscriptions are required for the public and market routes.
    pub fn combined(pairs: BTreeSet<(Symbol, WsStreamKind)>) -> Result<Self, LiveError> {
        let route = pairs
            .first()
            .map(|(_, kind)| kind.route())
            .ok_or(LiveError::EmptySubscription)?;
        for (_, kind) in &pairs {
            let found = kind.route();
            if found != route {
                return Err(LiveError::MixedWsRoutes {
                    expected: route,
                    found,
                });
            }
        }
        let names: Vec<String> = pairs
            .iter()
            .map(|(symbol, kind)| stream_name(*symbol, *kind))
            .collect();
        let url = format!(
            "{PUBLIC_WS_BASE}{}?streams={}",
            route.stream_path(),
            names.join("/")
        );
        Ok(Self { pairs, route, url })
    }

    pub fn pairs(&self) -> &BTreeSet<(Symbol, WsStreamKind)> {
        &self.pairs
    }

    pub fn url(&self) -> &str {
        &self.url
    }

    pub const fn route(&self) -> WsRoute {
        self.route
    }

    /// The same path and query on the `https` origin, for the HTTP/1.1 upgrade request.
    pub fn handshake_url(&self) -> String {
        let tail = self.url.strip_prefix(PUBLIC_WS_BASE).unwrap_or_default();
        format!("{PUBLIC_WS_HANDSHAKE_BASE}{tail}")
    }
}

/// `btcusdt@bookTicker` (Binance lowercases the symbol in stream names).
pub fn stream_name(symbol: Symbol, kind: WsStreamKind) -> String {
    format!(
        "{}@{}",
        symbol.binance_um_code().to_ascii_lowercase(),
        kind.stream_suffix()
    )
}

/// Inverse of [`stream_name`]: the core symbol and kind a combined frame's `stream` label names,
/// `None` for any other label (a frame the subscription did not ask for is never guessed).
pub fn parse_stream_name(label: &str) -> Option<(Symbol, WsStreamKind)> {
    let (code, suffix) = label.split_once('@')?;
    let symbol = Symbol::from_binance_um_code(&code.to_ascii_uppercase()).ok()?;
    let kind = WsStreamKind::from_stream_suffix(suffix)?;
    Some((symbol, kind))
}
