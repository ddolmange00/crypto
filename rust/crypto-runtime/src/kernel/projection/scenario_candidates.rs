//! Last evaluated native candidates, independent of admitted cards and lifetime counters.
use super::super::scenario_observation::ScenarioEvaluation;
use super::*;
use crypto_scenario::bundle::program::ProgramEvaluation;

fn common(evaluation: &ScenarioEvaluation, reference: &str) -> Value {
    json!({"symbol":format!("{:?}",evaluation.symbol), "tf":format!("{:?}",evaluation.stf),
        "at_us":evaluation.at.0, "evaluation_ref":reference, "plan_scope":"LAST_SCENARIO_EVALUATION",
        "late":evaluation.late, "gapped":evaluation.gapped})
}
fn candidate(
    evaluation: &ScenarioEvaluation,
    reference: &str,
    key: &str,
    track: crypto_domain::ids::LevelTrackId,
    view: crypto_domain::ids::ViewId,
    kind: crypto_domain::scenario::CardKind,
    cause: &crypto_domain::level::LevelEventKey,
) -> Result<Map<String, Value>, ReadModelError> {
    let mut row = object(common(evaluation, reference))?;
    row.extend(object(json!({"key":key, "candidate_ref":key, "track_id":track.to_string(),
        "view_id":serde_json::to_string(&view).map_err(refuse)?, "candidate_kind":format!("{kind:?}"),
        "source_ref":serde_json::to_string(cause).map_err(refuse)?}))?);
    Ok(row)
}

impl Kernel<'_> {
    pub(super) fn append_scenario_evaluations(
        &self,
        rows: &mut Rows,
    ) -> Result<(), ReadModelError> {
        for evaluation in &self.scenario_evaluations {
            let reference = format!(
                "scenario-evaluation:{:?}:{:?}:{}",
                evaluation.symbol, evaluation.stf, evaluation.at.0
            );
            let mut summary = object(common(evaluation, &reference))?;
            summary.extend(object(
                json!({"key":reference, "kind":"SCENARIO_EVALUATION",
                "source_ref":"native-book-successful-evaluation",
                "evaluation_state":if self.quarantine.is_frozen(evaluation.symbol) {"FROZEN"}
                    else if evaluation.input_issue.is_some() {"INPUTS_UNAVAILABLE"}
                    else if evaluation.omitted > 0 {"INCOMPLETE"} else {"OBSERVED"},
                "available_at_us":evaluation.view_at.map(|time|time.0),
                "issue":evaluation.input_issue.map(|issue|format!("{issue:?}")),
                "created_count":evaluation.created, "omitted":evaluation.omitted,
                "count":evaluation.refusals.len()+evaluation.packages.len(),
                "reason":if evaluation.input_issue.is_some() {"INPUTS_UNAVAILABLE"}
                    else if evaluation.created > 0 {"CREATION_OBSERVED"}
                    else if !evaluation.refusals.is_empty() {"CREATION_REFUSED"}
                    else if !evaluation.packages.is_empty() {"PACKAGE_ASSESSED"}
                    else {"NO_CREATION_ATTEMPT"}}),
            )?);
            append(rows, "whynot", Value::Object(summary))?;
            self.append_creation_refusals(rows, evaluation, &reference)?;
            self.append_creation_packages(rows, evaluation, &reference)?;
        }
        Ok(())
    }

    fn append_creation_refusals(
        &self,
        rows: &mut Rows,
        evaluation: &ScenarioEvaluation,
        reference: &str,
    ) -> Result<(), ReadModelError> {
        for (ordinal, refusal) in evaluation.refusals.iter().enumerate() {
            let key = format!("{reference}:refusal:{ordinal}");
            let mut row = candidate(
                evaluation,
                reference,
                &key,
                refusal.track_id,
                refusal.view_id,
                refusal.kind,
                &refusal.cause,
            )?;
            row.extend(object(
                json!({"kind":"CREATION_REFUSAL", "stage":"scenario_creation",
                "reason":refusal.reason, "ordinal":ordinal as u64}),
            )?);
            if let Some(gate) = &refusal.gate {
                row.extend(object(json!({"entry_e8":gate.entry_e8.to_string(),
                    "emergency_e8":gate.emergency_e8.to_string(), "t1_e8":gate.t1_e8.to_string(),
                    "risk_e16":gate.risk_e16.to_string(), "cost_e16":gate.cost_e16.to_string(),
                    "net_room_e8":gate.net_room_e8.map(|value|value.to_string()),
                    "room_verdict":format!("{:?}",gate.verdict)}))?);
            }
            append(rows, "whynot", Value::Object(row))?;
        }
        Ok(())
    }

    fn append_creation_packages(
        &self,
        rows: &mut Rows,
        evaluation: &ScenarioEvaluation,
        reference: &str,
    ) -> Result<(), ReadModelError> {
        for (ordinal, record) in evaluation.packages.iter().enumerate() {
            let key = format!("{reference}:package:{ordinal}");
            let mut row = candidate(
                evaluation,
                reference,
                &key,
                record.track_id,
                record.view_id,
                record.kind,
                &record.cause,
            )?;
            package_columns(&mut row, Some(&record.assessment.package));
            row.extend(object(json!({"kind":"CREATION_PACKAGE", "stage":"package_selection",
                "package_pin":serde_json::to_string(&record.assessment.package).map_err(refuse)?,
                "evaluation_state":if record.assessment.eligible {"ELIGIBLE"} else {"INELIGIBLE"},
                "reason":record.assessment.drop_reason.as_deref().unwrap_or(if record.assessment.eligible {
                    "PACKAGE_CONDITIONS_PASSED" } else { "PACKAGE_INELIGIBLE" })}))?);
            append(rows, "whynot", Value::Object(row.clone()))?;
            append_program(rows, &row, "regime", &record.assessment.regime)?;
            append_program(rows, &row, "create", &record.assessment.create)?;
        }
        Ok(())
    }
}

fn append_program(
    rows: &mut Rows,
    parent: &Map<String, Value>,
    stage: &str,
    evaluation: &ProgramEvaluation,
) -> Result<(), ReadModelError> {
    for atom in &evaluation.atoms {
        let mut row = parent.clone();
        row.remove("package_pin");
        row.extend(object(json!({"key":format!("{}:{stage}:{}",
            parent["key"].as_str().unwrap_or_default(),atom.instruction),
            "kind":"CREATION_ATOM", "stage":stage, "ordinal":u64::from(atom.instruction),
            "truth":format!("{:?}",atom.reading.truth), "reference":format!("{:?}",atom.reference),
            "issue":atom.reading.issue.map(|issue|format!("{issue:?}")),
            "available_at_us":atom.reading.available_at.map(|time|time.0),
            "valid_until_us":atom.reading.valid_until.map(|time|time.0)}))?);
        append(rows, "whynot", Value::Object(row))?;
    }
    Ok(())
}
