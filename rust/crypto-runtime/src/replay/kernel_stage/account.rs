//! The account path of one standalone run (`super` module docs): the last confirmed 1m close of
//! the symbol as the mark, the fills and closures the kernel chained, and the account at every KST
//! midnight read from the kernel's decision state — nothing here decides; it only reads.
//!
//! Decisions (canon silent):
//! - **Mark** = the close of the last confirmed 1m bar of the symbol at or before the barrier
//!   (the S4 `LAST_1M` mark the kernel's protection and sizing read in replay, `kernel` module
//!   docs "Mark in replay"); PIT because the bar's `available_at` is its close.
//! - **Equity at mark** = `init + Σ realized − Σ fees − Σ funding + Σ unrealized(mark)` with the
//!   unrealized of both signs (the ladder marks the whole account); the kernel's own sizing
//!   snapshot keeps `min(0, unrealized)` (`kernel::campaign::entry` module docs) and is not the
//!   value written here.
//! - **Funding** = the closed campaigns' signed funding (`DecisionState::funding_closed`) plus
//!   `CampaignLedger::funding_paid` of the open ones — what `kernel::funding` booked (settled
//!   `funding_1m` rows PIT, the canon fallback where MISSING; the fallback settlements are counted
//!   on every line).
//! - **Ruin** = equity at mark ≤ 0 at any midnight, sticky (`DayLine::bankrupt`): the kernel has no
//!   liquidation engine, so this is the only bankruptcy signal; `MARGIN` closures are counted
//!   beside it.
//! - **Campaign trail** (diagnostic, read only): every chained transition that names a campaign
//!   (orders, fills, protection, management) is kept per campaign and written on its closed line
//!   with the entry card, so a closure can be explained without re-running the kernel.
use std::collections::BTreeMap;

use crypto_campaign::accounting::FundingBasis;
use crypto_domain::ids::CampaignId;
use crypto_domain::num::{E8, Money, NumError, Px, Qty, Ts};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::{Tf, civil_from_days};
use crypto_domain::transition::DurableTransitionKind;
use serde_json::Value;

use super::lines::{CAMPAIGN_SCHEMA, CampaignLine, DAY_SCHEMA, DayLine};
use crate::chain::DurableTransition;
use crate::kernel::EventPayload;
use crate::kernel::state::DecisionState;
use crate::replay::ReplayError;
use crate::replay::kernel_run::TapeStep;

pub const US_PER_MINUTE: i64 = 60_000_000;
pub const US_PER_DAY: i64 = 86_400_000_000;
/// KST = UTC+9: a KST calendar day begins at 15:00:00Z of the previous UTC date.
pub const KST_OFFSET_US: i64 = 9 * 3_600_000_000;

fn refuse(detail: impl ToString) -> ReplayError {
    ReplayError::Campaign(detail.to_string())
}

fn money_error(error: NumError) -> ReplayError {
    refuse(format!("account path: {error}"))
}

/// `at` is a KST midnight.
pub fn is_kst_midnight(at: Ts) -> bool {
    (at.0 + KST_OFFSET_US).rem_euclid(US_PER_DAY) == 0
}

/// `YYYY-MM-DD` of the KST calendar day beginning at (or containing) `at`.
pub fn format_kst_date(at: Ts) -> Result<String, ReplayError> {
    let days = (at.0 + KST_OFFSET_US).div_euclid(US_PER_DAY);
    let (year, month, day) = civil_from_days(days)?;
    Ok(format!("{year:04}-{month:02}-{day:02}"))
}

/// `YYYY-MM-DDTHH:MMZ` of a minute-aligned UTC instant (run names).
pub fn format_utc_minute(at: Ts) -> Result<String, ReplayError> {
    let days = at.0.div_euclid(US_PER_DAY);
    let (year, month, day) = civil_from_days(days)?;
    let minute_of_day = at.0.rem_euclid(US_PER_DAY) / US_PER_MINUTE;
    Ok(format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}Z",
        minute_of_day / 60,
        minute_of_day % 60
    ))
}

