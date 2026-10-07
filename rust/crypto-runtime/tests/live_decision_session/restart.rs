//! Restart backfill is late at its own sequential boundary; original observations stay intact.
#[path = "restart/effects.rs"]
mod effects;
#[path = "restart/marks.rs"]
mod marks;

use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::live::normalize::SequencedFrame;
use crypto_runtime::live::recorder::session::DecisionSessionSnapshot;

fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 10_000,
        max_string_bytes: 100_000,
    }
}

fn minute(number: i64) -> Ts {
    Ts(SYNTH_START + number * MINUTE)
}

fn first_cut(
    core: &mut RecorderCore,
    session: &mut DecisionSession<'_, '_>,
    sink: &mut AcceptCut,
) -> Fallible<()> {
    for (index, symbol) in CORE_SYMBOLS.into_iter().enumerate() {
        feed(
            core,
            session,
            rest_bar(
                symbol,
                minute(0),
                Ts(minute(1).0 + 1000 * (index as i64 + 1)),
                "101",
            )?,
        )?;
    }
    assert!(session.execute_ready(core, sink, Ts(minute(1).0 + 3 * Dur::SECOND.0))?);
    Ok(())
}

struct Observed<'s, 'k, 'a> {
    session: &'s mut DecisionSession<'k, 'a>,
    last: Option<u64>,
}
impl FrameObserver for Observed<'_, '_, '_> {
    fn observe_frame(&mut self, frame: &SequencedFrame) -> Result<(), LiveError> {
        self.last = frame.event.envelope.ingest_seq;
        self.session.observe_frame(frame)
    }
}

fn feed_observed(
    core: &mut RecorderCore,
    session: &mut DecisionSession<'_, '_>,
    input: IngestInput,
) -> Fallible<u64> {
    let mut observer = Observed {
        session,
        last: None,
    };
    core.apply_input_observed(input, &mut Capture, &mut observer)?;
    Ok(observer.last.ok_or("native frame sequence missing")?)
}

#[test]
fn restart_late_fence_survives_json_and_catchup_then_allows_future_fresh_bar() -> Fallible<()> {
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let mut core = core();
    let mut sink = AcceptCut::new()?;
    let mut session = DecisionSession::new(&mut kernel, minute(0), policy())?;
    first_cut(&mut core, &mut session, &mut sink)?;
    let original_receipt = Ts(minute(2).0 + Dur::SECOND.0);
    let observed_max = feed_observed(
        &mut core,
        &mut session,
        rest_bar(Symbol::BTC, minute(1), original_receipt, "102")?,
    )?;
    let mut observations =
        BTreeMap::from([((Symbol::BTC, minute(1)), (original_receipt, observed_max))]);
    let restart_at = Ts(minute(3).0 + 5 * Dur::SECOND.0);
    let before = session.capture_snapshot_checked(&core, restart_at, limits())?;
    let rows_before = sink.records.clone();
    let seeds = session.prepare_transport_restart(&mut core, restart_at)?;
    assert_eq!(seeds.len(), WsRoute::ALL.len());
    assert_eq!(session.committed_cuts(), 1);
    assert_eq!(
        sink.records, rows_before,
        "restart preparation cannot append a decision"
    );
    let after = session.capture_snapshot_checked(&core, restart_at, limits())?;
    assert_eq!(after.inputs.recovery_late_through, Some(minute(3)));
    assert_eq!(before.inputs.bars, after.inputs.bars);
    assert_eq!(
        serde_json::to_vec(&before.inputs.pending)?,
        serde_json::to_vec(&after.inputs.pending)?
    );
    let pending = after
        .inputs
        .pending
        .first()
        .ok_or("pending original BTC bar")?;
    assert_eq!(pending.envelope.received_at, original_receipt);
    assert_eq!(pending.envelope.ingest_seq, Some(observed_max));
    assert!(matches!(&pending.body,EventPayload::Bar(bar) if !bar.late));
    for fence in [minute(4), Ts(minute(3).0 + 1)] {
        let mut malformed = after.inputs.clone();
        malformed.recovery_late_through = Some(fence);
        assert!(
            DecisionInputs::restore_snapshot_checked(
                malformed,
                restart_at,
                minute(0),
                policy(),
                limits()
            )
            .is_err()
        );
    }
    let core_dto = core.capture_snapshot_checked(restart_at, limits())?;
    let bytes = serde_json::to_vec(&after)?;
    let dto: DecisionSessionSnapshot = serde_json::from_slice(&bytes)?;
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
        bytes,
        serde_json::to_vec(&session.capture_snapshot_checked(&core, restart_at, limits())?)?
    );
    // A later receipt of the same raw bar cannot replace the original pending identity.
    feed(
        &mut core,
        &mut session,
        rest_bar(
            Symbol::BTC,
            minute(1),
            Ts(minute(3).0 + 11 * Dur::SECOND.0),
            "102",
        )?,
    )?;
    let duplicated =
        session.capture_snapshot_checked(&core, Ts(minute(3).0 + 11 * Dur::SECOND.0), limits())?;
    assert_eq!(
        serde_json::to_vec(&duplicated.inputs.pending)?,
        serde_json::to_vec(&after.inputs.pending)?
    );
    assert_eq!(duplicated.inputs.bars, after.inputs.bars);
    assert!(session.execute_ready(&mut core, &mut sink, Ts(minute(3).0 + 12 * Dur::SECOND.0))?);
    for (index, symbol) in CORE_SYMBOLS.into_iter().enumerate() {
        let receipt = Ts(minute(3).0 + 1000 * (index as i64 + 1));
        let sequence = feed_observed(
            &mut core,
            &mut session,
            rest_bar(symbol, minute(2), receipt, "103")?,
        )?;
        observations.insert((symbol, minute(2)), (receipt, sequence));
    }
    let pending_catchup =
        session.capture_snapshot_checked(&core, Ts(minute(3).0 + 13 * Dur::SECOND.0), limits())?;
    assert!(
        pending_catchup
            .inputs
            .pending
            .iter()
            .all(|p| matches!(&p.body, EventPayload::Bar(bar) if !bar.late))
    );
    assert!(session.execute_ready(&mut core, &mut sink, Ts(minute(3).0 + 13 * Dur::SECOND.0))?);
    for (index, symbol) in CORE_SYMBOLS.into_iter().enumerate() {
        let receipt = Ts(minute(4).0 + 1000 * (index as i64 + 1));
        let sequence = feed_observed(
            &mut core,
            &mut session,
            rest_bar(symbol, minute(3), receipt, "104")?,
        )?;
        observations.insert((symbol, minute(3)), (receipt, sequence));
    }
    assert!(session.execute_ready(&mut core, &mut sink, Ts(minute(4).0 + 3 * Dur::SECOND.0))?);
    let cuts = crypto_runtime::decision_tape::decode_steps(&sink.records)?;
    assert_eq!(cuts.len(), 4);
    for (number, expected_late, expected_bars) in [(2, true, 1), (3, true, 5), (4, false, 5)] {
        let step = &cuts[(number - 1) as usize];
        assert_eq!(step.batch.boundary, minute(number));
        let bars: Vec<_> = step
            .batch
            .events
            .iter()
            .filter_map(|event| match step.payloads.get(&event.event_id) {
                Some(EventPayload::Bar(bar)) => Some((event, bar)),
                _ => None,
            })
            .collect();
        assert_eq!(bars.len(), expected_bars);
        for (event, bar) in &bars {
            assert_eq!(
                bar.close_time()?,
                step.batch.boundary,
                "test must cover close == next boundary"
            );
            assert_eq!(bar.late, expected_late);
            let (receipt, sequence) = observations[&(bar.series_id.symbol, bar.open_time)];
            assert_eq!(event.received_at, receipt);
            assert_eq!(event.ingest_seq, Some(sequence));
        }
        if number == 2 {
            assert_eq!(bars[0].0.received_at, original_receipt);
            assert_eq!(bars[0].0.ingest_seq, Some(observed_max));
        }
    }
    assert_eq!(session.pending_count(), 0);
    Ok(())
}

