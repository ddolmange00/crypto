use super::*;
use crate::kernel::event::{CapabilityFact, InboxAvailability};
use crypto_domain::authority::{OperatorCommand, OperatorCommandFields, OperatorCommandKind};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::snapshot::SnapshotLimits;
mod retention;

type Fallible<T = ()> = Result<T, Box<dyn std::error::Error>>;
const SEED: Ts = Ts(1_704_067_200_000_000);

fn policy() -> DecisionInputPolicy {
    let p = super::super::super::RecorderPolicy::initial();
    DecisionInputPolicy {
        barrier: BarrierPolicy::INITIAL,
        max_pending_events: 64,
        max_pending_bytes: 65536,
        retained_minutes: 16,
        official_mark_window: p.mark_official_window,
        mark_close_grace: p.rollup_close_grace,
    }
}
fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 128,
        max_string_bytes: 8192,
    }
}
fn command(seq: i64, at: Ts) -> Fallible<EventPayload> {
    Ok(EventPayload::Operator(OperatorCommand::try_from(
        OperatorCommandFields {
            seq,
            nonce: format!("original-local-{seq}"),
            command: OperatorCommandKind::KillClear,
            reason: "isolated pending authority".into(),
            requested_by: "native-control-test".into(),
            requested_at_us: at,
        },
    )?))
}
fn health(readable: bool) -> EventPayload {
    EventPayload::InboxAvailability(InboxAvailability {
        readable,
        reason: if readable {
            "inbox_readable"
        } else {
            "inbox_io"
        }
        .into(),
    })
}
fn storage(state: CapabilityState) -> EventPayload {
    EventPayload::Capability(CapabilityFact {
        capability: Capability::Storage,
        state,
    })
}

#[test]
fn control_flaps_and_repeated_storage_restore_original_pending_cut() -> Fallible {
    let mut left = DecisionInputs::new(SEED, policy())?;
    let mut seq = 1;
    for (seconds, body) in [
        (10, command(1, Ts(SEED.0 + 10 * Dur::SECOND.0))?),
        (11, health(false)),
        (12, health(true)),
        (13, health(false)),
        (14, storage(CapabilityState::Ready)),
        (15, storage(CapabilityState::Ready)),
        (16, storage(CapabilityState::Degraded)),
        (17, storage(CapabilityState::Ready)),
    ] {
        left.append_control(body, Ts(SEED.0 + seconds * Dur::SECOND.0), seq)?;
        seq += 1;
    }
    assert_eq!(left.pending_count(), 7);
    let at = Ts(SEED.0 + 20 * Dur::SECOND.0);
    let encoded = serde_json::to_vec(&left.capture_snapshot_checked(at, limits())?)?;
    let right = DecisionInputs::restore_snapshot_checked(
        serde_json::from_slice(&encoded)?,
        at,
        SEED,
        policy(),
        limits(),
    )?;
    assert_eq!(
        serde_json::to_vec(&right.capture_snapshot_checked(at, limits())?)?,
        encoded
    );
    assert!(left.prepare(at)?.is_none());
    let due = SEED
        .checked_add(Dur::MINUTE)?
        .checked_add(policy().barrier.barrier_timeout)?;
    let l = left.prepare(due)?.ok_or("left closed cut")?;
    let r = right.prepare(due)?.ok_or("restored closed cut")?;
    assert_eq!(
        crate::decision_tape::encode_step(&l)?,
        crate::decision_tape::encode_step(&r)?
    );
    assert_eq!(l.batch.events.len(), 7);
    assert_eq!(
        l.batch
            .events
            .iter()
            .filter(|e| e.available_at == Ts(SEED.0 + 13 * Dur::SECOND.0))
            .count(),
        1
    );
    Ok(())
}

#[test]
fn pending_command_identity_source_and_text_budget_refuse_without_consumption() -> Fallible {
    let mut inputs = DecisionInputs::new(SEED, policy())?;
    let at = Ts(SEED.0 + 10 * Dur::SECOND.0);
    let body = command(1, at)?;
    assert!(inputs.append_control(body.clone(), at, 1)?);
    assert!(!inputs.append_control(body, at, 2)?);
    let dto = inputs.capture_snapshot_checked(at, limits())?;
    let mut changed = dto.clone();
    changed.pending[0].envelope.source_event_time = Some(SEED);
    assert!(
        DecisionInputs::restore_snapshot_checked(changed, at, SEED, policy(), limits()).is_err()
    );
    let mut duplicate = dto.clone();
    let mut p = duplicate.pending[0].clone();
    let facts = EnvelopeFacts {
        venue: p.envelope.venue,
        symbol: None,
        source_event_time: p.envelope.source_event_time,
        available_at: at,
        ingest_seq: Some(3),
        provenance: p.envelope.provenance,
    };
    p.envelope = build_envelope(facts, &p.body)?;
    duplicate.pending.push(p);
    assert!(
        DecisionInputs::restore_snapshot_checked(duplicate, at, SEED, policy(), limits()).is_err()
    );
    let small = SnapshotLimits {
        max_string_bytes: dto.schema.len() + 1,
        ..limits()
    };
    assert!(
        DecisionInputs::restore_snapshot_checked(dto.clone(), at, SEED, policy(), small).is_err()
    );
    assert_eq!(
        serde_json::to_vec(&inputs.capture_snapshot_checked(at, limits())?)?,
        serde_json::to_vec(&dto)?
    );
    Ok(())
}

