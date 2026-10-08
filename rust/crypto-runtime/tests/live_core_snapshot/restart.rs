//! Mixed native owners keep consumed cursors while abandoned sample minutes are fenced.
use super::*;

#[test]
fn cold_restart_retries_all_ws_kinds_without_promoting_census_after_slow_preparation() -> TestResult
{
    use crypto_domain::capability::CapabilityState;
    use crypto_domain::symbol::CORE_SYMBOLS;
    use crypto_runtime::live::census::{CensusKey, CensusSource};

    let pairs: BTreeSet<_> = CORE_SYMBOLS
        .into_iter()
        .flat_map(|symbol| {
            WsStreamKind::ALL
                .into_iter()
                .map(move |kind| (symbol, kind))
        })
        .collect();
    // Both a persisted drop and a persisted old watch can suppress the first new handshake.
    for previously_dropped in [false, true] {
        let live = LivePolicy::initial();
        let policy = RecorderPolicy::initial();
        let mut core = RecorderCore::new(live.clone(), policy.clone(), at(0));
        let mut sink = MemorySink::default();
        for route in WsRoute::ALL {
            core.apply_input(
                IngestInput::WsConnected {
                    route,
                    epoch: 1,
                    pairs: pairs
                        .iter()
                        .copied()
                        .filter(|(_, k)| k.route() == route)
                        .collect(),
                    at: at(0),
                },
                &mut sink,
            )?;
        }
        let captured_at = if previously_dropped { at(600) } else { at(0) };
        if previously_dropped {
            assert!(
                core.evaluate(captured_at, &mut sink)?
                    .subscriptions
                    .is_empty()
            );
        }
        let dto = core.capture_snapshot_checked(captured_at, limits())?;
        let mut core = RecorderCore::restore_snapshot_checked(
            serde_json::from_slice(&serde_json::to_vec(&dto)?)?,
            captured_at,
            &live,
            &policy,
            None,
            None,
            limits(),
        )?;
        core.prepare_transport_restart(at(900))?;
        // Initial checkpoint/admission can take longer than the silence window. A watch is
        // armed at actual worker admission, so bootstrap time cannot cancel unstarted feeds.
        core.arm_worker_supervision(at(1500))?;
        let tick = core.evaluate(at(1500), &mut sink)?;
        let requested: BTreeSet<_> = tick
            .subscriptions
            .iter()
            .flat_map(|p| p.pairs().iter().copied())
            .collect();
        assert_eq!(requested, pairs);
        assert!(core.dropped_ws_kinds().is_empty());
        for &(symbol, kind) in &pairs {
            let key = CensusKey {
                symbol,
                source: CensusSource::Ws(kind),
            };
            assert_eq!(core.census().state(key), CapabilityState::Missing);
            assert_eq!(core.census().deliveries(key), 0);
        }
        assert!(
            core.read_worker_health()
                .unwrap()
                .rows
                .iter()
                .all(|r| r.source.is_none())
        );
        // No frame follows: the ordinary finite silence window must still remove the feeds.
        assert!(core.evaluate(at(1800), &mut sink)?.subscriptions.is_empty());
        assert_eq!(core.dropped_ws_kinds().len(), WsStreamKind::ALL.len());
    }
    Ok(())
}

fn resumed_input(mut input: IngestInput) -> IngestInput {
    if let IngestInput::WsFrame { epoch, .. } = &mut input {
        *epoch = 8;
    }
    input
}

