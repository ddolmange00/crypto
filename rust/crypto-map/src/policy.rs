//! Map policy values (STRATEGY §12 PARAM-00 `map.*` · `lsm.*` rows · §3 OBS-02~04). Every value is
//! `# unverified initial` (calibrated later, never tuned to pass a fixture — SAF-14); the source of
//! each value is the §12 "근거" column quoted on the field. The runtime loads the values from
//! `config/v3` into this struct (config_hash); kernel code never reads files and never hard-codes a
//! threshold outside this struct.
use crypto_domain::num::Rate;
use crypto_domain::time::Tf;
use serde::Serialize;

use crate::overlay::OverlayPolicy;

/// `Rate` of `units` hundredths (`0.25` = `hundredths(25)`).
const fn hundredths(units: i64) -> Rate {
    Rate(units * 1_000_000)
}

/// Confirmed-bar counts per timeframe; `None` = the canon gives no value for that timeframe (a
/// consumer that needs it refuses with an explicit error instead of guessing).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct BarsPerTf {
    pub mo1: Option<u32>,
    pub w1: Option<u32>,
    pub d1: Option<u32>,
    pub h4: Option<u32>,
    pub h1: Option<u32>,
    pub m15: Option<u32>,
    pub m5: Option<u32>,
}

impl BarsPerTf {
    pub const fn get(&self, tf: Tf) -> Option<u32> {
        match tf {
            Tf::MO1 => self.mo1,
            Tf::W1 => self.w1,
            Tf::D1 => self.d1,
            Tf::H4 => self.h4,
            Tf::H1 => self.h1,
            Tf::M15 => self.m15,
            Tf::M5 => self.m5,
            Tf::M1 => None,
        }
    }
}

/// Search range of a producer timeframe for one card sTF (OBS-03 "sTF 카드별 생산자와 탐색 범위").
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum Lookback {
    Days(u32),
    Months(u32),
}

/// `map.lookback`: per card sTF, per producer timeframe; period levels always use the previous
/// period (not a lookback).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct CardLookback {
    pub h1_card: [(Tf, Lookback); 4],
    pub h4_card: [(Tf, Lookback); 4],
}

/// The 15m scenario-TF card (STRATEGY D-50 · OBS-03 "sTF 카드별 생산자와 탐색 범위" 15m row). A 15m
/// lane exists only when a package binding of the run declares `scenario_tfs ⊇ {M15}` (the runtime
/// builds lanes for the run's sTFs and feeds 15m bars to the map only then); without it nothing here
/// is read. Both values `# unverified initial`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct M15CardPolicy {
    /// `map.lookback` 15m card = 15m 2d · 1H 7d · 4H 28d · D1 180d · W1 365d. The 1H and higher
    /// rows are the 1H card's (OBS-03: a 15m card sees every structure the 1H card sees); W1 stays
    /// so the D-45 single-W1-swing blocking clause can reach a 15m card. 15m 2 days = 192 bars: a
    /// 15m swing older than two days is a 1H structure's job (the same ×4 bar-count ratio as 1H 7d ·
    /// 4H 28d). The 15m pivot member also retires from the map one 15m bar after this window
    /// (`producers::build_timeline`), so 15m pivots never accumulate over the history.
    pub lookback: [(Tf, Lookback); 5],
    /// Trailing days of confirmed 15m bars a 15m card reads (`A_s` Wilder ATR, fatigue τ, churn,
    /// card bars) and the runtime keeps before the first 15m close: 4 days = 384 bars (OBS-02 15m
    /// row "최소 이력 4일"). Covers the 2-day lookback plus the ATR seed; the Wilder recursion's
    /// weight on the first bar after 384 bars is (13/14)^370 ≈ 1e-12, so `A_s` does not depend on
    /// where the run's history starts. Must be ≥ the 15m lookback (`validate`).
    pub stf_window_days: u32,
}

impl M15CardPolicy {
    /// D-50 initial values (rationale on the fields).
    pub const D50: M15CardPolicy = M15CardPolicy {
        lookback: [
            (Tf::M15, Lookback::Days(2)),
            (Tf::H1, Lookback::Days(7)),
            (Tf::H4, Lookback::Days(28)),
            (Tf::D1, Lookback::Days(180)),
            (Tf::W1, Lookback::Days(365)),
        ],
        stf_window_days: 4,
    };

