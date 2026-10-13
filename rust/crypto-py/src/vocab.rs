//! Text ↔ closed-vocabulary enum conversions for the PyO3 boundary.
//!
//! No `serde`/`serde_json` dependency exists on this crate (task brief: no new Cargo
//! dependencies), so the boundary cannot go through the kernel's own `Deserialize` impls, which
//! need a `serde::Deserializer`. Every spelling below is chosen to match the domain's own
//! canonical wire form (`#[serde(rename...)]` in `crypto-domain`/`crypto-map`) purely so a
//! Python caller sees the same vocabulary STRATEGY.md and the lake schemas use; this module does
//! not call into serde and is not a substitute for the canonical (de)serializer.
use crypto_domain::bar::SeriesOrigin;
use crypto_domain::envelope::Provenance;
use crypto_domain::ids::parse_u64_id;
use crypto_domain::level::{HeldShape, LevelEventKind, LsmPhase, LsmRow};
use crypto_domain::scenario::{CardKind, CardVariant, EntryStage, ScenarioLifecycle};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_domain::trend::Rank;
use crypto_domain::trigger::{Ambiguity, PriceBasis, TriggerEventKind};
use crypto_map::member::{AnchorKind, MemberSource};
use pyo3::PyResult;

use crate::pyerr::to_value_error;

fn unknown(field: &'static str, text: &str) -> pyo3::PyErr {
    to_value_error(format!("unknown {field} `{text}`"))
}

pub fn parse_symbol(text: &str) -> PyResult<Symbol> {
    Symbol::parse(text).map_err(to_value_error)
}

pub fn parse_venue(text: &str) -> PyResult<Venue> {
    match text {
        "binance_um" => Ok(Venue::BinanceUm),
        "kraken" => Ok(Venue::Kraken),
        other => Err(unknown("venue (binance_um|kraken)", other)),
    }
}

pub fn parse_origin(text: &str) -> PyResult<SeriesOrigin> {
    match text {
        "NATIVE" => Ok(SeriesOrigin::Native),
        "DERIVED" => Ok(SeriesOrigin::Derived),
        other => Err(unknown("bar origin (NATIVE|DERIVED)", other)),
    }
}

pub fn parse_tf(text: &str) -> PyResult<Tf> {
    match text {
        "M1" => Ok(Tf::M1),
        "M5" => Ok(Tf::M5),
        "M15" => Ok(Tf::M15),
        "H1" => Ok(Tf::H1),
        "H4" => Ok(Tf::H4),
        "D1" => Ok(Tf::D1),
        "W1" => Ok(Tf::W1),
        "MO1" => Ok(Tf::MO1),
        other => Err(unknown("timeframe", other)),
    }
}

pub fn format_tf(tf: Tf) -> &'static str {
    match tf {
        Tf::M1 => "M1",
        Tf::M5 => "M5",
        Tf::M15 => "M15",
        Tf::H1 => "H1",
        Tf::H4 => "H4",
        Tf::D1 => "D1",
        Tf::W1 => "W1",
        Tf::MO1 => "MO1",
    }
}

pub fn parse_provenance(text: &str) -> PyResult<Provenance> {
    match text {
        "A_DIRECT" => Ok(Provenance::ADirect),
        "B_RECONSTRUCTED" => Ok(Provenance::BReconstructed),
        "C_MODELLED" => Ok(Provenance::CModelled),
        "D_ESTIMATED" => Ok(Provenance::DEstimated),
        other => Err(unknown(
            "provenance (A_DIRECT|B_RECONSTRUCTED|C_MODELLED|D_ESTIMATED)",
            other,
        )),
    }
}

pub fn parse_entry_stage(text: &str) -> PyResult<EntryStage> {
    match text {
        "SCOUT" => Ok(EntryStage::Scout),
        "CONFIRMATION" => Ok(EntryStage::Confirmation),
        "CONVICTION" => Ok(EntryStage::Conviction),
        other => Err(unknown(
            "entry stage (SCOUT|CONFIRMATION|CONVICTION)",
            other,
        )),
    }
}

pub fn parse_lifecycle(text: &str) -> PyResult<ScenarioLifecycle> {
    match text {
        "CREATED" => Ok(ScenarioLifecycle::Created),
        "ARMED" => Ok(ScenarioLifecycle::Armed),
        "TRIGGERED" => Ok(ScenarioLifecycle::Triggered),
        "CLOSED" => Ok(ScenarioLifecycle::Closed),
        "INVALIDATED" => Ok(ScenarioLifecycle::Invalidated),
        "EXPIRED" => Ok(ScenarioLifecycle::Expired),
        other => Err(unknown("scenario lifecycle", other)),
    }
}

