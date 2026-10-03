//! Ablation arms ①~⑱ as config variants — no code branches (PLAN I30 C70-10 · §1-7 수용 "절제 arm
//! ①~⑱ 각 config 변형이 NUMERIC 경계를 통과하고 기본값과 다른 decision hash를 냄"; STRATEGY §10
//! EVID-00 절제 축 · 튜닝 규약; §12 PARAM-00 · R07-a; ARCHITECTURE §5-6 config_hash · TOML float
//! 금지; D-23 D-25 D-26 D-29 D-32 D-37 D-38). Pure: the loader takes text, no IO.
//!
//! [`REGISTRY`] is the pre-registered list: every arm variant with its delta over the §12 initial
//! policies. An arm file (`config/v3/ablation/arm_NN_*.toml`) names `[arm] id` and `variant` and
//! must carry exactly that delta ([`load_arm_config`]); a file outside the registry is refused
//! (EVID-00 "결과를 본 뒤 격자를 바꾸지 않는다", T135). The delta is applied to the policy structs the
//! kernel reads ([`ArmPolicySet`]: one owner struct per key — `crypto_map::policy::{MapPolicy,
//! LsmPolicy, TrendPolicy}`, `crypto_scenario::cards::ScenarioPolicy` (room gate, peg cap, runner
//! fraction, STATE-03 row 2 rank), `crypto_scenario::thesis::ThesisPolicy`,
//! `crypto_campaign::{policy::CampaignRiskPolicy, reservation::ReservationPolicy, sizing::
//! SizingPolicy, manage::MgmtPolicy}`), the owners' NUMERIC validators run, and the effective values
//! of the registry keys are hashed per section ([`ArmConfig::section_hashes`]).
//!
//! The config loader is runtime-owned (ARCHITECTURE): the registry lives in `crypto-runtime` (moved
//! from `crypto-campaign::promotion::ablation`, 2026-09-26) so it can reach every owner. Keys whose
//! consumer acts only in the 80 % shadow or has no kernel model yet live in [`PendingSwitches`]
//! with the reason on the field; the C70-10 acceptance lists those variants as PENDING.
//!
//! The R07-a numeric grid ([`grid`], PLAN C90-03 · T135) reuses the same keys and delta path:
//! the keys of its numeric axes (`card.room_min_r.*`, `mgmt.emergency_m`, `map.core_cap`,
//! `map.link`, `mgmt.k_trail`, `mgmt.horizon_bars.*`, `campaign.cost_budget_r`, `lsm.eps_k`,
//! `lsm.n_arm`) are registry keys too, so every arm hash covers them (registered 2026-09-29).
//!
//! Decisions (canon silent):
//! - One file per (arm, variant): multi-alternative axes register each EVID-00 alternative (⑦ A · B ·
//!   하위 TF 트레일, ⑩ 0.35 · 0.5 · 하반부 · RETEST_HOLD 확인 뒤 게시, ⑭ τ_max ∞ · churn · MAJOR만,
//!   ⑮ −0.10·A · +0.25·폭).
//! - ③ 단일 진입 100 % = CONFIRMATION 1.0 (the TRIGGERED stage; SCOUT is pre-trigger), SCOUT and
//!   CONVICTION 0.
//! - ⑤ 고정 TP 40/60 = TACTICAL 40 / runner 60 for every alignment (MGMT-02 column notation).
//! - ⑬ 50 % resting + 50 % REJECT 조건부 = `mgmt.runner_fraction.against` 0.5: the runner half is
//!   then handled by the MGMT-02 REJECT rule like any runner.
//! - ⑭ churn arm = the PARAM-00 value "24봉 안 2회"; τ_max arm = ∞ (the grid end; 2 · 5 are R07-a
//!   rows 14-15, a separate numeric axis).
//! - `mgmt.max_adds` ∈ [0, 2]: the `Layer` contract admits PYRAMID layers 1 and 2 only.
//! - **Context arms ⑳ ㉑ ㉒ ㉓** (PLAN I38-a · I38-b "절제 on/off", 컨텍스트 층 원칙 "I33에서 넣은
//!   버전/뺀 버전 비교"): one context switch OFF each (`crate::replay::context::ContextSwitches`). ⑲
//!   stays reserved for the EVID-00 RANGE ratchet arm (R07 잔여, M1 이후), so the context arms are
//!   numbered from 20. ⑳~㉒ registered 2026-09-27 before any context replay result was read (T135);
//!   ㉓ (liquidation map, I38-b) registered 2026-09-27 before any liquidation-map replay result;
//!   ㉔ (D-30 event windows) and ㉕ (macro regime evidence, I38-c) registered 2026-09-27 before any
//!   macro replay result. ㉔ switches off a canon core rule (D-30): it measures what the windows
//!   cost or save, and I33 reads it as such — dropping the windows would need a canon change. ㉖
//!   (macro surprise evidence, I38-f) registered 2026-09-28 before any surprise replay result. ㉗ (TEXT
//!   classification, I38-d) registered 2026-09-28 before any text-layer replay result. ㉘ (Deribit
//!   options — `VOL_REGIME` · `OPTIONS_GAMMA`, I38-e) and ㉙ (cross-venue premium — `CROSS_VENUE`, I38-e)
//!   registered 2026-09-28 before any options/cross-venue replay result.
mod apply;
pub mod grid;
mod hash;
pub mod hypothesis;
mod policy_set;
pub mod toml_subset;

