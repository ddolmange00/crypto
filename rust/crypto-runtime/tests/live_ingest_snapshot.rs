//! Isolated census hysteresis and dequeue cursor snapshots; no transport or operational store.
#![cfg(feature = "live")]
use crypto_domain::{
    capability::CapabilityState, num::Ts, snapshot::SnapshotLimits, symbol::Symbol,
};
use crypto_runtime::live::{
    census::{CapabilityCensus, CensusKey, CensusSource},
    endpoint::WsStreamKind,
    normalize::{IngestSequencer, ws::decode_ws_text},
    policy::LivePolicy,
};
type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 100,
        max_string_bytes: 1024,
    }
}
fn at(sec: i64) -> Ts {
    Ts(1_706_745_600_000_000 + sec * 1_000_000)
}
fn key() -> CensusKey {
    CensusKey {
        symbol: Symbol::BTC,
        source: CensusSource::Ws(WsStreamKind::MarkPrice1s),
    }
}
#[test]
fn census_json_preserves_recovery_origin_reconnect_and_next_transitions() -> Fallible<()> {
    let policy = LivePolicy::initial();
    let mut original = CapabilityCensus::new(policy.clone());
    original.record_gap(key(), at(0));
    for i in 1..=30 {
        original.record_frame(key(), at(i));
    }
    original.record_watch_started(key(), at(30));
    let dto = original.capture_snapshot()?;
    let mut restored = CapabilityCensus::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&dto)?)?,
        at(30),
        &policy,
        limits(),
    )?;
    for i in 31..=95 {
        assert_eq!(
            original.record_frame(key(), at(i)),
            restored.record_frame(key(), at(i))
        );
    }
    assert_eq!(original.state(key()), CapabilityState::Ready);
    assert_eq!(
        original.record_gap(key(), at(96)),
        restored.record_gap(key(), at(96))
    );
    assert_eq!(
        original.record_frame(key(), at(97)),
        restored.record_frame(key(), at(97))
    );
    assert_eq!(original.evaluate(at(400)), restored.evaluate(at(400)));
    assert_eq!(original.capture_snapshot()?, restored.capture_snapshot()?);
    let mut bad = dto.clone();
    bad.entries.push(bad.entries[0].clone());
    assert!(CapabilityCensus::restore_snapshot_checked(bad, at(30), &policy, limits()).is_err());
    let mut bad = dto.clone();
    bad.entries[0].last_frame_at = Some(at(31));
    assert!(CapabilityCensus::restore_snapshot_checked(bad, at(30), &policy, limits()).is_err());
    let mut bad = dto.clone();
    bad.entries[0].deliveries = 0;
    assert!(CapabilityCensus::restore_snapshot_checked(bad, at(30), &policy, limits()).is_err());
    let mut bad = dto.clone();
    bad.entries[0].recovering_since = None;
    assert!(CapabilityCensus::restore_snapshot_checked(bad, at(30), &policy, limits()).is_err());
    let mut bad = dto.clone();
    bad.entries[0].origin = CapabilityState::Ready;
    assert!(CapabilityCensus::restore_snapshot_checked(bad, at(30), &policy, limits()).is_err());
    let mut changed = policy.clone();
    changed.census.recover_hold.0 += 1;
    assert!(
        CapabilityCensus::restore_snapshot_checked(dto.clone(), at(30), &changed, limits())
            .is_err()
    );
    assert!(
        CapabilityCensus::restore_snapshot_checked(
            dto,
            at(30),
            &policy,
            SnapshotLimits {
                max_entries: 0,
                ..limits()
            }
        )
        .is_err()
    );
    Ok(())
}
fn frame() -> Fallible<crypto_runtime::live::normalize::DecodedFrame> {
    Ok(decode_ws_text(
        r#"{"stream":"btcusdt@bookTicker","data":{"e":"bookTicker","u":1,"E":1706745600000,"T":1706745600000,"s":"BTCUSDT","b":"100.10","B":"1.5","a":"100.20","A":"2.0"}}"#,
        at(1),
    )?)
}
#[test]
fn sequencer_json_preserves_next_identity_and_refuses_observed_or_exhausted_cursor() -> Fallible<()>
{
    let mut original = IngestSequencer::new();
    let first = original.assign(frame()?, CapabilityState::Ready);
    let dto = original.capture_snapshot();
    let mut restored = IngestSequencer::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&dto)?)?,
        first.event.envelope.ingest_seq,
        limits(),
    )?;
    let a = original.assign(frame()?, CapabilityState::Ready);
    let b = restored.assign(frame()?, CapabilityState::Ready);
    assert_eq!(a.event.envelope, b.event.envelope);
    assert_eq!(original.capture_snapshot(), restored.capture_snapshot());
    assert!(
        IngestSequencer::restore_snapshot_checked(dto.clone(), Some(dto.next), limits()).is_err()
    );
    let mut bad = dto.clone();
    bad.schema = "wrong".into();
    assert!(IngestSequencer::restore_snapshot_checked(bad, None, limits()).is_err());
    let mut edge = dto;
    edge.next = u64::MAX - 1;
    let mut owner = IngestSequencer::restore_snapshot_checked(edge, Some(u64::MAX - 2), limits())?;
    assert_eq!(
        owner
            .assign(frame()?, CapabilityState::Ready)
            .event
            .envelope
            .ingest_seq,
        Some(u64::MAX - 1)
    );
    assert_eq!(owner.peek_next(), u64::MAX);
    assert!(
        IngestSequencer::restore_snapshot_checked(
            owner.capture_snapshot(),
            Some(u64::MAX - 1),
            limits()
        )
        .is_err()
    );
    Ok(())
}
