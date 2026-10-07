//! Authored packages -> normal map/trigger producers -> approval -> native fill -> management.
//! Existing F1's unchanged 6200-bar history; no restored campaigns/orders or economic claim.
// Shared normal-history fixture also contains swap/capability helpers used by F1.
#[allow(dead_code)]
mod first_trade_fixture;
mod kernel_fixture;
mod major_kernel_fixture;

use crypto_domain::ids::CampaignId;
use crypto_domain::num::Px;
use crypto_domain::scenario::{CardVariant, EntryStage};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::chain::DurableTransition;
use crypto_runtime::kernel::Kernel;
use crypto_runtime::kernel::state::{CampaignState, DecisionState};
use kernel_fixture::Fallible;

struct Case {
    id: &'static str,
    owner: &'static str,
    symbol: Symbol,
    side: Side,
    variant: CardVariant,
}

#[test]
fn authored_packages_enter_and_manage_through_normal_history() -> Fallible<()> {
    let (btc, eth, bars) = first_trade_fixture::history(6200)?;
    let last = bars.last().ok_or("normal bars")?[0].close_time()?;
    let cases = [
        Case {
            id: "MAJOR_REJECTION",
            owner: "MJR_REJECTION",
            symbol: Symbol::BTC,
            side: Side::Long,
            variant: CardVariant::SbR,
        },
        Case {
            id: "MAJOR_ACCEPTANCE",
            owner: "B",
            symbol: Symbol::ETH,
            side: Side::Short,
            variant: CardVariant::SxA,
        },
    ];
    for case in cases {
        let config = major_kernel_fixture::config(case.id, case.symbol)?;
        let mut kernel = Kernel::create(
            &config,
            vec![
                first_trade_fixture::source(&btc, last, Symbol::BTC),
                first_trade_fixture::source(&eth, last, Symbol::ETH),
            ],
            None,
        )?;
        assert!(kernel.state().orders.is_empty() && kernel.state().campaigns.is_empty());
        let mut evidence = Vec::new();
        let mut first_filled = None;
        let mut stop = None;
        for (index, bar) in bars.iter().enumerate() {
            let mut step = first_trade_fixture::step(bar)?;
            if index == 0 {
                first_trade_fixture::clear(&mut step)?;
            }
            let rows = kernel.step(&step.batch, &step.payloads)?;
            if first_filled.is_none() {
                first_filled = read_first_filled(&rows, kernel.state(), &case)?;
            }
            if let Some(original) = &first_filled {
                verify_pinned_protection(kernel.state(), original, &mut stop)?;
            }
            evidence.extend(rows.into_iter().filter(retain_evidence));
        }
        let original = first_filled.ok_or_else(|| build_no_fill_summary(&evidence, &case))?;
        verify_entry_chain(&evidence, &original, &case)?;
        verify_management_chain(&evidence, &original, &case)?;
    }
    Ok(())
}

fn build_no_fill_summary(rows: &[DurableTransition], case: &Case) -> String {
    let orders = rows
        .iter()
        .filter(|row| row.kind == K::ShadowOrderCreated)
        .count();
    let fills = rows
        .iter()
        .filter(|row| row.kind == K::FillObserved)
        .count();
    let recent: Vec<_> = rows
        .iter()
        .rev()
        .filter(|row| {
            matches!(
                row.payload["schema"].as_str(),
                Some("crypto.v3.package_readiness.v1" | "crypto.v3.package_entry.v1")
            )
        })
        .take(6)
        .map(|row| {
            serde_json::json!({
                "at": row.available_at,
                "schema": row.payload["schema"],
                "card_id": row.payload["card_id"],
                "stage": row.payload["stage"],
                "eligible": row.payload["evaluation"]["eligible"],
                "programs": row.payload["readiness"]["programs"],
                "inputs": row.payload["readiness"]["inputs"],
                "approval": row.payload["readiness"]["approval"],
            })
        })
        .collect();
    format!(
        "{} had no native {:?} {:?} fill: orders={orders}, fills={fills}, recent={recent:?}",
        case.id, case.symbol, case.variant
    )
}

