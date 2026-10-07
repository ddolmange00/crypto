//! Closed mark facts keep their original identity while abandoned sample recurrence stops.
use super::*;
use crypto_domain::shadow::MarkSource;

fn sample(source_at: Ts, receipt: Ts, epoch: u64, price: &str) -> IngestInput {
    let mut input = ws_sample(source_at, price);
    if let IngestInput::WsFrame {
        epoch: input_epoch,
        delivery,
        ..
    } = &mut input
    {
        *input_epoch = epoch;
        delivery.received_at = receipt;
    }
    input
}

#[test]
fn restart_keeps_closed_mark_identity_and_discards_open_sample_before_json_restore() -> Fallible<()>
{
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let mut core = core();
    let mut sink = AcceptCut::new()?;
    let mut session = DecisionSession::new(&mut kernel, minute(0), policy())?;
    first_cut(&mut core, &mut session, &mut sink)?;
    feed(
        &mut core,
        &mut session,
        IngestInput::WsConnected {
            route: WsRoute::Market,
            epoch: 1,
            pairs: BTreeSet::from([(Symbol::BTC, WsStreamKind::MarkPrice1s)]),
            at: Ts(minute(1).0 + 4 * Dur::SECOND.0),
        },
    )?;
    let mut observed_max = 0;
    let mut closed_sequence = 0;
    for (second, price) in [
        (70, "101"),
        (110, "102"),
        (130, "103"),
        (150, "109"),
        (190, "105"),
        (200, "106"),
    ] {
        let source_at = Ts(minute(0).0 + second * Dur::SECOND.0);
        observed_max = feed_observed(
            &mut core,
            &mut session,
            sample(source_at, Ts(source_at.0 + 1000), 1, price),
        )?;
        if second == 190 {
            closed_sequence = observed_max;
        }
    }
    let restart_at = Ts(minute(3).0 + 25 * Dur::SECOND.0);
    let before = session.capture_snapshot_checked(&core, restart_at, limits())?;
    assert_eq!(before.inputs.pending.len(), 1);
    let original = before.inputs.pending[0].clone();
    assert!(matches!(&original.body, EventPayload::Mark(mark) if mark.open_time == minute(2)));
    assert_eq!(original.envelope.ingest_seq, Some(closed_sequence));
    assert_eq!(
        original.envelope.received_at,
        Ts(minute(3).0 + 10 * Dur::SECOND.0 + 1000)
    );
    let native = before
        .inputs
        .marks
        .samples
        .iter()
        .find(|sample| sample.symbol == Symbol::BTC && sample.source == MarkSource::MarkWs)
        .ok_or("native WS sample")?;
    assert_eq!(
        native
            .builder
            .open
            .as_ref()
            .ok_or("newer open minute")?
            .open_time,
        minute(3)
    );
    assert_eq!(native.finalized_through, Some(minute(2)));
    let seeds = session.prepare_transport_restart(&mut core, restart_at)?;
    let after = session.capture_snapshot_checked(&core, restart_at, limits())?;
    assert_eq!(
        serde_json::to_vec(&before.inputs.pending)?,
        serde_json::to_vec(&after.inputs.pending)?
    );
    assert_eq!(
        serde_json::to_vec(&before.inputs.marks.minutes)?,
        serde_json::to_vec(&after.inputs.marks.minutes)?
    );
    let interrupted = after
        .inputs
        .marks
        .samples
        .iter()
        .find(|sample| sample.symbol == Symbol::BTC && sample.source == MarkSource::MarkWs)
        .ok_or("interrupted WS sample")?;
    assert_eq!(interrupted.last, native.last);
    assert_eq!(interrupted.latest_receipt, None);
    assert_eq!(interrupted.finalized_through, native.builder.last_emitted);
    assert_eq!(
        interrupted.builder.last_emitted,
        native.builder.last_emitted
    );
    assert_eq!(interrupted.builder.interrupted_through, Some(restart_at));
    assert!(interrupted.builder.open.is_none() && interrupted.builder.first_is_partial);
    for damage in 0..3 {
        let mut bad = after.inputs.clone();
        let sample = bad
            .marks
            .samples
            .iter_mut()
            .find(|sample| sample.symbol == Symbol::BTC && sample.source == MarkSource::MarkWs)
            .ok_or("sample for refusal")?;
        match damage {
            0 => sample.finalized_through = Some(minute(3)),
            1 => {
                sample.finalized_through = None;
                sample.builder.last_emitted = None;
            }
            _ => sample.builder.interrupted_through = Some(Ts(restart_at.0 + 1)),
        }
        assert!(
            DecisionInputs::restore_snapshot_checked(
                bad,
                restart_at,
                minute(0),
                policy(),
                limits()
            )
            .is_err(),
            "damage {damage}"
        );
    }
    let core_dto = core.capture_snapshot_checked(restart_at, limits())?;
    let session_bytes = serde_json::to_vec(&after)?;
    let dto: DecisionSessionSnapshot = serde_json::from_slice(&session_bytes)?;
    drop(session);
    core = RecorderCore::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&core_dto)?)?,
        restart_at,
        &LivePolicy::initial(),
        &RecorderPolicy::initial(),
        dto.last_position.as_ref(),
        Some(observed_max),
        limits(),
    )?;
    let mut session = DecisionSession::restore_snapshot_checked(
        &mut kernel,
        &core,
        dto,
        restart_at,
        minute(0),
        policy(),
        limits(),
    )?;
    assert_eq!(
        session_bytes,
        serde_json::to_vec(&session.capture_snapshot_checked(&core, restart_at, limits())?)?
    );
    let epoch = seeds[&WsRoute::Market] + 1;
    feed(
        &mut core,
        &mut session,
        IngestInput::WsConnected {
            route: WsRoute::Market,
            epoch,
            pairs: BTreeSet::from([(Symbol::BTC, WsStreamKind::MarkPrice1s)]),
            at: Ts(restart_at.0 + 1000),
        },
    )?;
    // A changed delayed source sample uses the accepted new route generation. It would be a
    // correction without the interruption fence, and must neither error nor freshen marks.
    let delayed_receipt = Ts(restart_at.0 + 2 * Dur::SECOND.0);
    for (index, source_at, price) in [
        (1, Ts(minute(3).0 + 20 * Dur::SECOND.0), "999"),
        (2, restart_at, "998"),
    ] {
        feed(
            &mut core,
            &mut session,
            sample(
                source_at,
                Ts(restart_at.0 + index * Dur::SECOND.0),
                epoch,
                price,
            ),
        )?;
    }
    let delayed = session.capture_snapshot_checked(&core, delayed_receipt, limits())?;
    assert_eq!(
        serde_json::to_vec(&delayed.inputs.marks)?,
        serde_json::to_vec(&after.inputs.marks)?
    );
    assert_eq!(
        serde_json::to_vec(&delayed.inputs.pending)?,
        serde_json::to_vec(&after.inputs.pending)?
    );
    let grace = RecorderPolicy::initial().rollup_close_grace;
    let first_timer = Ts(minute(4).0 + grace.0 + 3 * Dur::SECOND.0);
    core.evaluate(first_timer, &mut Capture)?;
    assert!(session.execute_ready(&mut core, &mut sink, first_timer)?);
    let timed = session.capture_snapshot_checked(&core, first_timer, limits())?;
    assert_eq!(
        serde_json::to_vec(&timed.inputs.pending)?,
        serde_json::to_vec(&after.inputs.pending)?
    );
    assert_eq!(
        serde_json::to_vec(&timed.inputs.marks.samples)?,
        serde_json::to_vec(&after.inputs.marks.samples)?
    );
    assert_eq!(
        serde_json::to_vec(&timed.inputs.marks.minutes)?,
        serde_json::to_vec(&after.inputs.marks.minutes)?
    );
    assert!(session.execute_ready(&mut core, &mut sink, Ts(first_timer.0 + 1000))?);
    assert!(session.execute_ready(&mut core, &mut sink, Ts(first_timer.0 + 2000))?);
    assert!(session.execute_ready(&mut core, &mut sink, Ts(first_timer.0 + 3000))?);
    assert_eq!(session.committed_cuts(), 5);
    assert_eq!(session.pending_count(), 0);
    // The first received minute after the gap is partial. The next observed minute contributes
    // a full minute and can close normally on a timer without carrying the abandoned price.
    for (second, price) in [(370, "111"), (430, "120"), (440, "125"), (460, "115")] {
        let source_at = Ts(minute(0).0 + second * Dur::SECOND.0);
        assert!(source_at > first_timer);
        feed(
            &mut core,
            &mut session,
            sample(source_at, Ts(source_at.0 + 1000), epoch, price),
        )?;
    }
    let full_timer = Ts(minute(8).0 + grace.0 + 3 * Dur::SECOND.0);
    assert!(session.execute_ready(&mut core, &mut sink, full_timer)?);
    let full_pending = session.capture_snapshot_checked(&core, full_timer, limits())?;
    assert_eq!(full_pending.inputs.pending.len(), 1);
    assert!(
        matches!(&full_pending.inputs.pending[0].body, EventPayload::Mark(mark) if mark.open_time == minute(7))
    );
    assert_eq!(
        full_pending
            .inputs
            .marks
            .samples
            .iter()
            .find(|sample| sample.symbol == Symbol::BTC && sample.source == MarkSource::MarkWs)
            .ok_or("new full WS state")?
            .builder
            .dropped_partial,
        interrupted.builder.dropped_partial + 1
    );
    assert!(session.execute_ready(&mut core, &mut sink, Ts(full_timer.0 + 1000))?);
    assert_eq!(
        session.pending_count(),
        1,
        "B7 cannot consume the B8 closing mark"
    );
    assert!(session.execute_ready(&mut core, &mut sink, Ts(full_timer.0 + 2000))?);
    assert_eq!(session.committed_cuts(), 8);
    let cuts = crypto_runtime::decision_tape::decode_steps(&sink.records)?;
    let marks: Vec<_> =
        cuts.iter()
            .flat_map(|step| {
                step.batch.events.iter().filter_map(|event| {
                    match step.payloads.get(&event.event_id) {
                        Some(EventPayload::Mark(mark)) => Some((event, mark)),
                        _ => None,
                    }
                })
            })
            .collect();
    assert_eq!(
        marks.len(),
        2,
        "only the preserved closed minute and the new full minute publish"
    );
    assert_eq!(marks[0].1.open_time, minute(2));
    assert_eq!(marks[0].0.received_at, original.envelope.received_at);
    assert_eq!(marks[0].0.ingest_seq, original.envelope.ingest_seq);
    assert_eq!(
        serde_json::to_vec(&EventPayload::Mark(*marks[0].1))?,
        serde_json::to_vec(&original.body)?
    );
    assert_eq!(marks[1].1.open_time, minute(7));
    let full = marks[1].1.ws.ok_or("new full WS OHLC")?;
    assert_eq!(
        (full.open, full.high, full.low, full.close),
        (
            kernel_fixture::px(120.0),
            kernel_fixture::px(125.0),
            kernel_fixture::px(115.0),
            kernel_fixture::px(115.0)
        )
    );
    assert_eq!(session.pending_count(), 0);
    Ok(())
}

