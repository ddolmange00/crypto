//! Line contracts of `replay --stage scenario` (JSONL, one object per line, `\n`): every card
//! revision (`.revision.v1`), every funnel why-not record (`.funnel.v1`), every close or step that
//! could not run (`.error.v1`), one outcome per card (`outcome::OutcomeLine`), and the summary
//! (`.summary.v1`, last line). No wall time is written, so one manifest gives identical bytes.
use crypto_domain::ids::ViewId;
use crypto_domain::level::LevelEventKey;
use crypto_domain::num::Px;
use crypto_domain::scenario::{
    CardKind, CardTag, CardVariant, EntryStage, EvidenceItem, RevisionCause, ScenarioLifecycle,
    ScenarioRevisionKind, SecondTarget,
};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, MapBiasSource, Rank};
use crypto_scenario::book::{FunnelRecord, RevisionRecord, WhyNot};
use crypto_scenario::risk_geometry::{GateReading, PriceE16, RoomVerdict};
use crypto_scenario::tags::NotReadyCause;
use serde::Serialize;

use super::outcome::{Outcome, OutcomeLine};

pub const REVISION_SCHEMA: &str = "crypto.v3.scenario_replay.revision.v1";
pub const FUNNEL_SCHEMA: &str = "crypto.v3.scenario_replay.funnel.v1";
pub const ERROR_SCHEMA: &str = "crypto.v3.scenario_replay.error.v1";
pub const SUMMARY_SCHEMA: &str = "crypto.v3.scenario_replay.summary.v1";

pub(crate) fn hex(id: u64) -> String {
    format!("{id:016x}")
}

/// A view id as `<level_id hex>#<sub_index>`.
pub(crate) fn view_ref(view_id: ViewId) -> String {
    format!("{}#{}", hex(view_id.level_id.0), view_id.sub_index)
}

/// One revision and the fields of its snapshot the report reads.
#[derive(Debug, Clone, Serialize)]
pub struct RevisionLine {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub package: Option<Box<crypto_domain::strategy_activation::PackagePin>>,
    pub schema: &'static str,
    pub symbol: Symbol,
    pub stf: Tf,
    pub card_id: String,
    pub from: u64,
    pub to: u64,
    pub revision_kind: ScenarioRevisionKind,
    pub cause: RevisionCause,
    pub lifecycle: ScenarioLifecycle,
    pub kind: CardKind,
    pub variant: CardVariant,
    pub side: Side,
    pub alignment: Alignment,
    pub rank: Rank,
    pub map_bias_source: MapBiasSource,
    pub view: String,
    pub track_id: String,
    pub episode_id: u64,
    pub touch_id: Option<String>,
    pub anchor_lo_e8: i64,
    pub anchor_hi_e8: i64,
    pub thesis_e8: i64,
    pub emergency_e8: i64,
    pub t1_near_e8: i64,
    pub t2: SecondTarget,
    pub net_room_r_e8: i64,
    pub stages: Vec<EntryStage>,
    pub tags: Vec<CardTag>,
    pub ttl_bars: u32,
    pub created_at_us: i64,
    pub revised_at_us: i64,
    /// SC-CORE `supporting_evidence[]` / `conflicting_evidence[]` of the snapshot (records only,
    /// I14; PLAN I38-a context layer). Omitted when empty, so a run without evidence feeds writes
    /// the lines it wrote before.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub supporting_evidence: Vec<EvidenceItem>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub conflicting_evidence: Vec<EvidenceItem>,
}

pub fn build_revision_line(record: &RevisionRecord) -> RevisionLine {
    let (revision, card) = (&record.revision, &record.card);
    RevisionLine {
        package: card.pin.package.clone(),
        schema: REVISION_SCHEMA,
        symbol: card.symbol,
        stf: card.scenario_tf,
        card_id: hex(card.card_id.0),
        from: revision.from.0,
        to: revision.to.0,
        revision_kind: revision.kind,
        cause: revision.cause,
        lifecycle: card.lifecycle,
        kind: card.kind,
        variant: card.variant,
        side: card.side,
        alignment: card.alignment,
        rank: card.rank,
        map_bias_source: card.map_bias_source,
        view: view_ref(card.view_id),
        track_id: hex(card.track_id.0),
        episode_id: card.episode_id.0,
        touch_id: card.touch_id.map(|touch| hex(touch.0)),
        anchor_lo_e8: card.anchor_zone.lo.0,
        anchor_hi_e8: card.anchor_zone.hi.0,
        thesis_e8: card.thesis_px.0,
        emergency_e8: card.emergency_px.0,
        t1_near_e8: card.targets.t1_near.0,
        t2: card.targets.t2,
        net_room_r_e8: card.net_room_r.0,
        stages: card.stages.clone(),
        tags: card.tags.iter().copied().collect(),
        ttl_bars: card.ttl_bars,
        created_at_us: card.created_at.0,
        revised_at_us: card.revised_at.0,
        supporting_evidence: card.supporting_evidence.clone(),
        conflicting_evidence: card.conflicting_evidence.clone(),
    }
}

