//! Pinned management programs, declared pyramid paths and time-evidenced common pullback proofs.
#[path = "bundle_management_axes/mod.rs"]
mod axes;
#[path = "bundle_management_events/mod.rs"]
mod events;
use crypto_domain::bar::{BarRef, BarRefFields};
use crypto_domain::campaign::CampaignPin;
use crypto_domain::ids::{CardId, Digest32, RecipeId, RecipeVersion, Revision};
use crypto_domain::num::{Px, Ts};
use crypto_domain::strategy::AvailablePrimitives;
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::Alignment;
use crypto_scenario::bundle::expression::{Expression, Fact};
use crypto_scenario::bundle::facts::{FactSnapshot, Observation};
use crypto_scenario::bundle::management::{ManagementPermissions, evaluate_management_programs};
use crypto_scenario::bundle::management_conditions::{ManagementConditionFrame, PullbackProof};
use crypto_scenario::bundle::program::{AtomReading, FactIssue, Truth};
use crypto_scenario::bundle::source::BundleDeclaration;
use crypto_scenario::bundle::{CompiledBundle, compile_bundle};
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::recipe::{CampaignCommonBounds, RecipeCatalog, compile_package};
type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
const HOUR: i64 = 3_600_000_000;

fn body(change: impl FnOnce(&mut BundleDeclaration)) -> Fallible<CompiledBundle> {
    let mut recipes = RecipeCatalog::default();
    recipes.insert(compile_package(include_str!(
        "../../../strategies/packages/A/1.0.0/strategy.toml"
    ))?)?;
    let table: toml::Table =
        include_str!("../../../strategies/packages/REFERENCE_A/0.31.0/bundle.toml").parse()?;
    let mut source: BundleDeclaration = serde_json::from_value(serde_json::to_value(table)?)?;
    change(&mut source);
    Ok(compile_bundle(
        &toml::to_string(&source)?,
        &recipes,
        &AvailablePrimitives::v3_initial("crypto-runtime.kernel.v39"),
        &CampaignCommonBounds::INITIAL,
        &ScenarioPolicy::v3_initial(),
    )?)
}
fn pin() -> CampaignPin {
    let owner = RecipeVersion {
        recipe_id: RecipeId("A".into()),
        version: "1.0.0".into(),
    };
    CampaignPin {
        package: None,
        entry_recipe: Some(owner.clone()),
        card_id: CardId(1),
        card_revision: Revision(1),
        map_revision: Revision(1),
        recipe_versions: vec![owner],
        policy_version: "v3_initial".into(),
        config_hash: Digest32([0; 32]),
        release_bundle_id: Digest32([0; 32]),
    }
}
fn bar(hour: i64) -> Fallible<BarRef> {
    Ok(BarRef::try_from(BarRefFields {
        symbol: Symbol::BTC,
        tf: Tf::H1,
        open_time: Ts((hour - 1) * HOUR),
        close_time: Ts(hour * HOUR),
    })?)
}
fn frame() -> Fallible<ManagementConditionFrame> {
    Ok(ManagementConditionFrame {
        symbol: Symbol::BTC,
        side: Side::Long,
        stf: Tf::H1,
        opened_at: Ts(0),
        decision_at: Ts(4 * HOUR),
        bar: Some(bar(4)?),
        pullback: Some(PullbackProof {
            pullback: bar(2)?,
            internal: bar(1)?,
            internal_px: Px(110),
            close: Px(112),
        }),
    })
}
#[test]
fn owner_bound_programs_preserve_unknown_and_declared_pyramid_path() -> Fallible<()> {
    let body = body(|_| {})?;
    let frame = frame()?;
    let facts = FactSnapshot {
        alignment: Some(Observation {
            value: Alignment::With,
            available_at: Ts(3 * HOUR),
            valid_until: Some(Ts(5 * HOUR)),
        }),
        ..FactSnapshot::default()
    };
    let evaluate = |facts: &FactSnapshot<'_>, frame: &ManagementConditionFrame| {
        evaluate_management_programs(
            body.ir(),
            &pin(),
            frame.decision_at,
            |f| facts.read(f, frame.decision_at),
            |c| frame.read(&c.condition),
        )
    };
    let reading = evaluate(&facts, &frame)?;
    assert_eq!(
        reading.permissions,
        ManagementPermissions {
            build: true,
            pyramid_accept: false,
            pyramid_pullback: true,
            promote: true,
            replan: true,
        }
    );
    let absent = evaluate(
        &FactSnapshot::default(),
        &ManagementConditionFrame {
            pullback: None,
            ..frame.clone()
        },
    )?;
    assert_eq!(absent.pyramid.truth, Truth::Unknown);
    assert_eq!(absent.promote.truth, Truth::Unknown);
    assert!(!absent.permissions.pyramid_pullback && !absent.permissions.promote);
    assert!(absent.permissions.build && absent.permissions.replan);
    for (at, end, expected) in [
        (5 * HOUR, 6 * HOUR, FactIssue::Future),
        (HOUR, 4 * HOUR, FactIssue::Expired),
    ] {
        let facts = FactSnapshot {
            alignment: Some(Observation {
                value: Alignment::With,
                available_at: Ts(at),
                valid_until: Some(Ts(end)),
            }),
            ..FactSnapshot::default()
        };
        let r = evaluate(&facts, &frame)?;
        assert_eq!(r.promote.atoms[0].reading.issue, Some(expected));
        assert!(!r.permissions.promote);
    }
    Ok(())
}
#[test]
fn explicit_false_negated_unknown_and_wrong_owner_are_not_permissions() -> Fallible<()> {
    let body = body(|source| {
        let m = &mut source.management.bindings[0];
        m.build_when = Expression::Fact(Fact::Always(false));
        m.pyramid_when = Expression::Fact(Fact::Always(false));
        m.promote_when =
            Expression::Not(Box::new(Expression::Fact(Fact::Alignment(Alignment::With))));
        m.replan_when = Expression::Fact(Fact::Always(false));
    })?;
    let result = evaluate_management_programs(
        body.ir(),
        &pin(),
        Ts(4 * HOUR),
        |f| FactSnapshot::default().read(f, Ts(4 * HOUR)),
        |_| AtomReading::unknown(FactIssue::Missing),
    )?;
    assert_eq!(result.permissions, ManagementPermissions::DENIED);
    assert_eq!(result.promote.truth, Truth::Unknown);
    for wrong in [
        None,
        Some(RecipeVersion {
            recipe_id: RecipeId("A".into()),
            version: "2.0.0".into(),
        }),
        Some(RecipeVersion {
            recipe_id: RecipeId("B".into()),
            version: "1.0.0".into(),
        }),
    ] {
        let mut pin = pin();
        pin.entry_recipe = wrong;
        assert!(
            evaluate_management_programs(
                body.ir(),
                &pin,
                Ts(4 * HOUR),
                |_| AtomReading::known(true, Ts(4 * HOUR)),
                |_| AtomReading::known(true, Ts(4 * HOUR))
            )
            .is_err()
        );
    }
    let mut ir = body.ir().clone();
    ir.management
        .get_mut("A")
        .ok_or("program")?
        .promote
        .instructions = vec![crypto_scenario::bundle::expression::Instruction::Condition(
        u32::MAX,
    )];
    assert!(
        evaluate_management_programs(
            &ir,
            &pin(),
            Ts(4 * HOUR),
            |_| AtomReading::known(true, Ts(4 * HOUR)),
            |_| AtomReading::known(true, Ts(4 * HOUR))
        )
        .is_err()
    );
    Ok(())
}
#[test]
fn pullback_sequence_uses_confirmation_bars_and_never_future_or_stale_proof() -> Fallible<()> {
    let body = body(|_| {})?;
    let condition = &body
        .ir()
        .conditions
        .iter()
        .find(|c| c.condition.id == "proof_pullback_resume")
        .ok_or("condition")?
        .condition;
    let base = frame()?;
    assert_eq!(base.read(condition).truth, Truth::True);
    let mut between = base.clone();
    between.decision_at = Ts(4 * HOUR + HOUR / 60);
    let reading = between.read(condition);
    assert_eq!(reading.truth, Truth::True);
    assert_eq!(reading.available_at, Some(Ts(4 * HOUR)));
    assert_eq!(reading.valid_until, Some(Ts(5 * HOUR)));
    between.decision_at = Ts(5 * HOUR - 1);
    assert_eq!(between.read(condition).truth, Truth::True);
    let mut cases = Vec::new();
    let mut missing = base.clone();
    missing.pullback = None;
    cases.push((missing, FactIssue::Missing));
    let mut future = base.clone();
    future.pullback.as_mut().ok_or("proof")?.pullback = bar(5)?;
    cases.push((future, FactIssue::Future));
    let mut stale = base.clone();
    stale.decision_at = Ts(5 * HOUR);
    cases.push((stale, FactIssue::Expired));
    let mut later_pivot = base.clone();
    later_pivot.decision_at = Ts(4 * HOUR + HOUR / 60);
    later_pivot.pullback.as_mut().ok_or("proof")?.pullback = bar(5)?;
    cases.push((later_pivot, FactIssue::Future));
    let mut simultaneous = base.clone();
    simultaneous.pullback.as_mut().ok_or("proof")?.pullback = bar(4)?;
    cases.push((simultaneous, FactIssue::InvalidObservation));
    let mut reversed = base.clone();
    reversed.pullback.as_mut().ok_or("proof")?.internal = bar(3)?;
    cases.push((reversed, FactIssue::InvalidObservation));
    let mut other_symbol = base.clone();
    other_symbol.symbol = Symbol::ETH;
    cases.push((other_symbol, FactIssue::InvalidObservation));
    for (frame, issue) in cases {
        assert_eq!(frame.read(condition).issue, Some(issue));
    }
    let mut no_resume = base.clone();
    no_resume.pullback.as_mut().ok_or("proof")?.close = Px(109);
    assert_eq!(no_resume.read(condition).truth, Truth::False);
    no_resume.side = Side::Short;
    assert_eq!(no_resume.read(condition).truth, Truth::True);
    let mut wrong = condition.clone();
    wrong.price_basis = crypto_domain::trigger::PriceBasis::Mark;
    assert_eq!(base.read(&wrong).issue, Some(FactIssue::Unsupported));
    Ok(())
}
