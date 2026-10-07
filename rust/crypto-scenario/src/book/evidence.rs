//! Card evidence lists (STRATEGY §5 SC-CORE 카드 필드 `supporting_evidence[]` ·
//! `conflicting_evidence[]`; §15 D-19 RF3 · RF4 · RF6 evidence providers; PLAN I28 C60-01
//! microstructure features). Recorded only: never a size, score or probability (I14), and
//! `evidence_score` stays 0.
//! I47 FEAR_GREED, STABLECOIN_LIQUIDITY, COT_POSITIONING and OI_AGGREGATE_FUNDING
//! use the same lists and explicit I48 phase-selected typed facts. The last shares RF4's
//! funding family (count once); lists still supply no size, score or probability.
//!
//! Decisions (canon silent):
//! - Items come from the step's per-symbol feed: the microstructure split
//!   (`crate::micro::split_micro_evidence`) with the feed's `available_at` / provenance, and the
//!   provider records (`crate::evidence::evaluate_evidence`) with the latest `available_at` and the
//!   worst provenance of the inputs they read. Only items of the card's side enter; SILENT and
//!   UNKNOWN items stay out of both lists (UNKNOWN is never laundered into a stance, I13).
//! - A feed item later than `decision_at` is an input error (I1). Duplicate sources keep the
//!   first item in feed order (micro before providers).
//! - The lists are refreshed at creation and at every revision of the card while the step has a
//!   feed for the card's symbol; an evidence change alone does not write a revision (a 1m feed
//!   would otherwise append a revision per minute per card — the storage cap, ARCHITECTURE §3).
//! - **`LIQ_PRESSURE`** (map producer 7, STRATEGY OBS-03 #7 — a strength modifier of the card's
//!   anchor zone, never a level; PLAN I38-b): the zone band is read against the step's liquidation
//!   map (`crypto_map::liquidation::evaluate_zone_pressure`). A cluster at the zone means price
//!   arriving there triggers forced orders in the arrival direction (long liquidations = forced
//!   sells at a support below, short liquidations = forced buys at a resistance above): continuation
//!   fuel. So a cluster SUPPORTS the break cards (SC-SX support break, SC-RB resistance break) and
//!   CONFLICTS with the hold cards (SC-SB support bounce, SC-RF resistance fail). Hypothesis
//!   `# unverified initial` (the "sweep, then reverse" reading is the alternative); I33 keeps or
//!   drops the item by ablation arm ㉓. No cluster, not enough history or too little OI coverage →
//!   no item (never a neutral stance, I13). Provenance `D_ESTIMATED`; `available_at` = the latest
//!   admission among the map's inputs.
//! - **`MACRO_REGIME`** (US macro context, STRATEGY §21-2; PLAN I38-c C90-19): the step's regime
//!   (`crate::macro_ctx::regime`) read through BTC's broad-market beta (§21-2 P1: BTC ≈ broad market
//!   beta; alts through BTC, §18-1): RISK_ON supports LONG cards and conflicts with SHORT cards,
//!   RISK_OFF the reverse; NEUTRAL (a measured result) and UNKNOWN give no item. §21-2 calls the axis
//!   context, not a direction signal: the item is a record for I33's comparison (arm ㉕), never a size,
//!   score, probability, gate or rank (I14). Provenance `C_MODELLED` (a rule over official series);
//!   `available_at` = the latest first-release admission read.
//! - **`MACRO_SURPRISE`** (CPI · core PCE · NFP · FOMC vs Kalshi `MARKET_IMPLIED`, STRATEGY §18-0 2; PLAN I38-f):
//!   `crate::macro_ctx::surprise` resolves the active release (if any) within its post-release window into a
//!   `SUPPORTS_LONG` / `SUPPORTS_SHORT` / `NEUTRAL` / `MIXED` direction at ETL time (§18-0 2 sign convention); only
//!   the first two ever produce an item (`NEUTRAL` is a measured tie, `MIXED` is NFP's permanent no-stance,
//!   §18-2). Record only (I14), like `MACRO_REGIME`. Provenance `C_MODELLED`; `available_at` = the release instant.
//! - **`EVENT_IMPACT`** (§19 TEXT classification, STRATEGY §19 · §18-1 "뉴스(비정형)"; PLAN I38-d C90-20):
//!   `crate::text_ctx::evaluate_event_impact_stance` reads a `VALID` classification's `direction` /
//!   `magnitude` through the card's side (`magnitude == 0` or `direction` MIXED/UNCLEAR → no item, I13). Record
//!   only (I14): never a size, gate or automatic exit — `risk == CRITICAL` is a risk-reduce candidate elsewhere
//!   (§19 권한), not a card stance. Provenance `C_MODELLED` (the classification is a model output, not a direct
//!   observation); `available_at` = the classification envelope's completion instant.
//! - **`VOL_REGIME`** (Deribit DVOL implied-vol regime, STRATEGY §21-2; PLAN I38-e C90-22): reads through BTC's
//!   broad-market beta like `MACRO_REGIME` (§21-2 P1) — RiskOff (elevated trailing IV percentile) supports LONG
//!   cards and conflicts with SHORT, RiskOn the reverse; Neutral gives no item. Record only (I14). Provenance
//!   `C_MODELLED`; `available_at` = the newest DVOL observation read.
//! - **`OPTIONS_GAMMA`** (dealer-gamma wall inside the card's anchor zone, STRATEGY §21-2, D-19; PLAN I38-e
//!   C90-22): like `LIQ_PRESSURE`, a strength modifier of the zone, never a level. The call wall (resistance
//!   side, SC-RB/SC-RF) or put wall (support side, SC-SB/SC-SX) landing inside `[lo, hi]` with a positive
//!   `gex_total` (dealers net long gamma, a pin) SUPPORTS the hold cards (SC-SB, SC-RF) and CONFLICTS with the
//!   break cards (SC-SX, SC-RB); negative `gex_total` (net short gamma, amplifying) is the mirror. No wall in
//!   the zone or `gex_total == 0` → no item (I13). Hypothesis `# unverified initial` (STRATEGY D-19); I33 keeps
//!   or drops the item by ablation arm ㉘. Provenance `D_ESTIMATED` (a model over the venue's own OI/IV inputs,
//!   like `LIQ_PRESSURE`); `available_at` = the snapshot instant.
//! - **`CROSS_VENUE`** (Coinbase-vs-Binance premium sign, STRATEGY §21-2; PLAN I38-e C90-22):
//!   `crate::cross_venue_ctx::evaluate_cross_venue_reading` resolves the reading (SupportsLong / SupportsShort /
//!   Neutral) at ETL boundary time; only the first two ever produce an item. Record only (I14), like
//!   `MACRO_SURPRISE`. Provenance `C_MODELLED`; `available_at` = the reading's instant.
use std::collections::BTreeMap;

