//! Technical contract of the wired consumers. This is not a market-input or risk approval.
//! A declaration outside these adapters is refused even when its boolean branch is false.
use super::BundleIr;
use super::expression::{EvidencePhase, Fact, Instruction, Program};
use super::source::{ManagementRule, RankingRule, StageLifecycleRule};
use crate::recipe::grammar::{pair_fire_predicates, stage_qualifiers};
use crate::recipe::package::*;
use crypto_domain::capability::Capability;
use crypto_domain::level::{LevelEventKind as L, LsmPhase};
use crypto_domain::scenario::EntryStage;
use crypto_domain::time::Tf;
use crypto_domain::trigger::{PriceBasis, TriggerEventKind as T};
use std::collections::BTreeSet;

fn require(ok: bool, element: impl Into<String>) -> Result<(), String> {
    if ok {
        Ok(())
    } else {
        Err(format!("PACKAGE_PROGRAM_UNSUPPORTED:{}", element.into()))
    }
}

/// Checked immutable declaration union for the existing auxiliary loader switches.
/// It inspects owned IR only; no registry manifest or market source is re-read here.
pub fn read_selected_context_providers(
    ir: &BundleIr,
) -> Result<BTreeSet<crate::evidence::EvidenceProvider>, String> {
    validate_program_support(ir)?;
    let mut selected = BTreeSet::new();
    let mut append = |program: &Program| {
        for instruction in &program.instructions {
            if let Instruction::Fact(Fact::Evidence(selection)) = instruction
                && let Some(provider) = selection.provider()
            {
                selected.insert(provider);
            }
        }
    };
    append(&ir.regime);
    append(&ir.scenario.create);
    append(&ir.scenario.invalidate);
    for entry in &ir.entry {
        append(&entry.when);
    }
    for management in ir.management.values() {
        append(&management.build);
        append(&management.pyramid);
        append(&management.promote);
        append(&management.replan);
    }
    for recipe in ir.recipes.values() {
        selected.extend(
            recipe
                .package
                .scope
                .optional_evidence
                .iter()
                .copied()
                .filter(|p| p.is_context()),
        );
    }
    Ok(selected)
}

/// Owners named here use the same fixed common tables; no alternative executor is selected.
pub fn validate_program_support(ir: &BundleIr) -> Result<(), String> {
    let d = &ir.declaration;
    for cap in &d.scope.required_capabilities {
        require(
            matches!(
                cap,
                Capability::Ohlcv1m | Capability::BookTicker | Capability::Funding
            ),
            format!("required_capability:{cap:?}"),
        )?;
    }
    validate_common_programs(ir)?;
    for (name, program, phase) in [
        ("regime", &ir.regime, EvidencePhase::Regime),
        (
            "scenario.create",
            &ir.scenario.create,
            EvidencePhase::ScenarioCreate,
        ),
        (
            "scenario.invalidate",
            &ir.scenario.invalidate,
            EvidencePhase::ScenarioInvalidate,
        ),
    ] {
        validate_program(ir, name, program, None, false, phase)?;
    }
    for recipe in ir.recipes.values() {
        validate_recipe(ir, recipe)?;
    }
    Ok(())
}

