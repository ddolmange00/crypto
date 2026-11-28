//! One symbol's breakout state machine, one closed 1m bar at a time (research `compute` ·
//! `arm_breakout` · `walk_live` of `scripts/ops/crypto_breakout_v3.py`, same order and formulas).
//!
//! Per minute: a 4H bar left open by a gap closes first, then the minute is judged against the
//! phase (armed order or open position), then the minute itself is aggregated — when it is the
//! last minute of a 4H bucket the bar closes and may arm the next order, judged from the next
//! minute on. Phases are exclusive: one order or one position per symbol; a new box is armed only
//! at a 4H close at or after `busy_until` (the minute after the previous resolution).
//!
//! Stored prices are [`Fx`] (bit-exact checkpoint form); events carry plain f64.

use serde::{Deserialize, Serialize};

use super::bars::{Aggregator, Bar1m, BtcT1, ClosedBar, Fx, H4_US, MIN_US, RollingBox, SwingLow, WilderAtr};
use super::policy::BreakoutPolicy;

/// A stop-buy waiting above the box.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ArmedOrder {
    pub id: String,
    /// Close of the 4H bar that set the box.
    pub t_box: i64,
    /// Open time of the box's first 4H bar.
    pub box_t0: i64,
    pub box_hi: Fx,
    pub box_lo: Fx,
    pub atr: Fx,
    pub trigger: Fx,
    pub cancel: Fx,
    pub stop0: Fx,
    pub btc_t1: i8,
    /// 1R as a fraction of equity.
    pub risk: Fx,
    pub t_expire: i64,
    /// Minutes still to judge (counted per received minute, as the research index window).
    pub minutes_left: u32,
}

