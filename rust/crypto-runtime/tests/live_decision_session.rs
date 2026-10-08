//! Original public decoder/dequeue -> bounded decision session -> the existing Tape/ledger.
//! Empty owned seeds exercise input consistency only; no map injection or trading claim.
#![cfg(feature = "live")]
#[path = "live_decision_session/catchup.rs"]
mod catchup;
#[path = "live_decision_session/checkpoint.rs"]
mod checkpoint;
#[path = "live_decision_session/f22_worker_suffix.rs"]
mod f22_worker_suffix;
#[path = "live_decision_session/f22_workers.rs"]
mod f22_workers;
#[path = "live_decision_session/funding.rs"]
mod funding;
mod kernel_fixture;
#[path = "live_decision_session/liquidation.rs"]
mod liquidation;
#[path = "live_decision_session/positioning.rs"]
mod positioning;
#[path = "live_decision_session/restart.rs"]
mod restart;
#[path = "live_decision_session/resume.rs"]
mod resume;
#[path = "live_decision_session/sequence_lease.rs"]
mod sequence_lease;
#[path = "live_decision_session/snapshot.rs"]
mod snapshot;
#[path = "live_decision_session/trades.rs"]
mod trades;

use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

use crypto_data::barrier::BarrierPolicy;
use crypto_domain::authority::KillMode;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, Venue};
use crypto_map::producers::StreamLimits;
use crypto_runtime::dump::book::BarBook;
use crypto_runtime::kernel::{
    Kernel, KernelConfig, OwnedSymbolSource, event::EventPayload, ledger::WriterSink,
};
use crypto_runtime::live::endpoint::{PublicRestRequest, RestEndpoint, WsRoute, WsStreamKind};
use crypto_runtime::live::error::LiveError;
use crypto_runtime::live::ingest::IngestInput;
use crypto_runtime::live::normalize::{MarketPayload, rest::decode_rest_body};
use crypto_runtime::live::policy::LivePolicy;
use crypto_runtime::live::recorder::{
    RecorderPolicy,
    core::{RecorderCore, RollupSink},
    decision_sink::DecisionCutSink,
    inputs::{DecisionInputPolicy, DecisionInputs, FrameObserver},
    session::DecisionSession,
    sink::{StoreRollupSink, StoreSinkConfig},
};
use crypto_runtime::live::rollup::TradeMinute;
use crypto_runtime::live::transport::ws::WsDelivery;
use crypto_runtime::perf::campaign::build_spec;
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_store::lake::{BarRow, MarkRow, OpenInterestRow, PremiumRow, ZoneCap};
use crypto_store::ledger::{LedgerPolicy, LedgerReader, LockOwner, Watermark};
use crypto_store::retention::{ByteSize, DecimalMilli, FreeSpaceProbe, Preflight};
use crypto_store::tape::{
    TapeOptions, TapePolicy, TapeReader, TapeReceipt, TapeRecord, TapeWriter,
};
use kernel_fixture::{Fallible, MINUTE, SYNTH_START, open_ledger_writer};
use serde_json::json;

fn policy() -> DecisionInputPolicy {
    DecisionInputPolicy {
        barrier: BarrierPolicy::INITIAL,
        max_pending_events: 128,
        max_pending_bytes: 256 * 1024,
        retained_minutes: 16,
        official_mark_window: Dur::MINUTE,
        mark_close_grace: RecorderPolicy::initial().rollup_close_grace,
    }
}

fn core() -> RecorderCore {
    RecorderCore::new(
        LivePolicy::initial(),
        RecorderPolicy::initial(),
        Ts(SYNTH_START),
    )
}

#[derive(Default)]
struct Capture;
// Synthetic test authority: the recorder owns ordering; this fixture grants no durable lease.
impl crypto_runtime::live::recorder::decision_sink::IngestSequenceSink for Capture {
    fn allocate_ingest_sequence(&mut self, minimum: u64, _: Ts) -> Result<u64, LiveError> {
        Ok(minimum)
    }
}
impl RollupSink for Capture {
    fn write_ahead(&mut self, _: &TapeRecord) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_bar(&mut self, _: Symbol, _: BarRow) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_mark(&mut self, _: Symbol, _: MarkRow) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_trade_minute(&mut self, _: Symbol, _: TradeMinute) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_open_interest(&mut self, _: Symbol, _: OpenInterestRow) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_premium(&mut self, _: Symbol, _: PremiumRow) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_context(
        &mut self,
        _: crypto_runtime::live::recorder::context::ContextRow,
    ) -> Result<(), LiveError> {
        Ok(())
    }
    fn release_due(&mut self, _: Ts) -> Result<(), LiveError> {
        Ok(())
    }
}

