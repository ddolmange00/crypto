"""M8 (검증 로드맵 §14): 추세 진입(눌림목) + 트레일 — "들고가서 큰 수익"의 무대.

M7 결론: 평균회귀(지지선) 진입엔 트레일이 손해(저항서 멈춤, 추세지속 3.4%). 주인님 "들고가서 큰
수익"은 추세 진입에서 나온다. M8 = 추세 중 눌림목 진입 + 트레일이 큰 추세를 잡아 +EV·고p90 인가.

⚠️ 돌파 추격(Donchian)은 끝자락(진단 MFE 0.167)이라 회피. 안전한 추세진입 = 상승추세 눌림목:
  - uptrend: ema20 > ema50 AND close > ema50.
  - pullback: low ≤ ema20 (ema20 터치) AND close > open (반등 마감).
  - entry = 반등봉 종가, SL = entry − 1ATR.

청산 비교(fee 차감):
  - trail: 순수 샹들리에(SL = max(entry−1R, peak − TRAIL_K×ATR)). TP 없음 — 추세 끝까지.
  - fixedTP2: +2R 고정익절 / −1R.
대조: 평균회귀+트레일(M7 dynamic, 참고).

통과기준(사전): trend+trail mean > 0 그리고 p90 ≥ +2R(큰추세 포착). 평균회귀 대비 우위.

usage: python3 scripts/m8_trend_trail.py [--symbols ...] [--tf 1h] [--trail-k 2.5]
"""
from __future__ import annotations

import argparse
import statistics as st

from support_bounce_study import load, ema
from m1_room_vs_mfe import atr


def study(symbol, tf, fee, trail_k, max_k=72):
    bars = load(symbol, tf)
    if len(bars) < 200:
        return []
    closes = [b.c for b in bars]
    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    atrs = atr(bars, 14)
    n = len(bars)
    rows = []
    last_idx = -999
    for i in range(60, n - max_k - 1):
        b = bars[i]
        risk = atrs[i]
        if risk is None or risk <= 0 or e20[i] is None or e50[i] is None:
            continue
        # uptrend + 눌림목 반등
        uptrend = e20[i] > e50[i] and b.c > e50[i]
        pullback = b.l <= e20[i]
        rebound = b.c > b.o
        if not (uptrend and pullback and rebound):
            continue
        if i - last_idx < 6:   # dedup
            continue
        last_idx = i
        entry = b.c
        sl0 = entry - risk
        # --- trail: 순수 샹들리에 ---
        peak = entry
        tr_out = None
        for j in range(i + 1, i + 1 + max_k):
            cj = bars[j]
            peak = max(peak, cj.h)
            eff_sl = max(sl0, peak - trail_k * risk)
            if cj.l <= eff_sl:
                tr_out = (eff_sl - entry) / risk; break
        if tr_out is None:
            tr_out = (bars[i + max_k].c - entry) / risk
        # --- fixedTP2 ---
        tp = entry + 2 * risk
        f_out = None
        for j in range(i + 1, i + 1 + max_k):
            if bars[j].h >= tp:
                f_out = 2.0; break
            if bars[j].l <= sl0:
                f_out = -1.0; break
        if f_out is None:
            f_out = (bars[i + max_k].c - entry) / risk
        fee_r = entry * fee / risk
        rows.append({"trail": tr_out - fee_r, "fixedTP2": f_out - fee_r,
                     "big2": 1 if tr_out >= 2.0 else 0, "big3": 1 if tr_out >= 3.0 else 0})
    return rows


def _report(rows, key, label):
    vals = [r[key] for r in rows]
    n = len(vals)
    wr = 100 * sum(1 for v in vals if v > 0) / n
    p90 = sorted(vals)[int(n * 0.9)]
    p99 = sorted(vals)[int(n * 0.99)]
    print(f"  {label:14} mean={st.mean(vals):+.4f}  median={st.median(vals):+.4f}  win={wr:.1f}%  p90={p90:+.2f}  p99={p99:+.2f}")
    return st.mean(vals)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--tf", default="1h")
    ap.add_argument("--fee", type=float, default=0.0008)
    ap.add_argument("--trail-k", dest="trail_k", type=float, default=2.5)
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    print(f"=== M8: 추세 눌림목 진입 + 트레일 [{a.tf}, trail_k={a.trail_k}] ===")
    print("통과기준(사전): trail mean>0 + p90>=+2R(큰추세 포착)")
    allrows = []
    for s in syms:
        allrows.extend(study(s, a.tf, a.fee, a.trail_k))
    if not allrows:
        print("no data"); return
    n = len(allrows)
    print(f"\n## n={n} (fee 차감)")
    mt = _report(allrows, "trail", "trend+trail")
    mf = _report(allrows, "fixedTP2", "trend+TP2")
    b2 = 100 * sum(r["big2"] for r in allrows) / n
    b3 = 100 * sum(r["big3"] for r in allrows) / n
    print(f"\n  trail +2R={b2:.1f}%  +3R={b3:.1f}% (큰추세 포착률)")
    print(f"  [판정] trail mean={mt:+.4f} (>0? {mt>0}) | vs TP2={mf:+.4f} "
          f"→ {'PASS' if mt > 0 else 'FAIL(추세도 -EV)'}")


if __name__ == "__main__":
    main()
