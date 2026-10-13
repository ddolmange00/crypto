//! Scenario card contracts (ARCHITECTURE.md §2 `ScenarioCard` · `ScenarioRevision` ·
//! `ScenarioChangeRequest`; STRATEGY §5 SC-CORE · §6 MGMT-06). No IO.
use std::collections::BTreeSet;

use serde::{Deserialize, Serialize};

use crate::campaign::CampaignPin;
use crate::envelope::Provenance;
use crate::error::{ContractError, ensure};
use crate::ids::{
    ArtifactId, CampaignId, CardId, Digest32, EpisodeId, LevelTrackId, RecipeId, RecipeVersion,
    Revision, TouchId, ViewId,
};
use crate::level::is_scenario_tf;
use crate::level::{AnchorLine, ApproachSide, EpisodeGeom, LevelEventKey, StructuralRole};
use crate::num::convert::stat_e8;
use crate::num::{E8, Px, Rate, Ts};
use crate::symbol::{Side, Symbol};
use crate::time::Tf;
use crate::trend::{Alignment, ApproachCharacter, MapBiasSource, Rank};

/// Card kind (SC-CORE 짝): `a = ABOVE` → SB ↔ SX, `a = BELOW` → RF ↔ RB.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum CardKind {
    #[serde(rename = "SC-SB")]
    SB,
    #[serde(rename = "SC-SX")]
    SX,
    #[serde(rename = "SC-RB")]
    RB,
    #[serde(rename = "SC-RF")]
    RF,
}

/// Hypothesized branch (SC-CORE 분기).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Branch {
    Rejection,
    Acceptance,
}

impl CardKind {
    /// SB, RB long; SX, RF short.
    pub const fn side(self) -> Side {
        match self {
            CardKind::SB | CardKind::RB => Side::Long,
            CardKind::SX | CardKind::RF => Side::Short,
        }
    }

    /// SB, RF rejection; SX, RB acceptance.
    pub const fn branch(self) -> Branch {
        match self {
            CardKind::SB | CardKind::RF => Branch::Rejection,
            CardKind::SX | CardKind::RB => Branch::Acceptance,
        }
    }

    /// SB, SX from above (support test); RB, RF from below (resistance test).
    pub const fn approach_side(self) -> ApproachSide {
        match self {
            CardKind::SB | CardKind::SX => ApproachSide::Above,
            CardKind::RB | CardKind::RF => ApproachSide::Below,
        }
    }

    /// The other card of the pair.
    pub const fn pair(self) -> CardKind {
        match self {
            CardKind::SB => CardKind::SX,
            CardKind::SX => CardKind::SB,
            CardKind::RB => CardKind::RF,
            CardKind::RF => CardKind::RB,
        }
    }
}

/// Entry path variant (SC-CORE 하위 변형). SX-C and RB-C are disabled by default (D-31).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum CardVariant {
    #[serde(rename = "SB-R")]
    SbR,
    #[serde(rename = "SB-S")]
    SbS,
    #[serde(rename = "SB-F")]
    SbF,
    #[serde(rename = "SX-A")]
    SxA,
    #[serde(rename = "SX-C")]
    SxC,
    #[serde(rename = "RB-R")]
    RbR,
    #[serde(rename = "RB-C")]
    RbC,
    #[serde(rename = "RF-R")]
    RfR,
    #[serde(rename = "RF-U")]
    RfU,
    #[serde(rename = "RF-F")]
    RfF,
}

impl CardVariant {
    pub const fn kind(self) -> CardKind {
        match self {
            CardVariant::SbR | CardVariant::SbS | CardVariant::SbF => CardKind::SB,
            CardVariant::SxA | CardVariant::SxC => CardKind::SX,
            CardVariant::RbR | CardVariant::RbC => CardKind::RB,
            CardVariant::RfR | CardVariant::RfU | CardVariant::RfF => CardKind::RF,
        }
    }
}

/// Entry stage (SC-CORE 진입 단계 × 카드). Declaration order = build order.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EntryStage {
    Scout,
    Confirmation,
    Conviction,
}

