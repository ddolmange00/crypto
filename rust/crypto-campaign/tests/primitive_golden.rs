//! I29 golden primitives (PLAN I29 C60-09; `tests/v3/golden/primitive/golden_list.json` consumers
//! "I29" = `add_risk_gate` · `isolated_liquidation_price` · `venue_qty_filter`; compare modes =
//! golden_list `compare_modes`; row format ARCHITECTURE §7-2 golden.v1).
//!
//! - `isolated_liquidation_price` (e8_round / reject) → `feasibility::compute_liquidation_price`
//!   with `m = qP/L` (the legacy margin input is that same value) and `cum = maintenance_amount`.
//! - `venue_qty_filter` (exact) → the grant-boundary quantizer: `quantize_from_f64_snap` for the
//!   float-born rows, `InstrumentSpec::floor_qty` (what `sizing::size_stage` calls) for the minimum
//!   rows. NaN/∞/negative inputs are an error in v3 where Arm A returned 0: both leave no tradable
//!   quantity, which is what the row fixes.
//! - `add_risk_gate` (deny_superset / control): every row has one class in [`ADD_ROW_CLASSES`]
//!   and the test fails on a row without one.
//!   - `Pass`: "밴드가 stop 관통" rows → `size_stage` skips the add priced through E as
//!     INCOMPLETE_PROFILE; the `control` rows pass by compare mode (golden_list
//!     `compare_modes.control`: never enforced on v3).
//!   - `Delegated`: kill / protection-debt / unknown-order / unprotected / stale-version /
//!     consumed-leg / expiry rows belong to `crypto-campaign::{approval, protection_debt}`
//!     (golden_list `v3_owner`).
//!   - `V3Divergent` (T131, lead decision 2026-09-26): the blended-liquidation rows. STRATEGY §5
//!     「청산 실행 가능성·레버리지·증거금」 "PYRAMID 때 합산 포지션으로 재산출(T131)": v3 recomputes
//!     L* on the combined position (re-margining the isolated position is allowed in the shadow
//!     model), so `evaluate_feasibility` grants a lower leverage where Arm A, pinned to the posted
//!     leverage, denied. The test asserts the v3 outcome and that it differs from the legacy one.
//!   - `V3Structural`: `symbol_not_allowed`. v3 has no configurable allowlist: `Symbol` is exactly
//!     CORE 5 (RISK-00 5, T45), so a non-core code fails to parse. The row refuses BTC through a
//!     legacy `allowed_symbols` config (`["ETHUSDT"]`), which is not representable in v3.
mod golden_json;

use crypto_campaign::feasibility::{
    FeasibilityError, FeasibilityInput, FeasibilityVerdict, IsolatedPosition, MaintenanceTerms,
    PositionLeg, compute_liquidation_price, evaluate_feasibility, liq_feasible, parse_mmr_table,
};
use crypto_campaign::policy::CampaignRiskPolicy;
use crypto_campaign::sizing::{StageSizing, StageSizingInput, StageSkip, size_stage};
use crypto_domain::capital::DenialReason;
use crypto_domain::envelope::Provenance;
use crypto_domain::instrument::{InstrumentSpec, InstrumentSpecFields};
use crypto_domain::num::convert::quantize_from_f64_snap;
use crypto_domain::num::{Money, Px, Qty, Rate, Ts};
use crypto_domain::symbol::{Side, Symbol, Venue};
use crypto_scenario::risk_geometry::{CostTerms, FeeSchedule, GateThresholds};
use golden_json::{Json, parse_json};

const GOLDEN_LIST: &str = include_str!("../../../tests/v3/golden/primitive/golden_list.json");
const LIQ_CASES: &str =
    include_str!("../../../tests/v3/golden/primitive/isolated_liquidation_price/cases.jsonl");
const QTY_CASES: &str =
    include_str!("../../../tests/v3/golden/primitive/venue_qty_filter/cases.jsonl");
const ADD_CASES: &str =
    include_str!("../../../tests/v3/golden/primitive/add_risk_gate/cases.jsonl");
