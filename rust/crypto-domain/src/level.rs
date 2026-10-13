//! Level map contracts: 1-layer zone, 2-layer sTF view, episode geometry, LSM state and events
//! (ARCHITECTURE.md §2 · Level 역할 불변식; STRATEGY §3 OBS-03 · OBS-04 · OBS-05). No IO.
//!
//! Trading meaning (transition conditions, thresholds) lives only in STRATEGY OBS-05; this module
//! fixes the closed vocabularies, the field types and the stated invariants.
use serde::{Deserialize, Serialize};

use crate::bar::BarRef;
use crate::error::{ContractError, ensure};
use crate::ids::{BreakId, EpisodeId, LevelId, LevelTrackId, Revision, TouchId, ViewId};
use crate::num::convert::stat_e8;
use crate::num::{Px, Ts};
use crate::symbol::Symbol;
use crate::time::Tf;

/// Approach direction `a` (OBS-05): `ABOVE` = from above, support test; `BELOW` = from below,
/// resistance test.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ApproachSide {
    Above,
    Below,
}

/// Price position relative to a view; may change as price moves (ARCH §2 Level 역할 불변식).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum RelativePosition {
    Above,
    Inside,
    Below,
}

/// Structural role; changes only through ACCEPT → ROLE_FLIP (L10 · L11), never from the current
/// price position.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum StructuralRole {
    Support,
    Resistance,
}

/// Zone grade (OBS-04 등급과 합류).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Grade {
    Major,
    Minor,
}

/// What a view's band stands for (STRATEGY D-70): a structure zone built from map members, or an
/// indicator line of the overlay layer. The package fact `anchor_line` (D-71) reads it and a card
/// pins the line of its anchor view.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum AnchorLine {
    /// A structure zone of the map (swing pivots, volume profile, period levels).
    Structure,
    /// EMA20 of the scenario TF.
    Ema20,
    /// EMA50 of the scenario TF (1H · 4H).
    Ema50,
    /// VWAP of the UTC day (15m bars).
    SessionVwap,
    /// VWAP of the UTC week from Monday 00:00 (1H bars).
    WeeklyVwap,
    /// VWAP anchored at the last confirmed swing high of the anchor TFs (1H bars).
    AvwapHigh,
    /// VWAP anchored at the last confirmed swing low of the anchor TFs (1H bars).
    AvwapLow,
}

/// Zone producers that create map members (OBS-03 rows 1~4: swing pivot cluster, volume profile
/// HVN/LVN/POC, period levels, daily naked POC). Rows 5~7 (round numbers, near multi-touch,
/// liquidation pressure) are context or correctors, not zone producers.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum LevelProducer {
    SwingPivot,
    VolumeProfile,
    PeriodLevel,
    NakedPoc,
    /// Indicator line of an overlay view (STRATEGY D-70): never a first-layer zone producer.
    IndicatorLine,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TouchRecord {
    pub touch_id: TouchId,
    pub at: Ts,
}

/// Reaction after a touch: size in owning-TF ATR units (statistic) and whether it held.
#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReactionRecord {
    pub at: Ts,
    #[serde(with = "stat_e8")]
    pub magnitude_f64: f64,
    pub held: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RoleChange {
    pub at: Ts,
    pub from: StructuralRole,
    pub to: StructuralRole,
}

/// Strength rank tuple `(TF 등급, 반응 크기 × 유지율, 터치 피로도, 최근성)` (OBS-04): compared
/// lexicographically, never summed into one score.
#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Strength {
    pub tf_grade: Tf,
    #[serde(with = "stat_e8")]
    pub reaction_x_hold_f64: f64,
    pub touch_fatigue: u32,
    pub recency: Ts,
}

fn check_band(lo: Px, mid: Px, hi: Px, object: &'static str) -> Result<(), ContractError> {
    ensure(lo <= mid && mid <= hi, object, "lo <= mid <= hi")
}

