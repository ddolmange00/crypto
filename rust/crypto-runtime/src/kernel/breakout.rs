//! TERDIEN V3 breakout lane inside the kernel (session_20261026_entry_design_reset.md §40,
//! 정민님 2026-10-26 "ㄱ" · "구식문서는 무시해").
//!
//! The rule is `crypto_campaign::breakout` (parity-checked against the Python engine). This
//! module owns what the kernel adds around it, all inside the single decision step:
//! - **Input**: the step's confirmed 1m bars of BTC·ETH·SOL·XRP in open-time order, BTC first
//!   within a minute (BTC T1 reads BTC's bar of that minute). A bar at or before the last one fed
//!   is ignored (late revisions do not rewrite a lane).
//! - **Priming**: on the first step (or after restoring a checkpoint that has no lane), the 4H and
//!   1D bars the symbol's `BarBook` already closed before the step's first minute warm the
//!   indicators; each aggregator then starts at its next bucket boundary.
//! - **Authority**: new risk only in `CLEAR` — otherwise a waiting order is withdrawn and no box
//!   arms; `KILL_FLATTEN` closes an open position at the minute's close − slip. Exits and line
//!   moves are always allowed.
//! - **Fills and costs** (the kernel's shadow model, stricter than the research constants): taker
//!   fee `policies.fees.taker` on every leg; slip = 0.5 × the symbol's 1m Wilder ATR(14) (no spread
//!   history in replay). Entry = max(trigger, minute open) + slip, ceil to tick; a line exit =
//!   min(line, minute open) − slip, floor to tick; expiry / flatten = close − slip.
//! - **Size**: 1R money = equity × risk (2 %, 1 % when BTC T1 is down at the box close), equity =
//!   `shadow_equity_init` + closed realized − closed fees − closed funding; quantity = 1R money ÷
//!   (fill − box mid), floored to the instrument step; each add = half the first leg.
//! - **Booking**: a closed trade's realized PnL and fees join `realized_closed` / `fees_closed`.
//!   Funding is not booked on lane positions (gap, stated).
//! - **Ledger**: one `BreakoutLane` transition per rule event (integers only, §5-6).
use std::collections::{BTreeMap, VecDeque};

use serde::{Deserialize, Serialize};

use crypto_campaign::breakout::bars::{Bar1m, ClosedBar, D1_US, H4_US, MIN_US, WilderAtr};
use crypto_campaign::breakout::engine::{ExitWhy, LineReason, OpenPosition, SymbolBreakout};
use crypto_campaign::breakout::{BreakoutEvent, BreakoutPolicy, BtcT1};
use crypto_domain::authority::KillMode;
use crypto_domain::bar::Bar;
use crypto_domain::num::{Money, Px, Qty, Rate, Rounding, Ts, ceil_to_tick, floor_to_step, floor_to_tick};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::transition::DurableTransitionKind;

use super::event::StepInputs;
use super::state::DecisionState;
use super::symbol::SymbolLane;
use super::{KernelConfig, KernelError, StepWork};

pub const POLICY: BreakoutPolicy = BreakoutPolicy::INITIAL;
/// Lane symbols in rank order (BTC first).
pub const SYMBOLS: [Symbol; 4] = [Symbol::BTC, Symbol::ETH, Symbol::SOL, Symbol::XRP];
/// Closed trades kept in the decision state for the readmodel (older ones stay in the ledger).
const CLOSED_KEEP: usize = 512;

fn err(what: impl std::fmt::Display) -> KernelError {
    KernelError::Campaign(format!("breakout lane: {what}"))
}

fn f(px: Px) -> f64 {
    px.0 as f64 / 1e8
}

/// f64 → e8 price (round half away from zero); a non-finite value is refused.
pub(crate) fn px(x: f64) -> Result<Px, KernelError> {
    if !x.is_finite() {
        return Err(err(format!("non-finite price {x}")));
    }
    Ok(Px((x * 1e8).round() as i64))
}

pub(crate) fn rate(x: f64) -> Rate {
    Rate((x * 1e8).round() as i64)
}

fn bar1m(bar: &Bar) -> Bar1m {
    Bar1m { t: bar.open_time.0, o: f(bar.open), h: f(bar.high), l: f(bar.low), c: f(bar.close) }
}

fn closed(bar: &Bar, tf_us: i64) -> ClosedBar {
    ClosedBar { ct: bar.open_time.0 + tf_us, h: f(bar.high), l: f(bar.low), c: f(bar.close) }
}