fn retain_evidence(row: &DurableTransition) -> bool {
    if row.kind == K::PackageEvaluated {
        return matches!(
            row.payload["schema"].as_str(),
            Some(
                "crypto.v3.package_readiness.v1"
                    | "crypto.v3.package_entry.v1"
                    | "crypto.v3.package_management.v3"
            )
        );
    }
    matches!(
        row.kind,
        K::ScenarioCreated
            | K::CapitalReserved
            | K::OrderIntent
            | K::ShadowOrderCreated
            | K::FillObserved
            | K::ProtectionArmed
            | K::ProtectionMoved
            | K::ManageIntent
            | K::CampaignClosed
    )
}

fn read_first_filled(
    rows: &[DurableTransition],
    state: &DecisionState,
    case: &Case,
) -> Fallible<Option<CampaignState>> {
    for row in rows
        .iter()
        .filter(|row| row.kind == K::FillObserved && row.payload["reduce"] == false)
    {
        let campaign_id: CampaignId = serde_json::from_value(row.payload["campaign_id"].clone())?;
        let campaign = state
            .campaigns
            .get(&campaign_id)
            .ok_or("native filled campaign")?;
        if campaign.symbol == case.symbol
            && campaign.side == case.side
            && campaign.card.variant == case.variant
            && campaign
                .pin
                .package
                .as_ref()
                .is_some_and(|pin| pin.key.id == case.id)
        {
            assert_eq!(
                campaign
                    .pin
                    .entry_recipe
                    .as_ref()
                    .ok_or("entry owner")?
                    .recipe_id
                    .0,
                case.owner
            );
            assert!(
                campaign.thesis.is_some(),
                "first native fill binds actual pinned thesis"
            );
            assert!(!campaign.stages_filled.is_empty());
            return Ok(Some(campaign.clone()));
        }
    }
    Ok(None)
}

fn verify_pinned_protection(
    state: &DecisionState,
    original: &CampaignState,
    previous_stop: &mut Option<Px>,
) -> Fallible<()> {
    let current = state
        .campaigns
        .get(&original.campaign_id)
        .ok_or("retained native campaign")?;
    assert_eq!(current.pin, original.pin, "management keeps original owner");
    assert_eq!(current.r0_plan, original.r0_plan);
    if current.inventory().0 > 0 {
        let protection = current
            .protection
            .ok_or("native held inventory protection")?;
        assert!(protection.reduce_only);
        if let Some(previous) = *previous_stop {
            match current.side {
                Side::Long => assert!(protection.realtime_stop.px >= previous),
                Side::Short => assert!(protection.realtime_stop.px <= previous),
            }
        }
        *previous_stop = Some(protection.realtime_stop.px);
        assert!(state.debt.debt(current.campaign_id)?.is_none());
    }
    Ok(())
}

