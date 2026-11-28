"""진입이 끝물인가 — 48봉 돌파 vs 구조 전환(초기 포착) 비교 (2026-10-26, 정민님 "숏을 쳐도 하락 초기에 포착해서 쳐야지, 끝물에서 다 따라가냐").
사전 등록(실행 전 고정, 숫자 튜닝 없음):
  늦음 = 진입 시점에 최근 48봉 고점(숏) / 저점(롱)에서 이미 움직인 거리(ATR). 구간 <4 · 4~8 · ≥8 ATR 로 성적 비교(설명용).
  비교 신호 두 개, 같은 종목·창·청산(엔진 BASE: 손절 2 ATR · +1R 뒤 4 ATR 추적 · 상한 20 ATR · 16일)·종목당 한 거래:
    BRK  = 엔진 BASE 사건(4H 종가가 직전 48봉 저점·고점 돌파, 롱은 일봉 EMA50 위만) — 모델 순위 필터 없음.
    SHIFT = 다우·시장 구조 전환(트레이더 표준 정의): 확정 스윙(좌우 3봉) 기준 직전 고점이 그 전 고점보다 낮아진 뒤(LH)
            그 LH 앞의 스윙 저점을 4H 종가가 처음 깨면 숏, 롱은 대칭(HL 뒤 그 앞 스윙 고점 돌파). 추세 필터 없음(초기 포착이 목적).
  판정 문: SHIFT 가 개발 창과 최근 창 둘 다 BRK 보다 비용 후 평균 R 이 높고 진입 늦음 중앙값이 작으면 '초기 포착 우위'.
표본 = 레이크가 있는 BTC·ETH·SOL·XRP, 창 = terdien_v2_panel.SEGS dev · recent. 비용 0.18 %.
사용: py -3.12 scripts/research/terdien_v2_early.py
"""
import os
import sys

import numpy as np
import polars as pl

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "ops"))
import edge_scan as E  # noqa: E402
import terdien_v2_panel as P  # noqa: E402
from crypto_terdien_v2 import walk  # noqa: E402

SYMS = ["BTC", "ETH", "SOL", "XRP"]
SEGS = {"dev": P.SEGS["dev"], "recent": P.SEGS["recent"]}
SL, TP, TRAIL, CUT, MAX_H, COST, K = 2.0, 20.0, 4.0, 1.0, 384, 0.0018, 3


def confirmed_pivots(h, l):
    """확정 피벗 목록: (사용 가능 봉 인덱스 i+K, 피벗 봉 인덱스 i, 가격)."""
    ph, pl_ = [], []
    for i in range(K, len(h) - K):
        if h[i] == h[i - K:i + K + 1].max():
            ph.append((i + K, i, h[i]))
        if l[i] == l[i - K:i + K + 1].min():
            pl_.append((i + K, i, l[i]))
    return ph, pl_


def shift_signals(h, l, c):
    """구조 전환 신호 배열(+1 롱 · −1 숏 · 0). 각 봉 k 에서 그때까지 확정된 피벗만 본다."""
    ph, pl_ = confirmed_pivots(h, l)
    sig = np.zeros(len(c), np.int8); ih = il = 0; H, L = [], []
    for k in range(1, len(c)):
        while ih < len(ph) and ph[ih][0] <= k:
            H.append(ph[ih]); ih += 1
        while il < len(pl_) and pl_[il][0] <= k:
            L.append(pl_[il]); il += 1
        if len(H) >= 2 and L:
            lh, ph0 = H[-1], H[-2]
            lows_before = [x for x in L if x[1] < lh[1]]
            if lh[2] < ph0[2] and lows_before:
                lvl = lows_before[-1][2]
                if c[k] < lvl <= c[k - 1]:
                    sig[k] = -1
        if len(L) >= 2 and H:
            hl, pl0 = L[-1], L[-2]
            highs_before = [x for x in H if x[1] < hl[1]]
            if hl[2] > pl0[2] and highs_before:
                lvl = highs_before[-1][2]
                if c[k] > lvl >= c[k - 1]:
                    sig[k] = 1
    return sig


