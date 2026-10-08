//! Actual recovered decision owner checkpoints its guards, then survives another cold adoption.
use super::*;
use crypto_runtime::kernel::event::LiquidationFact;
use crypto_store::lake::{
    FundingRow, LakeStream, OpenInterestHistRow, PositioningRow, PublicationDisposition,
};
#[path = "recheckpoint_waiting.rs"]
mod waiting;

fn history(root: &std::path::Path, at: Ts, start: i64) -> Fallible<PublicationHistory> {
    Ok(PublicationHistory::load(
        &PublicationRequest {
            lake_root: &root.join("lake"),
            window: StagingWindow {
                t0_us: start,
                t1_us: at.0.div_euclid(MINUTE) * MINUTE,
            },
            cutoff_us: at.0,
            budget: PublicationBudget {
                max_rows: 1000,
                max_files: 100,
                max_jobs: 100,
                max_bytes: 64 << 20,
            },
        },
        &Allow,
    )?)
}

#[test]
fn recovered_store_recheckpoint_authenticates_original_proofs_and_retains_pending() -> Fallible<()>
{
    let root = tempfile::tempdir()?;
    let config = kernel_config()?;
    let path = root.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut core = core();
    std::fs::create_dir(root.path().join("lake"))?;
    let mut sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let cut = Ts(SYNTH_START + 63 * Dur::SECOND.0);
    let first_capture = Ts(SYNTH_START + 124 * Dur::SECOND.0);
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        for symbol in CORE_SYMBOLS {
            core.apply_input_observed(
                rest_bar(symbol, Ts(SYNTH_START), Ts(cut.0 - Dur::SECOND.0), "101")?,
                &mut sink,
                &mut session,
            )?;
        }
        assert!(session.execute_ready(&mut core, &mut sink, cut)?);
        core.apply_input_observed(
            rest_bar(
                Symbol::ETH,
                Ts(SYNTH_START + MINUTE),
                Ts(SYNTH_START + 123 * Dur::SECOND.0),
                "102",
            )?,
            &mut sink,
            &mut session,
        )?;
        assert_eq!(session.pending_count(), 2); // Accepted R1 bar and its independent rich source fact.
        session.record_store_checkpoint(
            &mut core,
            &sink,
            root.path(),
            "state",
            first_capture,
            limits(),
        )?;
    }
    // Real post-checkpoint staging creates positive original publication proof.
    sink.close(first_capture)?;
    drop(core);
    drop(kernel);
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let checkpoint_seq = ledger.verify()?.last_seq;
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let end = tape
        .records()
        .try_fold(0, |_, row| row.map(|r| r.tape_seq))?;
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: root.path(),
        checkpoint_seq,
        tape: &tape,
        tape_range: Some((1, end)),
        artifact_limits: limits().artifact,
        kernel_limits: limits().kernel,
    };
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    let started = Ts(SYNTH_START + 140 * Dur::SECOND.0);
    let start = SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0;
    let sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let mut market = recovered.begin_market_reconciliation(
        sink,
        history(root.path(), started, start)?,
        started,
        limits().live,
    )?;
    let covered = Ts(SYNTH_START + 184 * Dur::SECOND.0);
    for symbol in CORE_SYMBOLS {
        market.apply_input(trade_poll(symbol, None, &[], covered)?)?;
    }
    market.evaluate(covered)?;
    let mut resumed = market.resume_decisions(*writer(&path, &config)?, covered)?;
    assert_eq!(resumed.pending_count()?, 2);
    let chain = *resumed.kernel().chain();
    let before = ledger.verify()?;
    // This used to be rejected merely because the original publication guard was attached.
    resumed.record_store_checkpoint(root.path(), "state", covered, limits())?;
    assert_eq!(resumed.pending_count()?, 2);
    assert_eq!(resumed.kernel().chain(), &chain);
    let next_pointer = ledger.verify()?.last_seq;
    assert!(next_pointer > before.last_seq);
    drop(resumed); // Preserve buffers, guards and the pending observation solely in the artifact.
    let end = tape
        .records()
        .try_fold(0, |_, row| row.map(|r| r.tape_seq))?;
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: root.path(),
        checkpoint_seq: next_pointer,
        tape: &tape,
        tape_range: Some((1, end)),
        artifact_limits: limits().artifact,
        kernel_limits: limits().kernel,
    };
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    assert_eq!(recovered.required_publication_start(), Some(Ts(start)));
    let restart = Ts(SYNTH_START + 200 * Dur::SECOND.0);
    // A narrower history would abandon old proof even though every recent pending row fits.
    let sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    assert!(
        recovered
            .begin_market_reconciliation(
                sink,
                history(root.path(), restart, SYNTH_START + MINUTE)?,
                restart,
                limits().live
            )
            .is_err()
    );
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    let sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let mut market = recovered.begin_market_reconciliation(
        sink,
        history(root.path(), restart, start)?,
        restart,
        limits().live,
    )?;
    assert_eq!(market.kernel().chain(), &chain);
    assert_eq!(
        market
            .pending_snapshot(restart, limits().live)?
            .pending
            .len(),
        2
    );
    let covered = Ts(SYNTH_START + 244 * Dur::SECOND.0);
    for symbol in CORE_SYMBOLS {
        market.apply_input(trade_poll(symbol, None, &[], covered)?)?;
    }
    market.evaluate(covered)?;
    let mut resumed = market.resume_decisions(*writer(&path, &config)?, covered)?;
    assert!(resumed.execute_ready(covered)?);
    assert_eq!(resumed.committed_cuts()?, 2);
    assert_eq!(resumed.pending_count()?, 0);
    resumed.record_store_checkpoint(root.path(), "state", covered, limits())?;
    Ok(())
}

