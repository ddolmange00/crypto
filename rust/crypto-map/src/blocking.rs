//! Blocking table and grade (STRATEGY §3 OBS-04 "blocking 판정표" · "등급과 합류"; PLAN I23 C30-02),
//! including the table's exclusion rows (members below sTF, fatigue τ > τ_max = view steps 1–2)
//! and the `map.mo1 = MISSING` degradation (OBS-02 MO1 row, T41 as narrowed by C30-03).
//!
//! Decisions recorded here (the canon leaves them open):
//! - `map.major_rule` counts 4H *members* (OBS-04 "4H 구성원", not the §12 "터치"). Its reaction
//!   clause reads the parents' `reactions`, held or not; a reaction dated after the decision time is
//!   refused (T49). The card wiring (`members::build_card_views`) passes card-scoped parents whose
//!   `reactions` are exactly their 4H card members' reactions (ATR_4H units); a direct caller of
//!   `views::build_zone_views` must pass parents in the same form.
//! - A member is MAJOR for a period level or pivot with TF ≥ D1 or a MAJOR parent zone, so an
//!   sTF-TF swing member is MINOR exactly when its parent is (fatigue candidates).
//! - A VP POC that is not naked is a magnet (OBS-03 #2), not a blocking-table row: not blocking.
//! - Blocking follows `map.blocking_rule`. D-45 (default): a view blocks by its own members only —
//!   ≥ `min_htf_swings` swing pivots of TF ≥ max(sTF, D1) or one of TF ≥ W1. The OBS-04 parent clause
//!   ("max(자기 멤버 판정, 부모 판정)") keeps deciding the grade, not blocking: a first-layer parent
//!   carries members that lie in its other views or outside every card lookback, so its producer
//!   row would re-block a view none of whose own members is an obstacle. The v58 `TfFloor` arm keeps
//!   the member table of [`is_member_blocking`] and the parent clause.
//! - `MajorOnly` arm: "single" = exactly one swing member above sTF in the view; it blocks only if
//!   the view is MAJOR. Under `TfFloor` the parent verdict is still OR-ed. Under D-45 the arm
//!   changes nothing: a swing cluster always holds a D1+ pivot, which makes the view MAJOR
//!   (`evaluate_member_grade`), so the arm is meaningful only with `TfFloor`.
//! - The MO1 degradation lowers the output grade only; blocking, the arm and the fatigue filter
//!   read grades before it, so a missing MO1 layer never removes an obstacle.
//! - τ counts closes of sTF bars opened after the formation bar; the bars must start at or before
//!   the earliest candidate formation and include the last bar closed at `T` (else refused).
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::bar::Bar;
use crypto_domain::error::ContractError;
use crypto_domain::ids::LevelId;
use crypto_domain::level::{Grade, LevelZone};
use crypto_domain::num::{NumError, Px, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;

use crate::member::{MapMember, MemberSource};
use crate::policy::{BlockingRule, ChurnRule, MajorRule, MapPolicy, SingleHtfPivotBlocking};
use crate::views::{ViewScales, compute_member_band, member_order_key};

/// Why member selection or a blocking / grade verdict was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum BlockingError {
    #[error("map.min_history has no {tf:?} value")]
    MinHistoryUndefined { tf: Tf },
    #[error("D1 history {bars} < {min} bars: the symbol is NOT_READY (OBS-02 D1 row)")]
    D1HistoryShort { bars: u32, min: u32 },
    #[error("member {index}: {rule}")]
    Member { index: usize, rule: &'static str },
    #[error("parent LevelZone {level_id:?}: {rule}")]
    Parent {
        level_id: LevelId,
        rule: &'static str,
    },
    #[error("sTF bar {index}: {rule}")]
    StfBar { index: usize, rule: &'static str },
    #[error("sTF bars: {rule}")]
    StfBars { rule: &'static str },
    #[error("map.churn is on but ε was not supplied")]
    ChurnWithoutEps,
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Contract(#[from] ContractError),
}

/// `map.mo1` tag (OBS-02 MO1 row, T41).
#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, serde::Serialize, serde::Deserialize,
)]
pub enum Mo1Status {
    Ready,
    /// MO1 below its minimum history with D1 complete: grade one step lower, no W1 stand-in.
    Missing,
}

/// C30-03 (confirmed bar counts at `T`): D1 below its minimum = `NOT_READY` (error); MO1 below
/// its minimum with D1 complete = `Missing`.
pub fn evaluate_mo1_status(
    mo1_bars: u32,
    d1_bars: u32,
    policy: &MapPolicy,
) -> Result<Mo1Status, BlockingError> {
    let history = &policy.min_history;
    let d1_min = history
        .d1
        .ok_or(BlockingError::MinHistoryUndefined { tf: Tf::D1 })?;
    let mo1_min = history
        .mo1
        .ok_or(BlockingError::MinHistoryUndefined { tf: Tf::MO1 })?;
    if d1_bars < d1_min {
        let (bars, min) = (d1_bars, d1_min);
        return Err(BlockingError::D1HistoryShort { bars, min });
    }
    Ok(if mo1_bars < mo1_min {
        Mo1Status::Missing
    } else {
        Mo1Status::Ready
    })
}

/// One grade step lower when MO1 is missing (MAJOR → MINOR; MINOR is the lowest grade).
pub const fn apply_mo1_degradation(grade: Grade, mo1: Mo1Status) -> Grade {
    match mo1 {
        Mo1Status::Ready => grade,
        Mo1Status::Missing => Grade::Minor,
    }
}

/// Blocking table row of one member under the v58 `TfFloor` arm. Swing and HVN members block only at
/// TF ≥ max(sTF, D1): anchors and targets are the higher-TF map; 1H/4H structure stays on the map as
/// non-blocking views (decision 2026-10-07 ①, OBS-04 blocking table; room ≥ 1.2R share 61% vs 17% in
/// `session_20261007_zero_trade_design_audit_assets/level_confirm_study.txt`). The D-45 default is
/// a view rule ([`is_strong_swing_cluster`]).
pub fn is_member_blocking(member: &MapMember, stf: Tf) -> bool {
    match member.source {
        MemberSource::SwingPivot | MemberSource::VolumeHvn => member.tf >= stf.max(Tf::D1),
        MemberSource::PeriodHigh | MemberSource::PeriodLow | MemberSource::PeriodClose => {
            member.tf >= Tf::D1
        }
        MemberSource::VolumePoc | MemberSource::NakedPoc | MemberSource::IndicatorLine => false,
    }
}

/// MAJOR for a period level or pivot with TF ≥ D1, or a member of a MAJOR first-layer zone.
pub fn evaluate_member_grade(member: &MapMember, parent: &LevelZone) -> Grade {
    let graded_by_tf = match member.source {
        MemberSource::SwingPivot
        | MemberSource::PeriodHigh
        | MemberSource::PeriodLow
        | MemberSource::PeriodClose => true,
        MemberSource::VolumeHvn
        | MemberSource::VolumePoc
        | MemberSource::NakedPoc
        | MemberSource::IndicatorLine => false,
    };
    if (graded_by_tf && member.tf >= Tf::D1) || parent.grade == Grade::Major {
        Grade::Major
    } else {
        Grade::Minor
    }
}

/// Times the closes went from one side of `[band_lo, band_hi]` to the other; closes inside keep
/// the last side (τ of view step 2, churn crossings).
pub fn compute_crossing_count(
    band_lo: Px,
    band_hi: Px,
    closes: impl IntoIterator<Item = Px>,
) -> u32 {
    let mut last_above: Option<bool> = None;
    let mut crossings = 0u32;
    for close in closes {
        let above = match (close > band_hi, close < band_lo) {
            (true, _) => true,
            (_, true) => false,
            _ => continue,
        };
        if last_above.is_some_and(|last| last != above) {
            crossings = crossings.saturating_add(1);
        }
        last_above = Some(above);
    }
    crossings
}

/// Why a visible member is not in any view.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub enum ExclusionReason {
    /// TF below the card sTF: trigger layer only (OBS-03, N7).
    BelowStf,
    /// sTF-TF MINOR swing member with τ > `map.fatigue_tau_max` (view step 2, T78).
    Fatigue { tau: u32 },
    /// D-48 (`map.view_width = TfCapped`, view step 6): the member's anchor lay in a fragment below
    /// `min_width` that no adjacent stronger view could absorb without growing past the view cap
    /// `max_view_width · A_s`; the views keep their width and the member is listed here instead.
    ViewWidthCap,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ExcludedMember {
    pub member: MapMember,
    pub reason: ExclusionReason,
}

/// Inputs of view steps 1–2.
#[derive(Debug, Clone, Copy)]
pub struct MemberScope<'a> {
    pub symbol: Symbol,
    pub stf: Tf,
    pub decision_at: Ts,
    pub members: &'a [MapMember],
    pub parents: &'a BTreeMap<LevelId, &'a LevelZone>,
    /// Validated with [`validate_stf_bars`].
    pub stf_bars: &'a [Bar],
    pub scales: &'a ViewScales,
}

/// Confirmed bars of one symbol and sTF, closed by `decision_at`, ascending by open.
pub fn validate_stf_bars(
    bars: &[Bar],
    symbol: Symbol,
    stf: Tf,
    decision_at: Ts,
) -> Result<(), BlockingError> {
    let mut previous_open: Option<Ts> = None;
    for (index, bar) in bars.iter().enumerate() {
        let fail = |rule| Err(BlockingError::StfBar { index, rule });
        if bar.tf != stf || bar.series_id.symbol != symbol || !bar.finalized {
            return fail("finalized bar of the view symbol and sTF (provisional = lookahead)");
        }
        if bar.close_time()? > decision_at {
            return fail("bar closes at or before the decision time (I1)");
        }
        if previous_open.is_some_and(|open| open >= bar.open_time) {
            return fail("bars ascend by open_time");
        }
        previous_open = Some(bar.open_time);
    }
    Ok(())
}

pub fn read_parent<'a>(
    parents: &BTreeMap<LevelId, &'a LevelZone>,
    level_id: LevelId,
) -> Result<&'a LevelZone, BlockingError> {
    let rule = "parent LevelZone supplied";
    parents
        .get(&level_id)
        .copied()
        .ok_or(BlockingError::Parent { level_id, rule })
}

