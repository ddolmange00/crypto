//! Actual common hits -> full recipe attributes/sequence/reset -> owner-bound entry program.
mod trigger_fixture;
use crypto_domain::bar::{BarRef, BarRefFields};
use crypto_domain::ids::{EpisodeId, RecipeId, TouchId};
use crypto_domain::level::{LevelEvent, LevelEventKind, LsmRow};
use crypto_domain::scenario::{CardVariant, EntryStage, ScenarioLifecycle};
use crypto_domain::strategy::AvailablePrimitives;
use crypto_domain::time::Tf;
use crypto_domain::trigger::PriceBasis;
use crypto_scenario::bundle::conditions::EntryConditionFrame;
use crypto_scenario::bundle::entry::{
    evaluate_entry_program, evaluate_entry_program_from_creation,
};
use crypto_scenario::bundle::expression::{Expression, Fact};
use crypto_scenario::bundle::program::{FactIssue, Truth};
use crypto_scenario::bundle::source::BundleDeclaration;
use crypto_scenario::bundle::{CompiledBundle, compile_bundle};
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::recipe::package::{
    AvailableAt, ConditionAnchor, ConditionTf, Confirmation, EventDirection, ResetCondition,
};
use crypto_scenario::recipe::{CampaignCommonBounds, RecipeCatalog, compile_package};
use crypto_scenario::trigger::TriggerLedger;
use trigger_fixture::*;

fn bundle(change: impl FnOnce(&mut BundleDeclaration)) -> Fallible<CompiledBundle> {
    let mut catalog = RecipeCatalog::default();
    catalog.insert(compile_package(include_str!(
        "../../../strategies/packages/A/1.0.0/strategy.toml"
    ))?)?;
    let table: toml::Table =
        include_str!("../../../strategies/packages/REFERENCE_A/0.31.0/bundle.toml").parse()?;
    let mut declaration: BundleDeclaration = serde_json::from_value(serde_json::to_value(table)?)?;
    change(&mut declaration);
    Ok(compile_bundle(
        &toml::to_string(&declaration)?,
        &catalog,
        &AvailablePrimitives::v3_initial("crypto-runtime.kernel.v39"),
        &CampaignCommonBounds::INITIAL,
        &ScenarioPolicy::v3_initial(),
    )?)
}

fn touch() -> Fallible<LevelEvent> {
    let mut fields = level_event(LevelEventKind::LevelHeld, 0)?.into_fields();
    fields.kind = LevelEventKind::Touch;
    fields.lsm_row = LsmRow::L02;
    fields.held_shape = None;
    fields.bar_ref = BarRef::try_from(BarRefFields {
        symbol: fields.bar_ref.symbol,
        tf: Tf::M1,
        open_time: at(60),
        close_time: at(61),
    })?;
    fields.available_at = at(61);
    Ok(LevelEvent::try_from(fields)?)
}

fn approach() -> Fallible<LevelEvent> {
    let mut fields = touch()?.into_fields();
    fields.kind = LevelEventKind::LevelApproach;
    fields.lsm_row = LsmRow::L01;
    fields.episode_id = EpisodeId(0);
    fields.touch_id = None;
    fields.bar_ref = BarRef::try_from(BarRefFields {
        symbol: fields.bar_ref.symbol,
        tf: Tf::M1,
        open_time: at(59),
        close_time: at(60),
    })?;
    fields.available_at = at(60);
    Ok(LevelEvent::try_from(fields)?)
}

