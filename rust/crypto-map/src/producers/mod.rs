//! Level producers (STRATEGY §3 OBS-03, PLAN I23 C30-01): confirmed swing pivot clusters, volume
//! profile HVN/POC, period levels, daily naked POC, round-number context — each with PIT
//! `available_at` (OBS-04 "PIT 산출 시점").
//!
//! [`build_pit_facts`] reads the finalized MO1·W1·D1·4H·1H bars of one symbol (and 15m bars when a
//! 15m sTF is enabled, D-50), all closed by `decision_at`, and replays them in `available_at`
//! order: every producer anchor becomes a
//! [`MapMember`] when it is available and joins or founds a first-layer [`LevelZone`] of its
//! producer; a zone records one revision at every close that changes it. Nothing is dated before
//! the close that produced it (T02, T49), so the facts of an earlier `decision_at` are the
//! revision prefix of a later run (OBS-04 "revision 시계열 재생 = 일괄 계산 결과"). [`MapReplay`] uses
//! that prefix property: it builds the timeline of a whole range once and advances the zone book
//! close by close, each snapshot equal to [`build_pit_facts`] over the bars closed by it (which is
//! the replay advanced once to its own `decision_at`). The per-card
//! producer list and `map.lookback` are [`crate::members::collect_members`], the sTF views
//! [`crate::views::build_zone_views`] (ARCHITECTURE §1-3).
//!
//! GAPPED bars (the caller passes FINALIZED bars only; a hole in a series is a GAPPED or missing
//! interval, `series`): a hole removes only the outputs whose window contains it and is never
//! filled — a pivot whose `2k + 1` window holds it is not formed (`pivots`); the period holding it
//! has no level and the previous period's levels still retire at its close (`period_levels`); a VP
//! window or session holding it abstains and a naked POC is retired at the first missing hour after
//! its session (`volume`, `naked_poc`); the ATR of the bar after it is `None` ([`crate::atr`]), so
//! members scaled on it are unscaled and counted; a missing bar adds no reaction excursion and no
//! `held_intact` close (`swing`). The rule "≥ 1 GAP minute ⇒ GAPPED" is crypto-data's.
//!
//! | OBS-03 | module | members | lifetime |
//! |---|---|---|---|
//! | #1 swing pivot cluster | [`pivots`] · `swing` | PH HIGH · PL LOW on W1·D1·4H·1H (·15m) | whole history (15m: card lookback + 1 bar) |
//! | #2 volume profile | [`profile`] · `volume` | POC · HVN CENTER, windows 1H·4H, sessions D1·W1·MO1 | until the next window / session |
//! | #3 period levels | `period_levels` | PDH·PDL · PWH·PWL·PWC · PMH·PML·PMC | until the next period close |
//! | #4 daily naked POC | `naked_poc` | CENTER, D1 | until the first visit |
//! | #5 round numbers | [`round_levels`] | none (context partition, pure function) | — |
//!
//! Decisions where the canon is silent (I23), each stated where it is implemented:
//! 1. MO1 has no `map.pivot_k` (§12): MO1 produces no pivots ([`PIVOT_TFS`]).
//! 2. Zone identity (`cluster`): anchors join the nearest live zone of their producer in
//!    `available_at` order, OBS-04 view steps 3~4 (`map.link`, `map.core_cap`) projected to the
//!    first layer on the ATR of the finer of the two timeframes; ids are SHA-256 of the founding
//!    anchor's key, never of a price (`zone`).
//! 3. Zone band (`zone`): swing `max(core span, map.member_w × ATR_TF)` of the representative TF,
//!    padded inward for one-sided clusters; the other producers use the hull of member bands.
//! 4. VP: HVN kind = CENTER and the HVN/LVN rule of Arm A ([`profile`]); session sub-bars 1H for
//!    D1·W1 and 4H for MO1, only the last closed session and window are live (`volume`).
//! 5. Swing lineage (`swing`): one reaction per pivot member, touches deduplicated across
//!    timeframes by overlapping bars, `held_direction`·`held_intact` kept beside the domain zone.
//! 6. First-layer grade, blocking, strength and initial role (`zone`).
//! 7. 15m tier (D-50): 15m bars reach the producers only when the run has a 15m sTF
//!    ([`MapBars::m15`] empty otherwise, so a 1H · 4H run is unchanged). A 15m pivot neither joins
//!    nor founds a zone with a 1H-or-higher member and the reverse (`cluster`, tier isolation), so
//!    enabling a 15m card never moves the first-layer zones, ids, grades or lineage the 1H · 4H
//!    cards read. 15m pivots retire one 15m bar after the 15m card lookback
//!    (`map.m15.lookback`): no other card reads them (views hold no member below their sTF, N7).
use std::collections::BTreeMap;
use std::sync::Arc;

