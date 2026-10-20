//! Read-only card views for the trigger / intent layer and the arbitration phase (PLAN I26 → I27:
//! the book hands each card's context to the triggers; ARCHITECTURE §1-3 `arbitrate_symbol`
//! "scenario::book (입력 CampaignView)").
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::ids::CardId;
use crypto_domain::level::LevelEventKey;
use crypto_domain::num::Ts;
use crypto_domain::scenario::{EntryStage, ScenarioCard};
use crypto_domain::symbol::Symbol;

use super::{BookError, ScenarioBook, StepContext};
use crate::arbitrate::{CampaignContext, EntryCardFacts, arbitrate_symbol};
use crate::cards::{StagePlanEntry, TargetPlan};
use crate::pairing::ConsumeKey;
use crate::room_gate::{AnchorGeometry, CardGate};
use crate::ttl::compute_ttl_deadline;

/// Everything a trigger needs about one card; borrowed from the book.
#[derive(Debug, Clone)]
pub struct CardContext<'a> {
    /// Latest revision snapshot (lifecycle, kind/variant, rank, alignment, I, E, targets, tags,
    /// stages, touch binding).
    pub card: &'a ScenarioCard,
    /// Latest package lifecycle assessment; absent/stale cannot authorize runtime entry.
    pub package_review: Option<&'a super::PackageReviewRecord>,
    /// Exact retained cause of the CREATED revision, before the book close when applicable.
    pub created_by: LevelEventKey,
    /// The other card created by the same event (the invalidation watcher, T30), if it passed.
    pub pair: Option<CardId>,
    pub consume: ConsumeKey,
    /// Geometry the card is priced with: the view before TOUCH, the frozen episode after.
    pub anchor: AnchorGeometry,
    /// Gate at creation / last re-pricing: cap (`reference_px`), I, E, aligned `T1_near`,
    /// `order_limit` = `min(cap, p*, cost bound)` (I17), gate reading.
    pub gate: &'a CardGate,
    /// Structural reference of every planned stage (entry band cap / build zone).
    pub stage_plan: &'a [StagePlanEntry],
    pub target_plan: TargetPlan,
    pub filled: &'a BTreeSet<EntryStage>,
    /// The LevelEvent that TRIGGERED the card.
    pub triggered_by: Option<LevelEventKey>,
    /// Close time at which the TTL lapses.
    pub ttl_deadline: Ts,
}

impl ScenarioBook {
    /// The context of an open card (ARMED / TRIGGERED); terminal cards leave the book.
    pub fn read_card(&self, card_id: CardId) -> Result<Option<CardContext<'_>>, BookError> {
        let Some(entry) = self.cards.get(&card_id) else {
            return Ok(None);
        };
        let card = &entry.card;
        // D-80: the TTL origin is the first fill when the book kept it (`apply_fills`, policy
        // `card.scout_ttl_from_fill`), else the creation — the same origin `apply_ttl` expires on,
        // so a card the book holds ARMED is never past its deadline for the entry layer
        // (2026-10-19 pre-build review: a late SCOUT's CONFIRMATION was refused as TtlElapsed).
        let ttl_from = entry.first_fill_at.unwrap_or(card.created_at);
        let ttl_deadline = compute_ttl_deadline(card.scenario_tf, ttl_from, card.ttl_bars)?;
        Ok(Some(CardContext {
            card,
            package_review: entry.package_review.as_ref(),
            created_by: entry.created_by,
            pair: entry.pair,
            consume: entry.consume,
            anchor: entry.anchor,
            gate: &entry.gate,
            stage_plan: &entry.stage_plan,
            target_plan: entry.target_plan,
            filled: &entry.filled,
            triggered_by: entry.triggered_by,
            ttl_deadline,
        }))
    }

    /// Ids of the open cards, ascending.
    pub fn read_open_card_ids(&self) -> Vec<CardId> {
        self.cards.keys().copied().collect()
    }

    /// Arbitration of the cards created or TRIGGERED in the step (per symbol, admission order).
    pub(crate) fn apply_arbitration(&self, ctx: &mut StepContext<'_, '_>) {
        let contexts: Vec<CampaignContext<'_>> =
            ctx.input
                .campaigns
                .iter()
                .map(|view| CampaignContext {
                    view,
                    entry: self.cards.get(&view.entry_card_pin.card_id).map(|entry| {
                        EntryCardFacts {
                            stf: entry.card.scenario_tf,
                            branch: entry.card.branch(),
                        }
                    }),
                })
                .collect();
        let mut by_symbol: BTreeMap<Symbol, Vec<&ScenarioCard>> = BTreeMap::new();
        for card_id in &ctx.touched {
            if let Some(entry) = self.cards.get(card_id).filter(|entry| entry.is_open()) {
                by_symbol
                    .entry(entry.card.symbol)
                    .or_default()
                    .push(&entry.card);
            }
        }
        for cards in by_symbol.values() {
            ctx.out.verdicts.extend(arbitrate_symbol(cards, &contexts));
        }
    }
}
