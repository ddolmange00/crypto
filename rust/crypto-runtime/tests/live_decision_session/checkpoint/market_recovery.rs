//! Actual authenticated Store owners enter market reconciliation without issuing a session.
#[path = "market_recovery/boot.rs"]
mod boot;
#[path = "market_recovery/marks.rs"]
mod marks;
#[path = "market_recovery/phase.rs"]
mod phase;
#[path = "market_recovery/recheckpoint.rs"]
mod recheckpoint;
#[path = "market_recovery/resume.rs"]
mod resume;
#[path = "market_recovery/sealed_source.rs"]
pub(crate) mod sealed_source;
#[path = "market_recovery/shutdown.rs"]
mod shutdown;
#[path = "market_recovery/transport.rs"]
mod transport;
use super::*;
use crypto_runtime::live::recorder::checkpoint::recovery::recover_recorder_from_checkpoint;
use crypto_runtime::live::recorder::decision_sink::IngestSequenceSink;
use crypto_runtime::recovery::full_state::CheckpointRecovery;
use crypto_store::lake::{
    LakeReadGuard, PublicationBudget, PublicationHistory, PublicationRequest, StagingWindow,
    TradeRow,
};

struct Allow;
impl LakeReadGuard for Allow {
    fn validate_read(&self, _: Symbol, _: i64, _: i64) -> Result<(), String> {
        Ok(())
    }
}

#[derive(Clone, Copy)]
enum Case {
    Store,
    UnpublishedHistoricalBars,
    ChangedPhysicalEnd,
    LegacyOwners,
}

fn trade_poll(
    symbol: Symbol,
    from: Option<u64>,
    rows: &[(u64, i64)],
    at: Ts,
) -> Fallible<IngestInput> {
    let request = PublicRestRequest::agg_trades(
        symbol,
        from,
        LivePolicy::initial().rest_poll.agg_trades_limit,
    )?;
    let body = serde_json::Value::Array(
        rows.iter()
            .map(|(id, second)| {
                json!({
                    "a":id,"p":"100","q":"1","f":id,"l":id,
                    "T":(SYNTH_START + second * Dur::SECOND.0)/1000,"m":false,
                })
            })
            .collect(),
    )
    .to_string();
    let frames = decode_rest_body(&request, body.as_bytes(), at)?;
    let receipt = crypto_runtime::live::ingest::AggTradePollReceipt {
        limit: LivePolicy::initial().rest_poll.agg_trades_limit,
        pages: vec![crypto_runtime::live::ingest::AggTradePageReceipt {
            from_id: from,
            first_id: frames.first().and_then(|frame| frame.venue_seq),
            last_id: frames.last().and_then(|frame| frame.venue_seq),
            row_count: frames.len(),
            requested_at: at,
            received_at: at,
        }],
    };
    Ok(IngestInput::RestPolled {
        endpoint: request.endpoint(),
        symbol,
        frames,
        trade_poll: Some(receipt),
        at,
    })
}

#[test]
fn actual_store_market_entry_binds_authenticated_buffers_and_current_physical_end() -> Fallible<()>
{
    for case in [
        Case::Store,
        Case::UnpublishedHistoricalBars,
        Case::ChangedPhysicalEnd,
        Case::LegacyOwners,
    ] {
        market_case(case)?;
    }
    Ok(())
}

