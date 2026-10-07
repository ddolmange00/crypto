//! Transport lifecycle facts do not grant data availability or rewrite old receipts.
#[path = "f22_workers/native.rs"]
mod native;
use super::*;
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::live::census::{CensusKey, CensusSource};
use crypto_runtime::live::ingest::{TransportWorker, WorkerTermination};
use crypto_runtime::live::recorder::core::{RecorderCoreSnapshot, WorkerHealthState};

fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 4096,
        max_string_bytes: 100_000,
    }
}

fn read_state(core: &RecorderCore, worker: TransportWorker) -> Fallible<WorkerHealthState> {
    Ok(core
        .read_worker_health()
        .ok_or("armed book")?
        .rows
        .iter()
        .find(|row| row.worker == worker)
        .ok_or("bounded worker row")?
        .state)
}

#[derive(Default)]
struct FaultTapeRefusal {
    attempts: usize,
}
impl crypto_runtime::live::recorder::decision_sink::IngestSequenceSink for FaultTapeRefusal {
    fn allocate_ingest_sequence(&mut self, minimum: u64, _: Ts) -> Result<u64, LiveError> {
        Ok(minimum) // Synthetic grant isolates this fixture's failure at the actual marker ACK.
    }
}
macro_rules! refuse_unexpected_rollup {
    ($name:ident $(,$argument:ident:$kind:ty)*) => {
        fn $name(&mut self, $(_: $kind),*) -> Result<(), LiveError> {
            Err(LiveError::Frame { detail: concat!("unexpected fault rollup: ", stringify!($name)).into() })
        }
    };
}
impl RollupSink for FaultTapeRefusal {
    fn write_ahead(&mut self, record: &TapeRecord) -> Result<(), LiveError> {
        if crypto_runtime::decision_tape::decode_worker_fault(record)
            .map_err(|error| LiveError::Frame {
                detail: error.to_string(),
            })?
            .is_none()
        {
            return Err(LiveError::Frame {
                detail: "expected original lifecycle marker".into(),
            });
        }
        self.attempts += 1;
        Err(LiveError::Sink {
            detail: "isolated original fault Tape refusal".into(),
        })
    }
    refuse_unexpected_rollup!(record_bar, symbol:Symbol, row:BarRow);
    refuse_unexpected_rollup!(record_mark, symbol:Symbol, row:MarkRow);
    refuse_unexpected_rollup!(record_trade_minute, symbol:Symbol, row:TradeMinute);
    refuse_unexpected_rollup!(record_open_interest, symbol:Symbol, row:OpenInterestRow);
    refuse_unexpected_rollup!(record_premium, symbol:Symbol, row:PremiumRow);
    refuse_unexpected_rollup!(record_context, row:crypto_runtime::live::recorder::context::ContextRow);
    refuse_unexpected_rollup!(release_due, at:Ts);
}

#[test]
fn f22_fault_capture_refusal_preserves_health_and_blocks_following_native_cut() -> Fallible<()> {
    let mut core = core();
    let seed = Ts(SYNTH_START);
    core.arm_worker_supervision(seed)?;
    let before = core.read_worker_health().cloned();
    let mut sink = FaultTapeRefusal::default();
    assert!(
        core.apply_input(
            IngestInput::WorkerTerminated {
                worker: TransportWorker::Ws(WsRoute::Market),
                cause: WorkerTermination::Panicked,
                at: seed.checked_add(Dur::SECOND)?,
            },
            &mut sink
        )
        .is_err()
    );
    assert_eq!(sink.attempts, 1);
    assert_eq!(
        core.read_worker_health().cloned(),
        before,
        "unacknowledged fault is not applied"
    );
    assert!(core.last_decision_position_checked().is_err());
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let chain = *kernel.chain();
    let at = Ts(seed.0 + MINUTE + 3 * Dur::SECOND.0);
    let cut = DecisionInputs::new(seed, policy())?
        .prepare(at)?
        .ok_or("original timeout cut")?;
    let mut tape = AcceptCut::new()?;
    assert!(
        core.execute_decision_cut(&mut kernel, &mut tape, &cut)
            .is_err()
    );
    assert_eq!(*kernel.chain(), chain);
    assert!(tape.records.is_empty());
    Ok(())
}

