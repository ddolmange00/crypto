//! Scenario plans are borrowed from the book's retained geometry and ordered assessments.
use super::*;
use crypto_domain::scenario::SecondTarget;
use crypto_scenario::cards::StageAnchor;

impl Kernel<'_> {
    pub(super) fn append_card_projection(&self, rows: &mut Rows) -> Result<(), ReadModelError> {
        for lane in &self.lanes {
            let symbol = format!("{:?}", lane.symbol());
            for card_id in lane.book().read_open_card_ids() {
                let Some(context) = lane.book().read_card(card_id).map_err(refuse)? else {
                    continue;
                };
                let card = context.card;
                let source = format!("card:{card_id}:{}", card.revision.0);
                let (t2, t2_kind) = match card.targets.t2 {
                    SecondTarget::View { near, .. } => (near, "VIEW"),
                    SecondTarget::BlueSky { virtual_px } => (virtual_px, "BLUE_SKY"),
                };
                let mut row = object(
                    json!({"key":card_id.to_string(),"kind":"SUMMARY","plan_scope":"CURRENT_SCENARIO","card_id":card_id.to_string(),"symbol":symbol,"side":format!("{:?}",card.side),"tf":format!("{:?}",card.scenario_tf),"variant":format!("{:?}",card.variant),"status":format!("{:?}",card.lifecycle),"card_revision":card.revision.0,"source_ref":source,
                    "entry_e8":context.gate.reference_px.0.to_string(),"order_limit_e8":context.gate.order_limit.0.to_string(),"lo_e8":card.anchor_zone.lo.0.to_string(),"hi_e8":card.anchor_zone.hi.0.to_string(),"thesis_e8":card.thesis_px.0.to_string(),"emergency_e8":card.emergency_px.0.to_string(),"t1_e8":card.targets.t1_near.0.to_string(),"t2_e8":t2.0.to_string(),"t2_kind":t2_kind,
                    "net_room_e8":context.gate.reading.net_room_r.map(|v|v.0.to_string()),"cost_e16":context.gate.reading.cost.0.to_string(),"risk_unit_e16":context.gate.reading.u.0.to_string(),"room_verdict":format!("{:?}",context.gate.reading.verdict),"ttl_deadline_us":context.ttl_deadline.0,"created_at_us":card.created_at.0,"revised_at_us":card.revised_at.0,"trigger_source":context.triggered_by.map(|v|format!("{v:?}")),"creation_source":format!("{:?}",context.created_by),"alignment":format!("{:?}",card.alignment),"rank":format!("{:?}",card.rank),
                    "t1_fraction_e8":context.target_plan.t1_fraction.0.to_string(),"runner_fraction_e8":context.target_plan.runner_fraction.0.to_string(),"size_mult_e8":context.target_plan.size_mult.0.to_string(),"promote_allowed":context.target_plan.promote_allowed,"entry_allowed":context.package_review.map(|v|v.entry_allowed),"review_at_us":context.package_review.map(|v|v.at.0),"review_valid_until_us":context.package_review.map(|v|v.valid_until.0)}),
                )?;
                package_columns(&mut row, card.pin.package.as_deref());
                append(rows, "cardbook", Value::Object(row))?;
                for (ordinal, plan) in context.stage_plan.iter().enumerate() {
                    let (anchor_kind, entry, lo, hi) = match plan.anchor {
                        StageAnchor::EntryBand { cap } => ("ENTRY_BAND", Some(cap), None, None),
                        StageAnchor::BuildZone { band } => {
                            ("BUILD_ZONE", None, Some(band.lo), Some(band.hi))
                        }
                    };
                    append(
                        rows,
                        "cardbook",
                        json!({"key":format!("{card_id}:stage:{ordinal}"),"kind":"STAGE","plan_scope":"CURRENT_SCENARIO","card_id":card_id.to_string(),"symbol":symbol,"side":format!("{:?}",card.side),"tf":format!("{:?}",card.scenario_tf),"ordinal":ordinal as u64,"stage":format!("{:?}",plan.stage),"filled":context.filled.contains(&plan.stage),"anchor_kind":anchor_kind,"entry_e8":entry.map(|v|v.0.to_string()),"lo_e8":lo.map(|v|v.0.to_string()),"hi_e8":hi.map(|v|v.0.to_string()),"source_ref":source}),
                    )?;
                }
                if let Some(review) = context.package_review {
                    append(
                        rows,
                        "whynot",
                        json!({"key":format!("card:{card_id}:assessment"),"kind":"PACKAGE_ASSESSMENT","card_id":card_id.to_string(),"symbol":symbol,"package_id":review.package.key.id,"reason":if review.entry_allowed {"PACKAGE_INVALIDATION_PASSED"} else {"PACKAGE_ENTRY_REFUSED"},"truth":format!("{:?}",review.assessment.invalidate.truth),"entry_allowed":review.entry_allowed,"at_us":review.at.0,"valid_until_us":review.valid_until.0,"source_ref":source}),
                    )?;
                    for atom in &review.assessment.invalidate.atoms {
                        append(
                            rows,
                            "whynot",
                            json!({"key":format!("card:{card_id}:atom:{}",atom.instruction),"kind":"ORDERED_ATOM","card_id":card_id.to_string(),"symbol":symbol,"package_id":review.package.key.id,"ordinal":u64::from(atom.instruction),"reference":format!("{:?}",atom.reference),"truth":format!("{:?}",atom.reading.truth),"issue":atom.reading.issue.map(|v|format!("{v:?}")),"available_at_us":atom.reading.available_at.map(|v|v.0),"valid_until_us":atom.reading.valid_until.map(|v|v.0),"at_us":review.at.0,"source_ref":source}),
                        )?;
                    }
                }
                for (ordinal, item) in card
                    .supporting_evidence
                    .iter()
                    .chain(&card.conflicting_evidence)
                    .enumerate()
                {
                    append(
                        rows,
                        "interpretation",
                        json!({"key":format!("{card_id}:evidence:{ordinal}"),"card_id":card_id.to_string(),"symbol":symbol,"kind":format!("{:?}",item.source),"statement":format!("{:?}",item.stance),"stance":format!("{:?}",item.stance),"available_at_us":item.available_at.0,"provenance":format!("{:?}",item.provenance),"source_ref":source,"status":"RECORDED_EVIDENCE"}),
                    )?;
                }
            }
        }
        for (reason, count) in self.funnel.creation_refusals() {
            append(
                rows,
                "whynot",
                json!({"key":format!("creation:{reason}"),"kind":"FUNNEL_COUNTER","stage":"scenario_creation","reason":reason.strip_prefix("scenario:").unwrap_or(reason),"count":count,"source_ref":"native-funnel-creation-aggregate"}),
            )?;
        }
        self.append_scenario_evaluations(rows)?;
        for ((stage, reason), count) in self.funnel.stage_reasons() {
            append(
                rows,
                "whynot",
                json!({"key":format!("funnel:{stage}:{reason}"),"kind":"FUNNEL_COUNTER","stage":stage,"reason":reason,"count":count,"source_ref":"native-funnel-aggregate"}),
            )?;
        }
        Ok(())
    }
}