/// The account read from a decision state at one instant.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AccountSnapshot {
    pub realized: Money,
    pub fees: Money,
    pub funding: Money,
    /// Funding settlements booked on the campaigns the state holds (every basis) and, of them,
    /// the fallback-assumed ones (`kernel::funding` module docs).
    pub funding_settlements: u64,
    pub funding_fallback_settlements: u64,
    pub unrealized: Option<Money>,
    pub open_qty: Qty,
    pub open_campaigns: u64,
    pub wallet: Money,
    pub equity: Option<Money>,
}

/// Shared account balances. Quantities remain in their own instrument units.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SharedAccountSnapshot {
    pub realized: Money,
    pub fees: Money,
    pub funding: Money,
    pub funding_settlements: u64,
    pub funding_fallback_settlements: u64,
    pub unrealized: Option<Money>,
    pub open_qty: BTreeMap<Symbol, Qty>,
    pub open_campaigns: u64,
    pub wallet: Money,
    pub equity: Option<Money>,
}

/// `(settlements, fallback settlements)` booked on every campaign `state` holds (closed campaigns
/// stay in the state, so the counts are cumulative over the run).
pub fn count_funding_settlements(state: &DecisionState) -> (u64, u64) {
    let entries = state
        .campaigns
        .values()
        .flat_map(|campaign| campaign.ledger.funding_entries().iter());
    entries.fold((0, 0), |(all, fallback), entry| {
        let assumed = u64::from(entry.basis == FundingBasis::FallbackAssumed);
        (all + 1, fallback + assumed)
    })
}

/// Reads the account of `state` at `mark` (module docs).
pub fn read_account(
    state: &DecisionState,
    init: Money,
    mark: Option<Px>,
) -> Result<AccountSnapshot, ReplayError> {
    let symbols = state
        .campaigns
        .values()
        .map(|c| (c.symbol, mark))
        .collect::<BTreeMap<_, _>>();
    if symbols.len() > 1 {
        return Err(refuse(
            "standalone account cannot mark multiple instruments with one price",
        ));
    }
    let shared = read_account_by_symbol(state, init, &symbols)?;
    Ok(AccountSnapshot {
        realized: shared.realized,
        fees: shared.fees,
        funding: shared.funding,
        funding_settlements: shared.funding_settlements,
        funding_fallback_settlements: shared.funding_fallback_settlements,
        unrealized: shared.unrealized,
        open_qty: shared.open_qty.values().next().copied().unwrap_or(Qty(0)),
        open_campaigns: shared.open_campaigns,
        wallet: shared.wallet,
        equity: shared.equity,
    })
}

/// Read the same native balances using each campaign's original symbol and its PIT mark.
/// Any missing mark for nonzero inventory makes account equity unknown, never zero or flat.
pub fn read_account_by_symbol(
    state: &DecisionState,
    init: Money,
    marks: &BTreeMap<Symbol, Option<Px>>,
) -> Result<SharedAccountSnapshot, ReplayError> {
    let add = |a: Money, b: Money| a.checked_add(b).map_err(money_error);
    let sub = |a: Money, b: Money| a.checked_sub(b).map_err(money_error);
    let mut realized = state.realized_closed;
    let mut fees = state.fees_closed;
    let mut funding = state.funding_closed;
    let mut unrealized = Some(Money(0));
    let mut open_qty = BTreeMap::<Symbol, Qty>::new();
    let mut open_campaigns = 0u64;
    let (funding_settlements, funding_fallback_settlements) = count_funding_settlements(state);
    for campaign in state.campaigns.values() {
        if campaign.is_open() {
            open_campaigns += 1;
            realized = add(realized, campaign.ledger.realized().map_err(money_error)?)?;
            fees = add(fees, campaign.ledger.fees_paid())?;
            funding = add(
                funding,
                campaign.ledger.funding_paid().map_err(money_error)?,
            )?;
        }
        let inventory = campaign.inventory();
        if inventory.0 == 0 {
            continue;
        }
        let quantity = open_qty.entry(campaign.symbol).or_insert(Qty(0));
        quantity.0 = match campaign.side {
            Side::Long => quantity.0.checked_add(inventory.0),
            Side::Short => quantity.0.checked_sub(inventory.0),
        }
        .ok_or_else(|| refuse("account path: open quantity overflow"))?;
        unrealized = match (unrealized, marks.get(&campaign.symbol).copied().flatten()) {
            (Some(sum), Some(mark)) => Some(add(
                sum,
                campaign
                    .ledger
                    .unrealized(mark)
                    .map_err(|e| refuse(format!("account path: {e}")))?,
            )?),
            _ => None,
        };
    }
    let wallet = sub(sub(add(init, realized)?, fees)?, funding)?;
    let equity = match unrealized {
        Some(value) => Some(add(wallet, value)?),
        None => None,
    };
    Ok(SharedAccountSnapshot {
        realized,
        fees,
        funding,
        funding_settlements,
        funding_fallback_settlements,
        unrealized,
        open_qty,
        open_campaigns,
        wallet,
        equity,
    })
}

