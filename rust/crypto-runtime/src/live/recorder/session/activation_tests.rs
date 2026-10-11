//! Existing native input/sequence/R11/P0 owners, observed without a second activation reducer.
mod cold;
#[path = "../../../../tests/first_trade_fixture/mod.rs"]
#[allow(dead_code)] // Reuse its native config; rich trading/history helpers are not this fixture.
mod first_trade_fixture;
#[path = "../../../../tests/kernel_fixture/mod.rs"]
mod kernel_fixture;

use super::*;
use crate::kernel::ledger::{LedgerSink, LedgerSinkError, WriterSink};
use crate::kernel::{KernelConfig, OwnedSymbolSource};
use crate::live::endpoint::PublicRestRequest;
use crate::live::ingest::IngestInput;
use crate::live::normalize::rest::decode_rest_body;
use crate::live::policy::LivePolicy;
use crate::live::recorder::RecorderPolicy;
use crate::live::recorder::sink::{StoreRollupSink, StoreSinkConfig};
use crate::projection::activation::{ActivationCutBefore, ActivationReceiptCache, request_hash};
use crypto_domain::readmodel::{AxisProjection, ReadModelState};
use crypto_domain::strategy_activation::{ACTIVATION_SCHEMA, PackageActivation};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_store::control_inbox::{
    InboxReadLimits,
    activation::{ActivationInboxRow, ActivationReadLimits},
};
use crypto_store::lake::ZoneCap;
use crypto_store::ledger::{LedgerPolicy, LedgerReader, LockOwner, TransitionRecord, Watermark};
use crypto_store::retention::{ByteSize, DecimalMilli, FreeSpaceProbe, Preflight};
use crypto_store::tape::{TapeOptions, TapePolicy, TapeReader, TapeWriter};
use kernel_fixture::{Fallible, MINUTE, SYNTH_START};
use serde_json::{Map, Value};
use std::path::Path;
use std::time::Duration;

