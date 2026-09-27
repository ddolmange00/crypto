//! Microstructure evidence items for a card (SC-SB 보조 증거 "호가 흡수·재적재, CVD/OFI 반전, 테이커
//! 매수 우위"; SC-SX "테이커 매도 우위 … 리테스트에서 흡수 부재"; SC-RB "테이커 매수 … 리테스트
//! 흡수"; SC-RF "상단 흡수, 테이커 매수 소진"; §14-0 발화·미세구조 → I28). Records only: never a size,
//! score or probability (I14); a feature that is not READY is UNKNOWN, never neutral (I13).
//!
//! Each feature names a market side; the verdict is SUPPORTING when it is the card side and
//! CONFLICTING otherwise (the `crate::evidence` convention):
//! - CVD / OFI reversal: prior sum and recent sum of opposite strict signs → the recent sign
//!   (buying → LONG);
//! - taker dominance: taker buy share `> micro.taker_dominance` → LONG, sell share → SHORT;
//! - absorption: touched ∧ held ∧ `traded_into ≥ micro.absorption_ratio · depth_start` → bid side
//!   LONG, ask side SHORT;
//! - reload: touched ∧ held ∧ `traded_into ≥ micro.reload_consumed_ratio · depth_start` ∧
//!   `depth_end ≥ micro.reload_refill_ratio · depth_start` → same sides;
//! - 1m sweep: SWEEP_RECLAIM → LONG, SWEEP_RETURN → SHORT.
use serde::{Deserialize, Serialize};

use crypto_domain::capability::CapabilityState;
use crypto_domain::num::{E8, Qty, Rate};
use crypto_domain::scenario::ZoneBand;
use crypto_domain::symbol::Side;
use crypto_domain::trigger::TriggerEventKind;

use super::features::{
    BookSide, FlowSplit, MicroInputs, TakerTotals, ZoneDefense, compute_cvd, compute_ofi,
    compute_taker_totals, compute_zone_defense,
};
use super::sweep::{SweepEvent, evaluate_sweep};
use super::{FeatureState, MicroError, MicroPolicy, NotReady};
use crate::evidence::EvidenceVerdict;
use crate::trigger::{CardContext, EntryRules, TriggerBar};

/// The six features (PLAN I28 C60-01).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum MicroFeature {
    Cvd,
    Ofi,
    TakerShare,
    Absorption,
    Reload,
    #[serde(rename = "SWEEP_1M")]
    Sweep1m,
}

/// Why a READY feature names no side (why-not record).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum MicroSilence {
    NoReversal,
    NoDominance,
    NoVolume,
    NotTouched,
    NotHeld,
    BelowThreshold,
    NotRefilled,
    NoSweep,
}

/// One feature's evidence item for one card side.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct MicroEvidence {
    pub feature: MicroFeature,
    pub card_side: Side,
    pub verdict: EvidenceVerdict,
    pub not_ready: Option<NotReady>,
    pub silence: Option<MicroSilence>,
    /// Last coherent book revision the item read (OFI, absorption, reload; T03).
    pub book_revision: Option<u64>,
}

/// `supporting_evidence[]` / `conflicting_evidence[]` of the card plus the items that name no side
/// (SILENT) or could not be read (UNKNOWN, kept so a gap stays visible).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct MicroEvidenceLists {
    pub supporting: Vec<MicroEvidence>,
    pub conflicting: Vec<MicroEvidence>,
    pub silent: Vec<MicroEvidence>,
    pub unknown: Vec<MicroEvidence>,
}

/// 1m bars and their capability for the sweep feature.
#[derive(Debug, Clone, Copy)]
pub struct OneMinuteBars<'a> {
    pub state: CapabilityState,
    /// Visible confirmed 1m bars, oldest first.
    pub bars: &'a [TriggerBar],
}

type Finding = Result<Side, MicroSilence>;

fn is_at_least(amount: i128, ratio: Rate, base: Qty) -> bool {
    amount * i128::from(E8) >= i128::from(ratio.0) * i128::from(base.0)
}

fn assess_reversal(split: &FlowSplit) -> Finding {
    match (split.prior_e8.signum(), split.recent_e8.signum()) {
        (-1, 1) => Ok(Side::Long),
        (1, -1) => Ok(Side::Short),
        _ => Err(MicroSilence::NoReversal),
    }
}

fn assess_taker(totals: &TakerTotals, policy: &MicroPolicy) -> Finding {
    let (buy, sell) = (totals.taker_buy.0, totals.taker_sell.0);
    let total = buy + sell;
    if total == 0 {
        return Err(MicroSilence::NoVolume);
    }
    let dominates =
        |part: i128| part * i128::from(E8) > i128::from(policy.taker_dominance.0) * total;
    if dominates(buy) {
        Ok(Side::Long)
    } else if dominates(sell) {
        Ok(Side::Short)
    } else {
        Err(MicroSilence::NoDominance)
    }
}

fn defended_side(defense: &ZoneDefense) -> Finding {
    if !defense.touched {
        return Err(MicroSilence::NotTouched);
    }
    if !defense.held {
        return Err(MicroSilence::NotHeld);
    }
    Ok(match defense.side {
        BookSide::Bid => Side::Long,
        BookSide::Ask => Side::Short,
    })
}

