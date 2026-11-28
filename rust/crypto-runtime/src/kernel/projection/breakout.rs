//! TERDIEN V3 breakout lane rows (`kernel::breakout`, axis `breakout`): each symbol's waiting
//! order or open position, the closed trades the decision state keeps, and one SUMMARY row.
use super::*;
use crate::kernel::breakout as lane;
use crypto_campaign::breakout::engine::Phase;
use crypto_domain::num::{Money, Px};

fn e8(x: f64) -> Result<String, ReadModelError> {
    lane::px(x).map(|p| p.0.to_string()).map_err(refuse)
}

fn points(points: &[(Ts, Px)]) -> String {
    let rows: Vec<[i64; 2]> = points.iter().map(|(t, p)| [t.0, p.0]).collect();
    serde_json::to_string(&rows).unwrap_or_else(|_| "[]".into())
}

impl Kernel<'_> {
    pub(super) fn append_breakout_projection(&self, rows: &mut Rows) -> Result<(), ReadModelError> {
        let Some(book) = self.state.breakout.as_ref() else {
            return Ok(());
        };
        for (symbol, l) in &book.lanes {
            let sym = symbol.code();
            match &l.phase {
                Phase::Armed(o) => append(
                    rows,
                    "breakout",
                    json!({"key":o.id,"kind":"ORDER","status":"PENDING","symbol":sym,"id":o.id,"t_box_us":o.t_box,"box_t0_us":o.box_t0,
                        "box_hi_e8":e8(o.box_hi.0)?,"box_lo_e8":e8(o.box_lo.0)?,"trigger_e8":e8(o.trigger.0)?,"cancel_e8":e8(o.cancel.0)?,
                        "stop_e8":e8(o.stop0.0)?,"risk_e8":lane::rate(o.risk.0).0.to_string(),"btc_t1":i64::from(o.btc_t1),"t_expire_us":o.t_expire}),
                )?,
                Phase::Open(p) => {
                    let legs = book.open.get(symbol);
                    let mark = lane::px(p.mark.1.0).map_err(refuse)?;
                    let mut net = Money(0);
                    let mut qty = 0_i64;
                    let mut entry = None;
                    let mut adds = Vec::new();
                    if let Some(legs) = legs {
                        for (i, &(t, fill, q)) in legs.legs.iter().enumerate() {
                            let leg = Money::notional(mark, q)
                                .checked_sub(Money::notional(fill, q))
                                .map_err(refuse)?;
                            net = net.checked_add(leg).map_err(refuse)?;
                            if i == 0 {
                                qty = q.0;
                                entry = Some(fill);
                            } else {
                                adds.push((t, fill));
                            }
                        }
                        net = net.checked_sub(legs.fees).map_err(refuse)?;
                    }
                    let path: Vec<(Ts, Px)> = p
                        .path
                        .iter()
                        .filter_map(|&(t, v)| lane::px(v.0).ok().map(|v| (Ts(t), v)))
                        .collect();
                    append(
                        rows,
                        "breakout",
                        json!({"key":p.order.id,"kind":"OPEN","status":"OPEN","symbol":sym,"id":p.order.id,"t_box_us":p.order.t_box,"box_t0_us":p.order.box_t0,
                            "box_hi_e8":e8(p.order.box_hi.0)?,"box_lo_e8":e8(p.order.box_lo.0)?,"trigger_e8":e8(p.order.trigger.0)?,"stop_e8":e8(p.stop.0)?,
                            "line_e8":e8(p.sl.0)?,"entry_e8":entry.map(|v| v.0.to_string()),"mark_e8":mark.0.to_string(),"adds":p.adds.len() as u64,
                            "qty_e8":qty.to_string(),"risk_money_e16":legs.map(|l| l.risk_money.0.to_string()),"fees_e16":legs.map(|l| l.fees.0.to_string()),
                            "r_e8":legs.map(|l| lane::r_e8(net, l.risk_money).to_string()),"risk_e8":lane::rate(p.order.risk.0).0.to_string(),
                            "btc_t1":i64::from(p.order.btc_t1),"t_fill_us":p.t_fill,"breakeven":p.breakeven,"path":points(&path),"add_points":points(&adds)}),
                    )?;
                }
                Phase::Idle => {}
            }
        }
        let (mut n, mut wins, mut sum, mut sum2) = (0_u64, 0_u64, 0.0_f64, 0.0_f64);
        for c in &book.closed {
            append(
                rows,
                "breakout",
                json!({"key":c.id,"kind":"CLOSED","status":format!("{:?}",c.why).to_uppercase(),"symbol":c.symbol.code(),"id":c.id,"t_box_us":c.t_box.0,
                    "box_t0_us":c.box_t0.0,"box_hi_e8":c.box_hi.0.to_string(),"box_lo_e8":c.box_lo.0.to_string(),"trigger_e8":c.trigger.0.to_string(),
                    "stop_e8":c.stop.0.to_string(),"entry_e8":c.entry.0.to_string(),"exit_e8":c.exit.0.to_string(),"why":format!("{:?}",c.why),
                    "adds":u64::from(c.adds),"qty_e8":c.qty.0.to_string(),"realized_e16":c.realized.0.to_string(),"fees_e16":c.fees.0.to_string(),
                    "risk_money_e16":c.risk_money.0.to_string(),"r_e8":c.r_e8.to_string(),"research_r_e8":c.research_r_e8.to_string(),
                    "risk_e8":c.risk.0.to_string(),"btc_t1":i64::from(c.btc_t1),"t_fill_us":c.t_fill.0,"t_exit_us":c.t_exit.0,
                    "path":points(&c.path),"add_points":points(&c.add_points)}),
            )?;
            let r = c.r_e8 as f64 / 1e8;
            n += 1;
            wins += u64::from(c.r_e8 > 0);
            sum += r;
            sum2 += r * r;
        }
        let avg = (n > 0).then(|| sum / n as f64);
        let t = if n > 2 {
            let nf = n as f64;
            let var = (sum2 - sum * sum / nf) / (nf - 1.0);
            (var > 0.0).then(|| sum / nf / var.sqrt() * nf.sqrt())
        } else {
            None
        };
        let equity = self
            .config
            .policies
            .risk
            .shadow_equity_init
            .checked_add(self.state.realized_closed)
            .and_then(|m| m.checked_sub(self.state.fees_closed))
            .and_then(|m| m.checked_sub(self.state.funding_closed))
            .map_err(refuse)?;
        append(
            rows,
            "breakout",
            json!({"key":"summary","kind":"SUMMARY","status":"CLOSED_SINCE_START","started_at_us":book.started_at.0,"trades":n,"wins":wins,
                "avg_r_e8":avg.map(|v| ((v * 1e8).round() as i64).to_string()),"t_stat_e8":t.map(|v| ((v * 1e8).round() as i64).to_string()),
                "equity_e16":equity.0.to_string()}),
        )
    }
}
