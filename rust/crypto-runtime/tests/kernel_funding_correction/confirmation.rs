//! E: nonzero correction cost/cursor are speculative during lag and untouched on failure.
use super::*;
use crypto_runtime::kernel::ledger::{LedgerSink, LedgerSinkError};
use crypto_store::ledger::TransitionRecord;
use std::cell::Cell;
use std::rc::Rc;

struct CorrectionWriter {
    inner: WriterSink,
    blocked: Rc<Cell<bool>>,
    hard: bool,
}

impl LedgerSink for CorrectionWriter {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if self.blocked.get() && batch.iter().any(|r| r.kind == K::FundingCorrected) {
            return Err(if self.hard {
                LedgerSinkError::Failed("correction unavailable".into())
            } else {
                LedgerSinkError::Lagging("correction delayed".into())
            });
        }
        self.inner.append(batch)
    }
}

#[test]
fn correction_cost_and_native_cursor_share_the_writer_confirmation() -> Fallible<()> {
    for hard in [false, true] {
        let config = synthetic_config()?;
        let context = context();
        let bars = (0..8)
            .map(|i| minute_bar(SYNTH_START + i * MINUTE, 100.0, 100.5, 99.5, 100.0))
            .collect::<Fallible<Vec<_>>>()?;
        let book = synthetic_book(&bars)?;
        let dir = tempfile::Builder::new().prefix("i43e_cost_").tempdir()?;
        let path = dir.path().join("ledger.sqlite3");
        let blocked = Rc::new(Cell::new(false));
        let mut kernel = Kernel::create(
            &config,
            vec![SymbolSource {
                symbol: Symbol::BTC,
                book: &book,
                history_start: Ts(SYNTH_START),
                last_close: Ts(KNOWN + 2 * MINUTE),
                context: &context,
            }],
            Some(Box::new(CorrectionWriter {
                inner: WriterSink {
                    writer: open_ledger_writer(&path, config.run_key)?,
                    watermark: Watermark::W0,
                },
                blocked: blocked.clone(),
                hard,
            })),
        )?;
        kernel.restore_state(
            initial_state(&config, false)?,
            HashChain::genesis(&config.run_key),
            None,
        );
        for bar in &bars[..6] {
            let step = bar_step(bar)?;
            kernel.step(&step.batch, &step.payloads)?;
        }
        let prior = kernel.confirmation().accounting;
        let old_cost = kernel.state().campaigns[&CAMPAIGN].budget.cost_spent();
        let old_paid = kernel.state().campaigns[&CAMPAIGN].ledger.funding_paid()?;
        let mut state = kernel.state().clone();
        let hash = pending_native(&mut state, &config, SETTLEMENT - MINUTE)?;
        let fee = state.orders[&hash].order.fills()[0].fee;
        kernel.restore_state(state, *kernel.chain(), Some(Ts(KNOWN)));
        let before = kernel.state().build_summary();
        blocked.set(true);
        let step = bars_step(Ts(KNOWN + MINUTE), &[])?;
        let result = kernel.step(&step.batch, &step.payloads);
        assert_eq!(result.is_err(), hard);
        assert_eq!(kernel.confirmation().accounting, prior);
        let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
        assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
        assert!(
            reader
                .rows_after(0)
                .all(|row| row.is_ok_and(|r| r.kind != K::FundingCorrected))
        );
        if hard {
            assert_eq!(kernel.state().build_summary(), before);
            assert_eq!(kernel.state().orders[&hash].consumed_fills, 0);
            blocked.set(false);
            assert!(kernel.step(&step.batch, &step.payloads).is_err());
            continue;
        }
        let delta = Money(10_000_000_000_000);
        let cost = old_cost.checked_add(fee)?.checked_add(delta)?;
        assert!(
            !kernel.state().orders.contains_key(&hash),
            "completed order is in the queued archive"
        );
        assert_eq!(
            kernel.state().campaigns[&CAMPAIGN].budget.cost_spent(),
            cost
        );
        assert_eq!(
            kernel.state().campaigns[&CAMPAIGN].ledger.funding_paid()?,
            old_paid.checked_add(delta)?
        );
        blocked.set(false);
        let next = bars_step(Ts(KNOWN + 2 * MINUTE), &[])?;
        kernel.step(&next.batch, &next.payloads)?;
        assert_eq!(kernel.confirmation().queued_rows, 0);
        assert_eq!(
            kernel.state().campaigns[&CAMPAIGN].budget.cost_spent(),
            cost
        );
        kernel.state().campaigns[&CAMPAIGN]
            .ledger
            .validate_against_budget(&kernel.state().campaigns[&CAMPAIGN].budget)?;
        verify_accounting_boundary(&kernel, &path)?;
        let rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
        let fence = rows
            .iter()
            .find(|r| r.kind == K::AccountingBoundary && r.available_at == step.batch.decision_at)
            .ok_or("correction fence")?;
        let (boundary, _) = crypto_runtime::kernel::boundary::AccountingBoundary::read_at(
            &reader,
            fence.seq,
            config.run_key,
        )?;
        assert_eq!(boundary.native_consumptions[0].through, 1);
        assert_eq!(
            rows.iter()
                .filter(|r| r.kind == K::FundingCorrected)
                .count(),
            1
        );
    }
    Ok(())
}
