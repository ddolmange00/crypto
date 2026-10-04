//! Verified closing source -> existing consumer -> mandatory reduction, without strategy reopen.
use super::*;
use crypto_runtime::replay::kernel_stage::account::read_account;

struct FailClosedFill(WriterSink);
impl LedgerSink for FailClosedFill {
    fn append(&mut self, rows: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if rows.iter().any(|row| {
            row.kind == K::FillObserved && row.payload["cause"] == "CLOSED_NATIVE_RECONCILIATION"
        }) {
            Err(LedgerSinkError::Failed(
                "closed native writer failure".into(),
            ))
        } else {
            self.0.append(rows)
        }
    }
}

#[test]
fn closed_native_inventory_is_accounted_protected_and_reduced_without_reopening() -> Fallible<()> {
    for case in ["partial", "filled", "kill", "frozen", "failure", "funding"] {
        verify_closed_receipts(case)?;
    }
    Ok(())
}

fn verify_closed_receipts(case: &str) -> Fallible<()> {
    let archived = archive_state("closed", false)?;
    let source = &archived.source;
    let mut config = synthetic_config()?;
    if case == "frozen" {
        for i in 7..=10 {
            config
                .faults
                .reducer_panics
                .insert((Symbol::BTC, Ts(SYNTH_START + i * MINUTE)));
        }
    }
    let original = source.body().native.restore_order();
    let (first, later) =
        fixture::partial_native_order(&original, &archived.state.authority, &config)?;
    let partial = *first.fills().first().ok_or("native partial")?;
    let (fill, qty) = if case == "filled" {
        let outcome = evaluate_order_bar(
            &original,
            &BarFacts {
                bar: TradeBar {
                    open_time: original.intent().body.created_at,
                    open: px(98.0),
                    high: px(98.5),
                    low: px(97.5),
                    close: px(98.0),
                },
                trades: None,
                fill_arms: &BTreeSet::from([FillArm::TradeThrough]),
                mark: None,
                stop_line: px(97.0),
            },
            &config.policies.fees,
        )?;
        (outcome.booked.ok_or("native full fill")?, Qty(10_000_000))
    } else {
        (partial, Qty(3_000_000))
    };
    let known_at = Ts(SYNTH_START + 6 * MINUTE);
    let updated = original.record_late_fill(fill)?.capture_source(known_at)?;
    let mut state = archived.state.clone();
    if case == "kill" {
        let mut fields = state.authority.clone().into_fields();
        fields.mode = crypto_domain::authority::KillMode::Entries;
        fields.kill_epoch += 1;
        fields.available_at = known_at;
        fields.tripped_at = known_at;
        fields.reason = "closed inventory fixture kill".into();
        state.authority = crypto_domain::authority::AuthorityState::try_from(fields)?;
    }
    if case == "funding" {
        state.funding_settled.insert(Symbol::BTC, known_at);
    }
    let reason = state.campaigns[&CAMPAIGN].closed;
    let pin = state.campaigns[&CAMPAIGN].pin.clone();
    let stages = state.campaigns[&CAMPAIGN].stages_filled.clone();
    let unmanaged = state.campaigns[&CAMPAIGN].fill_unmanaged;
    let release = *state.campaigns[&CAMPAIGN]
        .budget
        .released_reservation(ReservationId(2))
        .ok_or("release")?;
    let old_line = state.campaigns[&CAMPAIGN]
        .protection
        .ok_or("protection")?
        .realtime_stop;
    let old_fees = state.fees_closed;
    assert!(state.restore_terminal_native_order(source, &updated, config.run_key, known_at)?);
    assert_eq!(state.fees_closed, old_fees);
    let uncommitted = state.build_summary();
    let bars = (0..10)
        .map(|i| minute_bar(SYNTH_START + i * MINUTE, 100.0, 100.5, 99.5, 100.0))
        .collect::<Fallible<Vec<_>>>()?;
    let book = synthetic_book(&bars)?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close: bars.last().ok_or("bars")?.close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    for bar in &bars[..6] {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    kernel.restore_state(state, archived.chain, Some(known_at));
    let path = archived.dir.path().join("ledger.sqlite3");
    let writer = WriterSink {
        writer: open_ledger_writer(&path, config.run_key)?,
        watermark: Watermark::W0,
    };
    let sink: Box<dyn LedgerSink> = if case == "failure" {
        Box::new(FailClosedFill(writer))
    } else {
        Box::new(writer)
    };
    kernel.replace_sink(Some(sink));
    let step = bar_step(&bars[6])?;
    let result = kernel.step(&step.batch, &step.payloads);
    if case == "funding" {
        let rows = result?;
        assert!(
            kernel.state().funding_holds[&CAMPAIGN]
                .reason
                .contains("original sources required for settled funding")
        );
        assert_eq!(
            rows.iter()
                .filter(|r| r.kind == K::FundingReconciliationHeld)
                .count(),
            1
        );
        assert_eq!(
            kernel.state().orders[&original.intent_hash()].consumed_fills,
            1
        );
        let c = &kernel.state().campaigns[&CAMPAIGN];
        assert_eq!(c.inventory(), qty);
        assert_eq!(c.closed, reason);
        assert_eq!(
            c.budget.released_reservation(ReservationId(2)),
            Some(&release)
        );
        assert_eq!(kernel.state().fees_closed, old_fees.checked_add(fill.fee)?);
        assert_eq!(kernel.state().exits.len(), 1);
        assert!(kernel.state().exits[0].intent.body.reduce_only);
        let next = bars_step(Ts(SYNTH_START + 8 * MINUTE), &[])?;
        assert!(
            kernel
                .step(&next.batch, &next.payloads)?
                .iter()
                .all(|r| r.kind != K::FundingReconciliationHeld)
        );
        let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
        assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
        assert_eq!(
            TerminalOrderSource::read_at(
                &reader,
                archived.seq,
                config.run_key,
                original.intent_hash()
            )?
            .source_id(),
            source.source_id()
        );
        return Ok(());
    }
    if case == "failure" {
        let error = match result {
            Err(error) => error,
            Ok(_) => return Err("uncommitted reconciliation was accepted".into()),
        };
        let expected = "closed native writer failure";
        assert!(error.to_string().contains(expected), "{error}");
        assert_eq!(kernel.state().build_summary(), uncommitted);
        assert_eq!(
            kernel.state().orders[&original.intent_hash()].consumed_fills,
            0
        );
        let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
        assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
        assert_eq!(
            TerminalOrderSource::read_at(
                &reader,
                archived.seq,
                config.run_key,
                original.intent_hash()
            )?
            .source_id(),
            source.source_id()
        );
        if case == "failure" {
            kernel.replace_sink(None);
            assert!(kernel.step(&step.batch, &step.payloads).is_err());
            assert_eq!(kernel.state().build_summary(), uncommitted);
        }
        return Ok(());
    }
    let rows = result?;
    assert!(rows.iter().all(|row| !matches!(
        row.kind,
        K::CampaignOpened | K::CampaignClosed | K::CapitalReserved | K::ShadowOrderCreated
    )));
    let entries: Vec<_> = rows
        .iter()
        .filter(|row| row.kind == K::FillObserved && row.payload["reduce"] == false)
        .collect();
    assert_eq!(entries.len(), 1);
    assert_eq!(entries[0].payload["qty_e8"], qty.0);
    assert_eq!(kernel.state().fees_closed, old_fees.checked_add(fill.fee)?);
    let c = &kernel.state().campaigns[&CAMPAIGN];
    assert_eq!(c.closed, reason);
    assert_eq!(c.pin, pin);
    assert_eq!(c.stages_filled, stages);
    assert_eq!(c.fill_unmanaged, unmanaged);
    assert_eq!(c.inventory(), qty);
    assert_eq!(
        c.protection.ok_or("protected")?.status,
        crypto_domain::shadow::ProtectionStatus::Protected
    );
    assert_eq!(c.protection.ok_or("line")?.realtime_stop.px, old_line.px);
    assert!(c.protection.ok_or("line")?.realtime_stop.version > old_line.version);
    assert_eq!(
        *c.budget
            .released_reservation(ReservationId(2))
            .ok_or("release")?,
        release
    );
    c.ledger.validate_against_budget(&c.budget)?;
    assert!(!kernel.state().orders.contains_key(&original.intent_hash()));
    let exit = kernel.state().exits.first().ok_or("mandatory exit")?;
    assert!(exit.intent.body.reduce_only);
    assert_eq!(exit.qty, qty);
    assert_eq!(exit.intent.body.created_at, step.batch.decision_at);
    let account = read_account(
        kernel.state(),
        config.policies.risk.shadow_equity_init,
        Some(px(100.0)),
    )?;
    assert_eq!(account.open_qty, qty);
    assert_eq!(account.open_campaigns, 0);
    assert_eq!(account.fees, c.ledger.fees_paid());
    assert_eq!(account.realized, c.ledger.realized()?);
    assert_eq!(account.unrealized, Some(c.ledger.unrealized(px(100.0))?));
    if case == "kill" {
        assert!(!kernel.state().authority.mode.allows_new_risk());
    }
    if case == "frozen" {
        assert!(rows.iter().any(|row| row.kind == K::EventQuarantined));
    }
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    let mut new_seq = None;
    for row in reader.rows_after(archived.seq) {
        let row = row?;
        if row.kind == K::ShadowOrderSourceArchived {
            assert!(
                new_seq.replace(row.seq).is_none(),
                "duplicate closing source"
            );
        }
    }
    let new_seq = new_seq.ok_or("new committed source")?;
    let latest =
        TerminalOrderSource::read_at(&reader, new_seq, config.run_key, original.intent_hash())?;
    assert_eq!(latest.body().reservation.first_release, release);
    assert_eq!(latest.body().campaign.closed, reason);
    assert_eq!(latest.body().stage.consumed_fills, 1);
    drop(reader);
    let step = bar_step(&bars[7])?;
    let rows = kernel.step(&step.batch, &step.payloads)?;
    assert!(
        rows.iter()
            .all(|row| !matches!(row.kind, K::CampaignOpened | K::CampaignClosed))
    );
    assert_eq!(kernel.state().campaigns[&CAMPAIGN].inventory(), Qty(0));
    assert_closed_totals(&kernel, &config)?;
    if case == "partial" {
        let at = Ts(SYNTH_START + 8 * MINUTE);
        let next_native = updated
            .restore_order()
            .record_late_fill(later)?
            .capture_source(at)?;
        let mut next_state = kernel.state().clone();
        assert!(next_state.restore_terminal_native_order(
            &latest,
            &next_native,
            config.run_key,
            at
        )?);
        kernel.restore_state(next_state, *kernel.chain(), Some(at));
        let step = bar_step(&bars[8])?;
        let rows = kernel.step(&step.batch, &step.payloads)?;
        assert_eq!(kernel.state().campaigns[&CAMPAIGN].inventory(), later.qty);
        assert!(rows.iter().all(|row| !matches!(
            row.kind,
            K::CampaignOpened | K::CampaignClosed | K::CapitalReserved | K::ShadowOrderCreated
        )));
        let step = bar_step(&bars[9])?;
        kernel.step(&step.batch, &step.payloads)?;
        assert_eq!(kernel.state().campaigns[&CAMPAIGN].inventory(), Qty(0));
        assert_closed_totals(&kernel, &config)?;
    }
    let mut state = kernel.state().clone();
    let barrier = state.last_decision_at.ok_or("barrier")?;
    if case != "partial" {
        assert!(!state.restore_terminal_native_order(
            &latest,
            &updated,
            config.run_key,
            barrier
        )?);
    }
    assert!(
        state
            .restore_terminal_native_order(source, &updated, config.run_key, barrier)
            .is_err()
    );
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    assert_eq!(
        TerminalOrderSource::read_at(
            &reader,
            archived.seq,
            config.run_key,
            original.intent_hash()
        )?
        .source_id(),
        source.source_id()
    );
    Ok(())
}

fn assert_closed_totals(
    kernel: &Kernel<'_>,
    config: &crypto_runtime::kernel::KernelConfig,
) -> Fallible<()> {
    let c = &kernel.state().campaigns[&CAMPAIGN];
    assert!(!c.is_open());
    assert_eq!(kernel.state().realized_closed, c.ledger.realized()?);
    assert_eq!(kernel.state().fees_closed, c.ledger.fees_paid());
    assert_eq!(kernel.state().funding_closed, c.ledger.funding_paid()?);
    let account = read_account(
        kernel.state(),
        config.policies.risk.shadow_equity_init,
        Some(px(100.0)),
    )?;
    assert_eq!(account.open_qty, Qty(0));
    assert_eq!(
        account.wallet,
        config
            .policies
            .risk
            .shadow_equity_init
            .checked_add(c.ledger.realized()?)?
            .checked_sub(c.ledger.fees_paid())?
            .checked_sub(c.ledger.funding_paid()?)?
    );
    Ok(())
}

#[test]
fn closed_inventory_receives_normal_funding_and_correction_deltas_exactly_once() -> Fallible<()> {
    for correction in [false, true] {
        verify_closed_funding(correction)?;
    }
    Ok(())
}

fn verify_closed_funding(correction: bool) -> Fallible<()> {
    let archived = archive_state("closed", false)?;
    let config = synthetic_config()?;
    let native = archived.source.body().native.restore_order();
    let (partial, _) = fixture::partial_native_order(&native, &archived.state.authority, &config)?;
    let fill = *partial.fills().first().ok_or("partial")?;
    let known = Ts(SYNTH_START + 6 * MINUTE);
    let updated = native.record_late_fill(fill)?.capture_source(known)?;
    let mut state = archived.state.clone();
    if !correction {
        state.restore_terminal_native_order(&archived.source, &updated, config.run_key, known)?;
    }
    let bars = (0..7)
        .map(|i| minute_bar(SYNTH_START + i * MINUTE, 100.0, 100.5, 99.5, 100.0))
        .collect::<Fallible<Vec<_>>>()?;
    let book = synthetic_book(&bars)?;
    let context = crypto_runtime::replay::context::ContextSeries {
        funding: vec![crypto_runtime::replay::context::FundingPoint {
            funding_time: Ts(SYNTH_START + if correction { 7 } else { 8 } * MINUTE),
            admitted_at: Ts(SYNTH_START + if correction { 7 } else { 9 } * MINUTE),
            rate: crypto_domain::num::Rate(10_000),
            interval: crypto_domain::num::Dur::HOUR,
        }],
        ..Default::default()
    };
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close: Ts(SYNTH_START + 10 * MINUTE),
            context: &context,
        }],
        None,
    )?;
    for bar in &bars[..6] {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    kernel.restore_state(state, archived.chain, Some(known));
    let path = archived.dir.path().join("ledger.sqlite3");
    kernel.replace_sink(Some(Box::new(WriterSink {
        writer: open_ledger_writer(&path, config.run_key)?,
        watermark: Watermark::W0,
    })));
    let step = bar_step(&bars[6])?;
    kernel.step(&step.batch, &step.payloads)?;
    let c = &kernel.state().campaigns[&CAMPAIGN];
    assert!(c.closed.is_some());
    assert_eq!(c.inventory(), if correction { Qty(0) } else { fill.qty });
    let before = (
        kernel.state().funding_closed,
        kernel.state().fees_closed,
        kernel.state().realized_closed,
        c.budget.cost_spent(),
    );
    if correction {
        assert!(c.ledger.funding_entries().is_empty());
        let mut state = kernel.state().clone();
        state.restore_terminal_native_order(
            &archived.source,
            &updated,
            config.run_key,
            Ts(SYNTH_START + 7 * MINUTE),
        )?;
        kernel.restore_state(state, *kernel.chain(), Some(Ts(SYNTH_START + 7 * MINUTE)));
    }
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let originals = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    drop(reader);
    let first = bars_step(Ts(SYNTH_START + 9 * MINUTE), &[])?;
    let rows = kernel.step(&first.batch, &first.payloads)?;
    assert_eq!(
        rows.iter()
            .filter(|r| r.kind
                == if correction {
                    K::FundingCorrected
                } else {
                    K::FundingSettled
                })
            .count(),
        1
    );
    let c = &kernel.state().campaigns[&CAMPAIGN];
    let funding = c.ledger.funding_paid()?;
    assert_eq!(funding, Money(3_000_000_000_000));
    assert_eq!(c.ledger.funding_entries().len(), usize::from(!correction));
    let fee_delta = if correction { fill.fee } else { Money(0) };
    assert_eq!(
        kernel.state().funding_closed,
        before.0.checked_add(funding)?
    );
    assert_eq!(kernel.state().fees_closed, before.1.checked_add(fee_delta)?);
    assert_eq!(kernel.state().realized_closed, before.2);
    assert_eq!(
        c.budget.cost_spent(),
        before.3.checked_add(funding)?.checked_add(fee_delta)?
    );
    assert_eq!(c.closed, archived.state.campaigns[&CAMPAIGN].closed);
    let next = bars_step(Ts(SYNTH_START + 10 * MINUTE), &[])?;
    assert!(
        kernel
            .step(&next.batch, &next.payloads)?
            .iter()
            .all(|r| !matches!(r.kind, K::FundingSettled | K::FundingCorrected))
    );
    assert_eq!(
        kernel.state().funding_closed,
        before.0.checked_add(funding)?
    );
    assert_eq!(
        kernel.state().campaigns[&CAMPAIGN].ledger.funding_paid()?,
        funding
    );
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    assert_eq!(
        serde_json::to_value(TerminalOrderSource::read_at(
            &reader,
            archived.seq,
            config.run_key,
            native.intent_hash()
        )?)?,
        serde_json::to_value(&archived.source)?
    );
    for row in originals {
        assert_eq!(
            reader.read_row(row.seq)?.ok_or("original row")?.payload,
            row.payload
        );
    }
    Ok(())
}

