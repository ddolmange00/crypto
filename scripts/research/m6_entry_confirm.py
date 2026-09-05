"""M6 (검증 로드맵 §14): 반등 확인 트리거 — "닿는 순간 확인"(§9 2단계 누락분).

주인님 지적(2026-06-11): M1~M5 진입이 "지지선 터치 봉 종가 즉시 진입" = 반등 확인 없이
falling knife 안 거름 = "막 진입". §9 2단계(닿기전 접근성격 + 닿는순간 반전확인) 중 2단계 누락.

비교(동일 청산=barrier SL−1R/TP저항, fee 차감):
  - immediate: 터치봉 종가 즉시 진입 (M1~M5 방식).
  - confirm:   터치 후 다음 봉이 bullish reclaim(close>open AND close>zone_top)일 때만,
               그 확인봉 종가에 진입. 미확인(계속 하락)=진입 안 함(falling knife 제거).
  - confirm_strong: 확인봉 close > 터치봉 high (더 강한 반등 확인).

통과기준(사전 고정): confirm mean > immediate mean (반등확인이 falling knife 걸러 EV 개선).
                   + 진입수 감소율(selectivity) 점검.

usage: python3 scripts/m6_entry_confirm.py [--symbols ...] [--tf 1h]
"""
from __future__ import annotations

import argparse
import statistics as st

from support_bounce_study import load, rsi
from m1_room_vs_mfe import atr, detect_swings


def _barrier(bars, i_entry, entry, risk, res, max_k, fee_r):
    sl = entry - risk
    room_r = (res - entry) / risk
    out = None
    n = len(bars)
    for j in range(i_entry + 1, min(i_entry + 1 + max_k, n)):
        if bars[j].h >= res:
            out = room_r; break
        if bars[j].l <= sl:
            out = -1.0; break
    if out is None:
        jend = min(i_entry + max_k, n - 1)
        out = (bars[jend].c - entry) / risk
    return out - fee_r


def study(symbol, tf, fee, lookback=96, band=0.005, max_k=24):
    bars = load(symbol, tf)
    if len(bars) < 200:
        return [], [], []
    closes = [b.c for b in bars]
    rsis = rsi(closes, 14)
    atrs = atr(bars, 14)
    highs, lows = detect_swings(bars, fractal=2)
    n = len(bars)
    imm, conf, conf_s = [], [], []
    hi_ptr = lo_ptr = 0
    act_hi, act_lo = [], []
    last_idx = -999
    last_price = 0.0
    for i in range(60, n - max_k - 2):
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
        room1 = (res - entry1) / risk
        if not (0.5 <= room1 <= 3.0):
            continue
        fee_r = entry1 * fee / risk
        # --- immediate: 터치봉 종가 진입 ---
        imm.append(_barrier(bars, i, entry1, risk, res, max_k, fee_r))
        # --- confirm: 다음 봉 bullish reclaim ---
        c1 = bars[i + 1]
        if c1.c > c1.o and c1.c > zone_top:
            e = c1.c
            room = (res - e) / risk
            if room > 0:
                conf.append(_barrier(bars, i + 1, e, risk, res, max_k, fee_r))
                # strong: 확인봉 close > 터치봉 high
                if c1.c > b.h:
                    conf_s.append(_barrier(bars, i + 1, e, risk, res, max_k, fee_r))
    return imm, conf, conf_s


def _report(vals, label):
    if not vals:
        print(f"  {label:20} no data")
        return None
    n = len(vals)
    wr = 100 * sum(1 for v in vals if v > 0) / n
    m = st.mean(vals)
    print(f"  {label:20} n={n:5d}  mean={m:+.4f}  median={st.median(vals):+.4f}  win={wr:.1f}%")
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT")
    ap.add_argument("--tf", default="1h")
    ap.add_argument("--fee", type=float, default=0.0008)
    a = ap.parse_args()
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    print(f"=== M6: 반등 확인 트리거 [{a.tf}] (청산=barrier) ===")
    print("통과기준(사전): confirm mean > immediate mean (falling knife 제거로 EV 개선)")
    imm, conf, conf_s = [], [], []
    for s in syms:
        a1, a2, a3 = study(s, a.tf, a.fee)
        imm += a1; conf += a2; conf_s += a3
    print("\n## net-R (fee 차감)")
    mi = _report(imm, "immediate(즉시,M1~M5)")
    mc = _report(conf, "confirm(반등확인)")
    _report(conf_s, "confirm_strong(고점돌파)")  # noqa: B018 — 부수효과(검증/출력) 유지, 미사용 바인딩 제거(ruff F841 sweep 2026-09-05)
    if mi is not None and mc is not None:
        keep = 100 * len(conf) / len(imm) if imm else 0
        print(f"\n  진입수: 즉시 {len(imm)} → 확인 {len(conf)} ({keep:.0f}% 유지, falling knife {100-keep:.0f}% 제거)")
        print(f"  [판정] confirm({mc:+.4f}) {'>' if mc > mi else '<='} immediate({mi:+.4f}) "
              f"→ {'PASS(반등확인이 진짜 레버)' if mc > mi else 'FAIL'}")


if __name__ == "__main__":
    main()