fn validate_common_programs(ir: &BundleIr) -> Result<(), String> {
    let d = &ir.declaration;
    require(
        d.scenario.ranking == RankingRule::CommonTotalOrder,
        "scenario.ranking",
    )?;
    require(
        d.entry.cancellation == StageLifecycleRule::ScCoreStageTable,
        "entry.cancellation",
    )?;
    require(
        d.entry.expiry == StageLifecycleRule::ScCoreStageTable,
        "entry.expiry",
    )?;
    require(
        d.entry.reentry == ReentryRule::ScCoreReentryTable,
        "entry.reentry",
    )?;
    require(
        d.entry.risk_execution == RiskExecution::CampaignCommonPolicy,
        "entry.risk_execution",
    )?;
    require(
        d.management.rule == ManagementRule::CampaignCommonMatrix,
        "management.rule",
    )?;
    Ok(())
}
fn validate_recipe(ir: &BundleIr, recipe: &super::recipe_ir::RecipeIr) -> Result<(), String> {
    let d = &ir.declaration;
    let p = &recipe.package;
    require(
        p.risk_execution == d.entry.risk_execution && p.reentry.rule == d.entry.reentry,
        format!("{}.common_policy", p.id),
    )?;
    require(
        p.scope
            .capabilities
            .required
            .is_subset(&d.scope.required_capabilities),
        format!("{}.required_capabilities", p.id),
    )?;
    require(supports_setup(&p.setup), format!("{}.setup", p.id))?;
    for (&stage, indices) in &recipe.stages {
        for &index in indices {
            let c = &ir.conditions[index as usize].condition;
            require(
                supports_entry(c, stage)
                    && p.scope
                        .variants
                        .iter()
                        .any(|v| stage_qualifiers(*v, stage).contains(&(c.predicate, c.timeframe))),
                format!("{}.entry.{}", p.id, c.id),
            )?;
        }
    }
    for entry in ir.entry.iter().filter(|e| e.recipe_id == p.id) {
        validate_program(
            ir,
            &format!("{}.entry.when", p.id),
            &entry.when,
            Some(entry.stage),
            false,
            EvidencePhase::Entry,
        )?;
    }
    validate_management(ir, recipe)?;
    Ok(())
}

fn validate_program(
    ir: &BundleIr,
    name: &str,
    program: &Program,
    stage: Option<EntryStage>,
    management: bool,
    phase: EvidencePhase,
) -> Result<(), String> {
    for instruction in &program.instructions {
        let supported = match instruction {
            Instruction::Fact(Fact::Direction(f)) => matches!(f.timeframe, Tf::H1 | Tf::H4),
            Instruction::Fact(Fact::Health(f)) => matches!(f.timeframe, Tf::H1 | Tf::H4),
            Instruction::Fact(Fact::Maturity(f)) => matches!(f.timeframe, Tf::H1 | Tf::H4),
            Instruction::Fact(Fact::Capability(f)) => matches!(
                f.capability,
                Capability::Ohlcv1m | Capability::BookTicker | Capability::Funding
            ),
            Instruction::Fact(Fact::Evidence(selection)) => selection.is_selected_for(Some(phase)),
            Instruction::Fact(Fact::LevelPhase(_) | Fact::LevelEvent(_)) => !management,
            Instruction::Condition(index) => {
                ir.conditions
                    .get(*index as usize)
                    .is_some_and(|c| match stage {
                        Some(stage) => supports_entry(&c.condition, stage),
                        None if management => supports_management_program(&c.condition),
                        None => false,
                    })
            }
            _ => true,
        };
        require(supported, format!("{name}:{instruction:?}"))?;
    }
    Ok(())
}

fn supports_setup(setup: &Setup) -> bool {
    setup.level_phases.iter().all(|phase| {
        matches!(
            phase,
            LsmPhase::Approaching
                | LsmPhase::Testing
                | LsmPhase::BrokenProv
                | LsmPhase::Held
                | LsmPhase::Idle
        )
    }) && setup.required_sequence.iter().all(supports_sequence)
}

fn supports_sequence(p: &Predicate) -> bool {
    matches!(
        p,
        Predicate::LevelEvent(_)
            | Predicate::Trigger(
                T::LevelApproach
                    | T::LevelLeave
                    | T::Touch
                    | T::CloseBreak
                    | T::GapThrough
                    | T::Accept
                    | T::BreakFail
                    | T::BreakVoid
                    | T::TestTimeout
            )
    )
}

fn supports_entry(c: &Condition, stage: EntryStage) -> bool {
    c.direction == EventDirection::WithCard
        && c.price_basis == PriceBasis::Bar
        && c.confirmation == Confirmation::ClosedBar
        && (c.anchor == ConditionAnchor::EntryZone
            || (stage == EntryStage::Conviction && c.anchor == ConditionAnchor::BuildZone))
        && c.required_sequence.iter().all(supports_sequence)
        && match c.predicate {
            Predicate::Trigger(_) => c.available_at == AvailableAt::BarClose,
            Predicate::LevelEvent(_) => {
                stage == EntryStage::Confirmation && c.available_at == AvailableAt::LevelEvent
            }
            _ => false,
        }
}

