//! Card evidence lists (STRATEGY §5 SC-CORE 카드 필드 `supporting_evidence[]` ·
//! `conflicting_evidence[]`; §15 D-19 RF3 · RF4 · RF6 evidence providers; PLAN I28 C60-01
//! microstructure features). Recorded only: never a size, score or probability (I14), and
//! `evidence_score` stays 0.
//!
//! Decisions (canon silent):
//! - Items come from the step's per-symbol feed: the microstructure split
//!   (`crate::micro::split_micro_evidence`) with the feed's `available_at` / provenance, and the
//!   provider records (`crate::evidence::evaluate_evidence`) with the latest `available_at` and the
//!   worst provenance of the inputs they read. Only items of the card's side enter; SILENT and
//!   UNKNOWN items stay out of both lists (UNKNOWN is never laundered into a stance, I13).
//! - A feed item later than `decision_at` is an input error (I1). Duplicate sources keep the
//!   first item in feed order (micro before providers).
//! - The lists are refreshed at creation and at every revision of the card while the step has a
//!   feed for the card's symbol; an evidence change alone does not write a revision (a 1m feed
//!   would otherwise append a revision per minute per card — the storage cap, ARCHITECTURE §3).
use std::collections::BTreeMap;

use crypto_domain::num::Ts;
use crypto_domain::scenario::{EvidenceItem, EvidenceSource, EvidenceStance};
use crypto_domain::symbol::Side;

use super::input::SymbolEvidence;
use super::{BookError, input_error};
use crate::evidence::{EvidenceProvider, EvidenceRecord, EvidenceVerdict};
use crate::micro::MicroFeature;

/// `(supporting, conflicting)` of one card.
pub(crate) type EvidenceLists = (Vec<EvidenceItem>, Vec<EvidenceItem>);

const fn micro_source(feature: MicroFeature) -> EvidenceSource {
    match feature {
        MicroFeature::Cvd => EvidenceSource::Cvd,
        MicroFeature::Ofi => EvidenceSource::Ofi,
        MicroFeature::TakerShare => EvidenceSource::TakerShare,
        MicroFeature::Absorption => EvidenceSource::Absorption,
        MicroFeature::Reload => EvidenceSource::Reload,
        MicroFeature::Sweep1m => EvidenceSource::Sweep1m,
    }
}

const fn provider_source(provider: EvidenceProvider) -> EvidenceSource {
    match provider {
        EvidenceProvider::Rf3 => EvidenceSource::Rf3,
        EvidenceProvider::Rf4 => EvidenceSource::Rf4,
        EvidenceProvider::Rf6 => EvidenceSource::Rf6,
    }
}

const fn stance(verdict: EvidenceVerdict) -> Option<EvidenceStance> {
    match verdict {
        EvidenceVerdict::Supporting => Some(EvidenceStance::Supporting),
        EvidenceVerdict::Conflicting => Some(EvidenceStance::Conflicting),
        EvidenceVerdict::Silent | EvidenceVerdict::Unknown => None,
    }
}

fn provider_item(record: &EvidenceRecord, stance: EvidenceStance) -> Option<EvidenceItem> {
    let available_at = record.inputs.iter().map(|input| input.available_at).max()?;
    let provenance = record.inputs.iter().map(|input| input.provenance).max()?;
    Some(EvidenceItem {
        source: provider_source(record.provider),
        stance,
        provenance,
        available_at,
    })
}

/// The card's evidence lists from the symbol's feed (module doc).
pub(crate) fn build_card_evidence(
    feed: &SymbolEvidence<'_>,
    side: Side,
    decision_at: Ts,
) -> Result<EvidenceLists, BookError> {
    let mut items: BTreeMap<EvidenceSource, EvidenceItem> = BTreeMap::new();
    if let Some(micro) = feed.micro {
        let lists = micro.lists;
        for item in lists.supporting.iter().chain(&lists.conflicting) {
            let Some(stance) = stance(item.verdict) else {
                continue;
            };
            if item.card_side == side {
                let source = micro_source(item.feature);
                items.entry(source).or_insert(EvidenceItem {
                    source,
                    stance,
                    provenance: micro.provenance,
                    available_at: micro.available_at,
                });
            }
        }
    }
    for record in feed
        .providers
        .iter()
        .filter(|record| record.card_side == side)
    {
        if let Some(item) = stance(record.verdict).and_then(|s| provider_item(record, s)) {
            items.entry(item.source).or_insert(item);
        }
    }
    if items.values().any(|item| item.available_at > decision_at) {
        return Err(input_error("evidence available by decision_at (I1)"));
    }
    let (supporting, conflicting) = items
        .into_values()
        .partition(|item| item.stance == EvidenceStance::Supporting);
    Ok((supporting, conflicting))
}