/// Card tags (SC-CORE 카드 필드 태그). `M1_MISSING` · `BOOK_MISSING` · `FUNDING_ESTIMATED` are
/// the capability tags of SC-CORE 「창·결손에서의 진입」 (1m MISSING, BOOK MISSING, FUNDING
/// MISSING rows; T42 "카드 태그 기록", I13 "결손은 태그일 뿐").
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum CardTag {
    TfConflict,
    EventWindow,
    Gapped,
    Late,
    RoleUncertain,
    #[serde(rename = "M1_MISSING")]
    M1Missing,
    BookMissing,
    FundingEstimated,
}

/// Scenario lifecycle (SC-CORE 상태 3축 ②); REVISED is a revision event while ARMED.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ScenarioLifecycle {
    Created,
    Armed,
    Triggered,
    Closed,
    Invalidated,
    Expired,
}

/// Build state (SC-CORE 상태 3축 ③).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum BuildState {
    Unbuilt,
    ScoutPending,
    ScoutFilled,
    ConfirmationPending,
    ConfirmationFilled,
    ConvictionPending,
    ConvictionFilled,
}

/// Price band `[lo, hi]` on the e8 grid (anchor zone, entry band).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ZoneBand {
    pub lo: Px,
    pub hi: Px,
}

/// D-66 (engine v61) strength facts of the card's anchor view, pinned at creation like
/// `anchor_zone` (D-60: never re-looked up in the current views): the highest member TF and the
/// member counts. Display and score only (D-48), never a gate.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AnchorStrength {
    /// Highest member TF of the view.
    pub top_tf: Tf,
    /// Members of the view (every producer).
    pub members: u32,
    /// Confirmed swing-pivot members (OBS-03 #1).
    pub swing_members: u32,
}

/// `T2 | BLUE_SKY` (SC-CORE 생성 조건 ②).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum SecondTarget {
    /// Next blocking view and its near boundary.
    View { view_id: ViewId, near: Px },
    /// No blocking beyond T1: virtual target price.
    BlueSky { virtual_px: Px },
}

/// What T1 is (SC-CORE 생성 조건 ②): the nearest blocking view, or for a rejection card the
/// unconfirmed approach-origin extreme band when it is nearer (OBS-04 blocking table "접근 기원
/// 극점", T64) — a provisional band with no view identity.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum FirstTargetRef {
    View { view_id: ViewId },
    ApproachOrigin { band: ZoneBand },
}

/// `targets[T1, T1_near, T2|BLUE_SKY]`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Targets {
    pub t1: FirstTargetRef,
    /// Near boundary of T1 (long `T1.lo`, short `T1.hi`).
    pub t1_near: Px,
    pub t2: SecondTarget,
}

