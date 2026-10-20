//! Public funding facts enter the native ledger and authenticated full-state recovery.
mod kernel_fixture;
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Rate, Ts};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_runtime::decision_tape::{decode_positioned_steps, encode_step};
use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, FundingFact, build_envelope};
use crypto_runtime::kernel::ledger::WriterSink;
use crypto_runtime::kernel::snapshot::{KernelSnapshotLimits, artifact::read_kernel_checkpoint};
use crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits;
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::{context::ContextSeries, kernel_run::TapeStep};
use crypto_shadow::protection::ProtectionSnapshotLimits;
use crypto_store::checkpoint::CheckpointLimits;
use crypto_store::lake::ZoneCap;
use crypto_store::ledger::{LedgerPolicy, LedgerReader, LockOwner, Watermark};
use crypto_store::tape::{TapeOptions, TapePolicy, TapeReader, TapeWriter};
use kernel_fixture::*;

const SETTLEMENT: i64 = SYNTH_START + 8 * HOUR;
fn limits() -> KernelSnapshotLimits {
    KernelSnapshotLimits {
        owner: SnapshotLimits {
            max_entries: 100_000,
            max_string_bytes: 100_000,
        },
        campaign: CampaignSnapshotLimits {
            max_entries: 100_000,
            max_string_bytes: 100_000,
            protection: ProtectionSnapshotLimits {
                max_pending_minutes: 1000,
                max_line_history: 1000,
                max_filled_versions: 1000,
            },
        },
    }
}
fn file_limits() -> CheckpointLimits {
    CheckpointLimits {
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
fn funding_step(
    bar: &crypto_domain::bar::Bar,
    rate: Rate,
    interval: Dur,
    receipt: Ts,
    seq: u64,
) -> Fallible<TapeStep> {
    let mut step = bar_step(bar)?;
    let body = EventPayload::Funding(FundingFact {
        funding_time: Ts(SETTLEMENT),
        rate,
        interval,
        received_at: receipt,
    });
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(Symbol::BTC),
            source_event_time: Some(Ts(SETTLEMENT)),
            available_at: receipt,
            ingest_seq: Some(seq),
            provenance: Provenance::ADirect,
        },
        &body,
    )?;
    let mut fields = step.batch.into_fields();
    fields.events.push(envelope.clone());
    step.batch = crypto_domain::step::StepBatch::try_from(fields)?;
    step.payloads.insert(envelope.event_id, body);
    Ok(step)
}

