//! Scenario-book policy values (STRATEGY §12 PARAM-00 `card.*` · `exec.peg_cap` · `exec.slip` ·
//! `fees` · `risk.alignment_mult` · `risk.rank_mult` · `mgmt.emergency_m` ·
//! `mgmt.runner_fraction` · `cost.*`). Every value is `# unverified initial`; the source is the
//! §12 "근거" column quoted on the field. The runtime loads them into this struct (config_hash);
//! kernel code never hard-codes a threshold outside it. ε comes from the map's
//! `crypto_map::policy::LsmPolicy::eps_k` (one source for the LSM and the card).
use crypto_domain::num::{Dur, Rate};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Rank};
use crypto_map::targets::AnchorRule;

use serde::Serialize;
use serde::ser::SerializeStruct;

use crate::risk_geometry::{FeeSchedule, GateThresholds, SlipPolicy};

/// `Rate` of `units` hundredths (`0.25` = `hundredths(25)`).
const fn hundredths(units: i64) -> Rate {
    Rate(units * 1_000_000)
}

/// One value per alignment tag.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct AlignmentTable<T> {
    pub with: T,
    pub neutral: T,
    pub against: T,
}

impl<T: Copy> AlignmentTable<T> {
    pub fn read(&self, alignment: Alignment) -> T {
        match alignment {
            Alignment::With => self.with,
            Alignment::Neutral => self.neutral,
            Alignment::Against => self.against,
        }
    }
}

/// One value per scenario timeframe (15m, 1H, 4H; 15m = D-50). Serialized by its owner with
/// [`serialize_stf_counts`] so the 15m entry at its initial value stays out of the config hash.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StfTable<T> {
    pub m15: T,
    pub h1: T,
    pub h4: T,
}

impl<T: Copy> StfTable<T> {
    /// `None` for a timeframe that is not a scenario timeframe.
    pub fn read(&self, stf: Tf) -> Option<T> {
        match stf {
            Tf::M15 => Some(self.m15),
            Tf::H1 => Some(self.h1),
            Tf::H4 => Some(self.h4),
            _ => None,
        }
    }
}

/// `card.ttl` 15m 24 bars = 6 h (D-50 `# unverified initial`): the 1H count (24 bars = one day),
/// the same bar-count convention as the 1H/4H pair (canon `card.ttl` counts sTF bars, T59).
pub const M15_TTL_BARS: u32 = 24;

/// `cost.expected_hold_bars` 15m 12 bars = 3 h (D-50 `# unverified initial`): the 1H count, the
/// funding/cost horizon of a 15m card is a quarter of the 1H card's 12 h.
pub const M15_EXPECTED_HOLD_BARS: u32 = 12;

/// A `StfTable<u32>` as the field map `{h1, h4}` plus `m15` only when it differs from
/// `m15_initial` (D-50: the baseline 1H · 4H policy bytes do not change; a non-initial 15m value
/// serializes). Destructured so a new field cannot be missed.
pub fn serialize_stf_counts<S: serde::Serializer>(
    table: &StfTable<u32>,
    m15_initial: u32,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    let StfTable { m15, h1, h4 } = *table;
    let with_m15 = m15 != m15_initial;
    let mut map = serializer.serialize_struct("StfTable", if with_m15 { 3 } else { 2 })?;
    map.serialize_field("h1", &h1)?;
    map.serialize_field("h4", &h4)?;
    if with_m15 {
        map.serialize_field("m15", &m15)?;
    } else {
        map.skip_field("m15")?;
    }
    map.end()
}

fn serialize_ttl_bars<S: serde::Serializer>(
    table: &StfTable<u32>,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    serialize_stf_counts(table, M15_TTL_BARS, serializer)
}

fn serialize_expected_hold_bars<S: serde::Serializer>(
    table: &StfTable<u32>,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    serialize_stf_counts(table, M15_EXPECTED_HOLD_BARS, serializer)
}

/// Why a policy was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("scenario policy: {rule}")]
pub struct PolicyError {
    pub rule: &'static str,
}

