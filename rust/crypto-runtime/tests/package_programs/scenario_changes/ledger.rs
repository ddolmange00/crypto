//! Actual native revision at H6; a failing sink must make this instance unusable until recovery.
use super::{
    Fallible, RevisionFixture, build_revision_fixture, kernel_fixture,
    restore_conviction_before_revision, restore_order, source,
};
use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::kernel::ledger::{LedgerSink, LedgerSinkError};
use crypto_runtime::kernel::{Kernel, KernelError};
use crypto_store::ledger::TransitionRecord;
use kernel_fixture::{CAMPAIGN, HOUR, SYNTH_START};
use std::cell::{Cell, RefCell};
use std::rc::Rc;

struct FailedRevisionSink {
    attempted_revision: Rc<RefCell<Vec<TransitionRecord>>>,
}

impl LedgerSink for FailedRevisionSink {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        for row in batch {
            if row.kind != K::ScenarioRevised {
                continue;
            }
            if row.payload["cause"].get("CHANGE_REQUEST").is_some() {
                self.attempted_revision.borrow_mut().push(row.clone());
                return Err(LedgerSinkError::Failed(
                    "injected actual revision write failure".into(),
                ));
            }
        }
        Ok(())
    }
}

#[test]
fn actual_revision_writer_failure_requires_recovery_before_another_barrier() -> Fallible<()> {
    let fixture = build_revision_fixture(true, false)?;
    let config = &fixture.config;
    let bars = &fixture.bars;
    let mut kernel = create_revision_kernel(&fixture)?;
    let mut state = kernel.state().clone();
    let (hash, reservation, _, _) = restore_conviction_before_revision(&mut state, config, false)?;
    kernel.restore_state(state, *kernel.chain(), Some(bars[359].open_time));
    let before = serde_json::to_value(kernel.state().build_summary())?;
    let attempted = Rc::new(RefCell::new(Vec::new()));
    kernel.replace_sink(Some(Box::new(FailedRevisionSink {
        attempted_revision: attempted.clone(),
    })));
    let step = kernel_fixture::bar_step(&bars[359])?;
    let failed = kernel
        .step(&step.batch, &step.payloads)
        .err()
        .ok_or("actual revision write must fail")?;
    assert!(
        matches!(failed, KernelError::Ledger(ref detail) if detail.contains("injected actual revision"))
    );
    assert_eq!(
        attempted.borrow().len(),
        1,
        "the actual writer answer reached the failing sink"
    );
    assert_eq!(
        serde_json::to_value(kernel.state().build_summary())?,
        before
    );
    assert!(!kernel.state().orders[&hash].pending_cancel);
    assert!(
        kernel.state().campaigns[&CAMPAIGN]
            .budget
            .open_reservations()
            .any(|r| r == &reservation)
    );
    let committed_chain = *kernel.chain();
    // A replacement sink alone cannot repair the already advanced scenario lane and an
    // uncommitted campaign revision. A fresh, verified recovery is required.
    kernel.replace_sink(None);
    let next = kernel_fixture::bar_step(&bars[360])?;
    let resumed = kernel.step(&next.batch, &next.payloads);
    let diagnostic = match &resumed {
        Ok(rows) => format!(
            "continued with {} rows; entry_revision={:?} management_revision={:?}",
            rows.len(),
            kernel.state().campaigns[&CAMPAIGN].pin.card_revision,
            kernel.state().campaigns[&CAMPAIGN].current_management_scenario_revision
        ),
        Err(error) => error.to_string(),
    };
    assert!(
        matches!(resumed, Err(KernelError::Ledger(_))),
        "an unrecovered instance must refuse another barrier after a hard writer failure: {diagnostic}"
    );
    assert_eq!(
        serde_json::to_value(kernel.state().build_summary())?,
        before
    );
    assert_eq!(
        *kernel.chain(),
        committed_chain,
        "uncommitted rows are never silently flushed on a new decision"
    );
    let pending_report = kernel.ledger_report();
    let mut foreign_state = kernel.state().clone();
    foreign_state.orders.clear();
    foreign_state.campaigns.clear();
    kernel.restore_state(
        foreign_state,
        crypto_runtime::chain::HashChain::genesis(&config.run_key),
        None,
    );
    assert_eq!(
        serde_json::to_value(kernel.state().build_summary())?,
        before,
        "thin restore cannot erase the failed campaign or its original reservations"
    );
    assert_eq!(
        *kernel.chain(),
        committed_chain,
        "thin restore cannot reset committed evidence"
    );
    assert_eq!(
        kernel.ledger_report(),
        pending_report,
        "thin restore retains the uncommitted queue report"
    );
    assert!(
        matches!(kernel.step(&next.batch, &next.payloads), Err(KernelError::Ledger(ref detail)) if detail.contains("verified recovery required")),
        "thin state restore cannot repair advanced lanes after hard failure"
    );
    Ok(())
}

