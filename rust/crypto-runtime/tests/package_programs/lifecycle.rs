//! Actual pinned invalidation and repricing on bounded ScenarioBook inputs.
use super::super::{Fallible, book_fixture, confirmed_h4};
use super::limits::{create, custom_registry_with_invalidation};
use book_fixture::{
    Extras, StfData, SymbolData, approaching, btc_1h, hour, policy, run_step_selected,
};
use crypto_domain::ids::canonical_digest;
use crypto_domain::scenario::{
    CardKind, EntryStage, RevisionCause, ScenarioLifecycle, ScenarioRevisionKind,
};
use crypto_domain::trend::Health;
use crypto_runtime::strategy_registry::{PackageRegistry, RegistryCardSelector};
use crypto_scenario::book::{FillFact, ScenarioBook, StepOutput};
use crypto_scenario::bundle::program::{FactIssue, Truth};
use std::collections::BTreeMap;

const INVALIDATE_BROKEN: &str =
    "{ fact = { health = { timeframe = \"H4\", value = \"BROKEN\" } } }";
const NEVER: &str = "{ fact = { always = false } }";

fn step(
    registry: &PackageRegistry,
    book: &mut ScenarioBook,
    at: i64,
    input: &[SymbolData],
    extras: &Extras,
) -> Fallible<StepOutput> {
    let caps = BTreeMap::new();
    let selector = RegistryCardSelector {
        current: registry,
        previous: registry,
        observed: &caps,
        previous_observed: &caps,
        barrier: hour(at),
        previous_barrier: None,
    };
    Ok(run_step_selected(
        book,
        hour(at),
        input,
        extras,
        &policy(),
        &[],
        &selector,
    )?)
}
/// The declared package `min_room_r` (e8) whose D-88 threshold for `initial`'s alignment is the
/// midpoint of the two cards' net rooms (`floor × row / row_NEUTRAL` = midpoint).
fn declared_floor_between(
    initial: &crypto_domain::scenario::ScenarioCard,
    repriced: &crypto_domain::scenario::ScenarioCard,
) -> Fallible<i64> {
    let mid = i128::from((initial.net_room_r.0 + repriced.net_room_r.0) / 2);
    let rows = book_fixture::policy().room_min_r;
    let row = i128::from(rows.read(initial.alignment).0);
    Ok(i64::try_from(mid * i128::from(rows.neutral.0) / row)?)
}

fn quiet(at: i64, health: Health) -> Fallible<Vec<SymbolData>> {
    let mut input = btc_1h(vec![approaching()], vec![], hour(at))?;
    let mut observed = confirmed_h4();
    // Synthetic state update becomes available now; it does not rewrite the earlier observation.
    observed.available_at = hour(at);
    observed.value.as_mut().ok_or("trend")?.health = health;
    input[0].trends = vec![observed];
    Ok(input)
}

#[test]
fn pinned_invalidation_emits_linked_terminal_revision_for_an_empty_card() -> Fallible<()> {
    let registry = custom_registry_with_invalidation(true, 24, "1.2", INVALIDATE_BROKEN)?;
    let mut book = ScenarioBook::create();
    let created = create(&registry, &mut book)?;
    let card = book_fixture::card_of(&created, CardKind::SB)?;
    let review = created.package_reviews.first().ok_or("initial review")?;
    assert!(review.allows_entry(&card, hour(1)));
    assert!(!review.allows_entry(&card, hour(2)));
    assert!(!review.allows_entry(&card, hour(0)));
    let input = quiet(2, Health::Broken)?;
    let out = step(&registry, &mut book, 2, &input, &Extras::default())?;
    let revision = out
        .revisions
        .iter()
        .find(|r| r.card.card_id == card.card_id)
        .ok_or("revision")?;
    assert_eq!(revision.revision.kind, ScenarioRevisionKind::Invalidated);
    assert_eq!(revision.card.lifecycle, ScenarioLifecycle::Invalidated);
    let record = out
        .package_reviews
        .iter()
        .find(|r| r.card_id == card.card_id)
        .ok_or("review")?;
    assert_eq!(record.assessment.invalidate.truth, Truth::True);
    assert!(!record.entry_allowed);
    assert_eq!(
        revision.revision.cause,
        RevisionCause::PackageEvaluation {
            at: hour(2),
            assessment_hash: canonical_digest("crypto.v3.PackageReviewRecord.v1", record)?,
        }
    );
    assert_eq!(revision.card.pin.package, card.pin.package);
    assert!(book.read_card(card.card_id)?.is_none());
    let same = step(&registry, &mut book, 2, &input, &Extras::default())?;
    assert!(same.package_reviews.is_empty() && same.revisions.is_empty());
    let bytes = serde_json::to_vec(record)?;
    assert_eq!(*record, serde_json::from_slice(&bytes)?);
    Ok(())
}