/// Source of a card evidence item (SC-CORE 카드 필드 `supporting_evidence[]` ·
/// `conflicting_evidence[]`): the demoted evidence providers RF3 · RF4 · RF6 (§15 D-19), the six
/// microstructure features (PLAN I28 C60-01), the liquidation map (OBS-03 #7, PLAN I38-b), the US
/// macro regime and surprise (PLAN I38-c · I38-f), the §19 TEXT classification (PLAN I38-d) and the
/// Deribit implied-vol regime, dealer gamma walls and multi-venue positioning (PLAN I38-e).
/// Closed set.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EvidenceSource {
    #[serde(rename = "RF3")]
    Rf3,
    #[serde(rename = "RF4")]
    Rf4,
    #[serde(rename = "RF6")]
    Rf6,
    Cvd,
    Ofi,
    TakerShare,
    Absorption,
    Reload,
    #[serde(rename = "SWEEP_1M")]
    Sweep1m,
    /// Liquidation pressure at the card's anchor zone: map producer 7 (STRATEGY OBS-03 #7, a
    /// strength modifier of an existing zone, `D_ESTIMATED`; PLAN I38-b C90-17).
    LiqPressure,
    /// US macro risk regime (S&P 500 trend · VIX · broad dollar · 10-year yield first releases, STRATEGY §21-2
    /// context axis, `C_MODELLED`; PLAN I38-c C90-19).
    MacroRegime,
    /// A CPI · core PCE · NFP · FOMC surprise vs its Kalshi ``MARKET_IMPLIED`` reading within the post-release
    /// horizon (STRATEGY §18-0 2, `C_MODELLED`; PLAN I38-f). Record only, like `MacroRegime` (I14).
    MacroSurprise,
    /// A §19 TEXT classification (`VALID`, `magnitude > 0`, `direction` POSITIVE/NEGATIVE) affecting the card's
    /// symbol (STRATEGY §19 · §18-1 "뉴스(비정형)"; PLAN I38-d C90-20). Record only, like `MacroSurprise` (I14):
    /// never a size, gate or automatic exit (RISK-00 5).
    EventImpact,
    /// Deribit DVOL implied-vol regime read through the card's side, like `MacroRegime` but crypto's own vol
    /// index instead of VIX (STRATEGY §21-2 컨텍스트 축; PLAN I38-e C90-22). Record only (I14); BTC/ETH only
    /// (Deribit lists no other core-symbol option chain, structurally MISSING elsewhere).
    VolRegime,
    /// A dealer-gamma (GEX) wall (call/put) inside the card's anchor zone — a strength modifier like
    /// `LiqPressure`, not a level (STRATEGY §21-2, D-19 "옵션은 컨텍스트 증거로만"; PLAN I38-e C90-22). Record
    /// only (I14); BTC/ETH only.
    OptionsGamma,
    /// Coinbase-vs-Binance premium (institutional flow direction; CryptoQuant "Coinbase Premium Index" reading)
    /// through the card's side (STRATEGY §21-2; PLAN I38-e C90-22). Record only (I14); BNB has no Coinbase spot
    /// listing (structurally MISSING).
    CrossVenue,
    /// Alternative.me Fear & Greed contrarian context (I47 A8). Record only (I14).
    FearGreed,
    /// Thirty-day total stablecoin supply change (I47 A5). Record only (I14).
    StablecoinLiquidity,
    /// CFTC TFF leveraged-funds net / OI, trailing published-week z (I47 A7).
    /// BTC/ETH only; record only (I14).
    CotPositioning,
    /// Cross-venue OI-weighted settled funding (I47 B1/B2). Record only (I14).
    /// Overlaps RF4's funding family: count that family once.
    OiAggregateFunding,
}

/// Side-naming verdict of an evidence item. SILENT and UNKNOWN items are never card evidence:
/// UNKNOWN stays UNKNOWN (I13) and is not laundered into either list.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EvidenceStance {
    Supporting,
    Conflicting,
}

/// One evidence item on a card. Recorded only: never a size, score or probability (I14).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EvidenceItem {
    pub source: EvidenceSource,
    pub stance: EvidenceStance,
    /// Worst grade of the inputs the verdict read (OBS-01).
    pub provenance: Provenance,
    /// Latest `available_at` of those inputs; `<=` the revision's decision time (I1).
    pub available_at: Ts,
}

