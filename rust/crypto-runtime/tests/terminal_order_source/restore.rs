use super::*;
use crypto_shadow::order_source::WorkingOrderSource;

fn updated_native(source: &TerminalOrderSource) -> Fallible<WorkingOrderSource> {
    let config = synthetic_config()?;
    let native = source.body().native.restore_order();
    let (_, late) =
        fixture::partial_native_order(&native, &clear_authority(Ts(SYNTH_START))?, &config)?;
    Ok(native
        .record_late_fill(late)?
        .capture_source(Ts(SYNTH_START + 6 * MINUTE))?)
}

#[test]
fn committed_terminal_source_restores_receipts_into_the_regular_consumer_once() -> Fallible<()> {
    for case in [
        "partial",
        "partial-pinned",
        "partial-kill",
        "partial-frozen",
        "partial-failure",
    ] {
        verify_restoration(case)?;
    }
    Ok(())
}

struct FailReconciledFill(WriterSink);
impl LedgerSink for FailReconciledFill {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if batch.iter().any(|row| {
            row.kind == K::FillObserved
                && row.payload["reduce"] == false
                && row.payload["qty_e8"] == 5_000_000
        }) {
            Err(LedgerSinkError::Failed(
                "terminal restored fill writer failure".into(),
            ))
        } else {
            self.0.append(batch)
        }
    }
}