    /// The D-50 default is identified by the engine version and not serialized, so the baseline
    /// policy bytes (config hash) of the 1H · 4H policy set do not change; any other value
    /// serializes.
    fn is_default(&self) -> bool {
        *self == Self::D50
    }

    /// Days of the 15m row of `lookback`; `None` when the table has no 15m row.
    pub fn read_m15_lookback_days(&self) -> Option<u32> {
        self.lookback
            .iter()
            .find_map(|(tf, lookback)| match (tf, lookback) {
                (Tf::M15, Lookback::Days(days)) => Some(*days),
                _ => None,
            })
    }

    /// The 15m row is a positive `Days` lookback within `stf_window_days` (the window must hold
    /// every bar a 15m card member formed on, fatigue τ coverage).
    pub fn is_valid(&self) -> bool {
        self.read_m15_lookback_days()
            .is_some_and(|days| days > 0 && days <= self.stf_window_days)
    }
}

/// `map.churn` (ablation ⑭): off by default.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum ChurnRule {
    Off,
    /// A zone crossed outside ε on both sides at least `min_crossings` times within `window_bars`
    /// sTF bars is not blocking.
    On {
        window_bars: u32,
        min_crossings: u32,
    },
}

/// `map.zone_geometry` (STRATEGY D-29; ablation ⑯ "지도 원폭 + ε uncertainty").
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ZoneGeometry {
    /// OBS-04 2층 steps 3–5: member bands projected on the card sTF (default, D-29); band and
    /// view widths follow `map.view_width` (D-48 per-TF bands and view cap, v59 shared `A_s`).
    #[default]
    StfProjection,
    /// Arm ⑯: each card view is its first-layer zone band at the zone's own TF scale
    /// (`views::build_zone_views` module doc, "MapRaw").
    MapRaw,
}

impl ZoneGeometry {
    fn is_default(&self) -> bool {
        *self == ZoneGeometry::StfProjection
    }
}

fn is_zero_rate(rate: &Rate) -> bool {
    rate.0 == 0
}

/// `map.level_scope` (ablation ① "지도(D1 이상 레벨) → 4H·1H 구역만").
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum LevelScope {
    /// Every map timeframe's members build views (default).
    D1AndAbove,
    /// Arm ①: only 4H and 1H members build views; D1 · W1 · MO1 members are left out of the view
    /// input (`views::build_zone_views`). Higher-TF meaning still reaches the parents' grade.
    H4H1Only,
}

impl LevelScope {
    /// The default-off ablation value is left out of the config hash (`crypto_runtime::replay::
    /// manifest` rule).
    fn is_default(&self) -> bool {
        *self == LevelScope::D1AndAbove
    }
}

/// `map.single_htf_pivot_blocking` (ablation ⑭).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub enum SingleHtfPivotBlocking {
    /// Every confirmed pivot cluster with TF >= sTF is blocking (default).
    Strict,
    /// A single higher-TF pivot is blocking only when MAJOR (arm B).
    MajorOnly,
}

/// `map.blocking_rule` (STRATEGY D-45 · OBS-04 blocking table): which views are obstacles — the
/// anchors, T1 and T2 of the scenario layer. Every other view stays on the map (LSM, management,
/// trigger structure, desk references). `view.blocking` also feeds trend location (`near_major`,
/// `room_up/down`, `trend/location.rs`), hence maturity EXHAUSTED, card rank and the MGMT-03
/// ¬EXHAUSTED pyramid gate, and the R17 new-blocking snapshot — fewer blocking views move those too.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum BlockingRule {
    /// D-45 (default): a view blocks when its own members hold ≥ `min_htf_swings` confirmed swing
    /// pivots of TF ≥ max(sTF, D1), or one of TF ≥ W1 — the swing-cluster half of the desk level
    /// hierarchy reviewed 2026-10-07 (D1/W1 pivot weight 1/2, a zone needs weight ≥ 2). Period
    /// levels, VP HVN / POC and naked POC never block. Evidence
    /// (`session_20261012_map_hierarchy.md`): on RES-V3-01 without B08 (BTC·ETH·SOL·XRP, 2022-08 ~
    /// 2025-03, ~11k touches) no level class, confluence count, 1-year volume share, trend alignment or
    /// prior-hold record stopped price more often than random prices under the same touch rule, so
    /// obstacles are kept to the structure a trader draws (≈ 1 per side within ±5%, 11-day CORE5
    /// map dump) instead of every D1+ member (v58: 5~8.5 within ±5%). `min_htf_swings` = 2 is the
    /// cluster definition, `# unverified initial` as a threshold.
    SwingCluster { min_htf_swings: u32 },
    /// v58 (D-43): every swing / HVN member of TF ≥ max(sTF, D1), every period level of TF ≥ D1,
    /// and a blocking first-layer parent of TF ≥ max(sTF, D1). Kept as an arm (comparison).
    TfFloor,
}

