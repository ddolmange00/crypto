//! Actual public ratio decoder -> existing recorder join -> accepted row -> native Tape identity.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::time::Tf;
use crypto_runtime::decision_tape::{decode_steps, encode_step};

fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 1000,
        max_string_bytes: 100_000,
    }
}
fn ratio_poll(
    endpoint: RestEndpoint,
    snapshot: Ts,
    receipt: Ts,
    ratio: &str,
) -> Fallible<IngestInput> {
    let request = PublicRestRequest::futures_data_5m(endpoint, Symbol::BTC, 3)?;
    let rows = json!([{ "symbol":"BTCUSDT", "timestamp":snapshot.0/1000, "longShortRatio":ratio }]);
    Ok(IngestInput::RestPolled {
        endpoint,
        symbol: Symbol::BTC,
        frames: decode_rest_body(&request, rows.to_string().as_bytes(), receipt)?,
        trade_poll: None,
        at: receipt,
    })
}

#[test]
fn native_positioning_waits_for_both_partners_and_preserves_later_receipt_and_cut_after_json()
-> Fallible<()> {
    let seed = Ts(SYNTH_START);
    let snapshot = Tf::M5.bar_open(seed)?;
    let boundary = Ts(seed.0 + MINUTE);
    let first = Ts(boundary.0 + 2 * Dur::SECOND.0);
    let second = Ts(boundary.0 + Dur::SECOND.0);
    let mut core = core();
    let mut inputs = DecisionInputs::new(seed, policy())?;
    feed(
        &mut core,
        &mut inputs,
        ratio_poll(
            RestEndpoint::GlobalLongShortAccountRatio5m,
            snapshot,
            first,
            "3",
        )?,
    )?;
    assert_eq!(inputs.pending_count(), 0);
    // Dequeue completes the pair with an earlier receipt from a slower-delivered request.
    feed(
        &mut core,
        &mut inputs,
        ratio_poll(
            RestEndpoint::TopLongShortPositionRatio5m,
            snapshot,
            second,
            "1",
        )?,
    )?;
    assert_eq!(inputs.pending_count(), 1);
    let saved = inputs.capture_snapshot_checked(first, limits())?;
    let pending = &saved.pending[0];
    assert_eq!(pending.envelope.received_at, first);
    assert_eq!(pending.envelope.available_at, first);
    assert_eq!(pending.envelope.source_event_time, Some(snapshot));
    let sequence = pending.envelope.ingest_seq.ok_or("sequence")?;
    let restored = DecisionInputs::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&saved)?)?,
        first,
        seed,
        policy(),
        limits(),
    )?;
    let now = Ts(boundary.0 + 3 * Dur::SECOND.0);
    let actual = inputs.prepare(now)?.ok_or("native cut")?;
    let twin = restored.prepare(now)?.ok_or("restored native cut")?;
    assert_eq!(encode_step(&actual)?, encode_step(&twin)?);
    let decoded = decode_steps(&encode_step(&twin)?)?;
    let cut = &decoded[0];
    let envelope = &cut.batch.events[0];
    let EventPayload::Positioning(fact) = cut.payloads[&envelope.event_id] else {
        return Err("joined native payload".into());
    };
    assert_eq!(fact.crowd, crypto_domain::num::Rate(300_000_000));
    assert_eq!(fact.top, crypto_domain::num::Rate(100_000_000));
    assert_eq!(fact.received_at, first);
    assert_eq!(envelope.ingest_seq, Some(sequence));
    assert!(fact.validate(envelope, Ts(first.0 - 1)).is_err());
    Ok(())
}

#[test]
fn native_positioning_snapshot_refuses_missing_changed_duplicate_and_pre_receipt_owner()
-> Fallible<()> {
    let seed = Ts(SYNTH_START);
    let snapshot = Tf::M5.bar_open(seed)?;
    let at = Ts(seed.0 + MINUTE + 3 * Dur::SECOND.0);
    let mut core = core();
    let mut inputs = DecisionInputs::new(seed, policy())?;
    for (endpoint, ratio) in [
        (RestEndpoint::GlobalLongShortAccountRatio5m, "3"),
        (RestEndpoint::TopLongShortPositionRatio5m, "1"),
    ] {
        feed(
            &mut core,
            &mut inputs,
            ratio_poll(endpoint, snapshot, at, ratio)?,
        )?;
    }
    let saved = inputs.capture_snapshot_checked(at, limits())?;
    for damage in 0..4 {
        let mut changed = saved.clone();
        match damage {
            0 => changed.positioning.clear(),
            1 => changed.positioning[0].1.crowd.0 += 1,
            2 => changed.positioning.push(changed.positioning[0]),
            _ => changed.positioning[0].1.received_at.0 += 1,
        }
        assert!(
            DecisionInputs::restore_snapshot_checked(changed, at, seed, policy(), limits())
                .is_err()
        );
    }
    assert_eq!(
        serde_json::to_vec(&saved)?,
        serde_json::to_vec(&inputs.capture_snapshot_checked(at, limits())?)?
    );
    Ok(())
}