/// Card pin (ARCHITECTURE.md §2 `pin{…}`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CardPin {
    /// Full bundle identity; None decodes historical/primitive records, never new runtime entry.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub package: Option<Box<crate::strategy_activation::PackagePin>>,
    pub map_revision: Revision,
    pub recipe_versions: Vec<RecipeVersion>,
    pub config_hash: Digest32,
    pub emergency_px: Px,
    pub calibration_artifact_id: Option<ArtifactId>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ScenarioCardFields {
    pub card_id: CardId,
    pub revision: Revision,
    pub symbol: Symbol,
    pub scenario_tf: Tf,
    pub view_id: ViewId,
    /// LSM track the card follows (`LevelEvent.track_id`; stable across view re-keys).
    pub track_id: LevelTrackId,
    pub episode_id: EpisodeId,
    /// Touch the card is bound to (OBS-05 L02 `touch_id`, the consume key after a TTL, T60);
    /// `None` for a card created at LEVEL_APPROACH before its first TOUCH.
    pub touch_id: Option<TouchId>,
    /// History attribute copied from the parent LevelZone; never decides the kind (SC-CORE).
    pub structural_role: StructuralRole,
    pub side: Side,
    pub kind: CardKind,
    pub variant: CardVariant,
    pub lifecycle: ScenarioLifecycle,
    pub alignment: Alignment,
    pub map_bias_source: MapBiasSource,
    pub rank: Rank,
    pub approach_character: Option<ApproachCharacter>,
    /// Recorded only; never sizes or probabilities before EVID-04 (I14).
    #[serde(with = "stat_e8")]
    pub evidence_score_f64: f64,
    /// Rate e8 in [0, 1]; `None` until a calibration artifact passes EVID-04.
    pub calibrated_probability: Option<Rate>,
    pub anchor_zone: ZoneBand,
    /// Episode geometry frozen at TOUCH (OBS-05); `None` while the level is not yet touched.
    pub pinned_geometry: Option<EpisodeGeom>,
    /// D-66 anchor-view strength at creation; `None` for cards created before engine v61, with
    /// `card.anchor_strength` off, or when the view was not in the set. Not serialized when
    /// `None`, so earlier records keep their bytes.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub anchor_strength: Option<AnchorStrength>,
    /// D-70 indicator line of the anchor view at creation (`None` = a structure zone, and every
    /// card before engine v62). Not serialized when `None`, so earlier records keep their bytes.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub anchor_line: Option<AnchorLine>,
    pub stages: Vec<EntryStage>,
    /// Thesis line I.
    pub thesis_px: Px,
    /// Emergency line E.
    pub emergency_px: Px,
    pub targets: Targets,
    pub net_room_r: Rate,
    pub allowed_recipes: Vec<RecipeId>,
    /// SUPPORTING items, ascending by source.
    pub supporting_evidence: Vec<EvidenceItem>,
    /// CONFLICTING items, ascending by source.
    pub conflicting_evidence: Vec<EvidenceItem>,
    pub tags: BTreeSet<CardTag>,
    /// TTL in sTF bars, counted on sTF closes including gapped bars.
    pub ttl_bars: u32,
    pub pin: CardPin,
    pub created_at: Ts,
    pub revised_at: Ts,
}

fn is_evidence_list(items: &[EvidenceItem], stance: EvidenceStance, decided_at: Ts) -> bool {
    items
        .iter()
        .all(|item| item.stance == stance && item.available_at <= decided_at)
        && items.windows(2).all(|pair| pair[0].source < pair[1].source)
}

fn check_scenario_card(fields: &ScenarioCardFields) -> Result<(), ContractError> {
    const OBJECT: &str = "ScenarioCard";
    ensure(
        is_scenario_tf(fields.scenario_tf),
        OBJECT,
        "scenario_tf is 15m, 1H or 4H",
    )?;
    ensure(
        fields.variant.kind() == fields.kind,
        OBJECT,
        "variant belongs to kind",
    )?;
    ensure(
        fields.kind.side() == fields.side,
        OBJECT,
        "side follows kind (SB·RB long, SX·RF short)",
    )?;
    ensure(
        fields.anchor_zone.lo <= fields.anchor_zone.hi,
        OBJECT,
        "anchor_zone lo <= hi",
    )?;
    let emergency_beyond_thesis = match fields.side {
        Side::Long => fields.emergency_px < fields.thesis_px,
        Side::Short => fields.emergency_px > fields.thesis_px,
    };
    ensure(
        emergency_beyond_thesis,
        OBJECT,
        "E lies beyond I (E = I ∓ max(m·A_pin, tick), SC-CORE 논지선 I와 비상선 E)",
    )?;
    ensure(
        !fields.stages.is_empty() && fields.stages.windows(2).all(|pair| pair[0] < pair[1]),
        OBJECT,
        "stages non-empty, in SCOUT < CONFIRMATION < CONVICTION order, no repeats",
    )?;
    ensure(
        fields
            .calibrated_probability
            .is_none_or(|probability| (0..=E8).contains(&probability.0)),
        OBJECT,
        "calibrated_probability in [0, 1]",
    )?;
    ensure(
        fields
            .anchor_strength
            .is_none_or(|s| s.members > 0 && s.swing_members <= s.members),
        OBJECT,
        "anchor strength: at least one member, swing members within the members (D-66)",
    )?;
    ensure(
        fields.pinned_geometry.is_some() == fields.touch_id.is_some(),
        OBJECT,
        "episode geometry is pinned iff the card is bound to a TOUCH (OBS-05 동결 기하)",
    )?;
    ensure(
        is_evidence_list(
            &fields.supporting_evidence,
            EvidenceStance::Supporting,
            fields.revised_at,
        ) && is_evidence_list(
            &fields.conflicting_evidence,
            EvidenceStance::Conflicting,
            fields.revised_at,
        ) && fields.supporting_evidence.iter().all(|item| {
            fields
                .conflicting_evidence
                .iter()
                .all(|other| other.source != item.source)
        }),
        OBJECT,
        "evidence lists: own stance, one item per source ascending, disjoint, available by \
         revised_at (I1)",
    )?;
    ensure(fields.ttl_bars > 0, OBJECT, "ttl_bars > 0")?;
    ensure(
        fields.created_at <= fields.revised_at,
        OBJECT,
        "created_at <= revised_at",
    )
}

