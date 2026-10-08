//! A missing-input candidate consumes its original event; recovery is not a new market event.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;

#[test]
fn readiness_recovery_does_not_retry_consumed_touch_after_checkpoint_but_new_touch_can_create()
-> TestResult {
    let touch = TouchId(810);
    let mut book = ScenarioBook::create();
    let input_at = |at, touch, episode| -> Fallible<_> {
        btc_1h(
            vec![testing(touch, episode)?],
            vec![on_s(
                LevelEventKind::Touch,
                LsmRow::L02,
                episode,
                Some(touch),
                at,
            )?],
            at,
        )
    };
    let mut input = input_at(hour(1), touch, 1)?;
    input[0].caps.bars.remove(&Tf::D1);
    let first = run_step(&mut book, hour(1), &input, &Extras::default())?;
    assert!(first.revisions.is_empty());
    assert_eq!(first.funnel.len(), 2);
    assert!(
        first
            .funnel
            .iter()
            .all(|r| r.reason == WhyNot::NotReady(NotReadyCause::Bars(Tf::D1)))
    );
    let saved = book.capture_snapshot(hour(1))?;
    let mut restored = ScenarioBook::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&saved)?)?,
        hour(1),
        SnapshotLimits {
            max_entries: 4096,
            max_string_bytes: 65536,
        },
    )?;
    for owner in [&mut book, &mut restored] {
        // A later evaluation timestamp, recovered D1 and a new event key are insufficient:
        // the same market touch is still consumed and cannot acquire a new entry privilege.
        let retry = run_step(
            owner,
            hour(2),
            &input_at(hour(2), touch, 1)?,
            &Extras::default(),
        )?;
        assert!(retry.revisions.is_empty() && retry.funnel.is_empty());
        assert!(owner.read_open_card_ids().is_empty());
        let fresh = run_step(
            owner,
            hour(3),
            &input_at(hour(3), TouchId(811), 2)?,
            &Extras::default(),
        )?;
        assert!(fresh.revisions.iter().any(|r| r.card.kind == CardKind::SB));
    }
    assert_eq!(
        book.capture_snapshot(hour(3))?,
        restored.capture_snapshot(hour(3))?
    );
    Ok(())
}