fn check_positive_stat(
    value: f64,
    object: &'static str,
    rule: &'static str,
) -> Result<(), ContractError> {
    ensure(value.is_finite() && value > 0.0, object, rule)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LevelZoneFields {
    pub level_id: LevelId,
    pub revision: Revision,
    pub symbol: Symbol,
    pub producer: LevelProducer,
    /// Representative TF = highest member TF.
    pub tf: Tf,
    pub lo: Px,
    pub hi: Px,
    pub mid: Px,
    pub formed_at: Ts,
    pub confirmed_at: Ts,
    pub available_at: Ts,
    pub touches: Vec<TouchRecord>,
    pub reactions: Vec<ReactionRecord>,
    pub structural_role: StructuralRole,
    pub role_history: Vec<RoleChange>,
    pub strength: Strength,
    pub blocking: bool,
    pub grade: Grade,
}

/// Role history is a chain of flips in time order ending at the current role: every entry flips
/// (`from != to`), starts where the previous one ended, and the last `to` is `current`
/// (ARCHITECTURE.md §2 Level 역할 불변식: the role changes only by recorded ROLE_FLIP).
fn is_role_chain(history: &[RoleChange], current: StructuralRole) -> bool {
    history.iter().all(|change| change.from != change.to)
        && history
            .windows(2)
            .all(|pair| pair[0].to == pair[1].from && pair[0].at <= pair[1].at)
        && history.last().is_none_or(|last| last.to == current)
}

fn check_level_zone(fields: &LevelZoneFields) -> Result<(), ContractError> {
    const OBJECT: &str = "LevelZone";
    check_band(fields.lo, fields.mid, fields.hi, OBJECT)?;
    ensure(
        fields.formed_at <= fields.confirmed_at && fields.confirmed_at <= fields.available_at,
        OBJECT,
        "formed_at <= confirmed_at <= available_at (PIT, T02 · T49)",
    )?;
    ensure(
        is_role_chain(&fields.role_history, fields.structural_role),
        OBJECT,
        "role_history is a time-ordered flip chain ending at structural_role (ROLE_FLIP only, T34)",
    )
}

validated_contract!(
    /// 1-layer map zone; identity (`level_id`) is independent of price.
    #[derive(Debug, Clone)]
    LevelZone,
    LevelZoneFields,
    check_level_zone
);

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ZoneViewFields {
    pub view_id: ViewId,
    /// Scenario timeframe of the view (15m, 1H or 4H).
    pub stf: Tf,
    pub lo: Px,
    pub hi: Px,
    pub mid: Px,
    /// `A_s`: Wilder ATR14 of the sTF confirmed bars.
    #[serde(with = "stat_e8")]
    pub a_s_f64: f64,
    pub grade: Grade,
    pub blocking: bool,
    pub relative_position: RelativePosition,
}

/// Scenario timeframes: cards and views exist for 15m, 1H and 4H only (OBS-02; 15m = D-50, a
/// lane only when a package binding opts in — the runtime builds lanes for the run's sTFs).
pub fn is_scenario_tf(tf: Tf) -> bool {
    matches!(tf, Tf::M15 | Tf::H1 | Tf::H4)
}

/// How many timeframes [`is_scenario_tf`] admits: the lane bound of per-(symbol, sTF) tables.
pub const SCENARIO_TF_COUNT: usize = 3;

fn check_zone_view(fields: &ZoneViewFields) -> Result<(), ContractError> {
    const OBJECT: &str = "ZoneView";
    ensure(is_scenario_tf(fields.stf), OBJECT, "sTF is 15m, 1H or 4H")?;
    check_band(fields.lo, fields.mid, fields.hi, OBJECT)?;
    check_positive_stat(fields.a_s_f64, OBJECT, "A_s is finite and > 0")
}

validated_contract!(
    /// 2-layer sTF view: the only geometry LSM and cards see (OBS-04).
    #[derive(Debug, Clone, Copy)]
    ZoneView,
    ZoneViewFields,
    check_zone_view
);

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EpisodeGeomFields {
    pub lo: Px,
    pub hi: Px,
    pub mid: Px,
    /// ε = max(tick, eps_k · A_s), aligned outward (ceil) to the e8 grid.
    pub eps: Px,
    /// `A` = `A_s` frozen at TOUCH.
    #[serde(with = "stat_e8")]
    pub a_f64: f64,
}

fn check_episode_geom(fields: &EpisodeGeomFields) -> Result<(), ContractError> {
    const OBJECT: &str = "EpisodeGeom";
    check_band(fields.lo, fields.mid, fields.hi, OBJECT)?;
    ensure(fields.eps.0 > 0, OBJECT, "eps > 0 (at least one tick)")?;
    check_positive_stat(fields.a_f64, OBJECT, "A is finite and > 0")
}

validated_contract!(
    /// `{lo, hi, mid, ε, A}` frozen at TOUCH and kept in the checkpoint (I3, T62).
    #[derive(Debug, Clone, Copy)]
    EpisodeGeom,
    EpisodeGeomFields,
    check_episode_geom
);

/// Stored LSM phase (OBS-05). ACCEPT and BREAK_FAIL are events, not phases.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum LsmPhase {
    Idle,
    Approaching,
    Testing,
    Held,
    BrokenProv,
    Expired,
}