pub fn parse_rank(text: &str) -> PyResult<Rank> {
    match text {
        "PRIMARY" => Ok(Rank::Primary),
        "SECONDARY" => Ok(Rank::Secondary),
        other => Err(unknown("rank (PRIMARY|SECONDARY)", other)),
    }
}

pub fn parse_card_kind(text: &str) -> PyResult<CardKind> {
    match text {
        "SC-SB" => Ok(CardKind::SB),
        "SC-SX" => Ok(CardKind::SX),
        "SC-RB" => Ok(CardKind::RB),
        "SC-RF" => Ok(CardKind::RF),
        other => Err(unknown("card kind (SC-SB|SC-SX|SC-RB|SC-RF)", other)),
    }
}

pub fn parse_card_variant(text: &str) -> PyResult<CardVariant> {
    match text {
        "SB-R" => Ok(CardVariant::SbR),
        "SB-S" => Ok(CardVariant::SbS),
        "SB-F" => Ok(CardVariant::SbF),
        "SX-A" => Ok(CardVariant::SxA),
        "SX-C" => Ok(CardVariant::SxC),
        "RB-R" => Ok(CardVariant::RbR),
        "RB-C" => Ok(CardVariant::RbC),
        "RF-R" => Ok(CardVariant::RfR),
        "RF-U" => Ok(CardVariant::RfU),
        "RF-F" => Ok(CardVariant::RfF),
        other => Err(unknown("card variant", other)),
    }
}

pub fn parse_lsm_phase(text: &str) -> PyResult<LsmPhase> {
    match text {
        "IDLE" => Ok(LsmPhase::Idle),
        "APPROACHING" => Ok(LsmPhase::Approaching),
        "TESTING" => Ok(LsmPhase::Testing),
        "HELD" => Ok(LsmPhase::Held),
        "BROKEN_PROV" => Ok(LsmPhase::BrokenProv),
        "EXPIRED" => Ok(LsmPhase::Expired),
        other => Err(unknown("LSM phase", other)),
    }
}

pub fn parse_level_event_kind(text: &str) -> PyResult<LevelEventKind> {
    match text {
        "LEVEL_APPROACH" => Ok(LevelEventKind::LevelApproach),
        "TOUCH" => Ok(LevelEventKind::Touch),
        "CLOSE_BREAK" => Ok(LevelEventKind::CloseBreak),
        "LEVEL_HELD" => Ok(LevelEventKind::LevelHeld),
        "TEST_TIMEOUT" => Ok(LevelEventKind::TestTimeout),
        "ACCEPT" => Ok(LevelEventKind::Accept),
        "ROLE_FLIP" => Ok(LevelEventKind::RoleFlip),
        "RETEST_PENDING" => Ok(LevelEventKind::RetestPending),
        "BREAK_VOID" => Ok(LevelEventKind::BreakVoid),
        "BREAK_FAIL" => Ok(LevelEventKind::BreakFail),
        "LEVEL_LEAVE" => Ok(LevelEventKind::LevelLeave),
        "LEVEL_EXPIRE" => Ok(LevelEventKind::LevelExpire),
        "CAPABILITY_GAP" => Ok(LevelEventKind::CapabilityGap),
        "ROLE_UNCERTAIN" => Ok(LevelEventKind::RoleUncertain),
        other => Err(unknown("level event kind", other)),
    }
}

pub fn parse_held_shape(text: &str) -> PyResult<HeldShape> {
    match text {
        "REJECT" => Ok(HeldShape::Reject),
        "SWEEP" => Ok(HeldShape::Sweep),
        "DEPART" => Ok(HeldShape::Depart),
        other => Err(unknown("held shape (REJECT|SWEEP|DEPART)", other)),
    }
}