fn original_sample(
    source: MarkSource,
    source_at: Ts,
    receipt: Ts,
    price: &str,
) -> Fallible<IngestInput> {
    if source == MarkSource::MarkWs {
        return Ok(sample(source_at, receipt, 1, price));
    }
    let request = PublicRestRequest::premium_index(Symbol::BTC);
    let body = json!({
        "symbol":"BTCUSDT", "markPrice":price, "indexPrice":"100",
        "lastFundingRate":"0.0001", "nextFundingTime":(source_at.0+8*60*MINUTE)/1000,
        "time":source_at.0/1000
    });
    Ok(IngestInput::RestPolled {
        endpoint: RestEndpoint::PremiumIndex,
        symbol: Symbol::BTC,
        frames: decode_rest_body(&request, body.to_string().as_bytes(), receipt)?,
        trade_poll: None,
        at: receipt,
    })
}

#[derive(Default)]
struct SampleCapture {
    records: Vec<TapeRecord>,
}
// Reuse the existing fixture's recorder-owned grants; this is not a durable lease assertion.
impl crypto_runtime::live::recorder::decision_sink::IngestSequenceSink for SampleCapture {
    fn allocate_ingest_sequence(&mut self, minimum: u64, at: Ts) -> Result<u64, LiveError> {
        Capture.allocate_ingest_sequence(minimum, at)
    }
}
impl RollupSink for SampleCapture {
    fn write_ahead(&mut self, record: &TapeRecord) -> Result<(), LiveError> {
        self.records.push(record.clone());
        Capture.write_ahead(record)
    }
    fn record_bar(&mut self, symbol: Symbol, row: BarRow) -> Result<(), LiveError> {
        Capture.record_bar(symbol, row)
    }
    fn record_mark(&mut self, symbol: Symbol, row: MarkRow) -> Result<(), LiveError> {
        Capture.record_mark(symbol, row)
    }
    fn record_trade_minute(&mut self, symbol: Symbol, row: TradeMinute) -> Result<(), LiveError> {
        Capture.record_trade_minute(symbol, row)
    }
    fn record_open_interest(
        &mut self,
        symbol: Symbol,
        row: OpenInterestRow,
    ) -> Result<(), LiveError> {
        Capture.record_open_interest(symbol, row)
    }
    fn record_premium(&mut self, symbol: Symbol, row: PremiumRow) -> Result<(), LiveError> {
        Capture.record_premium(symbol, row)
    }
    fn record_context(
        &mut self,
        row: crypto_runtime::live::recorder::context::ContextRow,
    ) -> Result<(), LiveError> {
        Capture.record_context(row)
    }
    fn release_due(&mut self, at: Ts) -> Result<(), LiveError> {
        Capture.release_due(at)
    }
}