impl BlockingRule {
    /// D-45 initial value.
    pub const D45: BlockingRule = BlockingRule::SwingCluster { min_htf_swings: 2 };

    /// The D-45 default is identified by the engine version (v59) and not serialized, so the
    /// baseline policy bytes (config hash) do not change; the v58 arm serializes.
    fn is_default(&self) -> bool {
        *self == Self::D45
    }
}

/// `map.view_width` (STRATEGY D-48 · OBS-04 2층 steps 3–6 under `map.zone_geometry =
/// StfProjection`; MapRaw ignores it): how wide one sTF view may be and how wide each member band
/// is. Grade and blocking read the same rules either way; only the geometry (which members share a
/// view, `lo`/`hi`, the view id's anchor member) moves.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ViewWidthRule {
    /// D-48 (engine v60, default): zones per timeframe, sized like a trader draws them on the card
    /// sTF. Measured problem (`session_20261013_pro_pipeline_v60.md` §1): under the v59 rule every
    /// member band was `member_w · A_s` and a single-link chain could reach `core_cap + 2·member_w`
    /// = 2·A_s before step-6 absorptions (BTC 4H "current zone" 82,787–85,736 ≈ 3.5% of price), so
    /// a 1H swing near a D1 member vanished into one blob.
    /// - member band = `member_w · min(ATR_TF(member), tf_band_cap · A_s)` (the member's own-TF
    ///   ATR, `PitFacts::atrs`; an sTF member reads `A_s`), floored at `min_width · A_s`;
    /// - a view (chain part + bands, after step 6) is at most `max_view_width · A_s` wide: step 4
    ///   splits a chain at its largest gap while its band hull is wider, and a step-6 absorption that
    ///   would widen a holder past it is refused (`views` module doc).
    ///
    /// Consequences at the initial values (`member_w` 0.5): a HIGH anchor below a LOW anchor never
    /// shares a view unless they coincide (their bands face away from each other, hull = gap +
    /// 1.0·A_s), so a level that flipped from resistance to support a little higher is two zones;
    /// a LOW below a HIGH within `link` stays one, and so does a same-kind pair within `link`.
    /// Longer chains (anchor span > 0.5·A_s with same-side bands) and HIGH-below-LOW seams split,
    /// which can separate the pivots of a D-45 swing cluster; since engine v63 the swing-cluster
    /// test reads the core-cap part the pieces were cut from ([`BlockingScope::CorePart`], D-85),
    /// so the split narrows zones without removing obstacles (v60~v62: fewer views blocked).
    ///
    /// Both values `# unverified initial`. `max_view_width` 1.0: a zone a trader can trade on the
    /// sTF is about one sTF ATR wide (ε, the stop buffer and the entry peg are all fractions of
    /// `A_s`). `tf_band_cap` 1.0: a W1 / MO1 member on a 1H card must not stretch its band to its
    /// own ATR; since every view member has TF ≥ sTF and a higher TF's ATR is normally larger, the
    /// cap binds for almost every member at 1.0 — the per-TF ATR narrows a band only when the
    /// member's TF is calmer than the card sTF.
    TfCapped {
        tf_band_cap: Rate,
        max_view_width: Rate,
    },
    /// v59 (D-29 projection as built through engine v59): every member band at `member_w · A_s`,
    /// width bound `core_cap + 2·member_w + k·min_width` (k = step-6 absorptions). Kept as an arm
    /// (comparison).
    SharedStf,
}

