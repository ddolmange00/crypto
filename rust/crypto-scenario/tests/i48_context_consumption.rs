//! Actual package facts, phase authority, source timing and card consumption; isolated source only.
mod book_fixture;
use book_fixture::*;
use crypto_domain::capability::{Capability, CapabilityMask, MaskState};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, E8, Rate, Ts};
use crypto_domain::scenario::{CardKind, EvidenceSource, EvidenceStance};
use crypto_domain::symbol::{Side, Symbol};
use crypto_scenario::book::*;
use crypto_scenario::bundle::expression::*;
use crypto_scenario::bundle::facts::FactSnapshot;
use crypto_scenario::bundle::program::*;
use crypto_scenario::data_axes::*;
use crypto_scenario::evidence::context::PackageEvidenceFrame;
use crypto_scenario::evidence::*;
use std::cell::RefCell;
use std::collections::BTreeMap;

fn frame(at: Ts, value: u8) -> PackageEvidenceFrame {
    use crypto_scenario::sentiment_ctx::{SentimentPolicy, SentimentRow, assess_sentiment};
    let missing = AxisAssessment::unavailable(AxisUnknownReason::Disabled);
    PackageEvidenceFrame {
        assessed_at: at,
        sentiment: assess_sentiment(
            &[SentimentRow {
                at_us: at.0 - 1,
                available_at_us: at.0,
                value,
            }],
            at,
            &SentimentPolicy::INITIAL,
        ),
        liquidity: missing,
        cot: missing,
        oi_aggregate: missing,
    }
}
fn axes(frame: PackageEvidenceFrame) -> DataAxisReadings {
    DataAxisReadings {
        sentiment: frame.sentiment.reading,
        liquidity: frame.liquidity.reading,
        cot: frame.cot.reading,
        oi_aggregate: frame.oi_aggregate.reading,
        package_evidence: Some(frame),
    }
}
fn feed(axes: DataAxisReadings, providers: &[EvidenceRecord]) -> SymbolEvidence<'_> {
    SymbolEvidence {
        symbol: Symbol::BTC,
        micro: None,
        providers,
        liquidation: None,
        macro_regime: None,
        macro_surprise: None,
        text_event: None,
        vol_regime: None,
        gamma: None,
        cross_venue: None,
        data_axes: axes,
    }
}
fn selection(source: EvidenceSource, phase: EvidencePhase, stance: EvidenceStance) -> Fact {
    Fact::Evidence(EvidenceFact {
        source,
        phase: Some(phase),
        optional: true,
        stance,
    })
}
fn assess(
    program: &Program,
    phase: EvidencePhase,
    frame: PackageEvidenceFrame,
    side: Side,
    at: Ts,
) -> Fallible<ProgramEvaluation> {
    let facts = FactSnapshot {
        context_evidence: Some((frame, side)),
        ..Default::default()
    };
    Ok(evaluate_program_for_phase(
        program,
        &[],
        None,
        at,
        phase,
        |fact| facts.read(fact, at),
        |_| AtomReading::unknown(FactIssue::Unsupported),
    )?)
}

