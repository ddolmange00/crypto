//! Pinned lifecycle reviews: invalidate empty cards, retain filled geometry, gate new entries.
use super::{
    BookError, CardPackageReviewRequest, PackageReviewRecord, ScenarioBook, StepContext, StfStep,
    SymbolStep,
};
use crate::bundle::facts::{FactSnapshot, Observation};
use crate::bundle::program::Truth;
use crypto_domain::ids::canonical_digest;
use crypto_domain::scenario::{
    RevisionCause, ScenarioCard, ScenarioLifecycle, ScenarioRevisionKind,
};
use crypto_map::alignment::{MapFrame, apply_btc_context, evaluate_alignment};

fn build_review_facts<'a>(
    ctx: &StepContext<'_, '_>,
    symbol: &'a SymbolStep<'_>,
    stf: &StfStep<'_>,
    card: &ScenarioCard,
) -> FactSnapshot<'a> {
    let at = ctx.input.decision_at;
    let mut observations = symbol.trends.iter().filter(|v| v.tf == card.scenario_tf);
    let observed = observations
        .next()
        .filter(|_| observations.next().is_none());
    let alignment = observed.and_then(|v| {
        let trend = v.value?;
        if trend.tf != v.tf {
            return None;
        }
        let frame = MapFrame {
            map_bias: trend.map_bias,
            map_bias_source: trend.map_bias_source,
            flow: trend.flow,
        };
        Some(Observation {
            value: apply_btc_context(
                evaluate_alignment(card.side, &frame),
                card.side,
                symbol.symbol,
                card.scenario_tf,
                at,
                ctx.input.btc,
            ),
            available_at: v.available_at,
            valid_until: Some(v.valid_until),
        })
    });
    let event = stf
        .events
        .iter()
        .rev()
        .find(|v| v.track_id == card.track_id);
    FactSnapshot {
        context_evidence: ctx
            .evidence
            .iter()
            .find(|feed| feed.symbol == symbol.symbol)
            .and_then(|feed| feed.data_axes.package_evidence)
            .map(|e| (e, card.side)),
        trends: symbol.trends,
        capabilities: Some(&symbol.capabilities),
        alignment,
        grade: stf.views.read_view(card.view_id).map(|v| Observation {
            value: v.view.grade,
            available_at: stf.views.decision_at,
            valid_until: None,
        }),
        anchor_line: Some(Observation {
            value: card
                .anchor_line
                .unwrap_or(crypto_domain::level::AnchorLine::Structure),
            available_at: card.created_at,
            valid_until: None,
        }),
        phase: stf
            .lsm_states
            .iter()
            .find(|v| v.track_id == card.track_id)
            .map(|v| Observation {
                value: v.phase,
                available_at: at,
                valid_until: None,
            }),
        event: event.map(|v| Observation {
            value: v.kind,
            available_at: v.available_at,
            valid_until: None,
        }),
        variant: Some(Observation {
            value: card.variant,
            available_at: card.revised_at,
            valid_until: None,
        }),
    }
}

impl ScenarioBook {
    pub(super) fn apply_package_reviews(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        symbol: &SymbolStep<'_>,
        stf: &StfStep<'_>,
    ) -> Result<(), BookError> {
        let ids: Vec<_> = self
            .cards
            .values()
            .filter(|e| e.is_open() && e.card.symbol == symbol.symbol)
            .filter(|e| e.card.scenario_tf == stf.views.stf && e.card.pin.package.is_some())
            .map(|e| e.card.card_id)
            .collect();
        for id in ids {
            let entry = &self.cards[&id];
            let card = &entry.card;
            let pin = card
                .pin
                .package
                .as_ref()
                .ok_or(super::input_error("review pin is present"))?;
            let assessment = ctx.input.packages.review(CardPackageReviewRequest {
                decision_at: ctx.input.decision_at,
                pin,
                facts: build_review_facts(ctx, symbol, stf, card),
            })?;
            let invalidated = assessment.invalidate.truth == Truth::True
                || entry
                    .package_review
                    .as_ref()
                    .is_some_and(|r| r.invalidation_latched);
            // Room is not a card-level entry gate: each stage re-checks it at its actual limit,
            // bounded by p* with the package floor, and a failing stage is SKIPPED
            // (STRATEGY.md:632 T66, :716 T67, :763 I17). `net_room_r` stays on the record.
            let entry_allowed = !invalidated && assessment.invalidate.truth == Truth::False;
            let no_fill = entry.filled.is_empty();
            // D-49: a minute-armed step reviews between closes; the review lasts until the close
            // of the sTF bar the decision falls in (at a close boundary: the next bar's close).
            let mut valid_until = card
                .scenario_tf
                .bar_open(ctx.input.decision_at)
                .and_then(|open| card.scenario_tf.bar_close(open))
                .map_err(|_| {
                    super::input_error("package review has a valid next scenario close")
                })?;
            if let Some(expiry) = assessment.invalidate.valid_until {
                valid_until = valid_until.min(expiry);
            }
            let record = PackageReviewRecord {
                schema: "crypto.v3.package_review.v1".into(),
                at: ctx.input.decision_at,
                valid_until,
                card_id: id,
                card_revision: card.revision,
                map_revision: ctx.input.map_revision,
                symbol: card.symbol,
                stf: card.scenario_tf,
                track_id: card.track_id,
                view_id: card.view_id,
                package: pin.clone(),
                assessment,
                net_room_r: card.net_room_r,
                invalidation_latched: invalidated,
                entry_allowed,
            };
            let cause = RevisionCause::PackageEvaluation {
                at: record.at,
                assessment_hash: canonical_digest("crypto.v3.PackageReviewRecord.v1", &record)?,
            };
            if let Some(entry) = self.cards.get_mut(&id) {
                entry.package_review = Some(record.clone());
            }
            ctx.out.package_reviews.push(record);
            if no_fill && invalidated {
                self.record_revision(ctx, id, ScenarioRevisionKind::Invalidated, cause, |f| {
                    f.lifecycle = ScenarioLifecycle::Invalidated;
                })?;
            }
        }
        Ok(())
    }
}