/// Kernel legs of the open position (fill prices and quantities the shadow books).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Legs {
    pub id: String,
    pub risk_money: Money,
    pub stop: Px,
    /// `(fill minute, fill price, quantity)`, the first leg first.
    pub legs: Vec<(Ts, Px, Qty)>,
    pub fees: Money,
}

/// One closed lane trade (readmodel / desk; the ledger keeps every one).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ClosedRow {
    pub id: String,
    pub symbol: Symbol,
    pub t_box: Ts,
    pub t_fill: Ts,
    pub t_exit: Ts,
    pub entry: Px,
    pub stop: Px,
    pub exit: Px,
    pub why: ExitWhy,
    pub adds: u8,
    pub qty: Qty,
    pub realized: Money,
    pub fees: Money,
    pub risk_money: Money,
    /// Kernel R × 1e8 = (realized − fees) ÷ 1R money.
    pub r_e8: i64,
    /// The rule's R with the research constants × 1e8 (parity reference).
    pub research_r_e8: i64,
    pub box_t0: Ts,
    pub box_hi: Px,
    pub box_lo: Px,
    pub trigger: Px,
    pub risk: Rate,
    pub btc_t1: i8,
    /// `(minute, line)` of every protective line, the opening stop first.
    pub path: Vec<(Ts, Px)>,
    /// `(minute, fill)` of each add.
    pub add_points: Vec<(Ts, Px)>,
}

/// The lane's decision state (checkpointed with `DecisionState`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BreakoutBook {
    pub started_at: Ts,
    pub btc: BtcT1,
    pub lanes: BTreeMap<Symbol, SymbolBreakout>,
    /// Open time of the last 1m bar fed per symbol.
    pub last_minute: BTreeMap<Symbol, Ts>,
    /// Lanes feed their aggregator from this instant (the next 4H boundary after priming).
    pub feed_from: BTreeMap<Symbol, Ts>,
    pub atr1m: BTreeMap<Symbol, WilderAtr>,
    pub open: BTreeMap<Symbol, Legs>,
    pub closed: VecDeque<ClosedRow>,
}

fn next_boundary(t: i64, tf: i64) -> i64 {
    t.div_euclid(tf) * tf + if t.rem_euclid(tf) == 0 { 0 } else { tf }
}

impl BreakoutBook {
    /// Warm from the closed 4H / 1D bars each `BarBook` holds before `t0` (module docs).
    fn prime(lanes: &[SymbolLane<'_>], t0: BTreeMap<Symbol, Ts>, at: Ts) -> BreakoutBook {
        let mut book = BreakoutBook {
            started_at: at,
            btc: BtcT1::default(),
            lanes: BTreeMap::new(),
            last_minute: BTreeMap::new(),
            feed_from: BTreeMap::new(),
            atr1m: BTreeMap::new(),
            open: BTreeMap::new(),
            closed: VecDeque::new(),
        };
        for symbol in SYMBOLS {
            let start = t0.get(&symbol).copied().unwrap_or(at);
            let mut lane = SymbolBreakout::new(symbol.code(), &POLICY);
            if let Some(source) = lanes.iter().find(|l| l.symbol() == symbol) {
                let bars = source.bar_book();
                for b in bars.read_closed(Tf::H4, Ts(i64::MIN), start).unwrap_or_default() {
                    lane.prime_h4(&closed(b, H4_US));
                }
                if symbol == Symbol::BTC {
                    let h4 = bars.read_closed(Tf::H4, Ts(i64::MIN), start).unwrap_or_default();
                    let d1 = bars.read_closed(Tf::D1, Ts(i64::MIN), start).unwrap_or_default();
                    // close order, the daily bar before the 4H bar of the same close
                    let (mut i, mut j) = (0, 0);
                    while i < h4.len() || j < d1.len() {
                        let c4 = h4.get(i).map(|b| b.open_time.0 + H4_US);
                        let cd = d1.get(j).map(|b| b.open_time.0 + D1_US);
                        match (c4, cd) {
                            (Some(a), Some(d)) if d <= a => {
                                book.btc.prime_d1(&closed(&d1[j], D1_US));
                                j += 1;
                            }
                            (Some(_), _) => {
                                book.btc.prime_h4(&closed(&h4[i], H4_US));
                                i += 1;
                            }
                            (None, Some(_)) => {
                                book.btc.prime_d1(&closed(&d1[j], D1_US));
                                j += 1;
                            }
                            (None, None) => break,
                        }
                    }
                    book.btc.skip_h4_until = next_boundary(start.0, H4_US);
                    book.btc.skip_d1_until = next_boundary(start.0, D1_US);
                }
            }
            book.feed_from.insert(symbol, Ts(next_boundary(start.0, H4_US)));
            book.lanes.insert(symbol, lane);
            book.atr1m.insert(symbol, WilderAtr::new(14));
        }
        book
    }

    fn equity(state_realized: Money, fees: Money, funding: Money, config: &KernelConfig) -> Result<Money, KernelError> {
        config
            .policies
            .risk
            .shadow_equity_init
            .checked_add(state_realized)
            .and_then(|m| m.checked_sub(fees))
            .and_then(|m| m.checked_sub(funding))
            .map_err(err)
    }
}

#[derive(Serialize)]
struct LaneRow<'a> {
    symbol: Symbol,
    id: &'a str,
    event: &'static str,
    /// Open time of the minute the event belongs to.
    minute: Ts,
    #[serde(skip_serializing_if = "Option::is_none")]
    rule_px: Option<Px>,
    #[serde(skip_serializing_if = "Option::is_none")]
    fill_px: Option<Px>,
    #[serde(skip_serializing_if = "Option::is_none")]
    qty: Option<Qty>,
    #[serde(skip_serializing_if = "Option::is_none")]
    fee: Option<Money>,
    #[serde(skip_serializing_if = "Option::is_none")]
    realized: Option<Money>,
    #[serde(skip_serializing_if = "Option::is_none")]
    r_e8: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    research_r_e8: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    why: Option<ExitWhy>,
    #[serde(skip_serializing_if = "Option::is_none")]
    reason: Option<LineReason>,
    #[serde(skip_serializing_if = "Option::is_none")]
    order: Option<OrderRow>,
}