#[test]
fn late_sample_after_timer_finalization_preserves_original_fact_and_checkpoint() -> Fallible<()> {
    for source in [MarkSource::MarkWs, MarkSource::MarkSampled] {
        let config = kernel_config()?;
        let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
        let mut core = core();
        let mut sink = AcceptCut::new()?;
        let mut capture = SampleCapture::default();
        let mut session = DecisionSession::new(&mut kernel, minute(0), policy())?;
        first_cut(&mut core, &mut session, &mut sink)?;
        feed(
            &mut core,
            &mut session,
            IngestInput::WsConnected {
                route: WsRoute::Market,
                epoch: 1,
                pairs: BTreeSet::from([(Symbol::BTC, WsStreamKind::MarkPrice1s)]),
                at: Ts(minute(1).0 + 4 * Dur::SECOND.0),
            },
        )?;
        for (second, price) in [(70, "101"), (130, "103"), (140, "107")] {
            let at = Ts(minute(0).0 + second * Dur::SECOND.0);
            core.apply_input_observed(
                original_sample(source, at, Ts(at.0 + 1000), price)?,
                &mut capture,
                &mut session,
            )?;
        }
        let timer = Ts(minute(3).0 + policy().mark_close_grace.0 + Dur::SECOND.0);
        core.evaluate(timer, &mut capture)?;
        assert!(session.execute_ready(&mut core, &mut sink, timer)?);
        let before = session.capture_snapshot_checked(&core, timer, limits())?;
        assert_eq!(before.inputs.pending.len(), 1);
        let original = before.inputs.pending[0].clone();
        assert!(matches!(&original.body, EventPayload::Mark(mark) if mark.open_time == minute(2)));
        assert_eq!(original.envelope.received_at, timer);
        let before_capture = core.capture_snapshot_checked(timer, limits())?;
        let before_builder = &before_capture
            .samples
            .iter()
            .find(|(symbol, kind, _)| *symbol == Symbol::BTC && *kind == source)
            .ok_or("original capture sample")?
            .2;
        assert_eq!(before_builder.last_emitted, Some(minute(2)));
        assert!(before_builder.open.is_none());

        // A genuine later source time in the finalized minute arrives after its timer. The
        // original decoder and Core must capture it, while its price never revises the mark.
        let late_source = Ts(minute(2).0 + 50 * Dur::SECOND.0);
        let late_receipt = Ts(timer.0 + Dur::SECOND.0);
        let capture_count = capture.records.len();
        core.apply_input_observed(
            original_sample(source, late_source, late_receipt, "999")?,
            &mut capture,
            &mut session,
        )?;
        assert_eq!(capture.records.len(), capture_count + 1);
        let raw = capture
            .records
            .last()
            .ok_or("original captured late sample")?;
        assert_eq!(raw.payload["kind"], "MARK_SAMPLE");
        assert_eq!(raw.payload["mark_e8"], kernel_fixture::px(999.0).0);
        assert_eq!(raw.envelope.source_event_time, Some(late_source));
        assert_eq!(raw.envelope.received_at, late_receipt);
        assert_eq!(raw.envelope.available_at, late_receipt);
        let observed_max = raw
            .envelope
            .ingest_seq
            .ok_or("original late sample sequence")?;
        assert!(
            observed_max
                > original
                    .envelope
                    .ingest_seq
                    .ok_or("original closed sequence")?
        );
        let after = session.capture_snapshot_checked(&core, late_receipt, limits())?;
        assert_eq!(
            serde_json::to_vec(&before.inputs.marks)?,
            serde_json::to_vec(&after.inputs.marks)?
        );
        assert_eq!(
            serde_json::to_vec(&before.inputs.pending)?,
            serde_json::to_vec(&after.inputs.pending)?
        );
        assert_eq!(before.inputs.boundary, after.inputs.boundary);
        assert_eq!(before.inputs.last_decision, after.inputs.last_decision);
        let core_dto = core.capture_snapshot_checked(late_receipt, limits())?;
        let after_builder = &core_dto
            .samples
            .iter()
            .find(|(symbol, kind, _)| *symbol == Symbol::BTC && *kind == source)
            .ok_or("late capture sample")?
            .2;
        assert_eq!(after_builder.last_emitted, before_builder.last_emitted);
        assert_eq!(after_builder.open, before_builder.open);
        assert_eq!(after_builder.dropped_late, before_builder.dropped_late + 1);
        let bytes = serde_json::to_vec(&after)?;
        let dto: DecisionSessionSnapshot = serde_json::from_slice(&bytes)?;
        drop(session);
        core = RecorderCore::restore_snapshot_checked(
            serde_json::from_slice(&serde_json::to_vec(&core_dto)?)?,
            late_receipt,
            &LivePolicy::initial(),
            &RecorderPolicy::initial(),
            dto.last_position.as_ref(),
            Some(observed_max),
            limits(),
        )?;
        let mut session = DecisionSession::restore_snapshot_checked(
            &mut kernel,
            &core,
            dto,
            late_receipt,
            minute(0),
            policy(),
            limits(),
        )?;
        assert_eq!(
            bytes,
            serde_json::to_vec(&session.capture_snapshot_checked(
                &core,
                late_receipt,
                limits()
            )?)?
        );
        for (second, price) in [(190, "111"), (200, "115")] {
            let at = Ts(minute(0).0 + second * Dur::SECOND.0);
            core.apply_input_observed(
                original_sample(source, at, Ts(at.0 + 1000), price)?,
                &mut capture,
                &mut session,
            )?;
        }
        let next_timer = Ts(minute(4).0 + policy().mark_close_grace.0 + Dur::SECOND.0);
        core.evaluate(next_timer, &mut capture)?;
        assert!(session.execute_ready(&mut core, &mut sink, next_timer)?);
        assert!(session.execute_ready(&mut core, &mut sink, Ts(next_timer.0 + 1000))?);
        assert_eq!(session.pending_count(), 0);
        let cuts = crypto_runtime::decision_tape::decode_steps(&sink.records)?;
        let marks: Vec<_> = cuts
            .iter()
            .flat_map(|step| {
                step.batch.events.iter().filter_map(|event| {
                    match step.payloads.get(&event.event_id) {
                        Some(EventPayload::Mark(mark)) => Some((event, mark)),
                        _ => None,
                    }
                })
            })
            .collect();
        assert_eq!(marks.len(), 2);
        assert_eq!(
            serde_json::to_vec(&EventPayload::Mark(*marks[0].1))?,
            serde_json::to_vec(&original.body)?
        );
        assert_eq!(marks[0].0.ingest_seq, original.envelope.ingest_seq);
        assert_eq!(marks[0].0.received_at, original.envelope.received_at);
        assert_eq!(marks[0].0.event_id, original.envelope.event_id);
        assert_eq!(marks[1].1.open_time, minute(3));
        let next = match source {
            MarkSource::MarkWs => marks[1].1.ws,
            _ => marks[1].1.sampled,
        }
        .ok_or("new full sample minute")?;
        assert_eq!(
            (next.open, next.high, next.low, next.close),
            (
                kernel_fixture::px(111.0),
                kernel_fixture::px(115.0),
                kernel_fixture::px(111.0),
                kernel_fixture::px(115.0),
            )
        );
    }
    Ok(())
}