/// View steps 1–2: members with `available_at <= T` (I1) and TF ≥ sTF, minus fatigued sTF-TF
/// MINOR swing members (TF > sTF and period levels stay, T78). Returns the kept members in member
/// order and the exclusions.
pub fn select_view_members(
    scope: &MemberScope<'_>,
    policy: &MapPolicy,
) -> Result<(Vec<MapMember>, Vec<ExcludedMember>), BlockingError> {
    let mut seen = BTreeSet::new();
    let (mut visible, mut excluded) = (Vec::new(), Vec::new());
    for (index, member) in scope.members.iter().enumerate() {
        let fail = |rule| Err(BlockingError::Member { index, rule });
        if !member.is_well_formed() || member.symbol != scope.symbol {
            return fail("anchor > 0, formed_at <= available_at, view symbol (T02 · T49)");
        }
        if !seen.insert(member_order_key(member)) {
            return fail("listed once");
        }
        if !member.is_visible_at(scope.decision_at) {
            continue;
        }
        if member.tf < scope.stf {
            let reason = ExclusionReason::BelowStf;
            excluded.push(ExcludedMember {
                member: *member,
                reason,
            });
            continue;
        }
        let parent = read_parent(scope.parents, member.parent)?;
        if parent.symbol != scope.symbol || parent.available_at > scope.decision_at {
            let (level_id, rule) = (member.parent, "view symbol, available at T (lookahead)");
            return Err(BlockingError::Parent { level_id, rule });
        }
        visible.push(*member);
    }
    visible.sort_by_key(member_order_key);
    let kept = apply_fatigue_filter(visible, scope, policy, &mut excluded)?;
    excluded.sort_by_key(|entry| member_order_key(&entry.member));
    Ok((kept, excluded))
}