fn assess_absorption(defense: &ZoneDefense, policy: &MicroPolicy) -> Finding {
    let side = defended_side(defense)?;
    if is_at_least(
        defense.traded_into.0,
        policy.absorption_ratio,
        defense.depth_start,
    ) {
        Ok(side)
    } else {
        Err(MicroSilence::BelowThreshold)
    }
}

fn assess_reload(defense: &ZoneDefense, policy: &MicroPolicy) -> Finding {
    let side = defended_side(defense)?;
    if !is_at_least(
        defense.traded_into.0,
        policy.reload_consumed_ratio,
        defense.depth_start,
    ) {
        return Err(MicroSilence::BelowThreshold);
    }
    let depth_end = i128::from(defense.depth_end.0);
    if is_at_least(depth_end, policy.reload_refill_ratio, defense.depth_start) {
        Ok(side)
    } else {
        Err(MicroSilence::NotRefilled)
    }
}

fn assess_sweep(sweep: &Option<SweepEvent>) -> Finding {
    match sweep.map(|event| event.kind) {
        Some(TriggerEventKind::SweepReclaim) => Ok(Side::Long),
        Some(TriggerEventKind::SweepReturn) => Ok(Side::Short),
        _ => Err(MicroSilence::NoSweep),
    }
}

fn build_item<T>(
    feature: MicroFeature,
    card_side: Side,
    state: &FeatureState<T>,
    assess: impl Fn(&T) -> Finding,
    revision: impl Fn(&T) -> Option<u64>,
) -> MicroEvidence {
    let mut item = MicroEvidence {
        feature,
        card_side,
        verdict: EvidenceVerdict::Unknown,
        not_ready: None,
        silence: None,
        book_revision: None,
    };
    match state {
        FeatureState::NotReady(cause) => item.not_ready = Some(*cause),
        FeatureState::Ready(value) => {
            item.book_revision = revision(value);
            match assess(value) {
                Ok(side) if side == card_side => item.verdict = EvidenceVerdict::Supporting,
                Ok(_) => item.verdict = EvidenceVerdict::Conflicting,
                Err(silence) => {
                    item.verdict = EvidenceVerdict::Silent;
                    item.silence = Some(silence);
                }
            }
        }
    }
    item
}

/// The zone-free items (CVD, OFI, taker share, in [`MicroFeature`] order) for `side`: the per-symbol
/// micro feed of a book step (`book::SymbolEvidence::micro`, PLAN I38-a). Absorption, reload and the
/// 1m sweep read a card's frozen zone and trigger context, so they have no per-symbol form.
pub fn evaluate_flow_evidence(
    inputs: &MicroInputs<'_>,
    policy: &MicroPolicy,
    side: Side,
) -> Result<Vec<MicroEvidence>, MicroError> {
    let cvd = compute_cvd(inputs, policy)?;
    let ofi = compute_ofi(inputs, policy)?;
    let taker = compute_taker_totals(inputs, policy)?;
    Ok(vec![
        build_item(MicroFeature::Cvd, side, &cvd, assess_reversal, |_| None),
        build_item(
            MicroFeature::Ofi,
            side,
            &ofi,
            |value| assess_reversal(&value.split),
            |value| Some(value.last_update_id),
        ),
        build_item(
            MicroFeature::TakerShare,
            side,
            &taker,
            |value| assess_taker(value, policy),
            |_| None,
        ),
    ])
}

/// One item per feature, in [`MicroFeature`] order, for `ctx`'s side and frozen zone.
pub fn evaluate_micro_evidence(
    ctx: &CardContext,
    inputs: &MicroInputs<'_>,
    m1: OneMinuteBars<'_>,
    policy: &MicroPolicy,
    entry_policy: &EntryRules<'_>,
) -> Result<Vec<MicroEvidence>, MicroError> {
    let side = ctx.side();
    let zone = ZoneBand {
        lo: ctx.geometry.lo,
        hi: ctx.geometry.hi,
    };
    let mut items = evaluate_flow_evidence(inputs, policy, side)?;
    let defense = compute_zone_defense(inputs, zone, ctx.approach_side(), policy)?;
    let sweep = evaluate_sweep(ctx, m1.state, m1.bars, inputs.decision_at, entry_policy)?;
    let defense_revision = |value: &ZoneDefense| Some(value.last_update_id);
    items.extend([
        build_item(
            MicroFeature::Absorption,
            side,
            &defense,
            |value| assess_absorption(value, policy),
            defense_revision,
        ),
        build_item(
            MicroFeature::Reload,
            side,
            &defense,
            |value| assess_reload(value, policy),
            defense_revision,
        ),
        build_item(MicroFeature::Sweep1m, side, &sweep, assess_sweep, |_| None),
    ]);
    Ok(items)
}

/// Files items into the card's evidence lists by verdict (order kept).
pub fn split_micro_evidence(items: &[MicroEvidence]) -> MicroEvidenceLists {
    let mut lists = MicroEvidenceLists::default();
    for item in items {
        let list = match item.verdict {
            EvidenceVerdict::Supporting => &mut lists.supporting,
            EvidenceVerdict::Conflicting => &mut lists.conflicting,
            EvidenceVerdict::Silent => &mut lists.silent,
            EvidenceVerdict::Unknown => &mut lists.unknown,
        };
        list.push(*item);
    }
    lists
}
