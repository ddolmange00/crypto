//! Steps ⑨ and ⑩ of the kernel (ARCHITECTURE §5-5; STRATEGY §6 MGMT-01 "청산이 신규보다 먼저" ·
//! §8 RISK-03 · RISK-06): per non-frozen symbol in rank order, the pinned theses and the management
//! of filled campaigns ([`manage`]); then the entries of every symbol with one allocation
//! ([`entry`]); then the effect gate and the working-order ticks ([`effects`]). Fills are booked
//! by [`booking`] (called from before-③, ③ and here).
use std::collections::{BTreeMap, BTreeSet};

use crypto_campaign::sizing::{EquityInputs, compute_equity_snapshot};
use crypto_domain::num::{Money, Ts};
use crypto_domain::symbol::Symbol;

use super::state::DecisionState;
use super::symbol::{SymbolLane, SymbolStepOut};
use super::{KernelConfig, KernelError, StepWork};

pub mod booking;
pub mod effects;
pub mod entry;
pub mod manage;
pub mod siblings;

/// Drops of the step by funnel stage and reason (C80-08).
pub type StepDrops = BTreeMap<(String, String), u64>;

/// ⑨ ⑩ of one step.
pub struct StepCampaign<'c> {
    pub(crate) config: &'c KernelConfig,
    pub(crate) btc: &'c [crypto_map::alignment::BtcZoneState],
    pub(crate) at: Ts,
    pub drops: StepDrops,
    /// `PYRAMID` decisions of ⑨ management, planned into entry candidates after the step's equity
    /// snapshot (`entry::pyramid`).
    pub(crate) pending_pyramids: Vec<entry::pyramid::PendingPyramid>,
    pub(crate) pending_scenario_changes: Vec<manage::changes::PendingScenarioChange>,
    pub(crate) readiness: BTreeMap<crypto_domain::ids::CardId, entry::readiness::ReadinessRecord>,
    /// D-65 `rs`: BTC's close change over `entry.score.external_age.rs_window` at this step (BTC
    /// lane's closed 15m bars), set once before the entries; `None` without a BTC lane or bars.
    pub(crate) btc_return: Option<crypto_domain::num::Rate>,
    /// D-65 external readings per symbol, resolved once per step (`entry::external`).
    pub(crate) external: BTreeMap<Symbol, crypto_scenario::score::ExternalReadings>,
    /// D-72 indicator readings per (symbol, card sTF), resolved once per step
    /// (`entry::indicators`).
    pub(crate) indicators:
        BTreeMap<(Symbol, crypto_domain::time::Tf), crypto_scenario::score::IndicatorReadings>,
    /// D-74 readmodel: each card's last score reading at this step (projection only; the kernel
    /// keeps them per open card in `Kernel::card_scores`, no decision reads them).
    pub(crate) scores: BTreeMap<crypto_domain::ids::CardId, CardScore>,
}

/// D-74: one entry-score reading of a card's stage (the reading `TriggerObserved` records when
/// the stage posts), with the stage and the decision time. Display only.
#[derive(Debug, Clone, Copy)]
pub(crate) struct CardScore {
    pub(crate) reading: crypto_scenario::score::ScoreReading,
    pub(crate) stage: crypto_domain::scenario::EntryStage,
    pub(crate) at: Ts,
}