fn limits() -> ActivationReadLimits {
    ActivationReadLimits {
        inbox: InboxReadLimits {
            max_file_bytes: 50 << 20,
            max_rows: 16,
            max_text_bytes: 256 << 10,
            max_single_text_bytes: 8192,
            busy_timeout: Duration::from_millis(50),
        },
        max_request_bytes: 64 << 10,
        max_command_receipts: 8,
    }
}
fn input_policy() -> DecisionInputPolicy {
    let p = RecorderPolicy::initial();
    DecisionInputPolicy {
        barrier: crypto_data::barrier::BarrierPolicy::INITIAL,
        max_pending_events: 64,
        max_pending_bytes: 65536,
        retained_minutes: 16,
        official_mark_window: p.mark_official_window,
        mark_close_grace: p.rollup_close_grace,
    }
}
fn sources() -> Fallible<Vec<OwnedSymbolSource<'static>>> {
    [Symbol::BTC, Symbol::ETH]
        .into_iter()
        .map(|symbol| {
            Ok(OwnedSymbolSource {
                symbol,
                book: crate::dump::book::BarBook::new(Venue::BinanceUm, symbol)?,
                history_start: Ts(SYNTH_START),
                last_close: Ts(SYNTH_START),
                context: &crate::replay::context::EMPTY_CONTEXT,
                limits: crypto_map::producers::StreamLimits {
                    max_bars_per_tf: 1024,
                    max_zones: 4096,
                    max_revisions: 16384,
                    max_live_members: 4096,
                },
            })
        })
        .collect()
}
fn writer(root: &Path, config: &KernelConfig) -> Fallible<WriterSink> {
    Ok(WriterSink {
        writer: kernel_fixture::open_ledger_writer(&root.join("ledger.sqlite3"), config.run_key)?,
        watermark: Watermark::W0,
    })
}
fn tape(root: &Path) -> Fallible<TapeWriter> {
    Ok(TapeWriter::open(
        &root.join("tape"),
        TapeOptions {
            owner: LockOwner::current("original-activation-fixture"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
    )?)
}
fn core() -> RecorderCore {
    RecorderCore::new(
        LivePolicy::initial(),
        RecorderPolicy::initial(),
        Ts(SYNTH_START),
    )
}
struct FixtureFreeSpace;
impl FreeSpaceProbe for FixtureFreeSpace {
    fn read_available_bytes(&self, _: &Path) -> std::io::Result<u64> {
        Ok(500 << 30)
    }
}
fn store(root: &Path) -> Fallible<StoreRollupSink> {
    Ok(StoreRollupSink::open(
        StoreSinkConfig {
            lake_root: root.join("lake"),
            tape_root: root.join("tape"),
            producer: "original activation fixture".into(),
            capture_id: "original-activation-fixture".into(),
            preflight: Preflight {
                min_free: ByteSize(10 << 30),
                write_multiplier: DecimalMilli(1500),
            },
            staging_zone: ZoneCap {
                zone: "Z7".into(),
                cap_bytes: 128 << 20,
            },
            tape: TapeOptions {
                owner: LockOwner::current("original-activation-fixture"),
                policy: TapePolicy::default(),
                zone: ZoneCap {
                    zone: "Z2".into(),
                    cap_bytes: 128 << 20,
                },
                sealed_through: 0,
            },
            window: Dur::HOUR,
        },
        &RecorderPolicy::initial(),
        Box::new(FixtureFreeSpace),
    )?)
}
fn original_rest_bar(symbol: Symbol, open: Ts, receipt: Ts) -> Fallible<IngestInput> {
    let request = PublicRestRequest::klines_1m(symbol, 2)?;
    let body = serde_json::json!([[
        open.0 / 1000,
        "100",
        "110",
        "90",
        "101",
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
        frames: decode_rest_body(&request, body.to_string().as_bytes(), receipt)?,
        trade_poll: None,
        at: receipt,
    })
}
fn observe_source(
    core: &mut RecorderCore,
    sink: &mut StoreRollupSink,
    session: &mut DecisionSession<'_, '_>,
    minute: i64,
) -> Fallible<()> {
    let open = Ts(SYNTH_START + (minute - 1) * MINUTE);
    let receipt = Ts(SYNTH_START + minute * MINUTE + 2 * Dur::SECOND.0);
    for symbol in [Symbol::BTC, Symbol::ETH] {
        core.apply_input_observed(original_rest_bar(symbol, open, receipt)?, sink, session)?;
    }
    Ok(())
}
fn warm_sources(
    core: &mut RecorderCore,
    sink: &mut StoreRollupSink,
    session: &mut DecisionSession<'_, '_>,
) -> Fallible<()> {
    // The actual incomplete REST minute begins native census recovery. Its closed publication
    // sixty-one seconds later satisfies the original 60s hold; no READY capability is injected.
    let receipt = Ts(SYNTH_START + Dur::SECOND.0);
    for symbol in [Symbol::BTC, Symbol::ETH] {
        core.apply_input_observed(
            original_rest_bar(symbol, Ts(SYNTH_START), receipt)?,
            sink,
            session,
        )?;
    }
    Ok(())
}
fn at(minute: i64) -> Ts {
    Ts(SYNTH_START + minute * MINUTE + 3 * Dur::SECOND.0)
}
fn request(config: &KernelConfig) -> PackageActivation {
    PackageActivation {
        schema: ACTIVATION_SCHEMA.into(),
        command_id: "original-native-activation".into(),
        nonce: "original-native-activation-nonce".into(),
        requested_at: Ts(SYNTH_START + 10 * Dur::SECOND.0),
        expected_generation: config.package_registry.snapshot().generation,
        expected_kill_epoch: crypto_domain::authority::AuthorityState::genesis(config.genesis_at)
            .kill_epoch,
        active: config.package_registry.snapshot().active.clone(),
    }
}
fn transport(request: PackageActivation) -> Fallible<ActivationInboxRow> {
    Ok(ActivationInboxRow {
        transport_seq: 1,
        request_hash: request_hash(&request)?,
        submitted_at: request.requested_at,
        request,
        requested_by: crypto_store::control_inbox::activation::ACTIVATION_CALLER.into(),
    })
}
fn receipt(
    rows: &[Map<String, Value>],
    hash: crypto_domain::ids::Digest32,
) -> Fallible<&Map<String, Value>> {
    let expected = hash.to_hex();
    rows.iter()
        .find(|row| {
            row["kind"] == "ACTIVATION_RECEIPT"
                && row.get("request_hash").and_then(Value::as_str) == Some(expected.as_str())
        })
        .ok_or_else(|| "original activation receipt".into())
}

#[test]
fn original_p0_activation_duplicate_and_unremembered_conflict_keep_exact_native_cut() -> Fallible<()>
{
    let root = tempfile::tempdir()?;
    let config = first_trade_fixture::config()?;
    let original = request(&config);
    let hash = request_hash(&original)?;
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(writer(root.path(), &config)?)),
    )?;
    let mut core = core();
    let mut sink = store(root.path())?;
    let mut cache = ActivationReceiptCache::new(limits());
    cache.observe_queued(&transport(original.clone())?, original.requested_at);
    let authority_before = kernel.state().authority.clone();
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    warm_sources(&mut core, &mut sink, &mut session)?;
    let mut first_position = None;
    for minute in [1, 2] {
        observe_source(&mut core, &mut sink, &mut session, minute)?;
        session.append_package_activation(&mut core, &mut sink, original.clone(), at(minute))?;
        assert!(session.pending_count() != 0);
        if minute == 1 {
            assert_eq!(
                receipt(&cache.read_rows(at(minute)), hash)?["state"],
                "QUEUED"
            );
            assert!(!cache.has_committed_request(hash));
        }
        assert!(session.execute_ready_observed(&mut core, &mut sink, at(minute), &mut cache)?);
        assert_eq!(session.pending_count(), 0);
        if minute == 1 {
            first_position = Some(session.checkpoint_position_checked(at(minute))?.clone());
        }
        let output = cache.read_rows(at(minute));
        let row = receipt(&output, hash)?;
        assert_eq!(row["state"], "APPLIED", "original native result: {row:?}");
        assert_eq!(row["activation_generation"], "1");
        assert_eq!(row["confirmed_cut_us"], at(1).0);
        assert_eq!(row["activation_applied_at_us"], at(1).0);
        assert_eq!(row["requested_at_us"], original.requested_at.0);
        assert_eq!(row["transport_seq"], "1");
        assert!(cache.has_committed_request(hash));
        assert_eq!(session.kernel().state().authority, authority_before);
    }
    let first_position = first_position.ok_or("original position")?;
    assert_eq!(
        receipt(&cache.read_rows(at(2)), hash)?["tape_content_digest"],
        first_position.content_digest.to_hex()
    );
    let original_cuts = crate::decision_tape::decode_positioned_steps(
        &TapeReader::open(&root.path().join("tape"))?
            .records()
            .collect::<Result<Vec<_>, _>>()?,
        Some((
            1,
            core.last_decision_position_checked()?
                .ok_or("native final position")?
                .last_seq,
        )),
        true,
    )?;
    assert_eq!(original_cuts[0].position, first_position);

    let mut conflicting = original.clone();
    conflicting.expected_generation = 1;
    let conflict_hash = request_hash(&conflicting)?;
    observe_source(&mut core, &mut sink, &mut session, 3)?;
    session.append_package_activation(&mut core, &mut sink, conflicting.clone(), at(3))?;
    assert!(session.execute_ready_observed(&mut core, &mut sink, at(3), &mut cache)?);
    assert!(
        crate::projection::activation::read_original_journal_receipt(
            session.kernel(),
            &conflicting
        )?
        .is_none()
    );
    assert!(
        cache.has_committed_request(conflict_hash),
        "actual P0 refusal is processed even when journal deliberately did not remember it"
    );
    let output = cache.read_rows(at(3));
    assert_eq!(receipt(&output, conflict_hash)?["state"], "REFUSED");
    assert_eq!(
        receipt(&output, conflict_hash)?["reason"],
        "command ID/nonce was reused with different content"
    );
    assert_eq!(
        session
            .kernel()
            .state()
            .package_registry
            .snapshot()
            .generation,
        1
    );
    assert_eq!(session.kernel().state().authority, authority_before);
    let ledger = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?
    .rows_after(0)
    .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        ledger
            .iter()
            .filter(|row| row.kind == K::PackageActivation)
            .count(),
        2,
        "one original apply and one unremembered conflict; duplicate produces no extra P0"
    );
    AxisProjection {
        axis: "health".into(),
        as_of_us: at(3).0,
        state: ReadModelState::Ready,
        reason_codes: vec![],
        policy_fingerprint: "original fixture".into(),
        ledger_ref: "original P0".into(),
        rows: output,
    }
    .validate(50_000, 8 << 20)?;
    Ok(())
}

