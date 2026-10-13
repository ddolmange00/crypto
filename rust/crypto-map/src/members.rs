//! Card members (STRATEGY §3 OBS-03 "sTF 카드별 생산자와 탐색 범위", §12 `map.lookback`; ARCHITECTURE
//! §1-3 `collect_members`): which producer members the views of one sTF card see at `T`, and the
//! wiring from the producer facts to the views ([`build_card_views`]).
//!
//! | card | swing pivots (formed within `map.lookback`) | period levels | VP HVN | naked POC |
//! |---|---|---|---|---|
//! | 1H | 1H 7d · 4H 28d · D1 180d · W1 365d | PDH/PDL · PWH/PWL/PWC · PMH/PML/PMC, previous period | 1H window · D1 session | target candidate, D1 lookback |
//! | 4H | 4H 28d · D1 180d · W1 365d · MO1 36 months | same | 4H window · W1 session | — |
//! | 15m (D-50, opt-in) | 15m 2d · 1H 7d · 4H 28d · D1 180d · W1 365d | same | 1H window · D1 session | target candidate, D1 lookback |
//!
//! Decisions (the canon names the producers and ranges, these fix how they are applied):
//! - A lookback bounds the formation: a member stays when `formed_at ≥ T − lookback` (`Days(d)`:
//!   `T − d` days; `Months(m)`: the MO1 open `m` months before the month of `T`), i.e. its bar lies
//!   in the last `lookback` of that timeframe. Only pivots and naked POCs are searched. MO1 forms no
//!   pivot (`producers::PIVOT_TFS`), so the 4H card's MO1 36 months filters nothing today.
//! - Period levels are the previous period: the producers keep exactly the last closed period live
//!   (retired at the next period close, absent when that period is GAPPED); a live period level of
//!   another period is refused as a producer defect, never filtered away.
//! - VP HVN: the live window of the card's window timeframe (the card sTF for 1H · 4H; its range is
//!   `map.vp_window`, not the lookback — 180 4H bars are 30 days, longer than the 4H lookback of 28
//!   days) and the live session of the card's session timeframe. The 15m card (D-50) reads the 1H
//!   window: `map.vp_window` has no 15m value and the canon gives none, so no 15m window exists. The
//!   VP POC (a magnet) is not in the card table, so it is not a member; the MO1 session is in no card.
//! - The naked POC (1H and 15m cards) is bounded by the card's D1 lookback (the producer has no age
//!   expiry).
//! - Card-scoped parent (lead decision 2026-09-26, OBS-04 view step 7 "grade = max(자기 멤버 판정,
//!   부모 판정)" — blocking too under the v58 `TfFloor` arm, D-45 blocking reads own members only —
//!   read together with `map.lookback`): the parent verdict a card sees is
//!   the first-layer grade rule re-run on the parent's *card members* and on the reactions of the
//!   parent's 4H card members (`ZoneRevision::member_reactions`; independent review 2026-09-26:
//!   no representative-TF gate, no reactions of other timeframes). A first-layer zone keeps its members for its whole
//!   history, so without this a pivot older than every lookback (FX-0918-A 03:00: the D1 PL
//!   78,200.2 of 2025-02-28 and the 4H pivots of 2025-04 founding the zones of the 4H highs
//!   78,314.9 and 81,270.5) would make a view MAJOR that none of its visible members supports —
//!   the lookback would bound membership but not grade. Blocking is unchanged (it does not depend
//!   on grade at the first layer).
use std::collections::BTreeSet;

use crypto_domain::bar::Bar;
use crypto_domain::ids::{LevelId, ViewId};
use crypto_domain::level::{Grade, LevelZone};
use crypto_domain::num::{Dur, NumError, Px, Ts};
use crypto_domain::time::{Tf, TimeError, civil_from_days, days_from_civil};

use crate::blocking::{Mo1Status, evaluate_member_grade};
use crate::member::{MapMember, MemberSource};
use crate::policy::{Lookback, MapPolicy};
use crate::producers::{PitFacts, ZoneRevision};
use crate::views::{ViewError, ViewInput, ViewSet, build_zone_views, member_order_key};

