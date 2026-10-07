//! Actual funding response admission retains its original receipt across checked restoration.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::decision_tape::{decode_steps, encode_step};
use crypto_runtime::live::recorder::inputs::DecisionInputsSnapshot;

fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 1000,
        max_string_bytes: 100_000,
    }
}

fn funding_poll(symbol: Symbol, settlement: Ts, receipt: Ts, rate: &str) -> Fallible<IngestInput> {
    let request = PublicRestRequest::funding_rate(symbol, 3)?;
    let body = json!([
        {"symbol":symbol.binance_um_code(),"fundingTime":(settlement.0 - 8 * Dur::HOUR.0)/1000,"fundingRate":"0.0001"},
        {"symbol":symbol.binance_um_code(),"fundingTime":settlement.0/1000,"fundingRate":rate}
    ]);
    Ok(IngestInput::RestPolled {
        endpoint: RestEndpoint::FundingRate,
        symbol,
        frames: decode_rest_body(&request, body.to_string().as_bytes(), receipt)?,
        trade_poll: None,
        at: receipt,
    })
}

fn funding_events(
    step: &crypto_runtime::replay::kernel_run::TapeStep,
) -> Vec<(
    &crypto_domain::envelope::EventEnvelope,
    crypto_runtime::kernel::event::FundingFact,
)> {
    step.batch
        .events
        .iter()
        .filter_map(|envelope| {
            if let EventPayload::Funding(fact) = &step.payloads[&envelope.event_id] {
                Some((envelope, *fact))
            } else {
                None
            }
        })
        .collect()
}

#[test]
fn delayed_preseed_funding_keeps_first_receipt_sequence_and_cut_identity_after_json() -> Fallible<()>
{
    let seed = Ts(SYNTH_START);
    let boundary = Ts(seed.0 + MINUTE);
    let receipt = Ts(boundary.0 + 2 * Dur::SECOND.0);
    let settlement = Ts(seed.0 - Dur::HOUR.0);
    let mut core = core();
    let mut inputs = DecisionInputs::new(seed, policy())?;
    // All five actual bar observations would close the barrier before the later rate receipt.
    for symbol in CORE_SYMBOLS {
        feed(
            &mut core,
            &mut inputs,
            rest_bar(symbol, seed, Ts(boundary.0 + Dur::SECOND.0), "101")?,
        )?;
    }
    feed(
        &mut core,
        &mut inputs,
        funding_poll(Symbol::BTC, settlement, receipt, "-0.000125")?,
    )?;
    let early = inputs
        .prepare(Ts(boundary.0 + Dur::SECOND.0))?
        .ok_or("complete CORE5 cut")?;
    assert!(
        funding_events(&early).is_empty(),
        "funding cannot enter a cut before receipt"
    );
    let snapshot = inputs.capture_snapshot_checked(receipt, limits())?;
    assert_eq!(
        snapshot.funding.len(),
        1,
        "oldest unproven interval owns no identity"
    );
    let stored = snapshot
        .pending
        .iter()
        .find(|p| matches!(p.body, EventPayload::Funding(_)))
        .ok_or("funding pending")?;
    assert!(stored.close < seed);
    assert_eq!(stored.envelope.received_at, receipt);
    assert_eq!(stored.envelope.source_event_time, Some(settlement));
    let sequence = stored.envelope.ingest_seq.ok_or("funding sequence")?;
    let mut restored = DecisionInputs::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&snapshot)?)?,
        receipt,
        seed,
        policy(),
        limits(),
    )?;
    // A genuine later REST retransmission gets new dequeue sequences but no new pending rate.
    feed(
        &mut core,
        &mut restored,
        funding_poll(Symbol::BTC, settlement, Ts(receipt.0 + 1_000), "-0.000125")?,
    )?;
    assert_eq!(
        serde_json::to_vec(&restored.capture_snapshot_checked(receipt, limits())?)?,
        serde_json::to_vec(&snapshot)?
    );
    let step = inputs.prepare(receipt)?.ok_or("rate cut")?;
    let resumed = restored.prepare(receipt)?.ok_or("restored rate cut")?;
    assert_eq!(encode_step(&step)?, encode_step(&resumed)?);
    let decoded = decode_steps(&encode_step(&resumed)?)?;
    let events = funding_events(&decoded[0]);
    assert_eq!(events.len(), 1);
    assert_eq!(events[0].0.ingest_seq, Some(sequence));
    assert_eq!(events[0].1.received_at, receipt);
    assert_eq!(events[0].1.interval, Dur(8 * Dur::HOUR.0));
    Ok(())
}