#[test]
fn unknown_invalidation_holds_entry_without_terminal_mutation_and_can_recover() -> Fallible<()> {
    let registry = custom_registry_with_invalidation(true, 24, "1.2", INVALIDATE_BROKEN)?;
    let mut book = ScenarioBook::create();
    let card = book_fixture::card_of(&create(&registry, &mut book)?, CardKind::SB)?;
    let mut input = quiet(2, Health::Healthy)?;
    input[0].trends[0].available_at = hour(3);
    let out = step(&registry, &mut book, 2, &input, &Extras::default())?;
    let review = out.package_reviews.first().ok_or("review")?;
    assert_eq!(review.assessment.invalidate.truth, Truth::Unknown);
    assert_eq!(
        review.assessment.invalidate.atoms[0].reading.issue,
        Some(FactIssue::Future)
    );
    assert!(!review.entry_allowed && !review.invalidation_latched);
    assert!(out.revisions.is_empty());
    assert_eq!(
        book.read_card(card.card_id)?.ok_or("held")?.card.lifecycle,
        ScenarioLifecycle::Armed
    );
    let out = step(
        &registry,
        &mut book,
        3,
        &quiet(3, Health::Healthy)?,
        &Extras::default(),
    )?;
    assert!(out.package_reviews[0].entry_allowed);
    assert!(!out.package_reviews[0].invalidation_latched);
    Ok(())
}

#[test]
fn filled_card_keeps_its_pin_geometry_and_stages_while_invalidation_stays_latched() -> Fallible<()>
{
    let registry = custom_registry_with_invalidation(true, 24, "1.2", INVALIDATE_BROKEN)?;
    let mut book = ScenarioBook::create();
    let mut input = btc_1h(
        vec![book_fixture::testing(book_fixture::TOUCH_A, 1)?],
        book_fixture::approach_and_touch(book_fixture::TOUCH_A, hour(1))?,
        hour(1),
    )?;
    input[0].trends = vec![confirmed_h4()];
    input[0].stfs[0].trend = Some(book_fixture::trend(
        crypto_domain::time::Tf::H1,
        crypto_domain::trend::MapBias::Up,
        crypto_domain::trend::MapBiasSource::D1,
        crypto_domain::trend::Direction::Up,
    ));
    let card = book_fixture::card_of(
        &step(&registry, &mut book, 1, &input, &Extras::default())?,
        CardKind::SB,
    )?;
    let extras = Extras {
        fills: vec![FillFact {
            card_id: card.card_id,
            stage: EntryStage::Scout,
            at: hour(2),
        }],
        ..Extras::default()
    };
    let out = step(&registry, &mut book, 2, &quiet(2, Health::Broken)?, &extras)?;
    assert!(out.revisions.is_empty() && out.signals.is_empty());
    let current = book
        .read_card(card.card_id)?
        .ok_or("filled card retained")?;
    assert_eq!(
        canonical_digest("test.card", current.card)?,
        canonical_digest("test.card", &card)?
    );
    assert!(current.filled.contains(&EntryStage::Scout));
    assert!(current.package_review.ok_or("review")?.invalidation_latched);
    assert!(!current.package_review.ok_or("review")?.entry_allowed);
    let out = step(
        &registry,
        &mut book,
        3,
        &quiet(3, Health::Healthy)?,
        &Extras::default(),
    )?;
    assert_eq!(
        out.package_reviews[0].assessment.invalidate.truth,
        Truth::False
    );
    assert!(out.package_reviews[0].invalidation_latched);
    assert!(!out.package_reviews[0].entry_allowed);
    assert_eq!(
        canonical_digest(
            "test.card",
            book.read_card(card.card_id)?.ok_or("still retained")?.card
        )?,
        canonical_digest("test.card", &card)?
    );
    Ok(())
}