use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Px, Ts};
use crypto_domain::scenario::{CardKind, EvidenceItem, EvidenceSource, EvidenceStance};
use crypto_domain::symbol::Side;
use crypto_map::liquidation::{ZoneSide, evaluate_zone_pressure};

use super::input::{LiqFeed, SymbolEvidence, TextFeed};
use super::{BookError, input_error};
use crate::cross_venue_ctx::{CrossVenueDirection, CrossVenueReading};
use crate::evidence::{EvidenceProvider, EvidenceRecord, EvidenceVerdict};
use crate::macro_ctx::{MacroRegime, MacroSurprise, RiskRegime, SurpriseDirection};
use crate::micro::MicroFeature;
use crate::options_ctx::{DvolRegime, GammaSnapshot, VolRegime, WallSide, evaluate_wall_in_zone};
use crate::text_ctx::evaluate_event_impact_stance;

/// `(supporting, conflicting)` of one card.
pub(crate) type EvidenceLists = (Vec<EvidenceItem>, Vec<EvidenceItem>);

const fn micro_source(feature: MicroFeature) -> EvidenceSource {
    match feature {
        MicroFeature::Cvd => EvidenceSource::Cvd,
        MicroFeature::Ofi => EvidenceSource::Ofi,
        MicroFeature::TakerShare => EvidenceSource::TakerShare,
        MicroFeature::Absorption => EvidenceSource::Absorption,
        MicroFeature::Reload => EvidenceSource::Reload,
        MicroFeature::Sweep1m => EvidenceSource::Sweep1m,
    }
}

