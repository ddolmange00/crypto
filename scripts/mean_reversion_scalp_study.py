"""평균회귀 스캘프 EV 연구 (주인님 2026-06-08): "급등→숏 한 틱 / 급락→롱 한 틱" 도박인가 edge인가.

가설(주인님): 스캘핑은 추세추종이 아니라 *역추세 평균회귀* — 짧게 엄청 떨어지면 롱(반등), 엄청
오르면 숏(되돌림) 한 틱 먹고 빠진다. 핵심 질문: **작은 TP("한 틱")가 수수료/슬리피지를 넘는 edge가
남는가?** (mean-reversion 자체는 있어도 fee 가 먹으면 = 도박.)

방법(read-only, 캐시 candle, lookahead 없음):
  - 이벤트: 각 봉 i 에서 직전 K봉 누적수익률 cum = (c[i]-c[i-K])/c[i-K].
      급락(cum ≤ -drop) → LONG, 급등(cum ≥ +drop) → SHORT. 같은 방향 연속은 gap 봉 dedup.
  - 진입: c[i] (taker 가정). 출구(H봉 내, c[j] first-touch):
      LONG: TP=+tp 먼저=win(+tp), SL=-sl 먼저=loss(-sl), 타임아웃=(c[i+H]-entry)/entry.
      SHORT: 대칭(숏 PnL = 진입 대비 *하락*이 이익).
  - net EV/trade = mean(pnl%) - fee(왕복 taker+슬리피지). win rate, n.
  - 스윕: K, drop, tp, sl, H. + RSI 극단(1m RSI<low / >high) 변형.

usage: python3 scripts/mean_reversion_scalp_study.py [--tf 1m] [--symbols ...] [--fee 0.0008] [--grid]
"""
from __future__ import annotations

import argparse
import json
import statistics as st
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "backtest_cache"


@dataclass
class Bar:
    t: int
    o: float
    h: float
    l: float
    c: float
    v: float


def load(symbol: str, tf: str) -> List[Bar]:
    p = CACHE / f"{symbol}_{tf}.jsonl"
    if not p.exists():
        return []
    out: List[Bar] = []
    with open(p) as f:
        for line in f:
            if not line.strip():
                continue
            d = json.loads(line)
            out.append(Bar(int(d["t"]), float(d["o"]), float(d["h"]), float(d["l"]), float(d["c"]), float(d["v"])))
    out.sort(key=lambda b: b.t)
    return out


def rsi_series(closes: List[float], period: int = 14) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(closes)
    if len(closes) <= period:
        return out
    g = l = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        g += max(d, 0.0); l += max(-d, 0.0)
    ag, al = g / period, l / period
    out[period] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (period - 1) + max(d, 0.0)) / period
        al = (al * (period - 1) + max(-d, 0.0)) / period
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


@dataclass
class Trade:
    side: str
    pnl: float   # fraction (수수료 전)
    win: bool


def simulate(bars: List[Bar], K: int, drop: float, tp: float, sl: float,
             horizon: int, gap: int, rsi_low: float, rsi_high: float,
             use_rsi: bool, momentum: bool = False) -> List[Trade]:
    n = len(bars)
    closes = [b.c for b in bars]
    rsis = rsi_series(closes, 14) if use_rsi else [None] * n
    trades: List[Trade] = []
    last_idx = {"long": -10**9, "short": -10**9}
    for i in range(max(K, 20), n - horizon - 1):
        c0 = bars[i - K].c
        if c0 <= 0:
            continue
        cum = (bars[i].c - c0) / c0
        # mean-reversion: 급락→롱(반등), 급등→숏(되돌림). momentum: 급등→롱(추세), 급락→숏.
        down_side, up_side = ("short", "long") if momentum else ("long", "short")
        side = None
        if use_rsi:
            r = rsis[i]
            if r is None:
                continue
            if cum <= -drop and r <= rsi_low:
                side = down_side
            elif cum >= drop and r >= rsi_high:
                side = up_side
        else:
            if cum <= -drop:
                side = down_side
            elif cum >= drop:
                side = up_side
        if side is None:
            continue
        if i - last_idx[side] < gap:
            continue
        last_idx[side] = i
        entry = bars[i].c
        if entry <= 0:
            continue
        outcome = None
        if side == "long":
            tp_px, sl_px = entry * (1 + tp), entry * (1 - sl)
            for j in range(i + 1, i + 1 + horizon):
                cj = bars[j].c
                if cj >= tp_px:
                    outcome = tp; break
                if cj <= sl_px:
                    outcome = -sl; break
            if outcome is None:
                outcome = (bars[i + horizon].c - entry) / entry
        else:  # short
            tp_px, sl_px = entry * (1 - tp), entry * (1 + sl)
            for j in range(i + 1, i + 1 + horizon):
                cj = bars[j].c
                if cj <= tp_px:
                    outcome = tp; break
                if cj >= sl_px:
                    outcome = -sl; break
            if outcome is None:
                outcome = (entry - bars[i + horizon].c) / entry
        trades.append(Trade(side, outcome, outcome > 0))
    return trades