use crypto_domain::bar::Bar;
use crypto_domain::error::ContractError;
use crypto_domain::ids::LevelId;
use crypto_domain::level::{LevelProducer, LevelZone, ReactionRecord};
use crypto_domain::num::{Dur, NumError, Px, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::{Tf, TimeError};

use crate::atr::{AtrError, MapTfAtrs};
use crate::member::MapMember;
use crate::policy::MapPolicy;

mod cluster;
mod naked_poc;
mod observation;
mod period_levels;
pub mod pivots;
pub mod profile;
mod replay;
pub mod round_levels;
mod series;
mod snapshot;
mod stream;
mod swing;
mod volume;
mod zone;

use observation::Timeline;
pub use replay::MapReplaySnapshot;
pub use replay::{BookCounts, MapReplay, ReplayCounts};
use series::SeriesSet;
pub use snapshot::artifact::{deserialize_bar_fields_artifact, serialize_bar_fields_artifact};
pub use stream::{MapStream, MapStreamSnapshot, StreamLimits};

/// Timeframes with pivots: OBS-03 #1 lists MO1·W1·D1·4H·1H, but `map.pivot_k` (§12) has no MO1
/// value and the canon forbids guessing one, so MO1 produces no pivots. 15m (`map.pivot_k` 3)
/// produces pivots only from a non-empty [`MapBars::m15`] (D-50, module decision 7).
pub const PIVOT_TFS: [Tf; 5] = [Tf::W1, Tf::D1, Tf::H4, Tf::H1, Tf::M15];

/// Timeframes with period levels (OBS-03 #3): previous day, week and month.
pub const PERIOD_TFS: [Tf; 3] = [Tf::D1, Tf::W1, Tf::MO1];

/// Timeframes with rolling VP windows (`map.vp_window`, OBS-03 #2).
pub const WINDOW_TFS: [Tf; 2] = [Tf::H1, Tf::H4];

/// Finalized bars of one symbol per map timeframe, each series in time order and closed by
/// `decision_at` (OBS-02 봉 SSOT). An empty series produces nothing for that timeframe.
#[derive(Debug, Clone, Copy)]
pub struct MapBars<'a> {
    pub mo1: &'a [Bar],
    pub w1: &'a [Bar],
    pub d1: &'a [Bar],
    pub h4: &'a [Bar],
    pub h1: &'a [Bar],
    /// 15m bars: empty unless the run has a 15m sTF (D-50, module decision 7).
    pub m15: &'a [Bar],
}

/// Producer input at one decision instant.
#[derive(Debug, Clone, Copy)]
pub struct ProducerInput<'a> {
    pub symbol: Symbol,
    pub decision_at: Ts,
    /// Tick in force at `decision_at` (`InstrumentHistory::spec_at`): the floor of the period-level
    /// width (OBS-03 #3).
    pub tick: Px,
    pub bars: MapBars<'a>,
}

