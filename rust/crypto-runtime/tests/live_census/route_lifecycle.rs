//! Route separation must retain input coverage and independent source continuity.
use super::*;
use crypto_runtime::live::endpoint::WsRoute;

fn reconnect(
    core: &mut RecorderCore,
    sink: &mut MemorySink,
    pairs: &[(Symbol, WsStreamKind)],
    ms: i64,
) -> TestResult {
    for route in WsRoute::ALL {
        let routed: BTreeSet<_> = pairs
            .iter()
            .copied()
            .filter(|(_, kind)| kind.route() == route)
            .collect();
        if routed.is_empty() {
            continue;
        }
        let epoch = core
            .ws_epoch(route)
            .unwrap_or(0)
            .checked_add(1)
            .ok_or("epoch overflow")?;
        core.apply_input(
            IngestInput::WsConnected {
                route,
                epoch,
                pairs: routed,
                at: at_ms(ms),
            },
            sink,
        )?;
    }
    Ok(())
}

fn depth(
    core: &mut RecorderCore,
    sink: &mut MemorySink,
    symbol: Symbol,
    id: u64,
    previous: u64,
    ms: i64,
) -> TestResult {
    let time = T0_MS + ms;
    let text = format!(
        r#"{{"stream":"{}@depth@100ms","data":{{"e":"depthUpdate","E":{time},"T":{time},"s":"{}","U":{id},"u":{id},"pu":{previous},"b":[["100.1","1"]],"a":[["100.2","2"]]}}}}"#,
        lower(symbol),
        code(symbol)
    );
    core.apply_input(
        IngestInput::WsFrame {
            route: WsRoute::Public,
            epoch: core.ws_epoch(WsRoute::Public).unwrap_or(0),
            delivery: crypto_runtime::live::transport::ws::WsDelivery {
                text,
                received_at: at_ms(ms + 1),
            },
        },
        sink,
    )?;
    Ok(())
}

#[test]
fn initial_routes_cover_all_core_inputs_once() -> TestResult {
    let mut core = RecorderCore::new(LivePolicy::initial(), RecorderPolicy::initial(), at_ms(0));
    let tick = core.evaluate(at_ms(0), &mut MemorySink::default())?;
    assert_eq!(tick.subscriptions.len(), 2);
    let mut seen = BTreeSet::new();
    for plan in tick.subscriptions {
        assert_eq!(
            plan.pairs().len(),
            if plan.route() == WsRoute::Public {
                10
            } else {
                15
            }
        );
        for (symbol, kind) in plan.pairs() {
            assert_eq!(kind.route(), plan.route());
            assert!(seen.insert((*symbol, *kind)));
        }
    }
    let expected: BTreeSet<_> = CORE_SYMBOLS
        .into_iter()
        .flat_map(|symbol| {
            WsStreamKind::ALL
                .into_iter()
                .map(move |kind| (symbol, kind))
        })
        .collect();
    assert_eq!(seen, expected);
    Ok(())
}

#[test]
fn reconnect_only_resets_its_own_depth_symbols() -> TestResult {
    let mut core = RecorderCore::new(LivePolicy::initial(), RecorderPolicy::initial(), at_ms(0));
    let mut sink = MemorySink::default();
    depth(&mut core, &mut sink, Symbol::BTC, 100, 99, 10)?;
    depth(&mut core, &mut sink, Symbol::ETH, 200, 199, 20)?;
    reconnect(
        &mut core,
        &mut sink,
        &[(Symbol::BTC, WsStreamKind::MarkPrice1s)],
        30,
    )?;
    depth(&mut core, &mut sink, Symbol::BTC, 101, 99, 40)?;
    assert_eq!(
        core.counters().depth_gaps,
        1,
        "market reconnect cannot conceal public gap"
    );
    reconnect(
        &mut core,
        &mut sink,
        &[(Symbol::BTC, WsStreamKind::Depth100ms)],
        50,
    )?;
    depth(&mut core, &mut sink, Symbol::BTC, 105, 104, 60)?;
    assert_eq!(
        core.counters().depth_gaps,
        1,
        "reconnected depth starts a new cursor"
    );
    depth(&mut core, &mut sink, Symbol::ETH, 201, 199, 70)?;
    assert_eq!(
        core.counters().depth_gaps,
        2,
        "BTC reconnect cannot conceal ETH gap"
    );
    Ok(())
}

#[test]
fn reconnect_of_one_route_does_not_extend_the_other_silence_window() -> TestResult {
    for reconnect_route in WsRoute::ALL {
        let mut core =
            RecorderCore::new(LivePolicy::initial(), RecorderPolicy::initial(), at_ms(0));
        let mut sink = MemorySink::default();
        let all: Vec<_> = CORE_SYMBOLS
            .into_iter()
            .flat_map(|symbol| {
                WsStreamKind::ALL
                    .into_iter()
                    .map(move |kind| (symbol, kind))
            })
            .collect();
        reconnect(&mut core, &mut sink, &all, 0)?;
        let only_route: Vec<_> = all
            .into_iter()
            .filter(|(_, kind)| kind.route() == reconnect_route)
            .collect();
        reconnect(&mut core, &mut sink, &only_route, 290_000)?;
        let tick = core.evaluate(at_ms(300_000), &mut sink)?;
        let other_kinds: Vec<_> = WsStreamKind::ALL
            .into_iter()
            .filter(|kind| kind.route() != reconnect_route)
            .collect();
        assert!(
            other_kinds
                .iter()
                .all(|kind| core.dropped_ws_kinds().contains(kind))
        );
        assert!(
            tick.subscriptions
                .iter()
                .all(|p| p.route() == reconnect_route)
        );
        for (symbol, kind) in only_route {
            assert_ne!(
                core.census().state(CensusKey {
                    symbol,
                    source: CensusSource::Ws(kind)
                }),
                CapabilityState::Ready
            );
        }
    }
    Ok(())
}
