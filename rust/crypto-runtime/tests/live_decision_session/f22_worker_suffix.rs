//! Original fault Capture survives a crash before the next CP; no transport or trade is started.
use super::checkpoint::writer;
use super::*;
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::decision_tape::{WorkerFaultOwner, decode_worker_fault};
use crypto_runtime::kernel::ledger::{LedgerSink, LedgerSinkError};
use crypto_runtime::kernel::snapshot::KernelSnapshotLimits;
use crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits;
use crypto_runtime::live::census::{CensusKey, CensusSource};
use crypto_runtime::live::ingest::{
    AggTradePageReceipt, AggTradePollReceipt, TransportWorker, WorkerTermination,
};
use crypto_runtime::live::normalize::{DecodedFrame, MarketPayload};
use crypto_runtime::live::recorder::checkpoint::{
    RecorderCheckpointLimits, recovery::recover_recorder_from_checkpoint,
};
use crypto_runtime::live::recorder::core::{WorkerHealthRow, WorkerHealthState};
use crypto_runtime::live::recorder::inputs::DecisionInputsSnapshot;
use crypto_runtime::live::recorder::resident::ResidentPolicy;
use crypto_runtime::recovery::full_state::CheckpointRecovery;
use crypto_shadow::protection::ProtectionSnapshotLimits;
use crypto_store::checkpoint::CheckpointLimits;
use crypto_store::lake::{
    LakeReadGuard, OpenInterestHistRow, PublicationBudget, PublicationDisposition,
    PublicationHistory, PublicationRequest, StagingWindow,
};
use crypto_store::ledger::{CheckpointFile, TransitionRecord};
use std::cell::Cell;
use std::rc::Rc;

const ENDPOINT: RestEndpoint = RestEndpoint::OpenInterestHist5m;

/// Inject only a native append failure after the original Tape ACK. All successful writes
/// and the original full CP pointer use the existing WriterSink unchanged.
struct BeforeNativeCommit {
    writer: WriterSink,
    fail: Rc<Cell<bool>>,
}
impl LedgerSink for BeforeNativeCommit {
    fn append(&mut self, rows: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if self.fail.get() {
            return Err(LedgerSinkError::Failed(
                "fixture crash before native commit".into(),
            ));
        }
        self.writer.append(rows)
    }
    fn append_checkpoint(&mut self, file: CheckpointFile, at: Ts) -> Result<(), LedgerSinkError> {
        self.writer.append_checkpoint(file, at)
    }
}

fn limits() -> RecorderCheckpointLimits {
    RecorderCheckpointLimits {
        artifact: CheckpointLimits {
            max_file_bytes: 64 << 20,
            max_frame_bytes: 4 << 20,
            max_frame_uncompressed_bytes: 4 << 20,
            max_tokens: 1_000_000,
            max_text_bytes: 32 << 20,
            max_scalar_bytes: 65536,
            max_depth: 128,
            frame_rows: 4096,
            frame_text_bytes: 65536,
        },
        kernel: KernelSnapshotLimits {
            owner: SnapshotLimits {
                max_entries: 100_000,
                max_string_bytes: 100_000,
            },
            campaign: CampaignSnapshotLimits {
                max_entries: 100_000,
                max_string_bytes: 100_000,
                protection: ProtectionSnapshotLimits {
                    max_pending_minutes: 1000,
                    max_line_history: 1000,
                    max_filled_versions: 1000,
                },
            },
        },
        live: SnapshotLimits {
            max_entries: 100_000,
            max_string_bytes: 100_000,
        },
    }
}

fn resident_policy() -> ResidentPolicy {
    ResidentPolicy {
        stream: StreamLimits {
            max_bars_per_tf: 1024,
            max_zones: 4096,
            max_revisions: 16384,
            max_live_members: 4096,
        },
        inputs: policy(),
        live: LivePolicy::initial(),
        recorder: RecorderPolicy::initial(),
    }
}

fn fault_row(core: &RecorderCore) -> Fallible<&WorkerHealthRow> {
    Ok(core
        .read_worker_health()
        .ok_or("original fault book")?
        .rows
        .iter()
        .find(|row| row.worker == TransportWorker::Rest(ENDPOINT))
        .ok_or("original fault owner")?)
}

fn pending_ids(snapshot: &DecisionInputsSnapshot) -> Vec<crypto_domain::ids::EventId> {
    snapshot
        .pending
        .iter()
        .map(|p| p.envelope.event_id)
        .collect()
}