#[test]
fn late_sample_after_timer_finalization_still_refuses_source_correction_and_lookahead()
-> Fallible<()> {
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let mut core = core();
    let mut sink = AcceptCut::new()?;
    let mut session = DecisionSession::new(&mut kernel, minute(0), policy())?;
    first_cut(&mut core, &mut session, &mut sink)?;
    feed(
        &mut core,
        &mut session,
        IngestInput::WsConnected {
            route: WsRoute::Market,
            epoch: 1,
            pairs: BTreeSet::from([(Symbol::BTC, WsStreamKind::MarkPrice1s)]),
            at: Ts(minute(1).0 + 4 * Dur::SECOND.0),
        },
    )?;
    for second in [70, 130, 140] {
        let at = Ts(minute(0).0 + second * Dur::SECOND.0);
        feed(
            &mut core,
            &mut session,
            sample(at, Ts(at.0 + 1000), 1, "103"),
        )?;
    }
    let timer = Ts(minute(3).0 + policy().mark_close_grace.0 + Dur::SECOND.0);
    assert!(session.execute_ready(&mut core, &mut sink, timer)?);
    let original = session.capture_snapshot_checked(&core, timer, limits())?;
    let core_dto = core.capture_snapshot_checked(timer, limits())?;
    let receipt = Ts(timer.0 + 1000);
    // The original close grace is one minute: a hardcoded +240 s source is already in the
    // past at this receipt. Build genuine lookahead relative to the actual observation.
    let future_source = receipt.checked_add(Dur::SECOND)?;
    assert!(future_source > receipt);
    for (source_at, price, expected) in [
        (
            Ts(minute(0).0 + 139 * Dur::SECOND.0),
            "104",
            "mark sample correction/out-of-order source time",
        ),
        (
            Ts(minute(0).0 + 140 * Dur::SECOND.0),
            "104",
            "mark sample correction/out-of-order source time",
        ),
        (
            future_source,
            "104",
            "decision source receipt/sequence is invalid",
        ),
    ] {
        let mut restored = DecisionInputs::restore_snapshot_checked(
            original.inputs.clone(),
            timer,
            minute(0),
            policy(),
            limits(),
        )?;
        let mut restored_core = RecorderCore::restore_snapshot_checked(
            core_dto.clone(),
            timer,
            &LivePolicy::initial(),
            &RecorderPolicy::initial(),
            original.last_position.as_ref(),
            None,
            limits(),
        )?;
        let input = sample(source_at, receipt, 1, price);
        let error = match restored_core.apply_input_observed(input, &mut Capture, &mut restored) {
            Err(error) => error,
            Ok(transitions) => return Err(format!(
                "source {source_at:?} at receipt {receipt:?} admitted correction/lookahead: {transitions:?}"
            ).into()),
        };
        assert!(error.to_string().contains(expected), "{error}");
    }
    Ok(())
}
