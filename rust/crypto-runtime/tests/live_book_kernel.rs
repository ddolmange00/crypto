#![cfg(feature = "live")]
mod kernel_fixture;
#[path = "live_book_kernel/resume.rs"]
mod resume;

use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::num::{Dur, Ts};
use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch, StepBatchFields};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_runtime::kernel::{Kernel, SymbolSource, event::EventPayload, ledger::WriterSink};
use crypto_runtime::live::{
    endpoint::{PublicRestRequest, WsRoute, WsStreamKind},
    ingest::IngestInput,
    normalize::rest::decode_rest_body,
    policy::LivePolicy,
    recorder::{
        RecorderPolicy,
        core::{RecorderCore, RollupSink},
    },
    transport::ws::WsDelivery,
};
use crypto_runtime::replay::{context::EMPTY_CONTEXT, kernel_run::TapeStep};
use crypto_store::lake::{BarRow, MarkRow, OpenInterestRow, PremiumRow, ZoneCap};
use crypto_store::ledger::{LockOwner, Watermark};
use crypto_store::tape::{TapeOptions, TapePolicy, TapeReader, TapeRecord, TapeWriter};
use kernel_fixture::*;
use serde_json::json;
use std::collections::{BTreeMap, BTreeSet};

#[derive(Default)]
struct Capture {
    raw_tape: usize,
}
// Synthetic test authority: the recorder owns ordering; this fixture grants no durable lease.
impl crypto_runtime::live::recorder::decision_sink::IngestSequenceSink for Capture {
    fn allocate_ingest_sequence(
        &mut self,
        minimum: u64,
        _: Ts,
    ) -> Result<u64, crypto_runtime::live::error::LiveError> {
        Ok(minimum)
    }
}
impl RollupSink for Capture {
    fn write_ahead(
        &mut self,
        _: &TapeRecord,
    ) -> Result<(), crypto_runtime::live::error::LiveError> {
        self.raw_tape += 1;
        Ok(())
    }
    fn record_bar(
        &mut self,
        _: Symbol,
        _: BarRow,
    ) -> Result<(), crypto_runtime::live::error::LiveError> {
        Ok(())
    }
    fn record_mark(
        &mut self,
        _: Symbol,
        _: MarkRow,
    ) -> Result<(), crypto_runtime::live::error::LiveError> {
        Ok(())
    }
    fn record_trade_minute(
        &mut self,
        _: Symbol,
        _: crypto_runtime::live::rollup::TradeMinute,
    ) -> Result<(), crypto_runtime::live::error::LiveError> {
        Ok(())
    }
    fn record_open_interest(
        &mut self,
        _: Symbol,
        _: OpenInterestRow,
    ) -> Result<(), crypto_runtime::live::error::LiveError> {
        Ok(())
    }
    fn record_premium(
        &mut self,
        _: Symbol,
        _: PremiumRow,
    ) -> Result<(), crypto_runtime::live::error::LiveError> {
        Ok(())
    }
    fn record_context(
        &mut self,
        _: crypto_runtime::live::recorder::context::ContextRow,
    ) -> Result<(), crypto_runtime::live::error::LiveError> {
        Ok(())
    }
    fn release_due(&mut self, _: Ts) -> Result<(), crypto_runtime::live::error::LiveError> {
        Ok(())
    }
}

fn empty_cut(at: Ts) -> Fallible<TapeStep> {
    let boundary = Tf::M1.bar_open(at)?;
    let barrier = BarrierClosed::try_from(BarrierClosedFields {
        boundary,
        closed_at: at,
        present_mask: BTreeSet::new(),
    })?;
    Ok(TapeStep {
        execution: None,
        batch: StepBatch::try_from(StepBatchFields {
            decision_at: at,
            boundary,
            events: vec![],
            barrier,
        })?,
        payloads: BTreeMap::new(),
    })
}

fn diff(id: u64, previous: u64, event: Ts) -> IngestInput {
    let millis = event.0 / 1000;
    let text = json!({"stream":"btcusdt@depth@100ms","data":{"e":"depthUpdate","s":"BTCUSDT",
        "E":millis,"T":millis-1,"U":if id==101 {99}else{id},"u":id,"pu":previous,
        "b":[["100","3"]],"a":[["101","4"]]}})
    .to_string();
    IngestInput::WsFrame {
        route: WsRoute::Public,
        epoch: 1,
        delivery: WsDelivery {
            text,
            received_at: Ts(event.0 + 1000),
        },
    }
}

fn prepared_core(at: Ts) -> Fallible<RecorderCore> {
    let mut policy = LivePolicy::initial();
    policy.census.recover_hold = Dur(1); // Fixture timing only; production recovery hold unchanged.
    let mut core = RecorderCore::new(policy, RecorderPolicy::initial(), Ts(at.0 - 20_000));
    let mut sink = Capture::default();
    core.apply_input(
        IngestInput::WsConnected {
            route: WsRoute::Public,
            epoch: 1,
            pairs: BTreeSet::from([(Symbol::BTC, WsStreamKind::Depth100ms)]),
            at: Ts(at.0 - 20_000),
        },
        &mut sink,
    )?;
    let request = core
        .pending_snapshots(Ts(at.0 - 19_000))
        .into_iter()
        .next()
        .ok_or("snapshot request")?;
    core.apply_input(diff(101, 98, Ts(at.0 - 10_000)), &mut sink)?;
    let query = PublicRestRequest::depth_snapshot(Symbol::BTC, 1000)?;
    let bids: Vec<_> = (0..20)
        .map(|i| json!([(100 - i).to_string(), "1"]))
        .collect();
    let asks: Vec<_> = (0..20)
        .map(|i| json!([(101 + i).to_string(), "2"]))
        .collect();
    let body = json!({"lastUpdateId":100,"E":(at.0-8000)/1000,"T":(at.0-9000)/1000,"bids":bids,"asks":asks});
    let frame = decode_rest_body(&query, body.to_string().as_bytes(), Ts(at.0 - 7000))?
        .pop()
        .ok_or("snapshot")?;
    core.apply_input(IngestInput::DepthSnapshot { request, frame }, &mut sink)?;
    core.apply_input(diff(102, 101, Ts(at.0 - 5000)), &mut sink)?;
    core.evaluate(at, &mut sink)?;
    assert_eq!(sink.raw_tape, 0, "raw depth/snapshot is never archived");
    Ok(core)
}

