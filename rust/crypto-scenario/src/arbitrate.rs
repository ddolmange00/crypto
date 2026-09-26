//! Dedupe key, admission key and in-symbol conflict resolution (STRATEGY §5 SC-CORE 생성 조건 ⑥ ·
//! 「심볼 안 충돌 해소」 · 「5심볼 동시 신호 배분」; ARCHITECTURE §1-3 rows `admission_key` ·
//! `arbitrate_symbol`; PLAN I26 C50-04, T70 · T71 · T72). Pure; campaigns arrive only as the
//! previous step's [`CampaignView`] (T137). The greedy allocation over this key is
//! `crypto-campaign::approval::allocate`'s (T73).
//!
//! [`arbitrate_symbol`] rules, first match per candidate:
//! 1. an OPEN/REDUCING campaign of the symbol on the other side → DENY `OPPOSITE_CAMPAIGN_OPEN`
//!    (one-way account, T70; the card itself stays recorded);
//! 2. an OPEN/REDUCING campaign whose target view is on the candidate's level → DENY
//!    `T1_ZONE_OWNED` (the management card owns that zone; PYRAMID ① instead of an entry RB, T71);
//! 3. a live campaign of the symbol on the same side and the same level → ABSORB into it (R 0; the
//!    late card is `HTF_CONFIRMS` / `LTF_CONFIRMS` evidence, T72; also SB-F / RF-F after a flip
//!    while the breakout campaign is open);
//! 4. candidates of the same level and side in one call → the 4H card (then the admission key)
//!    wins, the others are ABSORBed into it (T72 "같은 봉이면 4H");
//! 5. otherwise ADMIT. Opposite-side candidates without a campaign are both admitted: the first
//!    fill occupies the symbol (SC-CORE "위·아래 레벨 동시 ARMED"), after which rule 1 denies.
//!
//! Decisions (canon silent):
//! - "Open campaign" for rules 1–2 = OPEN or REDUCING (a position exists; WORKING has resting
//!   orders only and the first fill decides); for rule 3 and the dedupe guard every non-terminal
//!   lifecycle (PLANNED, WORKING, OPEN, REDUCING) counts — "기존 캠페인 우선".
//! - Levels compare by the parent `level_id` (a 1H and a 4H view of one first-layer zone share it).
//! - The evidence label compares the late card's sTF with the existing one's; equal sTFs (a
//!   same-sTF flip card) get no TF label (`None`).
use std::cmp::Reverse;
use std::collections::BTreeMap;

use crypto_domain::campaign::{CampaignLifecycle, CampaignView};
use crypto_domain::ids::{CampaignId, CardId, LevelId};
use crypto_domain::num::Rate;
use crypto_domain::scenario::{Branch, ScenarioCard};
use crypto_domain::symbol::{Side, Symbol, symbol_rank};
use crypto_domain::time::{Tf, tf_rank};
use crypto_domain::trend::{Alignment, Rank};

/// Dedupe key `(symbol, level_id, side, branch)`, applied across sTFs (⑥).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct DedupeKey {
    pub symbol: Symbol,
    pub level_id: LevelId,
    pub side: Side,
    pub branch: Branch,
}

pub fn dedupe_key(card: &ScenarioCard) -> DedupeKey {
    DedupeKey {
        symbol: card.symbol,
        level_id: card.view_id.level_id,
        side: card.side,
        branch: card.branch(),
    }
}

/// `admission_key = (rank 주>부, alignment WITH>NEUTRAL>AGAINST, net_room_r desc, sTF 4H>1H,
/// symbol BTC·ETH·SOL·XRP·BNB, card_id)`; ascending order = admission order.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct AdmissionKey {
    pub rank: Rank,
    pub alignment: Reverse<Alignment>,
    pub net_room_r: Reverse<Rate>,
    /// `tf_rank`: 4H 3 before 1H 4.
    pub stf_rank: u8,
    pub symbol_rank: u8,
    pub card_id: CardId,
}

pub fn admission_key(card: &ScenarioCard) -> AdmissionKey {
    AdmissionKey {
        rank: card.rank,
        alignment: Reverse(card.alignment),
        net_room_r: Reverse(card.net_room_r),
        stf_rank: tf_rank(card.scenario_tf),
        symbol_rank: symbol_rank(card.symbol),
        card_id: card.card_id,
    }
}

/// Facts about a campaign's entry card the view does not carry (joined by the book).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EntryCardFacts {
    pub stf: Tf,
    pub branch: Branch,
}

/// A campaign as the scenario layer sees it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CampaignContext<'a> {
    pub view: &'a CampaignView,
    /// `None` when the book no longer holds the entry card.
    pub entry: Option<EntryCardFacts>,
}

/// OPEN or REDUCING: a position exists (module decision).
pub fn is_position_open(lifecycle: CampaignLifecycle) -> bool {
    matches!(
        lifecycle,
        CampaignLifecycle::Open | CampaignLifecycle::Reducing
    )
}

