//! Page saturation and HTTP latency cannot turn an incomplete R9 minute into a closed row.
use super::*;
use crypto_domain::num::Vol;
use serde_json::json;

type Page<'a> = (Option<u64>, i64, i64, &'a [(u64, i64)]);

fn live_policy() -> LivePolicy {
    let mut live = LivePolicy::initial();
    live.rest_poll.agg_trades_limit = 2;
    live.rest_poll.agg_trades_max_pages = 2;
    live
}

fn batch(pages: &[Page<'_>], poll_at: i64) -> Result<IngestInput, LiveError> {
    let mut frames = Vec::new();
    let mut receipts = Vec::new();
    for &(from_id, requested, received, rows) in pages {
        let request = PublicRestRequest::agg_trades(Symbol::BTC, from_id, 2)?;
        let body: Vec<_> = rows
            .iter()
            .map(|&(id, second)| json!({"a":id,"p":"100","q":"1","T":T0_MS+second*1000,"m":false}))
            .collect();
        let page = decode_rest_body(&request, json!(body).to_string().as_bytes(), at(received))?;
        receipts.push(AggTradePageReceipt {
            from_id,
            first_id: page.first().and_then(|f| f.venue_seq),
            last_id: page.last().and_then(|f| f.venue_seq),
            row_count: page.len(),
            requested_at: at(requested),
            received_at: at(received),
        });
        frames.extend(page);
    }
    Ok(IngestInput::RestPolled {
        endpoint: RestEndpoint::AggTrades,
        symbol: Symbol::BTC,
        frames,
        trade_poll: Some(AggTradePollReceipt {
            limit: 2,
            pages: receipts,
        }),
        at: at(poll_at),
    })
}

fn saturated() -> Result<IngestInput, LiveError> {
    batch(
        &[
            (None, 150, 151, &[(100, 10), (101, 70)]),
            (Some(102), 152, 153, &[(102, 80), (103, 135)]),
        ],
        154,
    )
}

fn restarted() -> Result<(RecorderCore, MemorySink, Observed), LiveError> {
    let mut core = RecorderCore::new(live_policy(), RecorderPolicy::initial(), at(0));
    core.prepare_transport_restart(at(130))?;
    let mut sink = MemorySink::default();
    let mut observed = Observed::default();
    apply(&mut core, &mut sink, &mut observed, saturated()?)?;
    assert_eq!(
        sink.trades.len(),
        1,
        "the next source minute proves the prior minute complete"
    );
    assert_eq!(sink.trades[0].1.open_time, at(60));
    Ok((core, sink, observed))
}

fn restore_at(
    core: &RecorderCore,
    observed: &Observed,
    second: i64,
) -> Result<RecorderCore, LiveError> {
    let dto = core.capture_snapshot_checked(at(second), limits())?;
    RecorderCore::restore_snapshot_checked(
        dto,
        at(second),
        &live_policy(),
        &RecorderPolicy::initial(),
        None,
        observed.max(),
        limits(),
    )
}

#[test]
fn saturated_restart_prefix_keeps_same_minute_backlog_until_terminal_query() -> TestResult {
    let (mut core, mut sink, mut observed) = restarted()?;
    core.evaluate(at(300), &mut sink)?;
    assert_eq!(
        sink.trades.len(),
        1,
        "passing restart time cannot release a saturated prefix"
    );
    let dto = core.capture_snapshot_checked(at(300), limits())?;
    let btc = dto
        .trades
        .iter()
        .find(|(s, _)| *s == Symbol::BTC)
        .ok_or("BTC owner")?;
    assert_eq!(btc.1.catchup_until, Some(at(130)));
    assert_eq!(btc.1.poll_covered_through, None);
    assert!(btc.1.poll_coverage_required);
    let json = serde_json::to_vec(&dto)?;
    core = RecorderCore::restore_snapshot_checked(
        serde_json::from_slice(&json)?,
        at(300),
        &live_policy(),
        &RecorderPolicy::initial(),
        None,
        observed.max(),
        limits(),
    )?;
    // IDs 104 and 105 were absent from the saturated prefix, but belong to the same minute
    // as ID 103. The terminal empty page has an explicit next-ID request and later query start.
    apply(
        &mut core,
        &mut sink,
        &mut observed,
        batch(
            &[
                (Some(104), 310, 311, &[(104, 150), (105, 160)]),
                (Some(106), 312, 400, &[]),
            ],
            401,
        )?,
    )?;
    core.evaluate(at(401), &mut sink)?;
    assert_eq!(sink.trades.len(), 2);
    let complete = &sink.trades[1].1;
    assert_eq!(complete.open_time, at(120));
    assert_eq!(
        (
            complete.first_id,
            complete.last_id,
            complete.agg_trade_count
        ),
        (103, 105, 3)
    );
    assert_eq!(complete.taker_buy_volume, Vol(300_000_000));
    assert_eq!(complete.cvd, Vol(300_000_000));
    assert_eq!(core.read_trade_cursors()[&Symbol::BTC], 105);
    let restored = restore_at(&core, &observed, 401)?;
    assert_eq!(
        serde_json::to_vec(&restored.capture_snapshot_checked(at(401), limits())?)?,
        serde_json::to_vec(&core.capture_snapshot_checked(at(401), limits())?)?
    );
    Ok(())
}

#[test]
fn delayed_response_and_unanchored_empty_tail_do_not_extend_query_coverage() -> TestResult {
    let (mut core, mut sink, mut observed) = restarted()?;
    apply(
        &mut core,
        &mut sink,
        &mut observed,
        batch(&[(None, 190, 191, &[])], 192)?,
    )?;
    core.evaluate(at(300), &mut sink)?;
    assert_eq!(
        sink.trades.len(),
        1,
        "unanchored empty response cannot finish a known cursor"
    );
    // Receipt 360 is after the minute's 240 close+grace; its request 200 is before that bound.
    apply(
        &mut core,
        &mut sink,
        &mut observed,
        batch(&[(Some(104), 200, 360, &[])], 361)?,
    )?;
    core.evaluate(at(361), &mut sink)?;
    assert_eq!(sink.trades.len(), 1);
    let dto = core.capture_snapshot_checked(at(361), limits())?;
    let index = dto
        .trades
        .iter()
        .position(|(s, _)| *s == Symbol::BTC)
        .ok_or("BTC owner")?;
    assert_eq!(dto.trades[index].1.poll_covered_through, Some(at(200)));
    assert_eq!(dto.trades[index].1.catchup_until, None);
    for damage in 0..3 {
        let mut bad = dto.clone();
        let trade = &mut bad.trades[index].1;
        match damage {
            0 => trade.poll_covered_through = Some(at(362)),
            1 => trade.poll_coverage_required = false,
            _ => trade.catchup_until = Some(at(200)),
        }
        assert!(
            RecorderCore::restore_snapshot_checked(
                bad,
                at(361),
                &live_policy(),
                &RecorderPolicy::initial(),
                None,
                observed.max(),
                limits()
            )
            .is_err()
        );
    }
    core = restore_at(&core, &observed, 361)?;
    apply(
        &mut core,
        &mut sink,
        &mut observed,
        batch(&[(Some(104), 362, 363, &[])], 364)?,
    )?;
    core.evaluate(at(364), &mut sink)?;
    assert_eq!(sink.trades.len(), 2);
    assert_eq!(sink.trades[1].1.agg_trade_count, 1);
    assert_eq!(sink.trades[1].1.taker_buy_volume, Vol(100_000_000));
    Ok(())
}

#[test]
fn malformed_query_receipts_refuse_before_frame_sink_cursor_or_census_effects() -> TestResult {
    for damage in 0..6 {
        let mut core = RecorderCore::new(live_policy(), RecorderPolicy::initial(), at(0));
        core.prepare_transport_restart(at(130))?;
        let mut sink = MemorySink::default();
        let mut observed = Observed::default();
        let census = core.census().capture_snapshot()?;
        let counters = core.counters().clone();
        let mut input = saturated()?;
        if let IngestInput::RestPolled {
            trade_poll, symbol, ..
        } = &mut input
        {
            if damage == 0 {
                *trade_poll = None;
            } else {
                let receipt = trade_poll.as_mut().ok_or("receipt")?;
                match damage {
                    1 => receipt.limit = 3,
                    2 => receipt.pages[1].row_count = 1,
                    3 => receipt.pages[1].from_id = Some(104),
                    4 => receipt.pages[1].requested_at = at(155),
                    _ => *symbol = Symbol::ETH,
                }
            }
        }
        assert!(apply(&mut core, &mut sink, &mut observed, input).is_err());
        assert_eq!(sink, MemorySink::default());
        assert_eq!(core.counters(), &counters);
        assert_eq!(core.census().capture_snapshot()?, census);
        assert!(core.read_trade_cursors().is_empty());
        assert!(observed.sequences.is_empty());
        assert!(
            core.capture_snapshot_checked(at(155), limits()).is_err(),
            "failed owner latches"
        );
    }
    Ok(())
}

#[test]
fn expired_empty_query_cannot_release_restart_gate_or_replace_last_trade_time() -> TestResult {
    let expiry = 135 + crypto_runtime::live::endpoint::AGG_TRADES_HISTORY_WINDOW.0 / Dur::SECOND.0;
    for offset in [-1, 0, 1] {
        let (mut core, mut sink, mut observed) = restarted()?;
        core.prepare_transport_restart(at(expiry - 10))?;
        core = restore_at(&core, &observed, expiry - 10)?;
        apply(
            &mut core,
            &mut sink,
            &mut observed,
            batch(
                &[(Some(104), expiry + offset, expiry + offset, &[])],
                expiry + offset,
            )?,
        )?;
        core.evaluate(at(expiry + offset), &mut sink)?;
        assert_eq!(sink.trades.len(), if offset < 0 { 2 } else { 1 });
        let dto = core.capture_snapshot_checked(at(expiry + offset), limits())?;
        let trade = &dto
            .trades
            .iter()
            .find(|(s, _)| *s == Symbol::BTC)
            .ok_or("BTC")?
            .1;
        assert_eq!(
            trade.last_trade_time,
            Some(at(135)),
            "HTTP times cannot freshen the original ID"
        );
        assert_eq!(trade.last_id, Some(103));
        assert_eq!(
            trade.catchup_until,
            (offset >= 0).then_some(at(expiry - 10))
        );
        assert_eq!(
            trade.poll_covered_through,
            (offset < 0).then_some(at(expiry + offset))
        );
    }
    Ok(())
}
