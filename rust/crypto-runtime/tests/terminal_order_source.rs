//! Actual native producer -> Kernel terminal removal -> same durable ledger -> checked reader.
//! Synthetic market and restored approved sources, not normal-history new-entry acceptance.
#[path = "terminal_order_source/closed.rs"]
mod closed;
#[path = "terminal_order_source/fixture.rs"]
mod fixture;
mod kernel_fixture;
#[path = "terminal_order_source/restore.rs"]
mod restore;
#[path = "terminal_order_source/takeover.rs"]
mod takeover;

use crypto_campaign::reservation::{CampaignBudget, ReleaseReason, ReservationPolicy};
use crypto_domain::ids::{Digest32, ReservationId, canonical_digest};
use crypto_domain::num::{Money, Qty, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{FillArm, OrderState};
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::kernel::ledger::{LedgerSink, LedgerSinkError, WriterSink};
use crypto_runtime::kernel::terminal_source::{
    OrderRemoval, TERMINAL_SOURCE_TAG, TerminalOrderSource,
};
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_shadow::arms::TradeBar;
use crypto_shadow::fills::{BarFacts, evaluate_order_bar};
use crypto_store::ledger::{LedgerPolicy, LedgerReader, TransitionRecord, Watermark};
use kernel_fixture::*;
use std::collections::BTreeSet;

fn archive_case(case: &str, large: bool) -> Fallible<TerminalOrderSource> {
    Ok(archive_state(case, large)?.source)
}

struct ArchivedCase {
    source: TerminalOrderSource,
    state: crypto_runtime::kernel::state::DecisionState,
    chain: crypto_runtime::chain::HashChain,
    dir: tempfile::TempDir,
    seq: u64,
}

fn archive_state(case: &str, large: bool) -> Fallible<ArchivedCase> {
    let config = synthetic_config()?;
    let bars = fixture::bars(case == "closed")?;
    let book = synthetic_book(&bars)?;
    let dir = tempfile::Builder::new()
        .prefix("crypto_i43_terminal_")
        .tempdir()?;
    let ledger = dir.path().join("ledger.sqlite3");
    let first_step = match case {
        name if name.starts_with("partial") => 4,
        "expired" => 5,
        _ => 3,
    };
    let (hash, original_pin, original_native, original_release, source_id);
    let final_state;
    {
        let mut kernel = Kernel::create(
            &config,
            vec![SymbolSource {
                symbol: Symbol::BTC,
                book: &book,
                history_start: Ts(SYNTH_START),
                last_close: bars.last().ok_or("bars")?.close_time()?,
                context: &EMPTY_CONTEXT,
            }],
            Some(Box::new(WriterSink {
                writer: open_ledger_writer(&ledger, config.run_key)?,
                watermark: Watermark::W0,
            })),
        )?;
        for bar in &bars[..first_step] {
            let step = bar_step(bar)?;
            kernel.step(&step.batch, &step.payloads)?;
        }
        let (mut state, id) = fixture::original_state(&config, case)?;
        hash = id;
        if case.starts_with("partial") {
            let order = state.orders.get_mut(&hash).ok_or("order")?;
            order.order = fixture::partial_native_order(&order.order, &state.authority, &config)?.0;
        } else if case == "expired" {
            let order = state.orders.get_mut(&hash).ok_or("order")?;
            order.order =
                fixture::expired_native_order(&order.order, &state.authority, &config, &bars[4])?;
        } else if !matches!(case, "orphan" | "closed" | "cancelled" | "expired") {
            fixture::native_fill(&mut state, hash, &bars[2], &config)?;
        } else if matches!(case, "orphan" | "cancelled") {
            state.orders.get_mut(&hash).ok_or("order")?.pending_cancel = true;
        }
        if large {
            state
                .campaigns
                .get_mut(&CAMPAIGN)
                .ok_or("campaign")?
                .pin
                .policy_version = "source-fixture-".repeat(2_000);
        }
        original_pin = state.campaigns[&CAMPAIGN].pin.clone();
        original_native = state.orders[&hash].order.clone();
        original_release = if case == "released" {
            Some(
                state
                    .campaigns
                    .get_mut(&CAMPAIGN)
                    .ok_or("campaign")?
                    .budget
                    .release(ReservationId(2), ReleaseReason::Killed)?,
            )
        } else {
            None
        };
        kernel.restore_state(state, *kernel.chain(), Some(bars[first_step].open_time));
        let mut sources = Vec::new();
        for bar in &bars[first_step..] {
            let step = bar_step(bar)?;
            sources.extend(
                kernel
                    .step(&step.batch, &step.payloads)?
                    .into_iter()
                    .filter(|r| r.kind == K::ShadowOrderSourceArchived),
            );
        }
        assert!(!kernel.state().orders.contains_key(&hash));
        assert_eq!(
            sources.len(),
            1,
            "one source before terminal removal: {case}"
        );
        let source: TerminalOrderSource = serde_json::from_value(sources[0].payload.clone())?;
        source_id = source.source_id();
        if case == "orphan" {
            assert!(!kernel.state().campaigns.contains_key(&CAMPAIGN));
        }
        if case == "closed" {
            assert!(kernel.state().campaigns[&CAMPAIGN].closed.is_some());
            assert_eq!(kernel.state().campaigns[&CAMPAIGN].inventory(), Qty(0));
        }
        final_state = kernel.state().clone();
    }
    let reader = LedgerReader::open(&ledger, &LedgerPolicy::default())?;
    let tail = reader.verify()?;
    let mut archive = None;
    let mut other = None;
    for row in reader.rows_after(0) {
        let row = row?;
        if row.kind == K::ShadowOrderSourceArchived {
            assert!(archive.is_none(), "durable duplicate source");
            archive = Some(row);
        } else {
            other = Some(row.seq);
        }
    }
    let row = archive.ok_or("durable source")?;
    assert_eq!(row.external_payload().is_some(), large);
    assert!(reader.read_row(0)?.is_none());
    assert!(reader.read_row(u64::MAX).is_err());
    let source = TerminalOrderSource::read_at(&reader, row.seq, config.run_key, hash)?;
    assert_eq!(source.source_id(), source_id);
    assert_eq!(source.body().campaign.pin, original_pin);
    assert_eq!(
        source.body().stage.approval_intent_hash,
        source.body().reservation.intent_hash
    );
    assert_ne!(source.body().reservation.intent_hash, hash);
    assert_eq!(
        source.body().stage.consumed_fills,
        source.body().native.fields().fills.len()
    );
    if !matches!(case, "orphan" | "cancelled" | "expired") {
        let expected = if case == "closed" || original_native.is_terminal() {
            original_native
        } else {
            evaluate_order_bar(
                &original_native,
                &BarFacts {
                    bar: TradeBar {
                        open_time: bars[first_step].open_time,
                        open: bars[first_step].open,
                        high: bars[first_step].high,
                        low: bars[first_step].low,
                        close: bars[first_step].close,
                    },
                    trades: None,
                    fill_arms: &BTreeSet::from([FillArm::TradeThrough]),
                    mark: None,
                    stop_line: px(97.0),
                },
                &config.policies.fees,
            )?
            .order
        };
        assert_eq!(source.body().native.restore_order(), expected);
    }
    if let Some(first) = original_release {
        assert_eq!(source.body().reservation.first_release, first);
        assert_eq!(source.body().reservation.filled_qty, Qty(10_000_000));
        assert_eq!(first.reservation.filled_qty, Qty(0));
    }
    assert!(
        TerminalOrderSource::read_at(&reader, row.seq, config.run_key, Digest32([8; 32])).is_err()
    );
    assert!(
        TerminalOrderSource::read_at(
            &reader,
            row.seq,
            crypto_domain::fingerprint::RunKey(Digest32([8; 32])),
            hash
        )
        .is_err()
    );
    assert!(TerminalOrderSource::read_at(&reader, 0, config.run_key, hash).is_err());
    if let Some(seq) = other {
        assert!(TerminalOrderSource::read_at(&reader, seq, config.run_key, hash).is_err());
    }
    Ok(ArchivedCase {
        source,
        state: final_state,
        chain: crypto_runtime::chain::HashChain::resume(tail.chain.last_seq, tail.chain.head),
        dir,
        seq: row.seq,
    })
}

#[test]
fn filled_native_order_preserves_its_original_source_before_removal() -> Fallible<()> {
    for case in [
        "filled",
        "released",
        "pinned",
        "orphan",
        "closed",
        "cancelled",
        "expired",
    ] {
        let source = archive_case(case, false)?;
        let body = source.body();
        match case {
            "orphan" => {
                assert_eq!(body.removal, OrderRemoval::NativeTerminal);
                assert_eq!(body.native.fields().state, OrderState::Canceled);
                assert_eq!(body.campaign.opened_at, None);
                assert_eq!(body.reservation.filled_qty, Qty(0));
            }
            "closed" => {
                assert!(matches!(body.removal, OrderRemoval::CampaignClosed(_)));
                assert_eq!(body.native.fields().state, OrderState::Working);
                assert_eq!(
                    body.reservation.first_release.reason,
                    ReleaseReason::Cancelled
                );
            }
            "pinned" => {
                let pin = body.campaign.pin.package.as_ref().ok_or("original pin")?;
                assert_eq!(pin.key.version, "0.30.0");
                assert_eq!(pin.engine_version, "crypto-runtime.kernel.v38");
                assert_eq!(body.native.fields().intent.body.package.as_ref(), Some(pin));
            }
            "cancelled" => assert_eq!(body.native.fields().state, OrderState::Canceled),
            "expired" => assert_eq!(body.native.fields().state, OrderState::Expired),
            _ => assert_eq!(body.native.fields().state, OrderState::Filled),
        }
    }
    Ok(())
}

#[test]
fn archived_partial_native_source_restores_original_three_plus_five_prefix_once() -> Fallible<()> {
    let source = archive_case("partial", false)?;
    let original = source.body().native.restore_order();
    assert_eq!(original.state(), OrderState::Canceled);
    assert_eq!(original.booked(), Qty(3_000_000));
    assert_eq!(source.body().stage.consumed_fills, 1);
    assert_eq!(
        source
            .body()
            .reservation
            .first_release
            .reservation
            .filled_qty,
        Qty(3_000_000)
    );
    let config = synthetic_config()?;
    let (_, late) =
        fixture::partial_native_order(&original, &clear_authority(Ts(SYNTH_START))?, &config)?;
    assert_eq!(late.qty, Qty(5_000_000));
    let reconciled = original.record_late_fill(late)?;
    assert_eq!(reconciled.booked(), Qty(8_000_000));
    assert_eq!(reconciled.fills().len(), 2);
    assert_eq!(reconciled.record_late_fill(late)?, reconciled);
    assert_eq!(source.body().native.restore_order(), original);
    let checked = reconciled.capture_source(source.body().archived_at)?;
    let decoded: crypto_shadow::order_source::WorkingOrderSource =
        serde_json::from_slice(&serde_json::to_vec(&checked)?)?;
    assert_eq!(decoded.restore_order(), reconciled);
    let impossible =
        crypto_domain::shadow::ShadowFill::try_from(crypto_domain::shadow::ShadowFillFields {
            filled_at: Ts(source.body().archived_at.0 + MINUTE),
            ..late.into_fields()
        })?;
    let invalid = original.record_late_fill(impossible)?;
    assert!(invalid.capture_source(impossible.filled_at).is_err());
    // Original-source handoff; closed/orphan economic booking is the next I43 slice.
    Ok(())
}

#[test]
fn large_original_source_uses_verified_existing_cas_path() -> Fallible<()> {
    let source = archive_case("filled", true)?;
    assert!(serde_json::to_vec(&source)?.len() > 16 * 1024);
    Ok(())
}

#[test]
fn rehashed_foreign_future_cursor_and_release_evidence_are_refused() -> Fallible<()> {
    let source = archive_case("filled", false)?;
    for case in [
        "foreign",
        "future",
        "cursor",
        "grant",
        "release",
        "approval",
        "schema",
        "optimistic-arm",
    ] {
        let mut value = serde_json::to_value(&source)?;
        match case {
            "foreign" => {
                value["body"]["stage"]["campaign_id"] = serde_json::json!("000000000000ffff")
            }
            "future" => {
                value["body"]["native"]["fills"][0]["filled_at"] =
                    serde_json::json!(source.body().archived_at.0 + MINUTE)
            }
            "cursor" => value["body"]["stage"]["consumed_fills"] = serde_json::json!(2),
            "grant" => value["body"]["reservation"]["target_qty"] = serde_json::json!(1),
            "release" => {
                value["body"]["reservation"]["first_release"]["unfilled_risk"]["i128"] =
                    serde_json::json!("1")
            }
            "approval" => {
                value["body"]["stage"]["approval_intent_hash"] =
                    serde_json::json!(Digest32([23; 32]).to_hex())
            }
            "optimistic-arm" => {
                value["body"]["native"]["fills"][0]["arm"] = serde_json::json!("TOB")
            }
            _ => value["body"]["schema"] = serde_json::json!("unknown"),
        }
        value["source_id"] =
            serde_json::to_value(canonical_digest(TERMINAL_SOURCE_TAG, &value["body"])?)?;
        assert!(
            serde_json::from_value::<TerminalOrderSource>(value).is_err(),
            "{case}"
        );
    }
    let mut value = serde_json::to_value(&source)?;
    value["source_id"] = serde_json::json!(Digest32([4; 32]).to_hex());
    assert!(serde_json::from_value::<TerminalOrderSource>(value).is_err());
    let stop = source
        .body()
        .campaign
        .protection
        .ok_or("original stop")?
        .realtime_stop;
    for (minutes, changed_px, accepted) in [(1, false, true), (2, false, false), (1, true, false)] {
        let mut body = source.body().clone();
        let mut line = stop;
        if changed_px {
            line.px = px(98.0);
        }
        body.campaign
            .stop_lines
            .push((Ts(body.archived_at.0 + minutes * MINUTE), line));
        assert_eq!(TerminalOrderSource::seal(body).is_ok(), accepted);
    }
    Ok(())
}

#[test]
fn archive_writer_failure_preserves_durable_p0_and_uncommitted_source_state() -> Fallible<()> {
    struct FailArchive(WriterSink);
    impl LedgerSink for FailArchive {
        fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
            if batch.iter().any(|r| r.kind == K::ShadowOrderSourceArchived) {
                Err(LedgerSinkError::Failed(
                    "terminal source test writer failure".into(),
                ))
            } else {
                self.0.append(batch)
            }
        }
    }
    let config = synthetic_config()?;
    let bars = fixture::bars(false)?;
    let book = synthetic_book(&bars)?;
    let dir = tempfile::Builder::new()
        .prefix("crypto_i43_terminal_")
        .tempdir()?;
    let ledger = dir.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close: bars.last().ok_or("bars")?.close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        Some(Box::new(FailArchive(WriterSink {
            writer: open_ledger_writer(&ledger, config.run_key)?,
            watermark: Watermark::W0,
        }))),
    )?;
    for bar in &bars[..3] {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    let (mut state, hash) = fixture::original_state(&config, "filled")?;
    fixture::native_fill(&mut state, hash, &bars[2], &config)?;
    kernel.restore_state(state, *kernel.chain(), Some(bars[3].open_time));
    let before = kernel.state().build_summary();
    let chain = *kernel.chain();
    let mut step = bar_step(&bars[3])?;
    // D never resumes optional management of this terminal inventory. Supply an actual P0
    // operator command so this remains a durable-prefix failure test, independent of strategy.
    let payload = crypto_runtime::kernel::EventPayload::Operator(
        crypto_domain::authority::OperatorCommand::try_from(
            crypto_domain::authority::OperatorCommandFields {
                seq: 1,
                nonce: "D-writer-kill".into(),
                command: crypto_domain::authority::OperatorCommandKind::KillEntries,
                reason: "terminal writer failure".into(),
                requested_by: "synthetic operator".into(),
                requested_at_us: step.batch.decision_at,
            },
        )?,
    );
    let envelope = crypto_runtime::kernel::event::build_envelope(
        crypto_runtime::kernel::event::EnvelopeFacts {
            venue: crypto_domain::symbol::Venue::BinanceUm,
            symbol: None,
            source_event_time: None,
            available_at: step.batch.decision_at,
            ingest_seq: None,
            provenance: crypto_domain::envelope::Provenance::ADirect,
        },
        &payload,
    )?;
    step.payloads.insert(envelope.event_id, payload);
    let mut batch = step.batch.clone().into_fields();
    batch.events.push(envelope);
    step.batch = crypto_domain::step::StepBatch::try_from(batch)?;
    let error = kernel
        .step(&step.batch, &step.payloads)
        .err()
        .ok_or("expected failure")?;
    assert!(
        error
            .to_string()
            .contains("terminal source test writer failure")
    );
    assert_eq!(kernel.state().build_summary(), before);
    // P0 safety management is urgent and durable before the failing P1 source batch.
    // Never erase that committed prefix to pretend the entire ledger transaction rolled back.
    let reader = LedgerReader::open(&ledger, &LedgerPolicy::default())?;
    let tail = reader.verify()?;
    assert_eq!(tail.chain.head, kernel.chain().head());
    assert_ne!(kernel.chain().head(), chain.head());
    let rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    assert_eq!(rows.len(), 1);
    assert_eq!(rows[0].kind, K::AuthorityChanged);
    assert!(rows.iter().all(|r| r.kind != K::ShadowOrderSourceArchived));
    assert!(kernel.state().orders.contains_key(&hash));
    assert_eq!(kernel.state().orders[&hash].consumed_fills, 0);
    assert!(
        kernel.state().campaigns[&CAMPAIGN]
            .budget
            .released_reservation(ReservationId(2))
            .is_none()
    );
    kernel.replace_sink(None);
    assert!(kernel.step(&step.batch, &step.payloads).is_err());
    assert_eq!(kernel.state().build_summary(), before);
    assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    Ok(())
}