/// Why card members or card views were refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum MemberError {
    #[error("sTF {stf:?} is not a scenario timeframe (15m, 1H or 4H)")]
    NotScenarioTf { stf: Tf },
    #[error("producer facts are at {facts:?}, the card asks for {decision_at:?}")]
    DecisionMismatch { facts: Ts, decision_at: Ts },
    #[error("member {index}: {rule}")]
    Member { index: usize, rule: &'static str },
    #[error("parent LevelZone {level_id:?} has no revision at the decision time")]
    Parent { level_id: LevelId },
    #[error(transparent)]
    Time(#[from] TimeError),
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    View(#[from] ViewError),
}

/// Producers of one card besides its lookback table (module table).
struct CardProducers<'p> {
    lookback: &'p [(Tf, Lookback)],
    /// Timeframe of the card's VP window (the card sTF for 1H · 4H, 1H for 15m).
    window_tf: Tf,
    /// Timeframe of the card's VP session.
    session_tf: Tf,
    naked_poc: bool,
}

fn read_card(stf: Tf, policy: &MapPolicy) -> Result<CardProducers<'_>, MemberError> {
    match stf {
        Tf::M15 => Ok(CardProducers {
            lookback: &policy.m15.lookback,
            window_tf: Tf::H1,
            session_tf: Tf::D1,
            naked_poc: true,
        }),
        Tf::H1 => Ok(CardProducers {
            lookback: &policy.lookback.h1_card,
            window_tf: Tf::H1,
            session_tf: Tf::D1,
            naked_poc: true,
        }),
        Tf::H4 => Ok(CardProducers {
            lookback: &policy.lookback.h4_card,
            window_tf: Tf::H4,
            session_tf: Tf::W1,
            naked_poc: false,
        }),
        _ => Err(MemberError::NotScenarioTf { stf }),
    }
}

/// Start of the `lookback` search window at `decision_at` (module rules).
pub fn compute_lookback_start(decision_at: Ts, lookback: Lookback) -> Result<Ts, MemberError> {
    match lookback {
        Lookback::Days(days) => {
            let span = Dur::DAY.checked_mul(i64::from(days))?;
            Ok(decision_at.checked_sub(span)?)
        }
        Lookback::Months(months) => compute_months_back(Tf::MO1.bar_open(decision_at)?, months),
    }
}

/// The MO1 open `months` calendar months before the MO1 open `month_open`.
pub fn compute_months_back(month_open: Ts, months: u32) -> Result<Ts, MemberError> {
    let (year, month, _) = civil_from_days(month_open.0.div_euclid(Dur::DAY.0))?;
    let index = year * 12 + i64::from(month) - 1 - i64::from(months);
    // `rem_euclid(12)` lies in 0..12.
    let (year, month) = (index.div_euclid(12), index.rem_euclid(12) as u32 + 1);
    let days = days_from_civil(year, month, 1)?;
    Ok(Ts(Dur::DAY.checked_mul(days)?.0))
}

/// The members of the `stf` card at `decision_at` (module table) in view member order, each visible
/// at `decision_at` (I1). `facts` must be the producer facts at `decision_at`.
pub fn collect_members(
    decision_at: Ts,
    stf: Tf,
    facts: &PitFacts,
    policy: &MapPolicy,
) -> Result<Vec<MapMember>, MemberError> {
    if facts.decision_at() != decision_at {
        let facts = facts.decision_at();
        return Err(MemberError::DecisionMismatch { facts, decision_at });
    }
    let card = read_card(stf, policy)?;
    let mut members = Vec::new();
    for (index, member) in facts.members().iter().enumerate() {
        if !member.is_visible_at(decision_at) {
            let rule = "available_at <= decision_at (I1)";
            return Err(MemberError::Member { index, rule });
        }
        if is_card_member(member, &card, decision_at, index)? {
            members.push(*member);
        }
    }
    members.sort_by_key(member_order_key);
    Ok(members)
}

fn is_card_member(
    member: &MapMember,
    card: &CardProducers<'_>,
    decision_at: Ts,
    index: usize,
) -> Result<bool, MemberError> {
    let within = |tf: Tf| -> Result<bool, MemberError> {
        match card.lookback.iter().find(|(card_tf, _)| *card_tf == tf) {
            Some((_, lookback)) => {
                Ok(member.formed_at >= compute_lookback_start(decision_at, *lookback)?)
            }
            None => Ok(false),
        }
    };
    match member.source {
        MemberSource::SwingPivot => within(member.tf),
        MemberSource::NakedPoc => Ok(card.naked_poc && within(Tf::D1)?),
        // Overlay members are built beside the views (D-70), never collected from producers.
        MemberSource::IndicatorLine => Ok(false),
        MemberSource::VolumeHvn => Ok(member.tf == card.window_tf || member.tf == card.session_tf),
        MemberSource::VolumePoc => Ok(false),
        MemberSource::PeriodHigh | MemberSource::PeriodLow | MemberSource::PeriodClose => {
            let (tf, formed_at) = (member.tf, member.formed_at);
            if tf.bar_close(formed_at)? != tf.bar_open(decision_at)? {
                let rule = "a live period level is of the previous period";
                return Err(MemberError::Member { index, rule });
            }
            Ok(true)
        }
    }
}