/// The running account path of one run (module docs).
pub struct AccountPath {
    symbol: Symbol,
    run_name: String,
    equity_init: Money,
    /// `(close_time, close)` of the last confirmed 1m bar of the symbol.
    last_mark: Option<(Ts, Px)>,
    pub fills: u64,
    pub pyramids_posted: u64,
    pub pyramids_filled: u64,
    pub turnover: Money,
    pub campaigns_closed: u64,
    pub campaigns_filled: u64,
    pub margin_exits: u64,
    pub days: u64,
    pub bankrupt: bool,
    /// Campaign trail rows by `campaign_id` (module docs), drained on the closed line.
    trails: BTreeMap<String, Vec<Value>>,
}

/// Transitions kept on a campaign trail (module docs).
fn is_trail_kind(kind: DurableTransitionKind) -> bool {
    matches!(
        kind,
        DurableTransitionKind::OrderIntent
            | DurableTransitionKind::ShadowOrderCreated
            | DurableTransitionKind::ShadowOrderCanceled
            | DurableTransitionKind::FillObserved
            | DurableTransitionKind::ProtectionArmed
            | DurableTransitionKind::ProtectionMoved
            | DurableTransitionKind::ProtectionTriggered
            | DurableTransitionKind::ManageIntent
    )
}

impl AccountPath {
    pub fn new(symbol: Symbol, run_name: String, equity_init: Money) -> AccountPath {
        AccountPath {
            symbol,
            run_name,
            equity_init,
            last_mark: None,
            fills: 0,
            pyramids_posted: 0,
            pyramids_filled: 0,
            turnover: Money(0),
            campaigns_closed: 0,
            campaigns_filled: 0,
            margin_exits: 0,
            days: 0,
            bankrupt: false,
            trails: BTreeMap::new(),
        }
    }

    pub fn mark(&self) -> Option<Px> {
        self.last_mark.map(|(_, px)| px)
    }

    /// Reads one applied step: the mark from its 1m bars, the fills and closures it chained
    /// (`state` = the kernel's state after the step); returns the closed campaigns' lines.
    pub fn record_step(
        &mut self,
        step: &TapeStep,
        chained: &[DurableTransition],
        state: &DecisionState,
    ) -> Result<Vec<CampaignLine>, ReplayError> {
        self.record_marks(step)?;
        let mut lines = Vec::new();
        for transition in chained {
            self.record_trail(transition);
            match transition.kind {
                DurableTransitionKind::FillObserved => self.record_fill(&transition.payload)?,
                DurableTransitionKind::OrderIntent => {
                    if is_pyramid_layer(&transition.payload) {
                        self.pyramids_posted += 1;
                    }
                }
                DurableTransitionKind::CampaignClosed => {
                    lines.push(self.build_campaign_line(transition, state)?);
                }
                _ => {}
            }
        }
        Ok(lines)
    }

    fn record_trail(&mut self, transition: &DurableTransition) {
        if !is_trail_kind(transition.kind) {
            return;
        }
        let Some(id) = transition.payload["campaign_id"].as_str() else {
            return;
        };
        self.trails
            .entry(id.to_string())
            .or_default()
            .push(serde_json::json!({
                "kind": format!("{:?}", transition.kind),
                "at_us": transition.available_at.0,
                "payload": transition.payload,
            }));
    }