/// SCOUT · CONFIRMATION entry price rule (hypothesis row 101, `exec.entry_price`; registered
/// 2026-09-30 before any result of it was read). `ZoneCap` = canon ENTRY-19: post-only at the
/// zone edge cap `min(hi + exec.peg_cap·A_s, p*)`. `TriggerClose` = post-only at the last 1m
/// close at the trigger decision, bounded by p* (the room limit) — still a maker order (D-31: no
/// taker entry); it tests whether resting at the zone edge fills only the trades that come back
/// against the entry (session_20260930_entry_diag: filled triggered cards T1-first 30 % vs 55 %
/// for the unfilled ones).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EntryPriceRule {
    ZoneCap,
    TriggerClose,
}

/// `scenario.room_floor_mode`: how the pinned package's `min_room_r` floor joins the alignment row
/// `card.room_min_r` (D-60 ② · D-88). One rule for the card's creation, its repricing, the entry
/// intent, every stage re-gate and the touch re-peg ([`ScenarioPolicy::package_gate_thresholds`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum RoomFloorMode {
    /// Engine v61..v63 (D-60 ②): `max(row, floor)` — a 1.2 package floor covers the WITH 0.8 and
    /// NEUTRAL 1.0 rows, so the D-43 alignment dial acts on AGAINST only.
    MaxOfRowAndFloor,
    /// Engine v64 (D-88): `floor × row[alignment] / row[NEUTRAL]` (the D-43 ratios WITH 0.8 ·
    /// NEUTRAL 1.0 · AGAINST 1.2 → MAJOR/SHORT 0.96 · 1.2 · 1.44), rounded up, and never below
    /// the row itself (a package tightens, never relaxes, the common gate). The win-rate side of
    /// a smaller WITH room is the entry score's job (D-54 expected R ≥ 0), not a second room cut.
    AlignmentScaled,
}

/// Most SCOUT ladder legs `card.scout_ladder` may declare (D-53: upper · middle · lower part of the
/// zone).
pub const MAX_SCOUT_LEGS: usize = 3;

/// `card.scout_ladder` (D-53, 정민님 2026-10-13 "불타기도 물타기도 정해진 시나리오대로"): the SCOUT
/// stage is posted as `legs` resting limits — leg 1 at the existing SCOUT price, legs 2..n deeper in
/// the anchor zone toward the invalidation side — and leg `i` owns `weights[i]` of the SCOUT budget,
/// sized against E on its own, so the loss of every filled leg at E sums to at most the SCOUT
/// budget (deeper leg = shorter distance to E = larger quantity, same risk). A counter-trend
/// (AGAINST) card never ladders ([`ScoutLadder::for_alignment`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct ScoutLadder {
    /// Legs in force, `1..=MAX_SCOUT_LEGS`.
    pub legs: u8,
    /// Share of the SCOUT budget per leg; `weights[..legs]` are > 0 and sum to 1, the rest are 0.
    pub weights: [Rate; MAX_SCOUT_LEGS],
}

impl ScoutLadder {
    /// One SCOUT order at the SCOUT price — the engine v59/v60 arm (`scout_ladder` = 1).
    pub const SINGLE: ScoutLadder = ScoutLadder {
        legs: 1,
        weights: [hundredths(100), Rate(0), Rate(0)],
    };

    /// 30 / 30 / 40 `# unverified initial` (실전 관행 1:2:2 계열, stockbot STR-32;
    /// `session_20261013_pro_pipeline_v60.md` §7-2). The engine v60..v63 arm; the policy hash
    /// leaves the field out at this value, so those arms keep their bytes.
    pub const INITIAL: ScoutLadder = ScoutLadder {
        legs: 3,
        weights: [hundredths(30), hundredths(30), hundredths(40)],
    };

