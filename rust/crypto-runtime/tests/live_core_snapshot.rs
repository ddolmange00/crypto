//! Recorder restore continues the native decoded dequeue/timer path without network or stores.
#![cfg(feature = "live")]
#[path = "live_core_snapshot/restart.rs"]
mod restart;
#[path = "live_core_snapshot/trade_poll.rs"]
mod trade_poll;

use std::collections::BTreeSet;

use crypto_domain::ids::Digest32;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use crypto_runtime::decision_tape::DecisionTapePosition;
use crypto_runtime::live::endpoint::{PublicRestRequest, RestEndpoint, WsRoute, WsStreamKind};
use crypto_runtime::live::error::LiveError;
use crypto_runtime::live::hyperliquid::{HlInfoType, decode_asset_ctxs};
use crypto_runtime::live::ingest::{AggTradePageReceipt, AggTradePollReceipt, IngestInput};
use crypto_runtime::live::normalize::SequencedFrame;
use crypto_runtime::live::normalize::rest::decode_rest_body;
use crypto_runtime::live::policy::LivePolicy;
use crypto_runtime::live::recorder::RecorderPolicy;
use crypto_runtime::live::recorder::context::ContextRow;
use crypto_runtime::live::recorder::core::{RecorderCore, RecorderCoreSnapshot, RollupSink};
use crypto_runtime::live::recorder::inputs::FrameObserver;
use crypto_runtime::live::rollup::TradeMinute;
use crypto_runtime::live::transport::ws::WsDelivery;
use crypto_store::lake::{BarRow, MarkRow, OpenInterestRow, PremiumRow};
use crypto_store::tape::TapeRecord;