#[test]
fn large_source_has_one_identical_chain_in_writer_pure_replay_and_wire_record() -> Fallible<()> {
    use crypto_runtime::chain::{DurableTransition, HashChain};
    use crypto_runtime::kernel::ledger::{LedgerQueuePolicy, LedgerTask};
    let source = archive_case("filled", true)?;
    let run_key = source.body().run_key;
    let transition = DurableTransition::build(
        K::ShadowOrderSourceArchived,
        source.body().archived_at,
        &source,
    )?;
    let mut pure = LedgerTask::new(
        HashChain::genesis(&run_key),
        None,
        LedgerQueuePolicy::INITIAL,
    );
    pure.submit(vec![transition.clone()])?;
    let dir = tempfile::Builder::new()
        .prefix("crypto_i43_terminal_")
        .tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let writer = WriterSink {
        writer: open_ledger_writer(&path, run_key)?,
        watermark: Watermark::W0,
    };
    let mut persisted = LedgerTask::new(
        HashChain::genesis(&run_key),
        Some(Box::new(writer)),
        LedgerQueuePolicy::INITIAL,
    );
    persisted.submit(vec![transition.clone()])?;
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let tail = reader.verify()?;
    assert_eq!(tail.chain.head, pure.chain().head());
    assert_eq!(tail.chain.head, persisted.chain().head());
    let row = reader.read_row(1)?.ok_or("wire row")?;
    assert!(row.external_payload().is_some());
    let wire = DurableTransition {
        kind: row.kind,
        available_at: row.available_at,
        payload: row.payload_value()?,
    };
    assert_eq!(wire.digest()?, transition.digest()?);
    let decoded = TerminalOrderSource::read_at(
        &reader,
        1,
        run_key,
        source.body().native.fields().intent.intent_hash,
    )?;
    assert_eq!(decoded.source_id(), source.source_id());
    Ok(())
}