#[test]
fn mixed_restart_json_preserves_closed_pending_and_contiguous_trade_cursor() -> TestResult {
    let (mut original, mut a, mut observed_a) = fixture()?;
    let before = original.capture_snapshot_checked(at(130), limits())?;
    let retained_marks = before.selectors.clone();

    let seeds = original.prepare_transport_restart(at(130))?;
    assert_eq!(seeds[&WsRoute::Market], 7);
    assert_eq!(original.read_trade_cursors().get(&Symbol::BTC), Some(&102));
    let interrupted = original.capture_snapshot_checked(at(130), limits())?;
    assert_eq!(interrupted.selectors, retained_marks);
    assert_eq!(interrupted.context.last_oi, before.context.last_oi);
    assert_eq!(
        interrupted.context.last_positioning,
        before.context.last_positioning
    );
    assert_eq!(
        interrupted.context.last_funding,
        before.context.last_funding
    );
    assert_eq!(interrupted.context.pending, before.context.pending);
    assert_eq!(
        interrupted.context.positioning_unpaired,
        before.context.positioning_unpaired
    );
    for (_, state) in &interrupted.context.hl {
        assert!(state.open.is_none());
        assert_eq!(state.interrupted_through, Some(at(130)));
    }
    for (symbol, state) in &before.context.hl {
        let actual = interrupted
            .context
            .hl
            .iter()
            .find(|(s, _)| s == symbol)
            .ok_or("retained HL owner")?;
        assert_eq!(actual.1.last_emitted, state.last_emitted);
    }
    // Open trade ownership survives; its timer is separately fenced until a contiguous page.
    assert_eq!(interrupted.trades[0].1.last_id, before.trades[0].1.last_id);
    assert_eq!(interrupted.trades[0].1.open, before.trades[0].1.open);
    assert_eq!(
        interrupted.trades[0].1.last_emitted,
        before.trades[0].1.last_emitted
    );
    assert_eq!(interrupted.trades[0].1.catchup_until, Some(at(130)));
    assert!(interrupted.samples.iter().all(|(_, _, s)| s.open.is_none()));
    assert!(
        interrupted
            .open_interest
            .iter()
            .all(|(_, s)| s.open.is_none())
    );
    assert!(interrupted.premium.iter().all(|(_, s)| s.open.is_none()));
    let bytes = serde_json::to_vec(&interrupted)?;
    let mut restored = restore(serde_json::from_slice(&bytes)?, &observed_a, limits())?;
    assert_eq!(
        bytes,
        serde_json::to_vec(&restored.capture_snapshot_checked(at(130), limits())?)?
    );
    let mut b = a.clone();
    let mut observed_b = observed_a.clone();
    let trade_count = a.trades.len();
    let oi_count = a.oi.len();
    let premium_count = a.premium.len();
    let mark_count = a.marks.len();
    for (core, sink, observed) in [
        (&mut original, &mut a, &mut observed_a),
        (&mut restored, &mut b, &mut observed_b),
    ] {
        // New-generation delivery of an old source observation must hit the sample fence.
        let mut stale = resumed_input(mark(125));
        if let IngestInput::WsFrame { delivery, .. } = &mut stale {
            delivery.received_at = at(134);
        }
        apply(core, sink, observed, stale)?;
        let stale_state = core.capture_snapshot_checked(at(134), limits())?;
        assert!(stale_state.samples.iter().all(|(_, _, s)| s.open.is_none()));
        core.evaluate(at(240), sink)?;
        assert_eq!(
            sink.trades.len(),
            trade_count,
            "timer cannot finish interrupted trade minute"
        );
        assert_eq!(sink.oi.len(), oi_count);
        assert_eq!(sink.premium.len(), premium_count);
        assert!(
            sink.marks.len() > mark_count,
            "already closed selector row must still release"
        );
        // The other positioning half joins the retained pre-restart half.
        apply(core, sink, observed, ratio(true, 241)?)?;
        for (second, id) in [(245, 103), (305, 104), (365, 105)] {
            for input in minute_inputs(second, id)? {
                apply(core, sink, observed, resumed_input(input))?;
            }
        }
        apply(
            core,
            sink,
            observed,
            empty_trade_poll(Symbol::BTC, 106, 480, 480)?,
        )?;
        core.evaluate(at(480), sink)?;
        assert_eq!(core.read_trade_cursors().get(&Symbol::BTC), Some(&105));
        assert!(
            sink.trades.len() > trade_count,
            "contiguous replay must close original open trade ownership"
        );
        assert!(sink.oi.len() > oi_count && sink.premium.len() > premium_count);
        assert!(
            sink.context
                .iter()
                .any(|row| matches!(row, ContextRow::Positioning(..)))
        );
        assert!(
            !sink
                .marks
                .iter()
                .any(|(_, row)| row.open_time_us == at(120).0)
        );
        assert!(!sink.oi.iter().any(|(_, row)| row.open_time_us == at(120).0));
        assert!(
            !sink
                .premium
                .iter()
                .any(|(_, row)| row.open_time_us == at(120).0)
        );
        assert!(
            sink.marks
                .iter()
                .any(|(_, row)| row.open_time_us == at(300).0)
        );
    }
    assert_eq!(a, b);
    assert_eq!(observed_a, observed_b);
    assert_eq!(
        serde_json::to_vec(&original.capture_snapshot_checked(at(480), limits())?)?,
        serde_json::to_vec(&restored.capture_snapshot_checked(at(480), limits())?)?
    );
    Ok(())
}