#[derive(Debug)]
struct ContextPackages {
    program: Program,
    review_program: Option<Program>,
    observed: RefCell<Vec<ProgramEvaluation>>,
}
impl CardPackageSelector for ContextPackages {
    fn select(&self, request: CardPackageRequest<'_>) -> Result<CardPackageSelection, BookError> {
        let evaluated = evaluate_program_for_phase(
            &self.program,
            &[],
            None,
            request.decision_at,
            EvidencePhase::ScenarioCreate,
            |fact| request.facts.read(fact, request.decision_at),
            |_| AtomReading::unknown(FactIssue::Unsupported),
        )
        .map_err(|_| BookError::Input {
            rule: "isolated context program",
        })?;
        let allowed = evaluated.truth == Truth::True;
        self.observed.borrow_mut().push(evaluated);
        if allowed {
            FixturePackages.select(request)
        } else {
            Ok(CardPackageSelection::default())
        }
    }
    fn read_stage_plan(
        &self,
        pin: &crypto_domain::strategy_activation::PackagePin,
        request: &crypto_scenario::bundle::stages::PackageStageRequest<'_>,
    ) -> Result<Vec<crypto_scenario::cards::StagePlanEntry>, BookError> {
        FixturePackages.read_stage_plan(pin, request)
    }
    fn review(
        &self,
        request: CardPackageReviewRequest<'_>,
    ) -> Result<CardPackageReview, BookError> {
        let Some(program) = &self.review_program else {
            return FixturePackages.review(request);
        };
        Ok(CardPackageReview {
            limits: FixturePackages.read_limits(request.pin)?,
            invalidate: evaluate_program_for_phase(
                program,
                &[],
                None,
                request.decision_at,
                EvidencePhase::ScenarioInvalidate,
                |fact| request.facts.read(fact, request.decision_at),
                |_| AtomReading::unknown(FactIssue::Unsupported),
            )
            .map_err(|_| BookError::Input {
                rule: "isolated invalidate program",
            })?,
        })
    }
    fn read_limits(
        &self,
        pin: &crypto_domain::strategy_activation::PackagePin,
    ) -> Result<crypto_scenario::bundle::source::ScenarioLimits, BookError> {
        FixturePackages.read_limits(pin)
    }
}

#[test]
fn same_assessment_changes_actual_card_selection_and_keeps_original_trace() -> TestResult {
    let at = hour(1);
    let expression = Expression::Fact(selection(
        EvidenceSource::FearGreed,
        EvidencePhase::ScenarioCreate,
        EvidenceStance::Supporting,
    ));
    let program = compile_expression_for_phase(
        &expression,
        &BTreeMap::new(),
        None,
        EvidencePhase::ScenarioCreate,
    )?;
    let symbols = btc_1h(vec![approaching()], vec![approach(at)?], at)?;
    for (value, allowed) in [(20, true), (80, false)] {
        let native = frame(at, value);
        let selector = ContextPackages {
            program: program.clone(),
            review_program: None,
            observed: RefCell::new(vec![]),
        };
        let mut book = book_new();
        let output = run_step_selected(
            &mut book,
            at,
            &symbols,
            &Extras::default(),
            &policy(),
            &[feed(axes(native), &[])],
            &selector,
        )?;
        assert_eq!(
            output.revisions.iter().any(|r| r.card.kind == CardKind::SB),
            allowed
        );
        if allowed {
            let card = card_of(&output, CardKind::SB)?;
            assert!(
                card.supporting_evidence
                    .iter()
                    .any(|item| item.source == EvidenceSource::FearGreed)
            );
        }
        let trace = selector.observed.borrow();
        let assessed = trace
            .iter()
            .find(|v| {
                v.atoms[0]
                    .reading
                    .evidence
                    .is_some_and(|e| e.card_side == Side::Long)
            })
            .ok_or("actual long-card context trace")?;
        assert_eq!(assessed.truth, Truth::from_bool(allowed));
        let source = assessed.atoms[0]
            .reading
            .evidence
            .ok_or("actual source proof")?;
        assert_eq!(source.assessed_at, at);
        assert_eq!(source.source_at, Some(Ts(at.0 - 1)));
        assert_eq!(source.available_at, Some(at));
        assert_eq!(source.value_e8, Some(i64::from(value) * E8));
    }
    Ok(())
}

