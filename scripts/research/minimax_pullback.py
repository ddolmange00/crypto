"""MiniMax — n/m 되돌림 진입 암 (2026-10-22).

대표님 요청 "n분봉의 n/m 지점에서 진입" 을 실제로 시뮬레이션해 즉시 진입과 비교한다.
방법: 4H 신호(Don20/VolBrk/MA/SuperTrend/권총) 후속 15분봉의 1/m 되돌림 지점에 대기 체결.
  롱: level = 15분봉 high − (high−low)/m   (숏: low + (high−low)/m)
  도달 실패 → 미체결(이후 신호는 계속 평가). 체결 시 2·ATR 손절 · 3R 목표 · 펀딩 · 수수료 동일.
대조군(즉시 진입)은 저장소 trend_combo 수치를 재현해야 한다 — 재현이 어긋나면 시뮬레이터를 신뢰하지 않는다.

Usage: py -3.12 scripts/research/minimax_pullback.py
"""
import os
import sys

import numpy as np
import polars as pl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_scan as E
import trend_combo as TC
import trend_scan as TS
from trend_scan2 import COST, SLIP, run_pos

US = lambda d: int(np.datetime64(d, "us").astype(np.int64))
SYMBOLS = ["BTC", "ETH", "SOL", "XRP"]
DISCOVERY = (US("2022-08-01"), US("2023-12-31"))
VALIDATION = (US("2024-01-01"), US("2025-03-26"))
MAX_HOLD_MIN = 60 * 24 * 60


def pullback_scan(sym, m=3, bar_min=15, pullback=True):
    """4H 신호 뒤 n분봉의 n/m 되돌림 지점 진입. pullback=False 면 즉시 진입(대조군)."""
    m1 = E.load_1m(sym)
    t, o, h, l, c = (m1[x].to_numpy() for x in ("t", "o", "h", "l", "c"))
    b = E.resample(m1, 240)
    bo, bh, bl, bc, bct = (b[x].to_numpy() for x in ("o", "h", "l", "c", "close_t"))
    atr = E.wilder_atr(b)
    e20, e50 = E.ema(bc, 20), E.ema(bc, 50)
    st = TC.supertrend_dir(bh, bl, bc, E.wilder_atr(b, 10))
    don_hi = pl.Series(bh).shift(1).rolling_max(20).to_numpy()
    don_lo = pl.Series(bl).shift(1).rolling_min(20).to_numpy()
    sig = {
        "DON20": np.where(bc > don_hi, 1, np.where(bc < don_lo, -1, 0)),
        "MA": np.where((bc > e50) & (np.roll(bc, 1) <= np.roll(e50, 1)) & (e20 > e50), 1,
                       np.where((bc < e50) & (np.roll(bc, 1) >= np.roll(e50, 1)) & (e20 < e50), -1, 0)),
        "VOLBRK": np.where(bc - np.roll(bc, 1) >= 1.5 * np.roll(atr, 1), 1,
                           np.where(np.roll(bc, 1) - bc >= 1.5 * np.roll(atr, 1), -1, 0)),
        "SUPERTREND": np.where((st == 1) & (np.roll(st, 1) == -1), 1,
                                np.where((st == -1) & (np.roll(st, 1) == 1), -1, 0)),
        "PISTOL": TC.pistol(bh, bl, bc, atr),
    }
    fts, frs = TS.load_funding(sym)
    fcum = np.concatenate([[0.0], np.cumsum(frs)])
    start_us = int(np.datetime64(E.START, "us").astype(np.int64))
    rows = []
    for name, s in sig.items():
        s[:60] = 0
        busy = 0
        for k in range(60, len(bc)):
            if s[k] == 0 or bct[k] < start_us or bct[k] < busy or not (atr[k] > 0):
                continue
            long = s[k] > 0
            i = np.searchsorted(t, bct[k], side="left")
            if i >= len(t):
                continue
            R = 2.0 * atr[k]
            if pullback:
                j1 = np.searchsorted(t, bct[k] + bar_min * 60 * 10**6, side="left")
                if j1 <= i:
                    continue
                hi15 = h[i:j1].max(); lo15 = l[i:j1].min()
                if not (hi15 > lo15):
                    continue
                level = hi15 - (hi15 - lo15) / m if long else lo15 + (hi15 - lo15) / m
                if (l[i:j1].min() > level) if long else (h[i:j1].max() < level):
                    continue                       # 되돌림 도달 실패 → 미체결
                fi = i
                while fi < j1 and (l[fi] > level if long else h[fi] < level):
                    fi += 1
                if fi >= j1:
                    continue
                entry = level * (1 + SLIP) if long else level * (1 - SLIP)
                j0 = fi
            else:
                entry = o[i] * (1 + SLIP) if long else o[i] * (1 - SLIP)
                j0 = i
            res, units, j, eidx = run_pos(h, l, c, t, j0, entry, long, R, atr[k], 0, c, c, 0, False, MAX_HOLD_MIN)
            busy = int(t[j])
            cost = 2 * COST * entry / R
            a0 = np.searchsorted(fts, t[j0], side="right")
            a1 = np.searchsorted(fts, t[j], side="right")
            fund = (fcum[a1] - fcum[a0]) * entry / R
            cost += fund if long else -fund
            rows.append(dict(sym=sym, signal=name, long=long, t=int(bct[k]), t_exit=int(t[j]),
                             net=float(res - cost), entry=float(entry), atr=float(atr[k])))
    return rows


def compare(df, label):
    disc = df.filter((pl.col("t") >= DISCOVERY[0]) & (pl.col("t") < DISCOVERY[1]))
    val = df.filter((pl.col("t") >= VALIDATION[0]) & (pl.col("t") < VALIDATION[1]))
    return dict(진입=label, 전체건수=df.height,
                발견n=disc.height, 발견평균R=float(disc["net"].mean()) if disc.height else None,
                확인n=val.height, 확인평균R=float(val["net"].mean()) if val.height else None,
                전체평균R=float(df["net"].mean()),
                승률=float((df["net"] > 0).mean()))


def main():
    out = []
    for m in (2, 3):
        rows_pb, rows_im = [], []
        for s in SYMBOLS:
            rows_pb += pullback_scan(s, m=m, pullback=True)
            rows_im += pullback_scan(s, m=m, pullback=False)
        df_pb = pl.DataFrame(rows_pb); df_im = pl.DataFrame(rows_im)
        if df_pb.height:
            out.append(compare(df_im, "즉시진입(대조)"))
            out.append(compare(df_pb, f"되돌림 1/{m} 진입"))
    df = pl.DataFrame(out)
    df.write_csv(os.path.join(E.OUT, "mmx_tide_pullback.csv"))
    print(df)
    print("\n대조군이 저장소 trend_combo 통계(발견 +0.10R 전후)와 맞아야 한다 — 안 맞으면 시뮬레이터를 의심할 것.")
    return df


if __name__ == "__main__":
    main()