#[test]
fn native_live_rates_are_pit_exact_deduplicated_and_survive_authenticated_checkpoint()
-> Fallible<()> {
    for rate in [Rate(25_000), Rate(-25_000)] {
        let root = tempfile::tempdir()?;
        let mut config = synthetic_config()?;
        config.genesis_at = Ts(SETTLEMENT - 5 * MINUTE);
        config.policies.context.funding = true;
        let bars = (0..5)
            .map(|i| minute_bar(SETTLEMENT - MINUTE + i * MINUTE, 100.0, 101.0, 99.0, 100.0))
            .collect::<Fallible<Vec<_>>>()?;
        let book = synthetic_book(&bars)?;
        let context = ContextSeries {
            funding_coverage: vec![(Ts(SETTLEMENT - HOUR), Ts(SETTLEMENT + HOUR))],
            ..ContextSeries::default()
        };
        let last_close = bars[4].close_time()?;
        let source = || SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: bars[0].open_time,
            last_close,
            context: &context,
        };
        let path = root.path().join("ledger.sqlite3");
        let mut kernel = Kernel::create(
            &config,
            vec![source()],
            Some(Box::new(WriterSink {
                writer: open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            })),
        )?;
        let tape_root = root.path().join("tape");
        let mut tape = TapeWriter::open(
            &tape_root,
            TapeOptions {
                owner: LockOwner::current("live-funding-test"),
                // A short fixture keeps its bounded segment below the entire zone cap;
                // the native writer reserves a full segment in addition to its header.
                policy: TapePolicy {
                    max_segment_bytes: 1 << 20,
                    ..TapePolicy::default()
                },
                zone: ZoneCap {
                    zone: "Z2".into(),
                    cap_bytes: 64 << 20,
                },
                sealed_through: 0,
            },
        )?;
        let before = bar_step(&bars[0])?;
        tape.append(&encode_step(&before)?)?;
        kernel.step(&before.batch, &before.payloads)?;
        assert!(!kernel.state().funding_sources.contains_key(&Symbol::BTC));
        let receipt = Ts(SETTLEMENT + 10 * Dur::SECOND.0);
        let observed = funding_step(&bars[1], rate, Dur(8 * HOUR), receipt, 1)?;
        tape.append(&encode_step(&observed)?)?;
        kernel.step(&observed.batch, &observed.payloads)?;
        let selected = kernel
            .state()
            .funding_sources
            .get(&Symbol::BTC)
            .ok_or("observed source")?
            .clone();
        assert_eq!(selected.rate, rate);
        assert_eq!(selected.rate_available_at, Some(receipt));
        assert_eq!(
            selected.basis,
            crypto_domain::funding::FundingBasis::Observed
        );
        let at = observed.batch.decision_at;
        let captured = kernel.capture_full_state(at, limits().campaign)?;
        let rows = TapeReader::open(&tape_root)?
            .records()
            .collect::<Result<Vec<_>, _>>()?;
        let cuts = decode_positioned_steps(
            &rows,
            Some((1, rows.last().ok_or("physical row")?.tape_seq)),
            false,
        )?;
        let file = captured.write_file(
            root.path(),
            "state",
            2,
            Some(&cuts.last().ok_or("cut")?.position),
            file_limits(),
        )?;
        kernel.record_checkpoint(file, at)?;
        let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
        let seq = ledger.verify()?.last_seq;
        let loaded =
            read_kernel_checkpoint(root.path(), &ledger, seq, config.run_key, file_limits())?;
        let mut restored = Kernel::restore_captured_state(
            &config,
            vec![source()],
            loaded.into_captured(),
            &ledger,
            seq,
            limits(),
        )?;
        let duplicate = funding_step(
            &bars[2],
            rate,
            Dur(8 * HOUR),
            Ts(SETTLEMENT + 70 * Dur::SECOND.0),
            2,
        )?;
        kernel.step(&duplicate.batch, &duplicate.payloads)?;
        restored.step(&duplicate.batch, &duplicate.payloads)?;
        assert_eq!(restored.chain(), kernel.chain());
        assert_eq!(
            restored.state().funding_sources.get(&Symbol::BTC),
            Some(&selected)
        );
        assert_eq!(
            serde_json::to_vec(
                restored
                    .capture_full_state(duplicate.batch.decision_at, limits().campaign)?
                    .sections()
            )?,
            serde_json::to_vec(
                kernel
                    .capture_full_state(duplicate.batch.decision_at, limits().campaign)?
                    .sections()
            )?
        );
        let settlements = ledger
            .rows_after(0)
            .collect::<Result<Vec<_>, _>>()?
            .into_iter()
            .filter(|row| {
                row.kind == crypto_domain::transition::DurableTransitionKind::FundingSettled
            })
            .count();
        assert_eq!(settlements, 1);
        for (changed_rate, changed_interval) in
            [(Rate(rate.0 + 1), Dur(8 * HOUR)), (rate, Dur(4 * HOUR))]
        {
            let loaded =
                read_kernel_checkpoint(root.path(), &ledger, seq, config.run_key, file_limits())?;
            let mut invalid = Kernel::restore_captured_state(
                &config,
                vec![source()],
                loaded.into_captured(),
                &ledger,
                seq,
                limits(),
            )?;
            let changed = funding_step(
                &bars[2],
                changed_rate,
                changed_interval,
                Ts(SETTLEMENT + 70 * Dur::SECOND.0),
                3,
            )?;
            assert!(invalid.step(&changed.batch, &changed.payloads).is_err());
        }
    }
    Ok(())
}

#[test]
fn funding_received_after_native_fallback_does_not_reselect_the_settlement() -> Fallible<()> {
    let mut config = synthetic_config()?;
    config.genesis_at = Ts(SETTLEMENT - 5 * MINUTE);
    config.policies.context.funding = true;
    // M-7: the fallback books 11 minutes after the settlement (two missed fundingRate polls).
    let bars = (0..13)
        .map(|i| minute_bar(SETTLEMENT - MINUTE + i * MINUTE, 100.0, 101.0, 99.0, 100.0))
        .collect::<Fallible<Vec<_>>>()?;
    let book = synthetic_book(&bars)?;
    let context = ContextSeries {
        funding_coverage: vec![(Ts(SETTLEMENT - HOUR), Ts(SETTLEMENT + HOUR))],
        ..ContextSeries::default()
    };
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: bars[0].open_time,
            last_close: bars[12].close_time()?,
            context: &context,
        }],
        None,
    )?;
    for bar in &bars[..11] {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    assert!(
        !kernel.state().funding_sources.contains_key(&Symbol::BTC),
        "no fallback before the wait (+10 min)"
    );
    let step = bar_step(&bars[11])?;
    kernel.step(&step.batch, &step.payloads)?;
    let source = kernel
        .state()
        .funding_sources
        .get(&Symbol::BTC)
        .ok_or("fallback source")?
        .clone();
    assert_eq!(
        source.basis,
        crypto_domain::funding::FundingBasis::FallbackAssumed
    );
    let late = funding_step(
        &bars[12],
        Rate(-25_000),
        Dur(8 * HOUR),
        Ts(SETTLEMENT + 11 * MINUTE + 10 * Dur::SECOND.0),
        1,
    )?;
    kernel.step(&late.batch, &late.payloads)?;
    assert_eq!(
        kernel.state().funding_sources.get(&Symbol::BTC),
        Some(&source)
    );
    Ok(())
}

