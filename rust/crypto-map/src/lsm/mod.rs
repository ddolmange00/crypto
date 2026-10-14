//! Level state machine (STRATEGY §3 OBS-05, 21 rows L01~L21; ARCHITECTURE.md §1-3 `lsm_on_1m` ·
//! `lsm_on_stf_close`, §2 `LsmState` · `LevelEvent` · Level 역할 불변식; PLAN I24 C40-01~05).
//!
//! One [`LevelTrack`] per `(view_id, sTF)` = the domain [`LsmState`] plus the [`LsmProgress`] the
//! rows need and the domain struct lacks (both checkpointed). [`lsm_on_1m`] applies the range rows
//! (L01 · L02 · L16, `departure_ok` run) on a confirmed 1m bar, or a 5m bar where 1m is missing;
//! [`lsm_on_stf_close`] applies the close rows (L03~L15 · L17~L21) on the sTF close, after the range
//! rows on the sTF range when 1m and 5m are both missing (OBS-05 가격 원천; T61: the events then carry
//! the sTF `bar_ref`, "그 봉 안 체결 0"). [`LsmBook`] owns the tracks of one symbol and sTF.
//! Pure and deterministic: same track, view, bar and policy → same track and events.
//!
//! Row order in the table is precedence; one close-based row per zone per sTF bar. TESTING: L05 →
//! L06 → dwell + 1 (L07 · L08) → L09 at `test_dwell_max`. BROKEN_PROV: L10 → L11 → L14 → L12 → L13
//! at `retest_dwell_max`. HELD: L15 → L17. IDLE: L03 → L21. APPROACHING: L03 → L21 → L04. A view
//! absent at the close's revision: IDLE · APPROACHING → L18; TESTING · HELD · BROKEN_PROV → L19.
//! A GAPPED sTF bar → L20 only. Structural role changes only at ACCEPT (L10 · L11).
//!
//! Decisions (canon silent):
//! - Geometry: IDLE / APPROACHING rows at a close read the view revision built at that close (the
//!   revision L14 re-freezes from, "이번 봉 마감 revision"); intrabar rows read the revision of the
//!   last close. TOUCH (L02 · L03 · L15 · L16) and L14 freeze from that current revision via
//!   `ViewEntry::build_episode_geom`; returning to IDLE / APPROACHING drops the geometry.
//! - Every event carries the track's `episode_id` after its row: the new-episode rows L02 · L03 ·
//!   L14 · L15 · L16 carry the new id (BREAK_FAIL carries the TESTING episode it opens).
//! - `break_id` is monotone per track (T53 "새 break_id" across episodes). `touch_id` has no field
//!   in the contracts: the TOUCH event's idempotency key identifies the touch.
//! - L06 shape precedence SWEEP > REJECT > DEPART: DEPART is "형태 없이" (T58) and a SWEEP bar
//!   usually also meets REJECT; SWEEP is the stricter shape (the whole band pierced).
//! - IDLE / APPROACHING bar lying wholly on the far side of the recorded `a` without touching the
//!   band (only through a hole): no range row — L01's "a = 가격 쪽" would change the side without
//!   ACCEPT — and the close decides L03, else L21 (L03 takes precedence).
//! - L21 condition = close BEYOND for the recorded `a` (ε tolerance as for CLOSE_BREAK; a DEAD close
//!   is not "the other side"). L21 is that bar's one close row (APPROACHING: L04 waits a bar).
//! - The dwell bar that reaches `test_dwell_max` / `retest_dwell_max` emits only TEST_TIMEOUT /
//!   BREAK_VOID. L13 and L14 start TESTING with dwell 0. A BEYOND close below `accept_bars`
//!   (only when `accept_bars > 2`) raises the count, emits nothing and keeps dwell.
//! - `pending_expire` (L19) is sticky. Result transitions = HELD · BREAK_FAIL · ACCEPT ·
//!   TEST_TIMEOUT · LEAVE; with `pending_expire` LEVEL_EXPIRE follows (row L18, the only row that
//!   emits it) and the track is EXPIRED. After TEST_TIMEOUT · LEAVE it is the same close. After a
//!   branch verdict (HELD · BREAK_FAIL · ACCEPT) it is the next close, before any other row and with
//!   no range row in between (`expire_next_close`): L19 runs the frozen band "to the result" so the
//!   verdict can act, and the book expires a level before it triggers on a shared close (T11), the
//!   expired track then leaving the trigger without its track (2026-10-14 pre-shadow review G-1).
//!   The identity-drift re-bind after a verdict waits for that close too. On a vanished zone no new
//!   episode starts:
//!   HELD + BEYOND close expires instead of L15, an intrabar re-touch (L16) is ignored, and
//!   BREAK_FAIL keeps the ending episode (nothing to re-freeze) before expiring.
//! - ROLE_FLIP history entry: from = current structural role (last `to`, else the role tested by
//!   `a`), to = the flipped tested role; none when they are equal (only after L21), so
//!   `role_history` stays a flip chain (domain `LevelZone` check). ACCEPT clears `role_uncertain`.
//! - Separation (L16) and departure (L11) runs: 1m bars count toward `sep_1m`; 5m bars and the sTF
//!   range fallback toward `sep_5m` (a coarser bar wholly outside is at least one 5m bar outside);
//!   any other bar resets the run; `separated` / `departure_ok` latch until the episode changes.
//! - GAPPED sTF bar: CAPABILITY_GAP once; intrabar bars already applied inside it stay applied; the
//!   bar is not marked processed, so a FINALIZED revision delivered before any later bar is applied
//!   in order (LATE); after a later bar it is an ordering error. L03's "직전 종가" = the last
//!   finalized close.
//! - New view: IDLE, `a` from `relative_position`; INSIDE → sTF close ≤ mid → BELOW, else ABOVE
//!   (the NEAR_HALF split of the band). The book drops EXPIRED tracks after the close that expired
//!   them (bounded state; LEVEL_EXPIRE is the durable record); an id seen again later starts a fresh
//!   IDLE track with a new `track_id` (keys cannot collide, see "Track identity").
//! - Identity-drift guard (lead decision 2026-09-26, `drift`): a view id of a rolling member slot
//!   (VP HVN, period level) keeps its id while its band moves. Each track is bound to a band (the
//!   view band at creation, re-bound each close while the new band intersects it). At a FINALIZED
//!   close an IDLE / APPROACHING track whose view band is disjoint from its bound band names a
//!   different level: LEVEL_EXPIRE (row L18) for the old track, then a fresh IDLE track for the new
//!   band (`a` from `relative_position`, INSIDE rule above; `role_history` not carried; new
//!   `track_id`; `episode_id` and `break_id` continue); no close row runs on the fresh track at that
//!   close. TESTING / HELD / BROKEN_PROV keep their frozen geometry (I3); when one returns to IDLE /
//!   APPROACHING at a close, its frozen band is tested against the view band the same way, after
//!   the result events of that close.
//! - Re-freeze guard (lead decision 2026-09-26, same principle: a disjoint band is a different
//!   level): the mid-episode re-freeze rows L14 · L15 · L16 re-freeze from the current view only if
//!   its band intersects the frozen band. A disjoint view counts as vanished for the track (L19:
//!   frozen geometry kept, `pending_expire`, no re-freeze onto the other band); when the episode
//!   then expires at a close where the view exists, the book re-binds a fresh IDLE track to it in
//!   the same close (no second LEVEL_EXPIRE). L02 · L03 freeze only from IDLE / APPROACHING, which
//!   hold no frozen band.
//! - Track identity (lead decisions 2026-09-26): every track has a `LevelTrackId` (digest of its
//!   view id, sTF and creation close; domain `compute_level_track_id`) that events carry and the
//!   idempotency key uses instead of the view id (`LevelEventKey`), so a view id that reappears
//!   with a fresh track cannot collide with the old track's keys. `touch_id` (OBS-05 L02, T60) =
//!   domain `compute_lsm_touch_id` over {track, sTF, episode, touching bar close}, set by every
//!   TOUCH row (L02 · L03 · L15 · L16), kept through the episodes that follow (L13 · L14), cleared
//!   back in IDLE / APPROACHING (and at EXPIRED). Events carry the track's touch after their row;
//!   a row that ends the touch chain (ACCEPT · ROLE_FLIP · TEST_TIMEOUT · LEVEL_LEAVE from HELD ·
//!   LEVEL_EXPIRE after an episode) carries the touch it resolves, so a card joins its result by
//!   `touch_id`; events without touch lineage (L01, L04, L18 of a live track, L21) carry none
//!   (lead decision 2026-09-26). BREAK_VOID and BREAK_FAIL keep the touch.
//! - Track continuity (`continuity`): at a FINALIZED close, before the close rows, a track whose
//!   view id vanished is re-keyed to a newly appeared view id (present, no track) whose band
//!   overlaps its band (frozen band in an episode, else the bound band). Greedy in view-id order,
//!   largest overlap first (tie → smaller view id), each new view claimed once. The re-keyed track
//!   keeps `track_id`, counters, `role_history` and frozen geometry, re-binds its bound band and
//!   clears `pending_expire`, with no event. Unmatched vanished tracks follow L18 / L19; the drift
//!   guards still apply.
//! - Silent expiry: a track that has emitted no `LevelEvent` since its creation expires without
//!   LEVEL_EXPIRE (nothing downstream can reference it; the durable stream carries no map
//!   bookkeeping).
//! - Not here: `lsm_pinned_step` (campaign thesis), approach character ORDERLY / PANIC (recorded
//!   only until R05, inputs missing in the H1 tier).
mod book;
mod book_snapshot;
mod close;
mod continuity;
mod drift;
pub mod geometry;
mod intrabar;
mod pinned;
mod snapshot;
mod work;