#[test]
fn f22_original_old_receipt_cannot_recover_before_actual_post_restart_census_hold() -> Fallible<()>
{
    let mut core = core();
    let started = Ts(SYNTH_START);
    let fault = Ts(SYNTH_START + 5 * MINUTE + Dur::SECOND.0);
    let worker = TransportWorker::Rest(RestEndpoint::Klines1m);
    core.arm_worker_supervision(started)?;
    core.apply_input(
        IngestInput::WorkerTerminated {
            worker,
            cause: WorkerTermination::UnexpectedReturn,
            at: fault,
        },
        &mut Capture,
    )?;
    let original = Ts(SYNTH_START + MINUTE + Dur::SECOND.0);
    for symbol in CORE_SYMBOLS {
        feed(
            &mut core,
            &mut (),
            rest_bar(symbol, started, original, "101")?,
        )?;
    }
    assert_eq!(read_state(&core, worker)?, WorkerHealthState::Terminated);
    for symbol in CORE_SYMBOLS {
        assert_eq!(
            core.census().state(CensusKey {
                symbol,
                source: CensusSource::Rest(RestEndpoint::Klines1m),
            }),
            CapabilityState::Gapped
        );
    }
    assert!(
        core.read_worker_health()
            .ok_or("worker book")?
            .rows
            .iter()
            .find(|row| row.worker == worker)
            .ok_or("worker")?
            .source
            .is_none()
    );
    let interrupted = core.capture_snapshot_checked(fault, limits())?;
    let maximum = interrupted.sequencer.next.checked_sub(1);
    core = RecorderCore::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&interrupted)?)?,
        fault,
        &LivePolicy::initial(),
        &RecorderPolicy::initial(),
        None,
        maximum,
        limits(),
    )?;
    core.arm_worker_supervision(fault.checked_add(Dur(1))?)?;
    assert!(
        core.read_worker_health()
            .ok_or("restored fault book")?
            .rows
            .iter()
            .find(|row| row.worker == worker)
            .ok_or("original terminal owner")?
            .fault_pending,
        "cold arm preserves the real unresolved fault without inferring recovery"
    );
    let actual = fault.checked_add(Dur::SECOND)?;
    let open = crypto_domain::time::Tf::M1
        .bar_open(actual)?
        .checked_sub(Dur::MINUTE)?;
    for symbol in CORE_SYMBOLS {
        feed(&mut core, &mut (), rest_bar(symbol, open, actual, "102")?)?;
    }
    let hold = LivePolicy::initial().census.recover_hold;
    core.evaluate(Ts(actual.0 + hold.0 - 1), &mut Capture)?;
    assert_eq!(read_state(&core, worker)?, WorkerHealthState::Recovering);
    let held = actual.checked_add(hold)?;
    core.evaluate(held, &mut Capture)?;
    assert_eq!(read_state(&core, worker)?, WorkerHealthState::Ready);
    assert!(
        !core
            .read_worker_health()
            .ok_or("book")?
            .rows
            .iter()
            .find(|row| row.worker == worker)
            .ok_or("worker")?
            .fault_pending
    );
    assert!(
        !core.read_worker_health().ok_or("worker book")?.is_ready(),
        "other unobserved tasks cannot be inferred healthy from this REST recovery"
    );
    // A delayed duplicate still owns its original receipt; the native owner clock stays held.
    feed(
        &mut core,
        &mut (),
        rest_bar(Symbol::BTC, open, actual.checked_add(Dur(1))?, "102")?,
    )?;
    let snapshot = core.capture_snapshot_checked(held, limits())?;
    assert_eq!(snapshot.schema, "crypto.v3.RecorderCore.v3");
    let maximum = snapshot.sequencer.next.checked_sub(1);
    let mut restored = RecorderCore::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&snapshot)?)?,
        held,
        &LivePolicy::initial(),
        &RecorderPolicy::initial(),
        None,
        maximum,
        limits(),
    )?;
    assert_eq!(restored.read_worker_health(), core.read_worker_health());
    let restarted = held.checked_add(Dur::SECOND)?;
    restored.arm_worker_supervision(restarted)?;
    assert_eq!(
        read_state(&restored, worker)?,
        WorkerHealthState::AwaitingData
    );
    assert!(!restored.read_worker_health().ok_or("book")?.is_ready());
    Ok(())
}

