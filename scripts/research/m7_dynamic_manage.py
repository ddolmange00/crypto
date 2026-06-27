"""M7 (검증 로드맵 §14): 동적 관리(TP1 부분익절+BE+트레일) vs 고정 barrier (주인님 지적).

주인님(2026-06-11): M1~M6 은 "TP 닿으면 전량익절/SL 닿으면 끝" 고정 barrier = 적용 불가.
실제 = TP 구간 도달하면 *판단해서 들고가거나* + SL *끌어올리거나*. 이것도 백테 가능.

가설: M2 의 "median +0.43R/mean 음수(작게 이기고 크게 짐)"를, TP1 후 트레일로 큰 추세를 잡으면
(가끔 +3R 대박) mean 이 양수로 가는가.

관리 규칙(롱):
  - 진입 entry, risk=ATR, TP1=다음 저항(res).
  - TP1 도달 전 SL = entry − 1R. (닿으면 −1R 전량)
  - TP1 도달: PARTIAL 비중 익절(+room_R×partial), SL→BE(entry), 나머지 트레일 활성.
  - 트레일: peak=max high 갱신, trail_SL = peak − TRAIL_K×ATR. 나머지가 trail_SL 청산.
      net = partial×room_R + (1−partial)×(trail_exit−entry)/risk.
  - max_k 봉 timeout: 잔여 종가청산.

비교: barrier(TP1 전량익절) vs dynamic. 통과기준(사전): dynamic mean > barrier mean
      (트레일이 큰추세 잡아 EV 개선). fee 양쪽 차감.

usage: python3 scripts/m7_dynamic_manage.py [--symbols ...] [--tf 1h] [--partial 0.5] [--trail-k 2.0]
"""
from __future__ import annotations

import argparse
import statistics as st

from support_bounce_study import load, rsi
from m1_room_vs_mfe import atr, detect_swings


def study(symbol, tf, fee, partial, trail_k, lookback=96, band=0.005, max_k=48):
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
        if not (0.5 <= room_r <= 3.0):
            continue
        fee_r = entry * fee / risk
        sl = entry - risk
        # --- barrier: TP1 전량 익절 ---
        bar_out = None
        for j in range(i + 1, i + 1 + max_k):
            if bars[j].h >= res:
                bar_out = room_r; break
            if bars[j].l <= sl:
                bar_out = -1.0; break
        if bar_out is None:
            bar_out = (bars[i + max_k].c - entry) / risk
        # --- dynamic: TP1 부분익절 + BE + 트레일 ---
        dyn = None
        tp1_hit = False
        peak = res
        for j in range(i + 1, i + 1 + max_k):
            cj = bars[j]
            if not tp1_hit:
                if cj.l <= sl:
                    dyn = -1.0; break
                if cj.h >= res:
                    tp1_hit = True
                    peak = max(res, cj.h)
                    # 같은 봉서 트레일 SL 즉시 평가는 보수적으로 다음봉부터
                    continue
            else:
                peak = max(peak, cj.h)
                trail_sl = peak - trail_k * risk
                be = entry  # BE 보호
                eff_sl = max(trail_sl, be)
                if cj.l <= eff_sl:
                    rem = (eff_sl - entry) / risk
                    dyn = partial * room_r + (1 - partial) * rem
                    break
        if dyn is None:
            if tp1_hit:
                rem = (bars[i + max_k].c - entry) / risk
                dyn = partial * room_r + (1 - partial) * rem
            else:
                dyn = (bars[i + max_k].c - entry) / risk
        rows.append({"barrier": bar_out - fee_r, "dynamic": dyn - fee_r,
                     "dyn_big": 1 if dyn >= 2.0 else 0})
    return rows


def _report(rows, key, label):
    vals = [r[key] for r in rows]
    n = len(vals)
    wr = 100 * sum(1 for v in vals if v > 0) / n
    p90 = sorted(vals)[int(n * 0.9)]
    print(f"  {label:16} mean={st.mean(vals):+.4f}  median={st.median(vals):+.4f}  win={wr:.1f}%  p90={p90:+.2f}")
    return st.mean(vals)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--tf", default="1h")
    ap.add_argument("--fee", type=float, default=0.0008)
    ap.add_argument("--partial", type=float, default=0.5)
    ap.add_argument("--trail-k", dest="trail_k", type=float, default=2.0)
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    print(f"=== M7: 동적관리(TP1 {a.partial}익절+BE+트레일k{a.trail_k}) vs barrier [{a.tf}] ===")
    print("통과기준(사전): dynamic mean > barrier mean (트레일이 큰추세 잡아 EV 개선)")
    allrows = []
    for s in syms:
        allrows.extend(study(s, a.tf, a.fee, a.partial, a.trail_k))
    if not allrows:
        print("no data"); return
    n = len(allrows)
    print(f"\n## n={n} (fee 차감, p90=상위10% 수익)")
    mb = _report(allrows, "barrier", "barrier(전량)")
    md = _report(allrows, "dynamic", "dynamic(트레일)")
    big = 100 * sum(r["dyn_big"] for r in allrows) / n
    print(f"\n  dynamic +2R 이상 대박 비율={big:.1f}%")
    print(f"  [판정] dynamic({md:+.4f}) {'>' if md > mb else '<='} barrier({mb:+.4f}) "
          f"→ {'PASS(동적관리 우위)' if md > mb else 'FAIL'}")


if __name__ == "__main__":
    main()