fn rest_bar(symbol: Symbol, open: Ts, receipt: Ts, close: &str) -> Fallible<IngestInput> {
    let request = PublicRestRequest::klines_1m(symbol, 2)?;
    let rows = json!([[
        open.0 / 1000,
        "100",
        "110",
        "90",
        close,
        "1",
        (open.0 + MINUTE) / 1000 - 1,
        "100",
        1,
        "0.5",
        "50",
        "0"
    ]]);
    Ok(IngestInput::RestPolled {
        endpoint: RestEndpoint::Klines1m,
        symbol,
        frames: decode_rest_body(&request, rows.to_string().as_bytes(), receipt)?,
        trade_poll: None,
        at: receipt,
    })
}

fn feed(
    core: &mut RecorderCore,
    observer: &mut dyn FrameObserver,
    input: IngestInput,
) -> Fallible<()> {
    core.apply_input_observed(input, &mut Capture, observer)?;
    Ok(())
}

#[test]
fn core5_full_cut_preserves_receipt_sequence_and_ignores_bar_retransmission() -> Fallible<()> {
    let mut core = core();
    let seed = Ts(SYNTH_START);
    let boundary = Ts(seed.0 + MINUTE);
    let mut inputs = DecisionInputs::new(seed, policy())?;
    let mut receipts = BTreeMap::new();
    for (index, symbol) in CORE_SYMBOLS.into_iter().enumerate() {
        let receipt = Ts(boundary.0 + 1000 * i64::try_from(index + 1)?);
        receipts.insert(symbol, receipt);
        feed(
            &mut core,
            &mut inputs,
            rest_bar(symbol, seed, receipt, "101")?,
        )?;
        if index == 3 {
            assert!(inputs.prepare(Ts(boundary.0 + 10_000))?.is_none());
        }
    }
    assert_eq!(inputs.pending_count(), 10);
    feed(
        &mut core,
        &mut inputs,
        rest_bar(Symbol::BTC, seed, Ts(boundary.0 + 20_000), "101")?,
    )?;
    assert_eq!(inputs.pending_count(), 10);
    let now = Ts(boundary.0 + 30_000);
    let step = inputs.prepare(now)?.ok_or("full cut")?;
    assert_eq!(step.batch.decision_at, now);
    assert_eq!(
        step.batch.barrier.present_mask,
        BTreeSet::from(CORE_SYMBOLS)
    );
    let mut sequences = BTreeSet::new();
    for envelope in &step.batch.events {
        let symbol = envelope.symbol.ok_or("bar symbol")?;
        assert_eq!(envelope.received_at, receipts[&symbol]);
        assert_eq!(envelope.available_at, envelope.received_at);
        assert!(sequences.insert(envelope.ingest_seq.ok_or("dequeue sequence")?));
        assert!(
            matches!(&step.payloads[&envelope.event_id], EventPayload::Bar(bar) if !bar.late)
                || matches!(
                    &step.payloads[&envelope.event_id],
                    EventPayload::Liquidation(
                        crypto_runtime::kernel::event::LiquidationFact::Minute { .. }
                    )
                )
        );
    }
    Ok(())
}

#[test]
fn official_mark_capability_uses_its_census_when_ohlcv_is_missing() -> Fallible<()> {
    use crypto_domain::capability::{Capability, CapabilityState};
    use crypto_runtime::live::census::{CensusKey, CensusSource};

    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let mut core = core();
    let mut sink = AcceptCut::new()?;
    let mut expected = Vec::new();
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        let request = PublicRestRequest::mark_price_klines_1m(Symbol::BTC, 2)?;
        for minute in 0..2 {
            let open = Ts(SYNTH_START + minute * MINUTE);
            let receipt = Ts(open.0 + MINUTE + Dur::SECOND.0);
            let body = json!([[open.0 / 1000, "100", "103", "99", "102"]]);
            feed(
                &mut core,
                &mut session,
                IngestInput::RestPolled {
                    endpoint: RestEndpoint::MarkPriceKlines1m,
                    symbol: Symbol::BTC,
                    frames: decode_rest_body(&request, body.to_string().as_bytes(), receipt)?,
                    trade_poll: None,
                    at: receipt,
                },
            )?;
            expected.push(core.census().state(CensusKey {
                symbol: Symbol::BTC,
                source: CensusSource::Rest(RestEndpoint::MarkPriceKlines1m),
            }));
            assert_eq!(
                core.census().state(CensusKey {
                    symbol: Symbol::BTC,
                    source: CensusSource::Rest(RestEndpoint::Klines1m),
                }),
                CapabilityState::Missing
            );
            assert!(session.execute_ready(
                &mut core,
                &mut sink,
                Ts(open.0 + MINUTE + 3 * Dur::SECOND.0),
            )?);
            let at = Ts(open.0 + MINUTE + 3 * Dur::SECOND.0);
            let position = session.checkpoint_position_checked(at)?;
            assert_eq!(core.last_decision_position_checked()?, Some(position));
            assert!(session.checkpoint_position_checked(Ts(at.0 + 1)).is_err());
        }
        assert_eq!(session.committed_cuts(), 2);
        assert_eq!(session.pending_count(), 0);
    }
    assert_eq!(
        expected,
        vec![CapabilityState::Recovering, CapabilityState::Ready]
    );
    let steps = crypto_runtime::decision_tape::decode_steps(&sink.records)?;
    assert_eq!(steps.len(), 2);
    for (step, state) in steps.iter().zip(expected) {
        assert!(step.batch.barrier.present_mask.is_empty());
        assert!(
            step.payloads
                .values()
                .all(|body| !matches!(body, EventPayload::Bar(_)))
        );
        assert!(step.payloads.values().any(|body| {
            matches!(body, EventPayload::Mark(mark) if mark.open_time.0 + MINUTE == step.batch.boundary.0 && mark.official.is_some())
        }));
        let capability_state = |capability| {
            step.batch
                .events
                .iter()
                .filter(|event| event.symbol == Some(Symbol::BTC))
                .find_map(|event| match &step.payloads[&event.event_id] {
                    EventPayload::Capability(fact) if fact.capability == capability => {
                        Some(fact.state)
                    }
                    _ => None,
                })
        };
        assert_eq!(capability_state(Capability::Mark), Some(state));
        assert_eq!(
            capability_state(Capability::Ohlcv1m),
            Some(CapabilityState::Missing)
        );
    }
    assert_eq!(kernel.state().authority.mode, KillMode::Entries);
    Ok(())
}