#[test]
fn actual_common_hit_needs_recipe_prerequisite_and_bundle_permission() -> TestResult {
    let mut ctx = card(CardVariant::SbR)?;
    ctx.recipe_id = RecipeId("A".into());
    let hit = sb_scout_hit(&ctx)?;
    let ledger = TriggerLedger::default();
    let history = [touch()?, approach()?];
    for (permission, expected) in [(true, true), (false, false)] {
        let body = bundle(|d| d.entry.stages[0].when = Expression::Fact(Fact::Always(permission)))?;
        let frame = EntryConditionFrame {
            card: &ctx,
            card_created_at: at(0),
            hit: &hit,
            level_events: &history,
            triggered_by: None,
            decision_at: at(70),
            ledger: &ledger,
        };
        let evaluated = evaluate_entry_program(body.ir(), &frame, |fact| match fact {
            Fact::Always(value) => {
                crypto_scenario::bundle::program::AtomReading::known(*value, at(70))
            }
            _ => crypto_scenario::bundle::program::AtomReading::unknown(FactIssue::Missing),
        })?;
        assert_eq!(evaluated.recipe_truth, Truth::True);
        assert_eq!(evaluated.setup.reading.truth, Truth::True);
        assert_eq!(evaluated.eligible, expected);
        assert_eq!(
            evaluated
                .conditions
                .iter()
                .find(|c| c.condition_id == "scout_reject_5m")
                .ok_or("condition receipt")?
                .sequence,
            vec![history[0].idempotency_key()]
        );
        let gap = EntryConditionFrame {
            level_events: &[],
            ..frame
        };
        assert_eq!(
            evaluate_entry_program(body.ir(), &gap, |_| {
                crypto_scenario::bundle::program::AtomReading::known(true, at(70))
            })?
            .recipe_truth,
            Truth::Unknown
        );
    }
    Ok(())
}

#[test]
fn time_and_all_condition_axes_are_checked_before_truth() -> TestResult {
    let body = bundle(|_| {})?;
    let mut ctx = card(CardVariant::SbR)?;
    ctx.recipe_id = RecipeId("A".into());
    let hit = sb_scout_hit(&ctx)?;
    let history = [touch()?];
    let ledger = TriggerLedger::default();
    let frame = EntryConditionFrame {
        card: &ctx,
        card_created_at: at(0),
        hit: &hit,
        level_events: &history,
        triggered_by: None,
        decision_at: at(70),
        ledger: &ledger,
    };
    let source = &body
        .ir()
        .conditions
        .iter()
        .find(|c| c.condition.id == "scout_reject_5m")
        .ok_or("condition")?
        .condition;
    assert_eq!(frame.evaluate(source).reading.truth, Truth::True);
    let mut changed = source.clone();
    changed.timeframe = ConditionTf::M1;
    assert_eq!(frame.evaluate(&changed).reading.truth, Truth::False);
    for mutate in [
        |c: &mut crypto_scenario::recipe::package::Condition| {
            c.anchor = ConditionAnchor::TargetZone
        },
        |c: &mut crypto_scenario::recipe::package::Condition| {
            c.direction = EventDirection::AgainstCard
        },
        |c: &mut crypto_scenario::recipe::package::Condition| c.price_basis = PriceBasis::Mark,
        |c: &mut crypto_scenario::recipe::package::Condition| {
            c.confirmation = Confirmation::IntrabarRange
        },
        |c: &mut crypto_scenario::recipe::package::Condition| {
            c.available_at = AvailableAt::LevelEvent
        },
    ] {
        let mut changed = source.clone();
        mutate(&mut changed);
        let reading = frame.evaluate(&changed).reading;
        assert_eq!(reading.truth, Truth::Unknown);
        assert_eq!(reading.issue, Some(FactIssue::Unsupported));
    }
    for (at, issue) in [(at(69), FactIssue::Future), (at(85), FactIssue::Expired)] {
        assert_eq!(
            EntryConditionFrame {
                decision_at: at,
                ..frame
            }
            .evaluate(source)
            .reading
            .issue,
            Some(issue)
        );
    }
    Ok(())
}