    /// D-90 (engine v64, 정민님 2026-10-20 "권장대로"): 50 / 25 / 25 `# unverified initial` — leg 1
    /// = R0 × s_SCOUT 0.40 × 0.50 = 20 % of R0 (12 % under [`Self::INITIAL`]). Limit-order adverse
    /// selection (Linnainmaa 2010 *J. Finance*; Harris 2003 ch. 14): the deep legs fill on the
    /// trades that run to E, the winners fill leg 1 only (measured first-fill risk / R0 median
    /// 0.28, v60 replay). The per-leg E-loss rule is unchanged, so all legs filled still lose at
    /// most R0 × s_SCOUT at E.
    pub const V64: ScoutLadder = ScoutLadder {
        legs: 3,
        weights: [hundredths(50), hundredths(25), hundredths(25)],
    };

    /// The shares of the legs in force, leg 1 first.
    pub fn weights(&self) -> &[Rate] {
        let legs = usize::from(self.legs).min(MAX_SCOUT_LEGS);
        &self.weights[..legs]
    }

    /// AGAINST cards do not average into a counter-trend reaction (정민님 P2 "하락추세 지지 → 바로
    /// 안 들어가고 지켜보다가"): one leg, today's SCOUT.
    pub fn for_alignment(&self, alignment: Alignment) -> ScoutLadder {
        match alignment {
            Alignment::Against => Self::SINGLE,
            Alignment::With | Alignment::Neutral => *self,
        }
    }

    fn is_default(&self) -> bool {
        *self == Self::INITIAL
    }

    /// `1 ≤ legs ≤ MAX_SCOUT_LEGS`, every leg share > 0, unused slots 0, shares sum to 1.
    pub fn validate(&self) -> Result<(), PolicyError> {
        let legs = usize::from(self.legs);
        if !(1..=MAX_SCOUT_LEGS).contains(&legs) {
            return Err(PolicyError {
                rule: "scout_ladder legs in [1, 3]",
            });
        }
        let (used, unused) = self.weights.split_at(legs);
        if !used.iter().all(|w| w.0 > 0) || !unused.iter().all(|w| w.0 == 0) {
            return Err(PolicyError {
                rule: "scout_ladder leg shares > 0, unused slots 0",
            });
        }
        let total: i128 = used.iter().map(|w| i128::from(w.0)).sum();
        if total != i128::from(hundredths(100).0) {
            return Err(PolicyError {
                rule: "scout_ladder leg shares sum to 1",
            });
        }
        Ok(())
    }
}