/// Card inputs besides the producer facts (the [`ViewInput`] fields the caller owns).
#[derive(Debug, Clone, Copy)]
pub struct CardViewInput<'a> {
    pub stf: Tf,
    /// Wilder ATR of the confirmed sTF bars at the decision time (`atr::compute_wilder_atr`).
    pub a_s: f64,
    /// The caller's last confirmed price (relative position).
    pub reference_px: Px,
    /// Confirmed sTF bars closed by the decision time, ascending (fatigue τ, churn).
    pub stf_bars: &'a [Bar],
    pub mo1: Mo1Status,
    pub churn_eps: Option<Px>,
    pub role_uncertain: &'a BTreeSet<ViewId>,
}

/// Members and views of one card at the facts' decision time.
#[derive(Debug, Clone)]
pub struct CardMap {
    /// [`collect_members`] output (the view input).
    pub members: Vec<MapMember>,
    pub views: ViewSet,
}

/// [`collect_members`] → parent revisions in force at `T` (I1) → [`build_zone_views`], with the
/// facts' map-TF ATRs at `T` for the D-48 member bands (`PitFacts::atrs`).
pub fn build_card_views(
    facts: &PitFacts,
    card: &CardViewInput<'_>,
    policy: &MapPolicy,
) -> Result<CardMap, MemberError> {
    let decision_at = facts.decision_at();
    let members = collect_members(decision_at, card.stf, facts, policy)?;
    let parents = read_parent_revisions(facts, &members, policy)?;
    let input = ViewInput {
        symbol: facts.symbol(),
        stf: card.stf,
        decision_at,
        a_s: card.a_s,
        reference_px: card.reference_px,
        members: &members,
        parents: &parents,
        stf_bars: card.stf_bars,
        mo1: card.mo1,
        churn_eps: card.churn_eps,
        role_uncertain: card.role_uncertain,
        tf_atrs: facts.atrs(),
    };
    let views = build_zone_views(&input, policy)?;
    Ok(CardMap { members, views })
}

/// The revision in force at the decision time of every distinct parent, by level id, scoped to
/// the card (module rule "Card-scoped parent"): grade from the card members of that parent and the
/// reactions of its 4H card members.
fn read_parent_revisions(
    facts: &PitFacts,
    members: &[MapMember],
    policy: &MapPolicy,
) -> Result<Vec<LevelZone>, MemberError> {
    let decision_at = facts.decision_at();
    let parents: BTreeSet<LevelId> = members.iter().map(|member| member.parent).collect();
    parents
        .into_iter()
        .map(|level_id| {
            let lineage = facts.zone(level_id);
            let revision = lineage.and_then(|lineage| lineage.revision_at(decision_at));
            let revision = revision.ok_or(MemberError::Parent { level_id })?;
            let own: Vec<&MapMember> = members.iter().filter(|m| m.parent == level_id).collect();
            scope_parent(revision, &own, policy)
        })
        .collect()
}

/// The first-layer grade rule (`map.major_rule`, `producers` zone grade) re-run on the card's view
/// of one parent: a D1+ pivot / period card member, or ≥ `min_h4_members` 4H card members with one
/// of *their* reactions ≥ `min_reaction_h4_atr` (ATR_4H units, the member's own ATR). The scoped
/// zone carries exactly those 4H card members' reactions, which the view step-7 confluence reads.
fn scope_parent(
    revision: &ZoneRevision,
    card_members: &[&MapMember],
    policy: &MapPolicy,
) -> Result<LevelZone, MemberError> {
    let mut fields = revision.zone.clone().into_fields();
    let h4_members: Vec<&&MapMember> = card_members.iter().filter(|m| m.tf == Tf::H4).collect();
    fields.reactions = revision
        .member_reactions
        .iter()
        .filter(|reaction| h4_members.iter().any(|member| reaction.is_of(member)))
        .map(|reaction| reaction.reaction)
        .collect();
    fields.grade = Grade::Minor;
    let unscoped = LevelZone::try_from(fields.clone()).map_err(ViewError::from)?;
    let daily = card_members
        .iter()
        .any(|member| evaluate_member_grade(member, &unscoped) == Grade::Major);
    let rule = &policy.major_rule;
    let threshold = rule.min_reaction_h4_atr.to_f64();
    let reacted = fields
        .reactions
        .iter()
        .any(|reaction| reaction.magnitude_f64.total_cmp(&threshold).is_ge());
    if daily || (reacted && h4_members.len() >= rule.min_h4_members as usize) {
        fields.grade = Grade::Major;
    }
    Ok(LevelZone::try_from(fields).map_err(ViewError::from)?)
}

