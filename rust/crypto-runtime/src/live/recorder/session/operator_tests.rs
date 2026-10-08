//! Original single-writer inbox -> native session/R11/ledger -> read-only causal receipts.
mod cold;
mod retention;
#[path = "../../../../tests/kernel_fixture/mod.rs"]
mod kernel_fixture;
use super::*;
use crate::control::ControlReader;
use crate::kernel::ledger::{LedgerSink, LedgerSinkError, WriterSink};
use crate::kernel::{KernelConfig, OwnedSymbolSource};
use crate::live::policy::LivePolicy;
use crate::live::recorder::RecorderPolicy;
use crate::projection::operator::{OperatorCutBefore, OperatorReceiptCache};
use crypto_domain::authority::{OperatorCommand, OperatorCommandFields, OperatorCommandKind};
use crypto_domain::readmodel::{AxisProjection, ReadModelState};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_store::control_inbox::InboxReadLimits;
use crypto_store::lake::ZoneCap;
use crypto_store::ledger::{LedgerPolicy, LedgerReader, LockOwner, TransitionRecord, Watermark};
use crypto_store::tape::{TapeOptions, TapePolicy, TapeReader, TapeWriter};
use kernel_fixture::{Fallible, MINUTE, SYNTH_START};
use serde_json::{Map, Value};
use std::path::Path;
use std::process::Command;
use std::time::Duration;

fn input_policy() -> DecisionInputPolicy {
    let recorder = RecorderPolicy::initial();
    DecisionInputPolicy {
        barrier: crypto_data::barrier::BarrierPolicy::INITIAL,
        max_pending_events: 64,
        max_pending_bytes: 65536,
        retained_minutes: 16,
        official_mark_window: recorder.mark_official_window,
        mark_close_grace: recorder.rollup_close_grace,
    }
}
fn receipt_limits() -> InboxReadLimits {
    InboxReadLimits {
        max_file_bytes: 1 << 20,
        max_rows: 8,
        // Original command text plus full escaped receipt/source/position proof is bounded.
        max_text_bytes: 16384,
        max_single_text_bytes: 1024,
        busy_timeout: Duration::from_millis(50),
    }
}
fn recorder() -> RecorderCore {
    RecorderCore::new(
        LivePolicy::initial(),
        RecorderPolicy::initial(),
        Ts(SYNTH_START),
    )
}
fn tape(root: &Path) -> Fallible<TapeWriter> {
    Ok(TapeWriter::open(
        &root.join("tape"),
        TapeOptions {
            owner: LockOwner::current("operator-receipt-fixture"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                // Keep the native 64MiB segment policy; this fixture needs room to reserve it.
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
    )?)
}
fn writer(root: &Path, config: &KernelConfig) -> Fallible<WriterSink> {
    Ok(WriterSink {
        writer: kernel_fixture::open_ledger_writer(&root.join("ledger.sqlite3"), config.run_key)?,
        watermark: Watermark::W0,
    })
}
fn sources() -> Fallible<Vec<OwnedSymbolSource<'static>>> {
    Ok(vec![OwnedSymbolSource {
        symbol: Symbol::BTC,
        book: kernel_fixture::synthetic_book(&[])?,
        history_start: Ts(SYNTH_START),
        last_close: Ts(SYNTH_START),
        context: &crate::replay::context::EMPTY_CONTEXT,
        limits: crypto_map::producers::StreamLimits {
            max_bars_per_tf: 1024,
            max_zones: 4096,
            max_revisions: 16384,
            max_live_members: 4096,
        },
    }])
}
fn cut(minute: i64) -> Ts {
    Ts(SYNTH_START + minute * MINUTE + 3 * Dur::SECOND.0)
}
fn command(seq: i64, kind: OperatorCommandKind, at: Ts) -> Fallible<OperatorCommand> {
    Ok(OperatorCommand::try_from(OperatorCommandFields {
        seq,
        nonce: format!("original-{seq}"),
        command: kind,
        reason: "isolated original operator receipt".into(),
        requested_by: "native-control-test".into(),
        requested_at_us: at,
    })?)
}
fn receipt(rows: &[Map<String, Value>], seq: i64) -> Fallible<&Map<String, Value>> {
    let sequence = seq.to_string();
    rows.iter()
        .find(|row| row.get("inbox_seq").and_then(Value::as_str) == Some(sequence.as_str()))
        .ok_or_else(|| "original command receipt".into())
}
fn command_step(at: Ts, commands: Vec<(OperatorCommand, u64)>) -> Fallible<TapeStep> {
    let boundary = crypto_domain::time::Tf::M1.bar_open(at)?;
    let mut step = kernel_fixture::bars_step(boundary, &[])?;
    let mut fields = step.batch.into_fields();
    fields.decision_at = at;
    fields.barrier =
        crypto_domain::step::BarrierClosed::try_from(crypto_domain::step::BarrierClosedFields {
            boundary,
            present_mask: std::collections::BTreeSet::from([Symbol::BTC]),
            closed_at: at,
        })?;
    for (command, sequence) in commands {
        let source = command.requested_at_us;
        let body = EventPayload::Operator(command);
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: None,
                source_event_time: Some(source),
                available_at: at,
                ingest_seq: Some(sequence),
                provenance: Provenance::ADirect,
            },
            &body,
        )?;
        step.payloads.insert(envelope.event_id, body);
        fields.events.push(envelope);
    }
    step.batch = crypto_domain::step::StepBatch::try_from(fields)?;
    Ok(step)
}
fn validated(rows: Vec<Map<String, Value>>, at: Ts) -> Fallible<()> {
    AxisProjection {
        axis: "health".into(),
        as_of_us: at.0,
        state: ReadModelState::Ready,
        reason_codes: vec![],
        policy_fingerprint: "original fixture".into(),
        ledger_ref: "original confirmed ledger".into(),
        rows,
    }
    .validate(50_000, 8 << 20)?;
    Ok(())
}
fn original_inbox(root: &Path) -> Fallible<std::path::PathBuf> {
    let repo = Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .ok_or("rust root")?
        .parent()
        .ok_or("repo root")?;
    let script = r#"
import sys
from pathlib import Path
import crypto_contracts.operator_inbox as writer
root=Path(sys.argv[1]); seed=int(sys.argv[2])
for nonce,mode,offset in [('pre-genesis','KILL_CLEAR',-1),('first-noop','KILL_ENTRIES',10),
                          ('flatten','KILL_FLATTEN',11),('latched-noop','KILL_ENTRIES',12)]:
    writer.time.time_ns=lambda offset=offset: (seed+offset*1000000)*1000
    writer.operator_command(mode,'original '+nonce,'native-control-test',data_root=root,nonce=nonce)
"#;
    let output = Command::new(repo.join(".venv-win/Scripts/python.exe"))
        .args(["-c", script])
        .arg(root)
        .arg(SYNTH_START.to_string())
        .env("PYTHONPATH", repo.join("python/src"))
        .output()?;
    if !output.status.success() {
        return Err(String::from_utf8_lossy(&output.stderr).into_owned().into());
    }
    Ok(root.join("runtime_v3/control_inbox.sqlite3"))
}