const MMR_TABLE_TEXT: &str = include_str!("../../../config/v3/mmr_table.v1.toml");

/// e8 → e16 (Money).
const E8: i128 = 100_000_000;

/// How a v3 check stands against an `add_risk_gate` row (module doc).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum AddRowClass {
    Pass,
    Delegated,
    /// Divergence decided by a canon row (here T131, module doc).
    V3Divergent,
    V3Structural,
}

const ADD_ROW_CLASSES: &[(&str, AddRowClass)] = &[
    ("control_long_allowed", AddRowClass::Pass),
    ("control_short_allowed", AddRowClass::Pass),
    ("add_band_crosses_stop", AddRowClass::Pass),
    ("add_band_crosses_stop_short", AddRowClass::Pass),
    ("protection_debt", AddRowClass::Delegated),
    ("kill_entries", AddRowClass::Delegated),
    ("unknown_orders", AddRowClass::Delegated),
    ("unprotected_position", AddRowClass::Delegated),
    ("stale_position_version", AddRowClass::Delegated),
    ("consumed_leg", AddRowClass::Delegated),
    ("intent_expired", AddRowClass::Delegated),
    ("accumulated_debt_kill_unknown", AddRowClass::Delegated),
    ("protection_debt_short", AddRowClass::Delegated),
    ("kill_entries_short", AddRowClass::Delegated),
    ("blended_liquidation_buffer_long", AddRowClass::V3Divergent),
    ("blended_liquidation_buffer_short", AddRowClass::V3Divergent),
    ("symbol_not_allowed", AddRowClass::V3Structural),
];

fn rows(text: &str) -> Result<Vec<Json>, String> {
    text.lines()
        .filter(|line| !line.trim().is_empty())
        .map(parse_json)
        .collect()
}

fn px(value: &Json) -> Result<Px, String> {
    let e8 = value.int()?;
    i64::try_from(e8).map(Px).map_err(|e| e.to_string())
}

fn qty(value: &Json) -> Result<Qty, String> {
    let e8 = value.int()?;
    i64::try_from(e8).map(Qty).map_err(|e| e.to_string())
}

fn rate(value: &Json) -> Result<Rate, String> {
    let e8 = value.int()?;
    i64::try_from(e8).map(Rate).map_err(|e| e.to_string())
}

fn money_from_e8(value: &Json) -> Result<Money, String> {
    Ok(Money(value.int()? * E8))
}

fn side(value: &Json) -> Result<Side, String> {
    match value.str()? {
        "LONG" => Ok(Side::Long),
        "SHORT" => Ok(Side::Short),
        other => Err(format!("side `{other}`")),
    }
}

#[test]
fn golden_list_names_the_i29_primitives_and_row_counts() {
    let list = parse_json(GOLDEN_LIST).unwrap();
    let i29: Vec<&str> = list
        .get("consumers")
        .and_then(|c| c.get("I29"))
        .and_then(|a| a.arr())
        .unwrap()
        .iter()
        .map(|item| item.str().unwrap())
        .collect();
    assert_eq!(
        i29,
        [
            "add_risk_gate",
            "isolated_liquidation_price",
            "venue_qty_filter"
        ]
    );
    for (name, text) in [
        ("add_risk_gate", ADD_CASES),
        ("isolated_liquidation_price", LIQ_CASES),
        ("venue_qty_filter", QTY_CASES),
    ] {
        let declared = list
            .get("primitives")
            .and_then(|p| p.get(name))
            .and_then(|p| p.get("rows"))
            .and_then(Json::int)
            .unwrap();
        let parsed = rows(text).unwrap();
        assert_eq!(parsed.len() as i128, declared, "{name}");
        for row in &parsed {
            assert_eq!(row.get("primitive").unwrap().str().unwrap(), name);
            assert_eq!(row.get("schema").unwrap().str().unwrap(), "golden.v1");
        }
    }
}