#[test]
fn unrepresentable_retention_budget_is_refused_at_construction() {
    let mut oversized = policy();
    oversized.retained_minutes = usize::MAX;
    assert!(DecisionInputs::new(Ts(SYNTH_START), oversized).is_err());
}

#[test]
fn timeout_mask_excludes_missing_and_not_yet_available_symbols() -> Fallible<()> {
    let seed = Ts(SYNTH_START);
    let boundary = Ts(seed.0 + MINUTE);
    let mut core = core();
    let mut inputs = DecisionInputs::new(seed, policy())?;
    feed(
        &mut core,
        &mut inputs,
        rest_bar(Symbol::BTC, seed, Ts(boundary.0 + 1000), "101")?,
    )?;
    feed(
        &mut core,
        &mut inputs,
        rest_bar(
            Symbol::ETH,
            seed,
            Ts(boundary.0 + 10 * Dur::SECOND.0),
            "101",
        )?,
    )?;
    assert!(
        inputs
            .prepare(Ts(boundary.0 + 2 * Dur::SECOND.0))?
            .is_none()
    );
    let now = Ts(boundary.0 + 3 * Dur::SECOND.0);
    let step = inputs.prepare(now)?.ok_or("timeout cut")?;
    assert_eq!(
        step.batch.barrier.present_mask,
        BTreeSet::from([Symbol::BTC])
    );
    assert_eq!(step.batch.events.len(), 2);
    assert!(
        step.batch
            .events
            .iter()
            .all(|event| event.available_at <= now)
    );
    assert_eq!(
        inputs.pending_count(),
        4,
        "prepare cannot consume withheld input"
    );
    Ok(())
}

#[test]
fn bar_correction_future_and_pending_bounds_latch() -> Fallible<()> {
    let seed = Ts(SYNTH_START);
    let receipt = Ts(seed.0 + MINUTE + 1000);
    // Pending identities share max_pending_events; completed-history retention is covered
    // by catchup::pending_bars_use_original_pending_budget_and_restore_rejects_unowned_or_changed_ids.
    for case in ["correction", "future", "events", "bytes"] {
        let mut bounds = policy();
        match case {
            "events" => bounds.max_pending_events = 2,
            "bytes" => bounds.max_pending_bytes = 1,
            _ => {}
        }
        let mut core = core();
        let mut inputs = DecisionInputs::new(seed, bounds)?;
        if case != "bytes" && case != "future" {
            feed(
                &mut core,
                &mut inputs,
                rest_bar(Symbol::BTC, seed, receipt, "101")?,
            )?;
        }
        let mut invalid = match case {
            "correction" => rest_bar(Symbol::BTC, seed, receipt, "102")?,
            "events" => rest_bar(Symbol::ETH, seed, receipt, "101")?,
            _ => rest_bar(Symbol::BTC, seed, receipt, "101")?,
        };
        if case == "future"
            && let IngestInput::RestPolled { frames, .. } = &mut invalid
        {
            for frame in frames {
                if let MarketPayload::Kline(bar) = &mut frame.payload {
                    bar.open_time = Ts(seed.0 + MINUTE);
                    frame.source_event_time = Some(bar.open_time);
                }
            }
        }
        assert!(
            feed(&mut core, &mut inputs, invalid).is_err(),
            "accepted {case}"
        );
        assert!(
            inputs.prepare(Ts(receipt.0 + MINUTE)).is_err(),
            "unlatched {case}"
        );
        assert!(
            feed(
                &mut core,
                &mut inputs,
                rest_bar(Symbol::SOL, seed, receipt, "101")?
            )
            .is_err()
        );
    }
    Ok(())
}