#[test]
fn original_inbox_noop_and_multiple_commands_publish_only_after_session_commit() -> Fallible<()> {
    let root = tempfile::tempdir()?;
    let inbox = original_inbox(root.path())?;
    let original_bytes = std::fs::read(&inbox)?;
    let config = kernel_fixture::synthetic_config()?;
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(writer(root.path(), &config)?)),
    )?;
    let mut core = recorder();
    let mut sink = tape(root.path())?;
    let mut cache = OperatorReceiptCache::new(receipt_limits());
    let observed = Ts(SYNTH_START + 15 * Dur::SECOND.0);
    let read = ControlReader::new(inbox.clone(), receipt_limits()).read_after(
        None,
        Ts(SYNTH_START),
        observed,
    );
    assert_eq!(
        read.commands.iter().map(|c| c.seq).collect::<Vec<_>>(),
        vec![2, 3, 4]
    );
    for c in &read.observed_commands {
        cache.observe_queued(c, observed);
    }
    assert!(
        cache
            .read_rows(None, observed)
            .iter()
            .filter(|row| row["kind"] == "OPERATOR_RECEIPT")
            .all(|row| row["state"] == "QUEUED")
    );
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    for c in read.commands {
        session.append_control(&mut core, &mut sink, EventPayload::Operator(c), observed)?;
    }
    assert!(session.execute_ready_observed(&mut core, &mut sink, cut(1), &mut cache)?);
    assert_eq!(session.committed_cuts(), 1);
    assert_eq!(session.pending_count(), 0);
    assert_eq!(session.kernel().state().last_inbox_seq, Some(4));
    assert_eq!(
        session.kernel().state().authority.mode,
        crypto_domain::authority::KillMode::Flatten
    );
    let position = session.checkpoint_position_checked(cut(1))?.clone();
    let rows = cache.read_rows(Some(4), cut(1));
    let receipt_wire_bytes = rows
        .iter()
        .filter(|row| row["kind"] == "OPERATOR_RECEIPT")
        .map(serde_json::to_vec)
        .collect::<Result<Vec<_>, _>>()?
        .iter()
        .map(Vec::len)
        .sum::<usize>();
    assert!(receipt_wire_bytes <= receipt_limits().max_text_bytes);
    for (seq, detail, changed) in [
        (2, "NO_OP", false),
        (3, "MODE_CHANGED", true),
        (4, "NO_OP", false),
    ] {
        let row = receipt(&rows, seq)?;
        assert_eq!(row["state"], "APPLIED");
        assert_eq!(row["receipt_detail"], detail);
        assert_eq!(row["mode_changed"], changed);
        assert_eq!(row["confirmed_cut_us"], cut(1).0);
        assert_eq!(row["tape_content_digest"], position.content_digest.to_hex());
        assert_eq!(row["cut_authority_after"], "KILL_FLATTEN");
    }
    assert!(receipt(&rows, 2)?.get("applied_authority_mode").is_none());
    assert_eq!(receipt(&rows, 3)?["applied_authority_mode"], "KILL_FLATTEN");
    let original_commands = crate::decision_tape::decode_positioned_steps(
        &TapeReader::open(&root.path().join("tape"))?
            .records()
            .collect::<Result<Vec<_>, _>>()?
            .as_slice(),
        Some((position.prefix_first_seq, position.last_seq)),
        true,
    )?;
    let actual = &original_commands[0].step;
    for envelope in &actual.batch.events {
        if let Some(EventPayload::Operator(c)) = actual.payloads.get(&envelope.event_id) {
            let row = receipt(&rows, c.seq)?;
            assert_eq!(row["nonce"], c.nonce);
            assert_eq!(row["requested_at_us"], c.requested_at_us.0);
            assert_eq!(row["source_event_id"], envelope.event_id.0.to_hex());
            assert_eq!(row["source_received_at_us"], observed.0);
        }
    }
    let chain = *session.kernel().chain();
    let summary = session.kernel().state().build_summary();
    validated(cache.read_rows(Some(4), cut(2)), cut(1))?;
    assert_eq!(*session.kernel().chain(), chain);
    assert_eq!(session.kernel().state().build_summary(), summary);
    assert_eq!(
        receipt(&cache.read_rows(Some(4), cut(2)), 2)?["confirmed_cut_us"],
        cut(1).0
    );
    assert_eq!(std::fs::read(&inbox)?, original_bytes);
    Ok(())
}

