//! Which source serves each capability, and what the next WebSocket subscription asks for.
//!
//! Candidate order per capability:
//! - MARK = the mark chain S1 WS `markPrice@1s` → S2 REST `premiumIndex` → S3 REST
//!   `markPriceKlines` → S4 REST `klines` last 1m (ARCHITECTURE §3-3 S-12, STRATEGY EXEC-01 §5).
//! - OHLCV_1M = REST `klines` first: R1 names "라이브 Binance USDⓈ-M klines REST" as the source of
//!   confirmed bars; WS `kline_1m` is a second source.
//! - TRADE = REST `aggTrades` first (R9 "aggTrades 라이브 REST"); WS `aggTrade` second.
//! - FUNDING / BASIS = REST `premiumIndex` (R4 `lastFundingRate`, R6 basis), then WS `markPrice@1s`.
//! - BOOK_TICKER = WS `bookTicker`, ORDERBOOK_L2 = WS `depth@100ms`, OPEN_INTEREST = REST
//!   `openInterest` (single sources).
//!
//! REST pollers run whatever the WS state is (they are the canonical source of R1 · R3 S3 · R4 ·
//! R5 · R6 · R9), so a WS kind that is MISSING on this host is served by REST without a switch;
//! [`plan_ws_subscriptions`] stops asking for silent kinds within their routed public feeds.
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::capability::{Capability, CapabilityMask, MaskState};
use crypto_domain::num::Ts;
use crypto_domain::shadow::MarkSource;
use crypto_domain::symbol::Symbol;

use super::census::{CapabilityCensus, CensusKey, CensusSource};
use super::endpoint::{PublicWsSubscription, RestEndpoint, WsRoute, WsStreamKind};
use super::error::LiveError;

/// Capabilities this ingest observes.
pub const ALL_CAPABILITIES: [Capability; 8] = [
    Capability::Ohlcv1m,
    Capability::Mark,
    Capability::Funding,
    Capability::Basis,
    Capability::OpenInterest,
    Capability::Trade,
    Capability::BookTicker,
    Capability::OrderbookL2,
];

/// Candidate sources of `capability` in preference order (module doc); empty for a capability
/// this ingest does not observe.
pub fn capability_candidates(capability: Capability) -> &'static [CensusSource] {
    use CensusSource::{Rest, Ws};
    match capability {
        Capability::Mark => &[
            Ws(WsStreamKind::MarkPrice1s),
            Rest(RestEndpoint::PremiumIndex),
            Rest(RestEndpoint::MarkPriceKlines1m),
            Rest(RestEndpoint::Klines1m),
        ],
        Capability::Ohlcv1m => &[Rest(RestEndpoint::Klines1m), Ws(WsStreamKind::Kline1m)],
        Capability::Trade => &[Rest(RestEndpoint::AggTrades), Ws(WsStreamKind::AggTrade)],
        Capability::Funding | Capability::Basis => &[
            Rest(RestEndpoint::PremiumIndex),
            Ws(WsStreamKind::MarkPrice1s),
        ],
        Capability::BookTicker => &[Ws(WsStreamKind::BookTicker)],
        Capability::OrderbookL2 => &[Ws(WsStreamKind::Depth100ms)],
        Capability::OpenInterest => &[Rest(RestEndpoint::OpenInterest)],
        _ => &[],
    }
}

/// The first READY candidate of `capability` for `symbol`, `None` when none is READY.
pub fn resolve_capability_source(
    census: &CapabilityCensus,
    symbol: Symbol,
    capability: Capability,
) -> Option<CensusSource> {
    capability_candidates(capability)
        .iter()
        .copied()
        .find(|source| {
            census.mask_state(CensusKey {
                symbol,
                source: *source,
            }) == MaskState::Ready
        })
}

/// Mark source tag (STRATEGY EXEC-01 §5 `mark_source`) of the source serving MARK.
pub fn mark_source_tag(source: CensusSource) -> Option<MarkSource> {
    match source {
        CensusSource::Ws(WsStreamKind::MarkPrice1s) => Some(MarkSource::MarkWs),
        CensusSource::Rest(RestEndpoint::PremiumIndex) => Some(MarkSource::MarkSampled),
        CensusSource::Rest(RestEndpoint::MarkPriceKlines1m) => Some(MarkSource::MarkOfficial),
        CensusSource::Rest(RestEndpoint::Klines1m) => Some(MarkSource::Last1m),
        _ => None,
    }
}

/// Per-symbol capability mask: READY when a candidate is READY, otherwise the best candidate mask
/// (DEGRADED before MISSING); a capability without candidates is left out (consumers read MISSING).
pub fn build_capability_masks(census: &CapabilityCensus) -> BTreeMap<Symbol, CapabilityMask> {
    let mut out = BTreeMap::new();
    for symbol in crypto_domain::symbol::CORE_SYMBOLS {
        let mut mask = CapabilityMask::default();
        for capability in ALL_CAPABILITIES {
            let best = capability_candidates(capability)
                .iter()
                .map(|source| {
                    census.mask_state(CensusKey {
                        symbol,
                        source: *source,
                    })
                })
                .min();
            if let Some(state) = best {
                mask.entries.insert(capability, state);
            }
        }
        out.insert(symbol, mask);
    }
    out
}

/// Next subscriptions, separated by Binance public/market route: every WS kind except those silent on every symbol
/// for their silence window ([`CapabilityCensus::is_ws_kind_silent`]). The drop lasts for the
/// process only — a restart asks for everything again (Arm A "never durable"). Empty when
/// every kind is dropped.
pub fn plan_ws_subscriptions(
    census: &CapabilityCensus,
    symbols: &[Symbol],
    now: Ts,
    dropped: &mut BTreeSet<WsStreamKind>,
) -> Result<Vec<PublicWsSubscription>, LiveError> {
    for kind in WsStreamKind::ALL {
        if census.is_ws_kind_silent(kind, symbols, now) {
            dropped.insert(kind);
        }
    }
    let mut subscriptions = Vec::new();
    for route in WsRoute::ALL {
        let pairs = symbols
            .iter()
            .flat_map(|symbol| {
                WsStreamKind::ALL
                    .into_iter()
                    .filter(|kind| kind.route() == route && !dropped.contains(kind))
                    .map(move |kind| (*symbol, kind))
            })
            .collect::<BTreeSet<_>>();
        if !pairs.is_empty() {
            subscriptions.push(PublicWsSubscription::combined(pairs)?);
        }
    }
    Ok(subscriptions)
}