/// Gate numbers of a funnel record (FX-0918-A card table columns), e8 (`u`, `target`, `cost`
/// floored from e16).
#[derive(Debug, Clone, Serialize)]
pub struct GateLine {
    pub entry_e8: i64,
    pub emergency_e8: i64,
    pub t1_near_e8: i64,
    pub u_e8: Option<i64>,
    pub target_e8: Option<i64>,
    pub cost_e8: Option<i64>,
    pub net_room_r_e8: Option<i64>,
    pub verdict: &'static str,
}

fn floor_e8(value: PriceE16) -> Option<i64> {
    value.to_px_floor().ok().map(|px: Px| px.0)
}

fn build_gate_line(gate: &GateReading) -> GateLine {
    GateLine {
        entry_e8: gate.entry.0,
        emergency_e8: gate.emergency.0,
        t1_near_e8: gate.t1_near.0,
        u_e8: floor_e8(gate.u),
        target_e8: floor_e8(gate.target),
        cost_e8: floor_e8(gate.cost),
        net_room_r_e8: gate.net_room_r.map(|rate| rate.0),
        verdict: match gate.verdict {
            RoomVerdict::Pass => "PASS",
            RoomVerdict::RoomFail => "ROOM_FAIL",
            RoomVerdict::CostFail => "COST_FAIL",
        },
    }
}

/// One funnel why-not record.
#[derive(Debug, Clone, Serialize)]
pub struct FunnelLine {
    pub schema: &'static str,
    pub at_us: i64,
    pub symbol: Symbol,
    pub stf: Tf,
    pub track_id: String,
    pub view: String,
    pub kind: CardKind,
    pub cause: LevelEventKey,
    pub reason: String,
    pub gate: Option<GateLine>,
}

fn format_reason(reason: &WhyNot) -> String {
    match reason {
        WhyNot::NotReady(cause) => match cause {
            NotReadyCause::Bars(tf) => format!("NOT_READY:BARS_{tf:?}"),
            NotReadyCause::TextFallback => "NOT_READY:TEXT_FALLBACK".to_string(),
            NotReadyCause::TrackState => "NOT_READY:TRACK_STATE".to_string(),
            NotReadyCause::TrendContext => "NOT_READY:TREND_CONTEXT".to_string(),
        },
        WhyNot::NotActive => "NOT_ACTIVE".to_string(),
        WhyNot::PackageIneligible => "PACKAGE_INELIGIBLE".to_string(),
        WhyNot::PackageRoomFail => "PACKAGE_ROOM_FAIL".to_string(),
        WhyNot::NoTarget => "NO_TARGET".to_string(),
        WhyNot::RoomFail => "ROOM_FAIL".to_string(),
        WhyNot::CostFail => "COST_FAIL".to_string(),
        WhyNot::IncompleteProfile => "INCOMPLETE_PROFILE".to_string(),
        WhyNot::Duplicate { .. } => "DUPLICATE".to_string(),
    }
}

pub fn build_funnel_line(record: &FunnelRecord) -> FunnelLine {
    FunnelLine {
        schema: FUNNEL_SCHEMA,
        at_us: record.at.0,
        symbol: record.symbol,
        stf: record.stf,
        track_id: hex(record.track_id.0),
        view: view_ref(record.view_id),
        kind: record.kind,
        cause: record.cause,
        reason: format_reason(&record.reason),
        gate: record.gate.as_ref().map(build_gate_line),
    }
}

/// A close or step that could not run (never a silent skip).
#[derive(Debug, Clone, Serialize)]
pub struct ErrorLine {
    pub schema: &'static str,
    pub symbol: Symbol,
    /// `null` for a book step (both sTFs).
    pub stf: Option<Tf>,
    pub t_us: i64,
    /// `MAP`, `LSM`, `TREND` or `BOOK`.
    pub source: &'static str,
    pub error: String,
}

/// Counts of one symbol window.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct WindowCounts {
    pub symbol: String,
    pub from_us: i64,
    pub to_us: i64,
    pub history_start_us: i64,
    /// Book steps (one per grid close).
    pub steps: u64,
    /// sTF closes whose map or LSM close failed, by source.
    pub map_errors: u64,
    pub lsm_errors: u64,
    pub trend_errors: u64,
    pub book_errors: u64,
    pub events: u64,
    pub revisions: u64,
    pub funnel: u64,
    pub verdicts: u64,
    pub cards: u64,
    pub triggered: u64,
    pub t1: u64,
    pub e: u64,
    pub timeout: u64,
    pub open: u64,
}

impl WindowCounts {
    pub fn record_outcomes(&mut self, lines: &[OutcomeLine]) {
        for line in lines {
            self.cards += 1;
            if line.triggered_at_us.is_some() {
                self.triggered += 1;
            }
            match line.outcome {
                Outcome::T1 => self.t1 += 1,
                Outcome::E => self.e += 1,
                Outcome::Timeout => self.timeout += 1,
                Outcome::Open => self.open += 1,
                Outcome::NotTriggered => {}
            }
        }
    }
}

/// The last line.
#[derive(Debug, Clone, Serialize)]
pub struct SummaryLine {
    pub schema: &'static str,
    pub run_id: String,
    pub manifest_hash: String,
    pub config_hash: String,
    pub venue: &'static str,
    pub stfs: Vec<Tf>,
    pub trend_bars: u32,
    pub windows: Vec<WindowCounts>,
}