#[test]
fn staged_original_cut_is_invisible_without_input_and_position_commit() -> Fallible<()> {
    let root = tempfile::tempdir()?;
    let config = kernel_fixture::synthetic_config()?;
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(writer(root.path(), &config)?)),
    )?;
    let mut core = recorder();
    let mut sink = tape(root.path())?;
    let mut inputs = DecisionInputs::new(Ts(SYNTH_START), input_policy())?;
    let at = Ts(SYNTH_START + 10 * Dur::SECOND.0);
    let c = command(1, OperatorCommandKind::KillFlatten, at)?;
    let sequence = core.reserve_input_sequence(1, at, &mut sink)?;
    inputs.append_control(EventPayload::Operator(c.clone()), at, sequence)?;
    let mut cache = OperatorReceiptCache::new(receipt_limits());
    cache.observe_queued(&c, at);
    let before = OperatorCutBefore::capture(&kernel);
    let step = inputs.prepare(cut(1))?.ok_or("native prepared cut")?;
    let (_, position) = core.execute_decision_cut_staged_observed(
        &mut kernel,
        &mut sink,
        &step,
        &mut |step, rows, position, kernel| cache.stage(&before, step, rows, position, kernel),
    )?;
    assert!(core.last_decision_position_checked()?.is_none());
    assert_eq!(inputs.pending_count(), 1);
    assert_ne!(
        receipt(&cache.read_rows(kernel.state().last_inbox_seq, cut(1)), 1)?["state"],
        "APPLIED"
    );
    let chain = *kernel.chain();
    cache.abort("ISOLATED_SESSION_COMMIT_NOT_ACKNOWLEDGED");
    cache.commit(&position, &kernel);
    assert_ne!(
        receipt(&cache.read_rows(kernel.state().last_inbox_seq, cut(1)), 1)?["state"],
        "APPLIED"
    );
    assert_eq!(*kernel.chain(), chain);
    Ok(())
}

