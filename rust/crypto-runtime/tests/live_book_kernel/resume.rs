//! Pure restored owner restart, without clients, sockets or durable-authentication claims.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::live::recorder::core::RecorderCoreSnapshot;
fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 100_000,
        max_string_bytes: 100_000,
    }
}
fn live() -> LivePolicy {
    let mut p = LivePolicy::initial();
    p.census.recover_hold = Dur(1);
    p
}
fn restored(dto: RecorderCoreSnapshot, at: Ts) -> Fallible<RecorderCore> {
    Ok(RecorderCore::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&dto)?)?,
        at,
        &live(),
        &RecorderPolicy::initial(),
        None,
        Some(1),
        limits(),
    )?)
}
fn capture(core: &RecorderCore, at: Ts) -> Fallible<Vec<u8>> {
    Ok(serde_json::to_vec(
        &core.capture_snapshot_checked(at, limits())?,
    )?)
}
fn decision_books(core: &RecorderCore) -> crypto_runtime::live::books::LiveBooks {
    let mut books = core.books().clone();
    // Native prepare_and_apply_cut copies the observed census before staging book facts.
    for symbol in crypto_domain::symbol::CORE_SYMBOLS {
        let state = core
            .census()
            .state(crypto_runtime::live::census::CensusKey {
                symbol,
                source: crypto_runtime::live::census::CensusSource::Ws(WsStreamKind::Depth100ms),
            });
        books.set_source_state(symbol, state);
    }
    books
}
fn book_count(core: &RecorderCore, at: Ts) -> usize {
    let mut books = decision_books(core);
    // The first cut may publish immediately, or consume a pending invalidation first.
    // Count both native cuts so neither permitted publication is discarded by the probe.
    let first = books.take_facts(at);
    let next = books.take_facts(Ts(at.0 + 1));
    first
        .iter()
        .chain(&next)
        .filter(|(_, b)| matches!(b, EventPayload::Book(_)))
        .count()
}
fn handshake(core: &mut RecorderCore, epoch: u64, at: Ts, sink: &mut Capture) -> Fallible<()> {
    core.apply_input(
        IngestInput::WsConnected {
            route: WsRoute::Public,
            epoch,
            pairs: BTreeSet::from([(Symbol::BTC, WsStreamKind::Depth100ms)]),
            at,
        },
        sink,
    )?;
    Ok(())
}
#[test]
fn restored_transport_invalidates_before_timer_and_refuses_abandoned_reply_epoch() -> Fallible<()> {
    let cut = Ts(SYNTH_START + MINUTE);
    let native = prepared_core(cut)?;
    assert_eq!(
        native
            .census()
            .state(crypto_runtime::live::census::CensusKey {
                symbol: Symbol::BTC,
                source: crypto_runtime::live::census::CensusSource::Ws(WsStreamKind::Depth100ms),
            }),
        CapabilityState::Ready
    );
    assert_eq!(book_count(&native, cut), 1);
    let dto = native.capture_snapshot_checked(cut, limits())?;
    assert_eq!(dto.sequencer.next, 2);
    let mut core = restored(dto, cut)?;
    assert!(core.read_trade_cursors().is_empty());
    let mut sink = Capture::default();
    let seeds = core.prepare_transport_restart(cut)?;
    assert_eq!(seeds[&WsRoute::Public], 1);
    assert_eq!(core.ws_epoch(WsRoute::Public), Some(2));
    core.evaluate(cut, &mut sink)?;
    assert_eq!(book_count(&core, cut), 0);
    let before = capture(&core, cut)?;
    core.apply_input(diff(103, 102, Ts(cut.0 - 2000)), &mut sink)?;
    assert_eq!(capture(&core, cut)?, before);
    handshake(&mut core, 2, cut, &mut sink)?;
    let old = core
        .pending_snapshots(cut)
        .into_iter()
        .next()
        .ok_or("epoch2 request")?;
    let later = Ts(cut.0 + 10_000);
    let seeds = core.prepare_transport_restart(later)?;
    assert_eq!(seeds[&WsRoute::Public], 2);
    handshake(&mut core, 3, later, &mut sink)?;
    let request = core
        .pending_snapshots(later)
        .into_iter()
        .next()
        .ok_or("epoch3 request")?;
    assert!(request.request_id > old.request_id);
    let query = PublicRestRequest::depth_snapshot(Symbol::BTC, 1000)?;
    let bids: Vec<_> = (0..20)
        .map(|i| json!([(100 - i).to_string(), "1"]))
        .collect();
    let asks: Vec<_> = (0..20)
        .map(|i| json!([(101 + i).to_string(), "2"]))
        .collect();
    let body = json!({"lastUpdateId":100,"E":cut.0/1000,"T":cut.0/1000-1,"bids":bids,"asks":asks});
    let frame = decode_rest_body(&query, body.to_string().as_bytes(), later)?
        .pop()
        .ok_or("snapshot")?;
    let before = capture(&core, later)?;
    core.apply_input(
        IngestInput::DepthSnapshot {
            request: old,
            frame: frame.clone(),
        },
        &mut sink,
    )?;
    assert_eq!(capture(&core, later)?, before);
    let mut input = diff(101, 98, later);
    if let IngestInput::WsFrame { epoch, .. } = &mut input {
        *epoch = 3;
    }
    core.apply_input(input, &mut sink)?;
    core.apply_input(IngestInput::DepthSnapshot { request, frame }, &mut sink)?;
    let mut input = diff(102, 101, Ts(later.0 + 2000));
    if let IngestInput::WsFrame { epoch, .. } = &mut input {
        *epoch = 3;
    }
    core.apply_input(input, &mut sink)?;
    let ready = Ts(later.0 + 4000);
    core.evaluate(ready, &mut sink)?;
    let mut books = decision_books(&core);
    let invalid = books.take_facts(ready);
    assert!(
        !invalid
            .iter()
            .any(|(_, b)| matches!(b, EventPayload::Book(_)))
    );
    let next = books.take_facts(Ts(ready.0 + 1000));
    let fact = next
        .iter()
        .find_map(|(_, b)| {
            if let EventPayload::Book(x) = b {
                Some(x)
            } else {
                None
            }
        })
        .ok_or("new baseline")?;
    assert!(fact.baseline);
    assert_eq!(fact.update_id, 102);
    Ok(())
}
#[test]
fn route_exhaustion_and_backwards_restart_refuse_without_partial_mutation() -> Fallible<()> {
    let cut = Ts(SYNTH_START + MINUTE);
    let native = prepared_core(cut)?;
    let dto = native.capture_snapshot_checked(cut, limits())?;
    for route in WsRoute::ALL {
        let mut bad = dto.clone();
        bad.route_epochs.retain(|(r, _)| *r != route);
        bad.route_epochs.push((route, u64::MAX));
        bad.route_epochs.sort_by_key(|(r, _)| *r);
        let mut core = restored(bad, cut)?;
        let before = capture(&core, cut)?;
        assert!(core.prepare_transport_restart(cut).is_err());
        assert_eq!(capture(&core, cut)?, before);
    }
    let mut core = restored(dto, cut)?;
    let before = capture(&core, cut)?;
    assert!(core.prepare_transport_restart(Ts(cut.0 - 30_000)).is_err());
    assert_eq!(capture(&core, cut)?, before);
    Ok(())
}