#[test]
fn actual_review_uses_deciding_alignment_expiry_and_retains_stale_funding_trace() -> TestResult {
    use crypto_domain::scenario::ScenarioLifecycle;
    use crypto_domain::time::Tf;
    use crypto_domain::trend::{Direction, MapBias, MapBiasSource};
    use crypto_scenario::bundle::facts::TrendObservation;
    use crypto_scenario::oi_aggregate_ctx::{OiAggregatePolicy, assess_oi_aggregate};
    let at = hour(1);
    let invalidate = compile_expression_for_phase(
        &Expression::All(vec![
            Expression::Fact(Fact::Alignment(crypto_domain::trend::Alignment::Against)),
            Expression::Fact(selection(
                EvidenceSource::OiAggregateFunding,
                EvidencePhase::ScenarioInvalidate,
                EvidenceStance::Conflicting,
            )),
        ]),
        &BTreeMap::new(),
        None,
        EvidencePhase::ScenarioInvalidate,
    )?;
    for (against, stale, expired_alignment, expected) in [
        (false, true, false, Truth::False),
        (true, true, false, Truth::Unknown),
        (true, false, false, Truth::True),
        (false, true, true, Truth::Unknown),
    ] {
        let selector = ContextPackages {
            program: compile_expression(
                &Expression::Fact(Fact::Always(true)),
                &BTreeMap::new(),
                None,
            )?,
            review_program: Some(invalidate.clone()),
            observed: RefCell::new(vec![]),
        };
        let mut native = frame(at, 50);
        let source_at = if stale { hour(-2) } else { at };
        let mut rows = aggregate_rows(source_at);
        for row in &mut rows {
            row.weighted_funding_per_hour_e8 = Some(10_000);
        }
        native.oi_aggregate = assess_oi_aggregate(&rows, at, &OiAggregatePolicy::INITIAL);
        let original_oi = native.oi_aggregate;
        let mut symbols = btc_1h(vec![approaching()], vec![approach(at)?], at)?;
        let value = trend(
            Tf::H1,
            if against { MapBias::Down } else { MapBias::Up },
            MapBiasSource::D1,
            if against {
                Direction::Down
            } else {
                Direction::Up
            },
        );
        symbols[0].stfs[0].trend = Some(value);
        symbols[0].trends = vec![TrendObservation {
            tf: Tf::H1,
            value: Some(value),
            available_at: Ts(at.0 - 1),
            valid_until: if expired_alignment { at } else { hour(2) },
        }];
        let mut book = book_new();
        let output = run_step_selected(
            &mut book,
            at,
            &symbols,
            &Extras::default(),
            &policy(),
            &[feed(axes(native), &[])],
            &selector,
        )?;
        let card = card_of(&output, CardKind::SB)?;
        let review = output
            .package_reviews
            .iter()
            .find(|r| r.card_id == card.card_id)
            .ok_or("actual long-card review")?;
        assert_eq!(review.assessment.invalidate.truth, expected);
        assert_eq!(review.entry_allowed, expected == Truth::False);
        let atom = &review.assessment.invalidate.atoms[1].reading;
        let evidence = atom.evidence.ok_or("original funding proof")?;
        assert_eq!(atom.available_at, original_oi.available_at);
        assert_eq!(atom.valid_until, original_oi.valid_until);
        assert_eq!(evidence.source_at, original_oi.source_at);
        assert_eq!(evidence.assessed_at, at);
        if stale {
            assert_eq!(evidence.unknown_reason, Some(AxisUnknownReason::Stale));
            assert_eq!(atom.truth, Truth::Unknown);
            assert_eq!(atom.issue, Some(FactIssue::Expired));
        }
        if expected == Truth::False {
            assert_eq!(review.valid_until, hour(2));
            assert_eq!(review.assessment.invalidate.valid_until, Some(hour(2)));
            let current = book.read_card(card.card_id)?.ok_or("entry-capable card")?;
            assert!(review.allows_entry(current.card, at));
            assert!(!review.allows_entry(current.card, hour(2)));
        } else if expected == Truth::True {
            assert!(review.invalidation_latched);
            assert_eq!(card.lifecycle, ScenarioLifecycle::Invalidated);
        } else {
            assert!(!review.invalidation_latched);
            assert!(!review.allows_entry(&card, at));
            assert_eq!(review.assessment.invalidate.valid_until, None);
        }
    }
    Ok(())
}