struct FailAfterFirst {
    writer: WriterSink,
    accepted: usize,
}
impl LedgerSink for FailAfterFirst {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if self.accepted != 0 {
            return Err(LedgerSinkError::Failed(
                "isolated failure after original P0 commit".into(),
            ));
        }
        self.writer.append(batch)?;
        self.accepted += 1;
        Ok(())
    }
}
#[test]
fn a_partial_native_ledger_commit_never_publishes_applied_or_consumes_pending_inputs()
-> Fallible<()> {
    let root = tempfile::tempdir()?;
    let config = kernel_fixture::synthetic_config()?;
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(FailAfterFirst {
            writer: writer(root.path(), &config)?,
            accepted: 0,
        })),
    )?;
    let mut core = recorder();
    let mut sink = tape(root.path())?;
    let at = Ts(SYNTH_START + 10 * Dur::SECOND.0);
    let c = command(1, OperatorCommandKind::KillFlatten, at)?;
    let mut cache = OperatorReceiptCache::new(receipt_limits());
    cache.observe_queued(&c, at);
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    session.append_control(&mut core, &mut sink, EventPayload::Operator(c), at)?;
    assert!(
        session
            .execute_ready_observed(&mut core, &mut sink, cut(1), &mut cache)
            .is_err()
    );
    assert_eq!(session.committed_cuts(), 0);
    assert_eq!(session.pending_count(), 1);
    assert!(session.kernel().confirmation().failed.is_some());
    assert!(core.last_decision_position_checked().is_err());
    assert_ne!(
        receipt(
            &cache.read_rows(session.kernel().state().last_inbox_seq, cut(1)),
            1
        )?["state"],
        "APPLIED"
    );
    let ledger = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?;
    assert!(
        ledger
            .rows_after(0)
            .collect::<Result<Vec<_>, _>>()?
            .iter()
            .any(|row| row.kind == K::AuthorityChanged),
        "first native authority batch really committed before failure"
    );
    Ok(())
}