use crypto_domain::num::Rate;

pub use apply::{ArmConfig, build_arm_config, build_delta_config, load_arm_config};
pub use hash::{ARM_CONFIG_SECTION_TAG, project_sections};
pub use policy_set::{ArmPolicySet, PendingSwitches, validate_policies};

/// The EVID-00 절제 axes ①~⑱ (⑲ is R07 잔여, M1 이후).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum AblationArm {
    /// ① 지도(D1 이상 레벨) → 4H·1H 구역만.
    MapHigherLevels,
    /// ② 여지 게이트 → 카드 무제한 생성.
    RoomGate,
    /// ③ 단계 진입 → 단일 진입 100 %.
    StagedEntry,
    /// ④ 불타기 ①② → 추가 없음.
    Pyramid,
    /// ⑤ 정렬별 러너 → 고정 TP 40/60.
    RunnerByAlignment,
    /// ⑥ sTF 관리 → 3분봉 관리.
    StfManagement,
    /// ⑦ 러너 규칙(D-25) C → A / B / 하위 TF 트레일.
    RunnerRule,
    /// ⑧ 거부형 논지(D-23) 2봉 → 1봉.
    RejectionThesis,
    /// ⑨ 돌파형 ACCEPT 후 논지(D-23) 뒤집힌 구역 2봉 → mid 1종가.
    AcceptanceThesis,
    /// ⑩ 가격 배치 경계 페그 0.15 → 0.35 / 0.5 / 하반부 / RETEST_HOLD 확인 뒤 게시.
    PricePlacement,
    /// ⑪ R 분모 E → I.
    RDenominator,
    /// ⑫ T1_NEAR_REJECT(D-26) 켬 → 끔.
    NearReject,
    /// ⑬ AGAINST T1 실현(D-26) 100 % resting → 50 % resting + 50 % REJECT 조건부.
    AgainstRealization,
    /// ⑭ 지도 밀도(D-32) τ_max · churn · 단일 상위 TF 피벗 blocking.
    MapDensity,
    /// ⑮ TACTICAL 위치(D-26) +0.10·A → −0.10·A / +0.25·폭.
    TacticalOffset,
    /// ⑯ 구역 기하(D-29) sTF 투영 → 지도 원폭 + ε uncertainty(c_eps 1.0).
    ZoneGeometry,
    /// ⑰ R7 상위 TF 반대 구조(D-38) THESIS_DEGRADE → EXIT(`HTF_REVERSAL`).
    HtfReversal,
    /// ⑱ RANGE 출처 SB·RF(D-37) 주 카드 → 부 카드.
    RangeRejectionRank,
    /// ⑳ 컨텍스트 펀딩(I38-a) 켬 → 끔: FUNDING MISSING, `fund_rate` = fallback, RF4 · RF6 UNKNOWN.
    ContextFunding,
    /// ㉑ 컨텍스트 증거 제공자 RF3 · RF4 · RF6(I38-a) 켬 → 끔.
    ContextProviders,
    /// ㉒ 컨텍스트 미세구조 CVD · OFI · 테이커(I38-a) 켬 → 끔.
    ContextMicro,
    /// ㉓ 컨텍스트 청산맵(지도 생산자 7, I38-b) 켬 → 끔: `LIQ_PRESSURE` 증거 항목 없음.
    ContextLiquidation,
    /// ㉔ 이벤트 창(D-30, I38-c) 켬 → 끔: `EVENT_WINDOW` 태그·창 안 증가 차단·증가 주문 취소 없음.
    ContextEventWindow,
    /// ㉕ 거시 레짐(I38-c) 켬 → 끔: `MACRO_REGIME` 증거 항목 없음.
    ContextMacroRegime,
    /// ㉖ 거시 서프라이즈(I38-f) 켬 → 끔: `MACRO_SURPRISE` 증거 항목 없음.
    ContextMacroSurprise,
    /// TEXT classification (I38-d) ON -> OFF: no `EVENT_IMPACT` card evidence and no FALLBACK alert record.
    ContextText,
    /// ㉘ Deribit 옵션(I38-e) 켬 → 끔: `VOL_REGIME` · `OPTIONS_GAMMA` 증거 항목 없음.
    ContextOptions,
    /// ㉙ 크로스베뉴 프리미엄(I38-e) 켬 → 끔: `CROSS_VENUE` 증거 항목 없음.
    ContextCrossVenue,
}