#[test]
fn failed_restart_clock_or_native_epoch_exhaustion_preserves_both_owner_bytes() -> Fallible<()> {
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let mut core = core();
    let mut sink = AcceptCut::new()?;
    let mut session = DecisionSession::new(&mut kernel, minute(0), policy())?;
    first_cut(&mut core, &mut session, &mut sink)?;
    feed(
        &mut core,
        &mut session,
        rest_bar(
            Symbol::BTC,
            minute(1),
            Ts(minute(2).0 + Dur::SECOND.0),
            "102",
        )?,
    )?;
    for epoch_exhaustion in [false, true] {
        let observation = Ts(minute(3).0 + 21 * Dur::SECOND.0);
        if epoch_exhaustion {
            feed(
                &mut core,
                &mut session,
                IngestInput::WsConnected {
                    route: WsRoute::Market,
                    epoch: u64::MAX,
                    pairs: BTreeSet::new(),
                    at: observation,
                },
            )?;
        } else {
            // This poll is not a decision input. Input preflight permits +150 s, while the
            // recorder's observed clock already reached +200 s and must refuse atomically.
            feed(
                &mut core,
                &mut session,
                IngestInput::RestPolled {
                    endpoint: RestEndpoint::FundingRate,
                    symbol: Symbol::BTC,
                    frames: Vec::new(),
                    trade_poll: None,
                    at: Ts(minute(3).0 + 20 * Dur::SECOND.0),
                },
            )?;
        }
        let core_before =
            serde_json::to_vec(&core.capture_snapshot_checked(observation, limits())?)?;
        let session_before =
            serde_json::to_vec(&session.capture_snapshot_checked(&core, observation, limits())?)?;
        let rows_before = sink.records.clone();
        let refused_at = if epoch_exhaustion {
            observation
        } else {
            Ts(minute(2).0 + 30 * Dur::SECOND.0)
        };
        let error = session
            .prepare_transport_restart(&mut core, refused_at)
            .err()
            .ok_or("restart unexpectedly accepted")?;
        if !epoch_exhaustion {
            assert!(
                error
                    .to_string()
                    .contains("restart precedes observed state"),
                "{error}"
            );
        }
        assert_eq!(
            serde_json::to_vec(&core.capture_snapshot_checked(observation, limits())?)?,
            core_before
        );
        assert_eq!(
            serde_json::to_vec(&session.capture_snapshot_checked(&core, observation, limits())?)?,
            session_before
        );
        assert_eq!(sink.records, rows_before);
        assert_eq!(session.committed_cuts(), 1);
    }
    Ok(())
}