fn statistics(symbol: Symbol, receipt: Ts) -> Fallible<IngestInput> {
    let request = PublicRestRequest::futures_data_5m(ENDPOINT, symbol, 2)?;
    let body = json!([{
        "symbol":symbol.binance_um_code(),
        "timestamp":receipt.0.div_euclid(5 * MINUTE) * (5 * MINUTE) / 1000,
        "sumOpenInterest":"100", "sumOpenInterestValue":"10000",
    }]);
    Ok(IngestInput::RestPolled {
        endpoint: ENDPOINT,
        symbol,
        frames: decode_rest_body(&request, body.to_string().as_bytes(), receipt)?,
        trade_poll: None,
        at: receipt,
    })
}

fn original_statistics_recurrence(original: &DecodedFrame, receipt: Ts) -> Fallible<IngestInput> {
    let input = statistics(original.symbol, receipt)?;
    let IngestInput::RestPolled {
        endpoint,
        frames,
        at,
        ..
    } = &input
    else {
        return Err("original recurring R12 input".into());
    };
    assert_eq!(*endpoint, ENDPOINT);
    assert_eq!(*at, receipt);
    assert_eq!(frames.len(), 1);
    let frame = frames.first().ok_or("original recurring R12 frame")?;
    assert_eq!(frame.symbol, original.symbol);
    assert_eq!(frame.source, original.source);
    assert_eq!(frame.stream, original.stream);
    assert_eq!(frame.class, original.class);
    assert_eq!(frame.tf, original.tf);
    assert_eq!(frame.payload, original.payload);
    assert_eq!(frame.payload_hash, original.payload_hash);
    assert_eq!(frame.source_event_time, original.source_event_time);
    assert_eq!(frame.venue_seq, original.venue_seq);
    assert_eq!(frame.received_at, receipt);
    Ok(input)
}

fn empty_trade_page(symbol: Symbol, at: Ts) -> Fallible<IngestInput> {
    let limit = LivePolicy::initial().rest_poll.agg_trades_limit;
    let request = PublicRestRequest::agg_trades(symbol, None, limit)?;
    Ok(IngestInput::RestPolled {
        endpoint: RestEndpoint::AggTrades,
        symbol,
        frames: decode_rest_body(&request, b"[]", at)?,
        trade_poll: Some(AggTradePollReceipt {
            limit,
            pages: vec![AggTradePageReceipt {
                from_id: None,
                first_id: None,
                last_id: None,
                row_count: 0,
                requested_at: at,
                received_at: at,
            }],
        }),
        at,
    })
}

struct AllowFixture;
impl LakeReadGuard for AllowFixture {
    fn validate_read(&self, _: Symbol, _: i64, _: i64) -> Result<(), String> {
        Ok(())
    }
}

#[test]
fn f22_original_fault_suffix_cold_and_wal_keep_pending_then_require_actual_census_hold()
-> Fallible<()> {
    for covered in [false, true] {
        for write_ahead_only in [false, true] {
            suffix_case(covered, write_ahead_only)?;
        }
    }
    Ok(())
}