impl AblationArm {
    pub const ALL: [AblationArm; 28] = [
        AblationArm::MapHigherLevels,
        AblationArm::RoomGate,
        AblationArm::StagedEntry,
        AblationArm::Pyramid,
        AblationArm::RunnerByAlignment,
        AblationArm::StfManagement,
        AblationArm::RunnerRule,
        AblationArm::RejectionThesis,
        AblationArm::AcceptanceThesis,
        AblationArm::PricePlacement,
        AblationArm::RDenominator,
        AblationArm::NearReject,
        AblationArm::AgainstRealization,
        AblationArm::MapDensity,
        AblationArm::TacticalOffset,
        AblationArm::ZoneGeometry,
        AblationArm::HtfReversal,
        AblationArm::RangeRejectionRank,
        AblationArm::ContextFunding,
        AblationArm::ContextProviders,
        AblationArm::ContextMicro,
        AblationArm::ContextLiquidation,
        AblationArm::ContextEventWindow,
        AblationArm::ContextMacroRegime,
        AblationArm::ContextMacroSurprise,
        AblationArm::ContextText,
        AblationArm::ContextOptions,
        AblationArm::ContextCrossVenue,
    ];

    /// Number ①~⑱ = 1..=18 (EVID-00), ⑳~㉙ = 20..=29 (context arms, module docs; ⑲ reserved).
    pub fn number(self) -> u8 {
        let index = AblationArm::ALL
            .iter()
            .position(|arm| *arm == self)
            .unwrap_or_default();
        let number = if index < 18 { index + 1 } else { index + 2 };
        u8::try_from(number).unwrap_or_default()
    }

    pub fn from_number(number: i64) -> Option<AblationArm> {
        AblationArm::ALL
            .iter()
            .copied()
            .find(|arm| i64::from(arm.number()) == number)
    }
}

/// How a key's value is written in an arm file.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ValueKind {
    /// Decimal string, e8 exact (`"0.35"`); `signed` admits a leading `-`.
    Rate {
        signed: bool,
    },
    /// Non-negative integer.
    Count,
    /// Integer ≥ 1 or the string `"INF"`.
    CountOrInfinite,
    Bool,
    /// One of the listed strings.
    Choice(&'static [&'static str]),
}

/// A typed value of a registry key.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum ArmValue {
    Rate(Rate),
    Count(u32),
    Infinite,
    Bool(bool),
    Choice(&'static str),
}