fn context_poll(
    endpoint: RestEndpoint,
    symbol: Symbol,
    source_at: Ts,
    receipt: Ts,
    value: &str,
) -> Fallible<IngestInput> {
    let request = if endpoint == RestEndpoint::FundingRate {
        PublicRestRequest::funding_rate(symbol, 3)?
    } else {
        PublicRestRequest::futures_data_5m(endpoint, symbol, 3)?
    };
    let body = match endpoint {
        RestEndpoint::FundingRate => json!([
            {"symbol":symbol.binance_um_code(),"fundingTime":(source_at.0-Dur::HOUR.0)/1000,"fundingRate":"0.0001"},
            {"symbol":symbol.binance_um_code(),"fundingTime":source_at.0/1000,"fundingRate":value}
        ]),
        RestEndpoint::OpenInterestHist5m => json!([
            {"symbol":symbol.binance_um_code(),"timestamp":source_at.0/1000,"sumOpenInterest":value}
        ]),
        _ => json!([
            {"symbol":symbol.binance_um_code(),"timestamp":source_at.0/1000,"longShortRatio":value}
        ]),
    };
    let frames = decode_rest_body(&request, body.to_string().as_bytes(), receipt)?;
    if endpoint == RestEndpoint::FundingRate {
        assert_eq!(frames.len(), 2);
        assert!(matches!(&frames[0].payload,
            MarketPayload::FundingSettlement { funding_time, interval_hours: None, .. }
            if *funding_time == Ts(source_at.0 - Dur::HOUR.0)));
        assert!(matches!(&frames[1].payload,
            MarketPayload::FundingSettlement { funding_time, interval_hours: Some(1), .. }
            if *funding_time == source_at));
    }
    Ok(IngestInput::RestPolled {
        endpoint,
        symbol,
        frames,
        trade_poll: None,
        at: receipt,
    })
}

