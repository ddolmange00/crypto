//! Numbers of the public ingest: transport timeouts, reconnect backoff, census cadences and
//! hysteresis, REST poll cadences. Every value is `# unverified initial` (I34 measures and locks
//! them) and names its source; where the canon and Arm A are silent the field says so.
use crypto_domain::num::Dur;

use super::census::CensusSource;
use super::endpoint::{
    AGG_TRADES_MAX_LIMIT, FUNDING_RATE_MAX_LIMIT, FUTURES_DATA_MAX_LIMIT, KLINES_MAX_LIMIT,
    RestEndpoint, WsStreamKind,
};
use super::error::LiveError;

/// Transport numbers.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TransportPolicy {
    /// WebSocket connect + upgrade deadline. `# unverified initial` 10 s = the `websockets`
    /// library `connect(open_timeout=10)` default the Arm A collector runs with
    /// (`market_data/sources/binance_streams.py:969`, no `open_timeout` override).
    pub ws_connect_timeout: Dur,
    /// A socket that yields no frame (data, ping or close) for this long is dead → reconnect.
    /// `# unverified initial` 60 s = Arm A `ping_timeout=60` (`binance_streams.py:974`, "20s proved
    /// over-sensitive on this host").
    pub ws_idle_timeout: Dur,
    /// Whole REST request deadline. `# unverified initial` 8 s = Arm A
    /// `urllib_transport.py:57` `DEFAULT_TIMEOUT_SECONDS`.
    pub rest_timeout: Dur,
    /// First reconnect delay. `# unverified initial` 1 s = Arm A `_RECONNECT_BACKOFF_START`
    /// (`binance_streams.py:244`).
    pub reconnect_backoff_start: Dur,
    /// Reconnect delay ceiling (delay doubles up to it). `# unverified initial` 60 s = Arm A
    /// `_RECONNECT_BACKOFF_CAP` (`binance_streams.py:245`).
    pub reconnect_backoff_cap: Dur,
    /// Wait after HTTP 429/418 without a parseable `Retry-After`. `# unverified initial` 60 s =
    /// Arm A `DEPTH_RESNAPSHOT_COOLDOWN_FALLBACK_SECONDS` (`binance_streams.py:236`, the same cap
    /// `CooldownRetryPolicy` bounds its backoff with).
    pub rate_limit_fallback_wait: Dur,
    /// Ceiling on a `Retry-After` wait; a larger header value is treated as this. `# unverified
    /// initial` 3 days = the longest IP ban Binance USDⓈ-M "General Info · Limits" documents for
    /// HTTP 418 ("scale in duration for repeat offenders, from 2 minutes to 3 days"). A lower cap
    /// would resume requests inside a documented ban, which the venue answers by extending it.
    pub rate_limit_max_wait: Dur,
    /// Frames buffered between the receive tasks and the single dequeue loop; a full channel makes
    /// the receiver wait (backpressure, nothing dropped). `# unverified initial` 4096: canon and
    /// Arm A silent; a sizing guess, not a measurement — depth@100ms alone is 5 symbols × 10
    /// frames/s = 50 frames/s, so 4096 holds over a minute of it plus bookTicker bursts. The C80-11
    /// run measures the real flow.
    pub channel_capacity: usize,
}