fn apply_fatigue_filter(
    members: Vec<MapMember>,
    scope: &MemberScope<'_>,
    policy: &MapPolicy,
    excluded: &mut Vec<ExcludedMember>,
) -> Result<Vec<MapMember>, BlockingError> {
    let mut flagged = Vec::with_capacity(members.len());
    for member in members {
        let parent = read_parent(scope.parents, member.parent)?;
        let candidate = member.tf == scope.stf
            && member.source == MemberSource::SwingPivot
            && evaluate_member_grade(&member, parent) == Grade::Minor;
        flagged.push((member, candidate && policy.fatigue_tau_max.is_some()));
    }
    let earliest = flagged
        .iter()
        .filter(|(_, candidate)| *candidate)
        .map(|(m, _)| m.formed_at)
        .min();
    validate_bar_coverage(earliest, scope, policy)?;
    let mut kept = Vec::with_capacity(flagged.len());
    for (member, candidate) in flagged {
        let Some(tau_max) = policy.fatigue_tau_max.filter(|_| candidate) else {
            kept.push(member);
            continue;
        };
        let (lo, hi) = compute_member_band(&member, scope.scales)?;
        let after = scope
            .stf_bars
            .iter()
            .filter(|bar| bar.open_time > member.formed_at);
        let tau = compute_crossing_count(lo, hi, after.map(|bar| bar.close));
        if tau > tau_max {
            let reason = ExclusionReason::Fatigue { tau };
            excluded.push(ExcludedMember { member, reason });
        } else {
            kept.push(member);
        }
    }
    Ok(kept)
}

