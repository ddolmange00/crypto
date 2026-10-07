//! JSON core and session component restore; the kernel stays owned, no process is started.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;

fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 1000,
        max_string_bytes: 100_000,
    }
}

fn observed_prefix(
    core: &mut RecorderCore,
    session: &mut DecisionSession<'_, '_>,
    sink: &mut AcceptCut,
) -> Fallible<()> {
    feed(
        core,
        session,
        IngestInput::WsConnected {
            route: WsRoute::Market,
            epoch: 1,
            pairs: BTreeSet::from([(Symbol::BTC, WsStreamKind::MarkPrice1s)]),
            at: Ts(SYNTH_START - MINUTE),
        },
    )?;
    for offset in [-50, 10] {
        feed(
            core,
            session,
            ws_sample(Ts(SYNTH_START + offset * Dur::SECOND.0), "101"),
        )?;
    }
    feed(
        core,
        session,
        rest_bar(
            Symbol::BTC,
            Ts(SYNTH_START),
            Ts(SYNTH_START + MINUTE + Dur::SECOND.0),
            "101",
        )?,
    )?;
    assert!(session.execute_ready(core, sink, Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0))?);
    // Original receipt predates the completed cut; dequeue order is still later.
    feed(
        core,
        session,
        rest_bar(
            Symbol::ETH,
            Ts(SYNTH_START),
            Ts(SYNTH_START + MINUTE + 2 * Dur::SECOND.0),
            "101",
        )?,
    )?;
    feed(
        core,
        session,
        ws_sample(Ts(SYNTH_START + MINUTE + 10 * Dur::SECOND.0), "105"),
    )?;
    feed(
        core,
        session,
        rest_bar(
            Symbol::BTC,
            Ts(SYNTH_START + MINUTE),
            Ts(SYNTH_START + 2 * MINUTE + Dur::SECOND.0),
            "102",
        )?,
    )?;
    Ok(())
}

#[test]
fn restored_session_pending_and_open_mark_continue_as_uninterrupted_twin() -> Fallible<()> {
    let config = kernel_config()?;
    let mut native = Kernel::create_owned(&config, sources()?, None)?;
    let mut restored = Kernel::create_owned(&config, sources()?, None)?;
    let mut native_core = core();
    let mut restored_core = core();
    let mut native_sink = AcceptCut::new()?;
    let mut restored_sink = AcceptCut::new()?;
    let cutoff = Ts(SYNTH_START + 2 * MINUTE + 2 * Dur::SECOND.0);
    let final_at = Ts(SYNTH_START + 2 * MINUTE + policy().mark_close_grace.0 + 3 * Dur::SECOND.0);
    let mut native_session = DecisionSession::new(&mut native, Ts(SYNTH_START), policy())?;
    observed_prefix(&mut native_core, &mut native_session, &mut native_sink)?;
    let dto = {
        let mut session = DecisionSession::new(&mut restored, Ts(SYNTH_START), policy())?;
        observed_prefix(&mut restored_core, &mut session, &mut restored_sink)?;
        assert_eq!(session.committed_cuts(), 1);
        // The next sample also emitted the prior observed mark after its first cut.
        assert_eq!(session.pending_count(), 5);
        let dto = session.capture_snapshot_checked(&restored_core, cutoff, limits())?;
        serde_json::from_slice::<crypto_runtime::live::recorder::session::DecisionSessionSnapshot>(
            &serde_json::to_vec(&dto)?,
        )?
    };
    let core_snapshot = restored_core.capture_snapshot_checked(cutoff, limits())?;
    let stored: Vec<_> = restored_sink
        .records
        .iter()
        .enumerate()
        .map(|(i, record)| crypto_store::tape::StoredTapeRecord {
            tape_seq: (i as u64) + 1,
            record: record.clone(),
        })
        .collect();
    let consumed = crypto_runtime::decision_tape::decode_stored_steps(
        &stored,
        Some((1, stored.len() as u64)),
    )?;
    let observed_max = consumed
        .iter()
        .flat_map(|cut| cut.batch.events.iter().filter_map(|e| e.ingest_seq))
        .chain(
            dto.inputs
                .pending
                .iter()
                .filter_map(|p| p.envelope.ingest_seq),
        )
        .max();
    assert_eq!(
        observed_max.map(|n| n + 1),
        Some(core_snapshot.sequencer.next)
    );
    restored_core = RecorderCore::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&core_snapshot)?)?,
        cutoff,
        &LivePolicy::initial(),
        &RecorderPolicy::initial(),
        dto.last_position.as_ref(),
        observed_max,
        limits(),
    )?;
    for case in 0..4 {
        let mut bad = dto.clone();
        match case {
            0 => {
                bad.last_position
                    .as_mut()
                    .ok_or("physical cut")?
                    .prefix_digest
                    .0[0] ^= 1
            }
            1 => bad.cuts += 1,
            2 => bad.kernel_ledger.chain_head.0[0] ^= 1,
            _ => bad.next_input_sequence += 1,
        }
        assert!(
            DecisionSession::restore_snapshot_checked(
                &mut restored,
                &restored_core,
                bad,
                cutoff,
                Ts(SYNTH_START),
                policy(),
                limits()
            )
            .is_err()
        );
    }
    let mut changed = policy();
    changed.max_pending_events += 1;
    assert!(
        DecisionSession::restore_snapshot_checked(
            &mut restored,
            &restored_core,
            dto.clone(),
            cutoff,
            Ts(SYNTH_START),
            changed,
            limits()
        )
        .is_err()
    );
    let mut restored_session = DecisionSession::restore_snapshot_checked(
        &mut restored,
        &restored_core,
        dto,
        cutoff,
        Ts(SYNTH_START),
        policy(),
        limits(),
    )?;
    for (core, session, sink) in [
        (&mut native_core, &mut native_session, &mut native_sink),
        (
            &mut restored_core,
            &mut restored_session,
            &mut restored_sink,
        ),
    ] {
        let mut sample = ws_sample(Ts(SYNTH_START + MINUTE + 40 * Dur::SECOND.0), "108");
        if let IngestInput::WsFrame { delivery, .. } = &mut sample {
            delivery.received_at = Ts(cutoff.0 + 500_000);
        }
        feed(core, session, sample)?;
        assert!(session.execute_ready(
            core,
            sink,
            Ts(SYNTH_START + 2 * MINUTE + 3 * Dur::SECOND.0)
        )?);
        feed(
            core,
            session,
            rest_bar(
                Symbol::BTC,
                Ts(SYNTH_START + 2 * MINUTE),
                Ts(SYNTH_START + 3 * MINUTE + Dur::SECOND.0),
                "103",
            )?,
        )?;
        assert!(session.execute_ready(core, sink, final_at)?);
        assert_eq!(session.committed_cuts(), 3);
        assert_eq!(session.pending_count(), 0);
    }
    assert_eq!(
        native_session.checkpoint_position_checked(final_at)?,
        restored_session.checkpoint_position_checked(final_at)?
    );
    assert_eq!(
        serde_json::to_vec(&native_session.capture_snapshot_checked(
            &native_core,
            final_at,
            limits()
        )?)?,
        serde_json::to_vec(&restored_session.capture_snapshot_checked(
            &restored_core,
            final_at,
            limits()
        )?)?
    );
    // Actual decoded correction makes the owner terminal; snapshot must not revive it.
    assert!(
        feed(
            &mut restored_core,
            &mut restored_session,
            rest_bar(
                Symbol::BTC,
                Ts(SYNTH_START + 2 * MINUTE),
                Ts(final_at.0 + 1000),
                "104"
            )?
        )
        .is_err()
    );
    assert!(
        restored_session
            .capture_snapshot_checked(&restored_core, Ts(final_at.0 + 1000), limits())
            .is_err()
    );
    drop(native_session);
    drop(restored_session);
    assert_eq!(native.chain(), restored.chain());
    assert_eq!(
        native.state().build_summary(),
        restored.state().build_summary()
    );
    assert_eq!(native_sink.records, restored_sink.records);
    let steps = crypto_runtime::decision_tape::decode_steps(&restored_sink.records)?;
    let late_eth: Vec<_> = steps.iter().flat_map(|step| step.batch.events.iter().map(move |event| (step,event)))
        .filter(|(step,event)| matches!(&step.payloads[&event.event_id], EventPayload::Bar(bar) if bar.series_id.symbol == Symbol::ETH && bar.late))
        .collect();
    assert_eq!(late_eth.len(), 1);
    assert_eq!(
        late_eth[0].1.received_at,
        Ts(SYNTH_START + MINUTE + 2 * Dur::SECOND.0)
    );
    Ok(())
}