/// The book's policy (module doc). `Serialize` = the canonical field map of the replay
/// `config_hash` (ARCHITECTURE §5-6); `slip` and `fees` are written field by field below.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct ScenarioPolicy {
    /// `card.room_min_r` WITH 0.8 · NEUTRAL 1.0 · AGAINST 1.2 R_E (D-24).
    pub room_min_r: AlignmentTable<Rate>,
    /// `card.cost_multiple` 3 × round-trip cost (구 PARAM-00).
    pub cost_multiple: Rate,
    /// `card.ttl` 1H 24 · 4H 30 sTF bars (구 PARAM-00) · 15m 24 ([`M15_TTL_BARS`], D-50).
    #[serde(serialize_with = "serialize_ttl_bars")]
    pub ttl_bars: StfTable<u32>,
    /// `card.build_zone` 0.5 × A_s: CONVICTION build zone `[hi, hi + 0.5·A_s]` (ENTRY-11).
    pub build_zone_k: Rate,
    /// `card.tf_conflict_bars` 24 sTF bars (v3.1 설계 contract안).
    pub tf_conflict_bars: u32,
    /// `exec.peg_cap` 0.15 × A_s: entry cap = edge ± 0.15·A_s (ENTRY-19). The single declaration
    /// of the key: the card gate reads it here and the entry intent receives it as
    /// `intent::IntentRequest::peg_cap_k` (절제 ⑩).
    pub peg_cap_k: Rate,
    /// `exec.slip` (v3.1 설계 contract안).
    #[serde(serialize_with = "serialize_slip")]
    pub slip: SlipPolicy,
    /// `fees` maker 0.0002 · taker 0.0005 (`app/fees.py:57-58`).
    #[serde(serialize_with = "serialize_fees")]
    pub fees: FeeSchedule,
    /// `mgmt.emergency_m` 0.1 × A_pin (ENTRY-04 · MGMT-02).
    pub emergency_m: Rate,
    /// `mgmt.trail_emergency_m` 0.25 × A_pin (D-62 ②, ε scale S:293, `# unverified initial`): the
    /// `E_rt` buffer once `S_close` is beyond the average entry on the profit side
    /// (`crypto_campaign::ratchet::compute_realtime_candidate`); before that `emergency_m` holds.
    /// The v59/v60 arm sets it equal to `emergency_m`. Left out of the config hash at 0.25.
    #[serde(skip_serializing_if = "is_trail_emergency_m_default")]
    pub trail_emergency_m: Rate,
    /// `mgmt.trail_stop_reason` (D-62 ①, `# unverified initial`): an `E_rt` fill while `S_close`
    /// is beyond the average entry on the profit side closes as `TRAIL_STOP`, else `EMERGENCY`.
    /// `false` = the v59/v60 arm (every `E_rt` fill is `EMERGENCY`). Left out of the config hash
    /// at its default.
    #[serde(skip_serializing_if = "is_trail_stop_reason_default")]
    pub trail_stop_reason: bool,
    /// `risk.alignment_mult` 1.0 / 0.7 / 0.5 (구 PARAM-00, 클램프 삭제).
    pub alignment_mult: AlignmentTable<Rate>,
    /// `risk.rank_mult` PRIMARY 1.0 (구 PARAM-00).
    pub rank_mult_primary: Rate,
    /// `risk.rank_mult` SECONDARY 0.7 (구 PARAM-00).
    pub rank_mult_secondary: Rate,
    /// `mgmt.runner_fraction` WITH 0.75 · NEUTRAL 0.4 · AGAINST 0 (구 PARAM-00; AGAINST = T1 전량,
    /// T37; 절제 ⑤ ⑬; WITH 0.6 → 0.75 = D-92, engine v64; 0.6 = the v63 arm
    /// [`Self::before_v64`]). The single declaration of the key: the card target plan reads it
    /// here and campaign management receives the pinned table
    /// (`crypto_campaign::manage::TargetFacts`).
    pub runner_fraction: AlignmentTable<Rate>,
    /// `cost.expected_hold_bars` 1H 12 · 4H 18 sTF bars (v3.1 설계 contract안) · 15m 12
    /// ([`M15_EXPECTED_HOLD_BARS`], D-50).
    #[serde(serialize_with = "serialize_expected_hold_bars")]
    pub expected_hold_bars: StfTable<u32>,
    /// `cost.funding_fallback` 0.01 % per funding interval, paid (§21-3).
    pub funding_fallback: Rate,
    /// The 8 h funding interval of the `fund_rate` formula (SC-CORE "× H_exp / 8h").
    pub funding_interval: Dur,
    /// `card.room_gate` on (SC-CORE ③). Ablation ② (`false`, "카드 무제한 생성"): the gate
    /// thresholds become `room_min_r 0 · cost_multiple 0` ([`ScenarioPolicy::gate_thresholds`]), so a
    /// card is created whenever its target covers its cost (`net_room_r ≥ 0`); a target at or behind
    /// the entry stays ROOM_FAIL (no T1 in front of the card). Decision: the room-limit and cost
    /// bounds stay solvable (a negative `room_min_r` has no p*), so "unlimited" stops at net ≥ 0.
    #[serde(skip_serializing_if = "is_room_gate_default")]
    pub room_gate: bool,
    /// STATE-03 row 2 rank of SB · RF when `map_bias_source = RANGE` (D-37 PRIMARY; ablation ⑱
    /// SECONDARY), read by `crate::rank::evaluate_rank_with`.
    #[serde(skip_serializing_if = "is_range_rejection_rank_default")]
    pub range_rejection_rank: Rank,
    /// `exec.entry_price` ([`EntryPriceRule`]), read by `crate::intent::build_entry_intent`.
    #[serde(skip_serializing_if = "is_entry_price_default")]
    pub entry_price: EntryPriceRule,
    /// `card.anchor_rule` touched view (D-47; arm: v59 nearest blocking view).
    #[serde(skip_serializing_if = "AnchorRule::is_default")]
    pub anchor_rule: AnchorRule,
    /// `card.scout_ladder` 50/25/25 (D-90, engine v64 [`ScoutLadder::V64`]; arms: v60..v63
    /// 30/30/40 [`ScoutLadder::INITIAL`], v59 [`ScoutLadder::SINGLE`]). Read by the kernel's SCOUT
    /// post (`crate::intent::build_scout_ladder`) and its per-leg sizing; left out of the config
    /// hash at the v60..v63 value.
    #[serde(skip_serializing_if = "ScoutLadder::is_default")]
    pub scout_ladder: ScoutLadder,
    /// `card.anchor_strength` (D-66, `# unverified initial`): a new card pins its anchor view's
    /// strength facts (`ScenarioCard::anchor_strength`: top member TF, members, swing members)
    /// for display and the entry score's `strength` feature; never a gate (D-48). `false` = the
    /// v59/v60 arm (not pinned, the feature reads 0). Left out of the config hash at its default.
    #[serde(skip_serializing_if = "is_anchor_strength_default")]
    pub anchor_strength: bool,
    /// `card.scout_ttl_from_fill` (D-6 ⓑ, engine v63, 2026-10-14 pre-shadow review M-8): the
    /// `SCOUT_UNCONFIRMED` TTL (T59) of a filled, still ARMED card counts from its first fill, not
    /// from the card's creation, so a late SCOUT fill is not closed right away (D-52 "시간 손절
    /// 없음"); an unfilled card still expires on its creation TTL. `false` = the earlier arms. Left
    /// out of the config hash while off.
    #[serde(skip_serializing_if = "is_scout_ttl_from_fill_off")]
    pub scout_ttl_from_fill: bool,
    /// `scenario.room_floor_mode` ([`RoomFloorMode`]; D-88, engine v64 `AlignmentScaled`). Left
    /// out of the config hash at the v61..v63 `MaxOfRowAndFloor`, so those arms keep their bytes.
    #[serde(skip_serializing_if = "is_room_floor_mode_v63")]
    pub room_floor_mode: RoomFloorMode,
    /// `risk.alignment_mult` NEUTRAL when the entry score tier is mid or higher (D-94, engine v64,
    /// `# unverified initial` 1.0; `SizeTier` Base · High · Top = expected R ≥
    /// `ScorePolicy::low_tier_r` 0.10): the score already gave the card its evidence, so the 0.7
    /// cut would stack. A low-tier NEUTRAL card keeps `alignment_mult.neutral` 0.7 (the one
    /// measurement, v60 NEUTRAL 38 trades −$195, points the other way). `None` = the earlier arms
    /// (NEUTRAL reads 0.7 at every tier; left out of the config hash).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub alignment_mult_neutral_scored: Option<Rate>,
}

