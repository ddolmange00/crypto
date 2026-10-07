//! Original public R1/R12/R13 decoders -> accepted rows -> exact typed source owners and Tape.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::kernel::event::LiquidationFact;
use crypto_runtime::live::hyperliquid::{HlInfoType, decode_asset_ctxs};

fn hl(at: Ts, oi: &str) -> Fallible<IngestInput> {
    let body = json!([{"universe":[{"name":"BTC","maxLeverage":40}]},[{"openInterest":oi}]]);
    Ok(IngestInput::HlPolled {
        kind: HlInfoType::MetaAndAssetCtxs,
        frames: decode_asset_ctxs(body.to_string().as_bytes(), at)?,
        at,
    })
}
#[test]
fn accepted_map_sources_preserve_original_sample_receipt_and_timer_publication_after_cold_json()
-> Fallible<()> {
    let origin = Ts(SYNTH_START);
    let seed = Ts(origin.0 + MINUTE);
    let boundary = Ts(seed.0 + MINUTE);
    let mut core = core();
    let mut inputs = DecisionInputs::new(seed, policy())?;
    feed(
        &mut core,
        &mut inputs,
        hl(Ts(origin.0 + 10 * Dur::SECOND.0), "100")?,
    )?;
    let sample = Ts(seed.0 + 10 * Dur::SECOND.0);
    feed(&mut core, &mut inputs, hl(sample, "110")?)?;
    let before_close = inputs.capture_snapshot_checked(
        sample,
        SnapshotLimits {
            max_entries: 1000,
            max_string_bytes: 100_000,
        },
    )?;
    assert!(
        before_close
            .liquidation
            .iter()
            .all(|(_, fact)| !matches!(fact,
                LiquidationFact::Hyperliquid { open_time, .. } if *open_time == seed)),
        "the current open R13 minute has no closed source fact; earlier closed minutes remain original"
    );
    let receipt = Ts(boundary.0 + Dur::SECOND.0);
    feed(
        &mut core,
        &mut inputs,
        rest_bar(Symbol::BTC, seed, receipt, "101")?,
    )?;
    let request =
        PublicRestRequest::futures_data_5m(RestEndpoint::OpenInterestHist5m, Symbol::BTC, 3)?;
    let oi_receipt = Ts(boundary.0 + 2 * Dur::SECOND.0);
    let body = json!([{"symbol":"BTCUSDT","timestamp":origin.0/1000,"sumOpenInterest":"1020","sumOpenInterestValue":"102000"}]);
    feed(
        &mut core,
        &mut inputs,
        IngestInput::RestPolled {
            endpoint: RestEndpoint::OpenInterestHist5m,
            symbol: Symbol::BTC,
            frames: decode_rest_body(&request, body.to_string().as_bytes(), oi_receipt)?,
            trade_poll: None,
            at: oi_receipt,
        },
    )?;
    let now = Ts(boundary.0 + policy().mark_close_grace.0 + 3 * Dur::SECOND.0);
    core.evaluate_observed(now, &mut Capture, &mut inputs)?;
    let limits = SnapshotLimits {
        max_entries: 1000,
        max_string_bytes: 100_000,
    };
    let saved = inputs.capture_snapshot_checked(now, limits)?;
    assert_eq!(
        saved
            .liquidation
            .iter()
            .filter(|(_, fact)| matches!(fact,
        LiquidationFact::Hyperliquid { open_time, .. } if *open_time == seed))
            .count(),
        1
    );
    assert_eq!(
        saved
            .liquidation
            .iter()
            .filter(|(_, fact)| matches!(fact, LiquidationFact::Minute { .. }))
            .count(),
        1
    );
    assert_eq!(
        saved
            .liquidation
            .iter()
            .filter(|(_, fact)| matches!(fact, LiquidationFact::OpenInterest { .. }))
            .count(),
        1
    );
    let fresh = DecisionInputs::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&saved)?)?,
        now,
        seed,
        policy(),
        limits,
    )?;
    let cut = fresh.prepare(now)?.ok_or("source cut")?;
    assert_eq!(
        crypto_runtime::decision_tape::encode_step(&cut)?,
        crypto_runtime::decision_tape::encode_step(&inputs.prepare(now)?.ok_or("original cut")?)?
    );
    let wire = crypto_runtime::decision_tape::encode_step(&cut)?;
    let decoded = crypto_runtime::decision_tape::decode_steps(&wire)?;
    let config = kernel_config()?;
    let mut native_kernel = Kernel::create_owned(&config, sources()?, None)?;
    let mut cold_kernel = Kernel::create_owned(&config, sources()?, None)?;
    let original = inputs.prepare(now)?.ok_or("original native input owner")?;
    native_kernel.step(&original.batch, &original.payloads)?;
    cold_kernel.step(&decoded[0].batch, &decoded[0].payloads)?;
    let native_tail = native_kernel.capture_aux_snapshot(now)?;
    let cold_tail = cold_kernel.capture_aux_snapshot(now)?;
    assert_eq!(
        serde_json::to_vec(&native_tail)?,
        serde_json::to_vec(&cold_tail)?
    );
    let btc = cold_tail
        .symbols
        .iter()
        .find(|owner| owner.symbol == Symbol::BTC)
        .ok_or("BTC owner")?;
    let r13 = btc
        .live_liquidation
        .rows
        .iter()
        .find(|row| {
            matches!(
                row.body,
                EventPayload::Liquidation(LiquidationFact::Hyperliquid { open_time, .. })
                    if open_time == seed
            )
        })
        .ok_or("consumed R13 timer fact")?;
    assert_eq!(r13.admitted_cut, now);
    assert_eq!(r13.envelope.received_at, sample);
    assert_eq!(r13.envelope.available_at, now);
    let mut sequences = BTreeSet::new();
    for envelope in &decoded[0].batch.events {
        assert!(sequences.insert(envelope.ingest_seq.ok_or("source sequence")?));
        if let EventPayload::Liquidation(fact) = decoded[0].payloads[&envelope.event_id] {
            fact.validate(envelope, now)?;
            match fact {
                LiquidationFact::Minute {
                    quote_volume,
                    taker_buy_quote,
                    received_at,
                    ..
                } => {
                    assert_eq!(quote_volume.0, 100 * 100_000_000);
                    assert_eq!(taker_buy_quote.0, 50 * 100_000_000);
                    assert_eq!(received_at, receipt);
                }
                LiquidationFact::OpenInterest { received_at, .. } => {
                    assert_eq!(received_at, oi_receipt)
                }
                LiquidationFact::Hyperliquid {
                    open_time,
                    sample_time,
                    available_at,
                    open_interest,
                    ..
                } => {
                    let (original_sample, publication, units) = if open_time == seed {
                        (sample, now, 110)
                    } else {
                        assert_eq!(open_time, origin);
                        (Ts(origin.0 + 10 * Dur::SECOND.0), sample, 100)
                    };
                    assert_eq!(sample_time, original_sample);
                    assert_eq!(envelope.received_at, original_sample);
                    assert_eq!(available_at, publication);
                    assert_eq!(open_interest.0, units * 100_000_000);
                }
            }
        }
    }
    let mut missing = saved;
    missing.liquidation.clear();
    assert!(
        DecisionInputs::restore_snapshot_checked(missing, now, seed, policy(), limits).is_err()
    );
    Ok(())
}