#[test]
fn actual_genesis_and_consumed_sequence_refusals_keep_original_causal_witnesses() -> Fallible<()> {
    let root = tempfile::tempdir()?;
    let config = kernel_fixture::synthetic_config()?;
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(writer(root.path(), &config)?)),
    )?;
    let mut core = recorder();
    let mut sink = tape(root.path())?;
    let mut cache = OperatorReceiptCache::new(receipt_limits());
    let stale = command(1, OperatorCommandKind::KillClear, Ts(SYNTH_START - 1))?;
    let next = command(
        2,
        OperatorCommandKind::KillEntries,
        Ts(SYNTH_START + 10 * Dur::SECOND.0),
    )?;
    for (minute, commands) in [(1, vec![stale, next.clone()]), (2, vec![next.clone()])] {
        let commands = commands
            .into_iter()
            .enumerate()
            .map(|(index, c)| (c, (minute as u64) * 10 + index as u64))
            .collect();
        let step = command_step(cut(minute), commands)?;
        let before = OperatorCutBefore::capture(&kernel);
        let (_, position) = core.execute_decision_cut_staged_observed(
            &mut kernel,
            &mut sink,
            &step,
            &mut |step, rows, position, kernel| cache.stage(&before, step, rows, position, kernel),
        )?;
        core.last_decision_position = Some(position.clone());
        cache.commit(&position, &kernel);
    }
    let rows = cache.read_rows(Some(2), cut(2));
    assert_eq!(receipt(&rows, 1)?["state"], "STALE");
    assert_eq!(receipt(&rows, 1)?["requested_at_us"], SYNTH_START - 1);
    assert_eq!(receipt(&rows, 2)?["state"], "APPLIED");
    assert_eq!(receipt(&rows, 2)?["confirmed_cut_us"], cut(1).0);
    let mut unobserved_previous = OperatorReceiptCache::new(receipt_limits());
    let step = command_step(cut(3), vec![(next, 40)])?;
    let before = OperatorCutBefore::capture(&kernel);
    let (_, position) = core.execute_decision_cut_staged_observed(
        &mut kernel,
        &mut sink,
        &step,
        &mut |step, rows, position, kernel| {
            unobserved_previous.stage(&before, step, rows, position, kernel)
        },
    )?;
    core.last_decision_position = Some(position.clone());
    unobserved_previous.commit(&position, &kernel);
    let refused = unobserved_previous.read_rows(Some(2), cut(3));
    assert_eq!(receipt(&refused, 2)?["state"], "REFUSED");
    assert_eq!(receipt(&refused, 2)?["confirmed_cut_us"], cut(3).0);
    assert!(receipt(&refused, 2)?.get("receipt_detail").is_none());
    // Original command-only native branch uses seq order, even if the first command's
    // original source observation/ingest sequence comes after the second command's.
    let third = command(3, OperatorCommandKind::KillFlatten, cut(3))?;
    let fourth = command(4, OperatorCommandKind::KillEntries, cut(3))?;
    let step = command_step(cut(4), vec![(third.clone(), 51), (fourth.clone(), 50)])?;
    let mut proof_limited = OperatorReceiptCache::new(InboxReadLimits {
        max_text_bytes: 512,
        ..receipt_limits()
    });
    proof_limited.observe_queued(&fourth, cut(3));
    let before = OperatorCutBefore::capture(&kernel);
    let (_, position) = core.execute_decision_cut_staged_observed(
        &mut kernel,
        &mut sink,
        &step,
        &mut |step, rows, position, kernel| {
            cache.stage(&before, step, rows, position, kernel);
            proof_limited.stage(&before, step, rows, position, kernel);
        },
    )?;
    core.last_decision_position = Some(position.clone());
    cache.commit(&position, &kernel);
    proof_limited.commit(&position, &kernel);
    let ordered = cache.read_rows(Some(4), cut(4));
    assert_eq!(receipt(&ordered, 3)?["state"], "APPLIED");
    assert_eq!(receipt(&ordered, 3)?["receipt_detail"], "MODE_CHANGED");
    assert_eq!(receipt(&ordered, 4)?["state"], "APPLIED");
    assert_eq!(receipt(&ordered, 4)?["receipt_detail"], "NO_OP");
    let missing_proof = proof_limited.read_rows(Some(4), cut(4));
    assert_eq!(missing_proof[0]["state"], "MISSING");
    assert_eq!(
        missing_proof[0]["reason"],
        "COMMAND_CUT_RECEIPT_JSON_BUDGET_EXCEEDED"
    );
    assert_eq!(receipt(&missing_proof, 4)?["state"], "MISSING");
    assert_eq!(receipt(&missing_proof, 4)?["nonce"], fourth.nonce);
    assert_eq!(
        receipt(&missing_proof, 4)?["operator_reason"],
        fourth.reason
    );
    // Exact JSON (including keys, escaped strings, numbers and proof overhead) consumes the
    // original receipt budget. Eviction and an individually oversized row are not truncation.
    let mut one_row = OperatorReceiptCache::new(InboxReadLimits {
        max_rows: 1,
        ..receipt_limits()
    });
    one_row.observe_queued(&third, cut(4));
    one_row.observe_queued(&fourth, cut(4));
    let evicted = one_row.read_rows(Some(4), cut(4));
    assert!(receipt(&evicted, 3).is_err());
    assert_eq!(evicted[0]["state"], "MISSING");
    assert_eq!(evicted[0]["evicted_receipts"], "1");
    let raw_text_bytes = fourth.nonce.len() + fourth.reason.len() + fourth.requested_by.len();
    let mut too_small = OperatorReceiptCache::new(InboxReadLimits {
        max_text_bytes: raw_text_bytes,
        ..receipt_limits()
    });
    too_small.observe_queued(&fourth, cut(4));
    let omitted = too_small.read_rows(Some(4), cut(4));
    assert_eq!(omitted.len(), 1);
    assert_eq!(omitted[0]["state"], "MISSING");
    assert_eq!(omitted[0]["reason"], "COMMAND_RECEIPT_BUDGET_EXCEEDED");
    validated(rows, cut(2))?;
    validated(ordered, cut(4))?;
    Ok(())
}
