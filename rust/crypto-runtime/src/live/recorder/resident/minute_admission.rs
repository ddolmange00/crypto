//! Durable range permission precedes HTTP intake; no additional Kernel event or effect.
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use crypto_store::holdout::HoldoutLedger;

use crate::decision_tape::{
    MINUTE_ADMISSION_VERSION, MinuteAdmission, MinuteAdmissionDirective, encode_minute_admission,
    minute_admission_for_receipt,
};
use crate::kernel::Kernel;
use crate::live::error::LiveError;
use crate::live::ingest::{ClosedMinutePlan, ClosedMinutePollCommand, MinuteAdmissionReceipt};
use crate::live::recorder::core::RecorderCore;
use crate::live::recorder::sink::StoreRollupSink;

pub(in crate::live::recorder) fn append_closed_minute_admission(
    core: &mut RecorderCore,
    sink: &mut StoreRollupSink,
    kernel: &Kernel<'_>,
    guard: &HoldoutLedger,
    command: ClosedMinutePollCommand,
    confirmed_through: Ts,
    at: Ts,
) -> Result<MinuteAdmissionReceipt, LiveError> {
    let confirmation = kernel.confirmation();
    if confirmation.failed.is_some()
        || confirmation.queued_rows != 0
        || confirmation.pending_boundaries != 0
    {
        return Err(fail(
            "minute admission requires a fully confirmed native prefix",
        ));
    }
    let directive = match command {
        ClosedMinutePollCommand::Range(plan) => {
            if ClosedMinutePlan::authorize(guard, plan.start, plan.end, plan.limit, at)? != plan {
                return Err(fail("minute admission authorization clock differs"));
            }
            MinuteAdmissionDirective::Range {
                start: plan.start,
                end: plan.end,
                limit: plan.limit,
                authorized_at: plan.authorized_at,
            }
        }
        ClosedMinutePollCommand::Ordinary => MinuteAdmissionDirective::Finished {
            through: confirmed_through,
        },
        ClosedMinutePollCommand::Waiting => {
            return Err(fail("waiting cannot authorize minute intake"));
        }
    };
    let holdout_head = Digest32::from_hex(&guard.summary().last_sha256).map_err(fail)?;
    // Reserve first: the lease itself belongs to the same original physical prefix.
    let ingest_seq = core.reserve_input_sequence(1, at, sink)?;
    let before = sink.tape_writer().prefix().map_err(fail)?;
    let before_tape_seq = sink
        .tape_writer()
        .next_seq()
        .checked_sub(1)
        .ok_or_else(|| fail("minute admission Tape origin is missing"))?;
    if before.first_seq != 1 {
        return Err(fail("minute admission requires the original Tape prefix"));
    }
    let admission = MinuteAdmission {
        version: MINUTE_ADMISSION_VERSION.into(),
        run_key: kernel.read_run_key(),
        genesis_at: kernel.genesis_at(),
        last_cut: core.last_decision_position_checked()?.cloned(),
        confirmed_through,
        chain_count: kernel.chain().count(),
        chain_head: kernel.chain().head(),
        holdout_head,
        before_tape_seq,
        before,
        ingest_seq,
        observed_at: at,
        directive,
    };
    let record = encode_minute_admission(&admission).map_err(fail)?;
    let receipt = sink.write_metadata(&record)?;
    let positioned = minute_admission_for_receipt(&record, receipt).map_err(fail)?;
    Ok(MinuteAdmissionReceipt {
        tape_sequence: positioned.receipt.tape_sequence,
        prefix_digest: positioned.receipt.prefix_digest,
        admission_digest: positioned.receipt.admission_digest,
    })
}

fn fail(error: impl std::fmt::Display) -> LiveError {
    LiveError::frame(format!("resident minute admission: {error}"))
}