fn verify_restoration(case: &str) -> Fallible<()> {
    let archived = archive_state(case, false)?;
    let mut config = synthetic_config()?;
    if case == "partial-frozen" {
        for i in [7, 8] {
            config
                .faults
                .reducer_panics
                .insert((Symbol::BTC, Ts(SYNTH_START + i * MINUTE)));
        }
    }
    let source = &archived.source;
    let updated = updated_native(source)?;
    let known_at = Ts(SYNTH_START + 6 * MINUTE);
    let mut state = archived.state.clone();
    if case == "partial-kill" {
        let mut authority = state.authority.clone().into_fields();
        authority.mode = crypto_domain::authority::KillMode::Entries;
        authority.kill_epoch += 1;
        authority.reason = "restored fixture kill".into();
        authority.tripped_at = known_at;
        authority.available_at = known_at;
        state.authority = crypto_domain::authority::AuthorityState::try_from(authority)?;
    }
    let before = state.campaigns[&CAMPAIGN].ledger.fees_paid();
    let cost_before = state.campaigns[&CAMPAIGN].budget.cost_spent();
    let release = *state.campaigns[&CAMPAIGN]
        .budget
        .released_reservation(ReservationId(2))
        .ok_or("release")?;
    let pin = state.campaigns[&CAMPAIGN].pin.clone();
    assert!(state.restore_terminal_native_order(source, &updated, config.run_key, known_at)?);
    assert_eq!(state.campaigns[&CAMPAIGN].ledger.fees_paid(), before);
    assert_eq!(
        state.orders[&updated.fields().intent.intent_hash].consumed_fills,
        1
    );
    let bars = (0..8)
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
    let uncommitted = kernel.state().build_summary();
    let path = archived.dir.path().join("ledger.sqlite3");
    let writer = WriterSink {
        writer: open_ledger_writer(&path, config.run_key)?,
        watermark: Watermark::W0,
    };
    let sink: Box<dyn LedgerSink> = if case == "partial-failure" {
        Box::new(FailReconciledFill(writer))
    } else {
        Box::new(writer)
    };
    kernel.replace_sink(Some(sink));
    let step = bar_step(&bars[6])?;
    let result = kernel.step(&step.batch, &step.payloads);
    if case == "partial-failure" {
        let error = match result {
            Err(error) => error,
            Ok(_) => return Err("restored fill writer failure accepted".into()),
        };
        assert!(
            error
                .to_string()
                .contains("terminal restored fill writer failure")
        );
        assert_eq!(kernel.state().build_summary(), uncommitted);
        assert_eq!(
            kernel.state().orders[&updated.fields().intent.intent_hash].consumed_fills,
            1
        );
        let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
        assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
        for row in reader.rows_after(archived.seq) {
            let row = row?;
            if row.kind == K::FillObserved {
                assert_ne!(row.payload_value()?["qty_e8"], 5_000_000);
            }
        }
        assert_eq!(
            TerminalOrderSource::read_at(
                &reader,
                archived.seq,
                config.run_key,
                updated.fields().intent.intent_hash
            )?
            .source_id(),
            source.source_id()
        );
        kernel.replace_sink(None);
        assert!(kernel.step(&step.batch, &step.payloads).is_err());
        assert_eq!(kernel.state().build_summary(), uncommitted);
        return Ok(());
    }
    let rows = result?;
    let fills: Vec<_> = rows
        .iter()
        .filter(|row| row.kind == K::FillObserved && row.payload["reduce"] == false)
        .collect();
    assert_eq!(fills.len(), 1);
    assert_eq!(fills[0].payload["qty_e8"], 5_000_000);
    let c = &kernel.state().campaigns[&CAMPAIGN];
    assert_eq!(
        c.ledger
            .layer(crypto_domain::ids::LayerId(2))
            .ok_or("layer")?
            .filled_qty,
        Qty(8_000_000)
    );
    assert_eq!(
        c.budget
            .read_released_source(ReservationId(2))
            .ok_or("settlement")?
            .filled_qty,
        Qty(8_000_000)
    );
    assert_eq!(
        *c.budget
            .released_reservation(ReservationId(2))
            .ok_or("release")?,
        release
    );
    assert_eq!(c.pin, pin);
    let fees = rows
        .iter()
        .filter(|row| row.kind == K::FillObserved)
        .try_fold(Money(0), |sum, row| -> Fallible<Money> {
            Ok(sum.checked_add(Money(
                row.payload["fee_e16"].as_str().ok_or("fee")?.parse()?,
            ))?)
        })?;
    assert_eq!(c.ledger.fees_paid().checked_sub(before)?, fees);
    assert_eq!(c.budget.cost_spent().checked_sub(cost_before)?, fees);
    assert_eq!(
        c.protection.ok_or("protection")?.status,
        crypto_domain::shadow::ProtectionStatus::Protected
    );
    if case == "partial-kill" {
        assert!(!kernel.state().authority.mode.allows_new_risk());
    }
    if case == "partial-frozen" {
        assert!(rows.iter().any(|row| row.kind == K::EventQuarantined));
    }
    c.ledger.validate_against_budget(&c.budget)?;
    assert!(
        !kernel
            .state()
            .orders
            .contains_key(&updated.fields().intent.intent_hash)
    );
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let tail = reader.verify()?;
    assert_eq!(tail.chain.head, kernel.chain().head());
    let boundary = verify_accounting_boundary(&kernel, &path)?;
    assert_eq!(boundary.native_consumptions.len(), 1);
    let cursor = &boundary.native_consumptions[0];
    assert_eq!((cursor.from, cursor.through), (1, 2));
    assert_eq!(cursor.terminal_source_id, Some(source.source_id()));
    assert_eq!(cursor.intent_hash, updated.fields().intent.intent_hash);
    assert_eq!(
        TerminalOrderSource::read_at(
            &reader,
            archived.seq,
            config.run_key,
            updated.fields().intent.intent_hash
        )?
        .source_id(),
        source.source_id()
    );
    let seq = reader
        .rows_after(archived.seq)
        .collect::<Result<Vec<_>, _>>()?
        .into_iter()
        .find(|row| row.kind == K::ShadowOrderSourceArchived)
        .ok_or("updated archive")?
        .seq;
    let latest = TerminalOrderSource::read_at(
        &reader,
        seq,
        config.run_key,
        updated.fields().intent.intent_hash,
    )?;
    let mut recovered = kernel.state().clone();
    let snapshot = recovered.build_summary();
    assert!(!recovered.restore_terminal_native_order(
        &latest,
        &latest.body().native,
        config.run_key,
        step.batch.decision_at
    )?);
    assert_eq!(recovered.build_summary(), snapshot);
    assert!(
        recovered
            .restore_terminal_native_order(source, &updated, config.run_key, step.batch.decision_at)
            .is_err()
    );
    assert!(recovered.has_terminal_source_pending(Symbol::BTC));
    let mut refused = recovered.build_summary();
    refused.terminal_pending = snapshot.terminal_pending.clone();
    assert_eq!(refused, snapshot);
    let second = bar_step(&bars[7])?;
    let rows = kernel.step(&second.batch, &second.payloads)?;
    assert!(
        rows.iter()
            .all(|row| row.kind != K::FillObserved || row.payload["reduce"] != false)
    );
    assert_eq!(
        kernel.state().campaigns[&CAMPAIGN]
            .ledger
            .layer(crypto_domain::ids::LayerId(2))
            .ok_or("layer")?
            .filled_qty,
        Qty(8_000_000)
    );
    Ok(())
}