#[test]
fn f22_old_wire_is_unarmed_and_v3_bounded_owner_clock_schema_are_checked() -> Fallible<()> {
    let mut core = core();
    let started = Ts(SYNTH_START);
    let old = core.capture_snapshot_checked(started, limits())?;
    assert_eq!(old.schema, "crypto.v3.RecorderCore.v2");
    let wire = serde_json::to_value(&old)?;
    assert!(
        wire.get("worker_health").is_none(),
        "original v2 canonical DTO omits new field"
    );
    let decoded: RecorderCoreSnapshot = serde_json::from_value(wire.clone())?;
    assert_eq!(serde_json::to_vec(&decoded)?, serde_json::to_vec(&old)?);
    let mut restored = RecorderCore::restore_snapshot_checked(
        decoded,
        started,
        &LivePolicy::initial(),
        &RecorderPolicy::initial(),
        None,
        None,
        limits(),
    )?;
    assert!(
        restored.read_worker_health().is_none(),
        "legacy absence is never delivered-data proof"
    );
    restored.arm_worker_supervision(started)?;
    assert!(!restored.read_worker_health().ok_or("book")?.is_ready());
    core.arm_worker_supervision(started)?;
    let snapshot = core.capture_snapshot_checked(started, limits())?;
    assert_eq!(
        snapshot.worker_health.as_ref().ok_or("book")?.rows.len(),
        TransportWorker::COUNT
    );
    for case in 0..7 {
        let mut bad = snapshot.clone();
        match case {
            0 => {
                bad.worker_health.as_mut().ok_or("book")?.rows.pop();
            }
            1 => {
                bad.worker_health.as_mut().ok_or("book")?.rows[0].worker =
                    TransportWorker::Rest(RestEndpoint::DepthSnapshot);
            }
            2 => {
                bad.worker_health.as_mut().ok_or("book")?.rows[0].observed_at = Ts(started.0 + 1);
            }
            3 => {
                bad.schema = "crypto.v3.RecorderCore.v2".into();
            }
            4 => {
                bad.worker_health = None;
            }
            5 => {
                bad.worker_health.as_mut().ok_or("book")?.rows[0].fault_pending = true;
            }
            _ => {
                let row = &mut bad.worker_health.as_mut().ok_or("book")?.rows[0];
                row.state = WorkerHealthState::Ready;
                row.fault_pending = true;
            }
        }
        assert!(
            RecorderCore::restore_snapshot_checked(
                bad,
                started,
                &LivePolicy::initial(),
                &RecorderPolicy::initial(),
                None,
                None,
                limits(),
            )
            .is_err(),
            "malformed bounded worker owner case {case}"
        );
    }
    assert!(
        serde_json::from_value::<RecorderCoreSnapshot>(
            json!({"schema":"crypto.v3.RecorderCore.v3","invented_worker_state":true})
        )
        .is_err()
    );
    Ok(())
}

#[test]
fn f22_lifecycle_failure_is_written_to_original_r11_cut_and_tape_refusal_blocks_kernel()
-> Fallible<()> {
    let config = kernel_config()?;
    let seed = Ts(SYNTH_START);
    let at = Ts(seed.0 + MINUTE + 3 * Dur::SECOND.0);
    let worker = TransportWorker::Ws(WsRoute::Market);
    let make_core = || -> Fallible<RecorderCore> {
        let mut owner = core();
        owner.arm_worker_supervision(seed)?;
        owner.apply_input(
            IngestInput::WorkerTerminated {
                worker,
                cause: WorkerTermination::Panicked,
                at: seed.checked_add(Dur::SECOND)?,
            },
            &mut Capture,
        )?;
        Ok(owner)
    };
    let base = DecisionInputs::new(seed, policy())?
        .prepare(at)?
        .ok_or("original timeout cut")?;
    let mut failed_core = make_core()?;
    let mut failed_kernel = Kernel::create_owned(&config, sources()?, None)?;
    let before = failed_kernel.state().build_summary();
    let chain = *failed_kernel.chain();
    let mut refusal = RejectCut::default();
    assert!(
        failed_core
            .execute_decision_cut(&mut failed_kernel, &mut refusal, &base)
            .is_err()
    );
    assert_eq!(refusal.attempts, 1);
    assert_eq!(failed_kernel.state().build_summary(), before);
    assert_eq!(*failed_kernel.chain(), chain);
    let mut sink = AcceptCut::new()?;
    assert!(
        failed_core
            .execute_decision_cut(&mut failed_kernel, &mut sink, &base)
            .is_err()
    );
    assert!(sink.records.is_empty());
    let mut owner = make_core()?;
    let mut native = Kernel::create_owned(&config, sources()?, None)?;
    owner.execute_decision_cut(&mut native, &mut sink, &base)?;
    let stored: Vec<_> = sink
        .records
        .iter()
        .enumerate()
        .map(|(index, record)| crypto_store::tape::StoredTapeRecord {
            tape_seq: index as u64 + 1,
            record: record.clone(),
        })
        .collect();
    let cuts = crypto_runtime::decision_tape::decode_recorder_steps(
        &stored,
        Some((1, stored.last().ok_or("original physical cut")?.tape_seq)),
    )?;
    assert_eq!(cuts.len(), 1);
    let envelope = cuts[0].batch.events.iter().find(|envelope| {
        envelope.symbol.is_none() && matches!(cuts[0].payloads.get(&envelope.event_id),
            Some(EventPayload::Capability(fact)) if fact.capability == Capability::Ohlcv1m && fact.state == CapabilityState::Degraded)
    }).ok_or("original global R11 lifecycle data gap")?;
    assert_eq!(envelope.available_at, seed.checked_add(Dur::SECOND)?);
    assert!(envelope.ingest_seq.is_some());
    assert_eq!(
        native
            .state()
            .capabilities
            .get(&(None, Capability::Ohlcv1m)),
        Some(&CapabilityState::Degraded)
    );
    let mut replay = Kernel::create_owned(&config, sources()?, None)?;
    replay.step(&cuts[0].batch, &cuts[0].payloads)?;
    assert_eq!(
        replay.state().build_summary(),
        native.state().build_summary()
    );
    assert_eq!(replay.chain(), native.chain());
    Ok(())
}
