"""M4 (검증 로드맵 §14, H6 후속): 구조 기반 SL(지지선 아래 + 종가확인, wick 면역) vs 고정 −1R.

M3 결론: 단순 force 조기손절 효과 없음. 주인님 "지지선을 *강하게*(종가) 뚫는다" = SL 을 wick 이
아니라 종가 이탈로 판정 → 거짓이탈(Wyckoff Spring)에 안 잘리고 진짜 이탈만 손절.

SL 규칙 비교(둘 다 net-R = 손익/ATR 통일):
  - fixed_1R: SL=entry−1×ATR, intrabar low 닿으면 손절(wick 포함, =M2 barrier).
  - struct_close: SL_level=지지선(swing low)×(1−buffer), **종가** < SL_level 마감 시 손절(wick 면제).
  TP=다음 저항, 장중 high 도달 시 +room_R (둘 다 동일).

통과기준(사전 고정): struct_close mean net-R > fixed_1R mean. + 손절빈도↓(wick 면제 효과) 확인.
                   단 struct 손절손실이 1R 초과로 커져 역효과인지 median·손절평균도 점검.

usage: python3 scripts/m4_struct_sl.py [--symbols ...] [--tf 1h] [--sl-buffer 0.003]
"""
from __future__ import annotations

import argparse
import statistics as st

from support_bounce_study import load, rsi
from m1_room_vs_mfe import atr, detect_swings


def study(symbol, tf, fee, sl_buffer, lookback=96, band=0.005, max_k=24):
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
        # --- fixed_1R (M2 barrier) ---
        sl_fix = entry - risk
        fix_out = None
        for j in range(i + 1, i + 1 + max_k):
            if bars[j].h >= res:
                fix_out = room_r; break
            if bars[j].l <= sl_fix:
                fix_out = -1.0; break
        if fix_out is None:
            fix_out = (bars[i + max_k].c - entry) / risk
        # --- struct_close: SL=지지선×(1-buffer), 종가확인 ---
        sl_lv = L * (1 - sl_buffer)
        st_out = None; st_sl_hit = False
        for j in range(i + 1, i + 1 + max_k):
            if bars[j].h >= res:               # TP 장중 도달 우선
                st_out = room_r; break
            if bars[j].c < sl_lv:              # 종가 이탈 확인 손절
                st_out = (bars[j].c - entry) / risk; st_sl_hit = True; break
        if st_out is None:
            st_out = (bars[i + max_k].c - entry) / risk
        rows.append({"fix": fix_out - fee_r, "struct": st_out - fee_r,
                     "fix_sl": 1 if fix_out <= -0.999 else 0,
                     "struct_sl": 1 if st_sl_hit else 0,
                     "struct_sl_loss": st_out if st_sl_hit else None})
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
    ap.add_argument("--sl-buffer", dest="sl_buffer", type=float, default=0.003)
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    print(f"=== M4: 구조SL(종가확인,wick면제) vs 고정−1R [{a.tf}, buffer={a.sl_buffer}] ===")
    print("통과기준(사전): struct mean > fixed mean + 손절빈도↓(wick면제). struct 손절손실 과대 점검")
    allrows = []
    for s in syms:
        allrows.extend(study(s, a.tf, a.fee, a.sl_buffer))
    if not allrows:
        print("no data"); return
    n = len(allrows)
    print(f"\n## n={n} (fee 차감)")
    mf = _report(allrows, "fix", "fixed_1R(M2)")
    ms = _report(allrows, "struct", "struct_close(M4)")
    fix_slr = 100 * sum(r["fix_sl"] for r in allrows) / n
    st_slr = 100 * sum(r["struct_sl"] for r in allrows) / n
    st_losses = [r["struct_sl_loss"] for r in allrows if r["struct_sl_loss"] is not None]
    avg_st_loss = st.mean(st_losses) if st_losses else 0.0
    print(f"\n  손절빈도: fixed={fix_slr:.1f}%  struct={st_slr:.1f}% (wick면제 효과)")
    print(f"  struct 손절 시 평균손실={avg_st_loss:+.3f}R (고정 −1R 대비 과대/과소)")
    print(f"\n  [판정] struct({ms:+.4f}) {'>' if ms > mf else '<='} fixed({mf:+.4f}) "
          f"→ {'PASS(wick면제 개선)' if ms > mf else 'FAIL'}")


if __name__ == "__main__":
    main()