const fn provider_source(provider: EvidenceProvider) -> EvidenceSource {
    provider.source()
}

const fn stance(verdict: EvidenceVerdict) -> Option<EvidenceStance> {
    match verdict {
        EvidenceVerdict::Supporting => Some(EvidenceStance::Supporting),
        EvidenceVerdict::Conflicting => Some(EvidenceStance::Conflicting),
        EvidenceVerdict::Silent | EvidenceVerdict::Unknown => None,
    }
}

fn provider_item(record: &EvidenceRecord, stance: EvidenceStance) -> Option<EvidenceItem> {
    let available_at = record.inputs.iter().map(|input| input.available_at).max()?;
    let provenance = record.inputs.iter().map(|input| input.provenance).max()?;
    Some(EvidenceItem {
        source: provider_source(record.provider),
        stance,
        provenance,
        available_at,
    })
}

/// What the evidence of one card is read for: its kind (side) and anchor zone band.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct CardEvidenceKey {
    pub kind: CardKind,
    pub lo: Px,
    pub hi: Px,
}

/// The `LIQ_PRESSURE` item of a card (module doc), `None` without a cluster at its zone.
fn liquidation_item(
    feed: &LiqFeed<'_>,
    key: CardEvidenceKey,
) -> Result<Option<EvidenceItem>, BookError> {
    let side = match key.kind {
        CardKind::SB | CardKind::SX => ZoneSide::Support,
        CardKind::RB | CardKind::RF => ZoneSide::Resistance,
    };
    let pressure = evaluate_zone_pressure(feed.snapshot, (key.lo, key.hi), side, feed.policy)
        .map_err(|_| input_error("liquidation zone band lo <= hi"))?;
    if !pressure.is_some_and(|p| p.is_cluster) {
        return Ok(None);
    }
    let stance = match key.kind {
        CardKind::SX | CardKind::RB => EvidenceStance::Supporting,
        CardKind::SB | CardKind::RF => EvidenceStance::Conflicting,
    };
    Ok(Some(EvidenceItem {
        source: EvidenceSource::LiqPressure,
        stance,
        provenance: Provenance::DEstimated,
        available_at: feed.snapshot.available_at,
    }))
}

/// The `MACRO_REGIME` item of a card of `side` (module doc), `None` for NEUTRAL.
fn macro_item(regime: &MacroRegime, side: Side) -> Option<EvidenceItem> {
    let stance = match (regime.risk, side) {
        (RiskRegime::Neutral, _) => return None,
        (RiskRegime::RiskOn, Side::Long) | (RiskRegime::RiskOff, Side::Short) => {
            EvidenceStance::Supporting
        }
        (RiskRegime::RiskOn, Side::Short) | (RiskRegime::RiskOff, Side::Long) => {
            EvidenceStance::Conflicting
        }
    };
    Some(EvidenceItem {
        source: EvidenceSource::MacroRegime,
        stance,
        provenance: Provenance::CModelled,
        available_at: regime.available_at,
    })
}

