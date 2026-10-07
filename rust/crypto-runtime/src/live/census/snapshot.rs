//! Exact census hysteresis owner state; elapsed transitions remain native operations.
use super::super::error::LiveError;
use super::*;
use crypto_domain::{
    ids::{Digest32, canonical_digest},
    snapshot::SnapshotLimits,
};
use serde::{Deserialize, Serialize};
const SCHEMA: &str = "crypto.v3.CapabilityCensusSnapshot.v1";
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CensusEntrySnapshot {
    pub symbol: Symbol,
    pub source: CensusSourceSnapshot,
    pub state: CapabilityState,
    pub origin: CapabilityState,
    pub watched_since: Ts,
    pub last_frame_at: Option<Ts>,
    pub recovering_since: Option<Ts>,
    pub deliveries: u64,
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CapabilityCensusSnapshot {
    pub schema: String,
    pub policy_digest: Digest32,
    pub entries: Vec<CensusEntrySnapshot>,
}
fn policy_digest(policy: &LivePolicy) -> Result<Digest32, LiveError> {
    Ok(canonical_digest(
        "crypto.v3.CensusPolicy.v1",
        &(
            (
                policy.transport.ws_connect_timeout,
                policy.transport.ws_idle_timeout,
                policy.transport.rest_timeout,
                policy.transport.reconnect_backoff_start,
                policy.transport.reconnect_backoff_cap,
                policy.transport.rate_limit_fallback_wait,
                policy.transport.rate_limit_max_wait,
                policy.transport.channel_capacity,
            ),
            (
                policy.census.stale_interval_multiple,
                policy.census.silence_floor,
                policy.census.recover_hold,
                policy.census.evaluate_every,
            ),
            (
                policy.rest_poll.premium_index_every,
                policy.rest_poll.one_minute_every,
                policy.rest_poll.one_minute_offset,
                policy.rest_poll.one_minute_limit,
                policy.rest_poll.agg_trades_every,
                policy.rest_poll.agg_trades_limit,
                policy.rest_poll.agg_trades_max_pages,
                policy.rest_poll.open_interest_every,
                policy.rest_poll.five_minute_offset,
                policy.rest_poll.five_minute_limit,
                policy.rest_poll.funding_rate_limit,
                policy.rest_poll.hyperliquid_every,
            ),
        ),
    )?)
}
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum CensusSourceSnapshot {
    WsBookTicker,
    WsDepth100ms,
    WsMarkPrice1s,
    WsKline1m,
    WsAggTrade,
    RestKlines1m,
    RestPremiumIndex,
    RestMarkPriceKlines1m,
    RestAggTrades,
    RestOpenInterest,
    RestOpenInterestHist5m,
    RestGlobalLongShortAccountRatio5m,
    RestTopLongShortPositionRatio5m,
    RestFundingRate,
    RestDepthSnapshot,
    HyperliquidMetaAndAssetCtxs,
}
impl CensusSourceSnapshot {
    pub(crate) fn capture(source: CensusSource) -> Self {
        match source {
            CensusSource::Ws(WsStreamKind::BookTicker) => Self::WsBookTicker,
            CensusSource::Ws(WsStreamKind::Depth100ms) => Self::WsDepth100ms,
            CensusSource::Ws(WsStreamKind::MarkPrice1s) => Self::WsMarkPrice1s,
            CensusSource::Ws(WsStreamKind::Kline1m) => Self::WsKline1m,
            CensusSource::Ws(WsStreamKind::AggTrade) => Self::WsAggTrade,
            CensusSource::Rest(RestEndpoint::Klines1m) => Self::RestKlines1m,
            CensusSource::Rest(RestEndpoint::PremiumIndex) => Self::RestPremiumIndex,
            CensusSource::Rest(RestEndpoint::MarkPriceKlines1m) => Self::RestMarkPriceKlines1m,
            CensusSource::Rest(RestEndpoint::AggTrades) => Self::RestAggTrades,
            CensusSource::Rest(RestEndpoint::OpenInterest) => Self::RestOpenInterest,
            CensusSource::Rest(RestEndpoint::OpenInterestHist5m) => Self::RestOpenInterestHist5m,
            CensusSource::Rest(RestEndpoint::GlobalLongShortAccountRatio5m) => {
                Self::RestGlobalLongShortAccountRatio5m
            }
            CensusSource::Rest(RestEndpoint::TopLongShortPositionRatio5m) => {
                Self::RestTopLongShortPositionRatio5m
            }
            CensusSource::Rest(RestEndpoint::FundingRate) => Self::RestFundingRate,
            CensusSource::Rest(RestEndpoint::DepthSnapshot) => Self::RestDepthSnapshot,
            CensusSource::Hyperliquid(HlInfoType::MetaAndAssetCtxs) => {
                Self::HyperliquidMetaAndAssetCtxs
            }
        }
    }
    pub(crate) fn restore(self) -> CensusSource {
        match self {
            Self::WsBookTicker => CensusSource::Ws(WsStreamKind::BookTicker),
            Self::WsDepth100ms => CensusSource::Ws(WsStreamKind::Depth100ms),
            Self::WsMarkPrice1s => CensusSource::Ws(WsStreamKind::MarkPrice1s),
            Self::WsKline1m => CensusSource::Ws(WsStreamKind::Kline1m),
            Self::WsAggTrade => CensusSource::Ws(WsStreamKind::AggTrade),
            Self::RestKlines1m => CensusSource::Rest(RestEndpoint::Klines1m),
            Self::RestPremiumIndex => CensusSource::Rest(RestEndpoint::PremiumIndex),
            Self::RestMarkPriceKlines1m => CensusSource::Rest(RestEndpoint::MarkPriceKlines1m),
            Self::RestAggTrades => CensusSource::Rest(RestEndpoint::AggTrades),
            Self::RestOpenInterest => CensusSource::Rest(RestEndpoint::OpenInterest),
            Self::RestOpenInterestHist5m => CensusSource::Rest(RestEndpoint::OpenInterestHist5m),
            Self::RestGlobalLongShortAccountRatio5m => {
                CensusSource::Rest(RestEndpoint::GlobalLongShortAccountRatio5m)
            }
            Self::RestTopLongShortPositionRatio5m => {
                CensusSource::Rest(RestEndpoint::TopLongShortPositionRatio5m)
            }
            Self::RestFundingRate => CensusSource::Rest(RestEndpoint::FundingRate),
            Self::RestDepthSnapshot => CensusSource::Rest(RestEndpoint::DepthSnapshot),
            Self::HyperliquidMetaAndAssetCtxs => {
                CensusSource::Hyperliquid(HlInfoType::MetaAndAssetCtxs)
            }
        }
    }
}
impl CapabilityCensus {
    pub fn capture_snapshot(&self) -> Result<CapabilityCensusSnapshot, LiveError> {
        Ok(CapabilityCensusSnapshot {
            schema: SCHEMA.into(),
            policy_digest: policy_digest(&self.policy)?,
            entries: self
                .entries
                .iter()
                .map(|(k, e)| CensusEntrySnapshot {
                    symbol: k.symbol,
                    source: CensusSourceSnapshot::capture(k.source),
                    state: e.state,
                    origin: e.origin,
                    watched_since: e.watched_since,
                    last_frame_at: e.last_frame_at,
                    recovering_since: e.recovering_since,
                    deliveries: e.deliveries,
                })
                .collect(),
        })
    }
    pub fn restore_snapshot_checked(
        s: CapabilityCensusSnapshot,
        cutoff: Ts,
        expected: &LivePolicy,
        limits: SnapshotLimits,
    ) -> Result<Self, LiveError> {
        expected.validate()?;
        if s.schema != SCHEMA
            || s.schema.len() > limits.max_string_bytes
            || s.policy_digest != policy_digest(expected)?
            || s.entries.len() > limits.max_entries
        {
            return Err(LiveError::frame(
                "census snapshot schema/policy/budget differs",
            ));
        }
        let mut entries = BTreeMap::new();
        let mut previous = None;
        for e in s.entries {
            let key = CensusKey {
                symbol: e.symbol,
                source: e.source.restore(),
            };
            let valid_state = matches!(
                e.state,
                CapabilityState::Ready
                    | CapabilityState::Stale
                    | CapabilityState::Missing
                    | CapabilityState::Gapped
                    | CapabilityState::Recovering
            );
            let valid_origin = matches!(
                e.origin,
                CapabilityState::Missing | CapabilityState::Stale | CapabilityState::Gapped
            );
            if previous.is_some_and(|p| p >= key)
                || !valid_state
                || !valid_origin
                || e.watched_since > cutoff
                || e.last_frame_at.is_some_and(|t| t > cutoff)
                || e.recovering_since.is_some_and(|t| t > cutoff)
                || (e.deliveries == 0) != e.last_frame_at.is_none()
                || (e.state == CapabilityState::Recovering) != e.recovering_since.is_some()
                || (matches!(
                    e.state,
                    CapabilityState::Ready | CapabilityState::Stale | CapabilityState::Recovering
                ) && e.last_frame_at.is_none())
            {
                return Err(LiveError::frame(
                    "census snapshot entry/order/time/deliveries differs",
                ));
            }
            previous = Some(key);
            entries.insert(
                key,
                Entry {
                    state: e.state,
                    origin: e.origin,
                    watched_since: e.watched_since,
                    last_frame_at: e.last_frame_at,
                    recovering_since: e.recovering_since,
                    deliveries: e.deliveries,
                },
            );
        }
        Ok(Self {
            policy: expected.clone(),
            entries,
        })
    }
}
