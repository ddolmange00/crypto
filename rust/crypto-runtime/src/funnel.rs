//! Funnel identity of a run (PLAN I32 C80-08; STRATEGY §10 EVID-01 퍼널 `관측 적격 → 셋업 → 시나리오 →
//! 트리거 → 경제성·용량 → 승인 → 체결 → 보호·관리 → 종결`; review VER-11 "관측 적격 = Σ 단계별 탈락 +
//! 종결 + 진행 중").
//!
//! Unit = one structural opportunity the book evaluated: a creation candidate that became a
//! why-not record (dropped at the scenario stage, by reason) or a card (`ScenarioCreated`). A card
//! is closed by its terminal revision (EXPIRED · INVALIDATED · REPLACED, or a lifecycle that is no
//! longer ARMED / TRIGGERED) and otherwise in progress. Identity checked per run:
//! `observed = Σ dropped + closed + in_progress`, with the per-card invariants (created once,
//! closed at most once, never closed before created) and the cross-check `in_progress` = the
//! books' open cards at the end.
//!
//! Stages after the card (trigger, economics/capacity, approval, effect, fill) are attempts on an
//! open card, not units: their rejection / waiting reasons are counted per stage
//! ([`FunnelLedger::stage_reasons`]) with the campaign counts, and never enter the identity.
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::scenario::ScenarioLifecycle;
use crypto_domain::transition::DurableTransitionKind as K;
use serde::Serialize;

use crate::chain::DurableTransition;
use crate::kernel::campaign::StepDrops;
use crate::kernel::symbol::SymbolStepOut;

pub mod snapshot;
pub use snapshot::FunnelLedgerSnapshot;

/// Funnel of a run so far (module docs).
#[derive(Debug, Clone, Default)]
pub struct FunnelLedger {
    dropped: BTreeMap<String, u64>,
    created: BTreeSet<String>,
    closed: BTreeSet<String>,
    violations: Vec<String>,
    stage_reasons: BTreeMap<(String, String), u64>,
    kinds: BTreeMap<String, u64>,
}

/// The identity report (C80-08).
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct FunnelReport {
    pub observed_eligible: u64,
    pub dropped: BTreeMap<String, u64>,
    pub dropped_total: u64,
    pub closed: u64,
    pub in_progress: u64,
    pub identity_holds: bool,
    /// `in_progress` equals the books' open cards (`None` when not checked).
    pub open_cards_match: Option<bool>,
    pub violations: Vec<String>,
    /// Attempts on open cards by stage and reason (not units).
    pub stage_reasons: BTreeMap<String, u64>,
    /// Durable transitions of the run by kind.
    pub transitions: BTreeMap<String, u64>,
}

fn is_terminal(lifecycle: ScenarioLifecycle) -> bool {
    !matches!(
        lifecycle,
        ScenarioLifecycle::Armed | ScenarioLifecycle::Triggered
    )
}

impl FunnelLedger {
    /// One step: the book's why-not records and revisions, the ⑨ ⑩ drops, the transitions.
    pub fn record_step(
        &mut self,
        transitions: &[DurableTransition],
        outs: &[SymbolStepOut],
        drops: &StepDrops,
    ) {
        for out in outs {
            for line in &out.funnel {
                *self
                    .dropped
                    .entry(format!("scenario:{}", line.reason))
                    .or_insert(0) += 1;
            }
            for line in &out.revisions {
                let card = line.card_id.clone();
                if line.revision_kind == crypto_domain::scenario::ScenarioRevisionKind::Created {
                    if !self.created.insert(card.clone()) {
                        self.violations.push(format!("card {card} created twice"));
                    }
                } else if !self.created.contains(&card) {
                    self.violations
                        .push(format!("card {card} revised before created"));
                }
                if is_terminal(line.lifecycle) && !self.closed.insert(card.clone()) {
                    self.violations.push(format!("card {card} closed twice"));
                }
            }
        }
        for ((stage, reason), count) in drops {
            *self
                .stage_reasons
                .entry((stage.clone(), reason.clone()))
                .or_insert(0) += count;
        }
        for transition in transitions {
            let name = format!("{:?}", transition.kind);
            *self.kinds.entry(name).or_insert(0) += 1;
            if transition.kind == K::CampaignOpened {
                *self
                    .stage_reasons
                    .entry(("campaign".to_string(), "OPENED".to_string()))
                    .or_insert(0) += 1;
            }
        }
    }

    pub fn stage_reasons(&self) -> &BTreeMap<(String, String), u64> {
        &self.stage_reasons
    }

    /// Original creation refusals, separately counted from attempts on existing cards.
    pub fn creation_refusals(&self) -> &BTreeMap<String, u64> {
        &self.dropped
    }

    /// The identity report; `open_cards` = the books' open cards now (cross-check).
    pub fn build_report(&self, open_cards: Option<u64>) -> FunnelReport {
        let dropped_total: u64 = self.dropped.values().sum();
        let observed = dropped_total + self.created.len() as u64;
        let closed = self.closed.len() as u64;
        let in_progress = self.created.difference(&self.closed).count() as u64;
        let mut violations = self.violations.clone();
        for card in self.closed.difference(&self.created) {
            violations.push(format!("card {card} closed but never created"));
        }
        FunnelReport {
            observed_eligible: observed,
            dropped: self.dropped.clone(),
            dropped_total,
            closed,
            in_progress,
            identity_holds: observed == dropped_total + closed + in_progress
                && violations.is_empty(),
            open_cards_match: open_cards.map(|open| open == in_progress),
            violations,
            stage_reasons: self
                .stage_reasons
                .iter()
                .map(|((stage, reason), count)| (format!("{stage}:{reason}"), *count))
                .collect(),
            transitions: self.kinds.clone(),
        }
    }
}