/// The `MACRO_SURPRISE` item of a card of `side` (module doc), `None` for `NEUTRAL`/`MIXED` (no stance) or
/// without an active surprise.
fn surprise_item(surprise: &MacroSurprise, side: Side) -> Option<EvidenceItem> {
    let stance = match (surprise.direction, side) {
        (SurpriseDirection::Neutral | SurpriseDirection::Mixed, _) => return None,
        (SurpriseDirection::SupportsLong, Side::Long)
        | (SurpriseDirection::SupportsShort, Side::Short) => EvidenceStance::Supporting,
        (SurpriseDirection::SupportsLong, Side::Short)
        | (SurpriseDirection::SupportsShort, Side::Long) => EvidenceStance::Conflicting,
    };
    Some(EvidenceItem {
        source: EvidenceSource::MacroSurprise,
        stance,
        provenance: Provenance::CModelled,
        available_at: surprise.available_at,
    })
}

/// The `EVENT_IMPACT` item of a card of `side` (module doc), `None` without a catalyst or a side-naming direction.
fn event_impact_item(feed: &TextFeed<'_>, side: Side) -> Option<EvidenceItem> {
    let stance = evaluate_event_impact_stance(feed.classification, side)?;
    Some(EvidenceItem {
        source: EvidenceSource::EventImpact,
        stance,
        provenance: Provenance::CModelled,
        available_at: feed.available_at,
    })
}

/// The `VOL_REGIME` item of a card of `side` (module doc), `None` for Neutral.
fn vol_regime_item(regime: &DvolRegime, side: Side) -> Option<EvidenceItem> {
    let stance = match (regime.risk, side) {
        (VolRegime::Neutral, _) => return None,
        (VolRegime::RiskOff, Side::Long) | (VolRegime::RiskOn, Side::Short) => {
            EvidenceStance::Supporting
        }
        (VolRegime::RiskOff, Side::Short) | (VolRegime::RiskOn, Side::Long) => {
            EvidenceStance::Conflicting
        }
    };
    Some(EvidenceItem {
        source: EvidenceSource::VolRegime,
        stance,
        provenance: Provenance::CModelled,
        available_at: regime.available_at,
    })
}

/// The `OPTIONS_GAMMA` item of a card (module doc), `None` without a wall in the zone or `gex_total_e8 == 0`.
fn gamma_wall_item(
    snapshot: &GammaSnapshot,
    key: CardEvidenceKey,
) -> Result<Option<EvidenceItem>, BookError> {
    if key.lo > key.hi {
        return Err(input_error("gamma zone band lo <= hi"));
    }
    let (side, hold) = match key.kind {
        CardKind::SX => (WallSide::Put, false),
        CardKind::SB => (WallSide::Put, true),
        CardKind::RB => (WallSide::Call, false),
        CardKind::RF => (WallSide::Call, true),
    };
    if snapshot.gex_total_e8 == 0 || !evaluate_wall_in_zone(snapshot, (key.lo, key.hi), side) {
        return Ok(None);
    }
    let pinning = snapshot.gex_total_e8 > 0;
    let stance = if pinning == hold {
        EvidenceStance::Supporting
    } else {
        EvidenceStance::Conflicting
    };
    Ok(Some(EvidenceItem {
        source: EvidenceSource::OptionsGamma,
        stance,
        provenance: Provenance::DEstimated,
        available_at: snapshot.available_at,
    }))
}

/// The `CROSS_VENUE` item of a card of `side` (module doc), `None` for Neutral.
fn cross_venue_item(reading: &CrossVenueReading, side: Side) -> Option<EvidenceItem> {
    let stance = match (reading.direction, side) {
        (CrossVenueDirection::Neutral, _) => return None,
        (CrossVenueDirection::SupportsLong, Side::Long)
        | (CrossVenueDirection::SupportsShort, Side::Short) => EvidenceStance::Supporting,
        (CrossVenueDirection::SupportsLong, Side::Short)
        | (CrossVenueDirection::SupportsShort, Side::Long) => EvidenceStance::Conflicting,
    };
    Some(EvidenceItem {
        source: EvidenceSource::CrossVenue,
        stance,
        provenance: Provenance::CModelled,
        available_at: reading.available_at,
    })
}