/// Why the producers refused their input.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ProducerError {
    #[error("{tf:?} bar {index}: {rule}")]
    Series {
        tf: Tf,
        index: usize,
        rule: &'static str,
    },
    #[error("{tf:?} is not a map timeframe (MO1·W1·D1·4H·1H·15m)")]
    NotMapTf { tf: Tf },
    #[error("map policy `{key}`: {rule}")]
    Policy {
        key: &'static str,
        rule: &'static str,
    },
    #[error("tick {tick:?} must be positive")]
    Tick { tick: Px },
    #[error("no usable {tf:?} ATR at or before {at:?} for a live zone (zero-volatility window)")]
    AtrUnavailable { tf: Tf, at: Ts },
    #[error("level id {level_id:?} derived twice (digest collision)")]
    LevelIdCollision { level_id: LevelId },
    #[error("zone book: {rule}")]
    Book { rule: &'static str },
    #[error("map replay: {rule}")]
    Replay { rule: &'static str },
    #[error("round numbers: {rule}")]
    RoundScale { rule: &'static str },
    #[error(transparent)]
    Contract(#[from] ContractError),
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Time(#[from] TimeError),
    #[error(transparent)]
    Atr(#[from] AtrError),
}

/// Direction the last rejection went (Arm A `held_direction`): `Up` = a floor held (pivot low
/// closed above the band), `Down` = a ceiling held.
#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, serde::Serialize, serde::Deserialize,
)]
pub enum HeldDirection {
    Up,
    Down,
}

/// `held_direction` · `held_intact` lineage of a pivot cluster (OBS-03 #1). The domain `LevelZone`
/// has no field for it, so it travels beside each revision. It is a lineage fact, not the break
/// judgement (OBS-05 owns CLOSE_BREAK / ACCEPT).
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HeldFacts {
    pub direction: HeldDirection,
    /// Close of the pivot bar of the latest rejection.
    pub held_at: Ts,
    /// No run of `map.held_break_closes` closes through the band since `held_at`.
    pub intact: bool,
}

/// The reaction of one live pivot member (OBS-04 강도 "반응 크기"), keyed like its [`MapMember`]
/// (`tf`, `kind`, `anchor`, `formed_at`). The domain `ReactionRecord` of `LevelZone.reactions`
/// carries no member identity, and the card-scoped parent grade (`members`) must read only the
/// reactions of the card's 4H members.
#[derive(Debug, Clone, Copy)]
pub struct MemberReaction {
    pub tf: Tf,
    pub kind: crate::member::AnchorKind,
    pub anchor: Px,
    pub formed_at: Ts,
    pub reaction: ReactionRecord,
}

impl MemberReaction {
    /// This reaction belongs to `member`.
    pub fn is_of(&self, member: &MapMember) -> bool {
        (self.tf, self.kind, self.anchor, self.formed_at)
            == (member.tf, member.kind, member.anchor, member.formed_at)
    }
}

/// One PIT revision of a first-layer zone.
#[derive(Debug, Clone)]
pub struct ZoneRevision {
    pub zone: LevelZone,
    /// Live pivot members' reactions at this revision (empty once dissolved).
    pub member_reactions: Vec<MemberReaction>,
    /// Pivot clusters only.
    pub held: Option<HeldFacts>,
    /// Every member retired at `zone.available_at` (OBS-05 L18 input); the geometry is the last
    /// live one.
    pub dissolved: bool,
}

/// Revision chain of one first-layer zone, in `available_at` order.
#[derive(Debug, Clone)]
pub struct ZoneLineage {
    level_id: LevelId,
    producer: LevelProducer,
    revisions: Vec<ZoneRevision>,
}

impl ZoneLineage {
    pub fn level_id(&self) -> LevelId {
        self.level_id
    }

    pub fn producer(&self) -> LevelProducer {
        self.producer
    }

    pub fn revisions(&self) -> &[ZoneRevision] {
        &self.revisions
    }

    /// The revision in force at `decision_at` (latest `available_at <= decision_at`, I1).
    pub fn revision_at(&self, decision_at: Ts) -> Option<&ZoneRevision> {
        let known = self
            .revisions
            .partition_point(|revision| revision.zone.available_at <= decision_at);
        known
            .checked_sub(1)
            .and_then(|index| self.revisions.get(index))
    }
}

/// Producer facts at `decision_at` (the `PitFacts` of the v3.1 design §B-8 `collect_members`).
/// The zone lineages are shared with the [`MapReplay`] that produced them (read-only here).
#[derive(Debug, Clone)]
pub struct PitFacts {
    symbol: Symbol,
    decision_at: Ts,
    zones: Arc<Vec<ZoneLineage>>,
    zone_index: Arc<BTreeMap<LevelId, usize>>,
    members: Vec<MapMember>,
    unscaled: u32,
    atrs: MapTfAtrs,
}

impl PitFacts {
    pub fn symbol(&self) -> Symbol {
        self.symbol
    }

    pub fn decision_at(&self) -> Ts {
        self.decision_at
    }

    /// Every zone of the supplied history in founding order, dissolved ones included.
    pub fn zones(&self) -> &[ZoneLineage] {
        &self.zones
    }

    pub fn zone(&self, level_id: LevelId) -> Option<&ZoneLineage> {
        self.zone_index
            .get(&level_id)
            .and_then(|index| self.zones.get(*index))
    }

    /// Members live at `decision_at`, ordered by anchor; each `available_at <= decision_at`.
    pub fn members(&self) -> &[MapMember] {
        &self.members
    }

    /// Anchors dropped because their timeframe had no ATR yet at `available_at` (series warm-up):
    /// without a scale they have no width and no join ruler.
    pub fn unscaled(&self) -> u32 {
        self.unscaled
    }

    /// `map.atr` of every map timeframe in force at `decision_at` ([`MapTfAtrs`]).
    pub fn atrs(&self) -> MapTfAtrs {
        self.atrs
    }
}

/// Runs the OBS-03 producers #1~#4 over `input` (see the module table): the [`MapReplay`] of
/// `input` advanced once to `input.decision_at`.
pub fn build_pit_facts(
    input: &ProducerInput<'_>,
    policy: &MapPolicy,
) -> Result<PitFacts, ProducerError> {
    MapReplay::load(input, policy)?.apply_through(input.decision_at)
}

fn validate_policy(policy: &MapPolicy) -> Result<(), ProducerError> {
    if policy.vp_bins == 0 {
        return Err(ProducerError::Policy {
            key: "vp_bins",
            rule: "at least one bin",
        });
    }
    if policy.held_break_closes == 0 {
        return Err(ProducerError::Policy {
            key: "held_break_closes",
            rule: "at least one close",
        });
    }
    if !policy.m15.is_valid() {
        return Err(ProducerError::Policy {
            key: "map.m15",
            rule: "a positive 15m lookback in days within stf_window_days",
        });
    }
    Ok(())
}

/// How long a pivot of `tf` stays a member (module decision 7): 15m pivots retire one 15m bar
/// after the 15m card lookback, every other timeframe lives through the history (`None`).
fn compute_pivot_lifetime(tf: Tf, policy: &MapPolicy) -> Result<Option<Dur>, ProducerError> {
    if tf != Tf::M15 {
        return Ok(None);
    }
    let days = policy
        .m15
        .read_m15_lookback_days()
        .ok_or(ProducerError::Policy {
            key: "map.m15",
            rule: "a positive 15m lookback in days within stf_window_days",
        })?;
    let bar = Tf::M15.fixed_interval().ok_or(ProducerError::Policy {
        key: "map.m15",
        rule: "15m has a fixed interval",
    })?;
    Ok(Some(
        Dur::DAY.checked_mul(i64::from(days))?.checked_add(bar)?,
    ))
}

/// `policy` bar count for `tf`, refused when absent or zero (no guessing, `BarsPerTf`).
fn read_bar_count(value: Option<u32>, key: &'static str) -> Result<usize, ProducerError> {
    let count = value.ok_or(ProducerError::Policy {
        key,
        rule: "no value for a timeframe the canon requires",
    })?;
    match usize::try_from(count) {
        Ok(count) if count > 0 => Ok(count),
        _ => Err(ProducerError::Policy {
            key,
            rule: "must be at least 1",
        }),
    }
}

fn build_timeline(
    series: &SeriesSet<'_>,
    tick: Px,
    policy: &MapPolicy,
) -> Result<Timeline, ProducerError> {
    let mut timeline = Timeline::default();
    for tf in PIVOT_TFS {
        let tf_series = series.get(tf)?;
        let k = read_bar_count(policy.pivot_k.get(tf), "map.pivot_k")?;
        let lifetime = compute_pivot_lifetime(tf, policy)?;
        pivots::record_pivots(&mut timeline, tf_series, k, lifetime)?;
        timeline.record_bar_closes(tf_series);
    }
    for tf in PERIOD_TFS {
        period_levels::record_period_levels(
            &mut timeline,
            series.get(tf)?,
            tick,
            policy.period_width,
        )?;
    }
    for tf in WINDOW_TFS {
        let window = read_bar_count(policy.vp_window.get(tf), "map.vp_window")?;
        volume::record_window_profiles(&mut timeline, series.get(tf)?, window, policy)?;
    }
    let d1_sessions = volume::build_session_profiles(series.get(Tf::H1)?, Tf::D1, policy)?;
    volume::record_session_members(&mut timeline, &d1_sessions, series.get(Tf::D1)?)?;
    naked_poc::record_naked_pocs(
        &mut timeline,
        &d1_sessions,
        series.get(Tf::H1)?,
        series.get(Tf::D1)?,
    )?;
    let w1_sessions = volume::build_session_profiles(series.get(Tf::H1)?, Tf::W1, policy)?;
    volume::record_session_members(&mut timeline, &w1_sessions, series.get(Tf::W1)?)?;
    let mo1_sessions = volume::build_session_profiles(series.get(Tf::H4)?, Tf::MO1, policy)?;
    volume::record_session_members(&mut timeline, &mo1_sessions, series.get(Tf::MO1)?)?;
    Ok(timeline)
}