#[derive(Serialize)]
struct OrderRow {
    t_box: Ts,
    box_t0: Ts,
    box_hi: Px,
    box_lo: Px,
    trigger: Px,
    cancel: Px,
    stop: Px,
    atr: Px,
    btc_t1: i8,
    risk: Rate,
    t_expire: Ts,
}

impl<'a> LaneRow<'a> {
    fn new(symbol: Symbol, id: &'a str, event: &'static str, minute: i64) -> LaneRow<'a> {
        LaneRow {
            symbol,
            id,
            event,
            minute: Ts(minute),
            rule_px: None,
            fill_px: None,
            qty: None,
            fee: None,
            realized: None,
            r_e8: None,
            research_r_e8: None,
            why: None,
            reason: None,
            order: None,
        }
    }
}

struct Ctx<'c> {
    config: &'c KernelConfig,
    symbol: Symbol,
    minute: Bar1m,
    slip: f64,
    at: Ts,
}

impl Ctx<'_> {
    fn spec(&self) -> Result<&crypto_domain::instrument::InstrumentSpec, KernelError> {
        self.config.specs.get(&self.symbol).ok_or_else(|| err(format!("no instrument spec for {:?}", self.symbol)))
    }

    fn buy_px(&self, x: f64) -> Result<Px, KernelError> {
        ceil_to_tick(px(x + self.slip)?, self.spec()?.tick).map_err(err)
    }

    fn sell_px(&self, x: f64) -> Result<Px, KernelError> {
        floor_to_tick(px(x - self.slip)?, self.spec()?.tick).map_err(err)
    }

    fn fee(&self, fill: Px, qty: Qty) -> Result<Money, KernelError> {
        Money::notional(fill, qty).mul_rate(self.config.policies.fees.taker, Rounding::Ceil).map_err(err)
    }
}

/// `(realized, exit fees)` of every leg at `exit`.
fn settle(legs: &Legs, exit: Px, ctx: &Ctx<'_>) -> Result<(Money, Money), KernelError> {
    let mut realized = Money(0);
    let mut fees = Money(0);
    for &(_, fill, qty) in &legs.legs {
        let leg = Money::notional(exit, qty).checked_sub(Money::notional(fill, qty)).map_err(err)?;
        realized = realized.checked_add(leg).map_err(err)?;
        fees = fees.checked_add(ctx.fee(exit, qty)?).map_err(err)?;
    }
    Ok((realized, fees))
}

pub(crate) fn r_e8(net: Money, risk: Money) -> i64 {
    if risk.0 <= 0 {
        return 0;
    }
    i64::try_from(net.0.saturating_mul(100_000_000) / risk.0).unwrap_or(0)
}

