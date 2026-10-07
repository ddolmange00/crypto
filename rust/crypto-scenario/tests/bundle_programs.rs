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
    assess_at(program, readings, Ts(10))
}
fn assess_at(program: &Program, readings: &[AtomReading], at: Ts) -> Fallible<ProgramEvaluation> {
    let mut next = readings.iter();
    Ok(evaluate_program(
        program,
        &[],
        None,
        at,
        |_| {
            next.next()
                .copied()
                .unwrap_or_else(|| AtomReading::unknown(FactIssue::Missing))
        },
        |_| AtomReading::unknown(FactIssue::Unsupported),
    )?)
}

#[test]
fn logical_proof_expiry_tracks_deciding_and_required_witnesses() -> Fallible<()> {
    let timed = |truth, end| AtomReading {
        valid_until: Some(Ts(end)),
        ..reading(truth)
    };
    let stale = AtomReading {
        available_at: Some(Ts(1)),
        valid_until: Some(Ts(5)),
        ..AtomReading::unknown(FactIssue::Expired)
    };
    use Truth::{False as F, True as T, Unknown as U};
    for (operator, inputs, truth, expiry) in [
        (Instruction::All(2), [timed(F, 20), stale], F, Some(Ts(20))),
        (Instruction::Any(2), [timed(T, 20), stale], T, Some(Ts(20))),
        (
            Instruction::All(2),
            [timed(T, 20), timed(T, 30)],
            T,
            Some(Ts(20)),
        ),
        (
            Instruction::Any(2),
            [timed(F, 20), timed(F, 30)],
            F,
            Some(Ts(20)),
        ),
        (
            Instruction::All(2),
            [timed(F, 20), timed(F, 30)],
            F,
            Some(Ts(30)),
        ),
        (
            Instruction::Any(2),
            [timed(T, 20), timed(T, 30)],
            T,
            Some(Ts(30)),
        ),
        (Instruction::All(2), [timed(T, 20), stale], U, None),
        (Instruction::Any(2), [timed(F, 20), stale], U, None),
        (Instruction::All(2), [reading(F), timed(F, 20)], F, None),
        (
            Instruction::All(2),
            [reading(T), timed(T, 20)],
            T,
            Some(Ts(20)),
        ),
    ] {
        let program = Program {
            instructions: vec![
                Instruction::Fact(Fact::Always(true)),
                Instruction::Fact(Fact::Always(true)),
                operator,
            ],
            max_stack: 2,
        };
        let result = assess(&program, &inputs)?;
        assert_eq!(result.truth, truth);
        assert_eq!(result.valid_until, expiry);
        for (atom, original) in result.atoms.iter().zip(inputs) {
            assert_eq!(atom.reading.available_at, original.available_at);
            assert_eq!(atom.reading.valid_until, original.valid_until);
        }
    }
    Ok(())
}

#[test]
fn nested_negation_and_alternative_proof_expiry_never_revive_expired_witnesses() -> Fallible<()> {
    let bounded = |value, end| AtomReading {
        valid_until: Some(Ts(end)),
        ..AtomReading::known(value, Ts(1))
    };
    let atom = Instruction::Fact(Fact::Always(true));
    let mut program = Program {
        instructions: vec![
            atom.clone(),
            atom.clone(),
            Instruction::All(2),
            Instruction::Not,
        ],
        max_stack: 2,
    };
    let inputs = [bounded(false, 20), bounded(true, 5)];
    let result = assess(&program, &inputs)?;
    assert_eq!(result.truth, Truth::True);
    assert_eq!(result.valid_until, Some(Ts(20)));
    assert_eq!(result.atoms[1].reading.issue, Some(FactIssue::Expired));
    let expired = assess_at(&program, &inputs, Ts(20))?;
    assert_eq!(expired.truth, Truth::Unknown);
    assert_eq!(expired.valid_until, None);
    program.instructions.pop();
    let alternatives = [bounded(false, 20), bounded(false, 30)];
    let survivor = assess_at(&program, &alternatives, Ts(20))?;
    assert_eq!(survivor.truth, Truth::False);
    assert_eq!(survivor.valid_until, Some(Ts(30)));
    let exhausted = assess_at(&program, &alternatives, Ts(30))?;
    assert_eq!(exhausted.truth, Truth::Unknown);
    assert_eq!(exhausted.valid_until, None);
    program.instructions.push(atom);
    program.instructions.push(Instruction::Any(2));
    let mixed = [bounded(false, 20), bounded(true, 5), bounded(true, 30)];
    let result = assess(&program, &mixed)?;
    assert_eq!(result.truth, Truth::True);
    assert_eq!(result.valid_until, Some(Ts(30)));
    Ok(())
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