#[test]
fn stricter_pinned_floor_rejects_approaching_reprice_that_common_policy_accepts() -> Fallible<()> {
    use book_fixture::{D, R, S, view, view_set_on};
    use crypto_domain::time::Tf;
    let common = custom_registry_with_invalidation(true, 24, "1.2", NEVER)?;
    let mut baseline = ScenarioBook::create();
    let initial = book_fixture::card_of(&create(&common, &mut baseline)?, CardKind::SB)?;
    let views = view_set_on(
        Tf::H1,
        hour(2),
        vec![
            view(D, 700, 750)?,
            view(S, 1000, 1050)?,
            view(R, 1300, 1350)?,
        ],
    )?;
    let input = vec![SymbolData::btc(vec![StfData::new(
        views,
        vec![approaching()],
        vec![],
    )])];
    let out = step(&common, &mut baseline, 2, &input, &Extras::default())?;
    let repriced = book_fixture::card_of(&out, CardKind::SB)?;
    assert_eq!(repriced.lifecycle, ScenarioLifecycle::Armed);
    assert!(initial.net_room_r > repriced.net_room_r);
    // D-88: the pinned floor scales by the card's alignment ratio; declare the floor whose
    // threshold sits between the two net rooms.
    let floor = declared_floor_between(&initial, &repriced)?;
    let text = format!("{}.{:08}", floor / 100_000_000, floor % 100_000_000);
    let strict = custom_registry_with_invalidation(true, 24, &text, NEVER)?;
    let mut book = ScenarioBook::create();
    let card = book_fixture::card_of(&create(&strict, &mut book)?, CardKind::SB)?;
    let out = step(&strict, &mut book, 2, &input, &Extras::default())?;
    let invalid = out
        .revisions
        .iter()
        .find(|r| r.card.card_id == card.card_id)
        .ok_or("invalidated")?;
    assert_eq!(invalid.revision.kind, ScenarioRevisionKind::Invalidated);
    assert_eq!(invalid.card.pin.package, card.pin.package);
    assert!(book.read_card(card.card_id)?.is_none());
    Ok(())
}

#[test]
fn missing_pinned_body_refuses_the_whole_book_step_without_committing_partial_changes()
-> Fallible<()> {
    let registry = custom_registry_with_invalidation(true, 24, "1.2", NEVER)?;
    let mut book = ScenarioBook::create();
    let card = book_fixture::card_of(&create(&registry, &mut book)?, CardKind::SB)?;
    let input = quiet(2, Health::Healthy)?;
    let result = run_step_selected(
        &mut book,
        hour(2),
        &input,
        &Extras::default(),
        &policy(),
        &[],
        &crypto_scenario::book::NoPackages,
    );
    assert!(result.is_err());
    assert_eq!(book.read_last_step(), Some(hour(1)));
    let current = book.read_card(card.card_id)?.ok_or("preserved")?;
    assert_eq!(
        canonical_digest("test.card", current.card)?,
        canonical_digest("test.card", &card)?
    );
    assert_eq!(current.package_review.ok_or("old review")?.at, hour(1));
    Ok(())
}

