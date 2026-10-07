use super::*;
type Fallible = Result<(), Box<dyn std::error::Error>>;
const START: Ts = Ts(1_704_067_200_000_000);

fn ohlc() -> MarkOhlc {
    MarkOhlc {
        open: Px(100),
        high: Px(110),
        low: Px(99),
        close: Px(105),
    }
}
fn fact(official_receipt: Ts) -> MarkFact {
    MarkFact {
        open_time: START,
        ws: Some(ohlc()),
        sampled: None,
        official: Some((ohlc(), official_receipt)),
        last: None,
    }
}
fn bytes(owner: &LiveMarks) -> Result<Vec<u8>, serde_json::Error> {
    serde_json::to_vec(&owner.capture_snapshot())
}

#[test]
fn recorded_conflicting_slot_and_original_official_receipt_refuse_without_mutation() -> Fallible {
    let receipt = START.checked_add(Dur::MINUTE)?.checked_add(Dur::SECOND)?;
    let mut native = LiveMarks::new(8, Dur::MINUTE);
    let original = fact(receipt);
    let prepared = native.prepare_recorded(&[(Symbol::BTC, original, receipt)], START, receipt)?;
    native.apply_recorded(prepared);
    let before = bytes(&native)?;
    for official_changed in [false, true] {
        let mut changed = original;
        if official_changed {
            changed.official = Some((ohlc(), receipt.checked_add(Dur::SECOND)?));
        } else {
            changed.ws = Some(MarkOhlc {
                close: Px(106),
                ..ohlc()
            });
        }
        let later = receipt.checked_add(Dur::SECOND.checked_mul(2)?)?;
        assert!(
            native
                .prepare_recorded(&[(Symbol::BTC, changed, later)], START, later)
                .is_err()
        );
        assert_eq!(bytes(&native)?, before);
    }
    Ok(())
}

#[test]
fn recorded_identical_and_subset_arrival_preserve_original_dependency_receipt() -> Fallible {
    let receipt = START.checked_add(Dur::MINUTE)?.checked_add(Dur::SECOND)?;
    let mut native = LiveMarks::new(8, Dur::MINUTE);
    let original = fact(receipt);
    let prepared = native.prepare_recorded(&[(Symbol::BTC, original, receipt)], START, receipt)?;
    native.apply_recorded(prepared);
    let before = bytes(&native)?;
    for incoming in [
        original,
        MarkFact {
            official: None,
            ..original
        },
    ] {
        let later = receipt.checked_add(Dur::SECOND.checked_mul(20)?)?;
        let prepared = native.prepare_recorded(&[(Symbol::BTC, incoming, later)], START, later)?;
        assert_eq!(bytes(&native)?, before, "preparation is read-only");
        native.apply_recorded(prepared);
        assert_eq!(native.minutes[&(Symbol::BTC, START)], (original, receipt));
        assert_eq!(bytes(&native)?, before);
    }
    Ok(())
}

#[test]
fn restored_open_prefix_is_interrupted_by_closed_proof_without_inventing_samples() -> Fallible {
    let mut native = LiveMarks::new(8, Dur::MINUTE);
    for (second, price) in [(10, 100), (20, 101)] {
        let at = START.checked_add(Dur::SECOND.checked_mul(second)?)?;
        assert!(
            native
                .observe_sample(Symbol::BTC, MarkSource::MarkWs, at, Px(price), at)?
                .is_none()
        );
    }
    let at = START.checked_add(Dur::SECOND.checked_mul(30)?)?;
    let budget = crypto_domain::snapshot::SnapshotLimits {
        max_entries: 100,
        max_string_bytes: 1000,
    };
    let dto = serde_json::from_slice(&bytes(&native)?)?;
    let mut restored = LiveMarks::restore_snapshot_checked(dto, at, 8, Dur::MINUTE, budget)?;
    let key = (Symbol::BTC, MarkSource::MarkWs);
    let original_last = restored.samples[&key].last;
    let receipt = START.checked_add(Dur::MINUTE)?.checked_add(Dur::SECOND)?;
    let sealed = MarkFact {
        official: None,
        ..fact(receipt)
    };
    let before = bytes(&restored)?;
    let prepared = restored.prepare_recorded(&[(Symbol::BTC, sealed, receipt)], START, receipt)?;
    assert_eq!(bytes(&restored)?, before);
    restored.apply_recorded(prepared);
    let raw = &restored.samples[&key];
    assert_eq!(raw.last, original_last);
    assert_eq!(raw.latest_receipt, None);
    assert_eq!(raw.finalized_through, None);
    let builder = raw.builder.capture_snapshot();
    assert!(builder.open.is_none());
    assert!(builder.last_emitted.is_none());
    assert!(builder.first_is_partial);
    assert_eq!(builder.dropped_partial, 1);
    assert_eq!(builder.dropped_late, 0);
    assert_eq!(builder.interrupted_through, Some(receipt));
    assert_eq!(restored.samples.len(), 1);
    assert_eq!(restored.reconciled_closed[&key], START);
    assert_eq!(restored.minutes[&(Symbol::BTC, START)], (sealed, receipt));
    let dto = serde_json::from_slice(&bytes(&restored)?)?;
    let roundtrip = LiveMarks::restore_snapshot_checked(dto, receipt, 8, Dur::MINUTE, budget)?;
    assert_eq!(bytes(&roundtrip)?, bytes(&restored)?);
    Ok(())
}
