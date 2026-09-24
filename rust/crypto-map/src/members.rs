//! Card members (STRATEGY §3 OBS-03 "sTF 카드별 생산자와 탐색 범위", §12 `map.lookback`; ARCHITECTURE
//! §1-3 `collect_members`): which producer members the views of one sTF card see at `T`, and the
//! wiring from the producer facts to the views ([`build_card_views`]).
//!
//! | card | swing pivots (formed within `map.lookback`) | period levels | VP HVN | naked POC |
//! |---|---|---|---|---|
//! | 1H | 1H 7d · 4H 28d · D1 180d · W1 365d | PDH/PDL · PWH/PWL/PWC · PMH/PML/PMC, previous period | 1H window · D1 session | target candidate, D1 lookback |
//! | 4H | 4H 28d · D1 180d · W1 365d · MO1 36 months | same | 4H window · W1 session | — |
//!
//! Decisions (the canon names the producers and ranges, these fix how they are applied):
//! - A lookback bounds the formation: a member stays when `formed_at ≥ T − lookback` (`Days(d)`:
//!   `T − d` days; `Months(m)`: the MO1 open `m` months before the month of `T`), i.e. its bar lies
//!   in the last `lookback` of that timeframe. Only pivots and naked POCs are searched. MO1 forms no
//!   pivot (`producers::PIVOT_TFS`), so the 4H card's MO1 36 months filters nothing today.
//! - Period levels are the previous period: the producers keep exactly the last closed period live
//!   (retired at the next period close, absent when that period is GAPPED); a live period level of
//!   another period is refused as a producer defect, never filtered away.
//! - VP HVN: the live window of the card sTF (its range is `map.vp_window`, not the lookback — 180
//!   4H bars are 30 days, longer than the 4H lookback of 28 days) and the live session of the card's
//!   session timeframe. The VP POC (a magnet) is not in the card table, so it is not a member; the
//!   MO1 session is in no card.
//! - The naked POC (1H card) is bounded by the card's D1 lookback (the producer has no age expiry).
use std::collections::BTreeSet;

use crypto_domain::bar::Bar;
use crypto_domain::ids::{LevelId, ViewId};
use crypto_domain::level::LevelZone;
use crypto_domain::num::{Dur, NumError, Px, Ts};
use crypto_domain::time::{Tf, TimeError, civil_from_days, days_from_civil};

use crate::blocking::Mo1Status;
use crate::member::{MapMember, MemberSource};
use crate::policy::{Lookback, MapPolicy};
use crate::producers::PitFacts;
use crate::views::{ViewError, ViewInput, ViewSet, build_zone_views, member_order_key};

/// Why card members or card views were refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum MemberError {
    #[error("sTF {stf:?} is not a scenario timeframe (1H or 4H)")]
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
struct CardProducers {
    lookback: [(Tf, Lookback); 4],
    /// Timeframe of the card's VP session.
    session_tf: Tf,
    naked_poc: bool,
}

fn read_card(stf: Tf, policy: &MapPolicy) -> Result<CardProducers, MemberError> {
    match stf {
        Tf::H1 => Ok(CardProducers {
            lookback: policy.lookback.h1_card,
            session_tf: Tf::D1,
            naked_poc: true,
        }),
        Tf::H4 => Ok(CardProducers {
            lookback: policy.lookback.h4_card,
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
        if is_card_member(member, stf, &card, decision_at, index)? {
            members.push(*member);
        }
    }
    members.sort_by_key(member_order_key);
    Ok(members)
}

fn is_card_member(
    member: &MapMember,
    stf: Tf,
    card: &CardProducers,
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
        MemberSource::VolumeHvn => Ok(member.tf == stf || member.tf == card.session_tf),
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

/// [`collect_members`] → parent revisions in force at `T` (I1) → [`build_zone_views`].
pub fn build_card_views(
    facts: &PitFacts,
    card: &CardViewInput<'_>,
    policy: &MapPolicy,
) -> Result<CardMap, MemberError> {
    let decision_at = facts.decision_at();
    let members = collect_members(decision_at, card.stf, facts, policy)?;
    let parents = read_parent_revisions(facts, &members)?;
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
    };
    let views = build_zone_views(&input, policy)?;
    Ok(CardMap { members, views })
}

/// The revision in force at the decision time of every distinct parent, by level id.
fn read_parent_revisions(
    facts: &PitFacts,
    members: &[MapMember],
) -> Result<Vec<LevelZone>, MemberError> {
    let decision_at = facts.decision_at();
    let parents: BTreeSet<LevelId> = members.iter().map(|member| member.parent).collect();
    parents
        .into_iter()
        .map(|level_id| {
            let lineage = facts.zone(level_id);
            let revision = lineage.and_then(|lineage| lineage.revision_at(decision_at));
            let revision = revision.ok_or(MemberError::Parent { level_id })?;
            Ok(revision.zone.clone())
        })
        .collect()
}