def run_seg(seg):
    E.START, E.END = SEGS[seg]
    E.WARMUP_DAYS = 60 if seg == "dev" else 400
    rows = []
    for s in SYMS:
        m1 = E.load_1m(s)
        mt = m1["t"].to_numpy(); mo, mh, ml, mc = (m1[x].to_numpy() for x in ("o", "h", "l", "c"))
        b = P.resample(m1, 240); d1 = P.resample(m1, 1440)
        c, h, l, ct = (b[x].to_numpy() for x in ("c", "h", "l", "close_t"))
        atr = E.wilder_atr(b, 14)
        dc = d1["c"].to_numpy(); datr = E.wilder_atr(d1, 14); de50 = E.ema(dc, 50); dct = d1["close_t"].to_numpy()
        j = np.clip(np.searchsorted(dct, ct, side="right") - 1, 0, None)
        d1_e50 = (dc[j] - de50[j]) / np.maximum(datr[j], 1e-12)
        hh = pl.Series(h).shift(1).rolling_max(48).to_numpy(); ll = pl.Series(l).shift(1).rolling_min(48).to_numpy()
        brk = np.where(c > hh, 1, np.where(c < ll, -1, 0))
        brk = np.where((brk > 0) & ~(d1_e50 > 0), 0, brk)
        hi48 = pl.Series(h).rolling_max(48).to_numpy(); lo48 = pl.Series(l).rolling_min(48).to_numpy()
        t0 = int(np.datetime64(SEGS[seg][0], "us").astype(np.int64))
        for name, sig in (("BRK", brk), ("SHIFT", shift_signals(h, l, c))):
            busy = 0
            for k in np.nonzero(sig)[0]:
                L = sig[k] > 0
                if ct[k] < t0 or ct[k] < busy or not atr[k] > 0 or k < 60:
                    continue
                i = int(np.searchsorted(mt, ct[k]))
                if i >= len(mt) - 2:
                    continue
                e = float(mo[i]); d = 1.0 if L else -1.0; a = float(atr[k])
                end = min(i + MAX_H * 60, len(mt))
                w, x_, xi, _ = walk(mh, ml, mc, i, e, d, SL * a, TP * a, a, TRAIL, CUT, end)
                busy = int(mt[xi])
                if w == 0 and end == len(mt) and end < i + MAX_H * 60:
                    continue
                late = ((e - lo48[k]) if L else (hi48[k] - e)) / a
                rows.append(dict(seg=seg, sym=s, sig=name, t=int(ct[k]), long=L, r=float(((x_ - e) / e * d - COST) / (SL * a / e)), late=float(late)))
        print(seg, s, len(rows), flush=True)
    return pl.DataFrame(rows)


def stats(x):
    n = x.height
    if n < 2:
        return f"{n:>4}건"
    m, sd = x["r"].mean(), x["r"].std()
    return f"{n:>4}건 평균 {m:+.3f}R t {m / (sd / np.sqrt(n)):+.2f} 승률 {(x['r'] > 0).mean():.0%} 늦음 중앙 {x['late'].median():.1f}ATR"


if __name__ == "__main__":
    out = []
    for seg in SEGS:
        df = run_seg(seg); out.append(df)
        print(f"\n== {seg} ==")
        for sg in ("BRK", "SHIFT"):
            x = df.filter(pl.col("sig") == sg)
            print(f"{sg:<6} 전체 {stats(x)}")
            for nm, L in (("롱", True), ("숏", False)):
                print(f"   {nm} {stats(x.filter(pl.col('long') == L))}")
            for lo, hi in ((0, 4), (4, 8), (8, 99)):
                print(f"   늦음 {lo}~{hi}ATR {stats(x.filter((pl.col('late') >= lo) & (pl.col('late') < hi)))}")
    pl.concat(out).write_parquet(os.path.join(ROOT, "data", "research_v3", "terdien_v2", "early_test.parquet"))