def report(trades: List[Trade], fee: float, label: str) -> Optional[dict]:
    if not trades:
        print(f"  {label}: no trades")
        return None
    n = len(trades)
    gross = st.mean(t.pnl for t in trades)
    net = gross - fee
    wr = sum(1 for t in trades if t.win) / n
    nl = sum(1 for t in trades if t.side == "long")
    print(f"  {label}: n={n:5d} (L{nl}/S{n-nl}) win={wr*100:4.1f}% "
          f"gross={gross*100:+.4f}% net(fee {fee*100:.2f}%)={net*100:+.4f}%/trade "
          f"→ {'＋EDGE' if net>0 else '－도박'}")
    return {"n": n, "net": net, "gross": gross, "wr": wr}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tf", default="1m")
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--fee", type=float, default=0.0008, help="왕복 taker+슬리피지 (0.04%×2=0.08% 기본)")
    ap.add_argument("--K", type=int, default=10, help="누적수익률 lookback 봉")
    ap.add_argument("--drop", type=float, default=0.01, help="급등/급락 임계(누적 abs)")
    ap.add_argument("--tp", type=float, default=0.005)
    ap.add_argument("--sl", type=float, default=0.005)
    ap.add_argument("--horizon", type=int, default=10)
    ap.add_argument("--gap", type=int, default=10)
    ap.add_argument("--momentum", action="store_true", help="추세추종 모드(급등→롱) — 현 엔진 방식. 기본=평균회귀")
    ap.add_argument("--rsi", action="store_true", help="RSI 극단 동시조건")
    ap.add_argument("--rsi-low", type=float, default=15.0)
    ap.add_argument("--rsi-high", type=float, default=85.0)
    ap.add_argument("--grid", action="store_true", help="파라미터 스윕")
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    data = {s: load(s, a.tf) for s in syms}
    data = {s: b for s, b in data.items() if len(b) > 1000}
    if not data:
        print(f"no {a.tf} data for {syms} (fetch 먼저)")
        return
    cov = {s: f"{len(b)}봉(~{len(b)/ (1440 if a.tf=='1m' else 288):.0f}일)" for s, b in data.items()}
    print(f"=== Mean-reversion scalp study [{a.tf}] fee={a.fee*100:.2f}% ===")
    print(f"  coverage: {cov}")

    if not a.grid:
        print(f"\n--- single: K={a.K} drop={a.drop*100:.1f}% tp={a.tp*100:.2f}% sl={a.sl*100:.2f}% "
              f"H={a.horizon} rsi={a.rsi} ---")
        allt: List[Trade] = []
        for s, bars in data.items():
            t = simulate(bars, a.K, a.drop, a.tp, a.sl, a.horizon, a.gap, a.rsi_low, a.rsi_high, a.rsi, a.momentum)
            report(t, a.fee, s)
            allt += t
        report(allt, a.fee, "POOLED")
        report([t for t in allt if t.side == "long"], a.fee, "POOLED LONG (급락→롱)")
        report([t for t in allt if t.side == "short"], a.fee, "POOLED SHORT (급등→숏)")
        return

    # grid sweep
    print("\n--- GRID (pooled, RR/drop/horizon 스윕) — net EV/trade ---")
    grid_drop = [0.006, 0.01, 0.015, 0.02]
    grid_rr = [(0.003, 0.003), (0.005, 0.005), (0.005, 0.008), (0.008, 0.005), (0.01, 0.006)]
    grid_h = [5, 10, 20]
    rows = []
    for dr in grid_drop:
        for tp, sl in grid_rr:
            for H in grid_h:
                allt: List[Trade] = []
                for s, bars in data.items():
                    allt += simulate(bars, a.K, dr, tp, sl, H, a.gap, a.rsi_low, a.rsi_high, a.rsi, a.momentum)
                if len(allt) < 200:
                    continue
                net = st.mean(t.pnl for t in allt) - a.fee
                wr = sum(1 for t in allt if t.win) / len(allt)
                rows.append((net, len(allt), wr, dr, tp, sl, H))
    rows.sort(reverse=True)
    print("  net/trade |   n   | win  | drop  | tp    | sl    | H")
    for net, n, wr, dr, tp, sl, H in rows[:18]:
        print(f"  {net*100:+.4f}% | {n:5d} | {wr*100:4.1f}% | {dr*100:4.1f}% | {tp*100:.2f}% | {sl*100:.2f}% | {H}")


if __name__ == "__main__":
    main()
