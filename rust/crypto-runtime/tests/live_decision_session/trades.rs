//! Actual public REST receipt/assembler/store acceptance -> native sealed R9 owner/cold Tape.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::live::ingest::{AggTradePageReceipt, AggTradePollReceipt};

fn poll(id: Option<u64>, trade_at: Option<Ts>, received_at: Ts) -> Fallible<IngestInput> {
    let limit = LivePolicy::initial().rest_poll.agg_trades_limit;
    let from = id.or(Some(4));
    let request = PublicRestRequest::agg_trades(Symbol::BTC, from, limit)?;
    let body = match (id, trade_at) {
        (Some(id), Some(at)) => json!([{"a":id,"p":"100","q":"1","T":at.0/1000,"m":false}]),
        _ => json!([]),
    };
    Ok(IngestInput::RestPolled {
        endpoint: RestEndpoint::AggTrades,
        symbol: Symbol::BTC,
        frames: decode_rest_body(&request, body.to_string().as_bytes(), received_at)?,
        trade_poll: Some(AggTradePollReceipt {
            limit,
            pages: vec![AggTradePageReceipt {
                from_id: from,
                first_id: id,
                last_id: id,
                row_count: usize::from(id.is_some()),
                requested_at: Ts(received_at.0 - Dur::SECOND.0),
                received_at,
            }],
        }),
        at: received_at,
    })
}

#[test]
fn accepted_original_r9_sealed_and_timer_minutes_keep_publication_and_first_consuming_cut()
-> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let mut core = core();
    let mut sink = StoreRollupSink::open(
        store_config(dir.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let seed = Ts(SYNTH_START + 2 * MINUTE);
    let mut inputs = DecisionInputs::new(seed, policy())?;
    for i in 0..3 {
        let at = Ts(SYNTH_START + i * MINUTE + 10 * Dur::SECOND.0);
        core.apply_input_observed(
            poll(Some(i as u64 + 1), Some(at), Ts(at.0 + 2 * Dur::SECOND.0))?,
            &mut sink,
            &mut inputs,
        )?;
    }
    assert_eq!(
        core.counters().trade_minutes,
        1,
        "first partial minute stays discarded"
    );
    assert_eq!(inputs.pending_count(), 1);
    let now = Ts(SYNTH_START + 3 * MINUTE + policy().mark_close_grace.0 + 3 * Dur::SECOND.0);
    core.apply_input_observed(poll(None, None, now)?, &mut sink, &mut inputs)?;
    core.evaluate_observed(now, &mut sink, &mut inputs)?;
    assert_eq!(core.counters().trade_minutes, 2);
    let limits = SnapshotLimits {
        max_entries: 1000,
        max_string_bytes: 100_000,
    };
    let saved = inputs.capture_snapshot_checked(now, limits)?;
    assert_eq!(saved.trade_minutes.len(), 2);
    assert_eq!(saved.trade_minutes[0].1.open_time, Ts(SYNTH_START + MINUTE));
    assert_eq!(
        saved.trade_minutes[0].1.available_at,
        Ts(SYNTH_START + 2 * MINUTE + 12 * Dur::SECOND.0)
    );
    assert_eq!(saved.trade_minutes[1].1.available_at, now);
    let cold = DecisionInputs::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&saved)?)?,
        now,
        seed,
        policy(),
        limits,
    )?;
    let cut = cold.prepare(now)?.ok_or("R9 cut")?;
    assert_eq!(
        crypto_runtime::decision_tape::encode_step(&cut)?,
        crypto_runtime::decision_tape::encode_step(
            &inputs.prepare(now)?.ok_or("original R9 cut")?
        )?
    );
    let decoded = crypto_runtime::decision_tape::decode_steps(
        &crypto_runtime::decision_tape::encode_step(&cut)?,
    )?;
    let config = kernel_config()?;
    let mut native = Kernel::create_owned(&config, sources()?, None)?;
    let mut restored = Kernel::create_owned(&config, sources()?, None)?;
    native.step(&cut.batch, &cut.payloads)?;
    restored.step(&decoded[0].batch, &decoded[0].payloads)?;
    let native_aux = native.capture_aux_snapshot(now)?;
    let cold_aux = restored.capture_aux_snapshot(now)?;
    assert_eq!(
        serde_json::to_vec(&native_aux)?,
        serde_json::to_vec(&cold_aux)?
    );
    let btc = cold_aux
        .symbols
        .iter()
        .find(|owner| owner.symbol == Symbol::BTC)
        .ok_or("BTC R9 owner")?;
    assert_eq!(btc.live_trades.rows.len(), 2);
    for entry in &btc.live_trades.rows {
        assert_eq!(entry.admitted_cut, now);
        assert_eq!(
            entry.event.envelope.received_at,
            entry.event.fact.available_at
        );
        let stats = entry.event.fact.stats.ok_or("accepted complete minute")?;
        assert_eq!(stats.taker_buy.0, 100_000_000);
        assert_eq!(stats.taker_sell.0, 0);
        assert_eq!(
            stats.agg_ids.ok_or("minute ids")?.first,
            if entry.event.fact.open_time == Ts(SYNTH_START + MINUTE) {
                2
            } else {
                3
            }
        );
    }
    let mut missing = saved;
    missing.trade_minutes.clear();
    assert!(
        DecisionInputs::restore_snapshot_checked(missing, now, seed, policy(), limits).is_err()
    );
    // An actual id hole resets the same builder. No native zero/gap replacement is invented.
    for (id, minute) in [(5, 4), (6, 5), (7, 6), (8, 7)] {
        let at = Ts(SYNTH_START + minute * MINUTE + 10 * Dur::SECOND.0);
        core.apply_input_observed(
            poll(Some(id), Some(at), Ts(at.0 + 2 * Dur::SECOND.0))?,
            &mut sink,
            &mut inputs,
        )?;
    }
    assert_eq!(core.counters().trade_gaps, 1);
    let end = Ts(SYNTH_START + 7 * MINUTE + 12 * Dur::SECOND.0);
    let after_gap = inputs.capture_snapshot_checked(end, limits)?;
    assert_eq!(after_gap.trade_minutes.len(), 3);
    assert_eq!(
        after_gap.trade_minutes[2].1.open_time,
        Ts(SYNTH_START + 6 * MINUTE)
    );
    assert!(!after_gap.trade_minutes.iter().any(|(_, fact)| {
        (SYNTH_START + 3 * MINUTE..SYNTH_START + 6 * MINUTE).contains(&fact.open_time.0)
    }));
    sink.close(end)?;
    Ok(())
}
