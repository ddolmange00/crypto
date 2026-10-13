//! Map member anchors: the hand-off from the level producers (STRATEGY §3 OBS-03) to the sTF views
//! (OBS-04 view step 1). A member is one anchor price of one producer at one timeframe, with the
//! first-layer `LevelZone` it belongs to (`parent`, identity without price) and its PIT times.
//! Views see only members with `available_at <= T` (I1).
//!
//! Not members (OBS-03 / blocking table): VP LVN (pass-through corridor), round numbers (context
//! partition, strength adjustment only), near multi-touch (15m/5m trigger layer only), liquidation
//! pressure zones (strength adjuster only), zones below the card sTF (trigger only, N7). The
//! approach-origin extreme of SB/RF cards is computed by the target step from bars, not produced here.
use crypto_domain::ids::LevelId;
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use serde::{Deserialize, Serialize};

/// Band placement of a member (OBS-04 view step 5): HIGH `[p − w_m, p]` · LOW `[p, p + w_m]` ·
/// CENTER `[p − w_m/2, p + w_m/2]`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum AnchorKind {
    High,
    Low,
    Center,
}

/// What produced the anchor. Decides the blocking row (OBS-04 blocking table) and the grade
/// inputs (`map.major_rule`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum MemberSource {
    /// Confirmed swing pivot of a pivot cluster (OBS-03 #1): PH = HIGH, PL = LOW.
    SwingPivot,
    /// Previous day / week / month high (PDH · PWH · PMH, OBS-03 #3): HIGH.
    PeriodHigh,
    /// Previous day / week / month low (PDL · PWL · PML, OBS-03 #3): LOW.
    PeriodLow,
    /// Week / month close (PWC · PMC, OBS-03 #3): CENTER.
    PeriodClose,
    /// Volume-profile high-volume node (session D1·W1·MO1 or window 1H·4H, OBS-03 #2).
    VolumeHvn,
    /// Volume-profile point of control (OBS-03 #2): CENTER.
    VolumePoc,
    /// Unvisited daily-session POC (OBS-03 #4): CENTER, target candidate, never blocking.
    NakedPoc,
    /// Indicator line of an overlay view (STRATEGY D-70, `crate::overlay`): CENTER, never
    /// blocking, never graded by TF, never a producer member or a structure-strength count.
    IndicatorLine,
}

/// One anchor of one producer at one timeframe (OBS-04 view step 1).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MapMember {
    /// First-layer `LevelZone` this member belongs to (identity without price).
    pub parent: LevelId,
    pub symbol: Symbol,
    /// Producer timeframe of the member.
    pub tf: Tf,
    pub source: MemberSource,
    pub kind: AnchorKind,
    /// Anchor price `p` on the e8 grid.
    pub anchor: Px,
    /// When the underlying structure formed (pivot bar open, period start, session start).
    pub formed_at: Ts,
    /// PIT availability (OBS-04 "PIT 산출 시점" table): pivot = k-th right confirming bar close,
    /// period level = period close, VP = last confirmed bar of the window / session close.
    pub available_at: Ts,
}

impl MapMember {
    /// `anchor > 0` and `formed_at <= available_at` (T02 · T49).
    pub fn is_well_formed(&self) -> bool {
        self.anchor.0 > 0 && self.formed_at <= self.available_at
    }

    /// Visible to a decision at `decision_at` (I1).
    pub fn is_visible_at(&self, decision_at: Ts) -> bool {
        self.available_at <= decision_at
    }
}