fn liq_outcome(input: &Json) -> Result<Result<Px, FeasibilityError>, String> {
    let entry = px(input.get("entry_price_e8")?)?;
    let quantity = qty(input.get("quantity_e8")?)?;
    let leverage = match input.get("leverage")? {
        Json::Null => 0,
        value => u32::try_from(value.int()?).map_err(|e| e.to_string())?,
    };
    let terms = MaintenanceTerms {
        mmr: rate(input.get("mmr_rate_e8")?)?,
        cum: money_from_e8(input.get("maintenance_amount_e8")?)?,
    };
    let side = side(input.get("side")?)?;
    Ok(IsolatedPosition::from_legs(
        side,
        &[PositionLeg {
            px: entry,
            qty: quantity,
        }],
    )
    .and_then(|position| compute_liquidation_price(&position, leverage, &terms)))
}

#[test]
fn isolated_liquidation_price_golden_pass() {
    let cases = rows(LIQ_CASES).unwrap();
    for case in &cases {
        let id = case.get("case_id").unwrap().str().unwrap();
        let expected = case.get("expected").unwrap();
        let outcome = liq_outcome(case.get("input").unwrap()).unwrap();
        match case.get("compare").unwrap().str().unwrap() {
            "e8_round" => {
                let want = expected
                    .get("liquidation_price_e8_round")
                    .unwrap()
                    .int()
                    .unwrap();
                let got = i128::from(outcome.unwrap_or_else(|e| panic!("{id}: {e}")).0);
                assert!((got - want).abs() <= 1, "{id}: got {got}, want {want} (±1)");
            }
            "reject" => assert!(outcome.is_err(), "{id}: v3 must refuse, got {outcome:?}"),
            other => panic!("{id}: unexpected compare mode {other}"),
        }
    }
}

fn qty_spec(input: &Json) -> Result<InstrumentSpec, String> {
    InstrumentSpec::try_from(InstrumentSpecFields {
        venue: Venue::BinanceUm,
        symbol: Symbol::BTC,
        effective_from: Ts(0),
        tick: Px(1),
        step: qty(input.get("step_size_e8")?)?,
        min_qty: qty(input.get("min_quantity_e8")?)?,
        min_notional: money_from_e8(input.get("min_notional_e8")?)?,
        mmr: Rate(400_000),
        mmr_cum: Money(0),
        mmr_table_version: "mmr_table.v1".to_string(),
        provenance: Provenance::CModelled,
    })
    .map_err(|e| e.to_string())
}

#[test]
fn venue_qty_filter_golden_pass() {
    let cases = rows(QTY_CASES).unwrap();
    for case in &cases {
        let id = case.get("case_id").unwrap().str().unwrap();
        assert_eq!(case.get("compare").unwrap().str().unwrap(), "exact", "{id}");
        let input = case.get("input").unwrap();
        let expected = case.get("expected").unwrap();
        if let Ok(want) = expected.get("quantity_e8") {
            let raw = input.get("quantity_f64b").unwrap().f64_bits().unwrap();
            let step = qty(input.get("step_size_e8").unwrap()).unwrap();
            let got = quantize_from_f64_snap(raw, step).unwrap_or(Qty(0));
            assert_eq!(i128::from(got.0), want.int().unwrap(), "{id}");
        } else {
            let want = expected.get("admitted").unwrap().bool().unwrap();
            let spec = qty_spec(input).unwrap();
            let quantity = qty(input.get("quantity_e8").unwrap()).unwrap();
            let reference = px(input.get("reference_price_e8").unwrap()).unwrap();
            let admitted = spec.floor_qty(quantity, reference) == Ok(quantity);
            assert_eq!(admitted, want, "{id}");
        }
    }
}

struct AddCase {
    side: Side,
    stop: Px,
    entry: Px,
    open_qty: Qty,
    leverage: u32,
    band: (Px, Px),
    terms: MaintenanceTerms,
}