/// An open long.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct OpenPosition {
    pub order: ArmedOrder,
    pub t_fill: i64,
    pub entry: Fx,
    pub stop: Fx,
    /// Current protective line.
    pub sl: Fx,
    pub breakeven: bool,
    /// `(minute open time, price)` of each 0.5× add.
    pub adds: Vec<(i64, Fx)>,
    pub swing_ref: Fx,
    /// Minutes judged after the fill minute.
    pub minutes_after: u32,
    /// `(minute open time, line)` of every line change, starting with the opening stop.
    pub path: Vec<(i64, Fx)>,
    /// `(close time, close)` of the last judged minute.
    pub mark: (i64, Fx),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ExitWhy {
    /// Initial stop (before breakeven).
    Stop,
    Breakeven,
    Trail,
    /// Hold limit reached, out at the minute's close.
    Expiry,
    /// Authority KILL_FLATTEN (kernel only).
    Flatten,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ClosedTrade {
    pub position: OpenPosition,
    /// Close time of the exit minute (`t + 1m`).
    pub t_exit: i64,
    /// The rule's exit price (the stop line, or the close at expiry); the kernel books its own.
    pub exit_px: f64,
    pub why: ExitWhy,
    /// R with the research cost constants (parity reference; the kernel books its own costs).
    pub research_r: f64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum LineReason {
    Breakeven,
    Trail,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub enum BreakoutEvent {
    Armed(ArmedOrder),
    /// The box low broke first (or both sides in the same minute), or entries were blocked.
    Cancelled { id: String, t: i64 },
    Expired { id: String, t: i64 },
    /// `t` = the fill minute's open time; `px` = the trigger; `stop` = the opening line; `risk` =
    /// 1R as a fraction of equity (a same-minute stop follows in the same minute).
    Filled { id: String, t: i64, px: f64, stop: f64, risk: f64 },
    StopMoved { id: String, t: i64, line: f64, reason: LineReason },
    /// `px` = the minute's close.
    Added { id: String, t: i64, px: f64 },
    Closed(Box<ClosedTrade>),
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub enum Phase {
    Idle,
    Armed(ArmedOrder),
    Open(OpenPosition),
}

/// One symbol's lane.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SymbolBreakout {
    pub symbol: String,
    agg4: Aggregator,
    atr: WilderAtr,
    boxes: RollingBox,
    swing: SwingLow,
    /// ATR of the last closed 4H bar (NaN before the first).
    pub at4: Fx,
    /// 4H bars closed so far.
    pub bars4: u64,
    pub busy_until: i64,
    pub phase: Phase,
}

fn research_r(p: &OpenPosition, x: f64, cost: f64, policy: &BreakoutPolicy) -> f64 {
    let e = p.entry.0;
    let rr = (e - p.stop.0) / e;
    let mut g = (x - e) / e - cost;
    for &(_, ap) in &p.adds {
        g += policy.add_w * ((x - ap.0) / ap.0 - policy.cost_add);
    }
    g / rr
}

impl SymbolBreakout {
    pub fn new(symbol: &str, policy: &BreakoutPolicy) -> SymbolBreakout {
        SymbolBreakout {
            symbol: symbol.to_string(),
            agg4: Aggregator::new(H4_US),
            atr: WilderAtr::new(policy.atr_n),
            boxes: RollingBox::new(policy.box_n),
            swing: SwingLow::new(policy.swing_k),
            at4: Fx(f64::NAN),
            bars4: 0,
            busy_until: i64::MIN,
            phase: Phase::Idle,
        }
    }

    /// A closed 4H bar from history (kernel priming): indicators only, never arms.
    pub fn prime_h4(&mut self, b: &ClosedBar) {
        self.at4 = Fx(self.atr.update(b));
        self.boxes.update(b);
        self.swing.update(b);
        self.bars4 += 1;
    }

    pub fn is_idle(&self) -> bool {
        matches!(self.phase, Phase::Idle)
    }

    /// Latest confirmed 4H swing low (`−∞` before the first).
    pub fn sw4(&self) -> f64 {
        self.swing.last.0
    }

    /// One closed 1m bar; `btc` must already hold this minute's BTC bar. With `entries` false
    /// (authority blocks new risk) a waiting order is withdrawn and no box arms; an open position
    /// keeps its management.
    pub fn on_minute(&mut self, m: &Bar1m, btc: &BtcT1, entries: bool, policy: &BreakoutPolicy, out: &mut Vec<BreakoutEvent>) {
        if let Some(b) = self.agg4.close_before(m.t) {
            self.on_4h(&b, btc, entries, policy, out);
        }
        if !entries {
            self.withdraw(m.t, out);
        }
        self.judge(m, policy, out);
        if let Some(b) = self.agg4.push(m) {
            self.on_4h(&b, btc, entries, policy, out);
        }
    }

    fn on_4h(&mut self, b: &ClosedBar, btc: &BtcT1, entries: bool, policy: &BreakoutPolicy, out: &mut Vec<BreakoutEvent>) {
        let a = self.atr.update(b);
        self.at4 = Fx(a);
        self.boxes.update(b);
        self.swing.update(b);
        let i = self.bars4;
        self.bars4 += 1;
        if !entries
            || !matches!(self.phase, Phase::Idle)
            || i < (policy.box_n as u64) + 1
            || b.ct < policy.anchor_us
            || b.ct < self.busy_until
            || a.is_nan()
            || a <= 0.0
        {
            return;
        }
        let Some((hi, lo)) = self.boxes.read() else { return };
        let reg = btc.at(b.ct);
        let o = ArmedOrder {
            id: format!("BRK-{}-{}", self.symbol, b.ct),
            t_box: b.ct,
            box_t0: b.ct - (policy.box_n as i64) * H4_US,
            box_hi: Fx(hi),
            box_lo: Fx(lo),
            atr: Fx(a),
            trigger: Fx(hi + policy.trig_atr * a),
            cancel: Fx(lo - policy.trig_atr * a),
            stop0: Fx((hi + lo) / 2.0),
            btc_t1: reg,
            risk: Fx(if reg == -1 { policy.risk_btc_down } else { policy.risk }),
            t_expire: b.ct + i64::from(policy.arm_minutes) * MIN_US,
            minutes_left: policy.arm_minutes,
        };
        out.push(BreakoutEvent::Armed(o.clone()));
        self.phase = Phase::Armed(o);
    }

    fn judge(&mut self, m: &Bar1m, policy: &BreakoutPolicy, out: &mut Vec<BreakoutEvent>) {
        let phase = std::mem::replace(&mut self.phase, Phase::Idle);
        self.phase = match phase {
            Phase::Idle => Phase::Idle,
            Phase::Armed(o) => self.judge_armed(o, m, policy, out),
            Phase::Open(p) => self.judge_open(p, m, policy, out),
        };
    }

    fn judge_armed(&mut self, mut o: ArmedOrder, m: &Bar1m, policy: &BreakoutPolicy, out: &mut Vec<BreakoutEvent>) -> Phase {
        let up = m.h >= o.trigger.0;
        let dn = m.l <= o.cancel.0;
        if dn {
            self.busy_until = m.t + MIN_US;
            out.push(BreakoutEvent::Cancelled { id: o.id, t: m.t });
            return Phase::Idle;
        }
        if up {
            let entry = o.trigger;
            let stop = o.stop0;
            let p = OpenPosition {
                t_fill: m.t,
                entry,
                stop,
                sl: stop,
                breakeven: false,
                adds: Vec::new(),
                swing_ref: self.swing.last,
                minutes_after: 0,
                path: vec![(m.t, stop)],
                mark: (m.t + MIN_US, Fx(m.c)),
                order: o,
            };
            out.push(BreakoutEvent::Filled { id: p.order.id.clone(), t: m.t, px: entry.0, stop: stop.0, risk: p.order.risk.0 });
            if m.l <= stop.0 {
                // the fill minute only checks the opening stop
                return self.close(p, m.t, stop.0, ExitWhy::Stop, policy.cost_loss, policy, out);
            }
            return Phase::Open(p);
        }
        o.minutes_left = o.minutes_left.saturating_sub(1);
        if o.minutes_left == 0 {
            self.busy_until = m.t + MIN_US;
            out.push(BreakoutEvent::Expired { id: o.id, t: m.t });
            return Phase::Idle;
        }
        Phase::Armed(o)
    }

    fn judge_open(&mut self, mut p: OpenPosition, m: &Bar1m, policy: &BreakoutPolicy, out: &mut Vec<BreakoutEvent>) -> Phase {
        let e = p.entry.0;
        if m.l <= p.sl.0 {
            let sl = p.sl.0;
            let cost = if sl < e { policy.cost_loss } else { policy.cost_win };
            let why = if !p.breakeven {
                ExitWhy::Stop
            } else if ((sl - e) / e).abs() < 1e-9 {
                ExitWhy::Breakeven
            } else {
                ExitWhy::Trail
            };
            return self.close(p, m.t, sl, why, cost, policy, out);
        }
        let risk = e - p.stop.0;
        if !p.breakeven && m.h >= e + risk {
            p.breakeven = true;
            if e > p.sl.0 {
                p.sl = Fx(e);
                p.path.push((m.t, Fx(e)));
                out.push(BreakoutEvent::StopMoved { id: p.order.id.clone(), t: m.t, line: e, reason: LineReason::Breakeven });
            }
        }
        if p.breakeven {
            let sw = self.sw4();
            let ns = sw - policy.trail_atr * self.at4.0;
            if ns > p.sl.0 && ns < m.c {
                p.sl = Fx(ns);
                p.path.push((m.t, Fx(ns)));
                out.push(BreakoutEvent::StopMoved { id: p.order.id.clone(), t: m.t, line: ns, reason: LineReason::Trail });
            }
            if p.adds.len() < usize::from(policy.max_add) && sw > p.swing_ref.0 && sw > e {
                p.swing_ref = Fx(sw);
                p.adds.push((m.t, Fx(m.c)));
                out.push(BreakoutEvent::Added { id: p.order.id.clone(), t: m.t, px: m.c });
            }
        }
        p.minutes_after += 1;
        p.mark = (m.t + MIN_US, Fx(m.c));
        if p.minutes_after + 1 >= policy.hold_minutes {
            return self.close(p, m.t, m.c, ExitWhy::Expiry, policy.cost_win, policy, out);
        }
        Phase::Open(p)
    }

    #[allow(clippy::too_many_arguments)]
    fn close(
        &mut self,
        p: OpenPosition,
        t: i64,
        x: f64,
        why: ExitWhy,
        cost: f64,
        policy: &BreakoutPolicy,
        out: &mut Vec<BreakoutEvent>,
    ) -> Phase {
        self.busy_until = t + MIN_US;
        let r = research_r(&p, x, cost, policy);
        out.push(BreakoutEvent::Closed(Box::new(ClosedTrade { position: p, t_exit: t + MIN_US, exit_px: x, why, research_r: r })));
        Phase::Idle
    }

    /// Open position's R at its mark with the research win cost (desk mark-to-market).
    pub fn mark_r(&self, policy: &BreakoutPolicy) -> Option<f64> {
        match &self.phase {
            Phase::Open(p) => Some(research_r(p, p.mark.1.0, policy.cost_win, policy)),
            _ => None,
        }
    }

    /// Authority KILL_ENTRIES: a waiting order is withdrawn (no fill while entries are blocked).
    pub fn withdraw(&mut self, t: i64, out: &mut Vec<BreakoutEvent>) {
        match std::mem::replace(&mut self.phase, Phase::Idle) {
            Phase::Armed(o) => {
                self.busy_until = t + MIN_US;
                out.push(BreakoutEvent::Cancelled { id: o.id, t });
            }
            other => self.phase = other,
        }
    }

    /// Authority KILL_FLATTEN: the open position leaves at `px` (the kernel's exit price).
    pub fn flatten(&mut self, t: i64, px: f64, policy: &BreakoutPolicy, out: &mut Vec<BreakoutEvent>) {
        self.withdraw(t, out);
        if let Phase::Open(p) = std::mem::replace(&mut self.phase, Phase::Idle) {
            self.phase = self.close(p, t, px, ExitWhy::Flatten, policy.cost_win, policy, out);
        }
    }
}