struct PlentyOfSpace;
impl FreeSpaceProbe for PlentyOfSpace {
    fn read_available_bytes(&self, _: &Path) -> std::io::Result<u64> {
        Ok(500 << 30)
    }
}

fn store_config(root: &Path) -> StoreSinkConfig {
    StoreSinkConfig {
        lake_root: root.join("lake"),
        tape_root: root.join("tape"),
        producer: "live decision session test".into(),
        capture_id: "decision-session-test".into(),
        preflight: Preflight {
            min_free: ByteSize(10 << 30),
            write_multiplier: DecimalMilli(1500),
        },
        staging_zone: ZoneCap {
            zone: "Z7".into(),
            cap_bytes: 128 << 20,
        },
        tape: TapeOptions {
            owner: LockOwner::current("decision-session-test"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
        window: Dur::HOUR,
    }
}

fn kernel_config() -> Fallible<KernelConfig> {
    let mut config = kernel_fixture::synthetic_config()?;
    for symbol in CORE_SYMBOLS {
        config
            .specs
            .insert(symbol, build_spec(Venue::BinanceUm, symbol, &config.mmr)?);
    }
    assert!(config.injections.is_empty());
    Ok(config)
}

fn sources() -> Fallible<Vec<OwnedSymbolSource<'static>>> {
    CORE_SYMBOLS
        .into_iter()
        .map(|symbol| {
            Ok(OwnedSymbolSource {
                symbol,
                book: BarBook::new(Venue::BinanceUm, symbol)?,
                history_start: Ts(SYNTH_START),
                last_close: Ts(SYNTH_START),
                context: &EMPTY_CONTEXT,
                limits: StreamLimits {
                    max_bars_per_tf: 1024,
                    max_zones: 4096,
                    max_revisions: 16384,
                    max_live_members: 4096,
                },
            })
        })
        .collect()
}

fn ws_sample(at: Ts, price: &str) -> IngestInput {
    IngestInput::WsFrame {
        route: WsRoute::Market,
        epoch: 1,
        delivery: WsDelivery {
            received_at: Ts(at.0 + 1000),
            text: json!({
                "stream":"btcusdt@markPrice@1s","data":{"e":"markPriceUpdate","s":"BTCUSDT",
                    "E":at.0/1000,"p":price,"i":"100","r":"0.0001","T":(at.0+8*60*MINUTE)/1000}
            })
            .to_string(),
        },
    }
}

#[test]
fn merged_mark_waits_for_latest_slot_receipt_without_duplicate_freshening() -> Fallible<()> {
    let seed = Ts(SYNTH_START);
    let boundary = Ts(seed.0 + MINUTE);
    let mut core = core();
    let mut inputs = DecisionInputs::new(seed, policy())?;
    feed(
        &mut core,
        &mut inputs,
        IngestInput::WsConnected {
            route: WsRoute::Market,
            epoch: 1,
            pairs: BTreeSet::from([(Symbol::BTC, WsStreamKind::MarkPrice1s)]),
            at: Ts(seed.0 - MINUTE),
        },
    )?;
    // Prior partial minute must be dropped. The next sample opens the measured minute.
    feed(
        &mut core,
        &mut inputs,
        ws_sample(Ts(seed.0 - MINUTE + 10 * Dur::SECOND.0), "101"),
    )?;
    feed(
        &mut core,
        &mut inputs,
        ws_sample(Ts(seed.0 + 10 * Dur::SECOND.0), "101"),
    )?;
    assert_eq!(inputs.pending_count(), 0);
    let official_receipt = Ts(boundary.0 + 30 * Dur::SECOND.0);
    let official = |receipt| -> Fallible<IngestInput> {
        let request = PublicRestRequest::mark_price_klines_1m(Symbol::BTC, 2)?;
        let body = json!([[seed.0 / 1000, "100", "103", "99", "102"]]);
        Ok(IngestInput::RestPolled {
            endpoint: RestEndpoint::MarkPriceKlines1m,
            symbol: Symbol::BTC,
            frames: decode_rest_body(&request, body.to_string().as_bytes(), receipt)?,
            trade_poll: None,
            at: receipt,
        })
    };
    feed(&mut core, &mut inputs, official(official_receipt)?)?;
    // This earlier receipt reaches dequeue after S3. It cannot backdate the merged S3 body.
    feed(
        &mut core,
        &mut inputs,
        ws_sample(Ts(boundary.0 + 10 * Dur::SECOND.0), "101"),
    )?;
    assert_eq!(inputs.pending_count(), 2);
    let early = inputs
        .prepare(Ts(boundary.0 + 20 * Dur::SECOND.0))?
        .ok_or("early timeout cut")?;
    assert!(early.batch.events.is_empty());
    feed(
        &mut core,
        &mut inputs,
        official(Ts(official_receipt.0 + Dur::SECOND.0))?,
    )?;
    assert_eq!(inputs.pending_count(), 2);
    let admitted = inputs
        .prepare(Ts(official_receipt.0 + 2 * Dur::SECOND.0))?
        .ok_or("mark cut")?;
    let merged = admitted.batch.events.iter().find(|envelope| {
        matches!(&admitted.payloads[&envelope.event_id], EventPayload::Mark(mark) if mark.ws.is_some())
    }).ok_or("merged S1/S3")?;
    assert_eq!(merged.available_at, official_receipt);
    assert_eq!(merged.received_at, official_receipt);
    if let EventPayload::Mark(mark) = &admitted.payloads[&merged.event_id] {
        assert_eq!(
            mark.official.map(|(_, receipt)| receipt),
            Some(official_receipt)
        );
        assert!(mark.sampled.is_none());
    }
    Ok(())
}

#[test]
fn single_store_owner_records_decoded_inputs_and_replays_identical_sql_rows_and_hash()
-> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let config = kernel_config()?;
    let ledger = dir.path().join("live.sqlite3");
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&ledger, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    let authority = kernel.state().authority.clone();
    assert_eq!(authority.mode, KillMode::Entries);
    let mut core = core();
    let mut sink = StoreRollupSink::open(
        store_config(dir.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        core.apply_input_observed(
            IngestInput::WsConnected {
                route: WsRoute::Market,
                epoch: 1,
                pairs: BTreeSet::from([(Symbol::BTC, WsStreamKind::MarkPrice1s)]),
                at: Ts(SYNTH_START),
            },
            &mut sink,
            &mut session,
        )?;
        for minute in 0..3 {
            let open = Ts(SYNTH_START + minute * MINUTE);
            core.apply_input_observed(
                ws_sample(Ts(open.0 + 10 * Dur::SECOND.0), "101"),
                &mut sink,
                &mut session,
            )?;
            let official_receipt = Ts(open.0 + MINUTE + Dur::SECOND.0);
            let request = PublicRestRequest::mark_price_klines_1m(Symbol::BTC, 2)?;
            let body = json!([[open.0 / 1000, "100", "103", "99", "102"]]);
            let frames = decode_rest_body(&request, body.to_string().as_bytes(), official_receipt)?;
            core.apply_input_observed(
                IngestInput::RestPolled {
                    endpoint: RestEndpoint::MarkPriceKlines1m,
                    symbol: Symbol::BTC,
                    frames,
                    trade_poll: None,
                    at: official_receipt,
                },
                &mut sink,
                &mut session,
            )?;
            for (index, symbol) in CORE_SYMBOLS.into_iter().enumerate() {
                let receipt =
                    Ts(open.0 + MINUTE + 2 * Dur::SECOND.0 + i64::try_from(index)? * 1000);
                core.apply_input_observed(
                    rest_bar(symbol, open, receipt, "101")?,
                    &mut sink,
                    &mut session,
                )?;
            }
            assert!(session.execute_ready(
                &mut core,
                &mut sink,
                Ts(open.0 + MINUTE + 3 * Dur::SECOND.0)
            )?);
        }
        assert_eq!(session.committed_cuts(), 3);
        assert_eq!(session.pending_count(), 0);
    }
    let expected_chain = *kernel.chain();
    let expected_summary = kernel.state().build_summary();
    assert_eq!(
        kernel.state().authority,
        authority,
        "no implicit kill clear"
    );
    let counters = sink.close(Ts(SYNTH_START + 3 * MINUTE + 3 * Dur::SECOND.0))?;
    let stored = TapeReader::open(&dir.path().join("tape"))?
        .records()
        .collect::<Result<Vec<_>, _>>()?;
    let positions = crypto_runtime::decision_tape::decode_positioned_steps(
        &stored,
        Some((1, stored.len() as u64)),
        true,
    )?;
    assert_eq!(
        core.last_decision_position_checked()?,
        positions.last().map(|cut| &cut.position)
    );
    // Compatibility reference for the pre-move physical wire: literal domains and the
    // original canonical row shape, independent of TapePrefix and its row helper.
    let mut old_prefix = crypto_domain::canonical::tagged_hash(
        "crypto.v3.DecisionTapePrefixStart.v1",
        &1u64.to_le_bytes(),
    );
    for row in &stored {
        let bytes = crypto_domain::canonical::encode_canonical(&json!({
            "seq":row.tape_seq,"key":row.record.key,"envelope":row.record.envelope,"payload":row.record.payload
        }))?;
        let row_hash =
            crypto_domain::canonical::tagged_hash("crypto.v3.DecisionTapePhysicalRow.v1", &bytes);
        let mut pair = [0u8; 64];
        pair[..32].copy_from_slice(&old_prefix);
        pair[32..].copy_from_slice(&row_hash);
        old_prefix =
            crypto_domain::canonical::tagged_hash("crypto.v3.DecisionTapePrefixChain.v1", &pair);
    }
    assert_eq!(
        core.last_decision_position_checked()?
            .ok_or("committed cut")?
            .prefix_digest
            .0,
        old_prefix
    );
    assert_eq!(counters.tape_records, u64::try_from(stored.len())?);
    let steps = crypto_runtime::decision_tape::decode_recorder_steps(
        &stored,
        Some((1, u64::try_from(stored.len())?)),
    )?;
    assert_eq!(steps.len(), 3);
    assert!(steps.iter().flat_map(|step| step.payloads.values()).any(|body| {
        matches!(body, EventPayload::Mark(mark) if mark.ws.is_some() && mark.official.is_some())
    }), "merged previously received S1/S3 minute reaches a later cut");
    let replay_path = dir.path().join("replay.sqlite3");
    let mut replay = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&replay_path, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    for step in steps {
        replay.step(&step.batch, &step.payloads)?;
    }
    assert_eq!(replay.chain(), &expected_chain);
    assert_eq!(replay.state().build_summary(), expected_summary);
    let live_reader = LedgerReader::open(&ledger, &LedgerPolicy::default())?;
    let replay_reader = LedgerReader::open(&replay_path, &LedgerPolicy::default())?;
    let live_rows = live_reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    let replay_rows = replay_reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    assert!(!live_rows.is_empty());
    assert_eq!(live_rows, replay_rows);
    live_reader.verify()?;
    replay_reader.verify()?;
    Ok(())
}

#[derive(Default)]
struct RejectCut {
    attempts: usize,
}
// Synthetic grant keeps this test's failure at the decision append, not sequence allocation.
impl crypto_runtime::live::recorder::decision_sink::IngestSequenceSink for RejectCut {
    fn allocate_ingest_sequence(&mut self, minimum: u64, _: Ts) -> Result<u64, LiveError> {
        Ok(minimum)
    }
}
impl DecisionCutSink for RejectCut {
    fn write_decision_cut(&mut self, _: &[TapeRecord]) -> Result<TapeReceipt, LiveError> {
        self.attempts += 1;
        Err(LiveError::Sink {
            detail: "injected decision append failure".into(),
        })
    }
}
struct AcceptCut {
    records: Vec<TapeRecord>,
    writer: TapeWriter,
    _root: tempfile::TempDir,
}
impl AcceptCut {
    fn new() -> Fallible<Self> {
        let root = tempfile::tempdir()?;
        let writer = TapeWriter::open(
            root.path(),
            TapeOptions {
                owner: LockOwner::current("accepted-decision-test"),
                policy: TapePolicy::default(),
                zone: ZoneCap {
                    zone: "Z2".into(),
                    cap_bytes: 128 << 20,
                },
                sealed_through: 0,
            },
        )?;
        Ok(Self {
            records: Vec::new(),
            writer,
            _root: root,
        })
    }
}
// This isolated fixture persists pure decision rows with synthetic recorder-owned grants.
// Durable ingest leasing is exercised by the native StoreRollupSink/TapeWriter fixtures.
impl crypto_runtime::live::recorder::decision_sink::IngestSequenceSink for AcceptCut {
    fn allocate_ingest_sequence(&mut self, minimum: u64, _: Ts) -> Result<u64, LiveError> {
        Ok(minimum)
    }
}
impl DecisionCutSink for AcceptCut {
    fn write_decision_cut(&mut self, records: &[TapeRecord]) -> Result<TapeReceipt, LiveError> {
        let receipt = self.writer.append(records).map_err(|e| LiveError::Sink {
            detail: e.to_string(),
        })?;
        self.records.extend_from_slice(records);
        Ok(receipt)
    }
}

#[test]
fn silent_sampled_minute_closes_on_timer_with_observed_extrema_only() -> Fallible<()> {
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let mut core = core();
    let mut sink = AcceptCut::new()?;
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        feed(
            &mut core,
            &mut session,
            IngestInput::WsConnected {
                route: WsRoute::Market,
                epoch: 1,
                pairs: BTreeSet::from([(Symbol::BTC, WsStreamKind::MarkPrice1s)]),
                at: Ts(SYNTH_START),
            },
        )?;
        feed(
            &mut core,
            &mut session,
            ws_sample(Ts(SYNTH_START + 10 * Dur::SECOND.0), "101"),
        )?;
        assert!(session.execute_ready(
            &mut core,
            &mut sink,
            Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0)
        )?);
        for (second, price) in [(10, "105"), (20, "110"), (30, "100")] {
            feed(
                &mut core,
                &mut session,
                ws_sample(Ts(SYNTH_START + MINUTE + second * Dur::SECOND.0), price),
            )?;
        }
        assert!(session.execute_ready(
            &mut core,
            &mut sink,
            Ts(SYNTH_START + 2 * MINUTE + 3 * Dur::SECOND.0)
        )?);
        // No further public sample arrives. Existing close grace expires at the third boundary.
        assert!(session.execute_ready(
            &mut core,
            &mut sink,
            Ts(SYNTH_START + 3 * MINUTE + 3 * Dur::SECOND.0)
        )?);
        assert_eq!(session.committed_cuts(), 3);
        assert_eq!(session.pending_count(), 0);
        let mut duplicate = ws_sample(Ts(SYNTH_START + MINUTE + 30 * Dur::SECOND.0), "100");
        if let IngestInput::WsFrame { delivery, .. } = &mut duplicate {
            delivery.received_at = Ts(SYNTH_START + 3 * MINUTE + 4 * Dur::SECOND.0);
        }
        feed(&mut core, &mut session, duplicate)?;
        assert_eq!(
            session.pending_count(),
            0,
            "identical latest sample stays a no-op after finalization"
        );
        let mut late_change = ws_sample(Ts(SYNTH_START + MINUTE + 31 * Dur::SECOND.0), "101");
        if let IngestInput::WsFrame { delivery, .. } = &mut late_change {
            delivery.received_at = Ts(SYNTH_START + 3 * MINUTE + 5 * Dur::SECOND.0);
        }
        // A delayed new sample is retained on raw Tape but cannot revise the closed fact.
        // restart/marks.rs also verifies unchanged native snapshots and correction refusal.
        feed(&mut core, &mut session, late_change)?;
        assert_eq!(session.pending_count(), 0);
        assert_eq!(session.committed_cuts(), 3);
    }
    let steps = crypto_runtime::decision_tape::decode_steps(&sink.records)?;
    assert_eq!(steps.len(), 3);
    assert!(
        steps[..2]
            .iter()
            .flat_map(|step| step.payloads.values())
            .all(|body| !matches!(body, EventPayload::Mark(_)))
    );
    let marks: Vec<_> = steps[2]
        .payloads
        .values()
        .filter_map(|body| {
            if let EventPayload::Mark(mark) = body {
                Some(mark)
            } else {
                None
            }
        })
        .collect();
    assert_eq!(marks.len(), 1);
    let mark = marks[0];
    assert_eq!(mark.open_time, Ts(SYNTH_START + MINUTE));
    let ws = mark.ws.ok_or("timer S1 OHLC")?;
    assert_eq!(
        (ws.open, ws.high, ws.low, ws.close),
        (
            kernel_fixture::px(105.0),
            kernel_fixture::px(110.0),
            kernel_fixture::px(100.0),
            kernel_fixture::px(100.0)
        )
    );
    assert!(mark.sampled.is_none() && mark.official.is_none() && mark.last.is_none());
    assert_eq!(kernel.state().authority.mode, KillMode::Entries);
    Ok(())
}

