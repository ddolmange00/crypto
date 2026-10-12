//! RecipePackage contract types (STRATEGY §5 PB-CORE "하나의 레시피 문서에는 다음 항목이 함께
//! 있어야 한다" + "RecipePackage의 관리 계약 필수축"; ARCHITECTURE §9 `strategies/packages`).
//!
//! Every struct is `deny_unknown_fields`: a key the contract does not name is a compile error, so a
//! package cannot carry an unreviewed knob. The mirror JSON Schema is
//! `strategies/schema/strategy_package.v1.json`. Predicates are closed enums (the PB-CORE trigger
//! vocabulary [`TriggerEventKind`], LSM phases and level events) — no free-form code.
//!
//! What a package may NOT contain (PB-CORE): target coordinates, the pair card, the alignment tag,
//! the thesis line I and the emergency line E (card-owned), and any Campaign common policy value
//! (action priority, R0_plan/R_filled, BUILD/PYRAMID math, ratchet, promotion, accounting). A
//! package can only tighten the common policy ([`PolicyDelta`]).
use std::collections::BTreeSet;

use crypto_domain::capability::Capability;
use crypto_domain::level::{LevelEventKind, LsmPhase};
use crypto_domain::scenario::{CardKind, CardVariant, EntryStage};
use crypto_domain::trend::Alignment;
use crypto_domain::trigger::{PriceBasis, TriggerEventKind};
use serde::{Deserialize, Serialize};

use super::decimal::DecimalText;
use crate::evidence::EvidenceProvider;

/// Value of the `schema` field of every package (§5-6 tag form).
pub const PACKAGE_SCHEMA: &str = "crypto.v3.strategy_package.v1";

/// Marker the canon uses where it is silent (brief: write `미확인` rather than invent).
pub const UNCONFIRMED: &str = "미확인";

/// Package lifecycle (PB-CORE: `DRAFT → CONTRACT_TESTED → RESEARCH_EVALUATED → PAPER_CANDIDATE →
/// ACCEPTED/REJECTED`; "명칭 변경으로 승격되지 않는다").
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Lifecycle {
    Draft,
    ContractTested,
    ResearchEvaluated,
    PaperCandidate,
    Accepted,
    Rejected,
}

/// Package tier (ARCHITECTURE §2/§9: recipes are Tier A packages).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum PackageTier {
    A,
}

/// Recipe family (STRATEGY §5 PB01~PB05).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum Family {
    #[serde(rename = "PB01")]
    Pb01,
    #[serde(rename = "PB02")]
    Pb02,
    #[serde(rename = "PB03")]
    Pb03,
    #[serde(rename = "PB04")]
    Pb04,
    #[serde(rename = "PB05")]
    Pb05,
}

/// D-19 disposition of the source weapon (only absorbed recipes become packages).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Disposition {
    /// "트리거 레시피로 흡수" (D-19, §15 "레시피 이식").
    Recipe,
    /// A package with no legacy weapon (new Tier A recipe).
    New,
}

/// Lineage (PB-CORE: "옛 무기를 레시피로 합쳐도 원래 기회·체결·실험 계보는 유지한다").
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Lineage {
    pub disposition: Disposition,
    /// Arm A weapon ids (`strategies/<family>/<id>/`).
    pub weapons: Vec<String>,
    /// Arm A source paths the semantics come from (read-only).
    pub legacy_paths: Vec<String>,
    /// Canon rows the mapping rests on (`STRATEGY §15 …`).
    pub canon: Vec<String>,
}

/// PB-CORE "경제적 가설".
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Hypothesis {
    pub economic: String,
    pub refuted_by: Vec<String>,
}

/// ARCHITECTURE §3-10: required/optional capability and effective start.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Capabilities {
    pub required: BTreeSet<Capability>,
    pub optional: BTreeSet<Capability>,
    /// `YYYY-MM-DD` or [`UNCONFIRMED`].
    pub effective_from: String,
}

/// Scenario timeframe a package supports (card sTF, STRATEGY §5 "시나리오 TF 1H|4H"; 15m = D-50,
/// opt-in: a package that lists `M15` may be bound to the 15m lane, existing bodies are unchanged).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum ScenarioTf {
    M15,
    H1,
    H4,
}

/// PB-CORE "지원 범위". Alignments here filter where the recipe is used; the card's alignment tag
/// itself stays card-owned.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scope {
    pub card_kinds: BTreeSet<CardKind>,
    pub variants: BTreeSet<CardVariant>,
    pub scenario_tfs: BTreeSet<ScenarioTf>,
    pub alignments: BTreeSet<Alignment>,
    pub capabilities: Capabilities,
    /// Evidence providers the recipe reads as optional evidence (PB-CORE "선택적 증거").
    pub optional_evidence: BTreeSet<EvidenceProvider>,
}

