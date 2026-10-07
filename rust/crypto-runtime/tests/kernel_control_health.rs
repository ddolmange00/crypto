//! Native ordered control observations, committed through the actual isolated ledger writer.
mod kernel_fixture;

use crypto_domain::authority::{
    AuthorityChanged, KillMode, OperatorCommand, OperatorCommandFields, OperatorCommandKind,
};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::Ts;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::kernel::event::{
    EnvelopeFacts, EventPayload, InboxAvailability, build_envelope,
};
use crypto_runtime::kernel::ledger::WriterSink;
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::context::ContextSeries;
use crypto_runtime::replay::kernel_run::TapeStep;
use crypto_store::ledger::{LedgerPolicy, LedgerReader, Watermark};
use kernel_fixture::*;

type AuthorityView = (KillMode, u64, Option<i64>);
type Observation = (Ts, u64, EventPayload);

fn operator(seq: i64, command: OperatorCommandKind, receipt: Ts) -> Fallible<EventPayload> {
    Ok(EventPayload::Operator(OperatorCommand::try_from(
        OperatorCommandFields {
            seq,
            nonce: format!("isolated-control-health-{seq}"),
            command,
            reason: "isolated native authority contract".into(),
            requested_by: "kernel-control-health-test".into(),
            requested_at_us: receipt,
        },
    )?))
}

fn inbox(readable: bool) -> EventPayload {
    EventPayload::InboxAvailability(InboxAvailability {
        readable,
        reason: if readable {
            "inbox_readable"
        } else {
            "inbox_io"
        }
        .into(),
    })
}

fn receipt(seconds: i64) -> Ts {
    Ts(SYNTH_START + seconds * 1_000_000)
}

fn control_step(minute: i64, observations: Vec<Observation>) -> Fallible<TapeStep> {
    let mut step = bars_step(Ts(SYNTH_START + minute * MINUTE), &[])?;
    let mut fields = step.batch.into_fields();
    // Deliberately reverse the supplied envelopes: native Tape order must determine authority.
    for (at, sequence, body) in observations.into_iter().rev() {
        let source = match &body {
            EventPayload::Operator(command) => command.requested_at_us,
            _ => at,
        };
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

fn execute_steps(steps: &[TapeStep]) -> Fallible<(Vec<AuthorityView>, Vec<AuthorityChanged>)> {
    let config = synthetic_config()?;
    let book = synthetic_book(&[])?;
    let context = ContextSeries::default();
    let dir = tempfile::Builder::new()
        .prefix("kernel_control_health_")
        .tempdir()?;
    let ledger = dir.path().join("ledger.sqlite3");
    let writer = WriterSink {
        writer: open_ledger_writer(&ledger, config.run_key)?,
        watermark: Watermark::W0,
    };
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close: Ts(SYNTH_START),
            context: &context,
        }],
        Some(Box::new(writer)),
    )?;
    let mut states = Vec::new();
    for step in steps {
        kernel.step(&step.batch, &step.payloads)?;
        assert_eq!(
            kernel.confirmation().queued_rows,
            0,
            "native authority must commit"
        );
        let state = kernel.state();
        states.push((
            state.authority.mode,
            state.authority.kill_epoch,
            state.last_inbox_seq,
        ));
    }
    let reader = LedgerReader::open(&ledger, &LedgerPolicy::default())?;
    let tail = reader.verify()?;
    assert_eq!(tail.chain.head, kernel.chain().head());
    assert_eq!(tail.chain.last_seq, kernel.chain().count());
    let mut authorities = Vec::new();
    for row in reader.rows_after(0) {
        let row = row?;
        if row.kind == K::AuthorityChanged {
            let transition: AuthorityChanged = serde_json::from_str(&row.payload)?;
            assert_eq!(row.available_at, transition.state.available_at);
            authorities.push(transition);
        }
    }
    drop(kernel);
    drop(reader);
    Ok((states, authorities))
}

fn ledger_views(rows: &[AuthorityChanged]) -> Vec<AuthorityView> {
    rows.iter()
        .map(|row| (row.state.mode, row.state.kill_epoch, row.inbox_seq))
        .collect()
}