    fn record_marks(&mut self, step: &TapeStep) -> Result<(), ReplayError> {
        for payload in step.payloads.values() {
            let EventPayload::Bar(bar) = payload else {
                continue;
            };
            if bar.tf != Tf::M1 || bar.series_id.symbol != self.symbol {
                continue;
            }
            let close_time = bar.close_time()?;
            if self.last_mark.is_none_or(|(at, _)| close_time > at) {
                self.last_mark = Some((close_time, bar.close));
            }
        }
        Ok(())
    }

    fn record_fill(&mut self, payload: &Value) -> Result<(), ReplayError> {
        let qty = read_i64(payload, "qty_e8")?;
        let px = read_i64(payload, "px_e8")?;
        self.fills += 1;
        if is_pyramid_layer(payload) {
            self.pyramids_filled += 1;
        }
        let notional = Money::notional(Px(px), Qty(qty.abs()));
        self.turnover = self.turnover.checked_add(notional).map_err(money_error)?;
        Ok(())
    }

    fn build_campaign_line(
        &mut self,
        transition: &DurableTransition,
        state: &DecisionState,
    ) -> Result<CampaignLine, ReplayError> {
        let payload = &transition.payload;
        let campaign_id: CampaignId = serde_json::from_value(payload["campaign_id"].clone())?;
        let campaign = state.campaigns.get(&campaign_id);
        let opened_at = campaign.and_then(|c| c.opened_at).map(|at| at.0);
        let funding = Money(read_i128(payload, "funding_e16")?);
        let (funding_settlements, funding_fallback_settlements) = campaign
            .map(|c| {
                let entries = c.ledger.funding_entries();
                let fallback = entries
                    .iter()
                    .filter(|e| e.basis == FundingBasis::FallbackAssumed)
                    .count();
                (entries.len() as u64, fallback as u64)
            })
            .unwrap_or((0, 0));
        let realized = Money(read_i128(payload, "realized_e16")?);
        let fees = Money(read_i128(payload, "fees_e16")?);
        let r0_plan = read_i128(payload, "r0_plan_e16")?;
        let net = realized
            .checked_sub(fees)
            .and_then(|m| m.checked_sub(funding))
            .map_err(money_error)?;
        let r_plan_e8 = (r0_plan > 0)
            .then(|| {
                net.0
                    .checked_mul(i128::from(E8))
                    .map(|scaled| scaled / r0_plan)
            })
            .flatten()
            .and_then(|ratio| i64::try_from(ratio).ok());
        self.campaigns_closed += 1;
        if opened_at.is_some() {
            self.campaigns_filled += 1;
        }
        if payload["exit"] == "MARGIN" {
            self.margin_exits += 1;
        }
        Ok(CampaignLine {
            schema: CAMPAIGN_SCHEMA,
            run_name: self.run_name.clone(),
            symbol: self.symbol.code().to_string(),
            campaign_id: payload["campaign_id"].clone(),
            side: payload["side"].clone(),
            stf: payload["stf"].clone(),
            alignment: payload["alignment"].clone(),
            rank: payload["rank"].clone(),
            opened_at_us: opened_at,
            closed_at_us: transition.available_at.0,
            exit: payload["exit"].clone(),
            realized_e16: realized.0.to_string(),
            fees_e16: fees.0.to_string(),
            funding_e16: funding.0.to_string(),
            funding_settlements,
            funding_fallback_settlements,
            net_e16: net.0.to_string(),
            r0_plan_e16: r0_plan.to_string(),
            r_plan_e8,
            filled: opened_at.is_some(),
            pyramid_layers: campaign.map_or(0, |c| u64::from(c.budget.adds_filled())),
            stages_filled: campaign
                .map(|c| serde_json::to_value(&c.stages_filled))
                .transpose()?,
            card: campaign
                .map(|c| serde_json::to_value(&c.card))
                .transpose()?,
            trail: payload["campaign_id"]
                .as_str()
                .and_then(|id| self.trails.remove(id))
                .unwrap_or_default(),
        })
    }

