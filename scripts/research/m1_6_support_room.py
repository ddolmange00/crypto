"""M1.6 (검증 로드맵 §14): 지지선 진입(방향엣지) × room_R(공간) 결합 = expected_net_R 곱셈 실증.

M1 결론: room 단독은 무작위 baseline → 전구간 음수(1-2R 최적 -0.01R). expected_net_R = P(TP)[방향
엣지] × room[공간] − P(SL). M1.6 = 방향엣지(지지선 터치 + 접근의 성격)를 더하면 P(TP)가 올라
같은 room 에서 expected_R 이 양수로 가는가.

통과기준(측정 *전* 고정):
  ① 지지선 진입 1-2R 구간 expected_R > 0 (무작위 -0.01R 대비 방향엣지가 +로 전환)
  ② 좋은 접근성격(RSI≥45 & 완만 & 저vol)이 expected_R 을 더 높임

방법(read-only, lookahead 없음): M1 first-passage 와 동일 메커니즘(entry=close, SL=entry−ATR,
TP=다음 위 swing-high). 단 진입을 *지지선 터치 봉*으로 제한(support_bounce 터치 로직). 접근성격
feature 부착.

usage: python3 scripts/m1_6_support_room.py [--symbols ...] [--tf 1h] [--horizon 24] [--lookback 96]
"""
from __future__ import annotations

import argparse
import json
import statistics as st
from collections import defaultdict
from pathlib import Path
from typing import List

from support_bounce_study import Bar, load, ema, rsi
from m1_room_vs_mfe import atr, detect_swings, _bucket

ROOT = Path(__file__).resolve().parents[2]


def study(symbol: str, tf: str, horizon: int, lookback: int, band: float = 0.005):
    bars = load(symbol, tf)
    if len(bars) < 200:
        return []
    closes = [b.c for b in bars]
    rsis = rsi(closes, 14)
    ema50 = ema(closes, 50)
    atrs = atr(bars, 14)
    highs, lows = detect_swings(bars, fractal=2)
    n = len(bars)
    rows = []
    hi_ptr = lo_ptr = 0
    act_hi, act_lo = [], []
    last_touch_idx = -999
    last_touch_price = 0.0
    for i in range(60, n - horizon - 1):
        b = bars[i]
        while hi_ptr < len(highs) and highs[hi_ptr][0] <= i:
            act_hi.append(highs[hi_ptr]); hi_ptr += 1
        while lo_ptr < len(lows) and lows[lo_ptr][0] <= i:
            act_lo.append(lows[lo_ptr]); lo_ptr += 1
        act_hi = [(ci, pr) for (ci, pr) in act_hi if ci >= i - lookback]
        act_lo = [(ci, pr) for (ci, pr) in act_lo if ci >= i - lookback]
        risk = atrs[i]
        if risk is None or risk <= 0:
            continue
        entry = b.c
        # --- 지지선 터치: 가장 가까운 아래 swing-low 의 zone(±band) 진입 ---
        sups = [pr for (ci, pr) in act_lo if pr < entry]
        if not sups:
            continue
        L = max(sups)  # nearest support below
        zone_top = L * (1 + band)
        if not (b.l <= zone_top and bars[i - 1].c > zone_top):
            continue
        # dedup
        if abs(L - last_touch_price) / L <= band and (i - last_touch_idx) < 8:
            continue
        last_touch_price = L
        last_touch_idx = i
        # --- 다음 위 저항(TP), SL=entry-1R, first-passage ---
        ups = [pr for (ci, pr) in act_hi if pr > entry]
        if not ups:
            continue
        res = min(ups)
        room_r = (res - entry) / risk
        if room_r <= 0:
            continue
        sl = entry - risk
        outcome = "timeout"
        for j in range(i + 1, i + 1 + horizon):
            if bars[j].l <= sl:
                outcome = "sl"; break
            if bars[j].h >= res:
                outcome = "tp"; break
        # 접근의 성격
        approach = 100 * (b.c - bars[i - 6].c) / bars[i - 6].c if bars[i - 6].c else 0.0
        vol_prev = [bars[k].v for k in range(i - 20, i)]
        vol_avg = sum(vol_prev) / len(vol_prev) if vol_prev else 0.0
        vol_ratio = (b.v / vol_avg) if vol_avg else 1.0
        good = (rsis[i] is not None and rsis[i] >= 45 and approach > -3.0 and vol_ratio < 1.3)
        rows.append({"room_r": room_r, "outcome": outcome, "good": good,
                     "rsi": rsis[i], "vol_ratio": vol_ratio, "approach": approach})
    return rows


def _payoff(r):
    return r["room_r"] if r["outcome"] == "tp" else (-1.0 if r["outcome"] == "sl" else 0.0)


def summarize(rows, label):
    if not rows:
        print(f"  {label}: no data")
        return
    buckets = defaultdict(list)
    for r in rows:
        buckets[_bucket(r["room_r"])].append(r)
    print(f"\n## {label} (n={len(rows)})")
    print(f"  {'room_R bucket':12} {'n':>6} {'P(TP)':>7} {'P(SL)':>7} {'exp_R':>8}")
    for bk in sorted(buckets):
        v = buckets[bk]
        nb = len(v)
        ntp = sum(1 for r in v if r["outcome"] == "tp")
        nsl = sum(1 for r in v if r["outcome"] == "sl")
        exp = sum(_payoff(r) for r in v) / nb
        print(f"  {bk:12} {nb:>6} {100*ntp/nb:>6.1f}% {100*nsl/nb:>6.1f}% {exp:>+8.3f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--tf", default="1h")
    ap.add_argument("--horizon", type=int, default=24)
    ap.add_argument("--lookback", type=int, default=96)
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    print(f"=== M1.6: 지지선 진입 × room_R [{a.tf}, H={a.horizon}] ===")
    print("통과기준(사전): ① 지지선 1-2R exp_R>0 (무작위 -0.01R 대비) ② 좋은 접근성격이 더 높임")
    allrows = []
    for s in syms:
        allrows.extend(study(s, a.tf, a.horizon, a.lookback))
    summarize(allrows, "지지선 진입 전체 (방향엣지)")
    summarize([r for r in allrows if r["good"]], "지지선 + 좋은 접근성격(RSI>=45·완만·저vol)")
    summarize([r for r in allrows if not r["good"]], "지지선 + 나쁜 접근성격")
    print("\n(참고 baseline M1 무작위진입 1-2R: exp_R -0.011)")


if __name__ == "__main__":
    main()