fn verify_entry_chain(
    rows: &[DurableTransition],
    campaign: &CampaignState,
    case: &Case,
) -> Fallible<()> {
    let card = serde_json::to_value(campaign.card_id)?;
    let id = serde_json::to_value(campaign.campaign_id)?;
    let pin = serde_json::to_value(&campaign.pin.package)?;
    let readiness = rows
        .iter()
        .find(|row| {
            row.payload["schema"] == "crypto.v3.package_readiness.v1"
                && row.payload["card_id"] == card
                && row.payload["readiness"]["approval"]["status"] == "PASSED"
        })
        .ok_or("actual common approval receipt for filled card")?;
    assert_eq!(readiness.payload["package"], pin);
    for gate in ["compatibility", "programs", "inputs", "approval"] {
        assert_eq!(
            readiness.payload["readiness"][gate]["status"], "PASSED",
            "{gate}: {readiness:?}"
        );
    }
    assert_eq!(
        readiness.payload["readiness"]["research"]["economic_status"],
        "UNMEASURED"
    );
    assert_eq!(
        readiness.payload["readiness"]["research"]["promoted"],
        false
    );
    let fill = rows
        .iter()
        .find(|row| {
            row.kind == K::FillObserved
                && row.payload["campaign_id"] == id
                && row.payload["reduce"] == false
        })
        .ok_or("actual native stage fill")?;
    let posted = rows
        .iter()
        .find(|row| {
            row.kind == K::ShadowOrderCreated
                && row.payload["intent_hash"] == fill.payload["intent_hash"]
        })
        .ok_or("original shared shadow order")?;
    assert_eq!(posted.payload["campaign_id"], id);
    assert_eq!(posted.payload["card_id"], card);
    assert_eq!(posted.payload["package"], pin);
    assert_eq!(posted.payload["recipe"]["recipe_id"], case.owner);
    assert_eq!(posted.payload["reduce_only"], false);
    assert!(posted.available_at <= fill.available_at);
    assert_eq!(fill.payload["arm"], "TRADE_THROUGH");
    assert_eq!(
        fill.payload["accounting"]["pin"],
        serde_json::to_value(&campaign.pin)?
    );
    assert!(rows.iter().any(|row| row.kind == K::CapitalReserved
        && row.payload["campaign_id"] == id
        && row.available_at <= posted.available_at
        && row.payload["qty_e8"].as_i64().is_some_and(|qty| qty > 0)));
    let stage: EntryStage = serde_json::from_value(posted.payload["stage"].clone())?;
    assert!(campaign.stages_filled.contains(&stage));
    assert!(
        rows.iter()
            .any(|row| row.payload["schema"] == "crypto.v3.package_entry.v1"
                && row.payload["card_id"] == card
                && row.payload["recipe"] == case.owner
                && row.payload["stage"] == posted.payload["stage"])
    );
    Ok(())
}

fn verify_management_chain(
    rows: &[DurableTransition],
    campaign: &CampaignState,
    case: &Case,
) -> Fallible<()> {
    let id = serde_json::to_value(campaign.campaign_id)?;
    let pin = serde_json::to_value(&campaign.pin.package)?;
    let opened = campaign.opened_at.ok_or("actual first fill time")?;
    let management: Vec<_> = rows
        .iter()
        .filter(|row| {
            row.payload["schema"] == "crypto.v3.package_management.v3"
                && row.payload["campaign_id"] == id
                && row.available_at > opened
        })
        .collect();
    assert!(
        !management.is_empty(),
        "actual post-fill package management"
    );
    for row in management {
        assert_eq!(row.payload["package"], pin);
        assert_eq!(row.payload["recipe"]["recipe_id"], case.owner);
        assert!(row.payload["refusal"].is_null(), "{row:?}");
        assert!(!row.payload["axes"].is_null());
        if case.id == "MAJOR_REJECTION" {
            assert_eq!(
                row.payload["evaluation"]["permissions"]["pyramid_accept"],
                false
            );
        } else {
            assert_eq!(
                row.payload["evaluation"]["permissions"]["pyramid_pullback"],
                false
            );
        }
    }
    assert!(rows.iter().any(|row| row.kind == K::ManageIntent
        && row.payload["campaign_id"] == id
        && row.available_at > opened));
    assert!(
        rows.iter()
            .any(|row| row.kind == K::ProtectionArmed && row.payload["campaign_id"] == id)
    );
    let reductions: Vec<_> = rows
        .iter()
        .filter(|row| {
            row.kind == K::FillObserved
                && row.payload["campaign_id"] == id
                && row.payload["reduce"] == true
        })
        .collect();
    assert!(
        !reductions.is_empty(),
        "shared manager/protection path must reach a native reduction"
    );
    for row in reductions {
        assert_eq!(
            row.payload["accounting"]["pin"],
            serde_json::to_value(&campaign.pin)?
        );
    }
    Ok(())
}