use crypto_domain::bar::{Bar, BarRef};
use crypto_domain::error::ContractError;
use crypto_domain::ids::{EpisodeId, compute_level_track_id};
use crypto_domain::level::RelativePosition;
use crypto_domain::level::{ApproachSide, LevelEvent, LsmPhase, LsmRow, LsmState};
use crypto_domain::num::{NumError, Px, Ts};
use crypto_domain::time::Tf;
use serde::{Deserialize, Serialize};

use crate::policy::LsmPolicy;
use crate::views::ViewEntry;
pub use book::{LsmBook, LsmCloseStep};
pub use book_snapshot::LsmBookSnapshot;
pub use drift::apply_identity_drift;
use geometry::PriceRange;
pub use pinned::{PinnedBar, create_pinned_track, lsm_pinned_step};
pub use snapshot::{LevelTrackSnapshot, LevelTrackSnapshotError, LsmStateSnapshot};
use work::{Qualifiers, Work, ZoneSource};

/// The break bar is ACCEPT count #1 (OBS-05 전이표 "`lsm.accept_bars` 2(돌파 봉 = #1)").
const BREAK_BAR_COUNT: u32 = 1;

/// Why an LSM step was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum LsmError {
    #[error("lsm policy: {rule}")]
    Policy { rule: &'static str },
    #[error("lsm input: {rule}")]
    Input { rule: &'static str },
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Contract(#[from] ContractError),
}

fn input_error(rule: &'static str) -> LsmError {
    LsmError::Input { rule }
}

/// Consecutive bars of a separation or departure run by granularity (module doc).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BarRun {
    /// 1m bars (`lsm.sep_1m`).
    pub fine: u32,
    /// 5m bars or sTF range bars (`lsm.sep_5m`).
    pub coarse: u32,
}

impl BarRun {
    fn record_bar(&mut self, coarse: bool) {
        if coarse {
            self.coarse = self.coarse.saturating_add(1);
        } else {
            self.fine = self.fine.saturating_add(1);
        }
    }

    fn is_complete(&self, policy: &LsmPolicy) -> bool {
        self.fine >= policy.sep_1m || self.coarse >= policy.sep_5m
    }
}

/// Band a track is bound to (identity-drift guard, module doc).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BoundBand {
    pub lo: Px,
    pub hi: Px,
}

