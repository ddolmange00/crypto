//! Source-only synthetic inputs; no restore_state, injected campaign, or injected order.
use super::{first_trade_fixture as first, kernel_fixture::*};
use crypto_domain::capability::CapabilityState;
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Px, Qty, Ts};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_runtime::kernel::event::{
    BookFact, BookSource, EnvelopeFacts, EventPayload, TradeFact, build_envelope,
};
use crypto_runtime::replay::kernel_run::TapeStep;
use crypto_shadow::arms::{BookLevel, BookSnapshot};

pub fn add(step: &mut TapeStep, payload: EventPayload, received: Ts, seq: u64) -> Fallible<()> {
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(Symbol::BTC),
            source_event_time: None,
            available_at: received,
            ingest_seq: Some(seq),
            provenance: Provenance::ADirect,
        },
        &payload,
    )?;
    step.payloads.insert(envelope.event_id, payload);
    let mut fields = step.batch.clone().into_fields();
    fields.events.push(envelope);
    step.batch = crypto_domain::step::StepBatch::try_from(fields)?;
    Ok(())
}
pub fn book(id: u64, at: Ts, baseline: bool) -> BookFact {
    BookFact {
        source: BookSource::TopOnly,
        update_id: id,
        previous_update_id: None,
        baseline,
        sync: CapabilityState::Ready,
        source_event_time: at,
        received_at: at,
        book: BookSnapshot {
            bids: vec![BookLevel {
                px: px(10761.0),
                qty: Qty(100_000_000),
            }],
            asks: vec![BookLevel {
                px: px(10762.0),
                qty: Qty(100_000_000),
            }],
        },
    }
}
pub fn trade(id: u64, at: Ts, qty: Qty, sell: bool, baseline: bool) -> TradeFact {
    TradeFact {
        agg_trade_id: id,
        price: px(10760.5),
        qty,
        buyer_is_maker: sell,
        trade_time: at,
        source_event_time: at,
        received_at: at,
        baseline,
        sync: CapabilityState::Ready,
    }
}

pub fn market(step: &mut TapeStep, index: usize, consume: Option<Qty>) -> Fallible<()> {
    market_with_sequence(step, index, consume, (index - 4560) as u64 * 2)
}

/// Same original F2 market facts, with room for the caller's additional CORE5 bar envelopes.
pub fn market_with_sequence(
    step: &mut TapeStep,
    index: usize,
    consume: Option<Qty>,
    sequence: u64,
) -> Fallible<()> {
    let at = step.batch.decision_at;
    let receipt = Ts(at.0 - 1);
    let id = (index - 4560) as u64;
    // Fresh observations at each actual barrier. The single print is an individual trade,
    // not a fabricated share of the bar volume. Wrong aggressors keep continuity only.
    add(
        step,
        EventPayload::Book(book(id, receipt, index == 4561)),
        receipt,
        sequence,
    )?;
    add(
        step,
        EventPayload::Trade(trade(
            id,
            receipt,
            consume.unwrap_or(Qty(1)),
            consume.is_some(),
            index == 4561,
        )),
        receipt,
        sequence.checked_add(1).ok_or("market sequence overflow")?,
    )
}

pub fn kill(step: &mut TapeStep) -> Fallible<()> {
    use crypto_domain::authority::{OperatorCommand, OperatorCommandFields, OperatorCommandKind};
    first::add_payload(
        step,
        EventPayload::Operator(OperatorCommand::try_from(OperatorCommandFields {
            seq: 2,
            nonce: "f2-cancel".into(),
            command: OperatorCommandKind::KillEntries,
            reason: "isolated partial remainder".into(),
            requested_by: "fixture".into(),
            requested_at_us: step.batch.decision_at,
        })?),
    )
}

pub fn validate_protected(
    state: &crypto_runtime::kernel::DecisionState,
    original: &crypto_runtime::kernel::CampaignState,
    stop: &mut Option<Px>,
) -> Fallible<()> {
    let c = state
        .campaigns
        .get(&original.campaign_id)
        .ok_or("original A")?;
    assert_eq!(c.pin, original.pin);
    assert_eq!(c.r0_plan, original.r0_plan);
    if c.inventory().0 > 0 {
        let p = c.protection.ok_or("partial inventory protected")?;
        assert!(p.reduce_only);
        if let Some(old) = *stop {
            assert!(p.realtime_stop.px >= old, "long SL no-retreat");
        }
        *stop = Some(p.realtime_stop.px);
        assert!(state.debt.debt(c.campaign_id)?.is_none());
    }
    Ok(())
}