/// Capability census numbers (STRATEGY §3 OBS-01 states; ARCHITECTURE §6-1 capability transitions).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CensusPolicy {
    /// READY → STALE after `stale_interval_multiple × max_publication_interval` without a frame;
    /// RECOVERING restarts on such a gap. `# unverified initial` 2 = Arm A
    /// `_SILENT_STREAM_INTERVAL_MULTIPLE` ("a lane that missed the NEXT one too is mute",
    /// `binance_streams.py:153`).
    pub stale_interval_multiple: i64,
    /// A source silent this long (and at least `stale_interval_multiple` intervals) is MISSING;
    /// a WS kind silent this long on every symbol since its subscription is dropped from the next
    /// subscription (REST stays its SSOT). `# unverified initial` 300 s = Arm A
    /// `SILENT_STREAM_OBSERVATION_FLOOR_SECONDS` (`binance_streams.py:150`; host probes saw 0 frames
    /// in 8 s on the mute kinds).
    pub silence_floor: Dur,
    /// Frames must stay continuous (no gap beyond the stale bound) this long before RECOVERING →
    /// READY. `# unverified initial` 60 s = design `08_data_lifecycle.md` §4 "READY 복귀 = 연속 정상
    /// 60초", the same 60 s as STRATEGY EXEC-01 `ProtectionSourceChanged` hysteresis.
    pub recover_hold: Dur,
    /// Cadence of time-driven census evaluation and subscription planning. `# unverified initial`
    /// 1 s = Arm A `_WATCH_INTERVAL_SECONDS` (`binance_streams.py:243`).
    pub evaluate_every: Dur,
}

/// REST poll cadences and page sizes.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RestPollPolicy {
    /// premiumIndex per symbol. `# unverified initial` 5 s = ARCHITECTURE §3-3 mark chain S2
    /// ("REST premiumIndex 5초 폴링").
    pub premium_index_every: Dur,
    /// klines / markPriceKlines per symbol: once per 1m bar (R1 · R3 are 1m series).
    pub one_minute_every: Dur,
    /// Poll offset after each 1m boundary so the just-closed bar is served final. 8 s = the
    /// measured close lag (2026-10-07, `fapi/v1/klines` BTC·XRP, 10 boundaries: the just-closed
    /// row changed up to +6 s, never from +7 s) + 1 s, so the first admitted value is final (an
    /// earlier +1 s poll admitted a forming value whose final row then tripped "confirmed bar
    /// correction requires reconstruction", resident 2026-10-07 12:45); the resident barrier
    /// (`LIVE_BARRIER`, 12 s) still closes after it.
    pub one_minute_offset: Dur,
    /// `limit` of the per-bar klines / markPriceKlines request: the closed bar and the forming
    /// one (the forming row is dropped, LOOKAHEAD 0). 2 keeps the request at weight 1.
    pub one_minute_limit: u16,
    /// Maximum rows in a startup range request. Endpoint maximum; the input owner further
    /// constrains each window by its existing pending/byte/identity budgets.
    pub one_minute_catchup_limit: u16,
    /// aggTrades per symbol with a `fromId` cursor. `# unverified initial` 10 s: canon silent;
    /// 5 symbols × 6 polls/min × weight 20 = 600 weight/min, a quarter of the 2400/min
    /// REQUEST_WEIGHT limit Binance USDⓈ-M publishes in `exchangeInfo.rateLimits`.
    pub agg_trades_every: Dur,
    /// aggTrades page size = the endpoint maximum (Arm A `AGG_TRADES_MAX_LIMIT`).
    pub agg_trades_limit: u16,
    /// Extra pages fetched in one poll while pages come back full (catch-up bound per poll).
    /// `# unverified initial` 5: canon silent; bounds one poll to 5 × weight 20.
    pub agg_trades_max_pages: u16,
    /// openInterest per symbol: R5 "1m 샘플".
    pub open_interest_every: Dur,
    /// Poll offset after each 5m boundary for the `/futures/data` snapshots and fundingRate.
    /// `# unverified initial` 30 s: the snapshot labelled T appeared 5~70 s after T (own measurement
    /// 2026-09-27, `crypto_etl.lake_context_rows` PUBLISH_LAGS); a snapshot missed at +30 s is
    /// served by the next poll (the page covers several periods).
    pub five_minute_offset: Dur,
    /// `limit` of the 5m statistics requests: 3 periods = 15 min, so two missed polls lose nothing.
    /// `# unverified initial`.
    pub five_minute_limit: u16,
    /// `limit` of the fundingRate request: 3 settlements (the oldest gives the next one's
    /// interval). `# unverified initial`.
    pub funding_rate_limit: u16,
    /// Hyperliquid `metaAndAssetCtxs` cadence. `# unverified initial` 60 s = R5 / R6 "1m 샘플" cadence;
    /// weight 20 of the 1200/min IP budget (Hyperliquid docs "Rate limits and user limits").
    pub hyperliquid_every: Dur,
}