impl BoundBand {
    fn read_view(view: &ViewEntry) -> BoundBand {
        BoundBand {
            lo: view.view.lo,
            hi: view.view.hi,
        }
    }

    /// No common price (integer `Px`; touching edges intersect).
    fn is_disjoint(&self, other: &BoundBand) -> bool {
        other.hi < self.lo || other.lo > self.hi
    }
}

/// Tracking the rows need beside [`LsmState`] (checkpointed with it).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LsmProgress {
    /// Close time of the last applied finalized sTF bar (idempotency, C40-05).
    pub last_stf_close: Option<Ts>,
    /// Close time of the last applied intrabar bar (or sTF close); older bars are no-ops.
    pub last_intrabar_close: Option<Ts>,
    /// Close time of the last GAPPED sTF bar reported (L20 once per bar).
    pub gap_reported: Option<Ts>,
    /// Close of the last finalized sTF bar (L03 "직전 종가").
    pub prev_stf_close: Option<Px>,
    /// HELD: bars wholly outside the frozen band on the approach side (L16).
    pub separation: BarRun,
    /// HELD: the separation run completed since HELD (L16 "분리 뒤").
    pub separated: bool,
    /// BROKEN_PROV: bars wholly past the retest band (`departure_ok`, L11).
    pub departure: BarRun,
    /// Band the view id is bound to (identity-drift guard); `None` = bind at the next close.
    pub bound: Option<BoundBand>,
    /// The track has emitted a `LevelEvent` since its creation (silent expiry, module doc).
    pub emitted: bool,
    /// L19 completion waits one close: a branch verdict (HELD · BREAK_FAIL · ACCEPT) reached on the
    /// frozen band of a pending-expire track is published on its own close and the next close emits
    /// LEVEL_EXPIRE (module doc; 2026-10-14 pre-shadow review G-1).
    #[serde(default)]
    pub expire_next_close: bool,
    /// An overlay view born on the price (D-70, `Inside` at its first close) waits until a bar
    /// leaves its band before any approach, touch or close row: the line formed on the price, the
    /// price did not come back to it (2026-10-14 pre-shadow review G-4).
    #[serde(default)]
    pub awaiting_departure: bool,
}