#[test]
fn restoration_refuses_changed_producer_owner_future_or_unavailable_campaign() -> Fallible<()> {
    let archived = archive_state("partial", false)?;
    let updated = updated_native(&archived.source)?;
    let config = synthetic_config()?;
    let known_at = Ts(SYNTH_START + 6 * MINUTE);
    for case in [
        "producer",
        "prefix",
        "owner",
        "card",
        "view",
        "stop-retreat",
        "run",
        "future",
        "future-source",
        "unconfirmed",
        "closed",
        "orphan",
        "conflict",
    ] {
        let mut state = archived.state.clone();
        let mut native = updated.clone();
        let mut run = config.run_key;
        let mut at = known_at;
        match case {
            "producer" => {
                let mut fields = native.fields().clone();
                fields.kill_epoch += 1;
                native = WorkingOrderSource::try_from(fields)?;
            }
            "prefix" => {
                let mut fields = native.fields().clone();
                fields.fills[0] = crypto_domain::shadow::ShadowFill::try_from(
                    crypto_domain::shadow::ShadowFillFields {
                        px: px(99.0),
                        ..fields.fills[0].into_fields()
                    },
                )?;
                native = WorkingOrderSource::try_from(fields)?;
            }
            "owner" => {
                state
                    .campaigns
                    .get_mut(&CAMPAIGN)
                    .ok_or("campaign")?
                    .pin
                    .policy_version = "foreign".into()
            }
            "run" => run = crypto_domain::fingerprint::RunKey(Digest32([8; 32])),
            "card" => {
                state
                    .campaigns
                    .get_mut(&CAMPAIGN)
                    .ok_or("campaign")?
                    .card_id = crypto_domain::ids::CardId(99)
            }
            "view" => {
                state
                    .campaigns
                    .get_mut(&CAMPAIGN)
                    .ok_or("campaign")?
                    .entry_view
                    .level_id = crypto_domain::ids::LevelId(99)
            }
            "stop-retreat" => {
                let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
                let mut protection = c.protection.ok_or("protection")?.into_fields();
                protection.realtime_stop.px = px(96.0);
                c.protection = Some(crypto_domain::shadow::ProtectionState::try_from(
                    protection,
                )?);
            }
            "future" => at = Ts(known_at.0 - MINUTE),
            "future-source" => {
                let mut fields = native.fields().clone();
                fields.captured_at = Ts(known_at.0 + MINUTE);
                native = WorkingOrderSource::try_from(fields)?;
            }
            "unconfirmed" => at = Ts(known_at.0 + MINUTE),
            "closed" => {
                let original = fixture::original_state(&config, "partial")?.0;
                let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
                // D may already have flattened the terminal inventory. Recreate the invalid
                // non-flat closed annotation this negative case is intended to reject.
                c.ledger = original.campaigns[&CAMPAIGN].ledger.clone();
                c.closed = Some(crypto_domain::campaign::ExitReason::Emergency);
            }
            "orphan" => {
                state.campaigns.remove(&CAMPAIGN);
            }
            _ => {
                assert!(state.restore_terminal_native_order(&archived.source, &native, run, at)?);
            }
        }
        let before = state.build_summary();
        assert!(
            state
                .restore_terminal_native_order(&archived.source, &native, run, at)
                .is_err(),
            "{case}"
        );
        let mut after = state.build_summary();
        assert!(state.has_terminal_source_pending(Symbol::BTC));
        // D records a symbol freeze on a refused restore; accounting/strategy remain unchanged.
        after.terminal_pending = before.terminal_pending.clone();
        assert_eq!(after, before, "{case}");
    }
    Ok(())
}