impl<'c> StepCampaign<'c> {
    pub fn new(
        config: &'c KernelConfig,
        at: Ts,
        btc: &'c [crypto_map::alignment::BtcZoneState],
    ) -> StepCampaign<'c> {
        StepCampaign {
            config,
            btc,
            at,
            drops: BTreeMap::new(),
            pending_pyramids: Vec::new(),
            pending_scenario_changes: Vec::new(),
            readiness: BTreeMap::new(),
            btc_return: None,
            external: BTreeMap::new(),
            indicators: BTreeMap::new(),
            scores: BTreeMap::new(),
        }
    }

    /// `decision_at` lies in a D-30 scheduled-macro window (STATE-05; MGMT-07; EXEC-00 취소 조건): risk
    /// increase 0 — no stage posts, management's R10 blocks increase rows, working increase orders are
    /// cancelled. Reduce and protection run as always (I12, T85).
    pub(crate) fn is_in_event_window(&self) -> bool {
        self.config.macro_ctx.is_event_window(self.at)
    }

    pub(crate) fn bump_drop(&mut self, stage: &str, reason: &str) {
        *self
            .drops
            .entry((stage.to_string(), reason.to_string()))
            .or_insert(0) += 1;
    }

    /// Equity snapshot at this barrier (module docs of [`entry`]).
    pub(crate) fn compute_equity(
        &self,
        state: &DecisionState,
        lanes: &[SymbolLane<'_>],
    ) -> Result<Money, KernelError> {
        let error = |e: crypto_domain::num::NumError| KernelError::Campaign(e.to_string());
        let mut realized = state.realized_closed;
        let mut fees = state.fees_closed;
        let mut funding = state.funding_closed;
        let mut unrealized = Money(0);
        for campaign in state.campaigns.values() {
            if campaign.is_open() {
                realized = realized
                    .checked_add(campaign.ledger.realized().map_err(error)?)
                    .map_err(error)?;
                fees = fees
                    .checked_add(campaign.ledger.fees_paid())
                    .map_err(error)?;
                funding = funding
                    .checked_add(campaign.ledger.funding_paid().map_err(error)?)
                    .map_err(error)?;
            }
            // ⚠-14: the mark (official, else the last 1m close at the barrier), else the lane's
            // last 1m close.
            let mark = lanes
                .iter()
                .find(|lane| lane.symbol() == campaign.symbol)
                .and_then(|lane| {
                    lane.read_mark_close_at(self.at)
                        .or_else(|| lane.feed.m1.bars.last().map(|bar| bar.bar.close))
                });
            if let (Some(mark), true) = (mark, campaign.inventory().0 > 0)
                && let Ok(value) = campaign.ledger.unrealized(mark)
            {
                unrealized = unrealized.checked_add(value).map_err(error)?;
            }
        }
        compute_equity_snapshot(&EquityInputs {
            init: self.config.policies.risk.shadow_equity_init,
            realized_pnl: realized,
            fees_paid: fees,
            funding_paid: funding,
            unrealized_at_mark: unrealized,
        })
        .map_err(|e| KernelError::Campaign(e.to_string()))
    }

    /// ⑨ ⑩ (module docs).
    pub fn apply(
        &mut self,
        state: &mut DecisionState,
        lanes: &mut [SymbolLane<'_>],
        outs: &[SymbolStepOut],
        frozen: &BTreeSet<Symbol>,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        let mut manage_effects = Vec::new();
        let mut blocked_cards = BTreeMap::new();
        self.apply_observed_management_revisions(
            state,
            outs,
            &mut manage_effects,
            &mut blocked_cards,
        );
        for (lane, out) in lanes.iter().zip(outs) {
            if frozen.contains(&lane.symbol()) || out.frozen {
                continue;
            }
            let emissions = self.step_theses(state, lane, out)?;
            let outcome = self.manage_campaigns(state, lane, out, &emissions, work)?;
            manage_effects.extend(outcome.effects);
            blocked_cards.extend(outcome.blocked_cards);
        }
        self.apply_management_changes(
            state,
            lanes,
            outs,
            &mut blocked_cards,
            &mut manage_effects,
            work,
        )?;
        // Stop ratchets change emergency fees; allocation consumes the same current book.
        for campaign in state.campaigns.values_mut() {
            super::commitment::refresh(campaign)?;
        }
        let equity = self.compute_equity(state, lanes)?;
        self.btc_return = self.compute_btc_return(lanes);
        let mut candidates = Vec::new();
        // D-61: the current campaign views the entry arbitration reads (`entry::arbitration`).
        let campaign_views = state.build_campaign_views();
        // v61 review #7b: a refusal episode lives only while its card is open in a book.
        let open_cards: BTreeSet<crypto_domain::ids::CardId> = lanes
            .iter()
            .flat_map(|lane| lane.book().read_open_card_ids())
            .collect();
        state
            .arbitration_refused
            .retain(|card_id, _| open_cards.contains(card_id));
        // v61 review #2: a pending carry lives only while its card is open in a book.
        state.pending_carry.retain(|card_id, _| {
            lanes.iter().any(|lane| {
                lane.book()
                    .read_card(*card_id)
                    .ok()
                    .flatten()
                    .is_some_and(|book| {
                        matches!(
                            book.card.lifecycle,
                            crypto_domain::scenario::ScenarioLifecycle::Armed
                                | crypto_domain::scenario::ScenarioLifecycle::Triggered
                        )
                    })
            })
        });
        for (lane, out) in lanes.iter().zip(outs) {
            if state.has_terminal_source_pending(lane.symbol()) {
                self.bump_drop("trigger", crate::kernel::takeover::PENDING_REASON);
                continue;
            }
            if frozen.contains(&lane.symbol()) || out.frozen {
                continue;
            }
            if out.minutes.iter().any(|bar| bar.late) {
                self.bump_drop("trigger", "LATE_BARS_NO_ENTRY");
                continue;
            }
            let arbitration = if self.config.policies.entry.arbitration_gate {
                self.build_arbitration_refusals(state, lane, &campaign_views)?
            } else {
                BTreeMap::new()
            };
            for card_id in lane.book().read_open_card_ids() {
                if let Some(reason) = arbitration.get(&card_id) {
                    // D-61: DENY / ABSORB — no increase stage of this card in this step. The
                    // card's package record carries the verdict (v61 review #7b); the funnel
                    // counts it once, at the minute the refusal starts.
                    if let Some(book) = lane
                        .book()
                        .read_card(card_id)
                        .map_err(|e| KernelError::Campaign(e.to_string()))?
                        && self.assess_card_readiness(state, book.card).is_none()
                    {
                        self.record_input_judgment(
                            card_id,
                            crypto_scenario::bundle::readiness::Judgment::refused(*reason),
                        );
                    }
                    if let std::collections::btree_map::Entry::Vacant(slot) =
                        state.arbitration_refused.entry(card_id)
                    {
                        slot.insert(self.at);
                        self.bump_drop("trigger", reason);
                    }
                    continue;
                }
                state.arbitration_refused.remove(&card_id);
                if let Some(blocks) = blocked_cards.get(&card_id) {
                    if let Some(book) = lane
                        .book()
                        .read_card(card_id)
                        .map_err(|e| KernelError::Campaign(e.to_string()))?
                        && self.assess_card_readiness(state, book.card).is_none()
                    {
                        self.record_input_judgment(
                            card_id,
                            crypto_scenario::bundle::readiness::Judgment::refused(format!(
                                "PACKAGE_MANAGEMENT_INPUTS:{blocks}"
                            )),
                        );
                    }
                    // MGMT-01 R7 · R9 · R10 · R18: the management decision blocked increases of
                    // this campaign in this step, so no BUILD stage posts (the trigger is not
                    // consumed and is evaluated again once the block lifts). The funnel names
                    // the blocks (review S3, 2026-09-29).
                    self.bump_drop("trigger", &format!("MANAGE_INCREASE_BLOCKED:{blocks}"));
                    continue;
                }
                // E-4 (2026-10-14 pre-shadow review): D-58 · D-86 refuse a NEW campaign here,
                // before its trigger is consumed or its SCOUT armed (as D-61 above); refused at
                // approval, the episode's SCOUT could not arm again. The approval keeps the
                // same-step claims and adds D-86 ③ (the campaign's R0_plan is known only after
                // sizing).
                if let Some(book) = lane
                    .book()
                    .read_card(card_id)
                    .map_err(|e| KernelError::Campaign(e.to_string()))?
                    && let Some(reason) = crate::kernel::level_ban::assess_new_campaign(
                        state,
                        &self.config.policies.entry,
                        crate::kernel::level_ban::NewCampaign {
                            campaign_id: entry::campaign_id_of(card_id),
                            symbol: book.card.symbol,
                            side: book.card.side,
                            level_id: book.card.view_id.level_id,
                            zone: crate::kernel::level_ban::read_card_zone(book.card),
                            r0_plan: None,
                        },
                        &BTreeMap::new(),
                        None,
                    )
                {
                    self.bump_drop("trigger", reason);
                    continue;
                }
                // One candidate per posted leg (D-53 SCOUT ladder: up to `card.scout_ladder`).
                let posted = self.evaluate_card_entry(state, lane, card_id, work)?;
                candidates.extend(self.size_entries(state, lane, posted, equity)?);
            }
        }
        for pending in std::mem::take(&mut self.pending_pyramids) {
            let lane = lanes.iter().zip(outs).find(|(lane, out)| {
                !out.frozen
                    && !frozen.contains(&lane.symbol())
                    && state
                        .campaigns
                        .get(&pending.campaign_id)
                        .is_some_and(|c| c.symbol == lane.symbol())
            });
            let Some((lane, out)) = lane else {
                continue;
            };
            if state.has_terminal_source_pending(lane.symbol()) {
                self.bump_drop("pyramid", crate::kernel::takeover::PENDING_REASON);
                continue;
            }
            if out.minutes.iter().any(|bar| bar.late) {
                self.bump_drop("pyramid", "LATE_BARS_NO_ENTRY");
                continue;
            }
            if let Some(candidate) = self.build_pyramid_candidate(state, lane, &pending)? {
                candidates.push(candidate);
            }
        }
        let approved = self.approve_entries(state, equity, candidates, work)?;
        self.apply_effects(state, lanes, manage_effects, approved, work)?;
        self.flush_readiness(work)?;
        self.apply_order_ticks(state, lanes, work)?;
        for campaign in state.campaigns.values_mut() {
            super::commitment::refresh(campaign)?;
        }
        Ok(())
    }
}
