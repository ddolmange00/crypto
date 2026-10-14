mod book_fixture;
use book_fixture::*;
use crypto_domain::level::{LevelEventKind, LsmRow};
use crypto_domain::num::Ts;
use crypto_domain::scenario::{CardKind, EntryStage, ScenarioLifecycle};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_scenario::book::{CardSignal, FillFact, ScenarioBook, StepOutput};

fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 4096,
        max_string_bytes: 65536,
    }
}
fn restored(book: &ScenarioBook, at: Ts) -> Fallible<ScenarioBook> {
    let snapshot = book.capture_snapshot(at)?;
    let result = ScenarioBook::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&snapshot)?)?,
        at,
        limits(),
    )?;
    assert_eq!(result.capture_snapshot(at)?, snapshot);
    Ok(result)
}
fn step_both(
    a: &mut ScenarioBook,
    b: &mut ScenarioBook,
    at: Ts,
    symbols: &[SymbolData],
    extras: &Extras,
) -> Fallible<StepOutput> {
    let expected = run_step(a, at, symbols, extras)?;
    let actual = run_step(b, at, symbols, extras)?;
    assert_eq!(format!("{actual:?}"), format!("{expected:?}"));
    assert_eq!(a.capture_snapshot(at)?, b.capture_snapshot(at)?);
    *b = restored(b, at)?;
    Ok(actual)
}

#[test]
fn restored_pair_keeps_touch_binding_branch_firing_and_event_idempotency() -> TestResult {
    let mut a = ScenarioBook::create();
    let at = hour(1);
    let out = run_step(
        &mut a,
        at,
        &btc_1h(vec![approaching()], vec![approach(at)?], at)?,
        &Extras::default(),
    )?;
    assert_eq!(out.revisions.len(), 2);
    let mut b = restored(&a, at)?;
    let at = hour(2);
    let touch = on_s(LevelEventKind::Touch, LsmRow::L02, 1, Some(TOUCH_A), at)?;
    step_both(
        &mut a,
        &mut b,
        at,
        &btc_1h(vec![testing(TOUCH_A, 1)?], vec![touch], at)?,
        &Extras::default(),
    )?;
    let at = hour(3);
    let held = on_s(LevelEventKind::LevelHeld, LsmRow::L06, 1, Some(TOUCH_A), at)?;
    let symbols = btc_1h(vec![testing(TOUCH_A, 1)?], vec![held], at)?;
    let out = step_both(&mut a, &mut b, at, &symbols, &Extras::default())?;
    assert_eq!(
        card_of(&out, CardKind::SB)?.lifecycle,
        ScenarioLifecycle::Triggered
    );
    assert_eq!(
        card_of(&out, CardKind::SX)?.lifecycle,
        ScenarioLifecycle::Invalidated
    );
    assert_eq!(b.capture_snapshot(at)?.firings.len(), 1);
    assert!(
        step_both(&mut a, &mut b, at, &symbols, &Extras::default())?
            .revisions
            .is_empty()
    );
    let at = hour(4);
    let duplicate = btc_1h(vec![testing(TOUCH_A, 1)?], vec![held], at)?;
    assert!(
        step_both(&mut a, &mut b, at, &duplicate, &Extras::default())?
            .revisions
            .is_empty()
    );
    Ok(())
}

#[test]
fn restored_filled_scout_signals_ttl_once_after_partner_has_expired() -> TestResult {
    let (mut a, sb, sx) = bound_pair()?;
    let mut b = restored(&a, hour(1))?;
    let fill = Extras {
        fills: vec![FillFact {
            card_id: sb.card_id,
            stage: EntryStage::Scout,
            at: hour(2),
        }],
        ..Extras::default()
    };
    let quiet = |at| btc_1h(vec![testing(TOUCH_A, 1)?], vec![], at);
    step_both(&mut a, &mut b, hour(2), &quiet(hour(2))?, &fill)?;
    // D-6 ⓑ: the first fill crosses the snapshot — restored after it, b counts from it too.
    let mut b = restored(&a, hour(2))?;
    let out = step_both(
        &mut a,
        &mut b,
        hour(25),
        &quiet(hour(25))?,
        &Extras::default(),
    )?;
    assert!(
        out.signals.is_empty(),
        "24 closes from the hour-2 fill end at hour 26"
    );
    assert!(b.read_card(sx.card_id)?.is_none());
    let out = step_both(
        &mut a,
        &mut b,
        hour(26),
        &quiet(hour(26))?,
        &Extras::default(),
    )?;
    assert_eq!(
        out.signals,
        vec![CardSignal::ScoutUnconfirmed {
            card_id: sb.card_id,
            decided_at: hour(26)
        }]
    );
    assert!(
        step_both(
            &mut a,
            &mut b,
            hour(27),
            &quiet(hour(27))?,
            &Extras::default()
        )?
        .signals
        .is_empty()
    );
    Ok(())
}

#[test]
fn malformed_owner_arithmetic_future_and_duplicate_history_are_refused() -> TestResult {
    let (book, _, _) = bound_pair()?;
    let at = hour(1);
    let source = book.capture_snapshot(at)?;
    restored(&book, at)?;
    let mut bad = Vec::new();
    let mut s = source.clone();
    s.cards[0].anchor.a_bits = f64::NAN.to_bits();
    bad.push(s);
    let mut s = source.clone();
    s.cards[0].gate.net_room_r = None;
    bad.push(s);
    let mut s = source.clone();
    s.cards[0].pair = Some(s.cards[0].card.card_id);
    bad.push(s);
    let mut s = source.clone();
    s.cards[0].created_by.track_id.0 += 1;
    bad.push(s);
    let mut s = source.clone();
    s.seen.push(s.seen[0]);
    bad.push(s);
    let mut s = source.clone();
    s.consumed[0].1[0].1 = hour(2);
    bad.push(s);
    let mut s = source.clone();
    s.cards[0].management_changed_at = Some(hour(2));
    bad.push(s);
    let mut s = source.clone();
    s.last_step = None;
    bad.push(s);
    use crypto_scenario::bundle::expression::ConditionRef;
    use crypto_scenario::bundle::program::{AtomEvaluation, AtomReading, AtomReference};
    let mut s = source.clone();
    s.cards[0]
        .package_review
        .as_mut()
        .ok_or("fixture review missing")?
        .assessment
        .invalidate
        .atoms = vec![AtomEvaluation {
        instruction: 0,
        reference: AtomReference::Condition(ConditionRef {
            recipe_id: "fixture".into(),
            condition_id: "x".repeat(limits().max_string_bytes + 1),
        }),
        reading: AtomReading::known(false, at),
    }];
    bad.push(s.clone());
    let atom = &mut s.cards[0]
        .package_review
        .as_mut()
        .ok_or("fixture review missing")?
        .assessment
        .invalidate
        .atoms[0];
    if let AtomReference::Condition(c) = &mut atom.reference {
        c.condition_id = "condition".into();
    }
    atom.reading = AtomReading::known(false, hour(2));
    bad.push(s);
    for s in bad {
        assert!(ScenarioBook::restore_snapshot_checked(s, at, limits()).is_err());
    }
    assert!(
        ScenarioBook::restore_snapshot_checked(
            source,
            at,
            SnapshotLimits {
                max_entries: 1,
                ..limits()
            }
        )
        .is_err()
    );
    Ok(())
}