/// `map.blocking_scope` (D-85, engine v63; 2026-10-14 pre-shadow review G-2 / D-7): the members the
/// D-45 swing-cluster test of a view reads under the D-48 view cap.
///
/// D-45 was calibrated on v59 views (≈ 1 blocking view per side within ±5%, 11-day CORE5 map dump),
/// cut from a chain at `core_cap` only. The D-48 cap then splits such a part again while its band
/// hull is wider than `max_view_width · A_s`, so two D1 pivots of one cluster more than about
/// 0.5·A_s apart land in two views of one pivot each and neither blocks: on 15m · 1H lanes almost
/// only W1 swings blocked, a level that flipped from resistance to support (HIGH below LOW) always
/// split, and T1 · T2 · room skipped to farther obstacles or BLUE_SKY.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum BlockingScope {
    /// v60~v62: the view's own members.
    View,
    /// Engine v63 (default): the members of the core-cap part(s) the view's members were cut from
    /// — the v59 view D-45 was calibrated on. The cap still draws narrow zones for entries, ε and
    /// stops; every piece of a swing-cluster part blocks. Grade stays per view. Without the cap
    /// (`SharedStf`, `MapRaw`) a part is a view and nothing changes.
    CorePart,
}

impl BlockingScope {
    /// The v63 default is identified by the engine version and not serialized, so the baseline
    /// policy bytes do not change; the v60~v62 `View` arm serializes.
    fn is_default(&self) -> bool {
        *self == Self::CorePart
    }
}

impl ViewWidthRule {
    /// D-48 initial values (`# unverified initial`, rationale on [`ViewWidthRule::TfCapped`]).
    pub const D48: ViewWidthRule = ViewWidthRule::TfCapped {
        tf_band_cap: hundredths(100),
        max_view_width: hundredths(100),
    };

    /// The D-48 default is identified by the engine version (v60) and not serialized, so the
    /// baseline policy bytes (config hash) do not change; the v59 arm and any other D-48 value
    /// serialize.
    fn is_default(&self) -> bool {
        *self == Self::D48
    }
}

/// `map.major_rule` (OBS-04 "등급과 합류"): MAJOR ⇔ a member with TF ≥ D1 (period level or pivot)
/// ∨ (4H members ≥ `min_h4_members` ∧ reaction ≥ `min_reaction_h4_atr` · ATR_4H) ∨ parent MAJOR.
/// §12 writes "4H 터치 ≥ 2" where OBS-04 writes "4H 구성원 ≥ 2"; OBS-04 (§3, the semantic owner)
/// is used — record the choice where the rule is implemented.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct MajorRule {
    pub min_h4_members: u32,
    pub min_reaction_h4_atr: Rate,
}

/// HVN rule of the volume profile (OBS-03 #2 현행 부품 `structure/profile.py` `_nodes` ·
/// `peak_separation_bins` · `structure_abstained`; values `structure/config.py:33-36`). §12 has no
/// row for them: they are carried over from Arm A so the VP producer is its parity twin (C30-05).
/// All `# unverified initial`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct VpNodeRule {
    /// Legacy peak separation as a fraction of the bin count — 0.05 (Arm A: "근거 미확인").
    pub peak_separation: Rate,
    /// Structural separation as a fraction of the window mid price — 0.0010 (Arm A: one taker
    /// round trip); a window no wider than it abstains (no POC, no HVN).
    pub min_structure_separation: Rate,
    /// HVN threshold factor on the mean non-zero smoothed bin — 1.0.
    pub hvn_mean_factor: Rate,
}