/// LSM state of one `(view_id, sTF)` and its tracking.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LevelTrack {
    pub state: LsmState,
    pub progress: LsmProgress,
}

/// Caller context of one step.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LsmContext {
    /// Instrument tick (ε floor, OBS-04).
    pub tick: Px,
    /// `available_at` of the events (≥ the deciding bar's close; live = receipt, replay = PIT).
    pub available_at: Ts,
}

/// Where the range rows of an sTF bar came from (OBS-05 가격 원천).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RangeSource {
    /// 1m (or 5m) bars of this sTF bar were applied through [`lsm_on_1m`].
    Intrabar,
    /// 1m and 5m are both missing: the range rows read the sTF bar at its close (T61).
    StfBar,
}

/// One sTF close.
#[derive(Debug, Clone, Copy)]
pub enum StfClose<'a> {
    /// A FINALIZED sTF bar.
    Closed {
        bar: &'a Bar,
        range_source: RangeSource,
    },
    /// A GAPPED sTF bar (L20).
    Gapped { bar_ref: BarRef },
}

/// Track and events after one step.
pub type LsmOutput = (LevelTrack, Vec<LevelEvent>);

/// `lsm.*` values the rows rely on (a refused policy is an error, never a clipped value).
pub fn validate_lsm_policy(policy: &LsmPolicy) -> Result<(), LsmError> {
    let p = policy;
    let fail = |rule| Err(LsmError::Policy { rule });
    if p.accept_bars <= BREAK_BAR_COUNT {
        return fail("accept_bars counts the break bar as #1, so ACCEPT needs a later bar (T33)");
    }
    if p.retest_dwell_max == 0 || p.test_dwell_max == 0 || p.sep_1m == 0 || p.sep_5m == 0 {
        return fail("dwell limits and separation runs are at least one bar");
    }
    let rates = [
        p.eps_k,
        p.n_arm,
        p.n_leave,
        p.shape_k,
        p.depart_k,
        p.retest_band_k,
        p.eps_uncertainty_c,
    ];
    if rates.iter().any(|rate| rate.0 < 0) || p.n_leave < p.n_arm {
        return fail("rates >= 0 and n_leave >= n_arm (hysteresis)");
    }
    Ok(())
}