pub fn activate(
    step: &mut TapeStep,
    state: &crypto_runtime::kernel::DecisionState,
    active: Vec<crypto_domain::strategy_activation::ActivePackage>,
    id: &str,
) -> Fallible<crypto_domain::strategy_activation::PackageActivation> {
    use crypto_domain::strategy_activation::{ACTIVATION_SCHEMA, PackageActivation};
    let command = PackageActivation {
        schema: ACTIVATION_SCHEMA.into(),
        command_id: id.into(),
        nonce: id.into(),
        requested_at: step.batch.decision_at,
        expected_generation: state.package_registry.snapshot().generation,
        expected_kill_epoch: state.authority.kill_epoch,
        active,
    };
    first::add_payload(step, EventPayload::PackageActivation(command.clone()))?;
    Ok(command)
}

pub fn open_tape(root: &std::path::Path) -> Fallible<crypto_store::tape::TapeWriter> {
    use crypto_store::ledger::lock::LockOwner;
    use crypto_store::tape::{TapeOptions, TapePolicy, TapeWriter};
    Ok(TapeWriter::open(
        root,
        TapeOptions {
            owner: LockOwner::current("i45-partial-cold-rollback"),
            policy: TapePolicy::default(),
            zone: crypto_store::lake::ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
    )?)
}

pub fn state_limits() -> crypto_runtime::kernel::snapshot::KernelSnapshotLimits {
    use crypto_domain::snapshot::SnapshotLimits;
    use crypto_runtime::kernel::snapshot::KernelSnapshotLimits;
    use crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits;
    KernelSnapshotLimits {
        owner: SnapshotLimits {
            max_entries: 65536,
            max_string_bytes: 65536,
        },
        campaign: CampaignSnapshotLimits {
            max_entries: 65536,
            max_string_bytes: 65536,
            protection: crypto_shadow::protection::ProtectionSnapshotLimits {
                max_pending_minutes: 4096,
                max_line_history: 4096,
                max_filled_versions: 4096,
            },
        },
    }
}

// The existing kernel_checkpoint_recovery artifact bounds; this is fixture storage only.
pub fn file_limits() -> crypto_store::checkpoint::CheckpointLimits {
    crypto_store::checkpoint::CheckpointLimits {
        max_file_bytes: 64 << 20,
        max_frame_bytes: 4 << 20,
        max_frame_uncompressed_bytes: 4 << 20,
        max_tokens: 1_000_000,
        max_text_bytes: 32 << 20,
        max_scalar_bytes: 65536,
        max_depth: 128,
        frame_rows: 4096,
        frame_text_bytes: 65536,
    }
}

#[derive(Clone, Copy)]
pub struct ColdCheckpointLimits {
    pub(crate) kernel: crypto_runtime::kernel::snapshot::KernelSnapshotLimits,
    pub(crate) artifact: crypto_store::checkpoint::CheckpointLimits,
}

#[derive(serde::Deserialize)]
struct ResidentCheckpointBudgets {
    max_checkpoint_file_bytes: u64,
    max_checkpoint_tokens: u64,
    max_snapshot_entries: usize,
    max_snapshot_text_bytes: usize,
}

pub fn read_cold_checkpoint_limits() -> Fallible<ColdCheckpointLimits> {
    // Source config only. No resident preparation, lake load or operating path is invoked.
    let config: ResidentCheckpointBudgets =
        toml::from_str(include_str!("../../../../config/v3/resident.toml"))?;
    assert_eq!(
        (
            config.max_snapshot_entries,
            config.max_checkpoint_tokens,
            config.max_checkpoint_file_bytes
        ),
        (20_000_000, 128_000_000, 805_306_368),
        "this case uses the explicitly approved resident resource contract"
    );
    // Keep the stricter original qualification ceiling after the resident's temporary text
    // runway was raised. Increasing production capacity must not weaken this recovery case.
    let text_limit = 32 << 20;
    assert!(config.max_snapshot_text_bytes >= text_limit);
    let mut artifact = file_limits();
    artifact.max_file_bytes = config.max_checkpoint_file_bytes;
    artifact.max_frame_bytes = config.max_checkpoint_file_bytes.min(4 << 20);
    artifact.max_tokens = config.max_checkpoint_tokens;
    artifact.max_text_bytes = text_limit as u64;
    artifact.validate()?;
    // Same mapping as live/recorder/resident/command/preparation::checkpoint_limits.
    let mut kernel = state_limits();
    kernel.owner.max_entries = config.max_snapshot_entries;
    kernel.owner.max_string_bytes = text_limit;
    kernel.campaign.max_entries = config.max_snapshot_entries;
    kernel.campaign.max_string_bytes = text_limit;
    kernel.campaign.protection.max_pending_minutes = config.max_snapshot_entries;
    kernel.campaign.protection.max_line_history = config.max_snapshot_entries;
    kernel.campaign.protection.max_filled_versions = config.max_snapshot_entries;
    Ok(ColdCheckpointLimits { kernel, artifact })
}

struct NativeStateDigestWriter {
    hash: crypto_domain::canonical::TaggedHasher,
    bytes: u64,
}
impl std::io::Write for NativeStateDigestWriter {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        self.bytes = self
            .bytes
            .checked_add(bytes.len() as u64)
            .ok_or_else(|| std::io::Error::other("native state digest byte count overflow"))?;
        self.hash.update(bytes);
        Ok(bytes.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

fn full_state_digest(
    kernel: &crypto_runtime::kernel::Kernel<'_>,
    limits: ColdCheckpointLimits,
) -> Fallible<crypto_domain::ids::Digest32> {
    use std::io::Write;
    let started = std::time::Instant::now();
    let at = kernel
        .state()
        .last_decision_at
        .ok_or("completed native cut")?;
    eprintln!("I45 native state digest capture begin: cut={}", at.0);
    let captured = kernel.capture_full_state(at, limits.kernel.campaign)?;
    eprintln!(
        "I45 native state digest capture complete: elapsed={:?}",
        started.elapsed()
    );
    // Compare every original typed section without materializing a JSON Value tree or the
    // entire serialized state. This separate test tag does not change the production canonical
    // digest or artifact wire. Native sections use ordered maps and exact numeric wrappers.
    let mut output = std::io::BufWriter::with_capacity(
        64 << 10,
        NativeStateDigestWriter {
            hash: crypto_domain::canonical::TaggedHasher::new(
                "crypto.test.I45NativeColdStateStream.v1",
            ),
            bytes: 0,
        },
    );
    serde_json::to_writer(&mut output, captured.sections())?;
    output.flush()?;
    let output = output.into_inner().map_err(|error| error.into_error())?;
    eprintln!(
        "I45 native state digest complete: bytes={}, elapsed={:?}",
        output.bytes,
        started.elapsed()
    );
    Ok(crypto_domain::ids::Digest32(output.hash.finalize()))
}

pub fn record_pending_checkpoint(
    kernel: &mut crypto_runtime::kernel::Kernel<'_>,
    root: &std::path::Path,
    tape_root: &std::path::Path,
    end: u64,
    steps: u64,
    original: &crypto_runtime::kernel::state::StageOrder,
    limits: ColdCheckpointLimits,
) -> Fallible<u64> {
    use crypto_domain::shadow::OrderState;
    use crypto_runtime::decision_tape::{PositionedTapeItem, PositionedTapeReader};
    use crypto_store::ledger::{LedgerPolicy, LedgerReader};
    use crypto_store::tape::TapeReader;
    let at = kernel
        .state()
        .last_decision_at
        .ok_or("completed native cut")?;
    let current = kernel
        .state()
        .orders
        .get(&original.order.intent_hash())
        .ok_or("original native order absent at pending checkpoint")?;
    assert_eq!(current.order.state(), OrderState::CancelPending);
    assert_eq!(
        current
            .order
            .closing()
            .ok_or("original closing source")?
            .requested_at,
        at
    );
    assert_eq!(current.order.booked(), original.order.booked());
    assert_eq!(current.consumed_fills, original.consumed_fills);
    assert_eq!(current.order.fills(), original.order.fills());
    let held = &kernel.state().campaigns[&original.campaign_id];
    assert!(
        held.budget
            .released_reservation(original.reservation_id)
            .is_none()
    );
    assert!(held.budget.outstanding_risk()?.0 > 0);
    eprintln!("I45 partial checkpoint capture begin: cut={}", at.0);
    let captured = kernel.capture_full_state(at, limits.kernel.campaign)?;
    eprintln!("I45 partial checkpoint capture complete");
    let pending = captured
        .sections()
        .decision
        .orders
        .iter()
        .find(|(hash, _)| *hash == original.order.intent_hash())
        .ok_or("captured original order")?;
    assert_eq!(
        pending.1.native.restore_order().state(),
        OrderState::CancelPending
    );
    assert_eq!(pending.1.stage.consumed_fills, original.consumed_fills);
    assert_eq!(
        pending.1.stage.approval_intent_hash,
        original.approval_intent_hash
    );
    assert_eq!(pending.1.stage.margin_source, original.margin_source);
    let tape = TapeReader::open(tape_root)?;
    let mut cuts = PositionedTapeReader::new(tape.records(), Some((1, end)), false)?;
    let mut count = 0;
    let mut last = None;
    while let Some(item) = cuts.next_item() {
        let PositionedTapeItem::Step(cut) = item? else {
            return Err("fixture Tape must contain original native cuts only".into());
        };
        count += 1;
        last = Some(cut.position);
    }
    assert_eq!(count, steps);
    let last = last.ok_or("physical checkpoint cut")?;
    assert_eq!(last.decision_at, at);
    assert!(cuts.verified_prefix().is_some());
    let mut observation = crypto_store::checkpoint::CheckpointEncodingObservation::default();
    eprintln!("I45 partial checkpoint artifact encode begin");
    let file = match captured.write_file_observed(
        root,
        "state",
        steps,
        Some(&last),
        limits.artifact,
        &mut observation,
    ) {
        Ok(file) => file,
        Err(error) => {
            print_encoding_failure(&observation, limits.artifact.max_text_bytes);
            return Err(format!("I45 original partial CP encode: {error}").into());
        }
    };
    eprintln!(
        "I45 partial checkpoint artifact published: bytes={}",
        file.bytes
    );
    kernel.record_checkpoint(file, at)?;
    let reader = LedgerReader::open(&root.join("ledger.sqlite3"), &LedgerPolicy::default())?;
    let seq = reader.verify()?.last_seq;
    assert!(
        reader
            .read_row(seq)?
            .ok_or("original CP pointer")?
            .checkpoint()
            .is_some()
    );
    eprintln!("I45 original checkpoint pointer committed: seq={seq}");
    Ok(seq)
}

fn print_encoding_failure(
    observation: &crypto_store::checkpoint::CheckpointEncodingObservation,
    max_text_bytes: u64,
) {
    use std::io::{self, Write};
    const MAX_JSON_BYTES: usize = 8 << 10;
    struct BoundedMetadata {
        bytes: Vec<u8>,
        exceeded: bool,
    }
    impl Write for BoundedMetadata {
        fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
            if bytes.len() > MAX_JSON_BYTES - self.bytes.len() {
                self.exceeded = true;
                return Err(io::Error::other("I45 metadata JSON budget"));
            }
            self.bytes.extend_from_slice(bytes);
            Ok(bytes.len())
        }
        fn flush(&mut self) -> io::Result<()> {
            Ok(())
        }
    }
    let Ok(mut report) = serde_json::to_value(observation) else {
        eprintln!(
            "{{\"schema\":\"crypto.test.I45EncodingFailure.v1\",\"metadata_serialization_failed\":true}}"
        );
        return;
    };
    report["report_max_json_bytes"] = MAX_JSON_BYTES.into();
    report["caller_max_text_bytes"] = max_text_bytes.into();
    report["report_struct_rows_omitted"] = 0.into();
    report["report_phase_rows_omitted"] = 0.into();
    let mut struct_rows_omitted = 0u64;
    let mut phase_rows_omitted = 0u64;
    loop {
        let mut output = BoundedMetadata {
            bytes: Vec::new(),
            exceeded: false,
        };
        if serde_json::to_writer(&mut output, &report).is_ok() {
            eprintln!("{}", String::from_utf8_lossy(&output.bytes));
            return;
        }
        if !output.exceeded {
            eprintln!(
                "{{\"schema\":\"crypto.test.I45EncodingFailure.v1\",\"metadata_serialization_failed\":true}}"
            );
            return;
        }
        // Trim metadata only, retaining the later schema/owner rows and all global counters.
        let selected = [
            ("structs", "report_struct_rows_omitted"),
            ("phases", "report_phase_rows_omitted"),
        ]
        .into_iter()
        .find(|(rows, _)| {
            report
                .get(*rows)
                .and_then(serde_json::Value::as_array)
                .is_some_and(|r| !r.is_empty())
        });
        let Some((rows, omitted)) = selected else {
            eprintln!(
                "{{\"schema\":\"crypto.test.I45EncodingFailure.v1\",\"metadata_report_exceeds_budget\":true}}"
            );
            return;
        };
        if let Some(rows) = report
            .get_mut(rows)
            .and_then(serde_json::Value::as_array_mut)
        {
            rows.remove(0);
        }
        let count = if rows == "structs" {
            struct_rows_omitted += 1;
            struct_rows_omitted
        } else {
            phase_rows_omitted += 1;
            phase_rows_omitted
        };
        report[omitted] = count.into();
    }
}

pub struct ColdPrefix {
    pub checkpoint_seq: u64,
    pub physical_end: u64,
    pub completed_steps: u64,
}

pub fn recover_deactivated<'a>(
    original: crypto_runtime::kernel::Kernel<'a>,
    config: &'a crypto_runtime::kernel::KernelConfig,
    sources: Vec<crypto_runtime::kernel::SymbolSource<'a>>,
    root: &std::path::Path,
    prefix: ColdPrefix,
    limits: ColdCheckpointLimits,
) -> Fallible<crypto_runtime::kernel::Kernel<'a>> {
    use crypto_runtime::kernel::ledger::WriterSink;
    use crypto_runtime::recovery::full_state::{
        CheckpointRecovery, recover_kernel_from_checkpoint,
    };
    use crypto_store::ledger::{LedgerPolicy, LedgerReader, Watermark};
    use crypto_store::tape::TapeReader;
    eprintln!("I45 deactivated original state comparison begin");
    let expected = full_state_digest(&original, limits)?;
    let confirmation = original.confirmation();
    let chain = *original.chain();
    drop(original);
    let ledger = root.join("ledger.sqlite3");
    let reader = LedgerReader::open(&ledger, &LedgerPolicy::default())?;
    let tail = reader.verify()?;
    let tape = TapeReader::open(&root.join("tape"))?;
    eprintln!("I45 authenticated cold recovery begin");
    let recovered = recover_kernel_from_checkpoint(
        config,
        sources,
        &CheckpointRecovery {
            read_control: Default::default(),
            ledger: &reader,
            checkpoint_root: root,
            checkpoint_seq: prefix.checkpoint_seq,
            tape: &tape,
            tape_range: Some((1, prefix.physical_end)),
            artifact_limits: limits.artifact,
            kernel_limits: limits.kernel,
        },
    )?;
    eprintln!("I45 authenticated cold recovery complete");
    assert_eq!(recovered.completed_steps, prefix.completed_steps);
    assert!(
        recovered.matched_suffix_rows > 0,
        "Swap cut cancel confirmation and deactivation are the original committed suffix"
    );
    assert_eq!(recovered.verified_ledger_tail(), tail);
    assert_eq!(
        reader.verify()?,
        tail,
        "cold recovery cannot rewrite original evidence"
    );
    assert_eq!(recovered.kernel.confirmation(), confirmation);
    assert_eq!(*recovered.kernel.chain(), chain);
    assert_eq!(full_state_digest(&recovered.kernel, limits)?, expected);
    let mut kernel = recovered.kernel;
    kernel.replace_sink(Some(Box::new(WriterSink {
        writer: open_ledger_writer(&ledger, config.run_key)?,
        watermark: Watermark::W0,
    })));
    Ok(kernel)
}