fn create_revision_kernel(fixture: &RevisionFixture) -> Fallible<Kernel<'_>> {
    let mut kernel = Kernel::create(
        &fixture.config,
        vec![source(
            &fixture.book,
            fixture.bars.last().ok_or("bars")?.close_time()?,
        )],
        None,
    )?;
    for bar in &fixture.bars[..120] {
        let step = kernel_fixture::bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    let mut state = kernel.state().clone();
    restore_order(&mut state, &fixture.config, &fixture.card)?;
    state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?.target =
        Some(fixture.target.ok_or("approved target")?);
    kernel.restore_state(state, *kernel.chain(), Some(Ts(SYNTH_START + 2 * HOUR)));
    for bar in &fixture.bars[120..359] {
        let step = kernel_fixture::bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    Ok(kernel)
}

struct FailedCheckpointSink;

impl LedgerSink for FailedCheckpointSink {
    fn append(&mut self, _: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        Ok(())
    }
    fn append_checkpoint(
        &mut self,
        _: crypto_store::ledger::CheckpointFile,
        _: Ts,
    ) -> Result<(), LedgerSinkError> {
        Err(LedgerSinkError::Failed(
            "injected checkpoint pointer write failure".into(),
        ))
    }
}

#[test]
fn checkpoint_pointer_failure_blocks_the_same_instance_without_advancing_state_or_chain()
-> Fallible<()> {
    let fixture = build_revision_fixture(true, false)?;
    let mut kernel = create_revision_kernel(&fixture)?;
    let at = fixture.bars[359].open_time;
    let before = serde_json::to_value(kernel.state().build_summary())?;
    let chain = *kernel.chain();
    let temp = tempfile::Builder::new()
        .prefix("crypto_i43_ledger_")
        .tempdir()?;
    let body =
        crypto_runtime::recovery::build_checkpoint_body(&kernel, fixture.config.run_key, 359, at)?;
    let pointer =
        crypto_runtime::recovery::write_checkpoint_file(temp.path(), "checkpoint", &body)?;
    kernel.replace_sink(Some(Box::new(FailedCheckpointSink)));
    assert!(
        matches!(kernel.record_checkpoint(pointer, at), Err(KernelError::Ledger(ref detail)) if detail.contains("injected checkpoint"))
    );
    kernel.replace_sink(None);
    let next = kernel_fixture::bar_step(&fixture.bars[359])?;
    assert!(
        matches!(kernel.step(&next.batch, &next.payloads), Err(KernelError::Ledger(ref detail)) if detail.contains("verified recovery required"))
    );
    assert_eq!(
        serde_json::to_value(kernel.state().build_summary())?,
        before
    );
    assert_eq!(*kernel.chain(), chain);
    Ok(())
}

struct LaggingRevisionSink {
    waiting: Rc<Cell<bool>>,
    committed: Rc<RefCell<Vec<TransitionRecord>>>,
}

impl LedgerSink for LaggingRevisionSink {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if self.waiting.get() && batch.iter().any(is_management_revision) {
            return Err(LedgerSinkError::Lagging(
                "injected revision commit delay".into(),
            ));
        }
        self.committed.borrow_mut().extend_from_slice(batch);
        Ok(())
    }
}

fn is_management_revision(row: &TransitionRecord) -> bool {
    row.kind == K::ScenarioRevised && row.payload["cause"].get("CHANGE_REQUEST").is_some()
}

#[test]
fn temporary_revision_write_lag_preserves_protection_and_flushes_one_revision_and_cancel()
-> Fallible<()> {
    let fixture = build_revision_fixture(true, false)?;
    let mut kernel = create_revision_kernel(&fixture)?;
    let mut state = kernel.state().clone();
    let (hash, reservation, inventory, filled_risk) =
        restore_conviction_before_revision(&mut state, &fixture.config, false)?;
    kernel.restore_state(state, *kernel.chain(), Some(fixture.bars[359].open_time));
    let waiting = Rc::new(Cell::new(true));
    let committed = Rc::new(RefCell::new(Vec::new()));
    kernel.replace_sink(Some(Box::new(LaggingRevisionSink {
        waiting: waiting.clone(),
        committed: committed.clone(),
    })));
    let first = kernel_fixture::bar_step(&fixture.bars[359])?;
    kernel.step(&first.batch, &first.payloads)?;
    assert!(kernel.ledger_report().queued > 0);
    assert_eq!(
        kernel.ledger_report().queued_p0,
        0,
        "mandatory protection/management commits before delayed P2"
    );
    let campaign = &kernel.state().campaigns[&CAMPAIGN];
    let revision = campaign.current_management_scenario_revision;
    assert!(revision > campaign.pin.card_revision);
    assert_eq!(campaign.inventory(), inventory);
    assert!(
        campaign
            .budget
            .open_reservations()
            .any(|r| r == &reservation)
    );
    assert!(kernel.state().orders[&hash].pending_cancel);
    assert!(kernel.state().debt.debt(CAMPAIGN)?.is_none());
    assert_eq!(
        committed
            .borrow()
            .iter()
            .filter(|r| is_management_revision(r))
            .count(),
        0
    );
    waiting.set(false);
    let next = kernel_fixture::bar_step(&fixture.bars[360])?;
    kernel.step(&next.batch, &next.payloads)?;
    assert_eq!(kernel.ledger_report().queued, 0);
    let campaign = &kernel.state().campaigns[&CAMPAIGN];
    assert_eq!(campaign.current_management_scenario_revision, revision);
    assert_eq!(campaign.inventory(), inventory);
    assert_eq!(campaign.budget.r_filled(), filled_risk);
    assert!(
        campaign
            .budget
            .open_reservations()
            .all(|r| r.reservation_id != reservation.reservation_id)
    );
    assert!(!kernel.state().orders.contains_key(&hash));
    assert!(kernel.state().debt.debt(CAMPAIGN)?.is_none());
    assert_eq!(
        committed
            .borrow()
            .iter()
            .filter(|r| is_management_revision(r))
            .count(),
        1
    );
    assert_eq!(
        committed
            .borrow()
            .iter()
            .filter(
                |r| r.kind == K::ShadowOrderCanceled && r.payload["intent_hash"] == hash.to_hex()
            )
            .count(),
        1
    );
    Ok(())
}