#[test]
fn late_sampled_mark_preserves_current_minute_last_close_for_funding() -> Fallible<()> {
    use crypto_domain::shadow::MarkSource;
    use crypto_runtime::kernel::event::{MarkFact, MarkOhlc, StepInputs, sort_step_events};
    use crypto_runtime::kernel::symbol::SymbolLane;

    let config = kernel_config()?;
    let source = sources()?
        .into_iter()
        .find(|source| source.symbol == Symbol::BTC)
        .ok_or("BTC source")?;
    let mut lane = SymbolLane::create_owned(&config, source)?;
    let bars = [
        kernel_fixture::minute_bar(SYNTH_START, 100.0, 100.0, 100.0, 100.0)?,
        kernel_fixture::minute_bar(SYNTH_START + MINUTE, 102.0, 102.0, 102.0, 102.0)?,
    ];
    for bar in &bars {
        let step = kernel_fixture::bar_step(bar)?;
        let inputs = sort_step_events(&step.batch, &step.payloads)?;
        lane.record_marks(&inputs, step.batch.decision_at);
        lane.feed.apply_minute(bar)?;
    }
    let open = bars[1].open_time;
    let close = bars[1].close_time()?;
    assert_eq!(
        lane.marks[&open].last.map(|bar| bar.close),
        Some(kernel_fixture::px(102.0))
    );

    // S2 completes after the S4 bar was already admitted. Its fact owns only sampled OHLC.
    let sampled = MarkOhlc {
        open: kernel_fixture::px(105.0),
        high: kernel_fixture::px(110.0),
        low: kernel_fixture::px(100.0),
        close: kernel_fixture::px(103.0),
    };
    let late = StepInputs {
        marks: BTreeMap::from([(
            Symbol::BTC,
            vec![MarkFact {
                open_time: open,
                ws: None,
                sampled: Some(sampled),
                official: None,
                last: None,
            }],
        )]),
        ..StepInputs::default()
    };
    lane.record_marks(&late, Ts(close.0 + MINUTE + 3 * Dur::SECOND.0));
    assert_eq!(
        lane.marks[&open].sampled.map(|bar| bar.close),
        Some(sampled.close)
    );
    assert_eq!(
        lane.marks[&open].last.map(|bar| bar.close),
        Some(kernel_fixture::px(102.0))
    );
    for at in [close, Ts(close.0 + MINUTE)] {
        let quote = lane
            .read_funding_mark_at(at)
            .ok_or("current funding mark")?;
        assert_eq!(quote.minute_open, open);
        assert_eq!(quote.source, MarkSource::Last1m);
        assert_eq!(quote.px, kernel_fixture::px(102.0));
        assert!(quote.official_received_at.is_none());
    }
    let historical = lane
        .read_funding_mark_at(bars[0].close_time()?)
        .ok_or("historical mark")?;
    assert_eq!(historical.minute_open, bars[0].open_time);
    assert_eq!(historical.px, kernel_fixture::px(100.0));
    Ok(())
}