macro_rules! config_keys {
    ($($(#[$doc:meta])* $name:ident => $path:literal, $kind:expr;)*) => {
        /// Config keys the arms touch (path = `section.key`).
        #[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
        pub enum ConfigKey {
            $($(#[$doc])* $name,)*
        }

        impl ConfigKey {
            pub const ALL: &'static [ConfigKey] = &[$(ConfigKey::$name,)*];

            pub fn path(self) -> &'static str {
                match self {
                    $(ConfigKey::$name => $path,)*
                }
            }

            pub fn kind(self) -> ValueKind {
                match self {
                    $(ConfigKey::$name => $kind,)*
                }
            }
        }
    };
}

const RATE: ValueKind = ValueKind::Rate { signed: false };

config_keys! {
    /// ① `MapPolicy.level_scope` (views).
    MapLevelScope => "map.level_scope", ValueKind::Choice(&["D1_AND_ABOVE", "H4_H1_ONLY"]);
    /// ② `ScenarioPolicy.room_gate` (`gate_thresholds`).
    CardRoomGate => "card.room_gate", ValueKind::Bool;
    /// ③ `ReservationPolicy.stage_split` (single declaration).
    StageSplitScout => "card.stage_split.scout", RATE;
    StageSplitConfirmation => "card.stage_split.confirmation", RATE;
    StageSplitConviction => "card.stage_split.conviction", RATE;
    /// ④ `ReservationPolicy.max_adds`.
    MaxAdds => "mgmt.max_adds", ValueKind::Count;
    /// ⑤ ⑬ `ScenarioPolicy.runner_fraction` (single declaration; manage reads the pinned table).
    RunnerWith => "mgmt.runner_fraction.with", RATE;
    RunnerNeutral => "mgmt.runner_fraction.neutral", RATE;
    RunnerAgainst => "mgmt.runner_fraction.against", RATE;
    /// ⑥ management timeframe (no 3m bars in the kernel; pending).
    ManageTf => "mgmt.manage_tf", ValueKind::Choice(&["STF", "M3"]);
    /// ⑦ `MgmtPolicy.runner_rule` (C · A · B); LOWER_TF_TRAIL pending (not modelled).
    RunnerRule => "mgmt.runner_rule", ValueKind::Choice(&["C", "A", "B", "LOWER_TF_TRAIL"]);
    /// ⑧ `ThesisPolicy.rejection` (`crypto_scenario::thesis`).
    RejectionThesis => "thesis.rejection", ValueKind::Choice(&["ACCEPT_AGAINST", "ONE_BAR"]);
    /// ⑨ `ThesisPolicy.acceptance`.
    AcceptanceThesis => "thesis.acceptance", ValueKind::Choice(&["FLIPPED_ZONE_TWO_CLOSES", "MID_ONE_CLOSE"]);
    /// ⑩ `ScenarioPolicy.peg_cap_k` (single declaration; the entry intent receives it).
    PegCap => "exec.peg_cap", RATE;
    /// ⑩ placement rule (`crypto-shadow::limit_policy`, 80 %).
    PegRule => "exec.peg_rule", ValueKind::Choice(&["BOUNDARY", "LOWER_HALF", "RETEST_HOLD_CONFIRM"]);
    /// ⑪ `SizingPolicy.r_denominator` (`sizing::size_stage_with`).
    RDenominator => "risk.r_denominator", ValueKind::Choice(&["E", "I"]);
    /// ⑫ `MgmtPolicy.near_reject.enabled`.
    NearReject => "mgmt.near_reject.enabled", ValueKind::Bool;
    /// ⑭ `MapPolicy.fatigue_tau_max` override.
    FatigueTauMax => "map.fatigue_tau_max", ValueKind::CountOrInfinite;
    /// ⑭ `MapPolicy.churn` override (both keys together).
    ChurnWindowBars => "map.churn.window_bars", ValueKind::Count;
    ChurnMinCrossings => "map.churn.min_crossings", ValueKind::Count;
    /// ⑭ `MapPolicy.single_htf_pivot_blocking` override.
    SingleHtfPivot => "map.single_htf_pivot_blocking", ValueKind::Choice(&["STRICT", "MAJOR_ONLY"]);
    /// ⑮ `MgmtPolicy.tp_offset_a` (× A_pin, signed).
    TpOffset => "mgmt.tp_offset", ValueKind::Rate { signed: true };
    /// ⑮ `MgmtPolicy.tp_offset_width` (TACTICAL offset in zone widths).
    TpOffsetWidth => "mgmt.tp_offset_width", RATE;
    /// ⑯ `MapPolicy.zone_geometry` (D-29): `RAW_WIDTH_UNCERTAINTY` = `ZoneGeometry::MapRaw`.
    ZoneGeometry => "map.zone_geometry", ValueKind::Choice(&["STF_PROJECTION", "RAW_WIDTH_UNCERTAINTY"]);
    /// ⑯ `LsmPolicy.eps_uncertainty_c` (`c_eps`; ε = max(tick, eps_k·A_s + c·band half-width)).
    EpsUncertaintyC => "lsm.eps_uncertainty_c", RATE;
    /// ⑰ `MgmtPolicy.htf_reversal`.
    R7Action => "mgmt.r7_action", ValueKind::Choice(&["THESIS_DEGRADE", "EXIT"]);
    /// ⑱ `ScenarioPolicy.range_rejection_rank` (`rank::evaluate_rank_with`).
    RangeRejectionRank => "rank.range_rejection", ValueKind::Choice(&["PRIMARY", "SECONDARY"]);
    /// ⑳ `ContextSwitches.funding` (`crate::replay::context`).
    ContextFunding => "context.funding", ValueKind::Bool;
    /// ㉑ `ContextSwitches.providers`.
    ContextProviders => "context.providers", ValueKind::Bool;
    /// ㉒ `ContextSwitches.micro`.
    ContextMicro => "context.micro", ValueKind::Bool;
    /// ㉓ `ContextSwitches.liquidation`.
    ContextLiquidation => "context.liquidation", ValueKind::Bool;
    /// ㉔ `ContextSwitches.event_window`.
    ContextEventWindow => "context.event_window", ValueKind::Bool;
    /// ㉕ `ContextSwitches.macro_regime`.
    ContextMacroRegime => "context.macro_regime", ValueKind::Bool;
    /// ㉖ `ContextSwitches.macro_surprise`.
    ContextMacroSurprise => "context.macro_surprise", ValueKind::Bool;
    /// ㉗ `ContextSwitches.text_layer`.
    ContextText => "context.text_layer", ValueKind::Bool;
    /// ㉘ `ContextSwitches.options_context`.
    ContextOptions => "context.options", ValueKind::Bool;
    /// ㉙ `ContextSwitches.cross_venue_context`.
    ContextCrossVenue => "context.cross_venue", ValueKind::Bool;
    /// I47 optional record-only context axes (default OFF).
    ContextSentiment => "context.sentiment", ValueKind::Bool;
    ContextLiquidity => "context.liquidity", ValueKind::Bool;
    ContextCot => "context.cot", ValueKind::Bool;
    ContextOiAggregate => "context.oi_aggregate", ValueKind::Bool;
    /// R07-a rows 2-4: `ScenarioPolicy.room_min_r` (D-24; room gate and checkpoint read it).
    RoomMinRWith => "card.room_min_r.with", RATE;
    RoomMinRNeutral => "card.room_min_r.neutral", RATE;
    RoomMinRAgainst => "card.room_min_r.against", RATE;
    /// R07-a rows 5-6: `ScenarioPolicy.emergency_m` (ENTRY-04 · MGMT-02; ratchet, room gate,
    /// pricing and orders read the one field).
    EmergencyM => "mgmt.emergency_m", RATE;
    /// R07-a rows 12-13: `MapPolicy.core_cap` (× A_s).
    MapCoreCap => "map.core_cap", RATE;
    /// R07-a rows 17-18: `MapPolicy.link` (× A_s).
    MapLink => "map.link", RATE;
    /// R07-a rows 22-23: `EntryPolicy.k_trail` (sTF bars; trigger CONVICTION and manage facts).
    KTrail => "mgmt.k_trail", ValueKind::Count;
    /// R07-a rows 24-25: `CheckpointPolicy.horizon_bars` (sTF bars, 1H / 4H).
    HorizonH1 => "mgmt.horizon_bars.h1", ValueKind::Count;
    HorizonH4 => "mgmt.horizon_bars.h4", ValueKind::Count;
    /// R07-a rows 26-27: `ReservationPolicy.cost_budget_r` κ (× R0_plan).
    CostBudgetR => "campaign.cost_budget_r", RATE;
    /// R07-a rows 34-35: `LsmPolicy.eps_k` (× A_s).
    LsmEpsK => "lsm.eps_k", RATE;
    /// R07-a rows 36-37: `LsmPolicy.n_arm` (× A_s; `n_leave` ≥ `n_arm` holds at 2.0).
    LsmNArm => "lsm.n_arm", RATE;
    /// Hypothesis rows ([`hypothesis`]): `ScenarioPolicy.entry_price` (`crypto_scenario::cards::
    /// policy::EntryPriceRule`). Hashed only off its default (the frozen R07-a hashes stand).
    EntryPrice => "exec.entry_price", ValueKind::Choice(&["ZONE_CAP", "TRIGGER_CLOSE"]);
    /// Hypothesis rows: `MgmtPolicy.runner_trail_tf` (`crypto_campaign::manage::RunnerTrailTf`).
    /// Hashed only off its default.
    RunnerTrailTf => "mgmt.runner_trail_tf", ValueKind::Choice(&["STF", "M15"]);
}

impl ConfigKey {
    pub fn from_path(path: &str) -> Option<ConfigKey> {
        ConfigKey::ALL
            .iter()
            .copied()
            .find(|key| key.path() == path)
    }
}

/// One pre-registered arm variant.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ArmVariant {
    pub arm: AblationArm,
    pub name: &'static str,
    pub delta: &'static [(ConfigKey, ArmValue)],
}

const fn hundredths(units: i64) -> Rate {
    Rate(units * 1_000_000)
}

macro_rules! variant {
    ($arm:ident, $name:literal, [$(($key:ident, $value:expr)),+ $(,)?]) => {
        ArmVariant {
            arm: AblationArm::$arm,
            name: $name,
            delta: &[$((ConfigKey::$key, $value)),+],
        }
    };
}

use ArmValue::{Bool, Choice, Count, Infinite};

/// The pre-registered arm variants (module doc).
pub const REGISTRY: &[ArmVariant] = &[
    variant!(
        MapHigherLevels,
        "H4_H1_ONLY",
        [(MapLevelScope, Choice("H4_H1_ONLY"))]
    ),
    variant!(RoomGate, "OFF", [(CardRoomGate, Bool(false))]),
    variant!(
        StagedEntry,
        "SINGLE_ENTRY",
        [
            (StageSplitScout, ArmValue::Rate(Rate(0))),
            (StageSplitConfirmation, ArmValue::Rate(hundredths(100))),
            (StageSplitConviction, ArmValue::Rate(Rate(0))),
        ]
    ),
    variant!(Pyramid, "NO_PYRAMID", [(MaxAdds, Count(0))]),
    variant!(
        RunnerByAlignment,
        "FIXED_40_60",
        [
            (RunnerWith, ArmValue::Rate(hundredths(60))),
            (RunnerNeutral, ArmValue::Rate(hundredths(60))),
            (RunnerAgainst, ArmValue::Rate(hundredths(60))),
        ]
    ),
    variant!(StfManagement, "M3", [(ManageTf, Choice("M3"))]),
    variant!(RunnerRule, "A", [(RunnerRule, Choice("A"))]),
    variant!(RunnerRule, "B", [(RunnerRule, Choice("B"))]),
    variant!(
        RunnerRule,
        "LOWER_TF_TRAIL",
        [(RunnerRule, Choice("LOWER_TF_TRAIL"))]
    ),
    variant!(
        RejectionThesis,
        "ONE_BAR",
        [(RejectionThesis, Choice("ONE_BAR"))]
    ),
    variant!(
        AcceptanceThesis,
        "MID_ONE_CLOSE",
        [(AcceptanceThesis, Choice("MID_ONE_CLOSE"))]
    ),
    variant!(
        PricePlacement,
        "PEG_0_35",
        [(PegCap, ArmValue::Rate(hundredths(35)))]
    ),
    variant!(
        PricePlacement,
        "PEG_0_50",
        [(PegCap, ArmValue::Rate(hundredths(50)))]
    ),
    variant!(
        PricePlacement,
        "LOWER_HALF",
        [(PegRule, Choice("LOWER_HALF"))]
    ),
    variant!(
        PricePlacement,
        "RETEST_HOLD_CONFIRM",
        [(PegRule, Choice("RETEST_HOLD_CONFIRM"))]
    ),
    variant!(RDenominator, "I", [(RDenominator, Choice("I"))]),
    variant!(NearReject, "OFF", [(NearReject, Bool(false))]),
    variant!(
        AgainstRealization,
        "HALF_RESTING",
        [(RunnerAgainst, ArmValue::Rate(hundredths(50)))]
    ),
    variant!(MapDensity, "TAU_INF", [(FatigueTauMax, Infinite)]),
    variant!(
        MapDensity,
        "CHURN_ON",
        [(ChurnWindowBars, Count(24)), (ChurnMinCrossings, Count(2))]
    ),
    variant!(
        MapDensity,
        "MAJOR_ONLY",
        [(SingleHtfPivot, Choice("MAJOR_ONLY"))]
    ),
    variant!(
        TacticalOffset,
        "MINUS_0_10A",
        [(TpOffset, ArmValue::Rate(hundredths(-10)))]
    ),
    variant!(
        TacticalOffset,
        "PLUS_0_25W",
        [(TpOffsetWidth, ArmValue::Rate(hundredths(25)))]
    ),
    variant!(
        ZoneGeometry,
        "RAW_WIDTH",
        [
            (ZoneGeometry, Choice("RAW_WIDTH_UNCERTAINTY")),
            (EpsUncertaintyC, ArmValue::Rate(hundredths(100))),
        ]
    ),
    variant!(HtfReversal, "EXIT", [(R7Action, Choice("EXIT"))]),
    variant!(
        RangeRejectionRank,
        "SECONDARY",
        [(RangeRejectionRank, Choice("SECONDARY"))]
    ),
    variant!(ContextFunding, "OFF", [(ContextFunding, Bool(false))]),
    variant!(ContextProviders, "OFF", [(ContextProviders, Bool(false))]),
    variant!(ContextMicro, "OFF", [(ContextMicro, Bool(false))]),
    variant!(
        ContextLiquidation,
        "OFF",
        [(ContextLiquidation, Bool(false))]
    ),
    variant!(
        ContextEventWindow,
        "OFF",
        [(ContextEventWindow, Bool(false))]
    ),
    variant!(
        ContextMacroRegime,
        "OFF",
        [(ContextMacroRegime, Bool(false))]
    ),
    variant!(
        ContextMacroSurprise,
        "OFF",
        [(ContextMacroSurprise, Bool(false))]
    ),
    variant!(ContextText, "OFF", [(ContextText, Bool(false))]),
    variant!(ContextOptions, "OFF", [(ContextOptions, Bool(false))]),
    variant!(ContextCrossVenue, "OFF", [(ContextCrossVenue, Bool(false))]),
];

/// The registered variant `(arm, name)`.
pub fn find_variant(arm: AblationArm, name: &str) -> Option<&'static ArmVariant> {
    REGISTRY
        .iter()
        .find(|variant| variant.arm == arm && variant.name == name)
}

/// Why an arm file or its policies were refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum AblationError {
    #[error(transparent)]
    Toml(#[from] toml_subset::TomlSubsetError),
    #[error("`[arm]` needs exactly `id` (1..=18 or 20..=29) and `variant`")]
    ArmHeader,
    #[error("key `{0}` is not a registry key")]
    UnknownKey(String),
    #[error("key `{path}` uses forbidden prefix `{prefix}` (D-8 B군, T105)")]
    ForbiddenKey { path: String, prefix: &'static str },
    #[error("key `{path}`: {reason}")]
    Value { path: String, reason: &'static str },
    #[error("arm {arm:?} variant `{variant}` is not pre-registered with this delta (T135)")]
    NotRegistered { arm: AblationArm, variant: String },
    #[error("policy bounds refused arm {arm:?} `{variant}`: {rule}")]
    Bounds {
        arm: AblationArm,
        variant: &'static str,
        rule: String,
    },
    #[error("config hash failed: {0}")]
    Hash(String),
    #[error("R07-a grid row {0} is not pre-registered (rows 1..=38, T135)")]
    GridRow(u8),
    #[error("policy bounds refused R07-a grid row {row}: {rule}")]
    GridBounds { row: u8, rule: String },
}