fn market_case(case: Case) -> Fallible<()> {
    let root = tempfile::tempdir()?;
    let config = kernel_config()?;
    let path = root.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut core = core();
    let store = store_config(root.path());
    std::fs::create_dir_all(&store.lake_root)?;
    let mut sink =
        StoreRollupSink::open(store, &RecorderPolicy::initial(), Box::new(PlentyOfSpace))?;
    let cut = Ts(SYNTH_START + MINUTE + 13 * Dur::SECOND.0);
    let captured_at = Ts(cut.0 + Dur::SECOND.0);
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        for (id, second) in [(100, 10), (101, 70)] {
            core.apply_input_observed(
                trade_poll(
                    Symbol::BTC,
                    (id != 100).then_some(id),
                    &[(id, second)],
                    Ts(SYNTH_START + (second + 1) * Dur::SECOND.0),
                )?,
                &mut sink,
                &mut session,
            )?;
        }
        for symbol in CORE_SYMBOLS {
            core.apply_input_observed(
                rest_bar(symbol, Ts(SYNTH_START), Ts(cut.0 - Dur::SECOND.0), "101")?,
                &mut sink,
                &mut session,
            )?;
        }
        assert!(session.execute_ready(&mut core, &mut sink, cut)?);
        if matches!(case, Case::LegacyOwners) {
            session.record_recorder_checkpoint(
                &mut core,
                root.path(),
                "state",
                captured_at,
                limits(),
            )?;
        } else {
            session.record_store_checkpoint(
                &mut core,
                &sink,
                root.path(),
                "state",
                captured_at,
                limits(),
            )?;
        }
    }
    let chain = *kernel.chain();
    let summary = kernel.state().build_summary();
    assert_eq!(sink.counters().jobs_staged, 0);
    drop(sink); // Do not release the original within-hour buffers.
    drop(core);
    drop(kernel);
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let before = ledger.verify()?;
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let end = tape
        .records()
        .collect::<Result<Vec<_>, _>>()?
        .last()
        .ok_or("physical end")?
        .tape_seq;
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: root.path(),
        checkpoint_seq: before.last_seq,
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
    assert_eq!(recovered.completed_steps(), 1);
    assert_eq!(
        recovered.has_sink_buffer_checkpoint(),
        !matches!(case, Case::LegacyOwners)
    );
    let at = Ts(SYNTH_START + 2 * MINUTE + 4 * Dur::SECOND.0);
    let lake = root.path().join("lake");
    let history = PublicationHistory::load(
        &PublicationRequest {
            lake_root: &lake,
            window: StagingWindow {
                t0_us: SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0,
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
    )?;
    let mut sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    if matches!(case, Case::ChangedPhysicalEnd) {
        // A real durable namespace reservation extends the WAL after the verified cold pass.
        sink.allocate_ingest_sequence(1_000_000, at)?;
    }
    let result = recovered.begin_market_reconciliation(sink, history, at, limits().live);
    match case {
        Case::Store | Case::UnpublishedHistoricalBars => {
            let mut market = result?;
            assert_eq!(market.kernel().chain(), &chain);
            assert_eq!(market.kernel().state().build_summary(), summary);
            assert_eq!(market.pending_trade_publications(), Some(0));
            assert!(market.confirm_trade_catchup().is_err());
            let covered = Ts(SYNTH_START + 5 * MINUTE + 4 * Dur::SECOND.0);
            if matches!(case, Case::UnpublishedHistoricalBars) {
                // Original source cursors were authenticated before these actual REST pages.
                // Their minute is historical to boot, but its first native receipt is new.
                for symbol in CORE_SYMBOLS {
                    let open = Ts(SYNTH_START + MINUTE);
                    assert!(open.0 < at.0.div_euclid(MINUTE) * MINUTE);
                    assert!(covered > at);
                    market.apply_input(rest_bar(symbol, open, covered, "102")?)?;
                    let counters = market.core().counters().bars;
                    market.apply_input(rest_bar(symbol, open, covered, "102")?)?;
                    assert_eq!(
                        market.core().counters().bars,
                        counters,
                        "native R1 emits once"
                    );
                }
            }
            market.apply_input(trade_poll(
                Symbol::BTC,
                Some(102),
                &[(102, 80), (103, 135), (104, 195)],
                covered,
            )?)?;
            market.evaluate(covered)?;
            assert_eq!(
                market.quarantined_trade_count(),
                3,
                "historical and newer minutes all remain held before CORE5 proof"
            );
            assert_eq!(market.sink_counters().jobs_staged, 0);
            assert!(market.confirm_trade_catchup().is_err());
            for symbol in CORE_SYMBOLS.into_iter().filter(|s| *s != Symbol::BTC) {
                market.apply_input(trade_poll(symbol, None, &[], covered)?)?;
            }
            market.evaluate(covered)?;
            market.confirm_trade_catchup()?;
            assert_eq!(market.quarantined_trade_count(), 0);
            assert_eq!(market.pending_trade_publications(), Some(0));
            assert_eq!(market.core().counters().trade_gaps, 0);
            assert_eq!(market.kernel().chain(), &chain);
            assert_eq!(market.kernel().state().build_summary(), summary);
            assert_eq!(market.sink_counters().jobs_staged, 0);
            let recorder = RecorderPolicy::initial();
            let flush = Ts((SYNTH_START.div_euclid(Dur::HOUR.0) + 1) * Dur::HOUR.0
                + recorder.rollup_close_grace.0
                + recorder.mark_official_window.0
                + Dur::SECOND.0);
            market.evaluate(flush)?;
            assert_eq!(market.sink_counters().jobs_staged, 6);
            assert_eq!(
                market.sink_counters().rows_staged,
                if matches!(case, Case::UnpublishedHistoricalBars) {
                    13
                } else {
                    8
                }
            );
            let published = PublicationHistory::load(
                &PublicationRequest {
                    lake_root: &lake,
                    window: StagingWindow {
                        t0_us: SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0,
                        t1_us: flush.0.div_euclid(MINUTE) * MINUTE,
                    },
                    cutoff_us: flush.0,
                    budget: PublicationBudget {
                        max_rows: 1000,
                        max_files: 100,
                        max_jobs: 100,
                        max_bytes: 64 << 20,
                    },
                },
                &Allow,
            )?;
            if matches!(case, Case::UnpublishedHistoricalBars) {
                for symbol in CORE_SYMBOLS {
                    let row = published
                        .read_bar(symbol, SYNTH_START + MINUTE)
                        .ok_or("new native historical bar publication missing")?;
                    assert_eq!(row.available_at_us, covered.0);
                    assert_eq!(row.close_e8, 10_200_000_000);
                    let original = published
                        .read_bar(symbol, SYNTH_START)
                        .ok_or("original checkpoint bar publication missing")?;
                    assert_eq!(original.available_at_us, cut.0 - Dur::SECOND.0);
                    let mut changed = row.clone();
                    changed.close_e8 -= 1;
                    assert!(published.assess_bar(symbol, &changed).is_err());
                    let mut unknown = row.clone();
                    unknown.open_time_us += MINUTE;
                    assert!(
                        published.assess_bar(symbol, &unknown).is_err(),
                        "a caller receipt cannot mint unknown historical publication authority"
                    );
                }
            }
            for (minute, first, last, count) in
                [(1, 101, 102, 2), (2, 103, 103, 1), (3, 104, 104, 1)]
            {
                let expected = TradeRow {
                    open_time_us: SYNTH_START + minute * MINUTE,
                    revision: 0,
                    available_at_us: covered.0,
                    taker_buy_volume_e8: i128::from(count) * 100_000_000,
                    taker_sell_volume_e8: 0,
                    cvd_e8: i128::from(count) * 100_000_000,
                    agg_trade_count: count,
                    first_agg_trade_id: first,
                    last_agg_trade_id: last,
                };
                assert_eq!(
                    published.read_trade(Symbol::BTC, expected.open_time_us),
                    Some(&expected)
                );
            }
            market.evaluate(Ts(flush.0 + Dur::SECOND.0))?;
            assert_eq!(
                market.sink_counters().jobs_staged,
                6,
                "released rows stage once"
            );
            // Malformed actual public input latches this controlled owner; later timers refuse.
            let mut invalid = trade_poll(Symbol::BTC, Some(105), &[], flush)?;
            if let IngestInput::RestPolled {
                trade_poll: Some(receipt),
                ..
            } = &mut invalid
            {
                receipt.pages[0].received_at = Ts(flush.0 + Dur::SECOND.0);
            }
            assert!(market.apply_input(invalid).is_err());
            assert!(market.evaluate(Ts(flush.0 + 2 * Dur::SECOND.0)).is_err());
            assert!(market.confirm_trade_catchup().is_err());
            assert_eq!(market.kernel().chain(), &chain);
        }
        Case::ChangedPhysicalEnd | Case::LegacyOwners => assert!(result.is_err()),
    }
    assert_eq!(ledger.verify()?, before);
    assert_eq!(
        lake.join("_staging").exists(),
        matches!(case, Case::Store | Case::UnpublishedHistoricalBars)
    );
    Ok(())
}