#[test]
fn observer_correction_after_committed_cut_refuses_checkpoint_and_retry() -> Fallible<()> {
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let mut reference = Kernel::create_owned(&config, sources()?, None)?;
    let mut core = core();
    let mut sink = AcceptCut::new()?;
    let seed = Ts(SYNTH_START);
    let at = Ts(seed.0 + MINUTE + 3 * Dur::SECOND.0);
    let committed_position;
    let committed_rows;
    {
        let mut session = DecisionSession::new(&mut kernel, seed, policy())?;
        feed(
            &mut core,
            &mut session,
            rest_bar(Symbol::BTC, seed, Ts(seed.0 + MINUTE + 1000), "101")?,
        )?;
        assert!(session.execute_ready(&mut core, &mut sink, at)?);
        committed_position = session.checkpoint_position_checked(at)?.clone();
        assert_eq!(
            core.last_decision_position_checked()?,
            Some(&committed_position)
        );
        committed_rows = sink.records.len();
        for step in crypto_runtime::decision_tape::decode_steps(&sink.records)? {
            reference.step(&step.batch, &step.payloads)?;
        }

        // A changed S4 minute reaches the real decoder/dequeue and retained identity guard.
        assert!(
            feed(
                &mut core,
                &mut session,
                rest_bar(Symbol::BTC, seed, Ts(at.0 + 1000), "102")?,
            )
            .is_err()
        );
        assert!(core.last_decision_position_checked().is_err());
        assert!(session.checkpoint_position_checked(at).is_err());
        assert!(
            session
                .execute_ready(&mut core, &mut sink, Ts(at.0 + MINUTE))
                .is_err()
        );
        assert_eq!(session.committed_cuts(), 1);
        assert_eq!(sink.records.len(), committed_rows);
    }
    assert_eq!(kernel.chain(), reference.chain());
    assert_eq!(
        kernel.state().build_summary(),
        reference.state().build_summary()
    );
    let AcceptCut {
        writer,
        _root: root,
        ..
    } = sink;
    writer.close()?;
    let stored = TapeReader::open(root.path())?
        .records()
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(stored.len(), committed_rows);
    let cuts = crypto_runtime::decision_tape::decode_positioned_steps(
        &stored,
        Some((1, u64::try_from(stored.len())?)),
        false,
    )?;
    assert_eq!(cuts.len(), 1);
    assert_eq!(cuts[0].position, committed_position);
    Ok(())
}