fn is_scout_ttl_from_fill_off(on: &bool) -> bool {
    !*on
}

fn is_room_floor_mode_v63(mode: &RoomFloorMode) -> bool {
    *mode == RoomFloorMode::MaxOfRowAndFloor
}

/// Default-off ablation switches (② ⑱) are left out of the config hash at their default
/// (`crypto_runtime::replay::manifest` rule); a non-default value is serialized.
fn is_room_gate_default(room_gate: &bool) -> bool {
    *room_gate
}

fn is_range_rejection_rank_default(rank: &Rank) -> bool {
    *rank == Rank::Primary
}

fn is_entry_price_default(rule: &EntryPriceRule) -> bool {
    *rule == EntryPriceRule::ZoneCap
}

fn is_trail_emergency_m_default(rate: &Rate) -> bool {
    *rate == TRAIL_EMERGENCY_M
}

fn is_trail_stop_reason_default(on: &bool) -> bool {
    *on
}

fn is_anchor_strength_default(on: &bool) -> bool {
    *on
}

/// `mgmt.trail_emergency_m` 0.25 (D-62 ②).
const TRAIL_EMERGENCY_M: Rate = hundredths(25);

/// `exec.slip` as its field map (every field, destructured so a new one cannot be missed).
fn serialize_slip<S: serde::Serializer>(
    slip: &SlipPolicy,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    let SlipPolicy { atr_1m_k, atr_5m_k } = *slip;
    let mut map = serializer.serialize_struct("SlipPolicy", 2)?;
    map.serialize_field("atr_1m_k", &atr_1m_k)?;
    map.serialize_field("atr_5m_k", &atr_5m_k)?;
    map.end()
}

