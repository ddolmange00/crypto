//! Public market-data route contracts; no network connection is opened.
#![cfg(feature = "live")]

use std::collections::BTreeSet;
use std::error::Error;

use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};
use crypto_runtime::live::endpoint::{PUBLIC_WS_BASE, PublicWsSubscription, WsRoute, WsStreamKind};
use crypto_runtime::live::error::LiveError;

#[test]
fn every_kind_uses_the_required_real_url_and_upgrade_path() -> Result<(), Box<dyn Error>> {
    let cases = [
        (
            WsStreamKind::BookTicker,
            WsRoute::Public,
            "public",
            "bookTicker",
        ),
        (
            WsStreamKind::Depth100ms,
            WsRoute::Public,
            "public",
            "depth@100ms",
        ),
        (
            WsStreamKind::MarkPrice1s,
            WsRoute::Market,
            "market",
            "markPrice@1s",
        ),
        (WsStreamKind::Kline1m, WsRoute::Market, "market", "kline_1m"),
        (
            WsStreamKind::AggTrade,
            WsRoute::Market,
            "market",
            "aggTrade",
        ),
    ];
    assert_eq!(PUBLIC_WS_BASE, "wss://fstream.binance.com");
    assert_eq!(WsStreamKind::ALL.len(), cases.len());
    for (kind, route, path, suffix) in cases {
        let subscription = PublicWsSubscription::combined(BTreeSet::from([(Symbol::BTC, kind)]))?;
        assert_eq!(kind.route(), route);
        assert_eq!(subscription.route(), route);
        assert_eq!(
            subscription.url(),
            format!("wss://fstream.binance.com/{path}/stream?streams=btcusdt@{suffix}")
        );
        assert_eq!(
            subscription.handshake_url(),
            format!("https://fstream.binance.com/{path}/stream?streams=btcusdt@{suffix}")
        );
    }
    Ok(())
}

#[test]
fn each_route_combines_all_its_kinds_and_core_symbols() -> Result<(), Box<dyn Error>> {
    assert_eq!(WsRoute::ALL, [WsRoute::Public, WsRoute::Market]);
    for route in WsRoute::ALL {
        let pairs: BTreeSet<_> = CORE_SYMBOLS
            .into_iter()
            .flat_map(|symbol| {
                WsStreamKind::ALL
                    .into_iter()
                    .filter(move |kind| kind.route() == route)
                    .map(move |kind| (symbol, kind))
            })
            .collect();
        let expected_count = match route {
            WsRoute::Public => 10,
            WsRoute::Market => 15,
        };
        let subscription = PublicWsSubscription::combined(pairs.clone())?;
        assert_eq!(subscription.route(), route);
        assert_eq!(subscription.pairs(), &pairs);
        assert_eq!(subscription.pairs().len(), expected_count);
        assert_eq!(
            subscription.handshake_url(),
            subscription.url().replacen("wss://", "https://", 1)
        );
    }
    Ok(())
}

#[test]
fn mixed_routes_are_refused_with_the_conflicting_routes() {
    let pairs = BTreeSet::from([
        (Symbol::BTC, WsStreamKind::BookTicker),
        (Symbol::BTC, WsStreamKind::Kline1m),
    ]);
    assert!(matches!(
        PublicWsSubscription::combined(pairs),
        Err(LiveError::MixedWsRoutes {
            expected: WsRoute::Public,
            found: WsRoute::Market,
        })
    ));
    // Symbol ordering can make the market route the first route encountered.
    let pairs = BTreeSet::from([
        (Symbol::BTC, WsStreamKind::MarkPrice1s),
        (Symbol::ETH, WsStreamKind::Depth100ms),
    ]);
    assert!(matches!(
        PublicWsSubscription::combined(pairs),
        Err(LiveError::MixedWsRoutes {
            expected: WsRoute::Market,
            found: WsRoute::Public,
        })
    ));
}

#[test]
fn empty_subscription_is_still_refused() {
    assert!(matches!(
        PublicWsSubscription::combined(BTreeSet::new()),
        Err(LiveError::EmptySubscription)
    ));
}