/// `map.*` policy (STRATEGY §12 PARAM-00).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct MapPolicy {
    /// `map.atr`: Wilder ATR period on confirmed sTF bars — 14 (`market_data/horizons.py:277`, contract).
    pub atr_period: u32,
    /// `map.pivot_k`: 1H 4 · 4H 4 · D1 5 · W1 2 · 15m 3 · 5m 3 (`market_data/horizons.py:216-219`);
    /// MO1 has no canon value.
    pub pivot_k: BarsPerTf,
    /// `map.min_history`: MO1 24 · W1 52 · D1 365 · 4H 540 · 1H 720 bars (OBS-02).
    pub min_history: BarsPerTf,
    /// `map.lookback` (OBS-03 table): 1H card = 1H 7d · 4H 28d · D1 180d · W1 365d; 4H card = 4H 28d ·
    /// D1 180d · W1 365d · MO1 3 years.
    pub lookback: CardLookback,
    /// `map.lookback` / `map.stf_window` of the 15m card (D-50, opt-in per package binding). Not
    /// serialized at its default (the baseline policy bytes do not change).
    #[serde(skip_serializing_if = "M15CardPolicy::is_default")]
    pub m15: M15CardPolicy,
    /// `map.member_w` 0.5 × A_s (replaces `map.k_zone`, OBS-04).
    pub member_w: Rate,
    /// `map.link` 0.5 × A_s (v3.1 design, edge variant).
    pub link: Rate,
    /// `map.core_cap` 1.0 × A_s (v3.1 design · FX-0918-A map).
    pub core_cap: Rate,
    /// `map.min_width` 0.25 × A_s (fragment guard, v3.1 §B-3 measurement).
    pub min_width: Rate,
    /// `map.fatigue_tau_max` 3 crossings, sTF-TF MINOR members only (T78); `None` = ∞ (ablation arm).
    pub fatigue_tau_max: Option<u32>,
    /// `map.churn` off (arm: 24 bars, 2 crossings).
    pub churn: ChurnRule,
    /// `map.single_htf_pivot_blocking` strict.
    pub single_htf_pivot_blocking: SingleHtfPivotBlocking,
    /// `map.blocking_rule` swing cluster (D-45; arm: v58 TF floor).
    #[serde(skip_serializing_if = "BlockingRule::is_default")]
    pub blocking_rule: BlockingRule,
    /// `map.level_scope` D1 and above (ablation ①: 4H · 1H only).
    #[serde(skip_serializing_if = "LevelScope::is_default")]
    pub level_scope: LevelScope,
    /// `map.zone_geometry` sTF projection (D-29; ablation ⑯ MapRaw). Not serialized at its default
    /// (the baseline policy bytes do not change).
    #[serde(skip_serializing_if = "ZoneGeometry::is_default")]
    pub zone_geometry: ZoneGeometry,
    /// `map.view_width` D-48 per-TF bands and `1.0 × A_s` view cap (engine v60; arm: v59
    /// `SharedStf`). Applies under `zone_geometry = StfProjection` only.
    #[serde(skip_serializing_if = "ViewWidthRule::is_default")]
    pub view_width: ViewWidthRule,
    /// `map.blocking_scope` core-cap part (D-85, engine v63; arm: v60~v62 `View`). Applies under
    /// the D-48 view cap only.
    #[serde(skip_serializing_if = "BlockingScope::is_default")]
    pub blocking_scope: BlockingScope,
    /// `map.near_major` 1.0 × A_s (ENTRY-15).
    pub near_major: Rate,
    /// `map.vp_window`: 1H 168 · 4H 180 confirmed bars (SAF-11).
    pub vp_window: BarsPerTf,
    /// VP bin count 240 (`structure/profile.py:342`, OBS-03 #2 "현행 부품").
    pub vp_bins: u32,
    /// `map.major_rule`.
    pub major_rule: MajorRule,
    /// Period-level member width 0.25 × ATR_TF, floored at one tick (OBS-03 #3 "1층 구역 폭").
    pub period_width: Rate,
    /// Consecutive confirmed closes through the band that end `held_intact` in the pivot-cluster
    /// lineage — 2 (OBS-03 #1 현행 부품 `structure/swing.py:150` `_BREAK_ACCEPTANCE_BARS`).
    pub held_break_closes: u32,
    /// VP HVN rule (OBS-03 #2 현행 부품).
    pub vp_nodes: VpNodeRule,
    /// `map.overlay` indicator overlay views (D-70, engine v62); off = the earlier arms, left
    /// out of the hash so their bytes stay.
    #[serde(skip_serializing_if = "OverlayPolicy::is_off")]
    pub overlay: OverlayPolicy,
}

