"""M3 (검증 로드맵 §14, H6 후속): 전조(force) 기반 조기손절이 −1R 꼬리를 줄이나.

M2 결론: 구조(barrier) 청산은 median +0.43R 이나 mean 음수(−1R SL 꼬리). 주인님 5년 철학 =
"이길 건 들고가고, 질 것 같으면 전조로 빨리 컷". M3 = 그 "전조"(강한 반대 모멘텀 캔들)로 조기
손절하면 −1R 풀 손실 전에 빠져 mean 이 양수로 가는가.

전조(force) 정의(주인님 "도달하는 힘이 강해진다" 번역):
  강한 반대 캔들 = 롱 기준 하락마감(close<open) AND 거래량>avg20×VOL_MULT AND 바디비율>BODY_MIN.
  → 그 봉 종가에서 즉시 청산(−1R 다 맞기 전 탈출).

비교: barrier(M2) vs force_exit. 통과기준(사전 고정):
  force_exit mean net-R > barrier mean net-R (조기 force 컷이 손실 꼬리 줄여 평균 개선).
  단 win%·median 도 함께 봐 — 이익 포지션 과다 컷(false-cut) 부작용 점검.

usage: python3 scripts/m3_force_exit.py [--symbols ...] [--tf 1h] [--vol-mult 1.5] [--body-min 0.6]
"""
from __future__ import annotations

import argparse
import statistics as st

from support_bounce_study import load, ema, rsi
from m1_room_vs_mfe import atr, detect_swings


def study(symbol, tf, fee, vol_mult, body_min, lookback=96, band=0.005, max_k=24):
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
        # --- barrier(M2) ---
        bar_out = None
        for j in range(i + 1, i + 1 + max_k):
            if bars[j].l <= sl:
                bar_out = -1.0; break
            if bars[j].h >= res:
                bar_out = room_r; break
        if bar_out is None:
            bar_out = (bars[i + max_k].c - entry) / risk
        # --- force_exit: 같은 경로, 단 강한 반대(하락)캔들 마감 시 그 종가 청산 ---
        force_out = None
        for j in range(i + 1, i + 1 + max_k):
            cj = bars[j]
            if cj.l <= sl:
                force_out = -1.0; break
            if cj.h >= res:
                force_out = room_r; break
            # 강한 하락 force 캔들?
            rng = cj.h - cj.l
            body = abs(cj.c - cj.o)
            j_volavg = sum(bars[k].v for k in range(j - 20, j)) / 20 if j >= 20 else vol_avg
            is_force = (cj.c < cj.o and rng > 0 and body / rng >= body_min
                        and j_volavg > 0 and cj.v >= vol_mult * j_volavg)
            if is_force:
                force_out = (cj.c - entry) / risk; break
        if force_out is None:
            force_out = (bars[i + max_k].c - entry) / risk
        rows.append({"barrier": bar_out - fee_r, "force": force_out - fee_r})
    return rows


def _report(rows, key, label):
    vals = [r[key] for r in rows]
    n = len(vals)
    wr = 100 * sum(1 for v in vals if v > 0) / n
    print(f"  {label:18} mean={st.mean(vals):+.4f}  median={st.median(vals):+.4f}  win={wr:.1f}%")
    return st.mean(vals)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--tf", default="1h")
    ap.add_argument("--fee", type=float, default=0.0008)
    ap.add_argument("--vol-mult", dest="vol_mult", type=float, default=1.5)
    ap.add_argument("--body-min", dest="body_min", type=float, default=0.6)
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    print(f"=== M3: 전조(force) 조기손절 vs barrier [{a.tf}, vol>{a.vol_mult}x, body>{a.body_min}] ===")
    print("force = 하락마감 + 거래량>avg×mult + 바디비율>min → 그 종가 청산")
    print("통과기준(사전): force mean > barrier mean (꼬리 줄여 평균 개선), 단 false-cut 부작용 점검")
    allrows = []
    for s in syms:
        allrows.extend(study(s, a.tf, a.fee, a.vol_mult, a.body_min))
    if not allrows:
        print("no data"); return
    print(f"\n## n={len(allrows)} (fee 차감)")
    mb = _report(allrows, "barrier", "barrier(M2)")
    mf = _report(allrows, "force", "force_exit(M3)")
    print(f"\n  [판정] force({mf:+.4f}) {'>' if mf > mb else '<='} barrier({mb:+.4f}) "
          f"→ {'H6후속 PASS(전조컷 개선)' if mf > mb else 'FAIL(개선 없음/false-cut)'}")


if __name__ == "__main__":
    main()