#[test]
fn clear_then_unreadable_then_readable_stays_latched_until_a_later_explicit_clear() -> Fallible<()>
{
    let steps = [
        control_step(
            1,
            vec![
                (
                    receipt(10),
                    1,
                    operator(1, OperatorCommandKind::KillClear, receipt(10))?,
                ),
                (receipt(20), 2, inbox(false)),
                (receipt(30), 3, inbox(true)),
            ],
        )?,
        control_step(2, vec![(receipt(70), 4, inbox(true))])?,
        control_step(
            3,
            vec![
                (
                    receipt(130),
                    5,
                    operator(2, OperatorCommandKind::KillClear, receipt(130))?,
                ),
                (receipt(130), 6, inbox(true)),
            ],
        )?,
    ];
    let (states, rows) = execute_steps(&steps)?;
    assert_eq!(
        states,
        vec![
            (KillMode::Entries, 3, Some(1)),
            (KillMode::Entries, 3, Some(1)),
            (KillMode::Clear, 4, Some(2)),
        ]
    );
    assert_eq!(
        ledger_views(&rows),
        vec![
            (KillMode::Clear, 2, Some(1)),
            (KillMode::Entries, 3, None),
            (KillMode::Clear, 4, Some(2)),
        ]
    );
    assert_eq!(
        rows[1].state.reason,
        crypto_domain::authority::INBOX_UNREADABLE_REASON
    );
    Ok(())
}

#[test]
fn an_explicit_clear_observed_after_unreadability_can_release_the_latch_in_the_same_cut()
-> Fallible<()> {
    let steps = [
        control_step(
            1,
            vec![(
                receipt(10),
                1,
                operator(1, OperatorCommandKind::KillClear, receipt(10))?,
            )],
        )?,
        control_step(
            2,
            vec![
                (receipt(70), 2, inbox(false)),
                (
                    receipt(80),
                    3,
                    operator(2, OperatorCommandKind::KillClear, receipt(80))?,
                ),
                (receipt(80), 4, inbox(true)),
            ],
        )?,
    ];
    let (states, rows) = execute_steps(&steps)?;
    assert_eq!(
        states,
        vec![(KillMode::Clear, 2, Some(1)), (KillMode::Clear, 4, Some(2))]
    );
    assert_eq!(
        ledger_views(&rows),
        vec![
            (KillMode::Clear, 2, Some(1)),
            (KillMode::Entries, 3, None),
            (KillMode::Clear, 4, Some(2)),
        ]
    );
    Ok(())
}

#[test]
fn equal_receipts_use_original_ingest_sequence_for_clear_and_inbox_failure() -> Fallible<()> {
    let at = receipt(10);
    let step = control_step(
        1,
        vec![
            (at, 11, operator(1, OperatorCommandKind::KillClear, at)?),
            (at, 12, inbox(false)),
            (at, 13, inbox(true)),
        ],
    )?;
    let (states, rows) = execute_steps(&[step])?;
    assert_eq!(states, vec![(KillMode::Entries, 3, Some(1))]);
    assert_eq!(
        ledger_views(&rows),
        vec![(KillMode::Clear, 2, Some(1)), (KillMode::Entries, 3, None),]
    );
    Ok(())
}

#[test]
fn flatten_survives_inbox_failure_entries_and_readability_until_explicit_clear() -> Fallible<()> {
    let steps = [
        control_step(
            1,
            vec![
                (
                    receipt(10),
                    1,
                    operator(1, OperatorCommandKind::KillFlatten, receipt(10))?,
                ),
                (receipt(20), 2, inbox(false)),
                (
                    receipt(30),
                    3,
                    operator(2, OperatorCommandKind::KillEntries, receipt(30))?,
                ),
                (receipt(40), 4, inbox(true)),
            ],
        )?,
        control_step(2, vec![(receipt(70), 5, inbox(true))])?,
        control_step(
            3,
            vec![
                (
                    receipt(130),
                    6,
                    operator(3, OperatorCommandKind::KillClear, receipt(130))?,
                ),
                (receipt(130), 7, inbox(true)),
            ],
        )?,
    ];
    let (states, rows) = execute_steps(&steps)?;
    assert_eq!(
        states,
        vec![
            (KillMode::Flatten, 2, Some(2)),
            (KillMode::Flatten, 2, Some(2)),
            (KillMode::Clear, 3, Some(3)),
        ]
    );
    assert_eq!(
        ledger_views(&rows),
        vec![
            (KillMode::Flatten, 2, Some(1)),
            (KillMode::Clear, 3, Some(3)),
        ]
    );
    Ok(())
}