#[cfg(test)]
mod tests {
    use crypto_domain::ids::{LevelId, Revision};
    use crypto_domain::level::{
        LevelProducer, LevelZoneFields, ReactionRecord, Strength, StructuralRole,
    };
    use crypto_domain::symbol::Symbol;

    use super::*;
    use crate::member::AnchorKind;
    use crate::producers::MemberReaction;

    const HOUR: i64 = 3_600_000_000;

    fn pivot(tf: Tf, anchor: i64, formed_h: i64) -> MapMember {
        MapMember {
            parent: LevelId(7),
            symbol: Symbol::BTC,
            tf,
            source: MemberSource::SwingPivot,
            kind: AnchorKind::High,
            anchor: Px(anchor),
            formed_at: Ts(formed_h * HOUR),
            available_at: Ts((formed_h + 20) * HOUR),
        }
    }

    fn reaction_of(member: &MapMember, magnitude_f64: f64) -> MemberReaction {
        MemberReaction {
            tf: member.tf,
            kind: member.kind,
            anchor: member.anchor,
            formed_at: member.formed_at,
            reaction: ReactionRecord {
                at: member.available_at,
                magnitude_f64,
                held: true,
            },
        }
    }

    /// A zone whose representative TF is D1 (an old D1 founder outside every lookback).
    fn revision(member_reactions: Vec<MemberReaction>) -> Result<ZoneRevision, ContractErrorBox> {
        let zone = LevelZone::try_from(LevelZoneFields {
            level_id: LevelId(7),
            revision: Revision(3),
            symbol: Symbol::BTC,
            producer: LevelProducer::SwingPivot,
            tf: Tf::D1,
            lo: Px(90),
            hi: Px(110),
            mid: Px(100),
            formed_at: Ts(0),
            confirmed_at: Ts(HOUR),
            available_at: Ts(1_000 * HOUR),
            touches: Vec::new(),
            reactions: member_reactions.iter().map(|r| r.reaction).collect(),
            structural_role: StructuralRole::Resistance,
            role_history: Vec::new(),
            strength: Strength {
                tf_grade: Tf::D1,
                reaction_x_hold_f64: 0.0,
                touch_fatigue: 0,
                recency: Ts(0),
            },
            blocking: true,
            grade: Grade::Major,
        })?;
        Ok(ZoneRevision {
            zone,
            member_reactions,
            held: None,
            dissolved: false,
        })
    }

    type ContractErrorBox = Box<dyn std::error::Error>;

    /// Independent review 2026-09-26 (S1 × 2): the scoped grade reads the reactions of the card's
    /// 4H members — whatever the full-history representative TF — and nothing else.
    #[test]
    fn scoped_parent_grade_reads_only_the_card_h4_members_reactions() -> Result<(), ContractErrorBox>
    {
        let policy = MapPolicy::v3_initial();
        let (h4_a, h4_b, h1) = (
            pivot(Tf::H4, 100, 900),
            pivot(Tf::H4, 101, 950),
            pivot(Tf::H1, 99, 990),
        );
        let card = [&h4_a, &h4_b, &h1];
        let reacted = revision(vec![reaction_of(&h4_a, 1.2), reaction_of(&h1, 5.0)])?;
        assert_eq!(scope_parent(&reacted, &card, &policy)?.grade, Grade::Major);
        let only_h1 = revision(vec![reaction_of(&h4_a, 0.4), reaction_of(&h1, 5.0)])?;
        let scoped = scope_parent(&only_h1, &card, &policy)?;
        assert_eq!(scoped.grade, Grade::Minor);
        assert_eq!(
            scoped.reactions.len(),
            1,
            "only the 4H card member's reaction is carried"
        );
        Ok(())
    }
}