#[test]
fn ordered_prerequisites_reject_other_tracks_episodes_future_and_self_reuse() -> TestResult {
    let body = bundle(|_| {})?;
    let mut ctx = card(CardVariant::SbR)?;
    ctx.recipe_id = RecipeId("A".into());
    let hit = sb_scout_hit(&ctx)?;
    let ledger = TriggerLedger::default();
    let condition = &body
        .ir()
        .conditions
        .iter()
        .find(|c| c.condition.id == "scout_reject_5m")
        .ok_or("condition")?
        .condition;
    for mutate in [
        |e: &mut crypto_domain::level::LevelEventFields| e.track_id.0 += 1,
        |e: &mut crypto_domain::level::LevelEventFields| e.episode_id.0 += 1,
        |e: &mut crypto_domain::level::LevelEventFields| e.available_at = at(71),
        |e: &mut crypto_domain::level::LevelEventFields| e.available_at = at(70),
    ] {
        let mut fields = touch()?.into_fields();
        mutate(&mut fields);
        let history = [LevelEvent::try_from(fields)?];
        let frame = EntryConditionFrame {
            card: &ctx,
            card_created_at: at(0),
            hit: &hit,
            level_events: &history,
            triggered_by: None,
            decision_at: at(70),
            ledger: &ledger,
        };
        assert_eq!(frame.evaluate(condition).reading.truth, Truth::Unknown);
    }
    let history = [touch()?];
    let frame = EntryConditionFrame {
        card: &ctx,
        card_created_at: at(0),
        hit: &hit,
        level_events: &history,
        triggered_by: None,
        decision_at: at(70),
        ledger: &ledger,
    };
    let mut repeated = condition.clone();
    repeated
        .required_sequence
        .push(repeated.required_sequence[0]);
    assert_eq!(frame.evaluate(&repeated).reading.truth, Truth::Unknown);
    Ok(())
}