validated_contract!(
    /// Scenario card (SC-CORE 카드 필드).
    #[derive(Debug, Clone)]
    ScenarioCard,
    ScenarioCardFields,
    check_scenario_card
);

impl ScenarioCard {
    pub fn branch(&self) -> Branch {
        self.kind.branch()
    }

    pub fn approach_side(&self) -> ApproachSide {
        self.kind.approach_side()
    }
}

/// `ScenarioRevision.kind` (ARCHITECTURE.md §2).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ScenarioRevisionKind {
    Created,
    Revised,
    Promoted,
    Invalidated,
    Expired,
    Replaced,
}

/// What caused a revision or a change request. `LevelEvent`, `Trigger` and `ChangeRequest` are
/// the ARCHITECTURE.md §2 refs; `MapRevision` (view geometry or a new blocking view, REVISED)
/// and `TtlElapsed` (EXPIRED) cover causes that are not events.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum RevisionCause {
    /// Pinned package assessment recorded with the same decision time and content digest.
    PackageEvaluation {
        at: Ts,
        assessment_hash: Digest32,
    },
    LevelEvent(LevelEventKey),
    Trigger {
        card_id: CardId,
        consume_key: Digest32,
    },
    ChangeRequest {
        campaign_id: CampaignId,
        current_revision: Revision,
    },
    MapRevision {
        map_revision: Revision,
    },
    TtlElapsed {
        at: Ts,
    },
    /// The entry campaign of the card closed (SC-CORE 수명표 "임의 → 캠페인 CLOSED → CLOSED").
    CampaignClosed {
        campaign_id: CampaignId,
    },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ScenarioRevisionFields {
    pub card_id: CardId,
    pub from: Revision,
    pub to: Revision,
    pub kind: ScenarioRevisionKind,
    pub cause: RevisionCause,
}

fn check_scenario_revision(fields: &ScenarioRevisionFields) -> Result<(), ContractError> {
    ensure(
        fields.from.0.checked_add(1) == Some(fields.to.0),
        "ScenarioRevision",
        "to = from + 1 (append-only, single writer)",
    )
}

validated_contract!(
    /// Card revision written only by the crypto-scenario reducer (ARCHITECTURE.md §1-1).
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    ScenarioRevision,
    ScenarioRevisionFields,
    check_scenario_revision
);

/// `ScenarioChangeRequest.action` (MGMT-06).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ChangeAction {
    Promote,
    Replan,
}

/// Management policy change a campaign asks for (MGMT-06: PROMOTE sets the runner policy to WITH,
/// allows PYRAMID and raises S; REPLAN moves the target to the next blocking view).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PolicyDelta {
    pub runner_alignment: Option<Alignment>,
    pub pyramid_allowed: Option<bool>,
    pub target_view: Option<ViewId>,
    pub close_stop_floor: Option<Px>,
}

/// Campaign → runtime → scenario reducer; the campaign never writes a revision itself.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ScenarioChangeRequest {
    pub campaign_id: CampaignId,
    pub entry_card_pin: CampaignPin,
    pub current_revision: Revision,
    pub action: ChangeAction,
    pub cause: RevisionCause,
    pub requested_policy_delta: PolicyDelta,
}