/// Every number of the public ingest.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LivePolicy {
    pub transport: TransportPolicy,
    pub census: CensusPolicy,
    pub rest_poll: RestPollPolicy,
}

impl LivePolicy {
    /// The initial values documented on each field.
    pub fn initial() -> LivePolicy {
        LivePolicy {
            transport: TransportPolicy {
                ws_connect_timeout: Dur(10 * Dur::SECOND.0),
                ws_idle_timeout: Dur(60 * Dur::SECOND.0),
                rest_timeout: Dur(8 * Dur::SECOND.0),
                reconnect_backoff_start: Dur::SECOND,
                reconnect_backoff_cap: Dur(60 * Dur::SECOND.0),
                rate_limit_fallback_wait: Dur(60 * Dur::SECOND.0),
                rate_limit_max_wait: Dur(3 * Dur::DAY.0),
                channel_capacity: 4096,
            },
            census: CensusPolicy {
                stale_interval_multiple: 2,
                silence_floor: Dur(300 * Dur::SECOND.0),
                recover_hold: Dur(60 * Dur::SECOND.0),
                evaluate_every: Dur::SECOND,
            },
            rest_poll: RestPollPolicy {
                premium_index_every: Dur(5 * Dur::SECOND.0),
                one_minute_every: Dur::MINUTE,
                one_minute_offset: Dur(8 * Dur::SECOND.0),
                one_minute_limit: 2,
                one_minute_catchup_limit: KLINES_MAX_LIMIT,
                agg_trades_every: Dur(10 * Dur::SECOND.0),
                agg_trades_limit: 1000,
                agg_trades_max_pages: 5,
                open_interest_every: Dur::MINUTE,
                five_minute_offset: Dur(30 * Dur::SECOND.0),
                five_minute_limit: 3,
                funding_rate_limit: 3,
                hyperliquid_every: Dur::MINUTE,
            },
        }
    }

    /// Refuses a non-positive duration, a backoff ceiling below its start, a rate-limit ceiling
    /// below the fallback wait, a zero channel, a REST `limit` outside its endpoint bounds or zero
    /// catch-up pages.
    pub fn validate(&self) -> Result<(), LiveError> {
        let t = &self.transport;
        let c = &self.census;
        let r = &self.rest_poll;
        let durations = [
            t.ws_connect_timeout,
            t.ws_idle_timeout,
            t.rest_timeout,
            t.reconnect_backoff_start,
            t.rate_limit_fallback_wait,
            t.rate_limit_max_wait,
            c.silence_floor,
            c.recover_hold,
            c.evaluate_every,
            r.premium_index_every,
            r.one_minute_every,
            r.agg_trades_every,
            r.open_interest_every,
            r.hyperliquid_every,
        ];
        let checks = [
            (durations.iter().all(|d| d.0 > 0), "durations > 0"),
            (
                t.reconnect_backoff_cap >= t.reconnect_backoff_start,
                "backoff cap >= start",
            ),
            (t.channel_capacity > 0, "channel_capacity > 0"),
            (c.stale_interval_multiple > 0, "stale_interval_multiple > 0"),
            (r.one_minute_offset.0 >= 0, "one_minute_offset >= 0"),
            (
                t.rate_limit_max_wait >= t.rate_limit_fallback_wait,
                "rate_limit_max_wait >= rate_limit_fallback_wait",
            ),
            (
                (1..=KLINES_MAX_LIMIT).contains(&r.one_minute_limit),
                "one_minute_limit in 1..=1500 (klines / markPriceKlines max)",
            ),
            (
                (1..=KLINES_MAX_LIMIT).contains(&r.one_minute_catchup_limit),
                "one_minute_catchup_limit in 1..=1500",
            ),
            (
                (1..=AGG_TRADES_MAX_LIMIT).contains(&r.agg_trades_limit),
                "agg_trades_limit in 1..=1000 (aggTrades max)",
            ),
            (r.agg_trades_max_pages > 0, "agg_trades_max_pages > 0"),
            (
                (0..Dur::MINUTE.0 * 5).contains(&r.five_minute_offset.0),
                "five_minute_offset in [0, 5m)",
            ),
            (
                (1..=FUTURES_DATA_MAX_LIMIT).contains(&r.five_minute_limit),
                "five_minute_limit in 1..=500 (/futures/data max)",
            ),
            (
                (2..=FUNDING_RATE_MAX_LIMIT).contains(&r.funding_rate_limit),
                "funding_rate_limit in 2..=1000 (an interval needs two settlements)",
            ),
        ];
        match checks.iter().find(|(ok, _)| !ok) {
            Some((_, rule)) => Err(LiveError::Policy {
                detail: (*rule).to_string(),
            }),
            None => Ok(()),
        }
    }