/// `fees` as its field map (every field, destructured).
fn serialize_fees<S: serde::Serializer>(
    fees: &FeeSchedule,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    let FeeSchedule { maker, taker } = *fees;
    let mut map = serializer.serialize_struct("FeeSchedule", 2)?;
    map.serialize_field("maker", &maker)?;
    map.serialize_field("taker", &taker)?;
    map.end()
}

impl ScenarioPolicy {
    /// The common policy a package of `engine` was frozen against: engines up to v57 used
    /// `mgmt.emergency_m` 0.5 (v58 lowered it to 0.1, D-44), so archived bodies verify
    /// byte-for-byte while the running kernel uses `v3_initial`.
    pub fn for_engine(engine: &str) -> Self {
        let generation = engine
            .strip_prefix("crypto-runtime.kernel.v")
            .and_then(|n| n.parse::<u32>().ok());
        match generation {
            Some(n) if n < 58 => {
                // Engines up to v57 froze against the v62 values with `mgmt.emergency_m` 0.5.
                let mut policy = Self::before_v63();
                policy.emergency_m = hundredths(50);
                policy
            }
            Some(n) if n < 63 => Self::before_v63(),
            Some(n) if n < 64 => Self::before_v64(),
            _ => Self::v3_initial(),
        }
    }

    /// The common policy packages of engine v63 were frozen against (D-88 · D-90 · D-92 · D-94
    /// off): `max(row, floor)` room rule, SCOUT ladder 30/30/40, WITH runner 0.6, NEUTRAL size
    /// 0.7 at every score tier. Byte-identical to the v63 `v3_initial` (every new field is left
    /// out of the hash at these values), so archived v63 bundles verify unchanged.
    pub const fn before_v64() -> Self {
        let mut policy = Self::v3_initial();
        policy.room_floor_mode = RoomFloorMode::MaxOfRowAndFloor;
        policy.scout_ladder = ScoutLadder::INITIAL;
        policy.runner_fraction.with = hundredths(60);
        policy.alignment_mult_neutral_scored = None;
        policy
    }

    /// The §12 initial values with the v57 emergency margin (`mgmt.emergency_m` 0.5): the book
    /// test fixtures' geometry was derived at it (D-44 changed only that parameter). Archived
    /// bundle verification reads [`Self::for_engine`].
    pub const fn before_v58() -> Self {
        let mut policy = Self::v3_initial();
        policy.emergency_m = hundredths(50);
        policy
    }

    /// The common policy packages of engines v58~v62 were frozen against: SECONDARY size ×0.7
    /// (`rank_mult_secondary`, D-77 ⓒ) and the `SCOUT_UNCONFIRMED` TTL from the card's creation
    /// (`scout_ttl_from_fill` off, D-80); only archived bundle verification reads it (the bundle
    /// common policy hash covers this struct, so its v3_initial bytes moved with engine v63).
    pub const fn before_v63() -> Self {
        let mut policy = Self::before_v64();
        policy.rank_mult_secondary = hundredths(70);
        policy.scout_ttl_from_fill = false;
        policy
    }