fn validate_management(ir: &BundleIr, recipe: &super::recipe_ir::RecipeIr) -> Result<(), String> {
    let p = &recipe.package;
    validate_common_reducers(ir, recipe)?;
    for (axis, indices) in [
        ("hard", &recipe.axes.hard_invalidations),
        ("emergency", &recipe.axes.emergency_invalidations),
        ("soft", &recipe.axes.soft_disqualifiers),
        ("add", &recipe.axes.add_blockers),
        ("continuation", &recipe.axes.continuation_proofs),
    ] {
        for index in indices {
            let c = &ir.conditions[*index as usize].condition;
            require(
                supports_axis(axis, c),
                format!("{}.management.{axis}.{}", p.id, c.id),
            )?;
        }
    }
    validate_zones(recipe)?;
    if let Some(programs) = ir.management.get(&p.id) {
        for (name, program) in [
            ("build", &programs.build),
            ("pyramid", &programs.pyramid),
            ("promote", &programs.promote),
            ("replan", &programs.replan),
        ] {
            validate_program(
                ir,
                &format!("{}.management.{name}", p.id),
                program,
                None,
                true,
                EvidencePhase::Management,
            )?;
        }
    }
    Ok(())
}

fn validate_common_reducers(
    ir: &BundleIr,
    recipe: &super::recipe_ir::RecipeIr,
) -> Result<(), String> {
    let p = &recipe.package;
    let m = &p.management;
    let expected: BTreeSet<_> = p
        .scope
        .card_kinds
        .iter()
        .flat_map(|k| pair_fire_predicates(*k).iter().copied())
        .collect();
    let declared: BTreeSet<_> = recipe
        .axes
        .hard_invalidations
        .iter()
        .map(|i| ir.conditions[*i as usize].condition.predicate)
        .collect();
    // R5 is the mandatory common EXIT authority. An alternative death contract is not wired.
    require(
        expected == declared,
        format!("{}.management.hard_invalidations", p.id),
    )?;
    require(
        m.take_profit_events
            == BTreeSet::from([
                TakeProfitEvent::Touch,
                TakeProfitEvent::T1NearReject,
                TakeProfitEvent::Reject,
                TakeProfitEvent::BreakFail,
            ]),
        format!("{}.management.take_profit_events", p.id),
    )?;
    Ok(())
}

fn validate_zones(recipe: &super::recipe_ir::RecipeIr) -> Result<(), String> {
    let p = &recipe.package;
    let m = &p.management;
    let mut zones = BTreeSet::new();
    for z in &m.build_zones {
        require(
            zones.insert(z.serves) && z.width_a.e8 > 0 && i64::try_from(z.width_a.e8).is_ok(),
            format!("{}.management.build_zones.{}", p.id, z.id),
        )?;
        require(
            match z.serves {
                BuildZoneUse::Conviction => z.base == BuildZoneBase::EntryZoneBoundary,
                BuildZoneUse::PyramidRetest => z.base == BuildZoneBase::FlippedTargetBoundary,
                BuildZoneUse::PyramidPullback => z.base == BuildZoneBase::PullbackSwing,
            },
            format!("{}.management.build_zones.{}", p.id, z.id),
        )?;
    }
    if recipe.stages.contains_key(&EntryStage::Conviction) {
        require(
            zones.contains(&BuildZoneUse::Conviction),
            format!("{}.management.build_zones.CONVICTION", p.id),
        )?;
    }
    for event in &p.pyramid.events {
        let serves = match event {
            PyramidEvent::RetestAfterTAccept => BuildZoneUse::PyramidRetest,
            PyramidEvent::PullbackResume => BuildZoneUse::PyramidPullback,
        };
        require(
            zones.contains(&serves),
            format!("{}.management.build_zones.{serves:?}", p.id),
        )?;
    }
    Ok(())
}

