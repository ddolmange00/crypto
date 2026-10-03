//! PIT/three-valued package programs, including hostile IR and condition ownership.
mod book_fixture;
use crypto_domain::level::Grade;
use crypto_domain::num::Ts;
use crypto_domain::time::Tf;
use crypto_domain::trend::{Health, Maturity};
use crypto_scenario::bundle::expression::{Fact, Instruction, Program, TrendFact};
use crypto_scenario::bundle::facts::{FactSnapshot, Observation, TrendObservation};
use crypto_scenario::bundle::program::{
    AtomReading, FactIssue, ProgramEvaluation, Truth, evaluate_program,
};
use crypto_scenario::bundle::recipe_ir::ResolvedCondition;
use crypto_scenario::recipe::compile_package;
type Fallible<T> = Result<T, Box<dyn std::error::Error>>;

fn assess(program: &Program, readings: &[AtomReading]) -> Fallible<ProgramEvaluation> {
    let mut next = readings.iter();
    Ok(evaluate_program(
        program,
        &[],
        None,
        Ts(10),
        |_| {
            next.next()
                .copied()
                .unwrap_or_else(|| AtomReading::unknown(FactIssue::Missing))
        },
        |_| AtomReading::unknown(FactIssue::Unsupported),
    )?)
}
fn reading(value: Truth) -> AtomReading {
    match value {
        Truth::True => AtomReading::known(true, Ts(10)),
        Truth::False => AtomReading::known(false, Ts(10)),
        Truth::Unknown => AtomReading::unknown(FactIssue::Missing),
    }
}

#[test]
fn conjunction_disjunction_and_negation_preserve_unknown() -> Fallible<()> {
    use Truth::{False as F, True as T, Unknown as U};
    let cases = [
        (T, T, T, T),
        (T, F, F, T),
        (T, U, U, T),
        (F, T, F, T),
        (F, F, F, F),
        (F, U, F, U),
        (U, T, U, T),
        (U, F, F, U),
        (U, U, U, U),
    ];
    for (left, right, all, any) in cases {
        for (operator, expected) in [(Instruction::All(2), all), (Instruction::Any(2), any)] {
            let p = Program {
                instructions: vec![
                    Instruction::Fact(Fact::Always(true)),
                    Instruction::Fact(Fact::Always(true)),
                    operator,
                ],
                max_stack: 2,
            };
            assert_eq!(
                assess(&p, &[reading(left), reading(right)])?.truth,
                expected
            );
        }
    }
    let not = Program {
        instructions: vec![Instruction::Fact(Fact::Always(true)), Instruction::Not],
        max_stack: 1,
    };
    for (input, expected) in [(T, F), (F, T), (U, U)] {
        assert_eq!(assess(&not, &[reading(input)])?.truth, expected);
    }
    Ok(())
}

#[test]
fn future_expired_invalid_and_unstamped_atoms_cannot_become_true_under_not() -> Fallible<()> {
    let p = Program {
        instructions: vec![
            Instruction::Fact(Fact::Grade(Grade::Minor)),
            Instruction::Not,
        ],
        max_stack: 1,
    };
    let cases = [
        (AtomReading::known(false, Ts(11)), FactIssue::Future),
        (
            AtomReading {
                valid_until: Some(Ts(10)),
                ..AtomReading::known(false, Ts(1))
            },
            FactIssue::Expired,
        ),
        (
            AtomReading {
                valid_until: Some(Ts(1)),
                ..AtomReading::known(false, Ts(1))
            },
            FactIssue::InvalidObservation,
        ),
        (
            AtomReading {
                available_at: None,
                ..AtomReading::known(false, Ts(1))
            },
            FactIssue::Missing,
        ),
    ];
    for (input, issue) in cases {
        let out = assess(&p, &[input])?;
        assert_eq!(out.truth, Truth::Unknown);
        assert_eq!(out.atoms[0].reading.issue, Some(issue));
    }
    Ok(())
}