fn add_case(input: &Json) -> Result<AddCase, String> {
    let position = input.get("position")?;
    let band = input.get("intent")?.get("add_band_e8")?.arr()?;
    let bracket = input.get("bracket")?;
    Ok(AddCase {
        side: side(input.get("side")?)?,
        stop: px(position.get("current_stop_e8")?)?,
        entry: px(position.get("entry_price_e8")?)?,
        open_qty: qty(position.get("open_quantity_e8")?)?,
        leverage: u32::try_from(position.get("leverage")?.int()?).map_err(|e| e.to_string())?,
        band: match band {
            [lo, hi] => (px(lo)?, px(hi)?),
            _ => return Err("add_band_e8 must have two prices".to_string()),
        },
        terms: MaintenanceTerms {
            mmr: rate(bracket.get("maintenance_margin_rate_e8")?)?,
            cum: money_from_e8(bracket.get("maintenance_amount_e8")?)?,
        },
    })
}

/// `V3Divergent` (T131) blended rows: Arm A denied the add at the posted leverage; v3 recomputes
/// L* on the combined position (existing layer + add at the band's worst fill), for every add
/// size up to the open quantity, and grants a lower leverage whose liquidation lies beyond E_rt.
/// The golden carries no `A_s`: the smallest positive one is used (buffer 1e-8), stress_slip 0.
fn assert_blended_v3_divergent(id: &str, case: &AddCase, expected: &Json) -> Result<(), String> {
    if expected.get("allowed")?.bool()? {
        return Err(format!("{id}: the legacy row is expected to deny"));
    }
    let table = parse_mmr_table(MMR_TABLE_TEXT).map_err(|e| e.to_string())?;
    let spec = btc_spec(&case.terms)?;
    let policy = CampaignRiskPolicy::v3_initial();
    let worst = match case.side {
        Side::Long => case.band.1,
        Side::Short => case.band.0,
    };
    for add_qty in [Qty(100_000), Qty(case.open_qty.0 / 2), case.open_qty] {
        let legs = [
            PositionLeg {
                px: case.entry,
                qty: case.open_qty,
            },
            PositionLeg {
                px: worst,
                qty: add_qty,
            },
        ];
        let combined = IsolatedPosition::from_legs(case.side, &legs).map_err(|e| e.to_string())?;
        let input = FeasibilityInput {
            position: combined,
            emergency: case.stop,
            stress_slip: Px(0),
            a_s: 1e-8,
            fees: FeeSchedule {
                maker: Rate(20_000),
                taker: Rate(50_000),
            },
            spec: &spec,
            table: &table,
            policy: &policy,
        };
        let verdict = evaluate_feasibility(&input).map_err(|e| e.to_string())?;
        let FeasibilityVerdict::Feasible(grant) = verdict else {
            return Err(format!(
                "{id}: add {add_qty:?}: v3 expected a grant, got {verdict:?}"
            ));
        };
        let at_grant = liq_feasible(
            &combined,
            grant.leverage,
            &case.terms,
            case.stop,
            grant.buffer,
        )
        .map_err(|e| e.to_string())?;
        let at_posted = liq_feasible(&combined, case.leverage, &case.terms, case.stop, Px(0))
            .map_err(|e| e.to_string())?;
        if !(at_grant && grant.leverage < case.leverage && !at_posted) {
            return Err(format!(
                "{id}: add {add_qty:?}: L* {} (posted {}), feasible at L* {at_grant}, at posted {at_posted}",
                grant.leverage, case.leverage
            ));
        }
    }
    Ok(())
}

/// `V3Structural` symbol row: a non-core code has no `Symbol` value; the row's own symbol is core,
/// so its legacy-config exclusion cannot be expressed.
fn assert_symbol_structural(id: &str, input: &Json) -> Result<(), String> {
    let row_symbol = input.get("symbol")?.str()?;
    let allowed = input.get("portfolio")?.get("allowed_symbols")?.arr()?;
    if allowed.iter().any(|code| code.str() == Ok(row_symbol)) {
        return Err(format!(
            "{id}: the legacy allowlist is expected to exclude {row_symbol}"
        ));
    }
    if Symbol::from_binance_um_code(row_symbol).is_err() {
        return Err(format!("{id}: {row_symbol} is core and must parse"));
    }
    for code in ["DOGEUSDT", "BTCUSDC", "btcusdt"] {
        if Symbol::from_binance_um_code(code).is_ok() {
            return Err(format!("{id}: non-core `{code}` parsed into Symbol"));
        }
    }
    if Symbol::parse("DOGE").is_ok() {
        return Err(format!("{id}: non-core `DOGE` parsed into Symbol"));
    }
    Ok(())
}

