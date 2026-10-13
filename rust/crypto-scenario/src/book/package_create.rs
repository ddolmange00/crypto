//! Package creation facts and assessment receipts, separate from common card geometry.
use super::{
    BookError, CardPackageBinding, CardPackageRequest, PackageDecisionRecord, StepContext, StfStep,
    SymbolStep,
};
use crate::bundle::facts::{FactSnapshot, Observation};
use crypto_domain::level::{AnchorLine, LevelEvent, LsmPhase};
use crypto_domain::num::Ts;
use crypto_domain::scenario::{CardKind, CardVariant};
use crypto_domain::trend::Alignment;

pub(super) struct PackageFrame<'a> {
    pub event: &'a LevelEvent,
    pub phase: LsmPhase,
    pub kind: CardKind,
    pub variant: CardVariant,
    pub alignment: Alignment,
}

fn build_facts<'a>(
    at: Ts,
    symbol: &'a SymbolStep<'_>,
    stf: &StfStep<'_>,
    frame: &PackageFrame<'_>,
    context_evidence: Option<crate::evidence::context::PackageEvidenceFrame>,
) -> FactSnapshot<'a> {
    FactSnapshot {
        context_evidence: context_evidence.map(|e| (e, frame.kind.side())),
        trends: symbol.trends,
        capabilities: Some(&symbol.capabilities),
        alignment: Some(Observation {
            value: frame.alignment,
            available_at: at,
            valid_until: None,
        }),
        grade: stf
            .views
            .read_view(frame.event.view_id)
            .map(|view| Observation {
                value: view.view.grade,
                available_at: stf.views.decision_at,
                valid_until: None,
            }),
        anchor_line: stf
            .views
            .read_view(frame.event.view_id)
            .map(|view| Observation {
                value: view.line.unwrap_or(AnchorLine::Structure),
                available_at: stf.views.decision_at,
                valid_until: None,
            }),
        phase: Some(Observation {
            value: frame.phase,
            available_at: frame.event.available_at,
            valid_until: None,
        }),
        event: Some(Observation {
            value: frame.event.kind,
            available_at: frame.event.available_at,
            valid_until: None,
        }),
        variant: Some(Observation {
            value: frame.variant,
            available_at: at,
            valid_until: None,
        }),
    }
}

pub(super) fn select_card_package(
    ctx: &mut StepContext<'_, '_>,
    symbol: &SymbolStep<'_>,
    stf: &StfStep<'_>,
    frame: &PackageFrame<'_>,
) -> Result<Option<CardPackageBinding>, BookError> {
    let at = ctx.input.decision_at;
    let selected = ctx.input.packages.select(CardPackageRequest {
        decision_at: at,
        symbol: symbol.symbol,
        scenario_tf: frame.event.stf,
        variant: frame.variant,
        kind: frame.kind,
        alignment: frame.alignment,
        facts: build_facts(
            at,
            symbol,
            stf,
            frame,
            ctx.evidence
                .iter()
                .find(|feed| feed.symbol == symbol.symbol)
                .and_then(|feed| feed.data_axes.package_evidence),
        ),
    })?;
    ctx.out
        .package_decisions
        .extend(
            selected
                .assessments
                .into_iter()
                .map(|assessment| PackageDecisionRecord {
                    schema: "crypto.v3.package_decision.v1".into(),
                    at,
                    symbol: symbol.symbol,
                    stf: frame.event.stf,
                    track_id: frame.event.track_id,
                    view_id: frame.event.view_id,
                    kind: frame.kind,
                    cause: frame.event.idempotency_key(),
                    assessment,
                }),
        );
    Ok(selected.binding)
}