#[test]
fn filled_nearer_target_reprice_preserves_frozen_lines_and_leaves_room_to_stage_gate()
-> Fallible<()> {
    use book_fixture::{D, R, S, TOUCH_A, approach_and_touch, testing, trend, view, view_set_on};
    use crypto_domain::time::Tf;
    use crypto_domain::trend::{Direction, MapBias, MapBiasSource};
    fn bound(
        registry: &PackageRegistry,
        book: &mut ScenarioBook,
    ) -> Fallible<crypto_domain::scenario::ScenarioCard> {
        let mut input = btc_1h(
            vec![testing(TOUCH_A, 1)?],
            approach_and_touch(TOUCH_A, hour(1))?,
            hour(1),
        )?;
        input[0].trends = vec![confirmed_h4()];
        input[0].stfs[0].trend = Some(trend(Tf::H1, MapBias::Up, MapBiasSource::D1, Direction::Up));
        book_fixture::card_of(
            &step(registry, book, 1, &input, &Extras::default())?,
            CardKind::SB,
        )
    }
    let common = custom_registry_with_invalidation(true, 24, "1.2", NEVER)?;
    let mut baseline = ScenarioBook::create();
    let initial = bound(&common, &mut baseline)?;
    let views = view_set_on(
        Tf::H1,
        hour(2),
        vec![
            view(D, 700, 750)?,
            view(S, 1000, 1050)?,
            view(R, 1400, 1450)?,
            view(40, 1300, 1350)?,
        ],
    )?;
    let input = vec![SymbolData::btc(vec![StfData::new(
        views,
        vec![testing(TOUCH_A, 1)?],
        vec![],
    )])];
    let fill = |card_id| Extras {
        fills: vec![FillFact {
            card_id,
            stage: EntryStage::Scout,
            at: hour(2),
        }],
        ..Extras::default()
    };
    let out = step(&common, &mut baseline, 2, &input, &fill(initial.card_id))?;
    let repriced = book_fixture::card_of(&out, CardKind::SB)?;
    assert_eq!(repriced.lifecycle, ScenarioLifecycle::Armed);
    assert!(initial.net_room_r > repriced.net_room_r);
    // D-88: the pinned floor scales by the card's alignment ratio; declare the floor whose
    // threshold sits between the two net rooms.
    let floor = declared_floor_between(&initial, &repriced)?;
    let text = format!("{}.{:08}", floor / 100_000_000, floor % 100_000_000);
    let strict = custom_registry_with_invalidation(true, 24, &text, NEVER)?;
    let mut book = ScenarioBook::create();
    let card = bound(&strict, &mut book)?;
    let out = step(&strict, &mut book, 2, &input, &fill(card.card_id))?;
    let revised = book_fixture::card_of(&out, CardKind::SB)?;
    assert_eq!(revised.lifecycle, ScenarioLifecycle::Armed);
    assert_eq!(revised.net_room_r, repriced.net_room_r);
    assert_eq!(
        (revised.thesis_px, revised.emergency_px),
        (card.thesis_px, card.emergency_px)
    );
    assert_eq!(revised.pin, card.pin);
    assert_eq!(
        canonical_digest("test.geometry", &revised.pinned_geometry)?,
        canonical_digest("test.geometry", &card.pinned_geometry)?
    );
    let current = book
        .read_card(card.card_id)?
        .ok_or("filled card retained")?;
    assert!(current.filled.contains(&EntryStage::Scout));
    assert_eq!(
        current.gate.reading.verdict,
        crypto_scenario::risk_geometry::RoomVerdict::RoomFail
    );
    let review = current.package_review.ok_or("review")?;
    assert_eq!(review.assessment.invalidate.truth, Truth::False);
    // STRATEGY T66/T67: a revised filled card retains its pinned protection. Its package
    // invalidation review is not the actual-price room gate; every new stage must pass that
    // gate independently (entry_intent::t67_room_gate_failure_skips_the_stage_without_adjustment).
    assert!(!review.invalidation_latched && review.entry_allowed);
    assert!(review.allows_entry(&revised, hour(2)));
    assert!(revised.net_room_r.0 < floor);
    Ok(())
}