    /// The §12 initial values (all `# unverified initial`).
    pub const fn v3_initial() -> Self {
        Self {
            room_min_r: AlignmentTable {
                with: hundredths(80),
                neutral: hundredths(100),
                against: hundredths(120),
            },
            cost_multiple: hundredths(300),
            ttl_bars: StfTable {
                m15: M15_TTL_BARS,
                h1: 24,
                h4: 30,
            },
            build_zone_k: hundredths(50),
            tf_conflict_bars: 24,
            peg_cap_k: hundredths(15),
            slip: SlipPolicy {
                atr_1m_k: hundredths(50),
                atr_5m_k: hundredths(20),
            },
            fees: FeeSchedule {
                maker: Rate(20_000),
                taker: Rate(50_000),
            },
            // 0.1·A beyond min(I, sweep): the measured stop of confirmed level entries is the
            // trigger extreme + 0.1·ATR (decision 2026-10-07 ③, level_confirm_study.txt); the room
            // gate already charges entry/exit fees in both terms, so no separate distance floor.
            emergency_m: hundredths(10),
            trail_emergency_m: TRAIL_EMERGENCY_M,
            trail_stop_reason: true,
            alignment_mult: AlignmentTable {
                with: hundredths(100),
                neutral: hundredths(70),
                against: hundredths(50),
            },
            rank_mult_primary: hundredths(100),
            // D-2 ⓒ (2026-10-14 pre-shadow review): rank acts through SCOUT permission only; the
            // 0.7 size multiplier stacked a fourth cut on SECONDARY cards. 0.7 = the v62 arm.
            rank_mult_secondary: hundredths(100),
            // D-92 (engine v64) `# unverified initial`: WITH 0.75 — crypto time-series momentum
            // (Moskowitz-Ooi-Pedersen 2012 *JFE*; Liu-Tsyvinski 2021 *RFS*) and the disposition
            // effect (Shefrin-Statman 1985; Odean 1998); 0.25 stays the T1 take (Osler 2003).
            runner_fraction: AlignmentTable {
                with: hundredths(75),
                neutral: hundredths(40),
                against: hundredths(0),
            },
            expected_hold_bars: StfTable {
                m15: M15_EXPECTED_HOLD_BARS,
                h1: 12,
                h4: 18,
            },
            funding_fallback: Rate(10_000),
            funding_interval: Dur(8 * Dur::HOUR.0),
            room_gate: true,
            range_rejection_rank: Rank::Primary,
            entry_price: EntryPriceRule::ZoneCap,
            anchor_rule: AnchorRule::TouchedView,
            scout_ladder: ScoutLadder::V64,
            anchor_strength: true,
            scout_ttl_from_fill: true,
            room_floor_mode: RoomFloorMode::AlignmentScaled,
            alignment_mult_neutral_scored: Some(hundredths(100)),
        }
    }

    /// The room-gate thresholds of a card pinned to a package with room floor `package_floor`
    /// ([`RoomFloorMode`]; `None` = no package: the row alone). The single computation read by
    /// the card's creation and repricing (`book`), the kernel's entry intent, every stage re-gate
    /// and the touch re-peg (D-60 ② "the same threshold").
    pub fn package_gate_thresholds(
        &self,
        alignment: Alignment,
        package_floor: Option<Rate>,
    ) -> GateThresholds {
        let mut thresholds = self.gate_thresholds(alignment);
        let Some(floor) = package_floor else {
            return thresholds;
        };
        let applied = match self.room_floor_mode {
            RoomFloorMode::MaxOfRowAndFloor => floor,
            RoomFloorMode::AlignmentScaled => {
                // `floor × row / row_NEUTRAL`, ceil (a threshold never loosens by rounding);
                // `validate` keeps every row > 0 and ≤ 10, so the product fits i128.
                let row = i128::from(self.room_min_r.read(alignment).0);
                let numerator = i128::from(floor.0) * row;
                let neutral = i128::from(self.room_min_r.neutral.0).max(1);
                let scaled = numerator.div_euclid(neutral)
                    + i128::from(numerator.rem_euclid(neutral) != 0);
                Rate(i64::try_from(scaled).unwrap_or(i64::MAX))
            }
        };
        thresholds.room_min_r = thresholds.room_min_r.max(applied);
        thresholds
    }

