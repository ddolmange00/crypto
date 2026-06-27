"""M5 (검증 로드맵 §14, H7): 분할진입(1차+2차) vs 단발 — 스윙+래더 접근(주인님 제안).

M2: 단타(60분) < 스윙(구조까지). 주인님 제안 = 전부 스윙 + 1차/2차 분할진입. H7 = 분할이
평단 개선으로 net-R 을 올리나, 아니면 2차 채워질 때(=1차 손실중) 붕괴 손실을 키우나.

설계(동일 진입=지지선+좋은접근+room; 손익 ATR 단위 통일):
  - 단발: 1.0 unit @entry1, SL=entry1−1ATR, TP=저항. net= room_r / −1.
  - 분할: 0.5 @entry1 + 0.5 @entry1−1ATR(2차 trigger). SL=entry1−2ATR(2차 아래), TP=저항.
      · 바로 반등(2차 미체결): 0.5×room_r (절반만 — 기회손실)
      · 눌렀다 반등(2차 체결):  room_r+0.5 (평단 −0.5ATR 개선)
      · 붕괴(2차체결 후 SL):    −1.5R (손실 큼)
  비중 1:1 기본, --w2 로 2차 가중(주인님 "2차 비중 크게") 테스트.

통과기준(사전): 분할 mean > 단발 mean. + 2차체결률·붕괴손실 분포 점검(물타기 위험).

usage: python3 scripts/m5_ladder_entry.py [--symbols ...] [--tf 1h] [--w2 0.5] [--leg2-atr 1.0]
"""
from __future__ import annotations

import argparse
import statistics as st

from support_bounce_study import load, rsi
from m1_room_vs_mfe import atr, detect_swings


def study(symbol, tf, fee, w2, leg2_atr, lookback=96, band=0.005, max_k=24):
    bars = load(symbol, tf)
    if len(bars) < 200:
        return []
    closes = [b.c for b in bars]
    rsis = rsi(closes, 14)
    atrs = atr(bars, 14)
    highs, lows = detect_swings(bars, fractal=2)
    n = len(bars)
    w1 = 1.0 - w2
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
        entry1 = b.c
        sups = [pr for (ci, pr) in act_lo if pr < entry1]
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
        ups = [pr for (ci, pr) in act_hi if pr > entry1]
        if not ups:
            continue
        res = min(ups)
        room_r = (res - entry1) / risk
        if not (0.5 <= room_r <= 3.0):
            continue
        fee_r = entry1 * fee / risk
        # --- 단발 ---
        sl1 = entry1 - risk
        single = None
        for j in range(i + 1, i + 1 + max_k):
            if bars[j].h >= res:
                single = room_r; break
            if bars[j].l <= sl1:
                single = -1.0; break
        if single is None:
            single = (bars[i + max_k].c - entry1) / risk
        single -= fee_r
        # --- 분할 ---
        e2 = entry1 - leg2_atr * risk
        sl2 = e2 - risk   # 2차 아래 1ATR
        filled2 = False
        avg = entry1
        pos = w1
        lad = None
        for j in range(i + 1, i + 1 + max_k):
            cj = bars[j]
            if not filled2 and cj.l <= e2:
                # 2차 체결: 평단·포지션 갱신
                avg = (w1 * entry1 + w2 * e2) / (w1 + w2)
                pos = w1 + w2
                filled2 = True
            if cj.h >= res:
                lad = pos * (res - avg) / risk; break
            sl = sl2 if filled2 else sl1
            if cj.l <= sl:
                lad = pos * (sl - avg) / risk; break
        if lad is None:
            lad = pos * (bars[i + max_k].c - avg) / risk
        lad -= fee_r * (1 + (1 if filled2 else 0))  # 2leg=fee 2회
        rows.append({"single": single, "ladder": lad, "filled2": 1 if filled2 else 0, "pos": pos})
    return rows


def _report(rows, key, label):
    vals = [r[key] for r in rows]
    n = len(vals)
    wr = 100 * sum(1 for v in vals if v > 0) / n
    print(f"  {label:16} mean={st.mean(vals):+.4f}  median={st.median(vals):+.4f}  win={wr:.1f}%")
    return st.mean(vals)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--tf", default="1h")
    ap.add_argument("--fee", type=float, default=0.0008)
    ap.add_argument("--w2", type=float, default=0.5, help="2차 비중(0.5=1:1, 0.66=1:2)")
    ap.add_argument("--leg2-atr", dest="leg2_atr", type=float, default=1.0)
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    print(f"=== M5: 분할진입 vs 단발 [{a.tf}, 2차비중={a.w2}, 2차={a.leg2_atr}ATR아래] ===")
    print("통과기준(사전): ladder mean > single mean. 2차체결률·물타기손실 점검")
    allrows = []
    for s in syms:
        allrows.extend(study(s, a.tf, a.fee, a.w2, a.leg2_atr))
    if not allrows:
        print("no data"); return
    n = len(allrows)
    print(f"\n## n={n} (fee 차감)")
    ms = _report(allrows, "single", "단발")
    ml = _report(allrows, "ladder", "분할(1차+2차)")
    fill2 = 100 * sum(r["filled2"] for r in allrows) / n
    print(f"\n  2차 체결률={fill2:.1f}% (체결=1차가 더 내려감=손실중 추매)")
    print(f"  [판정] 분할({ml:+.4f}) {'>' if ml > ms else '<='} 단발({ms:+.4f}) "
          f"→ {'H7 PASS(분할 우위)' if ml > ms else 'FAIL'}")


if __name__ == "__main__":
    main()