#[test]
fn journal_only_duplicate_is_processed_without_inventing_historical_application_position()
-> Fallible<()> {
    let root = tempfile::tempdir()?;
    let config = first_trade_fixture::config()?;
    let original = request(&config);
    let hash = request_hash(&original)?;
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(writer(root.path(), &config)?)),
    )?;
    let mut core = core();
    let mut sink = store(root.path())?;
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    warm_sources(&mut core, &mut sink, &mut session)?;
    let mut cache = ActivationReceiptCache::new(limits());
    for minute in [1, 2] {
        observe_source(&mut core, &mut sink, &mut session, minute)?;
        session.append_package_activation(&mut core, &mut sink, original.clone(), at(minute))?;
        if minute == 1 {
            assert!(session.execute_ready(&mut core, &mut sink, at(minute))?);
        } else {
            assert!(session.execute_ready_observed(
                &mut core,
                &mut sink,
                at(minute),
                &mut cache
            )?);
        }
    }
    let rows = cache.read_rows(at(2));
    let row = receipt(&rows, hash)?;
    assert_eq!(row["state"], "MISSING");
    assert_eq!(row["activation_verdict"], "APPLIED");
    assert_eq!(row["activation_applied_at_us"], at(1).0);
    assert!(row.get("confirmed_cut_us").is_none());
    assert!(row.get("tape_content_digest").is_none());
    assert!(cache.has_committed_request(hash));
    Ok(())
}