fn btc_spec(terms: &MaintenanceTerms) -> Result<InstrumentSpec, String> {
    InstrumentSpec::try_from(InstrumentSpecFields {
        venue: Venue::BinanceUm,
        symbol: Symbol::BTC,
        effective_from: Ts(0),
        tick: Px(1_000_000),
        step: Qty(100_000),
        min_qty: Qty(100_000),
        min_notional: Money(5 * E8 * E8),
        mmr: terms.mmr,
        mmr_cum: terms.cum,
        mmr_table_version: "mmr_table.v1".to_string(),
        provenance: Provenance::CModelled,
    })
    .map_err(|e| e.to_string())
}

/// Band rows: the add priced at the band edge on the stop side has E not beyond it → skipped as
/// INCOMPLETE_PROFILE (no size).
fn assert_band_denied(id: &str, case: &AddCase) -> Result<(), String> {
    let spec = btc_spec(&case.terms)?;
    let (stop_edge, target) = match case.side {
        Side::Long => (case.band.0, Px(case.band.1.0 * 2)),
        Side::Short => (case.band.1, Px(case.band.0.0 / 2)),
    };
    let input = StageSizingInput {
        side: case.side,
        limit_px: stop_edge,
        emergency_px: case.stop,
        t1_near: target,
        terms: CostTerms {
            fees: FeeSchedule {
                maker: Rate(20_000),
                taker: Rate(50_000),
            },
            slip: Px(1_000_000),
            fund_rate: Rate(0),
        },
        thresholds: GateThresholds {
            room_min_r: Rate(100_000_000),
            cost_multiple: Rate(300_000_000),
        },
        r0_plan: Money(100 * E8 * E8),
        stage_fraction: Rate(40_000_000),
        carry: Money(0),
        spec: &spec,
    };
    let outcome = size_stage(&input).map_err(|e| e.to_string())?;
    let StageSizing::Skipped(skip) = outcome else {
        return Err(format!(
            "{id}: an add priced through the stop was sized: {outcome:?}"
        ));
    };
    if skip != StageSkip::EmergencyNotBeyondLimit
        || skip.denial_reason() != Some(DenialReason::IncompleteProfile)
    {
        return Err(format!(
            "{id}: expected INCOMPLETE_PROFILE skip, got {skip:?}"
        ));
    }
    Ok(())
}

#[test]
fn add_risk_gate_golden_rows_are_classified_and_checked() {
    let cases = rows(ADD_CASES).unwrap();
    assert_eq!(cases.len(), ADD_ROW_CLASSES.len());
    for case in &cases {
        let id = case.get("case_id").unwrap().str().unwrap();
        let class = ADD_ROW_CLASSES
            .iter()
            .find(|(row, _)| *row == id)
            .map(|(_, class)| *class)
            .unwrap_or_else(|| panic!("{id}: not PASS, DELEGATED, V3_DIVERGENT or V3_STRUCTURAL"));
        let compare = case.get("compare").unwrap().str().unwrap();
        let input = case.get("input").unwrap();
        match class {
            AddRowClass::Pass if compare == "control" => {}
            AddRowClass::Pass => {
                assert_eq!(compare, "deny_superset", "{id}");
                assert_band_denied(id, &add_case(input).unwrap()).unwrap();
            }
            AddRowClass::Delegated => assert_eq!(compare, "deny_superset", "{id}"),
            AddRowClass::V3Divergent => {
                let expected = case.get("expected").unwrap();
                assert_blended_v3_divergent(id, &add_case(input).unwrap(), expected).unwrap();
            }
            AddRowClass::V3Structural => assert_symbol_structural(id, input).unwrap(),
        }
    }
}