fn assert_delayed_context_pending(
    snapshot: &DecisionInputsSnapshot,
    point: Ts,
    settlement: Ts,
    receipt: Ts,
) -> Fallible<()> {
    let observations: Vec<_> = snapshot
        .pending
        .iter()
        .map(|pending| {
            let kind = match &pending.body {
                EventPayload::Positioning(_) => "POSITIONING",
                EventPayload::Funding(_) => "FUNDING",
                EventPayload::Liquidation(LiquidationFact::OpenInterest { .. }) => "OPEN_INTEREST",
                _ => "UNEXPECTED",
            };
            json!({
                "kind":kind,"symbol":pending.envelope.symbol,
                "stream":pending.envelope.stream.as_str(),
                "source_at":pending.envelope.source_event_time,
                "received_at":pending.envelope.received_at,
                "available_at":pending.envelope.available_at,
                "close":pending.close,"ingest_seq":pending.envelope.ingest_seq,
            })
        })
        .collect();
    eprintln!(
        "delayed native context pending: {}",
        serde_json::to_string(&observations)?
    );
    // OI completes its original R12 liquidation-source fact as well as the accepted lake row.
    assert_eq!(snapshot.pending.len(), 6);
    let mut sequences = BTreeSet::new();
    for symbol in [Symbol::BTC, Symbol::ETH] {
        for kind in ["POSITIONING", "FUNDING", "OPEN_INTEREST"] {
            let pending = snapshot
                .pending
                .iter()
                .find(|pending| {
                    pending.envelope.symbol == Some(symbol)
                        && matches!(
                            (&pending.body, kind),
                            (EventPayload::Positioning(_), "POSITIONING")
                                | (EventPayload::Funding(_), "FUNDING")
                                | (
                                    EventPayload::Liquidation(LiquidationFact::OpenInterest { .. }),
                                    "OPEN_INTEREST"
                                )
                        )
                })
                .ok_or("original delayed native context input")?;
            assert_eq!(pending.envelope.received_at, receipt);
            assert_eq!(pending.envelope.available_at, receipt);
            assert!(sequences.insert(pending.envelope.ingest_seq.ok_or("native sequence")?));
            match &pending.body {
                EventPayload::Positioning(fact) => {
                    assert_eq!(pending.envelope.stream.as_str(), "R12");
                    assert_eq!(pending.envelope.source_event_time, Some(point));
                    assert_eq!(fact.snapshot_at, point);
                    assert_eq!(fact.crowd.0, 300_000_000);
                    assert_eq!(fact.top.0, 200_000_000);
                    assert_eq!(fact.received_at, receipt);
                    assert_eq!(pending.close, Ts(point.0 + MINUTE));
                    assert!(fact.validate(&pending.envelope, Ts(receipt.0 - 1)).is_err());
                    fact.validate(&pending.envelope, receipt)?;
                }
                EventPayload::Funding(fact) => {
                    assert_eq!(pending.envelope.stream.as_str(), "R4");
                    assert_eq!(pending.envelope.source_event_time, Some(settlement));
                    assert_eq!(fact.funding_time, settlement);
                    assert_eq!(fact.rate.0, -12_500);
                    assert_eq!(fact.interval, Dur::HOUR);
                    assert_eq!(fact.received_at, receipt);
                    assert_eq!(pending.close, settlement);
                    assert!(fact.validate(&pending.envelope, Ts(receipt.0 - 1)).is_err());
                    fact.validate(&pending.envelope, receipt)?;
                }
                EventPayload::Liquidation(
                    fact @ LiquidationFact::OpenInterest {
                        snapshot_at,
                        open_interest,
                        received_at,
                    },
                ) => {
                    assert_eq!(pending.envelope.stream.as_str(), "R12");
                    assert_eq!(pending.envelope.source_event_time, Some(point));
                    assert_eq!(*snapshot_at, point);
                    assert_eq!(open_interest.0, 200_000_000);
                    assert_eq!(*received_at, receipt);
                    assert_eq!(pending.close, Ts(point.0 + MINUTE));
                    assert!(fact.validate(&pending.envelope, Ts(receipt.0 - 1)).is_err());
                    fact.validate(&pending.envelope, receipt)?;
                }
                _ => {
                    return Err(
                        "only original OI, joined positioning and settled funding are pending"
                            .into(),
                    );
                }
            }
        }
    }
    Ok(())
}