struct FailAfterFirst {
    writer: WriterSink,
    accepted: usize,
}
impl LedgerSink for FailAfterFirst {
    fn append(&mut self, rows: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if self.accepted != 0 {
            return Err(LedgerSinkError::Failed(
                "isolated failure after native activation P0".into(),
            ));
        }
        self.writer.append(rows)?;
        self.accepted += 1;
        Ok(())
    }
}
#[test]
fn partial_native_activation_commit_and_aborted_position_never_acknowledge_applied() -> Fallible<()>
{
    for fail_writer in [false, true] {
        let root = tempfile::tempdir()?;
        let config = first_trade_fixture::config()?;
        let original = request(&config);
        let hash = request_hash(&original)?;
        let sink: Box<dyn LedgerSink> = if fail_writer {
            Box::new(FailAfterFirst {
                writer: writer(root.path(), &config)?,
                accepted: 0,
            })
        } else {
            Box::new(writer(root.path(), &config)?)
        };
        let mut kernel = Kernel::create_owned(&config, sources()?, Some(sink))?;
        let mut core = core();
        let mut cache = ActivationReceiptCache::new(limits());
        cache.observe_queued(&transport(original.clone())?, original.requested_at);
        if fail_writer {
            let mut sink = store(root.path())?;
            let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
            warm_sources(&mut core, &mut sink, &mut session)?;
            observe_source(&mut core, &mut sink, &mut session, 1)?;
            session.append_package_activation(&mut core, &mut sink, original.clone(), at(1))?;
            let pending = session.pending_count();
            let result = session.execute_ready_observed(&mut core, &mut sink, at(1), &mut cache);
            assert!(result.is_err());
            assert_eq!(session.pending_count(), pending);
            assert_eq!(session.committed_cuts(), 0);
            assert!(session.kernel().confirmation().failed.is_some());
            assert!(
                crate::projection::activation::read_original_journal_receipt(
                    session.kernel(),
                    &original,
                )
                .is_err()
            );
            assert!(
                LedgerReader::open(
                    &root.path().join("ledger.sqlite3"),
                    &LedgerPolicy::default()
                )?
                .rows_after(0)
                .collect::<Result<Vec<_>, _>>()?
                .iter()
                .any(|row| row.kind == K::PackageActivation)
            );
        } else {
            // Observe the original staged producer without acknowledging input ownership.
            let mut tape = tape(root.path())?;
            let mut inputs = DecisionInputs::new(Ts(SYNTH_START), input_policy())?;
            let sequence = core.reserve_input_sequence(1, at(1), &mut tape)?;
            inputs.append_package_activation(original, at(1), sequence)?;
            let before = ActivationCutBefore::capture(&kernel);
            let step = inputs
                .prepare(at(1))?
                .ok_or("native activation prepared cut")?;
            let (_, position) = core.execute_decision_cut_staged_observed(
                &mut kernel,
                &mut tape,
                &step,
                &mut |step, rows, position, kernel| {
                    cache.stage(&before, step, rows, position, kernel)
                },
            )?;
            assert_eq!(inputs.pending_count(), 1);
            assert!(!cache.has_committed_request(hash));
            cache.abort("ORIGINAL_INPUT_COMMIT_NOT_ACKNOWLEDGED");
            cache.commit(&position, &kernel);
        }
        assert!(!cache.has_committed_request(hash));
        assert_ne!(receipt(&cache.read_rows(at(1)), hash)?["state"], "APPLIED");
    }
    Ok(())
}