#[test]
fn reset_epoch_changes_key_without_erasing_consumption_and_old_ledger_decodes() -> TestResult {
    let body = bundle(|_| {})?;
    let mut ctx = card(CardVariant::SbR)?;
    ctx.recipe_id = RecipeId("A".into());
    let hit = sb_scout_hit(&ctx)?;
    let history = [touch()?];
    let source = &body
        .ir()
        .conditions
        .iter()
        .find(|c| c.condition.id == "scout_reject_5m")
        .ok_or("condition")?
        .condition;
    for reset in [
        ResetCondition::NewEpisode,
        ResetCondition::NewTouch,
        ResetCondition::NextStfClose,
        ResetCondition::CampaignClose,
    ] {
        let mut condition = source.clone();
        condition.required_sequence.clear();
        condition.reset_condition = reset;
        let mut ledger = TriggerLedger::default();
        let frame = EntryConditionFrame {
            card: &ctx,
            card_created_at: at(0),
            hit: &hit,
            level_events: &history,
            triggered_by: None,
            decision_at: at(70),
            ledger: &ledger,
        };
        let first = frame.evaluate(&condition).consume_key.ok_or("key")?;
        assert!(ledger.record_condition_consumption(first));
        assert!(!ledger.record_condition_consumption(first));
        let frame = EntryConditionFrame {
            card: &ctx,
            card_created_at: at(0),
            hit: &hit,
            level_events: &history,
            triggered_by: None,
            decision_at: at(70),
            ledger: &ledger,
        };
        assert_eq!(frame.evaluate(&condition).reading.truth, Truth::False);
        let mut next_ctx = ctx.clone();
        let mut next_hit = hit.clone();
        match reset {
            ResetCondition::NewEpisode => next_ctx.episode_id = EpisodeId(ctx.episode_id.0 + 1),
            ResetCondition::NewTouch => next_ctx.touch_id = Some(TouchId(99)),
            ResetCondition::CampaignClose => {
                next_ctx.card_id.0 += 1;
                let mut f = hit.event.clone().into_fields();
                f.card_id = next_ctx.card_id;
                next_hit.event = crypto_domain::trigger::TriggerEvent::try_from(f)?;
            }
            ResetCondition::NextStfClose => {
                let mut f = hit.event.clone().into_fields();
                f.available_at = at(130);
                next_hit.event = crypto_domain::trigger::TriggerEvent::try_from(f)?;
                next_hit.valid_until = Some(at(145));
            }
        }
        let next = EntryConditionFrame {
            card: &next_ctx,
            hit: &next_hit,
            decision_at: next_hit.event.available_at,
            ..frame
        }
        .evaluate(&condition);
        assert_eq!(next.reading.truth, Truth::True);
        assert_ne!(next.consume_key, Some(first));
        assert!(ledger.is_condition_consumed(&first));
        assert_eq!(
            serde_json::from_slice::<TriggerLedger>(&serde_json::to_vec(&ledger)?)?,
            ledger
        );
    }
    let legacy: TriggerLedger = serde_json::from_str(r#"{"consumed":[],"scouts":[]}"#)?;
    assert_eq!(legacy, TriggerLedger::default());
    Ok(())
}

#[test]
fn confirmation_and_conviction_consume_their_actual_sources_and_owner_programs() -> TestResult {
    let body = bundle(|_| {})?;
    let mut ctx = card(CardVariant::SbR)?;
    ctx.recipe_id = RecipeId("A".into());
    ctx.lifecycle = ScenarioLifecycle::Triggered;
    let held = level_event(LevelEventKind::LevelHeld, 60)?;
    let confirmed = expect_hit(qualify(&ctx, EntryStage::Confirmation, &with_event(&held)))?;
    let history = [approach()?, touch()?];
    let ledger = TriggerLedger::default();
    let frame = EntryConditionFrame {
        card: &ctx,
        card_created_at: at(0),
        hit: &confirmed,
        level_events: &history,
        triggered_by: Some(&held),
        decision_at: at(120),
        ledger: &ledger,
    };
    let evaluate = |frame: &EntryConditionFrame<'_>| {
        evaluate_entry_program(body.ir(), frame, |_| {
            crypto_scenario::bundle::program::AtomReading::known(true, frame.decision_at)
        })
    };
    assert!(evaluate(&frame)?.eligible);
    let missing = EntryConditionFrame {
        triggered_by: None,
        ..frame
    };
    assert_eq!(evaluate(&missing)?.recipe_truth, Truth::Unknown);
    ctx.triggered_at = Some(at(360));
    let bars = conviction_stf_bars()?;
    let mut trigger_feed = feed(ready(&[]), ready(&[]), ready(&[]));
    trigger_feed.stf = ready(&bars);
    let conviction = expect_hit(qualify(
        &ctx,
        EntryStage::Conviction,
        &inputs(at(480), trigger_feed),
    ))?;
    let frame = EntryConditionFrame {
        card: &ctx,
        card_created_at: at(0),
        hit: &conviction,
        level_events: &history,
        triggered_by: Some(&held),
        decision_at: at(480),
        ledger: &ledger,
    };
    let result = evaluate(&frame)?;
    assert!(result.eligible);
    assert_eq!(result.conditions.len(), 1);
    assert_eq!(result.program.truth, Truth::True);
    assert_eq!(result.conditions[0].condition_id, "swing_k_trail");
    Ok(())
}