fn activation(at: Ts) -> crypto_domain::strategy_activation::PackageActivation {
    use crypto_domain::strategy::PackageKey;
    use crypto_domain::strategy_activation::{ACTIVATION_SCHEMA, ActivePackage, PackageActivation};
    PackageActivation {
        schema: ACTIVATION_SCHEMA.into(),
        command_id: "original-activation".into(),
        nonce: "original-activation-nonce".into(),
        requested_at: at,
        expected_generation: 9_007_199_254_740_993,
        expected_kill_epoch: 7,
        active: vec![ActivePackage {
            key: PackageKey {
                id: "original-package".into(),
                version: "1.0.0".into(),
            },
            content_hash: Digest32([1; 32]),
            ir_hash: Digest32([2; 32]),
            priority: -2,
            symbols: crypto_domain::symbol::CORE_SYMBOLS.into_iter().collect(),
            scenario_tfs: std::collections::BTreeSet::from([Tf::H1, Tf::H4]),
        }],
    }
}

#[test]
fn original_activation_pending_survives_checked_restore_and_closed_cut_once() -> Fallible {
    let mut inputs = DecisionInputs::new(SEED, policy())?;
    let at = Ts(SEED.0 + 10 * Dur::SECOND.0);
    let request = activation(at);
    assert!(inputs.append_package_activation(request.clone(), at, 1)?);
    assert!(!inputs.append_package_activation(request.clone(), at, 2)?);
    assert!(inputs.has_pending_activation(&request)?);
    let encoded = serde_json::to_vec(&inputs.capture_snapshot_checked(at, limits())?)?;
    let mut restored = DecisionInputs::restore_snapshot_checked(
        serde_json::from_slice(&encoded)?,
        at,
        SEED,
        policy(),
        limits(),
    )?;
    assert!(restored.has_pending_activation(&request)?);
    assert_eq!(
        serde_json::to_vec(&restored.capture_snapshot_checked(at, limits())?)?,
        encoded
    );
    let due = SEED
        .checked_add(Dur::MINUTE)?
        .checked_add(policy().barrier.barrier_timeout)?;
    let step = restored
        .prepare(due)?
        .ok_or("original activation closed cut")?;
    assert_eq!(step.batch.events.len(), 1);
    let envelope = &step.batch.events[0];
    assert_eq!(envelope.symbol, None);
    assert_eq!(envelope.ingest_seq, Some(1));
    assert_eq!(envelope.source_event_time, Some(request.requested_at));
    assert_eq!(envelope.received_at, at);
    assert_eq!(
        step.payloads.get(&envelope.event_id),
        Some(&EventPayload::PackageActivation(request.clone()))
    );
    restored.commit(&step)?;
    assert!(!restored.has_pending_activation(&request)?);
    assert_eq!(restored.pending_count(), 0);
    Ok(())
}

#[test]
fn activation_snapshot_counts_original_nested_scope_and_refuses_identity_time_tamper() -> Fallible {
    let mut inputs = DecisionInputs::new(SEED, policy())?;
    let at = Ts(SEED.0 + 10 * Dur::SECOND.0);
    let request = activation(at);
    assert!(inputs.append_package_activation(request.clone(), at, 1)?);
    let original = inputs.capture_snapshot_checked(at, limits())?;
    // One pending body, one package, five symbols and two original timeframe entries.
    assert!(
        DecisionInputs::restore_snapshot_checked(
            original.clone(),
            at,
            SEED,
            policy(),
            SnapshotLimits {
                max_entries: 8,
                ..limits()
            },
        )
        .is_err()
    );
    assert!(
        DecisionInputs::restore_snapshot_checked(
            original.clone(),
            at,
            SEED,
            policy(),
            SnapshotLimits {
                max_entries: 9,
                ..limits()
            },
        )
        .is_ok()
    );
    let mut changed = request.clone();
    changed.expected_generation += 1;
    assert!(
        inputs
            .append_package_activation(changed.clone(), at, 2)
            .is_err()
    );
    assert!(inputs.has_pending_activation(&changed).is_err());
    let mut future = request.clone();
    future.command_id = "future".into();
    future.nonce = "future".into();
    future.requested_at = at.checked_add(Dur::SECOND)?;
    assert!(inputs.append_package_activation(future, at, 2).is_err());
    for (symbol, source) in [(Some(Symbol::BTC), Some(at)), (None, Some(SEED))] {
        let mut tampered = original.clone();
        let pending = &mut tampered.pending[0];
        pending.envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol,
                source_event_time: source,
                available_at: at,
                ingest_seq: Some(1),
                provenance: Provenance::ADirect,
            },
            &pending.body,
        )?;
        assert!(
            DecisionInputs::restore_snapshot_checked(tampered, at, SEED, policy(), limits())
                .is_err()
        );
    }
    let mut duplicated = original.clone();
    let mut second = duplicated.pending[0].clone();
    second.envelope = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: None,
            source_event_time: Some(at),
            available_at: at,
            ingest_seq: Some(2),
            provenance: Provenance::ADirect,
        },
        &second.body,
    )?;
    duplicated.pending.push(second);
    assert!(
        DecisionInputs::restore_snapshot_checked(duplicated, at, SEED, policy(), limits()).is_err()
    );
    assert!(
        DecisionInputs::restore_snapshot_checked(
            original.clone(),
            at,
            SEED,
            policy(),
            SnapshotLimits {
                max_string_bytes: original.schema.len() + request.command_id.len(),
                ..limits()
            },
        )
        .is_err()
    );
    assert_eq!(
        serde_json::to_vec(&inputs.capture_snapshot_checked(at, limits())?)?,
        serde_json::to_vec(&original)?
    );
    Ok(())
}