/// τ and churn must not under-count on a truncated bar slice.
fn validate_bar_coverage(
    fatigue_from: Option<Ts>,
    scope: &MemberScope<'_>,
    policy: &MapPolicy,
) -> Result<(), BlockingError> {
    let churn_window = match policy.churn {
        ChurnRule::On { window_bars, .. } => Some(window_bars as usize),
        ChurnRule::Off => None,
    };
    if fatigue_from.is_none() && churn_window.is_none() {
        return Ok(());
    }
    let fail = |rule| Err(BlockingError::StfBars { rule });
    let bars = scope.stf_bars;
    let (Some(first), Some(last)) = (bars.first(), bars.last()) else {
        return fail("fatigue τ and churn need the confirmed sTF bars");
    };
    let next_close = match scope.stf.fixed_interval() {
        Some(interval) => last.close_time()?.checked_add(interval)?,
        None => return fail("sTF has a fixed interval"),
    };
    if next_close <= scope.decision_at {
        return fail("the last sTF bar closed at the decision time is missing");
    }
    if fatigue_from.is_some_and(|formed| first.open_time > formed) {
        return fail("bars start after a fatigue candidate formed");
    }
    if churn_window.is_some_and(|window| bars.len() < window) {
        return fail("fewer bars than the churn window");
    }
    Ok(())
}

/// Inputs of one view verdict (step 7).
#[derive(Debug, Clone, Copy)]
pub struct VerdictInput<'a> {
    pub stf: Tf,
    pub decision_at: Ts,
    pub lo: Px,
    pub hi: Px,
    /// View members after overlap resolution.
    pub members: &'a [MapMember],
    /// The members the blocking test reads: `members`, or under the D-48 cap with
    /// `map.blocking_scope = CorePart` the core-cap part(s) they were cut from (D-85).
    pub cluster: &'a [MapMember],
    /// First-layer parent of the view anchor member.
    pub view_parent: LevelId,
    pub parents: &'a BTreeMap<LevelId, &'a LevelZone>,
    pub mo1: Mo1Status,
    /// Confirmed sTF bars up to `T`, ascending (churn window).
    pub stf_bars: &'a [Bar],
    /// ε = max(tick, lsm.eps_k · A_s), ceil; needed only while `map.churn` is on.
    pub churn_eps: Option<Px>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ViewVerdict {
    pub grade: Grade,
    pub blocking: bool,
}

/// grade = max(own members, parent); blocking = the `map.blocking_rule` table (D-45: own members
/// only; v58 `TfFloor`: max(own members, parent)); churn (arm) clears blocking; MO1 lowers the grade.
pub fn evaluate_view_verdict(
    input: &VerdictInput<'_>,
    policy: &MapPolicy,
) -> Result<ViewVerdict, BlockingError> {
    let view_parent = read_parent(input.parents, input.view_parent)?;
    let mut raw_grade = view_parent.grade;
    for member in input.members {
        let parent = read_parent(input.parents, member.parent)?;
        if evaluate_member_grade(member, parent) == Grade::Major {
            raw_grade = Grade::Major;
        }
    }
    if raw_grade == Grade::Minor && is_h4_confluence_major(input, &policy.major_rule)? {
        raw_grade = Grade::Major;
    }
    let arm = policy.single_htf_pivot_blocking;
    let rule = policy.blocking_rule;
    let own_blocking = is_own_blocking(input.cluster, input.stf, raw_grade, arm, rule);
    // v58: a first-layer parent carries its producer row only; D-43 holds it to the same D1 floor.
    // D-45 reads the view's own members only (module doc).
    let parent_blocking = rule == BlockingRule::TfFloor
        && view_parent.blocking
        && view_parent.tf >= input.stf.max(Tf::D1);
    let churned = is_churned(input, policy.churn)?;
    Ok(ViewVerdict {
        grade: apply_mo1_degradation(raw_grade, input.mo1),
        blocking: (own_blocking || parent_blocking) && !churned,
    })
}