/// Books one rule event: kernel fill, accounting and its ledger row.
fn record_event(
    state: &mut DecisionState,
    event: BreakoutEvent,
    ctx: &Ctx<'_>,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let symbol = ctx.symbol;
    let m = ctx.minute;
    let kind = DurableTransitionKind::BreakoutLane;
    match event {
        BreakoutEvent::Armed(o) => {
            let mut row = LaneRow::new(symbol, &o.id, "ARMED", m.t);
            row.rule_px = Some(px(o.trigger.0)?);
            row.order = Some(OrderRow {
                t_box: Ts(o.t_box),
                box_t0: Ts(o.box_t0),
                box_hi: px(o.box_hi.0)?,
                box_lo: px(o.box_lo.0)?,
                trigger: px(o.trigger.0)?,
                cancel: px(o.cancel.0)?,
                stop: px(o.stop0.0)?,
                atr: px(o.atr.0)?,
                btc_t1: o.btc_t1,
                risk: rate(o.risk.0),
                t_expire: Ts(o.t_expire),
            });
            work.push(kind, ctx.at, &row)
        }
        BreakoutEvent::Cancelled { id, t } => work.push(kind, ctx.at, &LaneRow::new(symbol, &id, "CANCELLED", t)),
        BreakoutEvent::Expired { id, t } => work.push(kind, ctx.at, &LaneRow::new(symbol, &id, "EXPIRED", t)),
        BreakoutEvent::Filled { id, t, px: trigger, stop, risk } => {
            if state.breakout.as_ref().is_some_and(|b| b.open.contains_key(&symbol)) {
                return Err(err(format!("{id}: fill with legs already open")));
            }
            let fill = ctx.buy_px(trigger.max(m.o))?;
            let equity = BreakoutBook::equity(state.realized_closed, state.fees_closed, state.funding_closed, ctx.config)?;
            let risk_money = equity.mul_rate(rate(risk), Rounding::Floor).map_err(err)?;
            let dist = fill.checked_sub(px(stop)?).map_err(err)?;
            if dist.0 <= 0 {
                return Err(err(format!("{id}: fill {fill:?} at or below the stop")));
            }
            let raw = Qty(i64::try_from(risk_money.0 / i128::from(dist.0)).unwrap_or(i64::MAX));
            let qty = floor_to_step(raw, ctx.spec()?.step).map_err(err)?;
            let fee = ctx.fee(fill, qty)?;
            let legs = Legs { id: id.clone(), risk_money, stop: px(stop)?, legs: vec![(Ts(t), fill, qty)], fees: fee };
            let mut row = LaneRow::new(symbol, &id, "FILLED", t);
            row.rule_px = Some(px(trigger)?);
            row.fill_px = Some(fill);
            row.qty = Some(qty);
            row.fee = Some(fee);
            if let Some(book) = state.breakout.as_mut() {
                book.open.insert(symbol, legs);
            }
            work.push(kind, ctx.at, &row)
        }
        BreakoutEvent::StopMoved { id, t, line, reason } => {
            let mut row = LaneRow::new(symbol, &id, "STOP_MOVED", t);
            row.rule_px = Some(px(line)?);
            row.reason = Some(reason);
            work.push(kind, ctx.at, &row)
        }
        BreakoutEvent::Added { id, t, px: close } => {
            let book = state.breakout.as_mut().ok_or_else(|| err("no book"))?;
            let legs = book.open.get_mut(&symbol).ok_or_else(|| err(format!("{id}: add without legs")))?;
            let base = legs.legs.first().map(|l| l.2).unwrap_or_default();
            let fill = ctx.buy_px(close)?;
            let qty = floor_to_step(Qty((base.0 as f64 * POLICY.add_w) as i64), ctx.spec()?.step).map_err(err)?;
            let fee = ctx.fee(fill, qty)?;
            legs.legs.push((Ts(t), fill, qty));
            legs.fees = legs.fees.checked_add(fee).map_err(err)?;
            let mut row = LaneRow::new(symbol, &id, "ADDED", t);
            row.rule_px = Some(px(close)?);
            row.fill_px = Some(fill);
            row.qty = Some(qty);
            row.fee = Some(fee);
            work.push(kind, ctx.at, &row)
        }
        BreakoutEvent::Closed(c) => {
            let book = state.breakout.as_mut().ok_or_else(|| err("no book"))?;
            let p: &OpenPosition = &c.position;
            let legs = book.open.remove(&symbol).ok_or_else(|| err(format!("{}: close without legs", p.order.id)))?;
            let exit = match c.why {
                ExitWhy::Stop | ExitWhy::Breakeven | ExitWhy::Trail => ctx.sell_px(c.exit_px.min(m.o))?,
                ExitWhy::Expiry | ExitWhy::Flatten => ctx.sell_px(m.c)?,
            };
            let (realized, exit_fees) = settle(&legs, exit, ctx)?;
            let fees = legs.fees.checked_add(exit_fees).map_err(err)?;
            let net = realized.checked_sub(fees).map_err(err)?;
            let r = r_e8(net, legs.risk_money);
            let research = (c.research_r * 1e8).round() as i64;
            let qty = legs.legs.first().map(|l| l.2).unwrap_or_default();
            let entry = legs.legs.first().map(|l| l.1).unwrap_or_default();
            let path = p.path.iter().map(|&(t, v)| Ok((Ts(t), px(v.0)?))).collect::<Result<Vec<_>, KernelError>>()?;
            let add_points = legs.legs.iter().skip(1).map(|&(t, fill, _)| (t, fill)).collect();
            book.closed.push_back(ClosedRow {
                id: p.order.id.clone(),
                symbol,
                t_box: Ts(p.order.t_box),
                t_fill: Ts(p.t_fill),
                t_exit: Ts(c.t_exit),
                entry,
                stop: legs.stop,
                exit,
                why: c.why,
                adds: u8::try_from(p.adds.len()).unwrap_or(u8::MAX),
                qty,
                realized,
                fees,
                risk_money: legs.risk_money,
                r_e8: r,
                research_r_e8: research,
                box_t0: Ts(p.order.box_t0),
                box_hi: px(p.order.box_hi.0)?,
                box_lo: px(p.order.box_lo.0)?,
                trigger: px(p.order.trigger.0)?,
                risk: rate(p.order.risk.0),
                btc_t1: p.order.btc_t1,
                path,
                add_points,
            });
            while book.closed.len() > CLOSED_KEEP {
                book.closed.pop_front();
            }
            state.realized_closed = state.realized_closed.checked_add(realized).map_err(err)?;
            state.fees_closed = state.fees_closed.checked_add(fees).map_err(err)?;
            let mut row = LaneRow::new(symbol, &p.order.id, "CLOSED", c.t_exit - MIN_US);
            row.rule_px = Some(px(c.exit_px)?);
            row.fill_px = Some(exit);
            row.fee = Some(exit_fees);
            row.realized = Some(realized);
            row.r_e8 = Some(r);
            row.research_r_e8 = Some(research);
            row.why = Some(c.why);
            work.push(kind, ctx.at, &row)
        }
    }
}