/// LSM state per `(level_id#sub, sTF)` (OBS-05 상태). Map-internal; checkpointed. `view_id` = the
/// view the track follows now (the book may re-key it to a successor view); `track_id` never
/// changes (lead decision 2026-09-26).
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LsmState {
    pub track_id: LevelTrackId,
    pub view_id: ViewId,
    pub stf: Tf,
    pub phase: LsmPhase,
    pub a: ApproachSide,
    pub episode_id: EpisodeId,
    /// Frozen at TOUCH; `None` before the first touch.
    pub geom: Option<EpisodeGeom>,
    pub break_id: Option<BreakId>,
    pub accept_count: u32,
    pub dwell: u32,
    pub retest_count: u32,
    pub fail_count: u32,
    pub departure_ok: bool,
    pub pending_expire: bool,
    pub role_uncertain: bool,
    pub role_history: Vec<RoleChange>,
    /// Touch of the running episode chain: set by every TOUCH row (L02 · L03 · L15 · L16), kept
    /// through the episodes that follow from it (L13 · L14), cleared back in IDLE / APPROACHING.
    pub touch_id: Option<TouchId>,
}

/// LSM transition rows L01~L21 (OBS-05 전이표).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum LsmRow {
    L01,
    L02,
    L03,
    L04,
    L05,
    L06,
    L07,
    L08,
    L09,
    L10,
    L11,
    L12,
    L13,
    L14,
    L15,
    L16,
    L17,
    L18,
    L19,
    L20,
    L21,
}

/// LevelEvent kinds (ARCHITECTURE.md §2 = OBS-05 L01~L21 "LevelEvent" column). Qualifiers
/// `[GAPPED]`, `{REJECT·SWEEP·DEPART}`, `(RETEST_HOLD)` and `(retest)` are fields of
/// [`LevelEventFields`].
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum LevelEventKind {
    LevelApproach,
    Touch,
    CloseBreak,
    LevelHeld,
    TestTimeout,
    Accept,
    RoleFlip,
    RetestPending,
    BreakVoid,
    BreakFail,
    LevelLeave,
    LevelExpire,
    CapabilityGap,
    RoleUncertain,
}

/// `LEVEL_HELD{REJECT·SWEEP·DEPART}` shape (L06).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum HeldShape {
    Reject,
    Sweep,
    Depart,
}