fn validate_step(track: &LevelTrack, ctx: &LsmContext, policy: &LsmPolicy) -> Result<(), LsmError> {
    validate_lsm_policy(policy)?;
    if ctx.tick.0 <= 0 {
        return Err(input_error("tick > 0"));
    }
    let history = &track.state.role_history;
    if !history.windows(2).all(|pair| pair[0].to == pair[1].from) {
        return Err(input_error("role_history is a flip chain"));
    }
    Ok(())
}

fn read_range(bar: &Bar) -> PriceRange {
    PriceRange {
        low: bar.low,
        high: bar.high,
        close: bar.close,
    }
}

/// IDLE track of a view first seen at the sTF close `bar` (module doc: initial `a`).
pub fn create_level_track(view: &ViewEntry, bar: &Bar) -> Result<LevelTrack, LsmError> {
    let close_time = bar.close_time()?;
    let a = match view.view.relative_position {
        RelativePosition::Above => ApproachSide::Above,
        RelativePosition::Below => ApproachSide::Below,
        RelativePosition::Inside if bar.close <= view.view.mid => ApproachSide::Below,
        RelativePosition::Inside => ApproachSide::Above,
    };
    let (view_id, stf) = (view.view.view_id, view.view.stf);
    let state = LsmState {
        track_id: compute_level_track_id(view_id, stf, close_time)?,
        view_id,
        stf,
        phase: LsmPhase::Idle,
        a,
        episode_id: EpisodeId(0),
        geom: None,
        break_id: None,
        accept_count: 0,
        dwell: 0,
        retest_count: 0,
        fail_count: 0,
        departure_ok: false,
        pending_expire: false,
        role_uncertain: false,
        role_history: Vec::new(),
        touch_id: None,
    };
    let progress = LsmProgress {
        last_stf_close: Some(close_time),
        last_intrabar_close: Some(close_time),
        prev_stf_close: Some(bar.close),
        bound: Some(BoundBand::read_view(view)),
        awaiting_departure: view_id.is_overlay()
            && view.view.relative_position == RelativePosition::Inside,
        ..LsmProgress::default()
    };
    Ok(LevelTrack { state, progress })
}

/// Range rows on one confirmed 1m bar, or a 5m bar where 1m is missing (OBS-05 가격 원천).
/// `view` = this track's view in the revision in force (`None` only for a vanished zone).
/// A bar at or before the last applied one is a no-op (C40-05).
pub fn lsm_on_1m(
    track: &LevelTrack,
    view: Option<&ViewEntry>,
    bar: &Bar,
    ctx: &LsmContext,
    policy: &LsmPolicy,
) -> Result<LsmOutput, LsmError> {
    step_intrabar(track, ZoneSource::Live(view), bar, ctx, policy)
}