#[test]
fn funding_snapshot_refuses_missing_duplicate_conflicting_and_over_budget_identities()
-> Fallible<()> {
    let seed = Ts(SYNTH_START);
    let receipt = Ts(seed.0 + MINUTE + Dur::SECOND.0);
    let mut core = core();
    let mut inputs = DecisionInputs::new(seed, policy())?;
    feed(
        &mut core,
        &mut inputs,
        funding_poll(Symbol::BTC, seed, receipt, "0.0001")?,
    )?;
    let original = inputs.capture_snapshot_checked(receipt, limits())?;
    for case in 0..5 {
        let mut changed = original.clone();
        match case {
            0 => changed.funding.clear(),
            1 => changed.funding.push(changed.funding[0]),
            2 => changed.funding[0].1.rate.0 += 1,
            3 => changed.funding[0].1.received_at.0 += 1,
            _ => changed.schema = "crypto.v3.DecisionInputs.v2".into(),
        }
        assert!(
            DecisionInputs::restore_snapshot_checked(changed, receipt, seed, policy(), limits())
                .is_err(),
            "case {case}"
        );
    }
    assert!(
        inputs
            .capture_snapshot_checked(
                receipt,
                SnapshotLimits {
                    max_entries: 1,
                    ..limits()
                }
            )
            .is_err()
    );
    let mut missing = serde_json::to_value(&original)?;
    missing
        .as_object_mut()
        .ok_or("snapshot object")?
        .remove("funding");
    assert!(serde_json::from_value::<DecisionInputsSnapshot>(missing).is_err());
    assert_eq!(
        serde_json::to_vec(&inputs.capture_snapshot_checked(receipt, limits())?)?,
        serde_json::to_vec(&original)?
    );
    for altered in ["0.0002", "-0.0001"] {
        let mut branch = DecisionInputs::restore_snapshot_checked(
            original.clone(),
            receipt,
            seed,
            policy(),
            limits(),
        )?;
        let mut branch_core = core.clone();
        assert!(
            feed(
                &mut branch_core,
                &mut branch,
                funding_poll(Symbol::BTC, seed, Ts(receipt.0 + 1_000), altered)?
            )
            .is_err()
        );
        assert!(branch.prepare(Ts(receipt.0 + MINUTE)).is_err());
    }
    Ok(())
}

#[test]
fn committed_funding_identity_has_an_independent_finite_capacity() -> Fallible<()> {
    let seed = Ts(SYNTH_START);
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let mut bounded = policy();
    bounded.max_pending_events = 1;
    let mut session = DecisionSession::new(&mut kernel, seed, bounded)?;
    let mut core = core();
    let mut sink = AcceptCut::new()?;
    let first = Ts(seed.0 + MINUTE + 3 * Dur::SECOND.0);
    feed(
        &mut core,
        &mut session,
        funding_poll(Symbol::BTC, seed, first, "0.0001")?,
    )?;
    assert!(session.execute_ready(&mut core, &mut sink, first)?);
    assert_eq!(session.pending_count(), 0);
    // The pending queue is empty; the retained immutable key is what reaches this bound.
    assert!(
        feed(
            &mut core,
            &mut session,
            funding_poll(Symbol::ETH, seed, Ts(first.0 + Dur::SECOND.0), "0.0001")?
        )
        .is_err()
    );
    assert!(
        session
            .execute_ready(&mut core, &mut sink, Ts(first.0 + MINUTE))
            .is_err()
    );
    assert_eq!(decode_steps(&sink.records)?.len(), 1);
    Ok(())
}