/// The breakout lane's share of one step (module docs).
pub(crate) fn apply_breakout(
    state: &mut DecisionState,
    lanes: &[SymbolLane<'_>],
    config: &KernelConfig,
    inputs: &StepInputs,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    // minute-major merge of the step's bars, BTC first within a minute
    let mut minutes: BTreeMap<i64, Vec<(Symbol, Bar1m)>> = BTreeMap::new();
    for symbol in SYMBOLS {
        for (_, bar) in inputs.bars.get(&symbol).map(Vec::as_slice).unwrap_or_default() {
            if bar.tf == Tf::M1 && bar.finalized {
                minutes.entry(bar.open_time.0).or_default().push((symbol, bar1m(bar)));
            }
        }
    }
    if minutes.is_empty() {
        return Ok(());
    }
    if state.breakout.is_none() {
        let mut t0 = BTreeMap::new();
        for rows in minutes.values() {
            for (symbol, m) in rows {
                t0.entry(*symbol).or_insert(Ts(m.t));
            }
        }
        state.breakout = Some(BreakoutBook::prime(lanes, t0, at));
    }
    let mode = state.authority.mode;
    for (t, rows) in minutes {
        for (symbol, m) in rows {
            let Some(book) = state.breakout.as_mut() else { return Err(err("no book")) };
            if book.last_minute.get(&symbol).is_some_and(|last| last.0 >= t) {
                continue;
            }
            book.last_minute.insert(symbol, Ts(t));
            if symbol == Symbol::BTC {
                book.btc.push(&m);
            }
            let atr = book.atr1m.entry(symbol).or_insert_with(|| WilderAtr::new(14));
            let a1 = atr.update(&ClosedBar { ct: t + MIN_US, h: m.h, l: m.l, c: m.c });
            if book.feed_from.get(&symbol).is_some_and(|from| t < from.0) {
                continue;
            }
            let btc = book.btc.clone();
            let lane = book.lanes.get_mut(&symbol).ok_or_else(|| err("no lane"))?;
            let mut events = Vec::new();
            lane.on_minute(&m, &btc, mode.allows_new_risk(), &POLICY, &mut events);
            if mode == KillMode::Flatten && !lane.is_idle() {
                lane.flatten(t, m.c, &POLICY, &mut events);
            }
            let ctx = Ctx { config, symbol, minute: m, slip: 0.5 * a1, at };
            for event in events {
                record_event(state, event, &ctx, work)?;
            }
        }
    }
    Ok(())
}