fn delayed_context_rows(
    point: Ts,
    settlement: Ts,
    receipt: Ts,
) -> (OpenInterestHistRow, PositioningRow, FundingRow) {
    (
        OpenInterestHistRow {
            open_time_us: point.0,
            revision: 0,
            available_at_us: receipt.0,
            sum_open_interest_e8: 200_000_000,
        },
        PositioningRow {
            open_time_us: point.0,
            revision: 0,
            available_at_us: receipt.0,
            global_long_short_ratio_e8: 300_000_000,
            top_position_long_short_ratio_e8: 200_000_000,
        },
        FundingRow {
            open_time_us: settlement.0 - MINUTE,
            revision: 0,
            available_at_us: receipt.0,
            funding_time_us: settlement.0,
            funding_interval_hours: 1,
            funding_rate_e8: -12_500,
        },
    )
}

fn record_original_context_checkpoint(
    root: &Path,
    config: &KernelConfig,
    point: Ts,
    half_receipt: Ts,
    captured: Ts,
) -> Fallible<crypto_runtime::chain::HashChain> {
    let path = root.join("ledger.sqlite3");
    let seed = Ts(SYNTH_START);
    let cut = Ts(seed.0 + 63 * Dur::SECOND.0);
    let mut kernel = Kernel::create_owned(config, sources()?, Some(writer(&path, config)?))?;
    let mut core = core();
    std::fs::create_dir(root.join("lake"))?;
    let mut sink = StoreRollupSink::open(
        store_config(root),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    {
        let mut session = DecisionSession::new(&mut kernel, seed, policy())?;
        let initial = Ts(cut.0 - Dur::SECOND.0);
        for symbol in CORE_SYMBOLS {
            core.apply_input_observed(
                rest_bar(symbol, seed, initial, "101")?,
                &mut sink,
                &mut session,
            )?;
        }
        for (endpoint, source_at, value) in [
            (RestEndpoint::OpenInterestHist5m, seed, "1"),
            (RestEndpoint::GlobalLongShortAccountRatio5m, seed, "3"),
            (RestEndpoint::TopLongShortPositionRatio5m, seed, "1"),
            (RestEndpoint::FundingRate, Ts(seed.0 + MINUTE), "0.0001"),
        ] {
            core.apply_input_observed(
                context_poll(endpoint, Symbol::BTC, source_at, initial, value)?,
                &mut sink,
                &mut session,
            )?;
        }
        assert!(session.execute_ready(&mut core, &mut sink, cut)?);
        core.apply_input_observed(
            context_poll(
                RestEndpoint::GlobalLongShortAccountRatio5m,
                Symbol::BTC,
                point,
                half_receipt,
                "3",
            )?,
            &mut sink,
            &mut session,
        )?;
        assert_eq!(session.pending_count(), 0);
        let original = core
            .capture_snapshot_checked(captured, limits().live)?
            .context;
        assert_eq!(original.last_oi, vec![(Symbol::BTC, seed)]);
        assert_eq!(original.last_positioning, vec![(Symbol::BTC, seed)]);
        assert_eq!(
            original.last_funding,
            vec![(Symbol::BTC, Ts(seed.0 + MINUTE))]
        );
        assert_eq!(original.pending.len(), 1);
        assert_eq!(
            original.pending[0].global,
            Some((crypto_domain::num::Rate(300_000_000), half_receipt))
        );
        session.record_store_checkpoint(&mut core, &sink, root, "state", captured, limits())?;
    }
    sink.close(captured)?;
    let chain = *kernel.chain();
    drop(core);
    drop(kernel);
    Ok(chain)
}

fn apply_delayed_context(
    market: &mut crypto_runtime::live::recorder::checkpoint::recovery::RecorderMarketRecovery<'_>,
    point: Ts,
    settlement: Ts,
    receipt: Ts,
) -> Fallible<()> {
    for symbol in [Symbol::BTC, Symbol::ETH] {
        for (endpoint, source_at, value) in [
            (RestEndpoint::OpenInterestHist5m, point, "2"),
            (RestEndpoint::GlobalLongShortAccountRatio5m, point, "3"),
            (RestEndpoint::TopLongShortPositionRatio5m, point, "2"),
            (RestEndpoint::FundingRate, settlement, "-0.000125"),
        ] {
            market.apply_input(context_poll(endpoint, symbol, source_at, receipt, value)?)?;
        }
    }
    Ok(())
}

#[test]
fn delayed_native_context_survives_original_market_recheckpoint_and_cold_adoption() -> Fallible<()>
{
    let root = tempfile::tempdir()?;
    let config = kernel_config()?;
    let path = root.path().join("ledger.sqlite3");
    let seed = Ts(SYNTH_START);
    let point = Ts(seed.0 + 65 * MINUTE);
    let half_receipt = Ts(seed.0 + 70 * MINUTE);
    let captured = Ts(half_receipt.0 + Dur::SECOND.0);
    let started = Ts(seed.0 + 77 * MINUTE + 29 * Dur::SECOND.0);
    let receipt = Ts(seed.0 + 81 * MINUTE + 52 * Dur::SECOND.0);
    let settlement = Ts(seed.0 + 61 * MINUTE);
    let chain =
        record_original_context_checkpoint(root.path(), &config, point, half_receipt, captured)?;
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let end = tape
        .records()
        .try_fold(0, |_, row| row.map(|r| r.tape_seq))?;
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: root.path(),
        checkpoint_seq: ledger.verify()?.last_seq,
        tape: &tape,
        tape_range: Some((1, end)),
        artifact_limits: limits().artifact,
        kernel_limits: limits().kernel,
    };
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        seed,
        &resident_policy(),
        limits().live,
    )?;
    let boot_history = history(root.path(), started, seed.0)?;
    let (oi, positioning, funding) = delayed_context_rows(point, settlement, receipt);
    for symbol in [Symbol::BTC, Symbol::ETH] {
        assert!(boot_history.assess_oi_hist(symbol, &oi).is_err());
        assert!(
            boot_history
                .assess_positioning(symbol, &positioning)
                .is_err()
        );
        assert!(boot_history.assess_funding(symbol, &funding).is_err());
    }
    assert!(
        point.0 < boot_history.window().t1_us && receipt.0 > boot_history.availability_cutoff_us()
    );
    let sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let mut market =
        recovered.begin_market_reconciliation(sink, boot_history, started, limits().live)?;
    let original = market
        .core()
        .capture_snapshot_checked(started, limits().live)?
        .context;
    assert_eq!(
        original.pending[0].global,
        Some((crypto_domain::num::Rate(300_000_000), half_receipt))
    );
    assert!(original.pending[0].top.is_none());
    apply_delayed_context(&mut market, point, settlement, receipt)?;
    assert_eq!(market.kernel().chain(), &chain);
    let pending = market.pending_snapshot(receipt, limits().live)?;
    assert_delayed_context_pending(&pending, point, settlement, receipt)?;
    let exact_pending = serde_json::to_vec(&pending.pending)?;
    let context = market
        .core()
        .capture_snapshot_checked(receipt, limits().live)?
        .context;
    assert_eq!(
        context.last_oi,
        vec![(Symbol::BTC, point), (Symbol::ETH, point)]
    );
    assert_eq!(context.last_positioning, context.last_oi);
    assert_eq!(
        context.last_funding,
        vec![(Symbol::BTC, settlement), (Symbol::ETH, settlement)]
    );
    assert!(context.pending.is_empty());
    let counts = market.core().counters().context_rows.clone();
    for stream in ["open_interest_hist_1m", "positioning_1m", "funding_1m"] {
        assert_eq!(counts.get(stream), Some(&3));
    }
    let retried = Ts(receipt.0 + Dur::SECOND.0);
    apply_delayed_context(&mut market, point, settlement, retried)?;
    assert_eq!(market.core().counters().context_rows, counts);
    assert_eq!(
        serde_json::to_vec(&market.pending_snapshot(retried, limits().live)?.pending)?,
        exact_pending
    );
    market.record_store_checkpoint(
        *writer(&path, &config)?,
        root.path(),
        "state",
        retried,
        limits(),
    )?;
    let pointer = ledger.verify()?.last_seq;
    drop(market);
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let end = tape
        .records()
        .try_fold(0, |_, row| row.map(|r| r.tape_seq))?;
    let input = CheckpointRecovery {
        read_control: input.read_control.clone(),
        checkpoint_seq: pointer,
        tape: &tape,
        tape_range: Some((1, end)),
        ..input
    };
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        seed,
        &resident_policy(),
        limits().live,
    )?;
    let restart = Ts(seed.0 + 82 * MINUTE);
    let sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let mut market = recovered.begin_market_reconciliation(
        sink,
        history(root.path(), restart, seed.0)?,
        restart,
        limits().live,
    )?;
    assert_eq!(
        serde_json::to_vec(&market.pending_snapshot(restart, limits().live)?.pending)?,
        exact_pending
    );
    let restored = market
        .core()
        .capture_snapshot_checked(restart, limits().live)?
        .context;
    assert_eq!(restored.last_oi, context.last_oi);
    assert_eq!(restored.last_positioning, context.last_positioning);
    assert_eq!(restored.last_funding, context.last_funding);
    assert_eq!(restored.pending, context.pending);
    assert_eq!(restored.positioning_unpaired, context.positioning_unpaired);
    assert_eq!(market.kernel().chain(), &chain);
    let recorder = RecorderPolicy::initial();
    let flushed = Ts(seed.0
        + 2 * Dur::HOUR.0
        + recorder.rollup_close_grace.0
        + recorder.mark_official_window.0
        + Dur::SECOND.0);
    market.evaluate(flushed)?;
    assert_eq!(market.sink_counters().rows_dropped_error, 0);
    assert_eq!(market.sink_counters().rows_dropped_watermark, 0);
    let published = history(root.path(), flushed, seed.0)?;
    for symbol in [Symbol::BTC, Symbol::ETH] {
        for (stream, label) in [
            (LakeStream::OpenInterestHist1m, point),
            (LakeStream::Positioning1m, point),
            (LakeStream::Funding1m, Ts(settlement.0 - MINUTE)),
        ] {
            assert!(published.has_original(stream, symbol, label.0));
        }
        // Buffered comparison includes the original receipt, unlike a later genuine re-fetch.
        assert_eq!(
            published.assess_buffered_oi_hist(symbol, &oi)?,
            PublicationDisposition::AlreadyPublished
        );
        assert_eq!(
            published.assess_buffered_positioning(symbol, &positioning)?,
            PublicationDisposition::AlreadyPublished
        );
        assert_eq!(
            published.assess_buffered_funding(symbol, &funding)?,
            PublicationDisposition::AlreadyPublished
        );
        let mut altered = oi.clone();
        altered.sum_open_interest_e8 += 1;
        assert!(published.assess_oi_hist(symbol, &altered).is_err());
        let mut altered = positioning.clone();
        altered.top_position_long_short_ratio_e8 += 1;
        assert!(published.assess_positioning(symbol, &altered).is_err());
        let mut altered = funding.clone();
        altered.funding_rate_e8 += 1;
        assert!(published.assess_funding(symbol, &altered).is_err());
    }
    Ok(())
}