#[test]
fn restored_retained_edge_late_bar_consumes_once_and_ignores_retransmission() -> Fallible<()> {
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let mut core = core();
    let mut sink = AcceptCut::new()?;
    let mut retained = policy();
    retained.retained_minutes = 1;
    let first_at = Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0);
    let receipt = Ts(SYNTH_START + MINUTE + 2 * Dur::SECOND.0);
    let cutoff = Ts(first_at.0 + 1000);
    let dto = {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), retained)?;
        feed(
            &mut core,
            &mut session,
            rest_bar(
                Symbol::BTC,
                Ts(SYNTH_START),
                Ts(SYNTH_START + MINUTE + Dur::SECOND.0),
                "101",
            )?,
        )?;
        assert!(session.execute_ready(&mut core, &mut sink, first_at)?);
        // close == retained floor, although open is one minute before it.
        feed(
            &mut core,
            &mut session,
            rest_bar(Symbol::ETH, Ts(SYNTH_START), receipt, "102")?,
        )?;
        assert_eq!(session.pending_count(), 2);
        let dto = session.capture_snapshot_checked(&core, cutoff, limits())?;
        serde_json::from_slice::<crypto_runtime::live::recorder::session::DecisionSessionSnapshot>(
            &serde_json::to_vec(&dto)?,
        )?
    };
    let mut session = DecisionSession::restore_snapshot_checked(
        &mut kernel,
        &core,
        dto,
        cutoff,
        Ts(SYNTH_START),
        retained,
        limits(),
    )?;
    feed(
        &mut core,
        &mut session,
        rest_bar(Symbol::ETH, Ts(SYNTH_START), receipt, "102")?,
    )?;
    assert_eq!(
        session.pending_count(),
        2,
        "retained identity suppresses retransmission before consume"
    );
    assert!(session.execute_ready(
        &mut core,
        &mut sink,
        Ts(SYNTH_START + 2 * MINUTE + 3 * Dur::SECOND.0)
    )?);
    assert_eq!(session.pending_count(), 0);
    assert_eq!(session.committed_cuts(), 2);
    let steps = crypto_runtime::decision_tape::decode_steps(&sink.records)?;
    assert_eq!(steps.len(), 2);
    let eth:Vec<_>=steps[1].batch.events.iter().filter(|event|matches!(&steps[1].payloads[&event.event_id],EventPayload::Bar(bar) if bar.series_id.symbol==Symbol::ETH)).collect();
    assert_eq!(eth.len(), 1);
    assert_eq!(eth[0].received_at, receipt);
    assert!(
        matches!(&steps[1].payloads[&eth[0].event_id],EventPayload::Bar(bar) if bar.late && bar.open_time==Ts(SYNTH_START))
    );
    Ok(())
}