impl MapPolicy {
    /// The §12 initial values (all `# unverified initial`).
    pub const fn v3_initial() -> Self {
        Self {
            atr_period: 14,
            pivot_k: BarsPerTf {
                mo1: None,
                w1: Some(2),
                d1: Some(5),
                h4: Some(4),
                h1: Some(4),
                m15: Some(3),
                m5: Some(3),
            },
            min_history: BarsPerTf {
                mo1: Some(24),
                w1: Some(52),
                d1: Some(365),
                h4: Some(540),
                h1: Some(720),
                m15: None,
                m5: None,
            },
            lookback: CardLookback {
                h1_card: [
                    (Tf::H1, Lookback::Days(7)),
                    (Tf::H4, Lookback::Days(28)),
                    (Tf::D1, Lookback::Days(180)),
                    (Tf::W1, Lookback::Days(365)),
                ],
                h4_card: [
                    (Tf::H4, Lookback::Days(28)),
                    (Tf::D1, Lookback::Days(180)),
                    (Tf::W1, Lookback::Days(365)),
                    (Tf::MO1, Lookback::Months(36)),
                ],
            },
            m15: M15CardPolicy::D50,
            member_w: hundredths(50),
            link: hundredths(50),
            core_cap: hundredths(100),
            min_width: hundredths(25),
            fatigue_tau_max: Some(3),
            churn: ChurnRule::Off,
            single_htf_pivot_blocking: SingleHtfPivotBlocking::Strict,
            blocking_rule: BlockingRule::D45,
            level_scope: LevelScope::D1AndAbove,
            zone_geometry: ZoneGeometry::StfProjection,
            view_width: ViewWidthRule::D48,
            blocking_scope: BlockingScope::CorePart,
            near_major: hundredths(100),
            vp_window: BarsPerTf {
                mo1: None,
                w1: None,
                d1: None,
                h4: Some(180),
                h1: Some(168),
                m15: None,
                m5: None,
            },
            vp_bins: 240,
            major_rule: MajorRule {
                min_h4_members: 2,
                min_reaction_h4_atr: hundredths(100),
            },
            period_width: hundredths(25),
            held_break_closes: 2,
            vp_nodes: VpNodeRule {
                peak_separation: hundredths(5),
                // 0.0010 = 100_000 e8.
                min_structure_separation: Rate(100_000),
                hvn_mean_factor: hundredths(100),
            },
            overlay: OverlayPolicy::v3_initial(),
        }
    }
}

/// `lsm.*` policy (STRATEGY §12 PARAM-00 `lsm.*` rows · §3 OBS-04 척도 · OBS-05). Every value is
/// `# unverified initial`; the source is the §12 "근거" column quoted on the field.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct LsmPolicy {
    /// `lsm.eps_k` 0.25 × A_s: ε = max(tick, eps_k · A_s), no uncertainty term (v3.1 §B-1).
    pub eps_k: Rate,
    /// `lsm.n_arm` 1.5 × A_s: IDLE → APPROACHING on a 1m close within it (ENTRY-13).
    pub n_arm: Rate,
    /// `lsm.n_leave` 2.0 × A_s: APPROACHING / HELD → IDLE on an sTF close beyond it (ENTRY-13).
    pub n_leave: Rate,
    /// `lsm.accept_bars` 2 BEYOND closes, the break bar = #1 (구 PARAM-00).
    pub accept_bars: u32,
    /// `lsm.retest_dwell_max` 3 sTF bars in BROKEN_PROV before BREAK_VOID (ENTRY-08).
    pub retest_dwell_max: u32,
    /// `lsm.test_dwell_max` 12 sTF bars in TESTING before TEST_TIMEOUT (ENTRY-13).
    pub test_dwell_max: u32,
    /// `lsm.shape_k` 0.6 range ratio: REJECT · HOLD_SHAPE (ENTRY-09).
    pub shape_k: Rate,
    /// `lsm.depart_k` 1.0 × A: DEPART close distance (v3.1 design, trader variant).
    pub depart_k: Rate,
    /// `lsm.retest_band_k` 0.15 × A: retest band beyond the broken edge (ENTRY-19).
    pub retest_band_k: Rate,
    /// `lsm.sep_1m` 3 consecutive 1m bars: re-touch separation and `departure_ok` (SAF-12).
    pub sep_1m: u32,
    /// `lsm.sep_1m` 1m-missing fallback: 1 5m bar (SAF-12 "1m 결손: 5m 1").
    pub sep_5m: u32,
    /// `lsm.approach_char_bars` 15 1m bars before TOUCH (SAF-12; recorded only until R05).
    pub approach_char_bars: u32,
    /// `lsm.eps_uncertainty_c` 0: ε = max(tick, eps_k · A_s + c · uncertainty) with uncertainty =
    /// the zone band's half-width (Arm A `structure/book.py:168,217,330` `Level.uncertainty`).
    /// 0 = the canon ε (OBS-04 척도: "구역 폭 불확실성 항은 넣지 않는다"); ablation ⑯ 1.0
    /// (EVID-00 ⑯ `c_eps 1.0`). Not serialized at 0 (the baseline policy bytes do not change).
    #[serde(skip_serializing_if = "is_zero_rate")]
    pub eps_uncertainty_c: Rate,
}