impl LsmRow {
    /// Events the row emits (OBS-05 "LevelEvent" column; L02 from IDLE also emits the approach).
    /// L07, L08 and L19 emit none.
    pub const fn emitted_kinds(self) -> &'static [LevelEventKind] {
        use LevelEventKind as K;
        match self {
            LsmRow::L01 => &[K::LevelApproach],
            LsmRow::L02 => &[K::LevelApproach, K::Touch],
            LsmRow::L03 | LsmRow::L15 => &[K::Touch, K::CloseBreak],
            LsmRow::L04 | LsmRow::L17 => &[K::LevelLeave],
            LsmRow::L05 => &[K::CloseBreak],
            LsmRow::L06 => &[K::LevelHeld],
            LsmRow::L07 | LsmRow::L08 | LsmRow::L19 => &[],
            LsmRow::L09 => &[K::TestTimeout],
            LsmRow::L10 | LsmRow::L11 => &[K::Accept, K::RoleFlip],
            LsmRow::L12 => &[K::RetestPending],
            LsmRow::L13 => &[K::BreakVoid],
            LsmRow::L14 => &[K::BreakFail],
            LsmRow::L16 => &[K::Touch],
            LsmRow::L18 => &[K::LevelExpire],
            LsmRow::L20 => &[K::CapabilityGap],
            LsmRow::L21 => &[K::RoleUncertain],
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LevelEventFields {
    /// LSM track that emitted the event (stable across view re-keys).
    pub track_id: LevelTrackId,
    /// The track's view at the event (current geometry reference).
    pub view_id: ViewId,
    pub stf: Tf,
    pub kind: LevelEventKind,
    pub lsm_row: LsmRow,
    /// Set iff `kind` is `LEVEL_HELD`.
    pub held_shape: Option<HeldShape>,
    /// `CLOSE_BREAK[GAPPED]` (L03 GAP_THROUGH).
    pub gapped: bool,
    /// `ACCEPT(RETEST_HOLD)` (L11).
    pub retest_hold: bool,
    /// `TOUCH(retest)` (L16).
    pub retest: bool,
    pub episode_id: EpisodeId,
    /// The track's `touch_id` after the row; a row that ends the touch chain (ACCEPT, ROLE_FLIP,
    /// TEST_TIMEOUT, LEAVE, EXPIRE after an episode) carries the touch it resolves; `None` without
    /// touch lineage (lead decision 2026-09-26).
    pub touch_id: Option<TouchId>,
    pub bar_ref: BarRef,
    pub available_at: Ts,
}

fn check_level_event(fields: &LevelEventFields) -> Result<(), ContractError> {
    const OBJECT: &str = "LevelEvent";
    use LevelEventKind as K;
    ensure(is_scenario_tf(fields.stf), OBJECT, "sTF is 15m, 1H or 4H")?;
    ensure(
        fields.lsm_row.emitted_kinds().contains(&fields.kind),
        OBJECT,
        "kind is emitted by lsm_row (OBS-05 전이표)",
    )?;
    ensure(
        fields.held_shape.is_some() == (fields.kind == K::LevelHeld),
        OBJECT,
        "held_shape is set iff kind = LEVEL_HELD",
    )?;
    ensure(
        !fields.gapped || (fields.kind == K::CloseBreak && fields.lsm_row == LsmRow::L03),
        OBJECT,
        "gapped only on the L03 CLOSE_BREAK",
    )?;
    ensure(
        !fields.retest_hold || (fields.kind == K::Accept && fields.lsm_row == LsmRow::L11),
        OBJECT,
        "retest_hold only on the L11 ACCEPT",
    )?;
    ensure(
        !fields.retest || (fields.kind == K::Touch && fields.lsm_row == LsmRow::L16),
        OBJECT,
        "retest only on the L16 TOUCH",
    )?;
    ensure(
        matches!(fields.bar_ref.tf, Tf::M1 | Tf::M5) || fields.bar_ref.tf == fields.stf,
        OBJECT,
        "price source bar is 1m, 5m or the sTF bar (OBS-05 가격 원천)",
    )?;
    ensure(
        fields.kind != K::Touch || fields.touch_id.is_some(),
        OBJECT,
        "a TOUCH carries its touch_id (OBS-05 L02, T60)",
    )?;
    ensure(
        fields.available_at >= fields.bar_ref.close_time,
        OBJECT,
        "available_at >= close of the deciding bar",
    )
}

validated_contract!(
    /// Durable level event; map, cards and campaigns read only these (OBS-05).
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    LevelEvent,
    LevelEventFields,
    check_level_event
);

/// Idempotency key `(track_id, sTF, episode_id, transition, bar_close_time)` (OBS-05 멱등성, T06).
/// `transition` is the event kind: rows L03 · L10 · L11 · L15 emit two events from one bar, so
/// the row number alone would collide. `track_id` replaces the canon's `level_id#sub` (lead
/// decision 2026-09-26): a view id can reappear with a fresh track whose episodes restart, a
/// track id cannot.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LevelEventKey {
    pub track_id: LevelTrackId,
    pub stf: Tf,
    pub episode_id: EpisodeId,
    pub kind: LevelEventKind,
    pub bar_close_time: Ts,
}

impl LevelEvent {
    pub fn idempotency_key(&self) -> LevelEventKey {
        LevelEventKey {
            track_id: self.track_id,
            stf: self.stf,
            episode_id: self.episode_id,
            kind: self.kind,
            bar_close_time: self.bar_ref.close_time,
        }
    }
}
