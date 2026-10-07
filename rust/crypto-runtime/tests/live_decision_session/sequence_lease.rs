//! Actual Store/Tape namespace durability, including inputs absent from raw capture.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::live::recorder::decision_sink::IngestSequenceSink;
use crypto_store::tape::decode_ingest_lease;

fn raw(at: Ts, trade: bool) -> IngestInput {
    let text = if trade {
        json!({"e":"aggTrade","E":at.0/1000,"s":"BTCUSDT","a":10,"p":"100","q":"1","f":10,"l":10,"T":at.0/1000,"m":false})
    } else {
        json!({"e":"bookTicker","E":at.0/1000,"s":"BTCUSDT","u":10,"b":"100","B":"1","a":"101","A":"1","T":at.0/1000})
    };
    IngestInput::WsFrame {
        route: if trade {
            WsRoute::Market
        } else {
            WsRoute::Public
        },
        epoch: 1,
        delivery: WsDelivery {
            text: json!({"stream": if trade {"btcusdt@aggTrade"} else {"btcusdt@bookTicker"}, "data":text}).to_string(),
            received_at: at,
        },
    }
}

fn budget() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 100_000,
        max_string_bytes: 1_000_000,
    }
}

#[test]
fn uncaptured_inputs_burn_durable_lease_across_core_restore_and_store_reopen() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let at = Ts(SYNTH_START + 10 * Dur::SECOND.0);
    let mut core = core();
    let mut sink = StoreRollupSink::open(
        store_config(dir.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    core.apply_input(raw(at, false), &mut sink)?;
    core.apply_input(raw(Ts(at.0 + 1000), true), &mut sink)?;
    let saved_at = Ts(at.0 + 1000);
    let saved = core.capture_snapshot_checked(saved_at, budget())?;
    assert_eq!(saved.sequencer.next, 2);
    assert_eq!(core.counters().frames.values().sum::<u64>(), 2);
    sink.close(saved_at)?;
    let prefix = TapeReader::open(&dir.path().join("tape"))?
        .records()
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        prefix.len(),
        1,
        "raw public frames persist only their namespace lease"
    );
    let lease = decode_ingest_lease(&prefix[0].record)?.ok_or("durable lease")?;
    assert_eq!(lease.first, 0);
    assert_eq!(
        lease.end_exclusive,
        TapePolicy::default().ingest_sequence_block_size
    );
    let dto = serde_json::from_slice(&serde_json::to_vec(&saved)?)?;
    drop(core);
    let mut restored = RecorderCore::restore_snapshot_checked(
        dto,
        saved_at,
        &LivePolicy::initial(),
        &RecorderPolicy::initial(),
        None,
        Some(1),
        budget(),
    )?;
    let mut sink = StoreRollupSink::open(
        store_config(dir.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let cut_at = Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0);
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        for (index, symbol) in CORE_SYMBOLS.into_iter().enumerate() {
            restored.apply_input_observed(
                rest_bar(
                    symbol,
                    Ts(SYNTH_START),
                    Ts(cut_at.0 - Dur::SECOND.0 + i64::try_from(index)? * 1000),
                    "101",
                )?,
                &mut sink,
                &mut session,
            )?;
        }
        assert!(session.execute_ready(&mut restored, &mut sink, cut_at)?);
        assert_eq!(session.committed_cuts(), 1);
    }
    sink.close(cut_at)?;
    let rows = TapeReader::open(&dir.path().join("tape"))?
        .records()
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(&rows[..prefix.len()], prefix.as_slice());
    let leases = rows
        .iter()
        .map(|row| decode_ingest_lease(&row.record))
        .collect::<Result<Vec<_>, _>>()?
        .into_iter()
        .flatten()
        .collect::<Vec<_>>();
    assert_eq!(leases.len(), 2);
    assert_eq!(leases[1].first, lease.end_exclusive);
    let steps = crypto_runtime::decision_tape::decode_recorder_steps(
        &rows,
        Some((1, u64::try_from(rows.len())?)),
    )?;
    assert_eq!(steps.len(), 1);
    assert!(
        steps[0]
            .payloads
            .values()
            .any(|body| matches!(body, EventPayload::Capability(_)))
    );
    for envelope in &steps[0].batch.events {
        let seq = envelope.ingest_seq.ok_or("derived sequence")?;
        assert!(seq >= leases[1].first && seq < leases[1].end_exclusive);
    }
    Ok(())
}

#[test]
fn actual_store_lease_refusal_precedes_frame_owners_and_latches_core() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let mut config = store_config(dir.path());
    config.tape.zone.cap_bytes = 1;
    let mut sink =
        StoreRollupSink::open(config, &RecorderPolicy::initial(), Box::new(PlentyOfSpace))?;
    let mut core = core();
    let counters = core.counters().clone();
    let books = serde_json::to_vec(&core.books().capture_snapshot())?;
    let mut inputs = DecisionInputs::new(Ts(SYNTH_START), policy())?;
    let at = Ts(SYNTH_START + 10 * Dur::SECOND.0);
    let error = core
        .apply_input_observed(raw(at, false), &mut sink, &mut inputs)
        .err()
        .ok_or("lease must refuse")?;
    assert!(matches!(error, LiveError::Sink { .. }));
    assert_eq!(core.counters(), &counters);
    assert_eq!(serde_json::to_vec(&core.books().capture_snapshot())?, books);
    assert_eq!(inputs.pending_count(), 0);
    assert!(core.last_decision_position_checked().is_err());
    assert!(
        core.apply_input(raw(Ts(at.0 + 1000), true), &mut sink)
            .is_err()
    );
    assert_eq!(core.counters(), &counters);
    assert!(
        sink.allocate_ingest_sequence(0, at).is_err(),
        "real Tape zone refusal persists"
    );
    assert_eq!(
        TapeReader::open(&dir.path().join("tape"))?
            .records()
            .collect::<Result<Vec<_>, _>>()?
            .len(),
        0
    );
    Ok(())
}