pub fn parse_lsm_row(text: &str) -> PyResult<LsmRow> {
    match text {
        "L01" => Ok(LsmRow::L01),
        "L02" => Ok(LsmRow::L02),
        "L03" => Ok(LsmRow::L03),
        "L04" => Ok(LsmRow::L04),
        "L05" => Ok(LsmRow::L05),
        "L06" => Ok(LsmRow::L06),
        "L07" => Ok(LsmRow::L07),
        "L08" => Ok(LsmRow::L08),
        "L09" => Ok(LsmRow::L09),
        "L10" => Ok(LsmRow::L10),
        "L11" => Ok(LsmRow::L11),
        "L12" => Ok(LsmRow::L12),
        "L13" => Ok(LsmRow::L13),
        "L14" => Ok(LsmRow::L14),
        "L15" => Ok(LsmRow::L15),
        "L16" => Ok(LsmRow::L16),
        "L17" => Ok(LsmRow::L17),
        "L18" => Ok(LsmRow::L18),
        "L19" => Ok(LsmRow::L19),
        "L20" => Ok(LsmRow::L20),
        "L21" => Ok(LsmRow::L21),
        other => Err(unknown("LSM row (L01..L21)", other)),
    }
}

pub fn format_anchor_kind(kind: AnchorKind) -> &'static str {
    match kind {
        AnchorKind::High => "HIGH",
        AnchorKind::Low => "LOW",
        AnchorKind::Center => "CENTER",
    }
}

pub fn format_member_source(source: MemberSource) -> &'static str {
    match source {
        MemberSource::SwingPivot => "SwingPivot",
        MemberSource::PeriodHigh => "PeriodHigh",
        MemberSource::PeriodLow => "PeriodLow",
        MemberSource::PeriodClose => "PeriodClose",
        MemberSource::VolumeHvn => "VolumeHvn",
        MemberSource::VolumePoc => "VolumePoc",
        MemberSource::NakedPoc => "NakedPoc",
        MemberSource::IndicatorLine => "IndicatorLine",
    }
}

/// The canon's `u64` id wire form (16 lowercase hex digits, `crypto-domain/src/ids.rs`
/// `encode_u64_id`/`parse_u64_id`, lead decision 2026-09-27) → `u64`. Ints, short strings and
/// uppercase are refused — there is no int fallback.
pub fn parse_id_hex(text: &str) -> PyResult<u64> {
    parse_u64_id(text).map_err(to_value_error)
}

pub fn format_entry_stage(stage: EntryStage) -> &'static str {
    match stage {
        EntryStage::Scout => "SCOUT",
        EntryStage::Confirmation => "CONFIRMATION",
        EntryStage::Conviction => "CONVICTION",
    }
}

pub fn format_trigger_event_kind(kind: TriggerEventKind) -> &'static str {
    match kind {
        TriggerEventKind::LevelApproach => "LEVEL_APPROACH",
        TriggerEventKind::LevelLeave => "LEVEL_LEAVE",
        TriggerEventKind::Touch => "TOUCH",
        TriggerEventKind::CloseBreak => "CLOSE_BREAK",
        TriggerEventKind::GapThrough => "GAP_THROUGH",
        TriggerEventKind::Accept => "ACCEPT",
        TriggerEventKind::RetestHold => "RETEST_HOLD",
        TriggerEventKind::RetestReject => "RETEST_REJECT",
        TriggerEventKind::Reject => "REJECT",
        TriggerEventKind::SweepReclaim => "SWEEP_RECLAIM",
        TriggerEventKind::SweepReturn => "SWEEP_RETURN",
        TriggerEventKind::Depart => "DEPART",
        TriggerEventKind::Reclaim => "RECLAIM",
        TriggerEventKind::BreakFail => "BREAK_FAIL",
        TriggerEventKind::BreakVoid => "BREAK_VOID",
        TriggerEventKind::TestTimeout => "TEST_TIMEOUT",
        TriggerEventKind::PullbackResume => "PULLBACK_RESUME",
        TriggerEventKind::NewSwingConfirmed => "NEW_SWING_CONFIRMED",
        TriggerEventKind::Invalidate => "INVALIDATE",
        TriggerEventKind::Stale => "STALE",
        TriggerEventKind::Expire => "EXPIRE",
    }
}

pub fn format_price_basis(basis: PriceBasis) -> &'static str {
    match basis {
        PriceBasis::Bar => "BAR",
        PriceBasis::Mid => "MID",
        PriceBasis::Book => "BOOK",
        PriceBasis::Mark => "MARK",
    }
}

pub fn format_ambiguity(ambiguity: Ambiguity) -> &'static str {
    match ambiguity {
        Ambiguity::OrderAmbiguous => "ORDER_AMBIGUOUS",
    }
}