/// PB-CORE "셋업": level state and prior events before the recipe is considered.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Setup {
    pub level_phases: BTreeSet<LsmPhase>,
    pub required_sequence: Vec<Predicate>,
    pub note: String,
}

/// Protection line event (MGMT-05: mark 1m high/low through E_rt).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ProtectionEvent {
    ERtBreach,
}

/// Closed predicate vocabulary of a condition.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Predicate {
    /// PB-CORE 공통 트리거 문법 event.
    Trigger(TriggerEventKind),
    /// LSM LevelEvent (OBS-05 L01~L21).
    LevelEvent(LevelEventKind),
    /// LSM phase at evaluation time (OBS-05 상태).
    LevelPhase(LsmPhase),
    Protection(ProtectionEvent),
    /// The provider's verdict for the card side is CONFLICTING (MGMT-00 THESIS_DEGRADE
    /// "flow·OI·펀딩 약화").
    EvidenceConflict(EvidenceProvider),
}

/// Timeframe of a condition relative to the card (D-14: management TF = scenario TF).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ConditionTf {
    /// The card's scenario TF (1H or 4H).
    Stf,
    M15,
    M5,
    M1,
}

/// Zone the condition is evaluated against (PB-CORE 트리거 문법 "앵커").
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ConditionAnchor {
    /// The card's anchor view (episode geometry).
    EntryZone,
    /// The first-fill episode's pinned geometry (SC-CORE 논지 = 짝 발화).
    PinnedZone,
    /// The management target T (MGMT-02).
    TargetZone,
    /// A pre-registered build zone ([`BuildZone`]).
    BuildZone,
}

/// Whether the event favours the card side or its pair.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EventDirection {
    WithCard,
    AgainstCard,
}

/// Bar status the condition needs.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Confirmation {
    /// A confirmed close decides (LSM is close-based, PB-CORE).
    ClosedBar,
    /// A 1m range decides (L01/L02 range transitions, E_rt breach).
    IntrabarRange,
}

/// When the observation becomes usable (§5-3 available_at; no lookahead).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum AvailableAt {
    /// `available_at` of the confirmed trigger-TF bar.
    BarClose,
    /// `LevelEvent.available_at` (sTF close + publish lag).
    LevelEvent,
    /// 1m mark sample (protection evaluation, step ③).
    #[serde(rename = "MARK_1M")]
    Mark1m,
    /// `available_at` of the evidence reading.
    EvidenceReading,
}

/// When a consumed condition may fire again (PB-CORE 트리거 문법 "소비 키").
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ResetCondition {
    NewEpisode,
    NewTouch,
    NextStfClose,
    CampaignClose,
}

/// A condition (PB-CORE: "각 condition은 최소 predicate / timeframe / price_basis /
/// required_sequence / confirmation / available_at / reset_condition"; anchor and direction are
/// the trigger-grammar 앵커 and the card-relative side).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Condition {
    pub id: String,
    pub predicate: Predicate,
    pub timeframe: ConditionTf,
    pub anchor: ConditionAnchor,
    pub direction: EventDirection,
    pub price_basis: PriceBasis,
    pub required_sequence: Vec<Predicate>,
    pub confirmation: Confirmation,
    pub available_at: AvailableAt,
    pub reset_condition: ResetCondition,
}

/// One stage the recipe supplies (PB-CORE "1차·2차·3차"): any listed condition qualifies (∨).
/// Price, time box and cancel rules stay the SC-CORE stage table's.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StageFeed {
    pub stage: EntryStage,
    pub any_of: Vec<String>,
}

/// PB-CORE "어느 단계에 어떤 트리거 사건을 공급하는가? 어느 단계를 생략하는가?" — every stage is
/// either fed or skipped.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StagePlan {
    pub feeds: Vec<StageFeed>,
    pub skipped: BTreeSet<EntryStage>,
}

/// PYRAMID request events (MGMT-03: ① T ACCEPT 뒤 뒤집힌 구역 리테스트, ② PULLBACK_RESUME).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum PyramidEvent {
    RetestAfterTAccept,
    PullbackResume,
}

/// Whether the canon answers the pyramid question for this recipe.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum AnswerStatus {
    Declared,
    /// Canon silent (`미확인`): the recipe requests nothing.
    Unconfirmed,
}