/// Every non-terminal lifecycle (module decision).
pub fn is_campaign_live(lifecycle: CampaignLifecycle) -> bool {
    !matches!(
        lifecycle,
        CampaignLifecycle::Closed | CampaignLifecycle::Invalidated
    )
}

/// Evidence label of an absorbed card (T72).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum ConfirmEvidence {
    HtfConfirms,
    LtfConfirms,
}

/// `late` relative to `existing`: higher sTF → HTF_CONFIRMS, lower → LTF_CONFIRMS.
pub fn evaluate_confirm_evidence(late: Tf, existing: Tf) -> Option<ConfirmEvidence> {
    match late.cmp(&existing) {
        std::cmp::Ordering::Greater => Some(ConfirmEvidence::HtfConfirms),
        std::cmp::Ordering::Less => Some(ConfirmEvidence::LtfConfirms),
        std::cmp::Ordering::Equal => None,
    }
}

/// Where an absorbed card went.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Absorber {
    Campaign(CampaignId),
    Card(CardId),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum DenyReason {
    OppositeCampaignOpen,
    T1ZoneOwned,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ArbitrationDecision {
    Admit,
    Deny(DenyReason),
    /// R 0; the card is evidence of `into`.
    Absorb {
        into: Absorber,
        evidence: Option<ConfirmEvidence>,
    },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ArbitrationVerdict {
    pub card_id: CardId,
    pub key: AdmissionKey,
    pub decision: ArbitrationDecision,
}

fn campaign_rule(
    card: &ScenarioCard,
    campaigns: &[CampaignContext<'_>],
) -> Option<ArbitrationDecision> {
    let level = card.view_id.level_id;
    // A card's own campaign (opened by its SCOUT) never blocks or absorbs it.
    let mine = campaigns
        .iter()
        .filter(|c| c.view.symbol == card.symbol && c.view.entry_card_pin.card_id != card.card_id);
    let mine: Vec<&CampaignContext<'_>> = mine.collect();
    if mine
        .iter()
        .any(|c| is_position_open(c.view.lifecycle) && c.view.side != card.side)
    {
        return Some(ArbitrationDecision::Deny(DenyReason::OppositeCampaignOpen));
    }
    if mine
        .iter()
        .any(|c| is_position_open(c.view.lifecycle) && c.view.target_view.level_id == level)
    {
        return Some(ArbitrationDecision::Deny(DenyReason::T1ZoneOwned));
    }
    let same = mine.iter().find(|c| {
        is_campaign_live(c.view.lifecycle)
            && c.view.side == card.side
            && c.view.entry_view.level_id == level
    })?;
    let evidence = same
        .entry
        .and_then(|entry| evaluate_confirm_evidence(card.scenario_tf, entry.stf));
    Some(ArbitrationDecision::Absorb {
        into: Absorber::Campaign(same.view.campaign_id),
        evidence,
    })
}

/// In-symbol conflict resolution (module doc); verdicts in admission-key order.
pub fn arbitrate_symbol(
    candidates: &[&ScenarioCard],
    campaigns: &[CampaignContext<'_>],
) -> Vec<ArbitrationVerdict> {
    let mut ordered: Vec<&ScenarioCard> = candidates.to_vec();
    ordered.sort_by_key(|card| admission_key(card));
    // Winner per (symbol, level, side) among candidates that pass the campaign rules: 4H first,
    // then the admission key.
    let mut winners: BTreeMap<(Symbol, LevelId, Side), &ScenarioCard> = BTreeMap::new();
    let mut verdicts = Vec::with_capacity(ordered.len());
    let mut pending = Vec::new();
    for card in ordered {
        match campaign_rule(card, campaigns) {
            Some(decision) => verdicts.push((card, decision)),
            None => {
                let group = (card.symbol, card.view_id.level_id, card.side);
                let better = |held: &&ScenarioCard| {
                    (tf_rank(card.scenario_tf), admission_key(card))
                        < (tf_rank(held.scenario_tf), admission_key(held))
                };
                match winners.get(&group) {
                    Some(held) if !better(held) => {}
                    _ => {
                        winners.insert(group, card);
                    }
                }
                pending.push(card);
            }
        }
    }
    for card in pending {
        let group = (card.symbol, card.view_id.level_id, card.side);
        let decision = match winners.get(&group) {
            Some(winner) if winner.card_id != card.card_id => ArbitrationDecision::Absorb {
                into: Absorber::Card(winner.card_id),
                evidence: evaluate_confirm_evidence(card.scenario_tf, winner.scenario_tf),
            },
            _ => ArbitrationDecision::Admit,
        };
        verdicts.push((card, decision));
    }
    let mut out: Vec<ArbitrationVerdict> = verdicts
        .into_iter()
        .map(|(card, decision)| ArbitrationVerdict {
            card_id: card.card_id,
            key: admission_key(card),
            decision,
        })
        .collect();
    out.sort_by_key(|verdict| verdict.key);
    out
}