#[test]
fn failed_decision_writer_preserves_kernel_and_pending_and_latches_retry() -> Fallible<()> {
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let before_chain = *kernel.chain();
    let before_summary = kernel.state().build_summary();
    let before_authority = kernel.state().authority.clone();
    let mut core = core();
    let mut rejected = RejectCut::default();
    let mut healthy = AcceptCut::new()?;
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        feed(
            &mut core,
            &mut session,
            rest_bar(
                Symbol::BTC,
                Ts(SYNTH_START),
                Ts(SYNTH_START + MINUTE + 1000),
                "101",
            )?,
        )?;
        assert_eq!(session.pending_count(), 2);
        let now = Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0);
        assert!(
            session
                .execute_ready(&mut core, &mut rejected, now)
                .is_err()
        );
        assert_eq!(session.pending_count(), 2);
        assert_eq!(session.committed_cuts(), 0);
        assert!(session.checkpoint_position_checked(now).is_err());
        assert!(core.last_decision_position_checked().is_err());
        assert!(
            session
                .execute_ready(&mut core, &mut healthy, Ts(now.0 + 1000))
                .is_err()
        );
        assert_eq!(session.pending_count(), 2);
    }
    assert_eq!(rejected.attempts, 1);
    assert!(healthy.records.is_empty());
    assert_eq!(kernel.chain(), &before_chain);
    assert_eq!(kernel.state().build_summary(), before_summary);
    assert_eq!(kernel.state().authority, before_authority);
    Ok(())
}