impl LsmPolicy {
    /// The §12 initial values (all `# unverified initial`).
    pub const fn v3_initial() -> Self {
        Self {
            eps_k: hundredths(25),
            n_arm: hundredths(150),
            n_leave: hundredths(200),
            accept_bars: 2,
            retest_dwell_max: 3,
            test_dwell_max: 12,
            shape_k: hundredths(60),
            depart_k: hundredths(100),
            retest_band_k: hundredths(15),
            sep_1m: 3,
            sep_5m: 1,
            approach_char_bars: 15,
            eps_uncertainty_c: Rate(0),
        }
    }
}

/// Trend policy of STRATEGY §4 STATE-01 (① direction · ③ health · ④ maturity; PLAN I25 C40-07 ·
/// C40-09). Every value is `# unverified initial`; the field doc names its source — the canon row
/// where it has one, else the Arm A file:line or the literature it is carried over from, else it
/// says that no source was found. `map.pivot_k` (swing structure) and `map.atr` (ATR_TF) come from
/// [`MapPolicy`]; `map.near_major` (② location) too.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct TrendPolicy {
    /// Fast EMA period 20 (STATE-01 ① "EMA20/50"; Arm A `market_data/market_view.py:263`
    /// `STRUCTURE_EMA_FAST`).
    pub ema_fast: u32,
    /// Slow EMA period 50 (STATE-01 ①; Arm A `market_view.py:264` `STRUCTURE_EMA_SLOW`).
    pub ema_slow: u32,
    /// Warm-up factor 3: an EMA is the SMA-seeded recursion over exactly the last
    /// `ema_warmup_factor × period` closes, absent below that (depth-invariant: the value at `T`
    /// does not depend on how much older history the caller passes). Arm A
    /// `market_data/indicators.py:526` `EMA_WARMUP_FACTOR` · `:588-597` `warmed_ema`.
    pub ema_warmup_factor: u32,
    /// W1 warm-up factor 1 (engine v59): `ema_warmup_factor × ema_slow` = 150 weeks contradicted
    /// `map.min_history` W1 = 52 (OBS-02) — the W1 direction, the `map_bias` fallback when D1 has
    /// none, first appeared 2024-06-17 in replays over a lake starting 2021-08 and would appear
    /// 2026-07-20 live (`session_20261012_trend_logic_review.md` §1-6). 1 × 50 = 50 weeks ≤ 52.
    /// `# unverified initial`.
    pub w1_ema_warmup_factor: u32,
    /// Holes of at most this many missing bars do not cut the trailing close run the EMA, slope
    /// and ER read (engine v59; the missing bar is not synthesised — the closes on both sides are
    /// read as one series, OBS-02 "1m 갭을 몰래 메우지 않는다" holds). Before, one missing 1m bar
    /// made its D1 bar GAPPED and the D1 direction UNKNOWN for 149 days (XRP 2023-11-30 12:35, the
    /// only lake gap in BTC·ETH·SOL·XRP 2021-08 ~ 2025-03; trend_logic_review §1-5). Swing pivots
    /// still never confirm across a hole. 1 bar, `# unverified initial`.
    pub max_bridged_gap_bars: u32,
    /// Least-squares slope window in bars (the ATR-normalised slope of STATE-01 ①) = the Arm A
    /// SHORT trend-angle horizon (`market_data/horizons.py:172-180` `TREND_ANGLE`, the R3 §2
    /// range medians): 1H 3 days = 72 · 4H 6 days = 36 · D1 45 days = 45 · 15m 16 h = 64 ·
    /// 5m 8 h = 96. Lead decision 2026-09-26 (measured, not tuned on returns): the direction test
    /// pairs the EMA20/50 order with the slope sign, so the slope must turn *before* the EMA cross
    /// to mark a turn. Share of bars where the sign contradicts the EMA order and toggles of that
    /// state, BTC·ETH·SOL D1 2021-08~2026-09 / BTC H4·H1 2025-01~2026-09: 3 bars 47~49% (≈ 600
    /// toggles, noise — the v3.1 §I-1a "3일 기울기" example) · 20 bars 29~32% · SHORT 12~18%
    /// (D1 ≈ 65 toggles; H4 18.4%, H1 14.8%) · MEDIUM 24~29% (H1 240: 38.9%; lags the EMA cross by
    /// months, the Arm A `market_view.py:388` reading used at 40%). W1 = 30, the Arm A regression
    /// floor (`market_data/regression.py:55`, horizons `min_bars=30`) — no W1 horizon exists.
    /// MO1: no value (background only, STATE-01).
    pub slope_bars: BarsPerTf,
    /// Efficiency-ratio window n = 10 bars (STATE-01 ③ `ER = |x_t − x_(t−n)| / Σ|Δx|`; n = 10 is
    /// Kaufman's ER period of the adaptive moving average, P. J. Kaufman, *Smarter Trading*, 1995,
    /// and *Trading Systems and Methods*). The canon gives no ER cut point and none was found in the
    /// literature or Arm A (Arm A has no ER): the WEAKENING cut is the driftless random-walk
    /// expectation `1/√n` (E|S_n| = σ√(2n/π) over E Σ|Δx| = nσ√(2/π)), derived from `n`, so it is
    /// not a separate number. A zero denominator is "no directionality" (STRATEGY v2 §3), never 0/0.
    pub er_bars: u32,
    /// Retracement "shallow" below 0.236 of the impulse leg (STATE-01 ③; Arm A
    /// `01_flow_V3/04_scenario/Goal.md:692-693`). Reported only; a shallow pullback is not unhealthy.
    pub retrace_shallow: Rate,
    /// Retracement deeper than 0.618 of the impulse leg = continuation-invalid candidate
    /// (STATE-01 ③; `Goal.md:693` ">61.8% = continuation 무효") → health BROKEN.
    pub retrace_invalid: Rate,
    /// Swing-leg symmetry (STATE-01 ③): the latest impulse leg of the current trend shorter than
    /// 0.618 × the impulse before it is asymmetric → WEAKENING. No source was found for a symmetry
    /// cut: 0.618 reuses the canon's own ③ Fibonacci level; `# unverified initial`.
    pub leg_symmetry_min: Rate,
    /// Median of the same-direction last 5 legs (STATE-01 ④; §12 `maturity` "중앙값 5").
    pub maturity_median_legs: u32,
    /// Fewer same-direction legs than 3 → maturity UNKNOWN (STATE-01 ④; §12 "최소 3").
    pub maturity_median_min: u32,
    /// EARLY ⇔ confirmed legs ≤ 1 (STATE-01 ④).
    pub early_legs_max: u32,
    /// LATE ⇔ confirmed legs ≥ 3 ∨ current leg ≥ 2 × median (STATE-01 ④).
    pub late_legs: u32,
    /// LATE current-leg multiple 2 × median (STATE-01 ④).
    pub late_leg_multiple: Rate,
    /// Failed extension: the last impulse extreme beyond the prior swing by less than 0.25 × A_s
    /// (STATE-01 ④; §12 `maturity` "실패 연장 0.25·A_s").
    pub failed_extension: Rate,
    /// `trend.bias_turn` (D-1 ①, engine v63, 2026-10-14 pre-shadow review L-7): a W1 fallback is
    /// held NEUTRAL (source TURN) when D1's EMA order and slope both lean against W1
    /// ([`crate::alignment::compute_map_bias_leaning`]). `false` = the earlier arms (left out of
    /// the serialized policy then, so their bytes stay).
    #[serde(skip_serializing_if = "is_bias_turn_off")]
    pub bias_turn: bool,
}

fn is_bias_turn_off(on: &bool) -> bool {
    !*on
}

impl TrendPolicy {
    /// The initial values (all `# unverified initial`, sources on the fields).
    pub const fn v3_initial() -> Self {
        Self {
            ema_fast: 20,
            ema_slow: 50,
            ema_warmup_factor: 3,
            w1_ema_warmup_factor: 1,
            max_bridged_gap_bars: 1,
            slope_bars: BarsPerTf {
                mo1: None,
                w1: Some(30),
                d1: Some(45),
                h4: Some(36),
                h1: Some(72),
                m15: Some(64),
                m5: Some(96),
            },
            er_bars: 10,
            // 0.236 = 23_600_000 e8.
            retrace_shallow: Rate(23_600_000),
            // 0.618 = 61_800_000 e8.
            retrace_invalid: Rate(61_800_000),
            leg_symmetry_min: Rate(61_800_000),
            maturity_median_legs: 5,
            maturity_median_min: 3,
            early_legs_max: 1,
            late_legs: 3,
            late_leg_multiple: hundredths(200),
            failed_extension: hundredths(25),
            bias_turn: true,
        }
    }
}
