//! Native ready, pending request and restart transitions through exact owner JSON.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::live::books::LiveBooksSnapshot;
fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 1000,
        max_string_bytes: 10000,
    }
}
fn restore(books: &LiveBooks, cutoff: Ts) -> Fallible<LiveBooks> {
    Ok(LiveBooks::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&books.capture_snapshot())?)?,
        cutoff,
        policy(),
        limits(),
    )?)
}
fn bytes(books: &LiveBooks) -> Fallible<Vec<u8>> {
    Ok(serde_json::to_vec(&books.capture_snapshot())?)
}
fn facts(books: &mut LiveBooks, cutoff: Ts) -> Fallible<Vec<u8>> {
    Ok(serde_json::to_vec(&books.take_facts(cutoff))?)
}
#[test]
fn ready_unpublished_and_published_json_continue_same_facts_and_next_diff() -> Fallible<()> {
    for published in [false, true] {
        let mut original = if published {
            ready_published()?
        } else {
            ready_unpublished()?
        };
        let mut restored = restore(&original, at(20))?;
        assert_eq!(facts(&mut original, at(20))?, facts(&mut restored, at(20))?);
        for owner in [&mut original, &mut restored] {
            owner.apply_diff(1, &diff(102, 102, 101, 30, "8")?)?;
        }
        assert_eq!(facts(&mut original, at(40))?, facts(&mut restored, at(40))?);
        assert_eq!(bytes(&original)?, bytes(&restored)?);
    }
    Ok(())
}
#[test]
fn pending_request_delayed_reply_roundtrips_but_restart_requires_new_epoch() -> Fallible<()> {
    let mut original = LiveBooks::new(policy())?;
    assert!(original.begin_connection(1, [Symbol::BTC], at(0)));
    original.set_source_state(Symbol::BTC, S::Ready);
    original.take_facts(at(0));
    let old = one_request(&mut original, at(0))?;
    original.apply_diff(1, &diff(99, 101, 98, 2, "7")?)?;
    let mut restored = restore(&original, at(10))?;
    for owner in [&mut original, &mut restored] {
        owner.apply_snapshot(old, &snapshot(100, 1, 20)?)?;
    }
    assert_eq!(facts(&mut original, at(20))?, facts(&mut restored, at(20))?);
    assert_eq!(bytes(&original)?, bytes(&restored)?);
    restored.disconnect(1, at(21));
    assert!(restored.begin_connection(2, [Symbol::BTC], at(22)));
    let before = bytes(&restored)?;
    restored.apply_snapshot(old, &snapshot(100, 1, 23)?)?;
    assert_eq!(bytes(&restored)?, before);
    let new = one_request(&mut restored, at(22))?;
    assert!(new.request_id > old.request_id);
    assert_eq!(new.epoch, 2);
    restored.apply_diff(2, &diff(199, 201, 198, 24, "9")?)?;
    restored.apply_snapshot(new, &snapshot(200, 23, 30)?)?;
    let invalid = restored.take_facts(at(30));
    assert!(book_facts(&invalid).is_empty());
    let next = restored.take_facts(at(31));
    assert!(book_facts(&next)[0].baseline);
    assert_eq!(book_facts(&next)[0].update_id, 201);
    Ok(())
}
#[test]
fn recovered_gap_pending_invalidation_and_future_cooldown_are_exact() -> Fallible<()> {
    let mut native = ready_published()?;
    native.apply_diff(1, &diff(105, 105, 104, 30, "8")?)?;
    let request = one_request(&mut native, at(35))?;
    native.apply_diff(1, &diff(199, 201, 198, 40, "9")?)?;
    native.apply_snapshot(request, &snapshot(200, 39, 50)?)?;
    let mut restored = restore(&native, at(50))?;
    assert_eq!(facts(&mut native, at(50))?, facts(&mut restored, at(50))?);
    assert_eq!(facts(&mut native, at(51))?, facts(&mut restored, at(51))?);
    native.apply_diff(1, &diff(205, 205, 204, 60, "10")?)?;
    let request = one_request(&mut native, at(65))?;
    native.snapshot_failed(request, at(500));
    let mut restored = restore(&native, at(65))?;
    assert!(native.pending_requests(at(499)).is_empty());
    assert!(restored.pending_requests(at(499)).is_empty());
    assert_eq!(
        native.pending_requests(at(500)),
        restored.pending_requests(at(500))
    );
    assert_eq!(bytes(&native)?, bytes(&restored)?);
    Ok(())
}
#[test]
fn malformed_books_refuse_policy_slots_request_identity_pit_and_aggregate_budget() -> Fallible<()> {
    let native = ready_published()?;
    let dto = native.capture_snapshot();
    let mut changed = policy();
    changed.max_levels_per_side += 1;
    assert!(LiveBooks::restore_snapshot_checked(dto.clone(), at(20), changed, limits()).is_err());
    for case in 0..8 {
        let mut bad = dto.clone();
        match case {
            0 => bad.slots[1].symbol = Symbol::BTC,
            1 => bad.next_request_id = Some(0),
            2 => bad.slots[0].last_published = Some((u64::MAX, 101)),
            3 => bad.slots[0].state_at = at(21),
            4 => {
                bad.slots[0]
                    .book
                    .revision
                    .as_mut()
                    .ok_or("revision")?
                    .received_at = at(21)
            }
            5 => bad.slots[0].source_state = S::Missing,
            6 => bad.slots[0].last_capability = None,
            _ => bad.slots[0].last_published = Some((1, 999)),
        };
        assert!(
            LiveBooks::restore_snapshot_checked(bad, at(20), policy(), limits()).is_err(),
            "case {case}"
        );
    }
    let usage = dto.budget_usage()?;
    assert!(
        LiveBooks::restore_snapshot_checked(
            dto,
            at(20),
            policy(),
            SnapshotLimits {
                max_entries: usage.max_entries - 1,
                ..limits()
            }
        )
        .is_err()
    );
    let mut pending = LiveBooks::new(policy())?;
    pending.begin_connection(1, [Symbol::BTC], at(0));
    one_request(&mut pending, at(0))?;
    let dto = pending.capture_snapshot();
    for case in 0..2 {
        let mut bad: LiveBooksSnapshot = dto.clone();
        let (id, generation) = bad.slots[0].outstanding.ok_or("outstanding")?;
        if case == 0 {
            bad.slots[0].outstanding = Some((id, generation + 1));
        } else {
            bad.next_request_id = Some(id);
        }
        assert!(LiveBooks::restore_snapshot_checked(bad, at(0), policy(), limits()).is_err());
    }
    Ok(())
}