    /// `m_align` of an entry (RISK-00 1): the alignment row, except a NEUTRAL entry whose score
    /// tier is mid or higher reads [`Self::alignment_mult_neutral_scored`] when set (D-94).
    /// `score_low` = the entry's tier is `SizeTier::Low` (expected R < `low_tier_r`).
    pub fn read_alignment_mult(&self, alignment: Alignment, score_low: bool) -> Rate {
        match (alignment, self.alignment_mult_neutral_scored) {
            (Alignment::Neutral, Some(scored)) if !score_low => scored,
            _ => self.alignment_mult.read(alignment),
        }
    }

    /// Gate thresholds for `alignment`.
    pub fn gate_thresholds(&self, alignment: Alignment) -> GateThresholds {
        if !self.room_gate {
            return GateThresholds {
                room_min_r: Rate(0),
                cost_multiple: Rate(0),
            };
        }
        GateThresholds {
            room_min_r: self.room_min_r.read(alignment),
            cost_multiple: self.cost_multiple,
        }
    }

    pub fn rank_mult(&self, rank: Rank) -> Rate {
        match rank {
            Rank::Primary => self.rank_mult_primary,
            Rank::Secondary => self.rank_mult_secondary,
        }
    }

    /// Ranges that keep the exact integer gate inside i128 and meaningful: `room_min_r` in (0, 10],
    /// `cost_multiple` in [1, 10], fees and fallback funding in [0, 1 %), runner fractions in [0, 1],
    /// positive TTL / hold / interval.
    pub fn validate(&self) -> Result<(), PolicyError> {
        let fail = |rule| Err(PolicyError { rule });
        let unit = hundredths(100);
        let in_range = |rate: Rate, lo: i64, hi: i64| (lo..=hi).contains(&rate.0);
        let r = self.room_min_r;
        if ![r.with, r.neutral, r.against]
            .iter()
            .all(|value| value.0 > 0 && value.0 <= 10 * unit.0)
        {
            return fail("room_min_r in (0, 10]");
        }
        if !in_range(self.cost_multiple, unit.0, 10 * unit.0) {
            return fail("cost_multiple in [1, 10]");
        }
        let cent = unit.0 / 100;
        let small = [self.fees.maker, self.fees.taker, self.funding_fallback];
        if !small.iter().all(|rate| in_range(*rate, 0, cent - 1)) {
            return fail("fees and funding fallback in [0, 1 %)");
        }
        let fractions = [
            self.build_zone_k,
            self.peg_cap_k,
            self.slip.atr_1m_k,
            self.slip.atr_5m_k,
            self.emergency_m,
            self.trail_emergency_m,
            self.rank_mult_primary,
            self.rank_mult_secondary,
        ];
        let m = self.alignment_mult;
        let table_values = [m.with, m.neutral, m.against]
            .into_iter()
            .chain(self.alignment_mult_neutral_scored);
        if !fractions
            .into_iter()
            .chain(table_values)
            .all(|rate| rate.0 >= 0 && rate.0 <= 10 * unit.0)
        {
            return fail("multipliers and fractions in [0, 10]");
        }
        let r = self.runner_fraction;
        if ![r.with, r.neutral, r.against]
            .iter()
            .all(|rate| rate.0 >= 0 && rate.0 <= unit.0)
        {
            return fail("runner fractions in [0, 1]");
        }
        let counts = [
            self.ttl_bars.m15,
            self.ttl_bars.h1,
            self.ttl_bars.h4,
            self.expected_hold_bars.m15,
            self.expected_hold_bars.h1,
            self.expected_hold_bars.h4,
            self.tf_conflict_bars,
        ];
        if counts.contains(&0) || self.funding_interval.0 <= 0 {
            return fail("TTL, hold, conflict window and funding interval are positive");
        }
        self.scout_ladder.validate()
    }
}