#[test]
fn phase_selection_and_missing_silent_future_stale_provenance_are_checked() -> TestResult {
    let at = hour(1);
    for phase in [
        EvidencePhase::Regime,
        EvidencePhase::ScenarioCreate,
        EvidencePhase::ScenarioInvalidate,
        EvidencePhase::Entry,
        EvidencePhase::Management,
    ] {
        let expression = Expression::Not(Box::new(Expression::Fact(selection(
            EvidenceSource::FearGreed,
            phase,
            EvidenceStance::Conflicting,
        ))));
        let program = compile_expression_for_phase(&expression, &BTreeMap::new(), None, phase)?;
        assert_eq!(
            assess(&program, phase, frame(at, 20), Side::Long, at)?.truth,
            Truth::True
        );
        let silent = assess(&program, phase, frame(at, 50), Side::Long, at)?;
        assert_eq!(silent.atoms[0].reading.truth, Truth::False);
        assert_eq!(
            silent.atoms[0]
                .reading
                .evidence
                .ok_or("silent proof")?
                .verdict,
            EvidenceVerdict::Silent
        );
        for reason in [
            AxisUnknownReason::Disabled,
            AxisUnknownReason::Missing,
            AxisUnknownReason::InsufficientHistory,
            AxisUnknownReason::Incomplete,
        ] {
            let mut missing = frame(at, 20);
            missing.sentiment = AxisAssessment::unavailable(reason);
            let out = assess(&program, phase, missing, Side::Long, at)?;
            assert_eq!(out.truth, Truth::Unknown);
            assert_eq!(
                out.atoms[0]
                    .reading
                    .evidence
                    .ok_or("unknown proof")?
                    .unknown_reason,
                Some(reason)
            );
        }
        let mut future = frame(at, 20);
        future.sentiment.available_at = Some(Ts(at.0 + 1));
        if let Some(reading) = &mut future.sentiment.reading {
            reading.available_at = Ts(at.0 + 1);
        }
        let future = assess(&program, phase, future, Side::Long, Ts(at.0 + 2))?;
        assert_eq!(future.truth, Truth::Unknown); // Time passing cannot rewrite the original assessment.
        assert_eq!(future.atoms[0].reading.issue, Some(FactIssue::Future));
        let stale_at = Ts(at.0 + 2 * Dur::DAY.0 + 1);
        assert_eq!(
            assess(&program, phase, frame(at, 20), Side::Long, stale_at)?.truth,
            Truth::Unknown
        );
        let mut invalid = frame(at, 20);
        if let Some(reading) = &mut invalid.sentiment.reading {
            reading.provenance = Provenance::ADirect;
        }
        assert_eq!(
            assess(&program, phase, invalid, Side::Long, at)?.atoms[0]
                .reading
                .issue,
            Some(FactIssue::InvalidObservation)
        );
    }
    Ok(())
}