fn supports_management_program(c: &Condition) -> bool {
    ["hard", "emergency", "soft", "add", "continuation"]
        .iter()
        .any(|axis| supports_axis(axis, c))
        && !matches!(c.predicate, Predicate::EvidenceConflict(_))
}

fn supports_axis(axis: &str, c: &Condition) -> bool {
    use Predicate as P;
    let seq = c.required_sequence.as_slice();
    if axis == "emergency" {
        return c.predicate == P::Protection(ProtectionEvent::ERtBreach)
            && c.timeframe == ConditionTf::M1
            && c.anchor == ConditionAnchor::PinnedZone
            && c.direction == EventDirection::AgainstCard
            && c.price_basis == PriceBasis::Mark
            && c.confirmation == Confirmation::IntrabarRange
            && c.available_at == AvailableAt::Mark1m
            && c.reset_condition == ResetCondition::CampaignClose
            && seq.is_empty();
    }
    if c.timeframe != ConditionTf::Stf
        || c.price_basis != PriceBasis::Bar
        || c.confirmation != Confirmation::ClosedBar
    {
        return false;
    }
    match (axis, c.predicate) {
        (
            "hard",
            P::LevelEvent(L::Accept | L::LevelHeld | L::BreakFail)
            | P::Trigger(T::RetestHold | T::RetestReject),
        ) => {
            c.anchor == ConditionAnchor::PinnedZone
                && c.direction == EventDirection::AgainstCard
                && c.reset_condition == ResetCondition::CampaignClose
                && matches!(
                    c.available_at,
                    AvailableAt::LevelEvent | AvailableAt::BarClose
                )
                && (seq.is_empty()
                    || seq == [P::LevelEvent(L::CloseBreak)]
                    || (c.predicate == P::LevelEvent(L::LevelHeld)
                        && seq == [P::Trigger(T::Touch)]))
        }
        ("soft" | "add", P::Trigger(T::CloseBreak)) => {
            c.anchor == ConditionAnchor::PinnedZone
                && c.direction == EventDirection::AgainstCard
                && c.reset_condition == ResetCondition::NextStfClose
                && c.available_at == AvailableAt::BarClose
                && seq.is_empty()
        }
        ("soft" | "add", P::EvidenceConflict(_)) => {
            c.anchor == ConditionAnchor::EntryZone
                && c.direction == EventDirection::AgainstCard
                && c.reset_condition == ResetCondition::NextStfClose
                && c.available_at == AvailableAt::EvidenceReading
                && seq.is_empty()
        }
        ("soft" | "add", P::LevelEvent(L::BreakVoid)) => {
            c.anchor == ConditionAnchor::EntryZone
                && c.direction == EventDirection::AgainstCard
                && c.reset_condition == ResetCondition::NewEpisode
                && c.available_at == AvailableAt::LevelEvent
                && seq == [P::LevelEvent(L::CloseBreak)]
        }
        ("continuation", P::Trigger(T::NewSwingConfirmed | T::PullbackResume)) => {
            c.direction == EventDirection::WithCard
                && c.reset_condition == ResetCondition::NextStfClose
                && c.available_at == AvailableAt::BarClose
                && if c.predicate == P::Trigger(T::NewSwingConfirmed) {
                    c.anchor == ConditionAnchor::BuildZone && seq.is_empty()
                } else {
                    c.anchor == ConditionAnchor::EntryZone
                        && (seq.is_empty() || seq == [P::Trigger(T::NewSwingConfirmed)])
                }
        }
        (
            "continuation",
            P::LevelEvent(L::Accept) | P::Trigger(T::RetestHold | T::RetestReject),
        ) => {
            let accept = c.predicate == P::LevelEvent(L::Accept);
            c.anchor == ConditionAnchor::TargetZone
                && c.direction == EventDirection::WithCard
                && c.reset_condition == ResetCondition::NextStfClose
                && c.available_at
                    == if accept {
                        AvailableAt::LevelEvent
                    } else {
                        AvailableAt::BarClose
                    }
                && (seq.is_empty()
                    || seq
                        == [P::LevelEvent(if accept {
                            L::CloseBreak
                        } else {
                            L::Accept
                        })])
        }
        _ => false,
    }
}