#[test]
fn closed_campaign_refuses_tampered_foreign_future_and_over_target_native_suffixes() -> Fallible<()>
{
    use crypto_shadow::order_source::WorkingOrderSource;
    let archived = archive_state("closed", false)?;
    let config = synthetic_config()?;
    let original = archived.source.body().native.restore_order();
    let (partial, _) =
        fixture::partial_native_order(&original, &archived.state.authority, &config)?;
    let fill = *partial.fills().first().ok_or("partial")?;
    let at = Ts(SYNTH_START + 6 * MINUTE);
    let valid = original.record_late_fill(fill)?.capture_source(at)?;
    let path = archived.dir.path().join("ledger.sqlite3");
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let chain = reader.verify()?.chain.head;
    for case in ["tampered", "foreign", "future", "over-target"] {
        let mut state = archived.state.clone();
        let before = state.build_summary();
        let mut fields = valid.fields().clone();
        match case {
            "tampered" => fields.kill_epoch += 1,
            "foreign" => {
                let mut body = fields.intent.body.clone();
                body.campaign_id = crypto_domain::ids::CampaignId(99);
                fields.intent = crypto_domain::shadow::OrderIntent::seal(body)?;
                fields.fills[0] = crypto_domain::shadow::ShadowFill::try_from(
                    crypto_domain::shadow::ShadowFillFields {
                        intent_hash: fields.intent.intent_hash,
                        ..fields.fills[0].into_fields()
                    },
                )?;
            }
            "future" => fields.captured_at = Ts(at.0 + MINUTE),
            _ => {
                fields.booked = Qty(fields.target.0 + 1);
                fields.fills[0] = crypto_domain::shadow::ShadowFill::try_from(
                    crypto_domain::shadow::ShadowFillFields {
                        qty: fields.booked,
                        ..fields.fills[0].into_fields()
                    },
                )?;
            }
        }
        let refused = (|| -> Fallible<()> {
            let source = WorkingOrderSource::try_from(fields)?;
            state.restore_terminal_native_order(&archived.source, &source, config.run_key, at)?;
            Ok(())
        })();
        assert!(refused.is_err(), "{case}");
        let mut after = state.build_summary();
        if case != "over-target" {
            assert!(state.has_terminal_source_pending(Symbol::BTC));
        }
        after.terminal_pending = before.terminal_pending.clone();
        assert_eq!(after, before, "{case}");
        assert!(
            state.orders.is_empty(),
            "{case}: no consumed cursor installed"
        );
        assert_eq!(archived.source.body().stage.consumed_fills, 0);
        assert_eq!(reader.verify()?.chain.head, chain, "{case}");
    }
    Ok(())
}