#[test]
fn all_four_selected_providers_use_the_existing_policy_result_and_original_time() -> TestResult {
    use crypto_domain::num::Vol;
    use crypto_scenario::cot_ctx::{CotPolicy, CotWeek, assess_cot};
    use crypto_scenario::liquidity_ctx::{LiquidityPolicy, SupplyRow, assess_liquidity};
    let at = hour(1);
    let mut native = frame(at, 20);
    let supply: Vec<_> = (0..=30)
        .map(|i| SupplyRow {
            at_us: at.0 - (30 - i) * Dur::DAY.0,
            available_at_us: at.0 - (30 - i) * Dur::DAY.0,
            total_circulating_usd_e8: Vol(i128::from(if i == 30 { 102 * E8 } else { 100 * E8 })),
        })
        .collect();
    native.liquidity = assess_liquidity(&supply, at, &LiquidityPolicy::INITIAL);
    let weeks: Vec<_> = (0..26)
        .map(|i| {
            let release = at.0 - (25 - i) * 7 * Dur::DAY.0;
            CotWeek {
                as_of_us: release - 3 * Dur::DAY.0,
                release_at_us: release,
                available_at_us: release,
                net_oi_e8: Some(if i == 25 { 10 * E8 } else { 0 }),
            }
        })
        .collect();
    native.cot = assess_cot(&weeks, at, &CotPolicy::INITIAL);
    native.oi_aggregate = crypto_scenario::oi_aggregate_ctx::assess_oi_aggregate(
        &aggregate_rows(at),
        at,
        &crypto_scenario::oi_aggregate_ctx::OiAggregatePolicy::INITIAL,
    );
    for (provider, side, reading) in [
        (
            EvidenceProvider::FearGreed,
            Side::Long,
            native.sentiment.reading,
        ),
        (
            EvidenceProvider::StablecoinLiquidity,
            Side::Long,
            native.liquidity.reading,
        ),
        (
            EvidenceProvider::CotPositioning,
            Side::Short,
            native.cot.reading,
        ),
        (
            EvidenceProvider::OiAggregateFunding,
            Side::Long,
            native.oi_aggregate.reading,
        ),
    ] {
        let program = compile_expression_for_phase(
            &Expression::Fact(selection(
                provider.source(),
                EvidencePhase::Entry,
                EvidenceStance::Supporting,
            )),
            &BTreeMap::new(),
            None,
            EvidencePhase::Entry,
        )?;
        let supported = assess(&program, EvidencePhase::Entry, native, side, at)?;
        assert_eq!(supported.truth, Truth::True);
        let trace = supported.atoms[0]
            .reading
            .evidence
            .ok_or("provider trace")?;
        assert_eq!(trace.provider, provider);
        assert_eq!(trace.value_e8, reading.map(|r| r.value_e8));
        assert_eq!(trace.available_at, reading.map(|r| r.available_at));
        assert_eq!(trace.assessed_at, at);
        let other = if side == Side::Long {
            Side::Short
        } else {
            Side::Long
        };
        assert_eq!(
            assess(&program, EvidencePhase::Entry, native, other, at)?.truth,
            Truth::False
        );
    }
    Ok(())
}

#[test]
fn raw_or_wrong_phase_and_unproved_boolean_callbacks_cannot_grant_context_authority() -> TestResult
{
    let at = hour(1);
    let selected = selection(
        EvidenceSource::FearGreed,
        EvidencePhase::Entry,
        EvidenceStance::Supporting,
    );
    let expression = Expression::Fact(selected.clone());
    assert!(
        compile_expression_for_phase(&expression, &BTreeMap::new(), None, EvidencePhase::Regime)
            .is_err()
    );
    assert!(compile_expression(&expression, &BTreeMap::new(), None).is_err());
    for source in [
        EvidenceSource::Rf3,
        EvidenceSource::Rf4,
        EvidenceSource::Rf6,
        EvidenceSource::EventImpact,
    ] {
        assert!(
            compile_expression_for_phase(
                &Expression::Fact(selection(
                    source,
                    EvidencePhase::Entry,
                    EvidenceStance::Supporting
                )),
                &BTreeMap::new(),
                None,
                EvidencePhase::Entry
            )
            .is_err()
        );
    }
    let program = Program {
        instructions: vec![Instruction::Fact(selected)],
        max_stack: 1,
    };
    assert_eq!(
        assess(
            &program,
            EvidencePhase::Regime,
            frame(at, 20),
            Side::Long,
            at
        )?
        .atoms[0]
            .reading
            .issue,
        Some(FactIssue::RecordOnly)
    );
    let forged = evaluate_program_for_phase(
        &program,
        &[],
        None,
        at,
        EvidencePhase::Entry,
        |_| AtomReading::known(true, at),
        |_| AtomReading::unknown(FactIssue::Unsupported),
    )?;
    assert_eq!(forged.truth, Truth::Unknown);
    assert_eq!(
        forged.atoms[0].reading.issue,
        Some(FactIssue::InvalidObservation)
    );
    Ok(())
}