#[test]
fn already_received_r12_can_be_cold_snapshotted_before_its_economic_close_but_not_consumed()
-> Fallible<()> {
    let origin = Ts(SYNTH_START);
    let seed = Ts(origin.0 - MINUTE);
    let receipt = Ts(origin.0 + 30 * Dur::SECOND.0);
    let mut core = core();
    let mut inputs = DecisionInputs::new(seed, policy())?;
    let request =
        PublicRestRequest::futures_data_5m(RestEndpoint::OpenInterestHist5m, Symbol::BTC, 3)?;
    let body = json!([{"symbol":"BTCUSDT","timestamp":origin.0/1000,"sumOpenInterest":"1020","sumOpenInterestValue":"102000"}]);
    feed(
        &mut core,
        &mut inputs,
        IngestInput::RestPolled {
            endpoint: RestEndpoint::OpenInterestHist5m,
            symbol: Symbol::BTC,
            frames: decode_rest_body(&request, body.to_string().as_bytes(), receipt)?,
            trade_poll: None,
            at: receipt,
        },
    )?;
    let limits = SnapshotLimits {
        max_entries: 1000,
        max_string_bytes: 100_000,
    };
    let saved = inputs.capture_snapshot_checked(receipt, limits)?;
    assert_eq!(saved.pending[0].envelope.received_at, receipt);
    assert_eq!(
        saved.pending[0].envelope.available_at,
        Ts(origin.0 + MINUTE)
    );
    let restored = DecisionInputs::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&saved)?)?,
        receipt,
        seed,
        policy(),
        limits,
    )?;
    assert!(
        restored
            .prepare(receipt)?
            .ok_or("old closed cut")?
            .batch
            .events
            .is_empty()
    );
    assert_eq!(restored.pending_count(), 1);
    Ok(())
}
