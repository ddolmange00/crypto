//! Closed source identities fold only with applied cuts; sample recurrence is not invented.
use super::*;

fn eth_sample(source_at: Ts, received_at: Ts, price: &str) -> IngestInput {
    let mut input = ws_sample(source_at, price);
    if let IngestInput::WsFrame { delivery, .. } = &mut input {
        delivery.text = delivery
            .text
            .replace("btcusdt", "ethusdt")
            .replace("BTCUSDT", "ETHUSDT");
        delivery.received_at = received_at;
    }
    input
}

fn closed_bytes(
    dto: &crypto_runtime::live::recorder::inputs::DecisionInputsSnapshot,
) -> Fallible<Vec<u8>> {
    Ok(serde_json::to_vec(&(&dto.bars, &dto.marks.minutes))?)
}

#[test]
fn durable_and_wal_source_folds_keep_raw_bar_identity_and_separate_new_mark_source() -> Fallible<()>
{
    let config = kernel_config()?;
    let root = tempfile::tempdir()?;
    let path = root.path().join("ledger.sqlite3");
    let (mut original, checkpoint_seq, _) = checkpoint_only(root.path(), &config)?;
    let mut reference = Kernel::create_owned(&config, sources()?, None)?;
    let mut reference_core = core();
    let mut reference_tape = AcceptCut::new()?;
    let b2_at = Ts(SYNTH_START + 2 * MINUTE + 3 * Dur::SECOND.0);
    let b3_at = Ts(SYNTH_START + 4 * MINUTE + 3 * Dur::SECOND.0);
    let b2_snapshot;
    let b3_snapshot;
    let b2_records;
    let b3_records;
    {
        let mut session = DecisionSession::new(&mut reference, Ts(SYNTH_START), policy())?;
        prefix(&mut reference_core, &mut session, &mut reference_tape)?;
        assert_eq!(reference_tape.records, original.records);
        let start = reference_tape.records.len();
        feed(
            &mut reference_core,
            &mut session,
            eth_sample(
                Ts(SYNTH_START + MINUTE + 40 * Dur::SECOND.0),
                Ts(cutoff().0 + 100_000),
                "201",
            ),
        )?;
        feed(
            &mut reference_core,
            &mut session,
            rest_bar(
                Symbol::ETH,
                Ts(SYNTH_START + MINUTE),
                Ts(cutoff().0 + 200_000),
                "102",
            )?,
        )?;
        reference_core.evaluate(b2_at, &mut Capture)?;
        assert!(session.execute_ready(&mut reference_core, &mut reference_tape, b2_at)?);
        b2_snapshot = session
            .capture_snapshot_checked(&reference_core, b2_at, limits().live)?
            .inputs;
        b2_records = reference_tape.records[start..].to_vec();
        let start = reference_tape.records.len();
        for (second, price) in [(10, "202"), (20, "205")] {
            let at = Ts(SYNTH_START + 2 * MINUTE + second * Dur::SECOND.0);
            feed(&mut reference_core, &mut session, eth_sample(at, at, price))?;
        }
        // SOL minute1 arrives after B2; its recorded decision metadata is LATE at B3.
        feed(
            &mut reference_core,
            &mut session,
            rest_bar(
                Symbol::SOL,
                Ts(SYNTH_START + MINUTE),
                Ts(SYNTH_START + 3 * MINUTE + Dur::SECOND.0),
                "102",
            )?,
        )?;
        for (index, symbol) in CORE_SYMBOLS.into_iter().enumerate() {
            feed(
                &mut reference_core,
                &mut session,
                rest_bar(
                    symbol,
                    Ts(SYNTH_START + 2 * MINUTE),
                    Ts(SYNTH_START + 3 * MINUTE + 2 * Dur::SECOND.0 + i64::try_from(index)? * 1000),
                    "103",
                )?,
            )?;
        }
        reference_core.evaluate(b3_at, &mut Capture)?;
        assert!(session.execute_ready(&mut reference_core, &mut reference_tape, b3_at)?);
        b3_snapshot = session
            .capture_snapshot_checked(&reference_core, b3_at, limits().live)?
            .inputs;
        b3_records = reference_tape.records[start..].to_vec();
    }
    let b3 = crypto_runtime::decision_tape::decode_steps(&b3_records)?
        .pop()
        .ok_or("B3")?;
    assert!(b3.payloads.values().any(|body| matches!(body, EventPayload::Bar(bar) if bar.series_id.symbol == Symbol::SOL && bar.open_time == Ts(SYNTH_START + MINUTE) && bar.late)));
    assert!(b3.payloads.values().any(|body| matches!(body, EventPayload::Mark(mark) if mark.open_time == Ts(SYNTH_START + 2 * MINUTE) && mark.ws.is_some())));
    original.write_decision_cut(&b2_records)?;
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    {
        let tape = TapeReader::open(original._root.path())?;
        let input = recovery_input(
            root.path(),
            &ledger,
            checkpoint_seq,
            &tape,
            physical_end(&tape)?,
        );
        let recovered = recover_recorder_from_checkpoint(
            &config,
            sources()?,
            &input,
            Ts(SYNTH_START),
            &resident_policy(),
            limits().live,
        )?;
        let applied = recovered.apply_write_ahead(
            &original.writer,
            WriterSink {
                writer: open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            },
        )?;
        assert_eq!(
            closed_bytes(&applied.durable_pending_snapshot(b2_at, limits().live)?)?,
            closed_bytes(&b2_snapshot)?
        );
    }
    original.write_decision_cut(&b3_records)?;
    let tape = TapeReader::open(original._root.path())?;
    let original_rows = tape.records().collect::<Result<Vec<_>, _>>()?;
    let input = recovery_input(
        root.path(),
        &ledger,
        checkpoint_seq,
        &tape,
        physical_end(&tape)?,
    );
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    assert_eq!(recovered.completed_steps(), 2);
    assert_eq!(recovered.inputs().write_ahead_cuts(), 1);
    let cold = recovered.durable_pending_snapshot(b3_at, limits().live)?;
    assert_eq!(closed_bytes(&cold)?, closed_bytes(&b2_snapshot)?);
    assert!(
        !cold
            .bars
            .iter()
            .any(|(symbol, open, _)| *symbol == Symbol::SOL && *open == Ts(SYNTH_START + MINUTE))
    );
    let applied = recovered.apply_write_ahead(
        &original.writer,
        WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        },
    )?;
    let adopted = applied.durable_pending_snapshot(b3_at, limits().live)?;
    assert_eq!(closed_bytes(&adopted)?, closed_bytes(&b3_snapshot)?);
    assert!(
        !adopted
            .marks
            .samples
            .iter()
            .any(|sample| sample.symbol == Symbol::ETH),
        "closed OHLC cannot synthesize ETH sample recurrence"
    );
    let mut restored = DecisionInputs::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&adopted)?)?,
        b3_at,
        Ts(SYNTH_START),
        policy(),
        limits().live,
    )?;
    let before = restored.pending_count();
    let receipt = Ts(b3_at.0 + Dur::SECOND.0);
    feed(
        &mut reference_core,
        &mut restored,
        rest_bar(Symbol::SOL, Ts(SYNTH_START + MINUTE), receipt, "102")?,
    )?;
    assert_eq!(
        restored.pending_count(),
        before,
        "raw late=false retransmission of LATE decision bar is idempotent"
    );
    assert!(
        feed(
            &mut reference_core,
            &mut restored,
            rest_bar(
                Symbol::SOL,
                Ts(SYNTH_START + MINUTE),
                Ts(receipt.0 + 1000),
                "104"
            )?
        )
        .is_err()
    );
    assert_eq!(
        TapeReader::open(original._root.path())?
            .records()
            .collect::<Result<Vec<_>, _>>()?,
        original_rows
    );
    assert_eq!(applied.kernel().chain(), reference.chain());
    Ok(())
}