/// PB-CORE "불타기": which event requests PYRAMID (eligibility and layer risk stay MGMT-03).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PyramidPlan {
    pub status: AnswerStatus,
    pub events: BTreeSet<PyramidEvent>,
    pub note: String,
}

/// Stage a build zone serves.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum BuildZoneUse {
    Conviction,
    PyramidRetest,
    PyramidPullback,
}

/// Where a build zone is measured from.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum BuildZoneBase {
    /// The entry zone's near boundary (long `hi`, short `lo`).
    EntryZoneBoundary,
    /// The flipped target zone's boundary (long `T.hi`, short `T.lo`).
    FlippedTargetBoundary,
    /// The confirmed pullback LH (long) / HL (short) inside the correction.
    PullbackSwing,
}

/// Pre-registered build zone (PB-CORE 관리 필수축 "사전 등록 build_zones[]"). Width in `A` units
/// (A_s for CONVICTION, A_pin for PYRAMID), a decimal string; it may only be narrower than the
/// common bound ([`super::bounds::CampaignCommonBounds`]).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BuildZone {
    pub id: String,
    pub serves: BuildZoneUse,
    pub base: BuildZoneBase,
    pub width_a: DecimalText,
}

/// PB-CORE 관리 필수축 `thesis`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Thesis {
    pub statement: String,
}

/// MGMT-02 T events a recipe may name as its take-profit events (PB-CORE "보유·축소·청산").
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum TakeProfitEvent {
    Touch,
    T1NearReject,
    Reject,
    Accept,
    BreakFail,
}

/// PB-CORE 관리 계약 필수축. Condition fields hold condition ids.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Management {
    pub thesis: Thesis,
    pub hard_invalidations: Vec<String>,
    pub emergency_invalidations: Vec<String>,
    pub soft_disqualifiers: Vec<String>,
    pub add_blockers: Vec<String>,
    pub continuation_proofs: Vec<String>,
    pub build_zones: Vec<BuildZone>,
    /// "정상 역행(RISK)과 논지 사망(짝 발화)을 어떻게 구분하며".
    pub risk_vs_death: String,
    pub take_profit_events: BTreeSet<TakeProfitEvent>,
}

/// PB-CORE "위험·집행": always the Campaign common policy (MGMT-05, §8); a package cannot name
/// another route.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum RiskExecution {
    CampaignCommonPolicy,
}

/// PB-CORE "재진입·역전": always the SC-CORE re-entry table.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ReentryRule {
    ScCoreReentryTable,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Reentry {
    pub rule: ReentryRule,
    pub note: String,
}

/// Tighten-only deltas on the Campaign common policy (PB-CORE "`pyramid_allowed=false` 가능, 전역
/// `max_adds` 상향 금지"). `None` = inherit.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PolicyDelta {
    /// Only `false` is accepted.
    pub pyramid_allowed: Option<bool>,
    /// At most the common `max_adds`.
    pub max_pyramid_adds: Option<u32>,
}

/// PB-CORE "검증".
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Verification {
    /// STRATEGY §13 T rows.
    pub counterexamples: Vec<String>,
    /// "카드만 vs 카드+레시피" and the ablation arms.
    pub comparison: Vec<String>,
    pub stop_conditions: Vec<String>,
}

/// Status of a carried legacy number.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ParameterStatus {
    /// `# unverified initial` (AGENTS §4, STRATEGY §12 PARAM-00).
    UnverifiedInitial,
}

/// An Arm A detector number carried for the research record (brief: "old detector numbers carry
/// `# unverified initial` with their Arm A file:line"). Not read by any kernel decision.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LegacyParameter {
    pub name: String,
    pub value: DecimalText,
    pub unit: String,
    pub source: String,
    pub status: ParameterStatus,
}

/// A point where the canon is silent (`미확인`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Unconfirmed {
    pub topic: String,
    pub note: String,
}

/// The package (PB-CORE 항목 전부 + 관리 필수축).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecipePackage {
    pub schema: String,
    pub id: String,
    pub version: String,
    pub title: String,
    pub tier: PackageTier,
    pub lifecycle: Lifecycle,
    pub families: BTreeSet<Family>,
    pub lineage: Lineage,
    pub hypothesis: Hypothesis,
    pub scope: Scope,
    pub setup: Setup,
    pub conditions: Vec<Condition>,
    pub stages: StagePlan,
    pub pyramid: PyramidPlan,
    pub management: Management,
    pub risk_execution: RiskExecution,
    pub reentry: Reentry,
    pub policy_delta: PolicyDelta,
    pub verification: Verification,
    pub legacy_parameters: Vec<LegacyParameter>,
    pub unconfirmed: Vec<Unconfirmed>,
}