#[test]
fn fresh_last_sample_can_reopen_restart_minute_but_stale_source_cannot_replace_it() -> TestResult {
    let (mut core, mut sink, mut observed) = fixture()?;
    core.prepare_transport_restart(at(130))?;
    let dto = core.capture_snapshot_checked(at(130), limits())?;
    let mut core = restore(
        serde_json::from_slice(&serde_json::to_vec(&dto)?)?,
        &observed,
        limits(),
    )?;
    for input in minute_inputs(135, 103)? {
        apply(&mut core, &mut sink, &mut observed, resumed_input(input))?;
    }
    let source = T0_MS + 125_000;
    apply(
        &mut core,
        &mut sink,
        &mut observed,
        polled(
            PublicRestRequest::open_interest(Symbol::BTC),
            format!(r#"{{"symbol":"BTCUSDT","openInterest":"9999","time":{source}}}"#),
            136,
        )?,
    )?;
    let retained = core.capture_snapshot_checked(at(136), limits())?;
    let open = retained
        .open_interest
        .iter()
        .find(|(s, _)| *s == Symbol::BTC)
        .and_then(|(_, s)| s.open.as_ref())
        .ok_or("fresh OI open")?;
    assert_eq!(open.open_time, at(120));
    assert_eq!(open.sample_time, at(135));
    assert_eq!(open.sample, 1000 * 100_000_000);
    core.evaluate(at(240), &mut sink)?;
    assert!(sink.oi.iter().any(|(_, row)| row.open_time_us == at(120).0));
    assert!(
        sink.premium
            .iter()
            .any(|(_, row)| row.open_time_us == at(120).0)
    );
    assert!(
        !sink
            .marks
            .iter()
            .any(|(_, row)| row.open_time_us == at(120).0),
        "first post-restart mark minute is partial, unlike last-sample streams"
    );
    Ok(())
}

fn eth_trade(id: u64, source_second: i64, receipt_second: i64) -> Result<IngestInput, LiveError> {
    let source = T0_MS + source_second * 1000;
    polled(
        PublicRestRequest::agg_trades(Symbol::ETH, Some(id), 1000)?,
        format!(r#"[{{"a":{id},"p":"100.1","q":"0.5","f":{id},"l":{id},"T":{source},"m":false}}]"#),
        receipt_second,
    )
}

#[test]
fn newly_seen_symbol_trade_catchup_gate_survives_restore_until_contiguous_fresh_trade() -> TestResult
{
    let mut core = RecorderCore::new(LivePolicy::initial(), RecorderPolicy::initial(), at(0));
    let mut sink = MemorySink::default();
    let mut observed = Observed::default();
    core.prepare_transport_restart(at(130))?;
    for (id, source, receipt) in [(100, 10, 131), (101, 70, 132), (102, 80, 133)] {
        apply(
            &mut core,
            &mut sink,
            &mut observed,
            eth_trade(id, source, receipt)?,
        )?;
    }
    assert_eq!(core.read_trade_cursors().get(&Symbol::ETH), Some(&102));
    let dto = core.capture_snapshot_checked(at(133), limits())?;
    let mut core = RecorderCore::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&dto)?)?,
        at(133),
        &LivePolicy::initial(),
        &RecorderPolicy::initial(),
        None,
        observed.max(),
        limits(),
    )?;
    core.evaluate(at(185), &mut sink)?;
    assert!(
        sink.trades.is_empty(),
        "first partial minute discarded; catchup minute cannot time out"
    );
    // Resumption starts from the consumed highwater + 1, not a transport page cursor.
    let next = core.read_trade_cursors()[&Symbol::ETH]
        .checked_add(1)
        .ok_or("ID exhausted")?;
    assert_eq!(next, 103);
    apply(
        &mut core,
        &mut sink,
        &mut observed,
        eth_trade(next, 135, 186)?,
    )?;
    assert_eq!(sink.trades.len(), 1);
    let (symbol, closed) = &sink.trades[0];
    assert_eq!(*symbol, Symbol::ETH);
    assert_eq!(closed.open_time, at(60));
    assert_eq!(
        (closed.first_id, closed.last_id, closed.agg_trade_count),
        (101, 102, 2)
    );
    assert_eq!(closed.taker_buy_volume.0, 100_000_000);
    assert_eq!(closed.taker_sell_volume.0, 0);
    assert_eq!(closed.cvd.0, 100_000_000);
    core.evaluate(at(240), &mut sink)?;
    assert_eq!(
        sink.trades.len(),
        1,
        "query at +186 cannot cover the +240 grace boundary"
    );
    apply(
        &mut core,
        &mut sink,
        &mut observed,
        empty_trade_poll(Symbol::ETH, 104, 241, 242)?,
    )?;
    core.evaluate(at(242), &mut sink)?;
    assert_eq!(sink.trades.len(), 2);
    let (_, closed) = &sink.trades[1];
    assert_eq!(closed.open_time, at(120));
    assert_eq!(
        (closed.first_id, closed.last_id, closed.agg_trade_count),
        (103, 103, 1)
    );
    assert_eq!(closed.taker_buy_volume.0, 50_000_000);
    assert_eq!(closed.cvd.0, 50_000_000);
    assert_eq!(core.read_trade_cursors().get(&Symbol::ETH), Some(&103));
    Ok(())
}