#[test]
fn held_native_long_pays_or_receives_live_funding_once_with_wallet_identity() -> Fallible<()> {
    use crypto_domain::num::{Money, Qty};
    use crypto_runtime::chain::HashChain;
    for rate in [Rate(10_000), Rate(-10_000)] {
        let config = synthetic_config()?;
        let first = SETTLEMENT - 5 * MINUTE;
        let bars = (0..7)
            .map(|i| minute_bar(first + i * MINUTE, 100.2, 100.4, 100.1, 100.2))
            .collect::<Fallible<Vec<_>>>()?;
        let book = synthetic_book(&bars)?;
        let context = ContextSeries {
            funding_coverage: vec![(Ts(SYNTH_START), Ts(SYNTH_START + 24 * HOUR))],
            ..ContextSeries::default()
        };
        // Existing recovery fixture supplies an actual filled/protected CampaignLedger.
        let state = long_campaign_state(
            &config,
            &LongCampaign {
                entry: 100.0,
                qty: 100_000_000,
                e_rt: 98.0,
                s_close: None,
                first_minute: first,
            },
        )?;
        let mut kernel = Kernel::create(
            &config,
            vec![SymbolSource {
                symbol: Symbol::BTC,
                book: &book,
                history_start: Ts(SYNTH_START - 24 * HOUR),
                last_close: bars[6].close_time()?,
                context: &context,
            }],
            None,
        )?;
        kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
        for bar in &bars[..5] {
            let step = bar_step(bar)?;
            kernel.step(&step.batch, &step.payloads)?;
        }
        let previous = kernel
            .state()
            .campaigns
            .get(&CAMPAIGN)
            .ok_or("held campaign")?
            .ledger
            .compute_wallet_delta()?;
        let receipt = Ts(SETTLEMENT + 10 * Dur::SECOND.0);
        let step = funding_step(&bars[5], rate, Dur(8 * HOUR), receipt, 1)?;
        let output = kernel.step(&step.batch, &step.payloads)?;
        assert_eq!(
            output
                .iter()
                .filter(|row| row.kind
                    == crypto_domain::transition::DurableTransitionKind::FundingSettled)
                .count(),
            1
        );
        let source = kernel
            .state()
            .funding_sources
            .get(&Symbol::BTC)
            .ok_or("held funding source")?;
        let ledger = &kernel
            .state()
            .campaigns
            .get(&CAMPAIGN)
            .ok_or("held campaign")?
            .ledger;
        let entries = ledger.funding_entries();
        assert_eq!(entries.len(), 1);
        let entry = entries[0];
        assert_eq!(entry.rate, rate);
        assert_eq!(entry.inventory, Qty(100_000_000));
        assert_eq!(entry.mark, px(100.2));
        assert_eq!(
            entry.amount,
            Money(if rate.0 > 0 {
                100_200_000_000_000
            } else {
                -100_200_000_000_000
            })
        );
        assert_eq!(entry.source_id, Some(source.source_id));
        assert_eq!(source.rate_available_at, Some(receipt));
        assert_eq!(
            ledger.compute_wallet_delta()?,
            previous.checked_sub(entry.amount)?
        );
        ledger.validate_at_mark(px(100.2))?;
        let original_source = source.clone();
        let amount = entry.amount;
        let duplicate = funding_step(
            &bars[6],
            rate,
            Dur(8 * HOUR),
            Ts(SETTLEMENT + 70 * Dur::SECOND.0),
            2,
        )?;
        let output = kernel.step(&duplicate.batch, &duplicate.payloads)?;
        assert!(output.iter().all(
            |row| row.kind != crypto_domain::transition::DurableTransitionKind::FundingSettled
        ));
        let ledger = &kernel
            .state()
            .campaigns
            .get(&CAMPAIGN)
            .ok_or("held campaign")?
            .ledger;
        assert_eq!(ledger.funding_entries().len(), 1);
        assert_eq!(ledger.funding_entries()[0].amount, amount);
        assert_eq!(
            kernel.state().funding_sources.get(&Symbol::BTC),
            Some(&original_source)
        );
        ledger.validate_at_mark(px(100.2))?;
    }
    Ok(())
}