fn tape_options(max_record_bytes: usize) -> TapeOptions {
    TapeOptions {
        owner: LockOwner::current("live-book-kernel-test"),
        policy: TapePolicy {
            max_record_bytes,
            ..TapePolicy::default()
        },
        zone: ZoneCap {
            zone: "Z2".into(),
            cap_bytes: 128 * 1024 * 1024,
        },
        sealed_through: 0,
    }
}

#[test]
fn decoded_depth_reaches_durable_shared_kernel_and_replays_identically() -> Fallible<()> {
    let at = Ts(SYNTH_START + MINUTE);
    let mut core = prepared_core(at)?;
    let config = synthetic_config()?;
    let bars = synthetic_book(&[])?;
    let source = || SymbolSource {
        symbol: Symbol::BTC,
        book: &bars,
        history_start: Ts(SYNTH_START),
        last_close: at,
        context: &EMPTY_CONTEXT,
    };
    let dir = tempfile::tempdir()?;
    let mut kernel = Kernel::create(
        &config,
        vec![source()],
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&dir.path().join("ledger.sqlite3"), config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    let root = dir.path().join("tape");
    let mut tape = TapeWriter::open(&root, tape_options(TapePolicy::default().max_record_bytes))?;
    let mut live_rows = Vec::new();
    for offset in [0, 1000] {
        live_rows.extend(core.execute_decision_cut(
            &mut kernel,
            &mut tape,
            &empty_cut(Ts(at.0 + offset))?,
        )?);
    }
    assert_eq!(
        kernel
            .state()
            .capabilities
            .get(&(Some(Symbol::BTC), Capability::OrderbookL2)),
        Some(&CapabilityState::Ready)
    );
    tape.close()?;
    let stored: Vec<_> = TapeReader::open(&root)?
        .records()
        .collect::<Result<_, _>>()?;
    let end = stored.last().ok_or("physical Tape end")?.tape_seq;
    let positions =
        crypto_runtime::decision_tape::decode_positioned_steps(&stored, Some((1, end)), true)?;
    assert_eq!(
        core.last_decision_position_checked()?,
        positions.last().map(|cut| &cut.position),
        "acknowledged enriched book cut matches original durable Tape"
    );
    let steps = crypto_runtime::decision_tape::decode_recorder_steps(&stored, Some((1, end)))?;
    assert_eq!(steps.len(), 2);
    assert!(
        steps[0]
            .payloads
            .values()
            .all(|p| !matches!(p, EventPayload::Book(_)))
    );
    let books: Vec<_> = steps[1]
        .payloads
        .values()
        .filter_map(|p| {
            if let EventPayload::Book(b) = p {
                Some(b)
            } else {
                None
            }
        })
        .collect();
    assert_eq!(books.len(), 1);
    assert_eq!(books[0].update_id, 102);
    assert_eq!(books[0].book.bids.len(), 20);
    assert_eq!(books[0].received_at, Ts(at.0 - 4000));
    let mut replay = Kernel::create(
        &config,
        vec![source()],
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&dir.path().join("replay.sqlite3"), config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    let mut replay_rows = Vec::new();
    for step in steps {
        replay_rows.extend(replay.step(&step.batch, &step.payloads)?);
    }
    assert_eq!(live_rows, replay_rows);
    Ok(())
}

#[test]
fn write_ahead_failure_blocks_kernel_and_latches_retry() -> Fallible<()> {
    let at = Ts(SYNTH_START + MINUTE);
    let mut core = prepared_core(at)?;
    let config = synthetic_config()?;
    let bars = synthetic_book(&[])?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &bars,
            history_start: Ts(SYNTH_START),
            last_close: at,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    let before = format!("{:?}", kernel.state());
    let dir = tempfile::tempdir()?;
    let mut failing = TapeWriter::open(&dir.path().join("refuse"), tape_options(1))?;
    assert!(
        core.execute_decision_cut(&mut kernel, &mut failing, &empty_cut(at)?)
            .is_err()
    );
    assert_eq!(format!("{:?}", kernel.state()), before);
    assert!(core.last_decision_position_checked().is_err());
    let mut healthy = TapeWriter::open(
        &dir.path().join("healthy"),
        tape_options(TapePolicy::default().max_record_bytes),
    )?;
    assert!(
        core.execute_decision_cut(&mut kernel, &mut healthy, &empty_cut(at)?)
            .is_err()
    );
    assert_eq!(
        healthy.next_seq(),
        1,
        "latch refuses retry before another append"
    );
    assert_eq!(format!("{:?}", kernel.state()), before);
    Ok(())
}
