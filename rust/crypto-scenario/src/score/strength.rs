//! D-66 (engine v61) zone-strength feature of the entry score (STRATEGY D-66; 정민님 10-13 "띠에
//! 강도가 다름 … 추세가 실리면 금방 뚫릴수도"). Read from the facts the card pinned at creation
//! (`ScenarioCard::anchor_strength`, D-60: never a re-lookup in the current views). Level stopping
//! power alone measured random on 10-12 (D-45), so the weights start small and the shadow judges
//! (§7-1). Display and score only, never a gate (D-48).
//!
//! - Strong: top member TF ≥ D1, or ≥ 3 swing-pivot members.
//! - Weak: top member TF ≤ the card's sTF and ≤ 1 member in total.
//! - Medium: everything else.
//!
//! Rejection playbooks (TrendPullback · CounterTrend · FailedBreak): strong +1, weak −1. Breakout:
//! breaking a strong zone −1, a weak one +1. Medium and unknown read 0.
//!
//! Spec-silent: "멤버 ≤ 1" of the weak row counts every member (any producer), the stricter of the
//! two readings (fewer zones read weak).
use serde::Serialize;

use crypto_domain::scenario::AnchorStrength;
use crypto_domain::time::Tf;

use super::Playbook;

/// D-66 strength class of an anchor view.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ZoneStrength {
    Strong,
    Medium,
    Weak,
}

/// D-66 class boundaries (all `# unverified initial`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct StrengthPolicy {
    /// A top member TF at or above this is strong: D1.
    pub strong_tf: Tf,
    /// This many swing-pivot members or more is strong: 3.
    pub strong_swing_members: u32,
    /// A top member TF at or below the card's sTF with at most this many members is weak: 1.
    pub weak_members: u32,
}

impl StrengthPolicy {
    /// STRATEGY D-66 values (`# unverified initial`).
    pub const INITIAL: StrengthPolicy = StrengthPolicy {
        strong_tf: Tf::D1,
        strong_swing_members: 3,
        weak_members: 1,
    };
}

/// The class of `strength` on a card of scenario TF `stf` (module docs).
pub fn classify_strength(
    strength: &AnchorStrength,
    stf: Tf,
    policy: &StrengthPolicy,
) -> ZoneStrength {
    if strength.top_tf >= policy.strong_tf || strength.swing_members >= policy.strong_swing_members
    {
        ZoneStrength::Strong
    } else if strength.top_tf <= stf && strength.members <= policy.weak_members {
        ZoneStrength::Weak
    } else {
        ZoneStrength::Medium
    }
}

/// The `strength` feature (module docs): rejection playbooks read the class, Breakout its mirror.
pub(super) fn read_strength(
    strength: Option<AnchorStrength>,
    stf: Tf,
    playbook: Playbook,
    policy: &StrengthPolicy,
) -> i8 {
    let Some(strength) = strength else {
        return 0;
    };
    let class = match classify_strength(&strength, stf, policy) {
        ZoneStrength::Strong => 1,
        ZoneStrength::Medium => 0,
        ZoneStrength::Weak => -1,
    };
    match playbook {
        Playbook::Breakout => -class,
        Playbook::TrendPullback | Playbook::CounterTrend | Playbook::FailedBreak => class,
    }
}