#[test]
fn malformed_stack_is_rejected_and_condition_trace_uses_instruction_ordinal() -> Fallible<()> {
    let atom = Instruction::Fact(Fact::Always(true));
    for (instructions, max_stack) in [
        (vec![], 0),
        (vec![Instruction::Not], 1),
        (vec![atom.clone(), Instruction::All(0)], 1),
        (vec![atom.clone(), Instruction::All(2)], 1),
        (vec![atom.clone(), atom.clone()], 2),
        (vec![atom.clone()], 0),
        (vec![atom.clone()], 2),
        (vec![atom.clone(), atom.clone(), Instruction::All(2)], 1),
    ] {
        assert!(
            assess(
                &Program {
                    instructions,
                    max_stack
                },
                &[reading(Truth::True); 2]
            )
            .is_err()
        );
    }
    let recipe = compile_package(include_str!(
        "../../../strategies/packages/A/1.0.0/strategy.toml"
    ))?;
    let condition = recipe.package.conditions[0].clone();
    let conditions = [ResolvedCondition {
        recipe_id: "A".into(),
        condition,
    }];
    let p = Program {
        instructions: vec![atom, Instruction::Condition(0), Instruction::All(2)],
        max_stack: 2,
    };
    let evaluate = |owner| {
        evaluate_program(
            &p,
            &conditions,
            owner,
            Ts(10),
            |_| reading(Truth::True),
            |_| reading(Truth::True),
        )
    };
    assert!(evaluate(Some("B")).is_err());
    assert!(evaluate(None).is_err());
    let out = evaluate(Some("A"))?;
    assert_eq!(out.atoms[1].instruction, 1);
    assert_eq!(out.truth, Truth::True);
    let invalid = Program {
        instructions: vec![Instruction::Condition(1)],
        max_stack: 1,
    };
    assert!(
        evaluate_program(
            &invalid,
            &conditions,
            Some("A"),
            Ts(10),
            |_| reading(Truth::True),
            |_| reading(Truth::True)
        )
        .is_err()
    );
    Ok(())
}

#[test]
fn snapshots_keep_time_evidence_of_missing_close_and_record_only_facts_have_no_authority()
-> Fallible<()> {
    let observations = [TrendObservation {
        tf: Tf::H4,
        value: None,
        available_at: Ts(5),
        valid_until: Ts(10),
    }];
    let snapshot = FactSnapshot {
        trends: &observations,
        ..FactSnapshot::default()
    };
    let fact = Fact::Health(TrendFact {
        timeframe: Tf::H4,
        value: Health::Healthy,
    });
    assert_eq!(snapshot.read(&fact, Ts(6)).available_at, Some(Ts(5)));
    assert_eq!(snapshot.read(&fact, Ts(4)).issue, Some(FactIssue::Future));
    assert_eq!(snapshot.read(&fact, Ts(10)).issue, Some(FactIssue::Expired));
    let duplicate = [observations[0], observations[0]];
    assert_eq!(
        FactSnapshot {
            trends: &duplicate,
            ..snapshot
        }
        .read(&fact, Ts(6))
        .issue,
        Some(FactIssue::Ambiguous)
    );
    let grade = FactSnapshot {
        grade: Some(Observation {
            value: Grade::Major,
            available_at: Ts(11),
            valid_until: None,
        }),
        ..snapshot
    };
    assert_eq!(
        grade.read(&Fact::Grade(Grade::Minor), Ts(10)).issue,
        Some(FactIssue::Future)
    );
    assert_eq!(
        snapshot
            .read(
                &Fact::Maturity(TrendFact {
                    timeframe: Tf::H1,
                    value: Maturity::Exhausted
                }),
                Ts(6)
            )
            .issue,
        Some(FactIssue::Missing)
    );
    let fact: Fact = serde_json::from_value(
        serde_json::json!({"evidence":{"source":"EVENT_IMPACT","stance":"SUPPORTING"}}),
    )?;
    let p = Program {
        instructions: vec![Instruction::Fact(fact)],
        max_stack: 1,
    };
    assert_eq!(assess(&p, &[reading(Truth::True)])?.truth, Truth::Unknown);
    Ok(())
}

#[test]
fn semantic_unknown_enum_is_not_a_known_false_maturity_under_negation() -> Fallible<()> {
    let mut value = book_fixture::range_trend(Tf::H4);
    value.maturity = Maturity::Unknown;
    value.health = Health::Unknown;
    let observations = [TrendObservation {
        tf: Tf::H4,
        value: Some(value),
        available_at: Ts(5),
        valid_until: Ts(20),
    }];
    let snapshot = FactSnapshot {
        trends: &observations,
        ..FactSnapshot::default()
    };
    let fact = Fact::Maturity(TrendFact {
        timeframe: Tf::H4,
        value: Maturity::Exhausted,
    });
    let p = Program {
        instructions: vec![Instruction::Fact(fact), Instruction::Not],
        max_stack: 1,
    };
    let out = evaluate_program(
        &p,
        &[],
        None,
        Ts(10),
        |f| snapshot.read(f, Ts(10)),
        |_| reading(Truth::True),
    )?;
    assert_eq!(out.truth, Truth::Unknown);
    assert_eq!(out.atoms[0].reading.available_at, Some(Ts(5)));
    assert_eq!(
        snapshot
            .read(
                &Fact::Health(TrendFact {
                    timeframe: Tf::H4,
                    value: Health::Healthy
                }),
                Ts(10)
            )
            .truth,
        Truth::Unknown
    );
    Ok(())
}
