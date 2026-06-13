"""M2 (검증 로드맵 §14, H6): 청산 타이밍 — 60분 시간청산이 조기절단인가.

가설 H6: 봇 trade_style=SCALP 의 60분 TIME_STOP 이 큰 무빙 전에 잘라 수익을 놓친다.
M1.6 좋은 진입(지지선+좋은 접근성격)에 청산규칙을 바꿔 net-R 을 비교.

청산규칙:
  - time_k: 진입 후 k봉 종가 청산 (k=1,2,4,6,12,24). TF=1h 면 k=1 이 60분(봇 SCALP).
  - barrier: TP=다음 저항 / SL=entry−1R first-passage (들고가서 구조 도달까지).
net_R = (exit−entry)/risk − fee_R (fee_R = entry×fee/risk, 행별).

통과기준(측정 *전* 고정): time_k net_R 이 k 증가 따라 우상향(60분=time_1 이 최저권) → 조기절단 PASS.
                      barrier(끝까지) net_R 이 time_1 보다 유의하게 높으면 보강 근거.

usage: python3 scripts/m2_exit_timing.py [--symbols ...] [--tf 1h] [--fee 0.0008]
"""
from __future__ import annotations

import argparse
import statistics as st
from typing import List

from support_bounce_study import Bar, load, ema, rsi
from m1_room_vs_mfe import atr, detect_swings

K_LIST = [1, 2, 4, 6, 12, 24]


def study(symbol: str, tf: str, fee: float, lookback: int = 96, band: float = 0.005):
    bars = load(symbol, tf)
    if len(bars) < 200:
        return []
    closes = [b.c for b in bars]
    rsis = rsi(closes, 14)
    atrs = atr(bars, 14)
    highs, lows = detect_swings(bars, fractal=2)
    n = len(bars)
    rows = []
    hi_ptr = lo_ptr = 0
    act_hi, act_lo = [], []
    last_idx = -999
    last_price = 0.0
    max_k = max(K_LIST)
    for i in range(60, n - max_k - 1):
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
        sups = [pr for (ci, pr) in act_lo if pr < entry]
        if not sups:
            continue
        L = max(sups)
        zone_top = L * (1 + band)
        if not (b.l <= zone_top and bars[i - 1].c > zone_top):
            continue
        if abs(L - last_price) / L <= band and (i - last_idx) < 8:
            continue
        last_price = L; last_idx = i
        # 접근의 성격 — 좋은 진입만(M1.6 결론: 방향엣지=지지선+접근성격)
        approach = 100 * (b.c - bars[i - 6].c) / bars[i - 6].c if bars[i - 6].c else 0.0
        vol_prev = [bars[k].v for k in range(i - 20, i)]
        vol_avg = sum(vol_prev) / len(vol_prev) if vol_prev else 0.0
        vol_ratio = (b.v / vol_avg) if vol_avg else 1.0
        good = (rsis[i] is not None and rsis[i] >= 45 and approach > -3.0 and vol_ratio < 1.3)
        if not good:
            continue
        ups = [pr for (ci, pr) in act_hi if pr > entry]
        if not ups:
            continue
        res = min(ups)
        room_r = (res - entry) / risk
        if not (0.5 <= room_r <= 3.0):   # M1.6 sweet spot 중심
            continue
        fee_r = entry * fee / risk
        rec = {"room_r": room_r, "fee_r": fee_r}
        # time_k 청산
        for k in K_LIST:
            exit_c = bars[i + k].c
            rec[f"time_{k}"] = (exit_c - entry) / risk - fee_r
        # barrier 청산 (TP=res / SL=entry-1R)
        sl = entry - risk
        out = 0.0
        for j in range(i + 1, i + 1 + max_k):
            if bars[j].l <= sl:
                out = -1.0 - fee_r; break
            if bars[j].h >= res:
                out = room_r - fee_r; break
        else:
            out = (bars[i + max_k].c - entry) / risk - fee_r
        rec["barrier"] = out
        rows.append(rec)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--tf", default="1h")
    ap.add_argument("--fee", type=float, default=0.0008)
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    print(f"=== M2: 청산 타이밍 net-R [{a.tf}, fee={a.fee}] ===")
    print(f"진입=지지선+좋은접근성격+room 0.5~3R. TF={a.tf} → time_1={'60분' if a.tf=='1h' else a.tf+'×1'}(봇 SCALP)")
    print("통과기준(사전): time_k 가 k 따라 우상향(60분 조기절단) → H6 PASS")
    allrows = []
    for s in syms:
        allrows.extend(study(s, a.tf, a.fee))
    if not allrows:
        print("no data"); return
    nn = len(allrows)
    print(f"\n## 청산규칙별 평균 net-R (n={nn}, fee 차감)")
    print(f"  {'규칙':12} {'mean net-R':>11} {'median':>9} {'win%':>7}")
    for k in K_LIST:
        col = f"time_{k}"
        vals = [r[col] for r in allrows]
        wr = 100 * sum(1 for v in vals if v > 0) / nn
        label = f"time_{k}({k}h)" if a.tf == "1h" else f"time_{k}"
        print(f"  {label:12} {st.mean(vals):>+11.4f} {st.median(vals):>+9.4f} {wr:>6.1f}%")
    vals = [r["barrier"] for r in allrows]
    wr = 100 * sum(1 for v in vals if v > 0) / nn
    print(f"  {'barrier(끝까지)':12} {st.mean(vals):>+11.4f} {st.median(vals):>+9.4f} {wr:>6.1f}%")
    # 판정
    means = [st.mean([r[f"time_{k}"] for r in allrows]) for k in K_LIST]
    rising = means[0] == min(means)
    print(f"\n  [판정] time_1(60분) net-R={means[0]:+.4f} = 최저? {rising} "
          f"| 최적 k={K_LIST[means.index(max(means))]}({max(means):+.4f}) "
          f"→ {'H6 PASS(60분 조기절단)' if rising else 'H6 부분/FAIL'}")


if __name__ == "__main__":
    main()