#[test]
fn full_original_body_scope_and_escaped_proof_consume_native_receipt_budget() -> Fallible<()> {
    let config = first_trade_fixture::config()?;
    let original = request(&config);
    let row = transport(original.clone())?;
    let mut cache = ActivationReceiptCache::new(ActivationReadLimits {
        inbox: InboxReadLimits {
            max_rows: 1,
            ..limits().inbox
        },
        ..limits()
    });
    cache.observe_queued(&row, row.submitted_at);
    let output = cache.read_rows(row.submitted_at);
    assert_eq!(
        output.len(),
        1,
        "full request scope is not silently truncated to fit one row"
    );
    assert_eq!(output[0]["state"], "MISSING");
    assert_eq!(
        output[0]["reason"],
        "ACTIVATION_RECEIPT_NATIVE_BUDGET_EXCEEDED"
    );
    assert!(!cache.has_committed_request(row.request_hash));
    let mut escaped = original;
    escaped.command_id = "quoted\\\"identity".repeat(16);
    let escaped = transport(escaped)?;
    let body_bytes = serde_json::to_vec(&escaped.request)?.len();
    let mut too_small = ActivationReceiptCache::new(ActivationReadLimits {
        inbox: InboxReadLimits {
            max_text_bytes: body_bytes,
            ..limits().inbox
        },
        ..limits()
    });
    too_small.observe_queued(&escaped, escaped.submitted_at);
    assert_eq!(
        too_small.read_rows(escaped.submitted_at)[0]["state"],
        "MISSING"
    );
    assert!(!too_small.has_committed_request(escaped.request_hash));
    let mut exact = ActivationReceiptCache::new(limits());
    exact.observe_queued(&escaped, escaped.submitted_at);
    let rows = exact.read_rows(escaped.submitted_at);
    assert_eq!(
        receipt(&rows, escaped.request_hash)?["command_id"],
        escaped.request.command_id
    );
    assert_eq!(receipt(&rows, escaped.request_hash)?["state"], "QUEUED");
    assert!(serde_json::to_vec(&rows)?.len() + body_bytes <= limits().inbox.max_text_bytes);
    Ok(())
}