/// [`lsm_on_1m`] on a zone source (live view or pinned geometry).
fn step_intrabar(
    track: &LevelTrack,
    source: ZoneSource<'_>,
    bar: &Bar,
    ctx: &LsmContext,
    policy: &LsmPolicy,
) -> Result<LsmOutput, LsmError> {
    validate_step(track, ctx, policy)?;
    if !matches!(bar.tf, Tf::M1 | Tf::M5) || !bar.finalized {
        return Err(input_error(
            "intrabar bar is a finalized 1m or 5m bar (OBS-05 가격 원천)",
        ));
    }
    let bar_ref = bar.bar_ref()?;
    let last = track.progress.last_intrabar_close;
    if track.state.phase == LsmPhase::Expired || last.is_some_and(|t| bar_ref.close_time <= t) {
        return Ok((track.clone(), Vec::new()));
    }
    if last.is_some_and(|t| bar.open_time < t) {
        return Err(input_error(
            "intrabar bars do not overlap (5m only where 1m is missing)",
        ));
    }
    let mut work = Work {
        track: track.clone(),
        events: Vec::new(),
        bar_ref,
        available_at: ctx.available_at,
        tick: ctx.tick,
        policy,
        resolved_touch: None,
    };
    intrabar::apply_range_rows(&mut work, source, &read_range(bar), bar.tf != Tf::M1)?;
    work.track.progress.last_intrabar_close = Some(bar_ref.close_time);
    Ok((work.track, work.events))
}

/// Close rows on one sTF close (and the range rows on the sTF range under
/// [`RangeSource::StfBar`]). `view` = this track's view in the revision built at this close
/// (`None` = absent: L18 / L19). An already applied close is a no-op (C40-05).
pub fn lsm_on_stf_close(
    track: &LevelTrack,
    view: Option<&ViewEntry>,
    close: StfClose<'_>,
    ctx: &LsmContext,
    policy: &LsmPolicy,
) -> Result<LsmOutput, LsmError> {
    step_stf_close(track, ZoneSource::Live(view), close, ctx, policy)
}

/// [`lsm_on_stf_close`] on a zone source (live view or pinned geometry).
fn step_stf_close(
    track: &LevelTrack,
    source: ZoneSource<'_>,
    close: StfClose<'_>,
    ctx: &LsmContext,
    policy: &LsmPolicy,
) -> Result<LsmOutput, LsmError> {
    validate_step(track, ctx, policy)?;
    match close {
        StfClose::Gapped { bar_ref } => apply_gapped_close(track, bar_ref, ctx, policy),
        StfClose::Closed { bar, range_source } => {
            close::apply_closed_bar(track, source, bar, range_source, ctx, policy)
        }
    }
}

/// L20: no transition, dwell unchanged, CAPABILITY_GAP once per bar.
fn apply_gapped_close(
    track: &LevelTrack,
    bar_ref: BarRef,
    ctx: &LsmContext,
    policy: &LsmPolicy,
) -> Result<LsmOutput, LsmError> {
    if bar_ref.tf != track.state.stf {
        return Err(input_error("GAPPED bar is an sTF bar of the track"));
    }
    let close_time = bar_ref.close_time;
    let p = &track.progress;
    let applied = p.last_stf_close.is_some_and(|t| close_time <= t);
    if track.state.phase == LsmPhase::Expired || applied || p.gap_reported == Some(close_time) {
        return Ok((track.clone(), Vec::new()));
    }
    if p.last_intrabar_close.is_some_and(|t| t > close_time) {
        return Err(input_error(
            "an sTF close is applied before the next bar's intrabar bars",
        ));
    }
    let mut work = Work {
        track: track.clone(),
        events: Vec::new(),
        bar_ref,
        available_at: ctx.available_at,
        tick: ctx.tick,
        policy,
        resolved_touch: None,
    };
    work.record(LsmRow::L20, Qualifiers::default())?;
    work.track.progress.gap_reported = Some(close_time);
    Ok((work.track, work.events))
}