/// 4H members ≥ `min_h4_members` ∧ a 4H parent reaction ≥ `min_reaction_h4_atr` · ATR_4H.
fn is_h4_confluence_major(
    input: &VerdictInput<'_>,
    rule: &MajorRule,
) -> Result<bool, BlockingError> {
    let h4 = input.members.iter().filter(|member| member.tf == Tf::H4);
    let h4_parents: Vec<LevelId> = h4.map(|member| member.parent).collect();
    if h4_parents.len() < rule.min_h4_members as usize {
        return Ok(false);
    }
    let threshold = rule.min_reaction_h4_atr.to_f64();
    let mut major = false;
    for level_id in h4_parents.into_iter().collect::<BTreeSet<_>>() {
        let parent = read_parent(input.parents, level_id)?;
        for reaction in &parent.reactions {
            if reaction.at > input.decision_at || !reaction.magnitude_f64.is_finite() {
                let rule = "reactions are finite PIT revision values (T49)";
                return Err(BlockingError::Parent { level_id, rule });
            }
            major |= reaction.magnitude_f64.total_cmp(&threshold).is_ge();
        }
    }
    Ok(major)
}

fn is_htf_pivot(member: &MapMember, stf: Tf) -> bool {
    member.source == MemberSource::SwingPivot && member.tf > stf
}

/// D-45 swing cluster: ≥ `min_htf_swings` swing pivots of TF ≥ max(sTF, D1) or one of TF ≥ W1.
pub fn is_strong_swing_cluster(members: &[MapMember], stf: Tf, min_htf_swings: u32) -> bool {
    let swings = || {
        members
            .iter()
            .filter(|member| member.source == MemberSource::SwingPivot)
    };
    let htf = swings()
        .filter(|member| member.tf >= stf.max(Tf::D1))
        .count();
    swings().any(|member| member.tf >= Tf::W1) || htf >= min_htf_swings as usize
}

fn is_own_blocking(
    members: &[MapMember],
    stf: Tf,
    grade: Grade,
    arm: SingleHtfPivotBlocking,
    rule: BlockingRule,
) -> bool {
    let htf_pivots = members
        .iter()
        .filter(|member| is_htf_pivot(member, stf))
        .count();
    let gate_single = arm == SingleHtfPivotBlocking::MajorOnly && htf_pivots == 1;
    match rule {
        BlockingRule::SwingCluster { min_htf_swings } => {
            is_strong_swing_cluster(members, stf, min_htf_swings)
                && !(gate_single && grade == Grade::Minor)
        }
        BlockingRule::TfFloor => members.iter().any(|member| {
            let gated = gate_single && is_htf_pivot(member, stf) && grade == Grade::Minor;
            is_member_blocking(member, stf) && !gated
        }),
    }
}

/// `map.churn` on: ≥ `min_crossings` crossings of `[lo − ε, hi + ε]` by the last `window_bars`
/// sTF closes clear blocking.
fn is_churned(input: &VerdictInput<'_>, rule: ChurnRule) -> Result<bool, BlockingError> {
    let ChurnRule::On {
        window_bars,
        min_crossings,
    } = rule
    else {
        return Ok(false);
    };
    let eps = input.churn_eps.ok_or(BlockingError::ChurnWithoutEps)?;
    let skip = input.stf_bars.len().saturating_sub(window_bars as usize);
    let closes = input.stf_bars.iter().skip(skip).map(|bar| bar.close);
    let (lo, hi) = (input.lo.checked_sub(eps)?, input.hi.checked_add(eps)?);
    Ok(compute_crossing_count(lo, hi, closes) >= min_crossings)
}