    /// Longest interval a healthy source goes without a frame. WS kinds: the venue's push cadence
    /// (Arm A `_STREAM_MAX_PUBLICATION_INTERVAL_SECONDS`, `binance_streams.py:139`: markPrice@1s
    /// 1 s, depth@100ms 1 s, bookTicker 60 s "a core symbol's touch cannot go a full minute
    /// without moving", kline_1m 60 s). aggTrade: canon and Arm A silent; event driven like
    /// bookTicker, so the same 60 s bound. REST sources: their own poll cadence, or the transport
    /// deadline for demand-only snapshot responses (no periodic census lane is started).
    pub fn max_publication_interval(&self, source: CensusSource) -> Dur {
        match source {
            CensusSource::Ws(WsStreamKind::MarkPrice1s | WsStreamKind::Depth100ms) => Dur::SECOND,
            CensusSource::Ws(
                WsStreamKind::BookTicker | WsStreamKind::Kline1m | WsStreamKind::AggTrade,
            ) => Dur::MINUTE,
            CensusSource::Rest(RestEndpoint::DepthSnapshot) => self.transport.rest_timeout,
            CensusSource::Rest(endpoint) => self
                .poll_every(endpoint)
                .unwrap_or(self.transport.rest_timeout),
            CensusSource::Hyperliquid(_) => self.rest_poll.hyperliquid_every,
        }
    }

    /// Poll cadence of a REST endpoint, or `None` for demand-only depth synchronization.
    pub fn poll_every(&self, endpoint: RestEndpoint) -> Option<Dur> {
        let r = &self.rest_poll;
        Some(match endpoint {
            RestEndpoint::PremiumIndex => r.premium_index_every,
            RestEndpoint::Klines1m | RestEndpoint::MarkPriceKlines1m => r.one_minute_every,
            RestEndpoint::AggTrades => r.agg_trades_every,
            RestEndpoint::OpenInterest => r.open_interest_every,
            RestEndpoint::OpenInterestHist5m
            | RestEndpoint::GlobalLongShortAccountRatio5m
            | RestEndpoint::TopLongShortPositionRatio5m
            | RestEndpoint::FundingRate => Dur(5 * Dur::MINUTE.0),
            RestEndpoint::DepthSnapshot => return None,
        })
    }

    /// READY → STALE bound of a source.
    pub fn stale_after(&self, source: CensusSource) -> Dur {
        let interval = self.max_publication_interval(source).0;
        Dur(interval.saturating_mul(self.census.stale_interval_multiple))
    }

    /// MISSING bound of a source: `max(silence_floor, stale bound)`.
    pub fn silence_window(&self, source: CensusSource) -> Dur {
        self.census.silence_floor.max(self.stale_after(source))
    }
}
