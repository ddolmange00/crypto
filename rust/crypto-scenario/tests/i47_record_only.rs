//! The same synthetic book decisions with I47 evidence OFF/ON. No sizing or management input
//! is added; compare full card/revision and decision outputs after removing evidence lists.
mod book_fixture;
use book_fixture::*;
use crypto_domain::envelope::Provenance;
use crypto_domain::level::{LevelEventKind, LsmRow};
use crypto_domain::scenario::{CardKind, EvidenceSource, ScenarioLifecycle};
use crypto_domain::symbol::Symbol;
use crypto_scenario::book::{StepOutput, SymbolEvidence};
use crypto_scenario::data_axes::{AxisDirection, AxisReading, DataAxisReadings};

fn feed(axes: DataAxisReadings) -> SymbolEvidence<'static> {
    SymbolEvidence {
        symbol: Symbol::BTC,
        micro: None,
        providers: &[],
        liquidation: None,
        macro_regime: None,
        macro_surprise: None,
        text_event: None,
        vol_regime: None,
        gamma: None,
        cross_venue: None,
        data_axes: axes,
    }
}
fn decisions(mut out: StepOutput) -> Result<String, crypto_domain::error::ContractError> {
    for r in &mut out.revisions {
        let mut fields = r.card.clone().into_fields();
        fields.supporting_evidence.clear();
        fields.conflicting_evidence.clear();
        r.card = fields.try_into()?;
    }
    Ok(format!("{out:?}"))
}
#[test]
fn four_items_change_evidence_only_through_creation_and_trigger() -> TestResult {
    let reading = |direction| {
        Some(AxisReading {
            direction,
            value_e8: 1,
            available_at: hour(0),
            provenance: Provenance::CModelled,
        })
    };
    let axes = DataAxisReadings {
        sentiment: reading(AxisDirection::SupportsLong),
        liquidity: reading(AxisDirection::SupportsShort),
        cot: reading(AxisDirection::SupportsLong),
        oi_aggregate: reading(AxisDirection::SupportsShort),
        package_evidence: None,
    };
    let mut on = book_new();
    let mut off = book_new();
    let symbols = btc_1h(vec![approaching()], vec![approach(hour(1))?], hour(1))?;
    let on_out = run_step_evidence(
        &mut on,
        hour(1),
        &symbols,
        &Extras::default(),
        &policy(),
        &[feed(axes)],
    )?;
    let off_out = run_step_evidence(
        &mut off,
        hour(1),
        &symbols,
        &Extras::default(),
        &policy(),
        &[feed(Default::default())],
    )?;
    let card = card_of(&on_out, CardKind::SB)?;
    let sources: Vec<_> = card
        .supporting_evidence
        .iter()
        .chain(&card.conflicting_evidence)
        .map(|i| i.source)
        .collect();
    for source in [
        EvidenceSource::FearGreed,
        EvidenceSource::StablecoinLiquidity,
        EvidenceSource::CotPositioning,
        EvidenceSource::OiAggregateFunding,
    ] {
        assert!(sources.contains(&source));
    }
    assert!(card.evidence_score_f64.abs() < f64::EPSILON);
    assert_eq!(
        decisions(on_out)?,
        decisions(off_out)?,
        "every non-evidence decision/card field"
    );
    for (h, kind, row) in [
        (2, LevelEventKind::Touch, LsmRow::L02),
        (3, LevelEventKind::LevelHeld, LsmRow::L06),
    ] {
        let event = on_s(kind, row, 1, Some(TOUCH_A), hour(h))?;
        let symbols = btc_1h(vec![testing(TOUCH_A, 1)?], vec![event], hour(h))?;
        let on_out = run_step_evidence(
            &mut on,
            hour(h),
            &symbols,
            &Extras::default(),
            &policy(),
            &[feed(axes)],
        )?;
        let off_out = run_step_evidence(
            &mut off,
            hour(h),
            &symbols,
            &Extras::default(),
            &policy(),
            &[feed(Default::default())],
        )?;
        if h == 3 {
            assert_eq!(
                card_of(&on_out, CardKind::SB)?.lifecycle,
                ScenarioLifecycle::Triggered
            );
        }
        assert_eq!(
            decisions(on_out)?,
            decisions(off_out)?,
            "trigger/gate/stages/targets at hour {h}"
        );
    }
    // An OFF feed must also reproduce the pre-I47 no-feed behavior.
    let mut base = book_new();
    let base_out = run_step(&mut base, hour(1), &symbols, &Extras::default())?;
    let mut empty = book_new();
    let empty_out = run_step_evidence(
        &mut empty,
        hour(1),
        &symbols,
        &Extras::default(),
        &policy(),
        &[feed(Default::default())],
    )?;
    assert_eq!(format!("{base_out:?}"), format!("{empty_out:?}"));
    Ok(())
}