type TestResult = Result<(), Box<dyn std::error::Error>>;
const T0_MS: i64 = 1_790_380_800_000;
fn at(second: i64) -> Ts {
    Ts((T0_MS + second * 1000) * 1000)
}
fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 4096,
        max_string_bytes: 65536,
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
struct MemorySink {
    tape: Vec<TapeRecord>,
    bars: Vec<(Symbol, BarRow)>,
    marks: Vec<(Symbol, MarkRow)>,
    trades: Vec<(Symbol, TradeMinute)>,
    oi: Vec<(Symbol, OpenInterestRow)>,
    premium: Vec<(Symbol, PremiumRow)>,
    context: Vec<ContextRow>,
    releases: Vec<Ts>,
    fail_bar: bool,
    fail_release: bool,
}
// Synthetic test authority: the recorder owns ordering; this fixture grants no durable lease.
impl crypto_runtime::live::recorder::decision_sink::IngestSequenceSink for MemorySink {
    fn allocate_ingest_sequence(&mut self, minimum: u64, _: Ts) -> Result<u64, LiveError> {
        Ok(minimum)
    }
}
impl RollupSink for MemorySink {
    fn write_ahead(&mut self, r: &TapeRecord) -> Result<(), LiveError> {
        self.tape.push(r.clone());
        Ok(())
    }
    fn record_bar(&mut self, s: Symbol, r: BarRow) -> Result<(), LiveError> {
        if self.fail_bar {
            return Err(LiveError::Sink {
                detail: "fixture bar sink refused".into(),
            });
        }
        self.bars.push((s, r));
        Ok(())
    }
    fn record_mark(&mut self, s: Symbol, r: MarkRow) -> Result<(), LiveError> {
        self.marks.push((s, r));
        Ok(())
    }
    fn record_trade_minute(&mut self, s: Symbol, r: TradeMinute) -> Result<(), LiveError> {
        self.trades.push((s, r));
        Ok(())
    }
    fn record_open_interest(&mut self, s: Symbol, r: OpenInterestRow) -> Result<(), LiveError> {
        self.oi.push((s, r));
        Ok(())
    }
    fn record_premium(&mut self, s: Symbol, r: PremiumRow) -> Result<(), LiveError> {
        self.premium.push((s, r));
        Ok(())
    }
    fn record_context(&mut self, r: ContextRow) -> Result<(), LiveError> {
        self.context.push(r);
        Ok(())
    }
    fn release_due(&mut self, now: Ts) -> Result<(), LiveError> {
        if self.fail_release {
            return Err(LiveError::Sink {
                detail: "fixture release sink refused".into(),
            });
        }
        self.releases.push(now);
        Ok(())
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
struct Observed {
    sequences: Vec<u64>,
}
impl FrameObserver for Observed {
    fn observe_frame(&mut self, frame: &SequencedFrame) -> Result<(), LiveError> {
        let sequence = frame
            .event
            .envelope
            .ingest_seq
            .ok_or_else(|| LiveError::Frame {
                detail: "missing observed sequence".into(),
            })?;
        if self
            .sequences
            .last()
            .is_some_and(|previous| sequence <= *previous)
        {
            return Err(LiveError::Frame {
                detail: "observed sequence repeated".into(),
            });
        }
        self.sequences.push(sequence);
        Ok(())
    }
}
impl Observed {
    fn max(&self) -> Option<u64> {
        self.sequences.last().copied()
    }
}

fn polled(request: PublicRestRequest, body: String, second: i64) -> Result<IngestInput, LiveError> {
    let frames = decode_rest_body(&request, body.as_bytes(), at(second))?;
    let trade_poll = (request.endpoint() == RestEndpoint::AggTrades).then(|| AggTradePollReceipt {
        limit: LivePolicy::initial().rest_poll.agg_trades_limit,
        pages: vec![AggTradePageReceipt {
            from_id: request
                .url()
                .split('&')
                .find_map(|part| part.strip_prefix("fromId="))
                .and_then(|value| value.parse().ok()),
            first_id: frames.first().and_then(|frame| frame.venue_seq),
            last_id: frames.last().and_then(|frame| frame.venue_seq),
            row_count: frames.len(),
            requested_at: at(second),
            received_at: at(second),
        }],
    });
    Ok(IngestInput::RestPolled {
        endpoint: request.endpoint(),
        symbol: request.symbol(),
        frames,
        trade_poll,
        at: at(second),
    })
}
fn empty_trade_poll(
    symbol: Symbol,
    from_id: u64,
    requested: i64,
    received: i64,
) -> Result<IngestInput, LiveError> {
    let mut input = polled(
        PublicRestRequest::agg_trades(
            symbol,
            Some(from_id),
            LivePolicy::initial().rest_poll.agg_trades_limit,
        )?,
        "[]".into(),
        received,
    )?;
    if let IngestInput::RestPolled {
        trade_poll: Some(poll),
        ..
    } = &mut input
    {
        poll.pages[0].requested_at = at(requested);
    }
    Ok(input)
}
fn mark(second: i64) -> IngestInput {
    let event = T0_MS + second * 1000;
    IngestInput::WsFrame {
        route: WsRoute::Market,
        epoch: 7,
        delivery: WsDelivery {
            text: format!(
                r#"{{"stream":"btcusdt@markPrice@1s","data":{{"e":"markPriceUpdate","E":{event},"s":"BTCUSDT","p":"100.20","i":"100.10","r":"0.0001","T":{}}}}}"#,
                T0_MS + 8 * 3_600_000
            ),
            received_at: at(second),
        },
    }
}
fn bar(second: i64) -> Result<IngestInput, LiveError> {
    let open = T0_MS + 60_000;
    polled(
        PublicRestRequest::klines_1m(Symbol::BTC, 2)?,
        format!(
            r#"[[{open},"100","101","99","100.5","10",{},"1000",5,"4","400","0"]]"#,
            open + 59_999
        ),
        second,
    )
}
fn ratio(top: bool, second: i64) -> Result<IngestInput, LiveError> {
    let endpoint = if top {
        RestEndpoint::TopLongShortPositionRatio5m
    } else {
        RestEndpoint::GlobalLongShortAccountRatio5m
    };
    polled(
        PublicRestRequest::futures_data_5m(endpoint, Symbol::BTC, 3)?,
        format!(r#"[{{"symbol":"BTCUSDT","longShortRatio":"1.5","timestamp":{T0_MS}}}]"#),
        second,
    )
}
fn minute_inputs(second: i64, trade_id: u64) -> Result<Vec<IngestInput>, LiveError> {
    let event = T0_MS + second * 1000;
    let premium = format!(
        r#"{{"symbol":"BTCUSDT","markPrice":"100.15","indexPrice":"100.10","lastFundingRate":"0.0001","nextFundingTime":{},"time":{event}}}"#,
        T0_MS + 8 * 3_600_000
    );
    let oi = format!(r#"{{"symbol":"BTCUSDT","openInterest":"1000","time":{event}}}"#);
    let trade = format!(
        r#"[{{"a":{trade_id},"p":"100.1","q":"0.5","f":{trade_id},"l":{trade_id},"T":{event},"m":false}}]"#
    );
    let hl = r#"[{"universe":[{"name":"BTC","szDecimals":5,"maxLeverage":40}]},[{"openInterest":"25000.5"}]]"#;
    Ok(vec![
        mark(second),
        polled(
            PublicRestRequest::premium_index(Symbol::BTC),
            premium,
            second,
        )?,
        polled(PublicRestRequest::open_interest(Symbol::BTC), oi, second)?,
        polled(
            PublicRestRequest::agg_trades(Symbol::BTC, Some(trade_id), 1000)?,
            trade,
            second,
        )?,
        IngestInput::HlPolled {
            kind: HlInfoType::MetaAndAssetCtxs,
            frames: decode_asset_ctxs(hl.as_bytes(), at(second))?,
            at: at(second),
        },
    ])
}

fn apply(
    core: &mut RecorderCore,
    sink: &mut MemorySink,
    observed: &mut Observed,
    input: IngestInput,
) -> Result<(), LiveError> {
    core.apply_input_observed(input, sink, observed)?;
    Ok(())
}
fn fixture() -> Result<(RecorderCore, MemorySink, Observed), LiveError> {
    let mut core = RecorderCore::new(LivePolicy::initial(), RecorderPolicy::initial(), at(0));
    let mut sink = MemorySink::default();
    let mut observed = Observed::default();
    for (route, epoch, kind) in [
        (WsRoute::Public, 3, WsStreamKind::BookTicker),
        (WsRoute::Market, 7, WsStreamKind::MarkPrice1s),
    ] {
        apply(
            &mut core,
            &mut sink,
            &mut observed,
            IngestInput::WsConnected {
                route,
                epoch,
                pairs: BTreeSet::from([(Symbol::BTC, kind)]),
                at: at(0),
            },
        )?;
    }
    let ticker = format!(
        r#"{{"stream":"btcusdt@bookTicker","data":{{"e":"bookTicker","u":1,"E":{},"T":{},"s":"BTCUSDT","b":"100.1","B":"1.5","a":"100.2","A":"2"}}}}"#,
        T0_MS + 1000,
        T0_MS + 1000
    );
    apply(
        &mut core,
        &mut sink,
        &mut observed,
        IngestInput::WsFrame {
            route: WsRoute::Public,
            epoch: 3,
            delivery: WsDelivery {
                text: ticker,
                received_at: at(1),
            },
        },
    )?;
    for input in minute_inputs(2, 100)? {
        apply(&mut core, &mut sink, &mut observed, input)?;
    }
    apply(&mut core, &mut sink, &mut observed, ratio(false, 3)?)?;
    let oi_hist =
        format!(r#"[{{"symbol":"BTCUSDT","sumOpenInterest":"1100","timestamp":{T0_MS}}}]"#);
    apply(
        &mut core,
        &mut sink,
        &mut observed,
        polled(
            PublicRestRequest::futures_data_5m(RestEndpoint::OpenInterestHist5m, Symbol::BTC, 3)?,
            oi_hist,
            4,
        )?,
    )?;
    let funding = format!(
        r#"[{{"symbol":"BTCUSDT","fundingTime":{},"fundingRate":"0.0001"}},{{"symbol":"BTCUSDT","fundingTime":{T0_MS},"fundingRate":"0.0002"}}]"#,
        T0_MS - 8 * 3_600_000
    );
    apply(
        &mut core,
        &mut sink,
        &mut observed,
        polled(PublicRestRequest::funding_rate(Symbol::BTC, 3)?, funding, 5)?,
    )?;
    for (second, id) in [(65, 101), (125, 102)] {
        for input in minute_inputs(second, id)? {
            apply(&mut core, &mut sink, &mut observed, input)?;
        }
    }
    apply(&mut core, &mut sink, &mut observed, bar(126)?)?;
    Ok((core, sink, observed))
}

fn restore(
    dto: RecorderCoreSnapshot,
    observed: &Observed,
    bounds: SnapshotLimits,
) -> Result<RecorderCore, LiveError> {
    RecorderCore::restore_snapshot_checked(
        dto,
        at(130),
        &LivePolicy::initial(),
        &RecorderPolicy::initial(),
        None,
        observed.max(),
        bounds,
    )
}

#[test]
fn core_json_restore_matches_native_next_frames_timers_rollups_census_and_bytes() -> TestResult {
    let (mut original, mut a, mut observed_a) = fixture()?;
    let dto = original.capture_snapshot_checked(at(130), limits())?;
    assert_eq!(dto.context.pending.len(), 1);
    assert!(dto.selectors.iter().any(|(_, s)| !s.pending.is_empty()));
    assert!(dto.samples.iter().all(|(_, _, s)| s.open.is_some()));
    let bytes = serde_json::to_vec(&dto)?;
    let mut restored = restore(serde_json::from_slice(&bytes)?, &observed_a, limits())?;
    assert_eq!(original.read_trade_cursors().get(&Symbol::BTC), Some(&102));
    assert_eq!(restored.read_trade_cursors(), original.read_trade_cursors());
    assert_eq!(
        bytes,
        serde_json::to_vec(&restored.capture_snapshot_checked(at(130), limits())?)?
    );
    let mut b = a.clone();
    let mut observed_b = observed_a.clone();
    for (core, sink, observed) in [
        (&mut original, &mut a, &mut observed_a),
        (&mut restored, &mut b, &mut observed_b),
    ] {
        apply(core, sink, observed, ratio(true, 131)?)?;
        // Duplicate closed kline after restore must stay deduplicated.
        apply(core, sink, observed, bar(132)?)?;
        for input in minute_inputs(185, 103)? {
            apply(core, sink, observed, input)?;
        }
    }
    for second in [240, 600] {
        if second == 600 {
            for (core, sink, observed) in [
                (&mut original, &mut a, &mut observed_a),
                (&mut restored, &mut b, &mut observed_b),
            ] {
                apply(
                    core,
                    sink,
                    observed,
                    empty_trade_poll(Symbol::BTC, 104, 599, 600)?,
                )?;
            }
        }
        let x = original.evaluate(at(second), &mut a)?;
        let y = restored.evaluate(at(second), &mut b)?;
        assert_eq!(x.transitions, y.transitions);
        assert_eq!(x.subscriptions, y.subscriptions);
    }
    assert_eq!(a, b);
    assert_eq!(observed_a, observed_b);
    assert!(
        !a.marks.is_empty() && !a.trades.is_empty() && !a.oi.is_empty() && !a.premium.is_empty()
    );
    assert_eq!(a.bars.len(), 1);
    assert!(
        a.context
            .iter()
            .any(|r| matches!(r, ContextRow::Positioning(..)))
    );
    assert_eq!(original.counters(), restored.counters());
    assert_eq!(original.read_trade_cursors().get(&Symbol::BTC), Some(&103));
    assert_eq!(restored.read_trade_cursors(), original.read_trade_cursors());
    assert_eq!(
        original.census().capture_snapshot()?,
        restored.census().capture_snapshot()?
    );
    assert_eq!(original.ws_epoch(WsRoute::Public), Some(3));
    assert_eq!(restored.ws_epoch(WsRoute::Market), Some(7));
    assert_eq!(original.dropped_ws_kinds(), restored.dropped_ws_kinds());
    assert_eq!(
        serde_json::to_vec(&original.capture_snapshot_checked(at(600), limits())?)?,
        serde_json::to_vec(&restored.capture_snapshot_checked(at(600), limits())?)?
    );
    Ok(())
}

fn fake_position() -> DecisionTapePosition {
    DecisionTapePosition {
        first_seq: 1,
        last_seq: 1,
        decision_at: at(120),
        content_digest: Digest32([1; 32]),
        prefix_first_seq: 1,
        prefix_digest: Digest32([2; 32]),
    }
}

#[test]
fn core_checked_restore_rejects_cut_policy_position_cursor_counters_and_nested_bounds() -> TestResult
{
    let (core, _, observed) = fixture()?;
    let valid = core.capture_snapshot_checked(at(130), limits())?;
    let usage = valid.budget_usage()?;
    assert!(restore(valid.clone(), &observed, usage).is_ok());
    for bounds in [
        SnapshotLimits {
            max_entries: usage.max_entries - 1,
            ..usage
        },
        SnapshotLimits {
            max_string_bytes: usage.max_string_bytes - 1,
            ..usage
        },
    ] {
        assert!(restore(valid.clone(), &observed, bounds).is_err());
    }
    for damage in 0..10 {
        let mut dto = valid.clone();
        match damage {
            0 => dto.captured_at = at(129),
            1 => dto.policy.rollup_close_grace = Dur(0),
            2 => dto.last_decision_position = Some(fake_position()),
            3 => dto.sequencer.next = observed.max().ok_or("no observed frames")?,
            4 => dto.counters.frames[0].1 = 0,
            5 => dto.counters.frames[0].1 = u64::MAX,
            6 => dto.counters.positioning_unpaired += 1,
            7 => dto
                .counters
                .context_rows
                .push(("invented_stream".into(), 1)),
            8 => dto.schema.push('!'),
            _ => dto.census.entries[0].watched_since = at(131),
        }
        assert!(
            restore(dto, &observed, limits()).is_err(),
            "damage {damage}"
        );
    }
    let expected = fake_position();
    assert!(
        RecorderCore::restore_snapshot_checked(
            valid.clone(),
            at(130),
            &LivePolicy::initial(),
            &RecorderPolicy::initial(),
            Some(&expected),
            observed.max(),
            limits()
        )
        .is_err()
    );
    let mut different_live = LivePolicy::initial();
    different_live.census.recover_hold = Dur(61 * Dur::SECOND.0);
    assert!(
        RecorderCore::restore_snapshot_checked(
            valid,
            at(130),
            &different_live,
            &RecorderPolicy::initial(),
            None,
            observed.max(),
            limits()
        )
        .is_err()
    );
    Ok(())
}

#[test]
fn core_checked_restore_refuses_duplicate_owner_maps() -> TestResult {
    let (core, _, observed) = fixture()?;
    let valid = core.capture_snapshot_checked(at(130), limits())?;
    for damage in 0..8 {
        let mut dto = valid.clone();
        match damage {
            0 => dto.route_epochs.push(dto.route_epochs[0]),
            1 => dto.samples.push(dto.samples[0].clone()),
            2 => dto.selectors.push(dto.selectors[0].clone()),
            3 => dto.trades.push(dto.trades[0].clone()),
            4 => dto.open_interest.push(dto.open_interest[0].clone()),
            5 => dto.premium.push(dto.premium[0].clone()),
            6 => dto.bars.last_open.push(dto.bars.last_open[0]),
            _ => dto.counters.frames.push(dto.counters.frames[0]),
        }
        assert!(
            restore(dto, &observed, limits()).is_err(),
            "duplicate owner {damage}"
        );
    }
    Ok(())
}

#[test]
fn sink_bar_or_timer_failure_latches_capture_and_further_dequeue() -> TestResult {
    for bar_failure in [true, false] {
        let mut core = RecorderCore::new(LivePolicy::initial(), RecorderPolicy::initial(), at(0));
        let mut sink = MemorySink {
            fail_bar: bar_failure,
            fail_release: !bar_failure,
            ..MemorySink::default()
        };
        let failure = if bar_failure {
            core.apply_input(bar(126)?, &mut sink).map(|_| ())
        } else {
            core.evaluate(at(126), &mut sink).map(|_| ())
        };
        assert!(failure.is_err());
        sink.fail_bar = false;
        sink.fail_release = false;
        let before = sink.clone();
        assert!(core.capture_snapshot_checked(at(130), limits()).is_err());
        assert!(core.apply_input(bar(132)?, &mut sink).is_err());
        assert!(core.evaluate(at(180), &mut sink).is_err());
        assert_eq!(before, sink, "latched owner must not produce more effects");
    }
    Ok(())
}

#[test]
fn exhausted_sequence_refuses_next_frame_before_any_duplicate_effect() -> TestResult {
    let (core, mut sink, mut observed) = fixture()?;
    let mut dto = core.capture_snapshot_checked(at(130), limits())?;
    dto.sequencer.next = u64::MAX - 1;
    // Independently observed prior frames remain the lineage input; sequence gaps are legal.
    let mut restored = restore(dto, &observed, limits())?;
    apply(&mut restored, &mut sink, &mut observed, mark(185))?;
    assert_eq!(observed.max(), Some(u64::MAX - 1));
    let before_sink = sink.clone();
    let before_observed = observed.clone();
    assert!(apply(&mut restored, &mut sink, &mut observed, mark(186)).is_err());
    assert_eq!(sink, before_sink);
    assert_eq!(observed, before_observed);
    assert!(
        restored
            .capture_snapshot_checked(at(186), limits())
            .is_err()
    );
    assert!(restored.evaluate(at(240), &mut sink).is_err());
    assert_eq!(sink, before_sink);
    assert_eq!(observed, before_observed);
    Ok(())
}

#[test]
fn delayed_empty_poll_cannot_erase_consumed_receipt_or_timer_floor() -> TestResult {
    let (mut original, mut sink, mut observed) = fixture()?;
    let funding = format!(
        r#"[{{"symbol":"BTCUSDT","fundingTime":{},"fundingRate":"0.0001"}},{{"symbol":"BTCUSDT","fundingTime":{},"fundingRate":"0.0002"}}]"#,
        T0_MS - 8 * 3_600_000,
        T0_MS + 1,
    );
    apply(
        &mut original,
        &mut sink,
        &mut observed,
        polled(
            PublicRestRequest::funding_rate(Symbol::BTC, 3)?,
            funding,
            200,
        )?,
    )?;
    apply(
        &mut original,
        &mut sink,
        &mut observed,
        polled(
            PublicRestRequest::funding_rate(Symbol::BTC, 3)?,
            "[]".into(),
            100,
        )?,
    )?;
    assert!(
        sink.context
            .iter()
            .any(|row| matches!(row, ContextRow::Funding(_, row)
        if row.funding_time_us == (T0_MS + 1) * 1000 && row.available_at_us == at(200).0))
    );
    assert!(
        original
            .capture_snapshot_checked(at(150), limits())
            .is_err()
    );
    assert!(original.prepare_transport_restart(at(150)).is_err());
    let dto = original.capture_snapshot_checked(at(200), limits())?;
    assert!(
        dto.context
            .last_funding
            .iter()
            .all(|(_, source)| *source < at(150))
    );
    let bytes = serde_json::to_vec(&dto)?;
    let mut restored = RecorderCore::restore_snapshot_checked(
        serde_json::from_slice(&bytes)?,
        at(200),
        &LivePolicy::initial(),
        &RecorderPolicy::initial(),
        None,
        observed.max(),
        limits(),
    )?;
    assert_eq!(
        bytes,
        serde_json::to_vec(&restored.capture_snapshot_checked(at(200), limits())?)?
    );
    assert!(
        restored
            .capture_snapshot_checked(at(199), limits())
            .is_err()
    );
    assert!(restored.prepare_transport_restart(at(199)).is_err());
    restored.evaluate(at(250), &mut sink)?;
    assert!(
        restored
            .capture_snapshot_checked(at(249), limits())
            .is_err()
    );
    assert!(restored.prepare_transport_restart(at(249)).is_err());
    assert!(restored.capture_snapshot_checked(at(250), limits()).is_ok());
    Ok(())
}