fn aggregate_rows(at: Ts) -> Vec<crypto_scenario::oi_aggregate_ctx::OiAggregateRow> {
    use crypto_scenario::oi_aggregate_ctx::OiAggregateRow;
    let venues = || vec!["binance".to_owned(), "bybit".to_owned()];
    (0..24)
        .map(|i| OiAggregateRow {
            at_us: at.0 - (23 - i) * HOUR,
            available_at_us: at.0 - (23 - i) * HOUR,
            complete: true,
            aggregate_single_base_e8: Some(i128::from(E8)),
            weighted_funding_per_hour_e8: Some(-10_000),
            venues_expected: venues(),
            venues_present: venues(),
            weighted_funding_venues: venues(),
        })
        .collect()
}

#[test]
fn original_rf4_and_selected_aggregate_funding_leave_one_family_on_the_card() -> TestResult {
    use crypto_scenario::oi_aggregate_ctx::{OiAggregatePolicy, assess_oi_aggregate};
    let at = hour(1);
    let mut native = frame(at, 50);
    native.oi_aggregate = assess_oi_aggregate(&aggregate_rows(at), at, &OiAggregatePolicy::INITIAL);
    let inputs = EvidenceInputs {
        funding_rate: Some(Reading {
            value: Rate(-50_000),
            available_at: at,
            provenance: Provenance::BReconstructed,
        }),
        ..Default::default()
    };
    let mask = CapabilityMask {
        entries: BTreeMap::from([(Capability::Funding, MaskState::Ready)]),
    };
    let record = evaluate_evidence(
        EvidenceProvider::Rf4,
        &EvidenceContext {
            card_side: Side::Long,
            decision_at: at,
            inputs: &inputs,
            mask: &mask,
            policy: &EvidencePolicy::INITIAL,
        },
    );
    assert_eq!(record.verdict, EvidenceVerdict::Supporting);
    let symbols = btc_1h(vec![approaching()], vec![approach(at)?], at)?;
    let output = run_step_evidence(
        &mut book_new(),
        at,
        &symbols,
        &Extras::default(),
        &policy(),
        &[feed(axes(native), &[record])],
    )?;
    let card = card_of(&output, CardKind::SB)?;
    let funding: Vec<_> = card
        .supporting_evidence
        .iter()
        .chain(&card.conflicting_evidence)
        .filter(|item| {
            matches!(
                item.source,
                EvidenceSource::Rf4 | EvidenceSource::OiAggregateFunding
            )
        })
        .collect();
    assert_eq!(funding.len(), 1);
    assert_eq!(funding[0].source, EvidenceSource::OiAggregateFunding);
    assert!(card.evidence_score_f64.abs() < f64::EPSILON);
    let restored: PackageEvidenceFrame = serde_json::from_slice(&serde_json::to_vec(&native)?)?;
    assert_eq!(restored, native);
    Ok(())
}

#[test]
fn immutable_major_declarations_enable_only_their_checked_selected_provider_union() -> TestResult {
    use crypto_domain::strategy::AvailablePrimitives;
    use crypto_scenario::bundle::{compile_bundle, support::read_selected_context_providers};
    use crypto_scenario::recipe::{CampaignCommonBounds, RecipeCatalog, compile_package};
    let mut catalog = RecipeCatalog::default();
    catalog.insert(compile_package(include_str!(
        "../../../strategies/packages/MJR_REJECTION/1.0.0/strategy.toml"
    ))?)?;
    let compiled = compile_bundle(
        include_str!("../../../strategies/packages/MAJOR_REJECTION/1.0.7/bundle.toml"),
        &catalog,
        &AvailablePrimitives::v3_initial("crypto-runtime.kernel.v54"),
        &CampaignCommonBounds::INITIAL,
        &policy(),
    )?;
    assert_eq!(
        read_selected_context_providers(compiled.ir())?,
        std::collections::BTreeSet::from([
            EvidenceProvider::FearGreed,
            EvidenceProvider::StablecoinLiquidity,
            EvidenceProvider::CotPositioning,
            EvidenceProvider::OiAggregateFunding
        ])
    );
    Ok(())
}
