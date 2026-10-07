use crypto_campaign::accounting::{CampaignLedger, FillPosting, FillTarget, LedgerFill, Liquidity};
use crypto_campaign::reservation::{CampaignBudget, LegReservation, PyramidFacts, PyramidLeg};
use crypto_domain::authority::KillMode;
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields, Multipliers};
use crypto_domain::fingerprint::RunKey;
use crypto_domain::funding::{FundingBasis, FundingMark, FundingSource, FundingSourceFields};
use crypto_domain::ids::{CampaignId, Digest32, LayerId, ReservationId};
use crypto_domain::num::{CashFlow, Dur, E8, Money, Px, Qty, Rate, Ts, settle_cash_flow};
use crypto_domain::shadow::{FillArm, MarkSource, ProtectionStatus, ShadowFill, ShadowFillFields};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::trend::{Alignment, Maturity};
use crypto_scenario::cards::ScenarioPolicy;

pub type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
pub const CAMPAIGN: CampaignId = CampaignId(7);
pub fn money(units: i128) -> Money {
    Money(units * i128::from(E8).pow(2))
}
pub fn px(units: i64) -> Px {
    Px(units * E8)
}
pub fn qty(units: i64) -> Qty {
    Qty(units * E8)
}
pub fn at(minute: i64) -> Ts {
    Ts(minute * Dur::MINUTE.0)
}

pub fn post(
    ledger: &mut CampaignLedger,
    units: i64,
    price: i64,
    minute: i64,
    target: FillTarget,
) -> Fallible<FillPosting> {
    let liquidity = if matches!(target, FillTarget::Increase { .. }) {
        Liquidity::Maker
    } else {
        Liquidity::Taker
    };
    let fees = ScenarioPolicy::v3_initial().fees;
    let rate = if liquidity == Liquidity::Maker {
        fees.maker
    } else {
        fees.taker
    };
    let fill = ShadowFill::try_from(ShadowFillFields {
        intent_hash: Digest32([1; 32]),
        qty: qty(units),
        px: px(price),
        fee: settle_cash_flow(Money::notional(px(price), qty(units)), rate, CashFlow::Pay)?,
        arm: FillArm::TradeThrough,
        filled_at: at(minute),
        late: false,
    })?;
    Ok(ledger.record_fill(LedgerFill {
        fill: &fill,
        target,
        liquidity,
        decision_mid: Some(px(price - 1)),
    })?)
}

pub fn source() -> Fallible<FundingSource> {
    Ok(FundingSource::seal(FundingSourceFields {
        source_id: Digest32([0; 32]),
        run_key: RunKey(Digest32([9; 32])),
        symbol: Symbol::BTC,
        settlement_at: at(10),
        decided_at: at(11),
        rate: Rate(10_000),
        basis: FundingBasis::Observed,
        rate_available_at: Some(at(11)),
        rate_interval: Dur::HOUR,
        mark: Some(FundingMark {
            minute_open: at(9),
            source: MarkSource::Last1m,
            open: px(110),
            high: px(110),
            low: px(110),
            px: px(110),
            official_received_at: None,
        }),
    })?)
}

pub fn request(layer: u64, share: Rate) -> Fallible<CapitalRequest> {
    Ok(CapitalRequest::try_from(CapitalRequestFields {
        campaign_id: CAMPAIGN,
        layer_id: LayerId(layer),
        symbol: Symbol::BTC,
        side: Side::Long,
        risk_fraction: Rate(1_000_000),
        multipliers: Multipliers {
            alignment: Rate(E8),
            rank: Rate(E8),
        },
        stage_fraction: share,
        limit_px: px(100),
        emergency_px: px(95),
        intent_hash: Digest32([u8::try_from(layer)?; 32]),
        requested_at: at(0),
    })?)
}

pub fn leg(id: u64, units: i64) -> LegReservation {
    LegReservation {
        reservation_id: ReservationId(id),
        layer_id: LayerId(id),
        qty: qty(units),
        u_px: px(1),
        leg_cost: Money(0),
    }
}

pub fn winner(continuation: u8) -> PyramidFacts {
    PyramidFacts {
        alignment: Alignment::With,
        promoted: false,
        r_e_pnl: money(30),
        maturity: Maturity::Mid,
        target_provisional: false,
        room_passes: true,
        in_event_window: false,
        protection: ProtectionStatus::Protected,
        authority: KillMode::Clear,
        htf_reversal_latch: false,
        continuation: Digest32([continuation; 32]),
    }
}

pub fn add(id: u64, units: i64) -> PyramidLeg {
    PyramidLeg {
        leg: leg(id, units),
        funding: Money(0),
        campaign_loss_after: money(60),
    }
}

pub fn fill_budget(budget: &mut CampaignBudget, id: u64, units: i64) -> Fallible<()> {
    budget.record_fill(ReservationId(id), qty(units), px(1))?;
    Ok(())
}