/// The card's evidence lists from the symbol's feed (module doc).
pub(crate) fn build_card_evidence(
    feed: &SymbolEvidence<'_>,
    key: CardEvidenceKey,
    decision_at: Ts,
) -> Result<EvidenceLists, BookError> {
    if let Some(frame) = feed.data_axes.package_evidence
        && (frame.assessed_at != decision_at
            || frame.sentiment.reading != feed.data_axes.sentiment
            || frame.liquidity.reading != feed.data_axes.liquidity
            || frame.cot.reading != feed.data_axes.cot
            || frame.oi_aggregate.reading != feed.data_axes.oi_aggregate)
    {
        return Err(input_error(
            "card evidence uses the original same-assessment context",
        ));
    }
    let side = key.kind.side();
    let mut items: BTreeMap<EvidenceSource, EvidenceItem> = BTreeMap::new();
    if let Some(micro) = feed.micro {
        let lists = micro.lists;
        for item in lists.supporting.iter().chain(&lists.conflicting) {
            let Some(stance) = stance(item.verdict) else {
                continue;
            };
            if item.card_side == side {
                let source = micro_source(item.feature);
                items.entry(source).or_insert(EvidenceItem {
                    source,
                    stance,
                    provenance: micro.provenance,
                    available_at: micro.available_at,
                });
            }
        }
    }
    for record in feed
        .providers
        .iter()
        .filter(|record| record.card_side == side)
    {
        if let Some(item) = stance(record.verdict).and_then(|s| provider_item(record, s)) {
            items.entry(item.source).or_insert(item);
        }
    }
    if let Some(liquidation) = &feed.liquidation
        && let Some(item) = liquidation_item(liquidation, key)?
    {
        items.entry(item.source).or_insert(item);
    }
    if let Some(item) = feed.macro_regime.as_ref().and_then(|r| macro_item(r, side)) {
        items.entry(item.source).or_insert(item);
    }
    if let Some(item) = feed
        .macro_surprise
        .as_ref()
        .and_then(|s| surprise_item(s, side))
    {
        items.entry(item.source).or_insert(item);
    }
    if let Some(item) = feed
        .text_event
        .as_ref()
        .and_then(|t| event_impact_item(t, side))
    {
        items.entry(item.source).or_insert(item);
    }
    if let Some(item) = feed
        .vol_regime
        .as_ref()
        .and_then(|r| vol_regime_item(r, side))
    {
        items.entry(item.source).or_insert(item);
    }
    if let Some(gamma) = &feed.gamma
        && let Some(item) = gamma_wall_item(gamma, key)?
    {
        items.entry(item.source).or_insert(item);
    }
    if let Some(item) = feed
        .cross_venue
        .as_ref()
        .and_then(|r| cross_venue_item(r, side))
    {
        items.entry(item.source).or_insert(item);
    }
    for item in feed.data_axes.items(side) {
        // The selected aggregate reading represents the funding family once. Raw RF4 remains
        // intact in provider traces and retains its original optional-management semantics.
        if item.source == EvidenceSource::OiAggregateFunding {
            items.remove(&EvidenceSource::Rf4);
        }
        items.entry(item.source).or_insert(item);
    }
    if items.values().any(|item| item.available_at > decision_at) {
        return Err(input_error("evidence available by decision_at (I1)"));
    }
    let (supporting, conflicting) = items
        .into_values()
        .partition(|item| item.stance == EvidenceStance::Supporting);
    Ok((supporting, conflicting))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_domain::num::Money;
    use crypto_domain::symbol::Symbol;
    use crypto_map::liquidation::{LiqBucket, LiqMapPolicy, LiqMapSnapshot};

    const E8: i64 = 100_000_000;

    fn snapshot() -> LiqMapSnapshot {
        let bucket = |lo: i64, long: i128| LiqBucket {
            lo: Px(lo * E8),
            hi: Px((lo + 100) * E8),
            long_liq: Money(long),
            short_liq: Money(0),
        };
        let mut buckets: Vec<LiqBucket> = (0..200)
            .map(|k| bucket(87_000 + 100 * k, i128::from(10 * E8)))
            .collect();
        buckets[100] = bucket(97_000, i128::from(400 * E8));
        LiqMapSnapshot {
            symbol: Symbol::BTC,
            at: Ts(0),
            available_at: Ts(0),
            epoch: Ts(0),
            bucket_width: Px(100 * E8),
            buckets,
            intervals: 10,
            intervals_with_oi: 10,
            intervals_with_venue: 0,
        }
    }

    fn key(kind: CardKind, lo: i64) -> CardEvidenceKey {
        CardEvidenceKey {
            kind,
            lo: Px(lo * E8),
            hi: Px((lo + 100) * E8),
        }
    }

    #[test]
    fn a_cluster_at_the_zone_supports_breaks_and_conflicts_with_holds() -> Result<(), BookError> {
        let snap = snapshot();
        let feed = LiqFeed {
            snapshot: &snap,
            policy: &LiqMapPolicy::INITIAL,
        };
        let stance_of = |kind| -> Result<Option<EvidenceStance>, BookError> {
            Ok(liquidation_item(&feed, key(kind, 97_000))?.map(|item| item.stance))
        };
        assert_eq!(stance_of(CardKind::SX)?, Some(EvidenceStance::Supporting));
        assert_eq!(stance_of(CardKind::RB)?, Some(EvidenceStance::Supporting));
        assert_eq!(stance_of(CardKind::SB)?, Some(EvidenceStance::Conflicting));
        assert_eq!(stance_of(CardKind::RF)?, Some(EvidenceStance::Conflicting));
        let item = liquidation_item(&feed, key(CardKind::SB, 97_000))?;
        assert_eq!(item.map(|i| i.provenance), Some(Provenance::DEstimated));
        assert_eq!(liquidation_item(&feed, key(CardKind::SB, 95_500))?, None);
        Ok(())
    }

    #[test]
    fn macro_regime_reads_through_the_card_side_and_neutral_gives_no_item() {
        let regime = |risk| MacroRegime {
            risk,
            above_trend: true,
            vix: 15 * E8,
            dollar_change_bp: 0,
            rates_change_bp: 0,
            dollar_stress: false,
            rates_stress: false,
            available_at: Ts(7),
        };
        let stance = |risk, side| macro_item(&regime(risk), side).map(|item| item.stance);
        assert_eq!(
            stance(RiskRegime::RiskOn, Side::Long),
            Some(EvidenceStance::Supporting)
        );
        assert_eq!(
            stance(RiskRegime::RiskOn, Side::Short),
            Some(EvidenceStance::Conflicting)
        );
        assert_eq!(
            stance(RiskRegime::RiskOff, Side::Long),
            Some(EvidenceStance::Conflicting)
        );
        assert_eq!(
            stance(RiskRegime::RiskOff, Side::Short),
            Some(EvidenceStance::Supporting)
        );
        assert_eq!(stance(RiskRegime::Neutral, Side::Long), None);
        let item = macro_item(&regime(RiskRegime::RiskOff), Side::Long);
        assert_eq!(
            item.map(|i| (i.provenance, i.available_at)),
            Some((Provenance::CModelled, Ts(7)))
        );
    }

    #[test]
    fn macro_surprise_resolves_a_stance_and_neutral_mixed_give_no_item() {
        use crate::macro_ctx::MacroEventKind;

        let surprise = |direction| MacroSurprise {
            kind: MacroEventKind::Cpi,
            direction,
            z_e8: 150_000_000,
            available_at: Ts(9),
        };
        let stance =
            |direction, side| surprise_item(&surprise(direction), side).map(|item| item.stance);
        assert_eq!(
            stance(SurpriseDirection::SupportsShort, Side::Short),
            Some(EvidenceStance::Supporting)
        );
        assert_eq!(
            stance(SurpriseDirection::SupportsShort, Side::Long),
            Some(EvidenceStance::Conflicting)
        );
        assert_eq!(
            stance(SurpriseDirection::SupportsLong, Side::Long),
            Some(EvidenceStance::Supporting)
        );
        assert_eq!(stance(SurpriseDirection::Neutral, Side::Long), None);
        assert_eq!(stance(SurpriseDirection::Mixed, Side::Short), None);
        let item = surprise_item(&surprise(SurpriseDirection::SupportsShort), Side::Short);
        assert_eq!(
            item.map(|i| (i.source, i.provenance, i.available_at)),
            Some((EvidenceSource::MacroSurprise, Provenance::CModelled, Ts(9)))
        );
    }

    #[test]
    fn event_impact_reads_through_the_card_side_and_no_catalyst_gives_no_item() {
        use crypto_domain::num::{E8, Rate};
        use crypto_domain::semantic::{
            EventClassificationV1Fields, PolicyTone, TextDirection, TextEventKind, TextHorizon,
            TextRisk,
        };

        let classification =
            |direction, magnitude| -> crypto_domain::semantic::EventClassificationV1 {
                EventClassificationV1Fields {
                    evidence_quotes: Vec::new(),
                    reasoning: String::new(),
                    event_kind: TextEventKind::Regulatory,
                    direction,
                    magnitude,
                    risk: TextRisk::Medium,
                    horizon: TextHorizon::Days,
                    affected: vec!["BTC".to_string()],
                    confidence: Rate(9 * E8 / 10),
                    policy_tone: PolicyTone::NotStated,
                }
                .try_into()
                .expect("valid fixture")
            };
        let feed = |direction, magnitude| TextFeed {
            classification: Box::leak(Box::new(classification(direction, magnitude))),
            available_at: Ts(11),
        };
        assert_eq!(
            event_impact_item(&feed(TextDirection::Positive, 0), Side::Long),
            None
        );
        let item = event_impact_item(&feed(TextDirection::Positive, 1), Side::Long);
        assert_eq!(
            item.map(|i| (i.source, i.stance, i.provenance, i.available_at)),
            Some((
                EvidenceSource::EventImpact,
                EvidenceStance::Supporting,
                Provenance::CModelled,
                Ts(11)
            ))
        );
        assert_eq!(
            event_impact_item(&feed(TextDirection::Negative, 2), Side::Long).map(|i| i.stance),
            Some(EvidenceStance::Conflicting)
        );
        assert_eq!(
            event_impact_item(&feed(TextDirection::Mixed, 2), Side::Long),
            None
        );
    }

    #[test]
    fn vol_regime_reads_through_the_card_side_and_neutral_gives_no_item() {
        let regime = |risk| DvolRegime {
            risk,
            percentile_e8: 50 * E8 / 100,
            value_e8: 40 * E8,
            available_at: Ts(13),
        };
        let stance = |risk, side| vol_regime_item(&regime(risk), side).map(|item| item.stance);
        assert_eq!(
            stance(VolRegime::RiskOff, Side::Long),
            Some(EvidenceStance::Supporting)
        );
        assert_eq!(
            stance(VolRegime::RiskOff, Side::Short),
            Some(EvidenceStance::Conflicting)
        );
        assert_eq!(
            stance(VolRegime::RiskOn, Side::Short),
            Some(EvidenceStance::Supporting)
        );
        assert_eq!(stance(VolRegime::Neutral, Side::Long), None);
        let item = vol_regime_item(&regime(VolRegime::RiskOff), Side::Long);
        assert_eq!(
            item.map(|i| (i.source, i.provenance, i.available_at)),
            Some((EvidenceSource::VolRegime, Provenance::CModelled, Ts(13)))
        );
    }

    #[test]
    fn cross_venue_reads_through_the_card_side_and_neutral_gives_no_item() {
        let reading = |direction| CrossVenueReading {
            direction,
            premium_vs_perp_pct_e8: 10_000_000,
            available_at: Ts(17),
        };
        let stance =
            |direction, side| cross_venue_item(&reading(direction), side).map(|item| item.stance);
        assert_eq!(
            stance(CrossVenueDirection::SupportsLong, Side::Long),
            Some(EvidenceStance::Supporting)
        );
        assert_eq!(
            stance(CrossVenueDirection::SupportsLong, Side::Short),
            Some(EvidenceStance::Conflicting)
        );
        assert_eq!(
            stance(CrossVenueDirection::SupportsShort, Side::Short),
            Some(EvidenceStance::Supporting)
        );
        assert_eq!(stance(CrossVenueDirection::Neutral, Side::Long), None);
        let item = cross_venue_item(&reading(CrossVenueDirection::SupportsShort), Side::Short);
        assert_eq!(
            item.map(|i| (i.source, i.provenance, i.available_at)),
            Some((EvidenceSource::CrossVenue, Provenance::CModelled, Ts(17)))
        );
    }

    fn gamma_snapshot(
        gex_total_e8: i64,
        call_wall: Option<i64>,
        put_wall: Option<i64>,
    ) -> GammaSnapshot {
        GammaSnapshot {
            snapshot_at: Ts(19),
            available_at: Ts(19),
            gex_total_e8,
            call_wall: call_wall.map(|p| Px(p * E8)),
            put_wall: put_wall.map(|p| Px(p * E8)),
        }
    }

    #[test]
    fn a_pinning_wall_supports_the_hold_cards_and_conflicts_with_the_break_cards()
    -> Result<(), BookError> {
        let snap = gamma_snapshot(1, Some(90_000), Some(60_000));
        let call_zone = key(CardKind::RB, 90_000);
        let put_zone = key(CardKind::SB, 60_000);
        assert_eq!(
            gamma_wall_item(&snap, call_zone)?.map(|i| i.stance),
            Some(EvidenceStance::Conflicting) // RB is a break card
        );
        assert_eq!(
            gamma_wall_item(&snap, key(CardKind::RF, 90_000))?.map(|i| i.stance),
            Some(EvidenceStance::Supporting) // RF is a hold card
        );
        assert_eq!(
            gamma_wall_item(&snap, put_zone)?.map(|i| i.stance),
            Some(EvidenceStance::Supporting) // SB is a hold card
        );
        assert_eq!(
            gamma_wall_item(&snap, key(CardKind::SX, 60_000))?.map(|i| i.stance),
            Some(EvidenceStance::Conflicting) // SX is a break card
        );
        let item = gamma_wall_item(&snap, put_zone)?;
        assert_eq!(item.map(|i| i.provenance), Some(Provenance::DEstimated));
        Ok(())
    }

    #[test]
    fn a_negative_gex_wall_reverses_the_stance() -> Result<(), BookError> {
        let snap = gamma_snapshot(-1, Some(90_000), None);
        assert_eq!(
            gamma_wall_item(&snap, key(CardKind::RB, 90_000))?.map(|i| i.stance),
            Some(EvidenceStance::Supporting)
        );
        assert_eq!(
            gamma_wall_item(&snap, key(CardKind::RF, 90_000))?.map(|i| i.stance),
            Some(EvidenceStance::Conflicting)
        );
        Ok(())
    }

    #[test]
    fn no_wall_in_the_zone_or_zero_gex_gives_no_item() -> Result<(), BookError> {
        let snap = gamma_snapshot(1, Some(90_000), Some(60_000));
        assert_eq!(gamma_wall_item(&snap, key(CardKind::RB, 50_000))?, None);
        let flat = gamma_snapshot(0, Some(90_000), Some(60_000));
        assert_eq!(gamma_wall_item(&flat, key(CardKind::RB, 90_000))?, None);
        Ok(())
    }
}