fn suffix_case(covered: bool, write_ahead_only: bool) -> Fallible<()> {
    let root = tempfile::Builder::new()
        .prefix("f22_fault_suffix_")
        .tempdir()?;
    let config = kernel_config()?;
    let path = root.path().join("ledger.sqlite3");
    let fail = Rc::new(Cell::new(false));
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(BeforeNativeCommit {
            writer: *writer(&path, &config)?,
            fail: fail.clone(),
        })),
    )?;
    let mut core = core();
    let seed = Ts(SYNTH_START);
    core.arm_worker_supervision(seed)?;
    let store = store_config(root.path());
    let lake = store.lake_root.clone();
    // Initialize the owned namespace. Positive publication proof below is produced by
    // the original Core/Store/Session and close path, never by this empty directory.
    std::fs::create_dir_all(&lake)?;
    let mut sink =
        StoreRollupSink::open(store, &RecorderPolicy::initial(), Box::new(PlentyOfSpace))?;
    let cut = Ts(seed.0 + MINUTE + 3 * Dur::SECOND.0);
    let captured = Ts(seed.0 + 3 * MINUTE + 2 * Dur::SECOND.0);
    let fault = captured.checked_add(Dur(1))?;
    let ack_cut = fault.checked_add(Dur::SECOND)?;
    let original_receipt = Ts(cut.0 - Dur::SECOND.0);
    let mut original_oi = Vec::with_capacity(CORE_SYMBOLS.len());
    let mut original_frames = Vec::with_capacity(CORE_SYMBOLS.len());
    let expected_fault;
    let original_pending;
    let checkpoint_seq;
    {
        let mut session = DecisionSession::new(&mut kernel, seed, policy())?;
        for symbol in CORE_SYMBOLS {
            core.apply_input_observed(
                rest_bar(symbol, seed, Ts(cut.0 - Dur::SECOND.0), "101")?,
                &mut sink,
                &mut session,
            )?;
        }
        for symbol in CORE_SYMBOLS {
            let input = statistics(symbol, original_receipt)?;
            let IngestInput::RestPolled {
                endpoint,
                frames,
                at,
                ..
            } = &input
            else {
                return Err("original R12 producer input".into());
            };
            assert_eq!(*endpoint, ENDPOINT);
            assert_eq!(*at, original_receipt);
            assert_eq!(frames.len(), 1);
            let frame = frames.first().ok_or("original R12 frame")?;
            assert_eq!(frame.symbol, symbol);
            assert_eq!(frame.source, CensusSource::Rest(ENDPOINT));
            assert_eq!(frame.received_at, original_receipt);
            let MarketPayload::OpenInterestHist { at, open_interest } = frame.payload else {
                return Err("original normalized R12 payload".into());
            };
            assert_eq!(at, seed);
            original_oi.push((
                symbol,
                OpenInterestHistRow {
                    open_time_us: at.0,
                    revision: 0,
                    available_at_us: original_receipt.0,
                    sum_open_interest_e8: open_interest.0,
                },
            ));
            original_frames.push(frame.clone());
            core.apply_input_observed(input, &mut sink, &mut session)?;
        }
        let held =
            serde_json::to_value(sink.capture_snapshot_checked(original_receipt, limits().live)?)?;
        let mut actual_oi = Vec::new();
        for window in held["oi_hist"]
            .as_array()
            .ok_or("original held R12 windows")?
        {
            let symbol = serde_json::from_value::<Symbol>(window["symbol"].clone())?;
            for row in window["rows"].as_array().ok_or("original held R12 rows")? {
                actual_oi.push((
                    symbol,
                    serde_json::from_value::<OpenInterestHistRow>(row.clone())?,
                ));
            }
        }
        assert_eq!(actual_oi, original_oi);
        assert_eq!(
            core.capture_snapshot_checked(original_receipt, limits().live)?
                .context
                .last_oi,
            CORE_SYMBOLS
                .into_iter()
                .map(|symbol| (symbol, seed))
                .collect::<Vec<_>>(),
        );
        assert!(session.execute_ready(&mut core, &mut sink, cut)?);
        for (symbol, minute) in [(Symbol::ETH, 1), (Symbol::SOL, 2)] {
            let receipt = Ts(seed.0 + (minute + 1) * MINUTE + Dur::SECOND.0);
            core.apply_input_observed(
                rest_bar(symbol, Ts(seed.0 + minute * MINUTE), receipt, "102")?,
                &mut sink,
                &mut session,
            )?;
        }
        original_pending = session
            .capture_snapshot_checked(&core, captured, limits().live)?
            .inputs;
        assert_eq!(original_pending.pending.len(), 4);
        if !covered {
            session.record_store_checkpoint(
                &mut core,
                &sink,
                root.path(),
                "state",
                captured,
                limits(),
            )?;
        }
        core.apply_input(
            IngestInput::WorkerTerminated {
                worker: TransportWorker::Rest(ENDPOINT),
                cause: WorkerTermination::Panicked,
                at: fault,
            },
            &mut sink,
        )?;
        expected_fault = fault_row(&core)?.clone();
        assert_eq!(expected_fault.state, WorkerHealthState::Terminated);
        if covered {
            session.record_store_checkpoint(
                &mut core,
                &sink,
                root.path(),
                "state",
                fault,
                limits(),
            )?;
        }
        let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
        checkpoint_seq = ledger.verify()?.last_seq;
        fail.set(write_ahead_only);
        let result = session.execute_ready(&mut core, &mut sink, ack_cut);
        if write_ahead_only {
            assert!(
                result
                    .err()
                    .ok_or("native commit unexpectedly succeeded")?
                    .to_string()
                    .contains("fixture crash before native commit")
            );
            assert_eq!(
                session.pending_count(),
                4,
                "an ACK-only cut cannot consume original pending"
            );
            assert_eq!(ledger.verify()?.last_seq, checkpoint_seq);
        } else {
            assert!(result?);
            assert_eq!(session.pending_count(), 2);
        }
    }
    drop(kernel);
    drop(core);
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let before = ledger.verify()?;
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let original_rows = tape.records().collect::<Result<Vec<_>, _>>()?;
    let end = original_rows
        .last()
        .ok_or("original physical end")?
        .tape_seq;
    let faults = original_rows
        .iter()
        .map(|row| decode_worker_fault(&row.record))
        .collect::<Result<Vec<_>, _>>()?
        .into_iter()
        .flatten()
        .collect::<Vec<_>>();
    assert_eq!(faults.len(), 1);
    assert_eq!(faults[0].worker, WorkerFaultOwner::RestOpenInterestHist5m);
    assert_eq!(faults[0].observed_at, fault);
    assert_eq!(
        Some(faults[0].ingest_seq),
        expected_fault.termination_ingest_seq
    );
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: root.path(),
        checkpoint_seq,
        tape: &tape,
        tape_range: Some((1, end)),
        artifact_limits: limits().artifact,
        kernel_limits: limits().kernel,
    };
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        seed,
        &resident_policy(),
        limits().live,
    )?;
    assert_eq!(fault_row(recovered.checkpoint_core())?, &expected_fault);
    assert_eq!(recovered.inputs().checkpoint_pending_count(), 4);
    assert_eq!(
        recovered.inputs().consumed_pending_count(),
        if write_ahead_only { 0 } else { 2 }
    );
    let pending = recovered.durable_pending_snapshot(ack_cut, limits().live)?;
    let expected_ids: Vec<_> = original_pending
        .pending
        .iter()
        .filter(|p| write_ahead_only || p.envelope.symbol == Some(Symbol::SOL))
        .map(|p| p.envelope.event_id)
        .collect();
    assert_eq!(
        pending_ids(&pending),
        expected_ids,
        "cold keeps original pending identities in order"
    );
    assert_eq!(ledger.verify()?, before, "cold recovery is read-only");
    let recovered = recovered.apply_write_ahead(sink.tape_writer(), *writer(&path, &config)?)?;
    assert_eq!(recovered.completed_steps(), 2);
    assert_eq!(recovered.inputs().write_ahead_cuts(), 0);
    assert_eq!(recovered.inputs().consumed_pending_count(), 2);
    assert_eq!(
        fault_row(recovered.checkpoint_core())?,
        &expected_fault,
        "the second original scan is idempotent"
    );
    let remaining = recovered.durable_pending_snapshot(ack_cut, limits().live)?;
    let remaining_ids = original_pending
        .pending
        .iter()
        .filter(|p| p.envelope.symbol == Some(Symbol::SOL))
        .map(|p| p.envelope.event_id)
        .collect::<Vec<_>>();
    assert_eq!(pending_ids(&remaining), remaining_ids);
    assert_eq!(
        recovered
            .kernel()
            .state()
            .capabilities
            .get(&(None, Capability::Ohlcv1m)),
        Some(&CapabilityState::Degraded)
    );
    let after = ledger.verify()?;
    let recovered = recovered.apply_write_ahead(sink.tape_writer(), *writer(&path, &config)?)?;
    assert_eq!(
        ledger.verify()?,
        after,
        "already applied WAL cannot append again"
    );
    assert_eq!(
        tape.records().collect::<Result<Vec<_>, _>>()?,
        original_rows
    );
    assert_eq!(sink.tape_writer().next_seq(), end + 1);
    // Publish those same CP-held rows at the actual final observation. Current files may
    // authenticate an earlier row receipt; this does not backdate their publication time.
    let published = sink.close(ack_cut)?;
    assert!(published.rows_staged >= u64::try_from(CORE_SYMBOLS.len())?);
    assert_eq!(published.rows_dropped_error, 0);
    assert_eq!(published.rows_dropped_watermark, 0);
    let restarted = ack_cut.checked_add(Dur::SECOND)?;
    let history = PublicationHistory::load(
        &PublicationRequest {
            lake_root: &lake,
            window: StagingWindow {
                t0_us: seed.0.div_euclid(Dur::HOUR.0) * Dur::HOUR.0,
                t1_us: restarted.0.div_euclid(MINUTE) * MINUTE,
            },
            cutoff_us: restarted.0,
            budget: PublicationBudget {
                max_rows: 1000,
                max_files: 100,
                max_jobs: 100,
                max_bytes: 64 << 20,
            },
        },
        &AllowFixture,
    )?;
    for (symbol, original) in &original_oi {
        assert_eq!(
            history.assess_buffered_oi_hist(*symbol, original)?,
            PublicationDisposition::AlreadyPublished,
            "the original native R12 values and original receipt are physically published",
        );
        let mut candidate = original.clone();
        candidate.available_at_us = captured.0;
        assert_eq!(
            history.assess_oi_hist(*symbol, &candidate)?,
            PublicationDisposition::AlreadyPublished,
            "a later original helper receipt cannot rewrite the publication receipt",
        );
    }
    let sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let mut market =
        recovered.begin_market_reconciliation(sink, history, restarted, limits().live)?;
    assert_eq!(
        pending_ids(&market.pending_snapshot(restarted, limits().live)?),
        remaining_ids
    );
    // Original queued pre-fault receipts are retained as data, never postrestart health evidence.
    let original_context = market
        .core()
        .capture_snapshot_checked(restarted, limits().live)?
        .context;
    let original_context_rows = market.core().counters().context_rows.clone();
    for original in &original_frames {
        market.apply_input(original_statistics_recurrence(original, captured)?)?;
    }
    assert_eq!(market.core().counters().context_rows, original_context_rows);
    assert_eq!(
        market
            .core()
            .capture_snapshot_checked(restarted, limits().live)?
            .context,
        original_context,
        "old R12 recurrence preserves the original native cursor and held row receipt",
    );
    assert_eq!(
        fault_row(market.core())?.state,
        WorkerHealthState::Terminated
    );
    assert!(fault_row(market.core())?.source.is_none());
    for symbol in CORE_SYMBOLS {
        assert_eq!(
            market.core().census().state(CensusKey {
                symbol,
                source: CensusSource::Rest(ENDPOINT),
            }),
            CapabilityState::Gapped
        );
    }
    let actual = restarted.checked_add(Dur::SECOND)?;
    for original in &original_frames {
        market.apply_input(original_statistics_recurrence(original, actual)?)?;
        market.apply_input(empty_trade_page(original.symbol, actual)?)?;
    }
    assert_eq!(market.core().counters().context_rows, original_context_rows);
    market.evaluate(actual)?;
    market.confirm_trade_catchup()?;
    assert_eq!(
        fault_row(market.core())?.state,
        WorkerHealthState::Recovering
    );
    assert_eq!(
        fault_row(market.core())?
            .source
            .as_ref()
            .ok_or("actual delivered source")?
            .received_at,
        actual
    );
    let mut resumed = market.resume_decisions(*writer(&path, &config)?, actual)?;
    let held = actual.checked_add(LivePolicy::initial().census.recover_hold)?;
    let before_hold = Ts(held.0 - 1);
    resumed.evaluate(before_hold)?;
    assert!(resumed.execute_ready(before_hold)?);
    assert_eq!(
        fault_row(resumed.core())?.state,
        WorkerHealthState::Recovering
    );
    assert!(fault_row(resumed.core())?.fault_pending);
    assert_eq!(
        resumed
            .kernel()
            .state()
            .capabilities
            .get(&(None, Capability::Ohlcv1m)),
        Some(&CapabilityState::Degraded)
    );
    resumed.evaluate(held)?;
    for symbol in CORE_SYMBOLS {
        assert_eq!(
            resumed.core().census().state(CensusKey {
                symbol,
                source: CensusSource::Rest(ENDPOINT)
            }),
            CapabilityState::Ready
        );
    }
    assert_eq!(fault_row(resumed.core())?.state, WorkerHealthState::Ready);
    assert!(!fault_row(resumed.core())?.fault_pending);
    assert_eq!(fault_row(resumed.core())?.terminated_at, Some(fault));
    assert_eq!(
        fault_row(resumed.core())?.termination_ingest_seq,
        expected_fault.termination_ingest_seq
    );
    assert!(resumed.execute_ready(held)?);
    assert_eq!(
        resumed
            .kernel()
            .state()
            .capabilities
            .get(&(None, Capability::Ohlcv1m)),
        Some(&CapabilityState::Ready),
        "the original process DATA_GAP increase guard clears only after the actual census hold"
    );
    assert_eq!(resumed.kernel().confirmation().queued_rows, 0);
    assert_eq!(ledger.verify()?.chain.head, resumed.kernel().chain().head());
    Ok(())
}
