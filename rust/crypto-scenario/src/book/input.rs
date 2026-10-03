//! Step inputs and outputs of the scenario book (PLAN I26 C50-01 · C50-05; ARCHITECTURE §5-5
//! step ⑦: scenario reads the previous step's `CampaignView`). Plain data; no IO.

use crypto_domain::campaign::CampaignView;
use crypto_domain::ids::{CardId, Digest32, LevelTrackId, Revision, ViewId};
use crypto_domain::level::{LevelEvent, LevelEventKey, LsmState};
use crypto_domain::num::{Px, Rate, Ts};
use crypto_domain::scenario::{CardKind, EntryStage, ScenarioCard, ScenarioRevision};
use crypto_domain::semantic::EventClassificationV1;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::trend::TrendContext;
use crypto_map::alignment::BtcZoneState;
use crypto_map::liquidation::{LiqMapPolicy, LiqMapSnapshot};
use crypto_map::targets::{ApproachOrigin, ConfirmedLeg};
use crypto_map::views::ViewSet;

use crate::arbitrate::{Absorber, ArbitrationVerdict, ConfirmEvidence};
use crate::cross_venue_ctx::CrossVenueReading;
use crate::evidence::EvidenceRecord;
use crate::macro_ctx::{MacroRegime, MacroSurprise};
use crate::micro::MicroEvidenceLists;
use crate::options_ctx::{DvolRegime, GammaSnapshot};
use crate::risk_geometry::GateReading;
use crate::tags::{MacroWindow, NotReadyCause, SymbolCapabilities};
use crypto_domain::envelope::Provenance;

/// One book step at a closed barrier (`decision_at`).
#[derive(Debug, Clone, Copy)]
pub struct StepInput<'a> {
    pub decision_at: Ts,
    /// Map revision in force (card `pin.map_revision`, REVISED cause).
    pub map_revision: Revision,
    /// `config_hash` of the pinned configuration (card `pin.config_hash`).
    pub config_hash: Digest32,
    pub symbols: &'a [SymbolStep<'a>],
    /// Previous step's campaigns (T137: views only).
    pub campaigns: &'a [CampaignView],
    /// Stage fills since the last step (empty in map/scenario-only replay).
    pub fills: &'a [FillFact],
    /// BTC LSM states for the BTC context of alt cards (STATE-04, T69 · T74).
    pub btc: &'a [BtcZoneState],
    pub macro_windows: &'a [MacroWindow],
    /// Pinned recipe versions allowed per card kind (recipe layer's catalog).
    pub packages: &'a dyn super::CardPackageSelector,
}

/// Cost inputs of one symbol (SC-CORE `slip`, `fund_rate`); the capability mask decides which
/// of them the book may read.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CostInputs {
    pub spread_p95: Option<Px>,
    pub atr_1m: Option<f64>,
    pub atr_5m: Option<f64>,
    /// Funding estimate per funding interval, positive = longs pay.
    pub funding_per_interval: Option<Rate>,
}

#[derive(Debug, Clone)]
pub struct SymbolStep<'a> {
    pub symbol: Symbol,
    pub tick: Px,
    pub capabilities: SymbolCapabilities,
    pub costs: CostInputs,
    pub stfs: &'a [StfStep<'a>],
    /// Last confirmed observation per TF, including a missing/gapped close. Never a forming bar.
    pub trends: &'a [crate::bundle::facts::TrendObservation],
}

/// One sTF of one symbol.
#[derive(Debug, Clone, Copy)]
pub struct StfStep<'a> {
    /// View set in force (its `stf` is the step's sTF).
    pub views: &'a ViewSet,
    /// Trend context of this sTF (health, maturity, hazard, near_major, map_bias, flow).
    pub trend: Option<TrendContext>,
    /// LSM states of the tracks after this step's rows.
    pub lsm_states: &'a [LsmState],
    /// LevelEvents of this step (available at `decision_at`), in LSM emission order.
    pub events: &'a [LevelEvent],
    /// Last confirmed price the active levels are measured from.
    pub last_px: Px,
    /// Unconfirmed approach-origin candidates (SB / RF) per anchor view.
    pub origins: &'a [ProvisionalOrigin],
    /// Last confirmed sTF leg (BLUE_SKY).
    pub leg: Option<ConfirmedLeg>,
    /// `sweep_low / high_since_TOUCH` per touched track.
    pub sweeps: &'a [TrackSweep],
    /// The sTF bar of this step is GAPPED (T94: no new card).
    pub gapped: bool,
    /// The sTF bar of this step was applied late (tag LATE).
    pub late: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProvisionalOrigin {
    pub anchor: ViewId,
    pub origin: ApproachOrigin,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TrackSweep {
    pub track_id: LevelTrackId,
    pub low: Px,
    pub high: Px,
}

/// A stage of a card filled (campaign/shadow fact, input only).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct FillFact {
    pub card_id: CardId,
    pub stage: EntryStage,
    pub at: Ts,
}

/// A revision and the card snapshot it produced (append-only ledger rows).
#[derive(Debug, Clone)]
pub struct RevisionRecord {
    pub revision: ScenarioRevision,
    pub card: ScenarioCard,
}