/// A REST minute that missed its own barrier waits in pending for the next step. A restart in
/// that one-step lag (2026-10-11 00:02 checkpoint: tails 00:01, cursor confirmed 00:02, the five
/// 00:01 bars received 00:02:08 in pending) may arm catch-up; a tail lag without the pending bar
/// is still refused.
#[test]
fn native_tail_one_step_behind_is_accepted_only_when_the_minute_waits_in_pending() -> Fallible<()>
{
    let mut inputs = DecisionInputs::new(Ts(SYNTH_START), input_policy())?;
    let mut sequencer = crate::live::normalize::IngestSequencer::new();
    let open = Ts(SYNTH_START);
    let receipt = Ts(SYNTH_START + MINUTE + 8 * Dur::SECOND.0);
    for symbol in CORE_SYMBOLS {
        let IngestInput::RestPolled { frames, .. } = original_rest_bar(symbol, open, receipt)?
        else {
            return Err("REST frames".into());
        };
        for frame in frames {
            inputs.observe_frame(&sequencer.assign(frame, CapabilityState::Ready))?;
        }
    }
    let tail = Ts(SYNTH_START);
    let start = Ts(SYNTH_START + MINUTE);
    let at = Ts(SYNTH_START + MINUTE + 12 * Dur::SECOND.0);
    let lagging: std::collections::BTreeMap<_, _> =
        CORE_SYMBOLS.iter().map(|&symbol| (symbol, Some(tail))).collect();
    assert!(inputs.accepts_native_tails(&lagging, start, false, at)?);
    let exact: std::collections::BTreeMap<_, _> =
        CORE_SYMBOLS.iter().map(|&symbol| (symbol, Some(start))).collect();
    assert!(inputs.accepts_native_tails(&exact, start, false, at)?);
    // Some symbols consumed their minute on time, the others wait one step (00:01 BTC/ETH only).
    let mut mixed = lagging.clone();
    mixed.insert(Symbol::BTC, Some(start));
    mixed.insert(Symbol::ETH, Some(start));
    assert!(inputs.accepts_native_tails(&mixed, start, false, at)?);
    // Two minutes behind: the earlier minute is not pending, so the lag is a hole.
    let hole: std::collections::BTreeMap<_, _> = CORE_SYMBOLS
        .iter()
        .map(|&symbol| (symbol, Some(Ts(SYNTH_START - MINUTE))))
        .collect();
    assert!(!inputs.accepts_native_tails(&hole, start, false, at)?);
    // The pending bar was not yet available at an earlier arm time.
    assert!(!inputs.accepts_native_tails(&lagging, start, false, Ts(receipt.0 - 1))?);
    // A seed-tail reconstruction and a tail ahead of the cursor stay exact-only.
    assert!(!inputs.accepts_native_tails(&lagging, start, true, at)?);
    let ahead: std::collections::BTreeMap<_, _> = CORE_SYMBOLS
        .iter()
        .map(|&symbol| (symbol, Some(Ts(SYNTH_START + 2 * MINUTE))))
        .collect();
    assert!(!inputs.accepts_native_tails(&ahead, start, false, at)?);
    let mut missing = lagging.clone();
    missing.remove(&Symbol::BNB);
    assert!(!inputs.accepts_native_tails(&missing, start, false, at)?);
    Ok(())
}