    /// The account at `at` (a KST midnight) after `steps_done` steps (module docs).
    pub fn build_day_line(
        &mut self,
        state: &DecisionState,
        at: Ts,
        steps_done: u64,
    ) -> Result<DayLine, ReplayError> {
        let snapshot = read_account(state, self.equity_init, self.mark())?;
        if snapshot.equity.is_some_and(|equity| equity.0 <= 0) {
            self.bankrupt = true;
        }
        self.days += 1;
        Ok(DayLine {
            schema: DAY_SCHEMA,
            run_name: self.run_name.clone(),
            symbol: self.symbol.code().to_string(),
            kst_date: format_kst_date(at)?,
            at_us: at.0,
            steps_done,
            mark_e8: self.mark().map(|px| px.0),
            equity_e16: snapshot.equity.map(|m| m.0.to_string()),
            wallet_e16: snapshot.wallet.0.to_string(),
            realized_e16: snapshot.realized.0.to_string(),
            unrealized_e16: snapshot.unrealized.map(|m| m.0.to_string()),
            fees_e16: snapshot.fees.0.to_string(),
            funding_e16: snapshot.funding.0.to_string(),
            funding_settlements: snapshot.funding_settlements,
            funding_fallback_settlements: snapshot.funding_fallback_settlements,
            open_qty_e8: snapshot.open_qty.0,
            open_campaigns: snapshot.open_campaigns,
            bankrupt: self.bankrupt,
            margin_exits: self.margin_exits,
            fills: self.fills,
        })
    }

    /// The account at the window end (the summary's final equity, fees and funding).
    pub fn read_final(&self, state: &DecisionState) -> Result<AccountSnapshot, ReplayError> {
        read_account(state, self.equity_init, self.mark())
    }
}

/// The payload's `layer_kind` is a PYRAMID layer (`{"PYRAMID": n}`).
fn is_pyramid_layer(payload: &Value) -> bool {
    payload["layer_kind"]["PYRAMID"].is_number()
}

fn read_i64(payload: &Value, field: &str) -> Result<i64, ReplayError> {
    payload[field]
        .as_i64()
        .ok_or_else(|| refuse(format!("transition payload without integer `{field}`")))
}

fn read_i128(payload: &Value, field: &str) -> Result<i128, ReplayError> {
    payload[field]
        .as_str()
        .and_then(|text| text.parse::<i128>().ok())
        .ok_or_else(|| refuse(format!("transition payload without decimal `{field}`")))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 2026-08-20T15:00:00Z = KST 2026-08-21 00:00.
    const AUG_20_2026_15Z: i64 = 1_787_238_000_000_000;

    #[test]
    fn kst_midnight_is_15z() -> Result<(), ReplayError> {
        assert!(is_kst_midnight(Ts(AUG_20_2026_15Z)));
        assert!(!is_kst_midnight(Ts(AUG_20_2026_15Z - US_PER_MINUTE)));
        assert!(!is_kst_midnight(Ts(
            AUG_20_2026_15Z - 15 * 60 * US_PER_MINUTE
        )));
        assert_eq!(format_kst_date(Ts(AUG_20_2026_15Z))?, "2026-08-21");
        assert_eq!(
            format_kst_date(Ts(AUG_20_2026_15Z - US_PER_MINUTE))?,
            "2026-08-20"
        );
        assert_eq!(format_utc_minute(Ts(AUG_20_2026_15Z))?, "2026-08-20T15:00Z");
        Ok(())
    }

    #[test]
    fn genesis_account_is_the_initial_equity() -> Result<(), ReplayError> {
        let state = DecisionState::genesis(Ts(0));
        let init = Money(10_000 * i128::from(E8) * i128::from(E8));
        let snapshot = read_account(&state, init, None)?;
        assert_eq!(snapshot.equity, Some(init));
        assert_eq!(snapshot.wallet, init);
        assert_eq!(snapshot.open_qty, Qty(0));
        Ok(())
    }
}