/// Why a candidate card was not created (funnel why-not).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WhyNot {
    NotReady(NotReadyCause),
    /// ① the view is not an active (nearest anchor-eligible) level (N1).
    NotActive,
    PackageIneligible,
    /// Common gate passed, but the package's stricter room floor refused creation.
    PackageRoomFail,
    /// ② no T1 beyond the anchor.
    NoTarget,
    RoomFail,
    CostFail,
    /// ④ (N11), or a card input the canon requires is missing (slip, BLUE_SKY leg).
    IncompleteProfile,
    /// ⑥ an open card or live campaign holds the key; the candidate is its evidence (R 0, T72).
    Duplicate {
        into: Absorber,
        evidence: Option<ConfirmEvidence>,
    },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FunnelRecord {
    pub at: Ts,
    pub symbol: Symbol,
    pub stf: Tf,
    pub track_id: LevelTrackId,
    pub view_id: ViewId,
    pub kind: CardKind,
    pub cause: LevelEventKey,
    pub reason: WhyNot,
    /// Gate numbers where the gate ran (FX-0918-A card table columns).
    pub gate: Option<GateReading>,
}

/// Per-symbol evidence feed of a step (`book::evidence`); the book reads only the card side's
/// SUPPORTING / CONFLICTING items.
#[derive(Debug, Clone, Copy)]
pub struct SymbolEvidence<'a> {
    pub symbol: Symbol,
    pub micro: Option<MicroFeed<'a>>,
    /// RF3 · RF4 · RF6 records (`crate::evidence::evaluate_evidence`) for either card side.
    pub providers: &'a [EvidenceRecord],
    /// Map producer 7: the liquidation map the step reads (`crypto_map::liquidation`, PLAN I38-b);
    /// `None` = switched off or not enough history.
    pub liquidation: Option<LiqFeed<'a>>,
    /// US macro risk regime at the step (`crate::macro_ctx::regime`, PLAN I38-c); `None` = switched off or
    /// UNKNOWN (a series stale or too short).
    pub macro_regime: Option<MacroRegime>,
    /// The active CPI · core PCE · NFP · FOMC surprise at the step (`crate::macro_ctx::surprise`, PLAN I38-f);
    /// `None` = switched off or no release inside its post-release window.
    pub macro_surprise: Option<MacroSurprise>,
    /// The active `VALID` §19 TEXT classification for this symbol at the step (`crate::text_ctx`, PLAN I38-d);
    /// `None` = switched off, no classification affecting this symbol, or the envelope is FALLBACK (an alert
    /// only, D-41: never a card evidence item and no card hold).
    pub text_event: Option<TextFeed<'a>>,
    /// Deribit DVOL implied-vol regime at the step (`crate::options_ctx`, PLAN I38-e); `None` = switched off,
    /// not BTC/ETH, or UNKNOWN (too few or stale observations).
    pub vol_regime: Option<DvolRegime>,
    /// The step's GEX snapshot (`crate::options_ctx`, PLAN I38-e); `None` = switched off, not BTC/ETH, or no
    /// snapshot collected yet (forward-only, module doc of `crate::options_ctx`).
    pub gamma: Option<GammaSnapshot>,
    /// Coinbase-vs-Binance premium reading (`crate::cross_venue_ctx`, PLAN I38-e); `None` = switched off, no
    /// Coinbase spot listing (BNB), or UNKNOWN (no row yet or stale).
    pub cross_venue: Option<CrossVenueReading>,
    /// I47 record-only axes. Unknown/off readings carry no card item (I13/I14).
    pub data_axes: crate::data_axes::DataAxisReadings,
}

/// A `VALID` §19 classification feed of a step (module doc).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TextFeed<'a> {
    pub classification: &'a EventClassificationV1,
    /// The classification envelope's `available_at` (§19: the completion instant of the classification).
    pub available_at: Ts,
}

/// The liquidation map snapshot of a step and the policy its zone pressure is read with.
#[derive(Debug, Clone, Copy)]
pub struct LiqFeed<'a> {
    pub snapshot: &'a LiqMapSnapshot,
    pub policy: &'a LiqMapPolicy,
}

/// `crate::micro::split_micro_evidence` output with the time and grade of its inputs.
#[derive(Debug, Clone, Copy)]
pub struct MicroFeed<'a> {
    pub lists: &'a MicroEvidenceLists,
    pub available_at: Ts,
    pub provenance: Provenance,
}

/// Cost input of `slip` / `fund_rate` checked against its capability.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum CostInput {
    Spread,
    Atr1m,
    Atr5m,
    Funding,
}

/// A capability and its cost input disagree (READY without the input, or the input under a
/// not-READY capability). Tags follow the capability; pricing reads only admitted inputs.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CostInputMismatch {
    pub at: Ts,
    pub symbol: Symbol,
    pub input: CostInput,
    pub capability_ready: bool,
    pub input_present: bool,
}

/// Effects the book hands to the campaign layer.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardSignal {
    /// ARMED with a fill, not TRIGGERED, at TTL → EXIT `SCOUT_UNCONFIRMED` (T59).
    ScoutUnconfirmed { card_id: CardId, decided_at: Ts },
}

#[derive(Debug, Clone, Default)]
pub struct StepOutput {
    pub package_decisions: Vec<super::PackageDecisionRecord>,
    pub package_reviews: Vec<super::PackageReviewRecord>,
    pub revisions: Vec<RevisionRecord>,
    pub funnel: Vec<FunnelRecord>,
    /// Arbitration of the cards created or TRIGGERED in this step, admission-key order per symbol.
    pub verdicts: Vec<ArbitrationVerdict>,
    pub signals: Vec<CardSignal>,
    /// Capability / cost-input disagreements, per symbol in symbol order.
    pub diagnostics: Vec<CostInputMismatch>,
}
