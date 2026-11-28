//! Breakout lane ↔ `scripts/ops/crypto_breakout_v3.py` parity on the same 1m rows.
//!
//! The rows and the Python trades come from an export (`t,o,h,l,c` CSV per symbol + `trades.json`)
//! named by `BREAKOUT_PARITY_DIR`; without it the test is skipped. Criterion (session
//! 20261026 §40, fixed before the code): identical trade set and timing — id, fill minute, exit
//! minute, reason, add minutes — and |R − R_py| < 1e-9, plus the same open / pending tail. This
//! test writes `rust_trades.csv`; `brk_compare.py` (session scratch) judges it against `trades.json`.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::collections::BTreeMap;
use std::path::Path;

use crypto_campaign::breakout::engine::{ExitWhy, Phase};
use crypto_campaign::breakout::{Bar1m, BreakoutEvent, BreakoutPolicy, BtcT1, SymbolBreakout};

const SYMS: [&str; 4] = ["BTC", "ETH", "SOL", "XRP"];

fn read_csv(p: &Path) -> Vec<Bar1m> {
    let text = std::fs::read_to_string(p).unwrap();
    text.lines()
        .skip(1)
        .filter(|l| !l.is_empty())
        .map(|l| {
            let f: Vec<&str> = l.split(',').collect();
            Bar1m {
                t: f[0].parse().unwrap(),
                o: f[1].parse().unwrap(),
                h: f[2].parse().unwrap(),
                l: f[3].parse().unwrap(),
                c: f[4].parse().unwrap(),
            }
        })
        .collect()
}

fn why_py(w: ExitWhy) -> &'static str {
    match w {
        ExitWhy::Stop => "손절",
        ExitWhy::Breakeven => "본절",
        ExitWhy::Trail => "추적 청산",
        ExitWhy::Expiry => "만료",
        ExitWhy::Flatten => "킬 청산",
    }
}

#[test]
fn breakout_matches_python_engine() {
    let Ok(dir) = std::env::var("BREAKOUT_PARITY_DIR") else {
        eprintln!("BREAKOUT_PARITY_DIR unset — skipped");
        return;
    };
    let dir = Path::new(&dir);
    let mut policy = BreakoutPolicy::INITIAL;
    if let Ok(a) = std::env::var("BREAKOUT_PARITY_ANCHOR_US") {
        policy.anchor_us = a.parse().unwrap();
    }
    let rows: BTreeMap<&str, Vec<Bar1m>> = SYMS.iter().map(|s| (*s, read_csv(&dir.join(format!("{s}.csv"))))).collect();

    // minute-major merge: BTC regime first, then symbols in rank order
    let mut idx: BTreeMap<&str, usize> = SYMS.iter().map(|s| (*s, 0)).collect();
    let mut btc = BtcT1::default();
    let mut lanes: BTreeMap<&str, SymbolBreakout> = SYMS.iter().map(|s| (*s, SymbolBreakout::new(s, &policy))).collect();
    let mut events: Vec<BreakoutEvent> = Vec::new();
    loop {
        let next = SYMS.iter().filter_map(|s| rows[s].get(idx[s]).map(|b| b.t)).min();
        let Some(t) = next else { break };
        for s in SYMS {
            let i = idx[s];
            if let Some(b) = rows[s].get(i).copied().filter(|b| b.t == t) {
                if s == "BTC" {
                    btc.push(&b);
                }
                lanes.get_mut(s).unwrap().on_minute(&b, &btc, true, &policy, &mut events);
                *idx.get_mut(s).unwrap() += 1;
            }
        }
    }

    // Rust trades as CSV; the comparison with trades.json runs in the export script (no JSON dep here)
    let mut out = String::from("id,status,t_fill,t_exit,why,r,adds,exit_px,risk,trigger,cancel,sl_now
");
    let adds = |p: &crypto_campaign::breakout::engine::OpenPosition| p.adds.iter().map(|a| a.0.to_string()).collect::<Vec<_>>().join(";");
    for e in &events {
        if let BreakoutEvent::Closed(c) = e {
            let p = &c.position;
            out.push_str(&format!("{},closed,{},{},{},{:e},{},{:e},{},,,
", p.order.id, p.t_fill, c.t_exit, why_py(c.why), c.research_r, adds(p), c.exit_px, p.order.risk.0));
        }
    }
    for lane in lanes.values() {
        match &lane.phase {
            Phase::Open(p) => out.push_str(&format!("{},open,{},,,{:e},{},,{},,,{:e}
", p.order.id, p.t_fill, lane.mark_r(&policy).unwrap(), adds(p), p.order.risk.0, p.sl.0)),
            Phase::Armed(o) => out.push_str(&format!("{},pending,,,,,,,{},{:e},{:e},
", o.id, o.risk.0, o.trigger.0, o.cancel.0)),
            Phase::Idle => {}
        }
    }
    std::fs::write(dir.join("rust_trades.csv"), out).unwrap();
}