#[test]
fn missing_setup_or_ambiguous_history_is_not_permission_under_negation() -> TestResult {
    let body = bundle(|d| {
        d.entry.stages[0].when = Expression::Not(Box::new(Expression::Condition(
            crypto_scenario::bundle::expression::ConditionRef {
                recipe_id: "A".into(),
                condition_id: "scout_reject_5m".into(),
            },
        )))
    })?;
    let mut ctx = card(CardVariant::SbR)?;
    ctx.recipe_id = RecipeId("A".into());
    let hit = sb_scout_hit(&ctx)?;
    let ledger = TriggerLedger::default();
    // A TOUCH proves the approach (E-2), so the setup goes missing through its phase instead:
    // L03 opens BROKEN_PROV, outside A's APPROACHING · TESTING. The condition still sees a TOUCH.
    let mut broken = touch()?.into_fields();
    broken.lsm_row = LsmRow::L03;
    let history = [LevelEvent::try_from(broken)?];
    let frame = EntryConditionFrame {
        card: &ctx,
        card_created_at: at(0),
        hit: &hit,
        level_events: &history,
        triggered_by: None,
        decision_at: at(70),
        ledger: &ledger,
    };
    let result = evaluate_entry_program(body.ir(), &frame, |_| {
        crypto_scenario::bundle::program::AtomReading::known(true, at(70))
    })?;
    assert_eq!(result.recipe_truth, Truth::True);
    assert_eq!(result.setup.reading.truth, Truth::Unknown);
    assert!(!result.eligible);
    let empty = EntryConditionFrame {
        level_events: &[],
        ..frame
    };
    let result = evaluate_entry_program(body.ir(), &empty, |_| {
        crypto_scenario::bundle::program::AtomReading::known(true, at(70))
    })?;
    assert_eq!(result.program.truth, Truth::Unknown);
    assert!(!result.eligible);
    let mut changed = touch()?.into_fields();
    changed.available_at = at(62);
    let duplicate = [touch()?, LevelEvent::try_from(changed)?, approach()?];
    let ambiguous = EntryConditionFrame {
        level_events: &duplicate,
        ..frame
    };
    let result = evaluate_entry_program(body.ir(), &ambiguous, |_| {
        crypto_scenario::bundle::program::AtomReading::known(true, at(70))
    })?;
    assert_eq!(
        result
            .conditions
            .iter()
            .find(|c| c.condition_id == "scout_reject_5m")
            .ok_or("receipt")?
            .reading
            .issue,
        Some(FactIssue::Ambiguous)
    );
    assert!(!result.eligible);
    Ok(())
}

/// 2026-10-14 pre-shadow review E-2: the track's first card already left (TTL, close, pair
/// invalidation) and a new card is created at the L16 retest TOUCH. Its lifetime holds no
/// LEVEL_APPROACH and, before the fix, L16 mapped to no phase, so the setup stayed Unknown and the
/// card could never enter. The TOUCH proves the approach and L16 opens a TESTING episode.
#[test]
fn retest_touch_card_has_its_setup_without_an_approach_of_its_own() -> TestResult {
    let body = bundle(|_| {})?;
    let mut ctx = card(CardVariant::SbR)?;
    ctx.recipe_id = RecipeId("A".into());
    let hit = sb_scout_hit(&ctx)?;
    let ledger = TriggerLedger::default();
    let mut retest = touch()?.into_fields();
    retest.lsm_row = LsmRow::L16;
    retest.retest = true;
    let history = [LevelEvent::try_from(retest)?];
    let created = history[0].available_at;
    let frame = EntryConditionFrame {
        card: &ctx,
        card_created_at: created,
        hit: &hit,
        level_events: &history,
        triggered_by: None,
        decision_at: at(70),
        ledger: &ledger,
    };
    let result = evaluate_entry_program_from_creation(
        body.ir(),
        &frame,
        Some(history[0].idempotency_key()),
        |_| crypto_scenario::bundle::program::AtomReading::known(true, at(70)),
    )?;
    assert_eq!(result.setup.reading.truth, Truth::True);
    assert_eq!(result.setup.sequence, vec![history[0].idempotency_key()]);
    assert_eq!(result.setup.phase, Some(history[0].idempotency_key()));
    assert_eq!(result.recipe_truth, Truth::True);
    // An approach inside the lifetime is still preferred as the setup evidence.
    let with_approach = [history[0], {
        let mut fields = approach()?.into_fields();
        fields.episode_id = history[0].episode_id;
        fields.available_at = created;
        fields.bar_ref = history[0].bar_ref;
        LevelEvent::try_from(fields)?
    }];
    let result = evaluate_entry_program_from_creation(
        body.ir(),
        &EntryConditionFrame {
            level_events: &with_approach,
            ..frame
        },
        Some(history[0].idempotency_key()),
        |_| crypto_scenario::bundle::program::AtomReading::known(true, at(70)),
    )?;
    assert_eq!(
        result.setup.sequence,
        vec![with_approach[1].idempotency_key()]
    );
    Ok(())
}
